from __future__ import annotations

from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import Any, Sequence

import pytest

from pete_e.application.exceptions import ConflictError
from pete_e.application.strength_programme import StrengthProgrammeEpisodeService
from pete_e.application.strength_test import ManagedStrengthTestContext
from pete_e.domain.strength_programme import (
    PETE_531_STRENGTH_TEMPLATE,
    StrengthEpisodeStage,
    StrengthEpisodeStatus,
    StrengthProgrammeEpisode,
    StrengthProgrammeState,
    StrengthSlotAssignment,
    StrengthStageStatus,
)
from pete_e.infrastructure.strength_programme_repository import (
    StrengthProgrammeRepositoryConflict,
)


class ActivePlanStore:
    def __init__(self) -> None:
        self.active_plan: dict[str, Any] | None = None
        self.plans: list[dict[str, Any]] = []

    def get_active_plan(self):
        for plan in reversed(self._known_plans()):
            if plan.get("is_active", True) and plan.get("profile_id") is None:
                return plan
        return None

    def get_active_plan_for_profile(self, profile_id: int):
        for plan in reversed(self._known_plans()):
            if plan.get("is_active", True) and plan.get("profile_id") == profile_id:
                return plan
        return None

    def _known_plans(self) -> list[dict[str, Any]]:
        if self.active_plan is None or self.active_plan in self.plans:
            return list(self.plans)
        return [*self.plans, self.active_plan]

    def save(
        self,
        plan_id: int,
        start_date: date,
        metadata: dict[str, Any],
        *,
        profile_id: int,
    ) -> None:
        for plan in self.plans:
            if plan.get("profile_id") == profile_id:
                plan["is_active"] = False
        plan = {
            "id": plan_id,
            "start_date": start_date,
            "weeks": 1 if metadata["stage_ordinal"] == 0 else 4,
            "is_active": True,
            "profile_id": profile_id,
            "metadata": {"strength_lifecycle": dict(metadata)},
        }
        self.plans.append(plan)
        self.active_plan = plan


class ContextAssembler:
    def __init__(self, profile_id: int = 41) -> None:
        self.profile_id = profile_id

    def assemble(self, *, generation_date: date):
        return SimpleNamespace(
            athlete_ref=SimpleNamespace(profile_id=self.profile_id),
            generation_date=generation_date,
        )

    def assemble_for_profile(self, *, generation_date: date, profile_id: int):
        assert profile_id == self.profile_id
        return self.assemble(generation_date=generation_date)


class FakePlanService:
    def __init__(self, store: ActivePlanStore) -> None:
        self.store = store
        self.next_plan_id = 100
        self.selection_round = 0
        self.test_calls: list[date] = []
        self.block_calls: list[tuple[date, tuple[int, ...]]] = []
        self.managed_strength_contexts: list[ManagedStrengthTestContext] = []

    def select_strength_slot_assignments(
        self, template, *, as_of_date: date, profile_id
    ):
        assert profile_id > 0
        self.selection_round += 1
        base = self.selection_round * 1000
        return tuple(
            StrengthSlotAssignment(
                slot_key=slot.key,
                exercise_id=base + index,
                programmed_difficulty=1,
                difficulty_cap_used=2,
                selection_policy_version="test-v1",
                candidate_pool_hash=f"hash-{self.selection_round}",
                eligible_candidate_count=4,
            )
            for index, slot in enumerate(template.slots, start=1)
        )

    def create_and_persist_strength_test_week(
        self,
        start_date: date,
        *,
        context=None,
        lifecycle_metadata=None,
        managed_profile_id: int,
    ) -> int:
        self.test_calls.append(start_date)
        return self._save(
            start_date,
            lifecycle_metadata,
            profile_id=managed_profile_id,
        )

    def create_next_plan_for_cycle(
        self,
        *,
        start_date: date,
        slot_assignments,
        lifecycle_metadata,
        managed_strength_context: ManagedStrengthTestContext,
    ) -> int:
        self.managed_strength_contexts.append(managed_strength_context)
        self.block_calls.append(
            (
                start_date,
                tuple(
                    assignment.exercise_id
                    for _, assignment in sorted(slot_assignments.items())
                ),
            )
        )
        return self._save(
            start_date,
            lifecycle_metadata,
            profile_id=managed_strength_context.profile_id,
        )

    def _save(
        self,
        start_date: date,
        metadata: dict[str, Any],
        *,
        profile_id: int,
    ) -> int:
        plan_id = self.next_plan_id
        self.next_plan_id += 1
        self.store.save(plan_id, start_date, metadata, profile_id=profile_id)
        return plan_id


class FakeRepository:
    def __init__(self, store: ActivePlanStore) -> None:
        self.store = store
        self.states: dict[int, StrengthProgrammeState] = {}
        self.next_episode_id = 1
        self.fail_link_once_for_ordinal: int | None = None

    def get_active_for_profile(self, profile_id: int):
        active = [
            state
            for state in self.states.values()
            if state.episode.profile_id == profile_id
            and state.episode.status is StrengthEpisodeStatus.ACTIVE
        ]
        if len(active) > 1:
            raise AssertionError("fake invariant violated")
        return active[0] if active else None

    def create_episode(
        self,
        *,
        profile_id: int,
        template,
        start_date: date,
        assignments: Sequence[StrengthSlotAssignment],
        predecessor_episode_id: int | None = None,
    ) -> StrengthProgrammeState:
        if self.get_active_for_profile(profile_id) is not None:
            raise StrengthProgrammeRepositoryConflict("duplicate active episode")
        episode_id = self.next_episode_id
        self.next_episode_id += 1
        state = StrengthProgrammeState(
            episode=StrengthProgrammeEpisode(
                id=episode_id,
                profile_id=profile_id,
                template_key=template.key,
                template_version=template.version,
                start_date=start_date,
                status=StrengthEpisodeStatus.ACTIVE,
                predecessor_episode_id=predecessor_episode_id,
            ),
            stages=tuple(
                StrengthEpisodeStage(
                    id=(episode_id * 10) + definition.ordinal,
                    episode_id=episode_id,
                    ordinal=definition.ordinal,
                    kind=definition.kind,
                    block_number=definition.block_number,
                    planned_start_date=template.planned_stage_start(
                        start_date, definition.ordinal
                    ),
                    duration_weeks=definition.duration_weeks,
                    status=StrengthStageStatus.PENDING,
                )
                for definition in template.stages
            ),
            assignments=tuple(
                replace(assignment, episode_id=episode_id) for assignment in assignments
            ),
        )
        self.states[episode_id] = state
        return state

    def find_plans_for_stage(self, stage_id: int):
        return [
            plan
            for plan in self.store.plans
            if plan["metadata"]["strength_lifecycle"]["stage_id"] == stage_id
        ]

    def link_stage_plan(
        self,
        *,
        episode_id: int,
        stage_ordinal: int,
        plan_id: int,
        transition_source: str,
        transition_reason: str,
    ) -> StrengthProgrammeState:
        if self.fail_link_once_for_ordinal == stage_ordinal:
            self.fail_link_once_for_ordinal = None
            raise StrengthProgrammeRepositoryConflict("simulated link interruption")
        state = self.states[episode_id]
        stages = list(state.stages)
        target = stages[stage_ordinal]
        if target.generated_training_plan_id == plan_id:
            return state
        if stage_ordinal > 0:
            previous = stages[stage_ordinal - 1]
            stages[stage_ordinal - 1] = replace(
                previous,
                status=StrengthStageStatus.COMPLETED,
                transition_source=transition_source,
                transition_reason=transition_reason,
            )
        stages[stage_ordinal] = replace(
            target,
            status=StrengthStageStatus.ACTIVE,
            generated_training_plan_id=plan_id,
            transition_source=transition_source,
            transition_reason=transition_reason,
        )
        linked = replace(state, stages=tuple(stages))
        self.states[episode_id] = linked
        return linked

    def complete_and_create_successor(
        self,
        *,
        episode_id: int,
        template,
        successor_start_date: date,
        assignments,
        transition_source: str,
        transition_reason: str,
    ) -> StrengthProgrammeState:
        for state in self.states.values():
            if state.episode.predecessor_episode_id == episode_id:
                return state
        state = self.states[episode_id]
        stages = list(state.stages)
        stages[3] = replace(
            stages[3],
            status=StrengthStageStatus.COMPLETED,
            transition_source=transition_source,
            transition_reason=transition_reason,
        )
        self.states[episode_id] = replace(
            state,
            episode=replace(state.episode, status=StrengthEpisodeStatus.COMPLETED),
            stages=tuple(stages),
        )
        return self.create_episode(
            profile_id=state.episode.profile_id,
            template=template,
            start_date=successor_start_date,
            assignments=assignments,
            predecessor_episode_id=episode_id,
        )


def _service():
    store = ActivePlanStore()
    repository = FakeRepository(store)
    plan_service = FakePlanService(store)
    service = StrengthProgrammeEpisodeService(
        repository=repository,
        plan_service=plan_service,  # type: ignore[arg-type]
        context_assembler=ContextAssembler(),
        active_plan_source=store,
    )
    return service, repository, plan_service, store


def test_episode_creation_instantiates_four_stages_and_stable_assignments() -> None:
    service, repository, plan_service, _ = _service()

    result = service.start_episode(start_date=date(2024, 1, 1))
    state = result.state

    assert result.created is True
    assert plan_service.test_calls == [date(2024, 1, 1)]
    assert tuple(stage.planned_start_date for stage in state.stages) == (
        date(2024, 1, 1),
        date(2024, 1, 8),
        date(2024, 2, 5),
        date(2024, 3, 4),
    )
    assert len(state.assignments) == len(PETE_531_STRENGTH_TEMPLATE.slots) == 12
    assert state.stage(0).status is StrengthStageStatus.ACTIVE
    assert all(
        stage.status is StrengthStageStatus.PENDING for stage in state.stages[1:]
    )
    assert repository.get_active_for_profile(41) == state


def test_repeated_start_is_idempotent_and_does_not_rerandomize() -> None:
    service, _, plan_service, _ = _service()
    first = service.start_episode(start_date=date(2024, 1, 1))
    second = service.start_episode(start_date=date(2024, 1, 1))

    assert second.plan_id == first.plan_id
    assert second.created is False
    assert plan_service.selection_round == 1
    assert plan_service.test_calls == [date(2024, 1, 1)]


def test_full_episode_rollover_has_three_blocks_then_new_test_episode() -> None:
    service, repository, plan_service, store = _service()
    started = service.start_episode(start_date=date(2024, 1, 1))
    first_assignment_ids = tuple(
        assignment.exercise_id
        for assignment in sorted(
            started.state.assignments, key=lambda item: item.slot_key
        )
    )

    transitions = (
        (date(2024, 1, 7), date(2024, 1, 8)),
        (date(2024, 2, 4), date(2024, 2, 5)),
        (date(2024, 3, 3), date(2024, 3, 4)),
    )
    for expected_ordinal, (reference_date, next_start) in enumerate(
        transitions, start=1
    ):
        assert service.transition_required(
            active_plan=store.active_plan,
            reference_date=reference_date,
        )
        result = service.rollover_active_episode(
            reference_date=reference_date,
            next_stage_start=next_start,
        )
        assert result.state.current_stage.ordinal == expected_ordinal

    assert [assignment_ids for _, assignment_ids in plan_service.block_calls] == [
        first_assignment_ids,
        first_assignment_ids,
        first_assignment_ids,
    ]
    assert [
        context.profile_id for context in plan_service.managed_strength_contexts
    ] == [
        41,
        41,
        41,
    ]
    assert [
        context.episode_id for context in plan_service.managed_strength_contexts
    ] == [
        started.state.episode.id,
        started.state.episode.id,
        started.state.episode.id,
    ]
    assert {
        context.assessment_plan_id for context in plan_service.managed_strength_contexts
    } == {started.state.stage(0).generated_training_plan_id}
    assert {
        context.assessment_stage_id
        for context in plan_service.managed_strength_contexts
    } == {started.state.stage(0).id}

    successor_result = service.rollover_active_episode(
        reference_date=date(2024, 3, 31),
        next_stage_start=date(2024, 4, 1),
    )
    successor = successor_result.state
    completed = repository.states[started.state.episode.id]

    assert completed.episode.status is StrengthEpisodeStatus.COMPLETED
    assert completed.stage(3).status is StrengthStageStatus.COMPLETED
    assert successor.episode.predecessor_episode_id == completed.episode.id
    assert successor.episode.template_key == completed.episode.template_key
    assert successor.episode.template_version == completed.episode.template_version
    assert successor.current_stage.ordinal == 0
    assert len(plan_service.block_calls) == 3  # never a Block 4
    assert plan_service.test_calls == [date(2024, 1, 1), date(2024, 4, 1)]
    assert {plan["profile_id"] for plan in store.plans} == {41}
    assert {assignment.exercise_id for assignment in successor.assignments}.isdisjoint(
        {assignment.exercise_id for assignment in started.state.assignments}
    )


def test_retry_after_plan_save_before_link_recovers_without_duplicate_plan() -> None:
    service, repository, plan_service, store = _service()
    service.start_episode(start_date=date(2024, 1, 1))
    repository.fail_link_once_for_ordinal = 1

    with pytest.raises(ConflictError, match="simulated link interruption"):
        service.rollover_active_episode(
            reference_date=date(2024, 1, 7),
            next_stage_start=date(2024, 1, 8),
        )

    assert len(plan_service.block_calls) == 1
    assert service.transition_required(
        active_plan=store.active_plan,
        reference_date=date(2024, 1, 7),
    )
    recovered = service.rollover_active_episode(
        reference_date=date(2024, 1, 7),
        next_stage_start=date(2024, 1, 8),
    )

    assert recovered.created is False
    assert recovered.state.current_stage.ordinal == 1
    assert len(plan_service.block_calls) == 1


def test_start_refuses_owned_active_plan_and_manual_plan_refuses_episode() -> None:
    service, _, _, store = _service()
    store.active_plan = {
        "id": 9,
        "profile_id": 41,
        "start_date": date(2023, 12, 4),
        "weeks": 4,
        "metadata": {},
    }
    with pytest.raises(ConflictError) as conflict:
        service.start_episode(start_date=date(2024, 1, 1))
    assert conflict.value.code == "active_legacy_plan_conflict"

    store.active_plan = None
    service.start_episode(start_date=date(2024, 1, 1))
    with pytest.raises(ConflictError) as manual:
        service.ensure_legacy_generation_allowed(generation_date=date(2024, 1, 8))
    assert manual.value.code == "active_strength_episode"


@pytest.mark.parametrize("other_owner", [None, 77])
def test_unrelated_active_plan_neither_blocks_start_nor_drives_retry(other_owner) -> None:
    service, _, plan_service, store = _service()
    other_plan = {
        "id": 900,
        "start_date": date(2024, 1, 1),
        "weeks": 4,
        "is_active": True,
        "profile_id": other_owner,
        "metadata": {},
    }
    store.active_plan = other_plan

    started = service.start_episode(start_date=date(2024, 1, 1))
    assert started.created is True
    assert started.state.episode.profile_id == 41
    assert plan_service.test_calls == [date(2024, 1, 1)]

    store.active_plan = other_plan
    retried = service.start_episode(start_date=date(2024, 1, 1))
    assert retried.created is False
    assert retried.plan_id == started.plan_id
    assert plan_service.test_calls == [date(2024, 1, 1)]


@pytest.mark.parametrize("owner", [None, 77])
def test_stage_metadata_candidate_cannot_replace_persisted_plan_ownership(
    owner: int | None,
) -> None:
    service, repository, plan_service, store = _service()
    repository.fail_link_once_for_ordinal = 0

    with pytest.raises(ConflictError, match="simulated link interruption"):
        service.start_episode(start_date=date(2024, 1, 1))
    candidate = store.plans[-1]
    candidate["profile_id"] = owner
    store.active_plan = candidate

    with pytest.raises(ConflictError) as conflict:
        service.start_episode(start_date=date(2024, 1, 1))

    assert conflict.value.code == "strength_stage_plan_owner_conflict"
    assert plan_service.test_calls == [date(2024, 1, 1)]


def test_exact_profile_plan_missing_does_not_fall_back_to_legacy() -> None:
    service, _, _, store = _service()
    service.start_episode(start_date=date(2024, 1, 1))
    for plan in store.plans:
        plan["is_active"] = False
    store.active_plan = {
        "id": 9,
        "start_date": date(2024, 1, 1),
        "weeks": 1,
        "is_active": True,
        "profile_id": None,
        "metadata": {},
    }

    with pytest.raises(ConflictError) as conflict:
        service.rollover_active_episode(
            reference_date=date(2024, 1, 7),
            next_stage_start=date(2024, 1, 8),
        )

    assert conflict.value.code == "strength_episode_active_plan_conflict"


def test_missing_assignment_and_active_plan_disagreement_fail_explicitly() -> None:
    service, repository, _, store = _service()
    started = service.start_episode(start_date=date(2024, 1, 1))
    repository.states[started.state.episode.id] = replace(
        started.state,
        assignments=started.state.assignments[:-1],
    )

    with pytest.raises(ConflictError) as missing:
        service.get_active_state(generation_date=date(2024, 1, 2))
    assert missing.value.code == "missing_strength_slot_assignment"

    repository.states[started.state.episode.id] = started.state
    store.active_plan = {
        "id": 999,
        "start_date": date(2024, 1, 1),
        "weeks": 4,
        "metadata": {},
    }
    with pytest.raises(ConflictError) as disagreement:
        service.transition_required(
            active_plan=store.active_plan,
            reference_date=date(2024, 1, 7),
        )
    assert disagreement.value.code == "strength_episode_active_plan_conflict"


def test_block_generation_requires_authoritatively_linked_assessment_plan() -> None:
    service, repository, _, _ = _service()
    started = service.start_episode(start_date=date(2024, 1, 1))
    stages = list(started.state.stages)
    stages[0] = replace(stages[0], generated_training_plan_id=None)
    repository.states[started.state.episode.id] = replace(
        started.state,
        stages=tuple(stages),
    )

    with pytest.raises(ConflictError) as missing:
        service.rollover_active_episode(
            reference_date=date(2024, 1, 7),
            next_stage_start=date(2024, 1, 8),
        )

    assert missing.value.code == "strength_assessment_plan_required"
