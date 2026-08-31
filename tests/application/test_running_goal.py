"""Tests for canonical profile-scoped running-goal resolution."""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from pete_e.application.running_goal import RunningGoalResolver
from pete_e.domain.plan_generation_context import AthleteReference, PlanGenerationSource
from pete_e.domain.running_planner import RunningGoal


SETTINGS_GOAL = RunningGoal(
    target_race="marathon",
    race_date=date(2027, 4, 18),
    target_time="03:30:00",
    weight_loss_target_kg=12.0,
)


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        RUNNING_TARGET_RACE=SETTINGS_GOAL.target_race,
        RUNNING_RACE_DATE=SETTINGS_GOAL.race_date,
        RUNNING_TARGET_TIME=SETTINGS_GOAL.target_time,
        RUNNING_WEIGHT_LOSS_TARGET_KG=SETTINGS_GOAL.weight_loss_target_kg,
    )


class RecordingRepository:
    def __init__(self, goals: dict[int, RunningGoal]) -> None:
        self.goals = goals
        self.reads: list[int] = []

    def get_for_profile(self, profile_id: int) -> RunningGoal | None:
        self.reads.append(profile_id)
        return self.goals.get(profile_id)


def test_persisted_profile_goal_wins_as_one_complete_record() -> None:
    persisted = RunningGoal(
        target_race="10k",
        race_date=None,
        target_time="00:42:00",
        weight_loss_target_kg=None,
    )
    repository = RecordingRepository({41: persisted})

    resolved = RunningGoalResolver(
        settings_source=_settings(), repository=repository
    ).resolve(AthleteReference(profile_id=41, profile_slug="athlete"))

    assert resolved.running_goal == persisted
    assert resolved.provenance.source is PlanGenerationSource.PERSISTED_RUNNING_GOAL
    assert resolved.provenance.record_count == 1
    assert repository.reads == [41]


def test_all_nullable_persisted_fields_remain_authoritative() -> None:
    repository = RecordingRepository({41: RunningGoal()})

    resolved = RunningGoalResolver(
        settings_source=_settings(), repository=repository
    ).resolve(AthleteReference(profile_id=41, profile_slug="athlete"))

    assert resolved.running_goal == RunningGoal()
    assert resolved.provenance.source is PlanGenerationSource.PERSISTED_RUNNING_GOAL


def test_missing_row_falls_back_to_the_exact_complete_settings_goal() -> None:
    repository = RecordingRepository({})

    resolved = RunningGoalResolver(
        settings_source=_settings(), repository=repository
    ).resolve(AthleteReference(profile_id=41, profile_slug="athlete"))

    assert resolved.running_goal == SETTINGS_GOAL
    assert resolved.provenance.source is PlanGenerationSource.LEGACY_SETTINGS
    assert resolved.provenance.record_count == 0
    assert "no persisted" in resolved.provenance.detail
    assert repository.reads == [41]


def test_absent_profile_id_uses_legacy_fallback_without_repository_access() -> None:
    repository = RecordingRepository({41: RunningGoal(target_race="5k")})

    resolved = RunningGoalResolver(
        settings_source=_settings(), repository=repository
    ).resolve(AthleteReference(profile_id=None, profile_slug="settings-athlete"))

    assert resolved.running_goal == SETTINGS_GOAL
    assert resolved.provenance.source is PlanGenerationSource.LEGACY_SETTINGS
    assert "no persisted ID" in resolved.provenance.detail
    assert repository.reads == []


def test_unavailable_repository_uses_legacy_fallback() -> None:
    resolved = RunningGoalResolver(settings_source=_settings()).resolve(
        AthleteReference(profile_id=41, profile_slug="athlete")
    )

    assert resolved.running_goal == SETTINGS_GOAL
    assert resolved.provenance.source is PlanGenerationSource.LEGACY_SETTINGS
    assert "repository is unavailable" in resolved.provenance.detail


def test_repository_failure_is_not_misreported_as_a_missing_row() -> None:
    class FailingRepository:
        def get_for_profile(self, profile_id: int) -> RunningGoal | None:
            raise RuntimeError(f"read failed for {profile_id}")

    resolver = RunningGoalResolver(
        settings_source=_settings(), repository=FailingRepository()
    )

    with pytest.raises(RuntimeError, match="read failed for 41"):
        resolver.resolve(AthleteReference(profile_id=41, profile_slug="athlete"))


def test_running_goal_boundary_has_no_infrastructure_or_global_config_import() -> None:
    module = Path("pete_e/application/running_goal.py")
    tree = ast.parse(module.read_text(encoding="utf-8"))
    imports = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    }

    assert not {
        name
        for name in imports
        if name == "pete_e.config" or name.startswith("pete_e.infrastructure")
    }
