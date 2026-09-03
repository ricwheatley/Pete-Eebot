from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from pete_e.application.exceptions import ConflictError
from pete_e.application.orchestrator import Orchestrator, WeeklyCalibrationResult
from pete_e.application.strength_programme import StrengthStagePlanResult
from tests.di_utils import build_stub_container


class Dal:
    def __init__(self, active_plan):
        self.active_plan = active_plan
        self.legacy_reads = 0
        self.profile_reads: list[int] = []

    def get_active_plan(self):
        self.legacy_reads += 1
        return self.active_plan

    def get_active_plan_for_profile(self, profile_id: int):
        self.profile_reads.append(profile_id)
        if self.active_plan and self.active_plan.get("profile_id") == profile_id:
            return self.active_plan
        return None

    def close(self):
        return None


def test_weekly_orchestration_routes_managed_episode_away_from_legacy_rollover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active_plan = {
        "id": 10,
        "start_date": date(2024, 1, 1),
        "weeks": 1,
        "profile_id": 41,
        "metadata": {
            "strength_lifecycle": {
                "episode_id": 1,
                "stage_id": 10,
                "stage_ordinal": 0,
            }
        },
    }
    events: list[tuple[str, object]] = []
    plan_service = SimpleNamespace(
        create_next_plan_for_cycle=lambda **kwargs: events.append(("legacy", kwargs))
        or 999
    )
    export_service = SimpleNamespace(
        export_plan_week=lambda **kwargs: events.append(("export", kwargs))
    )

    class Lifecycle:
        def get_active_state(self, *, generation_date):
            events.append(("state", generation_date))
            return SimpleNamespace(
                active=True,
                episode=SimpleNamespace(profile_id=41),
            )

        def transition_required(self, *, active_plan, reference_date):
            events.append(("transition", (active_plan["id"], reference_date)))
            return True

        def rollover_active_episode(self, *, reference_date, next_stage_start):
            events.append(("rollover", (reference_date, next_stage_start)))
            return StrengthStagePlanResult(
                plan_id=11,
                state=SimpleNamespace(),  # type: ignore[arg-type]
                created=True,
            )

    dal = Dal(active_plan)
    container = build_stub_container(
        dal=dal,
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=export_service,
    )
    orchestrator = Orchestrator(
        container=container,
        strength_programme_service=Lifecycle(),  # type: ignore[arg-type]
    )
    calibration_calls: list[tuple[date, dict[str, object]]] = []
    monkeypatch.setattr(
        orchestrator,
        "run_weekly_calibration",
        lambda reference_date, **kwargs: calibration_calls.append(
            (reference_date, kwargs)
        )
        or WeeklyCalibrationResult(message="ok", validation=None),
    )

    result = orchestrator.run_end_to_end_week(date(2024, 1, 7))

    assert result.rollover_triggered is True
    assert result.rollover.plan_id == 11
    assert dal.profile_reads == [41]
    assert dal.legacy_reads == 0
    assert calibration_calls == [(date(2024, 1, 7), {"profile_id": 41})]
    assert not any(event[0] == "legacy" for event in events)
    assert ("rollover", (date(2024, 1, 7), date(2024, 1, 8))) in events
    assert any(
        event[0] == "export" and event[1]["plan_id"] == 11 for event in events
    )


def test_lets_begin_uses_lifecycle_start_and_manual_plan_checks_conflict() -> None:
    events: list[tuple[str, object]] = []

    class Lifecycle:
        def start_episode(self, *, start_date):
            events.append(("start", start_date))
            return StrengthStagePlanResult(
                plan_id=22,
                state=SimpleNamespace(),  # type: ignore[arg-type]
                created=True,
            )

        def ensure_legacy_generation_allowed(self, *, generation_date):
            events.append(("guard", generation_date))
            raise ConflictError("managed episode active", code="active_strength_episode")

    plan_service = SimpleNamespace(
        create_and_persist_strength_test_week=lambda start_date: events.append(
            ("legacy-test", start_date)
        )
        or 999,
        create_next_plan_for_cycle=lambda **kwargs: events.append(
            ("legacy-plan", kwargs)
        )
        or 999,
    )
    container = build_stub_container(
        dal=Dal(None),
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=SimpleNamespace(
            export_plan_week=lambda **kwargs: events.append(("export", kwargs))
        ),
    )
    orchestrator = Orchestrator(
        container=container,
        strength_programme_service=Lifecycle(),  # type: ignore[arg-type]
    )

    assert orchestrator.generate_strength_test_week(date(2024, 1, 1)) is True
    assert ("start", date(2024, 1, 1)) in events
    assert not any(event[0] == "legacy-test" for event in events)

    with pytest.raises(ConflictError) as conflict:
        orchestrator.generate_and_deploy_next_plan(date(2024, 1, 8))
    assert conflict.value.code == "active_strength_episode"
    assert not any(event[0] == "legacy-plan" for event in events)
