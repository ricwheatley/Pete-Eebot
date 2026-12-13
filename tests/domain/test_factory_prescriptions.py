"""Exercise actual 5/3/1 rows and RunningPlanner templates at the coordinator seam."""

from datetime import date, timedelta

import pytest

from pete_e.domain import schedule_rules as rules
from pete_e.domain.plan_factory import PlanFactory
from pete_e.domain.unified_load_coordinator import (
    GlobalTrainingContext,
    SessionConstraintSet,
    UnifiedLoadCoordinator,
    WeeklyStressBudget,
)
from tests.test_plan_generation_input_characterization import (
    CharacterizationDal,
    TRAINING_MAXES,
)

START = date(2026, 5, 4)


def test_factory_projects_real_quality_and_assistance_without_reusing_trace():
    factory = PlanFactory(CharacterizationDal())
    runs = [
        dict(date=START - timedelta(days=i), distance_km=15) for i in range(1, 90, 3)
    ]
    plan = factory.create_unified_531_block_plan(
        START, TRAINING_MAXES, recent_runs=runs
    )
    for week in plan["plan_weeks"]:
        number = week["week_number"]
        rows = week["workouts"]
        trace = plan["metadata"]["plan_decision_trace"][str(number)]
        stages = {item["stage"]: item["payload"] for item in trace}
        assert stages["assemble_context"]["goal_phase"] == (
            "deload" if number == 4 else "build"
        )
        assert stages["generate_candidates"]["strength_count"] == 4
        assert stages["generate_candidates"]["run_count"] == 5
        assert stages["finalize_week"]["session_count"] == 4 + sum(
            r["exercise_id"] == rules.RUN_CARDIO_EXERCISE_ID for r in rows
        )
        changes = stages["finalize_week"]["prescription_changes"]
        for day, lift in rules.MAIN_LIFT_BY_DOW.items():
            main = [r for r in rows if r["exercise_id"] == lift]
            assert [r["percent_1rm"] for r in main] == [
                item["percent"] for item in rules.get_main_set_scheme(number)
            ]
            assistance = [
                r
                for r in rows
                if r["day_of_week"] == day
                and r["exercise_id"]
                in CharacterizationDal().get_assistance_pool_for(lift)
                and r.get("rir_cue") == 2
                and not r.get("percent_1rm")
            ]
            assert [r["sets"] for r in assistance] == [
                2 if day in (2, 5) or number == 4 else 3
            ] * 2
        run = next(r for r in rows if r["day_of_week"] == 4 and r["exercise_id"] == 530)
        if number == 4:
            assert run["details"] == rules.quality_tempo_details()
            assert changes == []
        else:
            assert run["details"] == rules.steady_run_details()
            assert run["comment"] == "Steady run"
            assert (
                len(
                    [
                        c
                        for c in changes
                        if c.get("previous_sets") == 3 and c["sets"] == 2
                    ]
                )
                == 4
            )
            assert {
                "day": 4,
                "previous_type": "tempo" if number == 2 else "intervals",
                "session_type": "steady",
            } in changes

    sparse = factory.create_unified_531_block_plan(START, TRAINING_MAXES)
    trace = sparse["metadata"]["plan_decision_trace"]["1"]
    assert [t["stage"] for t in trace].count("assemble_context") == 1
    assert trace[-1]["payload"]["prescription_changes"] == []
    assert (
        trace[0]["payload"]["load_fallback"]
        and trace[0]["payload"]["readiness_fallback"]
    )


@pytest.mark.parametrize(
    ("details", "kind", "quality", "stress"),
    [
        (rules.quality_intervals_details(), "run", "high", 6),
        (rules.quality_tempo_details(), "run", "high", 6),
        (rules.steady_run_details(), "run", "moderate", 4),
        (rules.easy_run_details(), "run", "easy", 4),
        (rules.long_run_details(distance_km=9), "long_run", "easy", 7),
        (rules.long_run_details(distance_km=10), "long_run", "easy", 8),
    ],
)
def test_run_conversion_uses_structure_not_words(details, kind, quality, stress):
    candidate = PlanFactory._run_candidate_from_workout(
        dict(day_of_week=4, comment="Quality aerobic long run", details=details)
    )
    assert (candidate["session_type"], candidate["quality"], candidate["stress"]) == (
        kind,
        quality,
        stress,
    )


def test_reserve_required_sessions_before_early_optional_and_spacing():
    coordinator = UnifiedLoadCoordinator()
    required = [
        dict(
            day_of_week=5,
            session_type="strength",
            lift="squat",
            intensity_tag="heavy_top_set",
            stress=7,
        ),
        dict(
            day_of_week=4,
            session_type="run",
            quality="moderate",
            required=True,
            stress=6,
        ),
    ]
    optional = dict(day_of_week=1, session_type="run", optional=True, stress=3)
    for cap, maximum in [(1, 100), (9, 14)]:
        context = GlobalTrainingContext(START, 1, 0.9, 80, SessionConstraintSet(cap, 1))
        feasible = coordinator.apply_constraints(context, [optional, *required])
        assert (
            coordinator.finalize_week(
                context, feasible, WeeklyStressBudget(10, 0, maximum)
            )
            == required[::-1]
        )


def test_retained_cutoff_anchors_running_durability_for_both_generators():
    from dataclasses import replace
    from tests.application.test_plan_generation_context import _test_context

    factory = PlanFactory(CharacterizationDal())
    ctx = _test_context()
    cutoff = ctx.observation_cutoff
    runs = [
        dict(date=cutoff - timedelta(days=i), distance_km=15, duration_sec=3600)
        for i in range(0, 28, 3)
    ]
    ctx = replace(
        ctx,
        generation_date=cutoff + timedelta(days=35),
        command_day=cutoff + timedelta(days=1),
        selection="command",
        command_id="retained",
        recent_running_observations=tuple(runs),
    )
    block = factory.create_unified_531_block_plan(
        ctx.generation_date,
        ctx.copy_training_maxes(),
        snapshot=ctx,
        profile_id=ctx.athlete_ref.profile_id,
    )
    assessment = factory.create_strength_test_plan(
        ctx.generation_date,
        ctx.copy_training_maxes(),
        recent_runs=runs,
        observation_cutoff=cutoff,
    )
    for plan, expected in [(block, "steady"), (assessment, "intervals")]:
        rows = plan["plan_weeks"][0]["workouts"]
        assert any(r.get("details", {}).get("session_type") == expected for r in rows)
        assert plan["start_date"] == ctx.generation_date


@pytest.mark.parametrize("check", ["sets", "intensity"])
def test_week_one_effective_prescription(check):
    """Runs unchanged on 17a so failures expose the actual nested prescription."""
    dal = CharacterizationDal()
    plan = PlanFactory(dal).create_unified_531_block_plan(
        START,
        TRAINING_MAXES,
        recent_runs=[
            dict(date=START - timedelta(days=i), distance_km=15)
            for i in range(1, 90, 3)
        ],
    )
    rows = plan["plan_weeks"][0]["workouts"]
    if check == "sets":
        assistance = dal.get_assistance_pool_for(rules.SQUAT_ID)
        assert sum(row["sets"] for row in rows if row["exercise_id"] in assistance) == 4
    else:
        assert any(
            event["stage"] == "constraint_heavy_strength_run_quality"
            for event in plan["metadata"]["plan_decision_trace"]["1"]
        )
        run = next(
            r
            for r in rows
            if r["day_of_week"] == 4
            and r["exercise_id"] == rules.RUN_CARDIO_EXERCISE_ID
        )
        assert run["details"]["session_type"] == "steady"
