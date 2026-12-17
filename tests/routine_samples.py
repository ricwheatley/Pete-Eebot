"""Exercise retained routine and mapper code without a production block writer."""

from pete_e.application.composition import provide_plan_generation_context_assembler
from pete_e.domain.performance_targets import prepare_generated
from pete_e.domain.prescription_validation import validate_plan_prescriptions
from pete_e.infrastructure.mappers import PlanMapper


def sample_weeks(factory, start_date, training_maxes, **kwargs):
    weeks = []
    traces = {}
    for number in (1, 2, 3, 4):
        week = factory.assemble_week(
            start_date, training_maxes, week_num=number, **kwargs
        )
        metadata = week.pop("metadata")
        traces.update(metadata["plan_decision_trace"])
        weeks.append(week)
    return {
        "start_date": start_date,
        "weeks": len(weeks),
        "plan_weeks": weeks,
        "metadata": {**metadata, "plan_decision_trace": traces},
    }


def save_sample(dal, profile_id, sample):
    prepare_generated(sample, dal, profile_id)
    mapper = PlanMapper()
    plan = mapper.from_dict(sample)
    validate_plan_prescriptions(plan)
    return dal.save_full_plan_for_profile(
        profile_id, mapper.to_persistence_payload(plan)
    )


def seed_routines(factory, dal, profile_id, start):
    context = provide_plan_generation_context_assembler(dal=dal).assemble(
        generation_date=start
    )
    assert context.athlete_ref.profile_id == profile_id
    sample = sample_weeks(
        factory,
        start,
        context.copy_training_maxes(),
        profile_id=profile_id,
        snapshot=context,
    )
    return save_sample(dal, profile_id, sample)
