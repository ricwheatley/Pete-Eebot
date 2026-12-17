"""Fixed synthetic historical rows for mapper, ownership and safety checks."""

from copy import deepcopy

from pete_e.domain.performance_targets import snapshot
from pete_e.domain.prescription_validation import validate_plan_prescriptions
from pete_e.infrastructure.mappers import PlanMapper


def save_sample(dal, profile_id, sample):
    mapper = PlanMapper()
    plan = mapper.from_dict(sample)
    validate_plan_prescriptions(plan)
    return dal.save_full_plan_for_profile(
        profile_id, mapper.to_persistence_payload(plan)
    )


def seed_routines(
    dal, profile_id, start, *, trace=None, bench=85, seconds=None, kg=None
):
    """Store known sample values. Nothing is inferred from goals or readiness."""
    rows = []
    if seconds is not None:
        rules = dal.get_exercise_performance_metadata([801, 802])
        rows = [
            dict(
                day_of_week=1,
                exercise_id=801,
                sets=3,
                reps=None,
                is_cardio=False,
                details=dict(
                    rest_group="core",
                    duration_seconds=seconds,
                    performance=snapshot(rules[801]),
                ),
            ),
            dict(
                day_of_week=1,
                exercise_id=802,
                sets=3,
                reps=10,
                is_cardio=False,
                target_weight_kg=kg,
                details=dict(performance=snapshot(rules[802])),
            ),
        ]
    weeks = []
    traces = {}
    for number, warmups in ((1, 3), (2, 3), (3, 3), (4, 0)):
        workouts = []
        for day, exercise in ((1, 73), (2, 615), (4, 566), (5, 184)):
            for group in ["warmup"] * warmups + ["main"] * 3:
                workouts.append(
                    dict(
                        day_of_week=day,
                        exercise_id=exercise,
                        sets=1,
                        reps=5,
                        is_cardio=False,
                        target_weight_kg=bench if exercise == 73 else 80,
                        details=dict(rest_group=group),
                    )
                )
        weeks.append(dict(week_number=number, workouts=workouts + deepcopy(rows)))
        if trace:
            traces[str(number)] = [dict(deepcopy(trace), week_number=number)]
    return save_sample(
        dal,
        profile_id,
        dict(
            start_date=start,
            weeks=4,
            plan_weeks=weeks,
            metadata=dict(plan_decision_trace=traces),
        ),
    )
