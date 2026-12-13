from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date

import pytest

from pete_e.domain.strength_programme import (
    PETE_531_STRENGTH_TEMPLATE,
    CalendarStrengthStageTransitionPolicy,
    StrengthEpisodeStage,
    StrengthStageKind,
    StrengthStageStatus,
)


def test_strength_template_is_immutable_and_exact() -> None:
    template = PETE_531_STRENGTH_TEMPLATE

    assert template.key == "pete-531-strength"
    assert template.version == 1
    assert template.duration_weeks == 13
    assert tuple(stage.ordinal for stage in template.stages) == (0, 1, 2, 3)
    assert tuple(stage.duration_weeks for stage in template.stages) == (1, 4, 4, 4)
    assert tuple(stage.block_number for stage in template.stages) == (None, 1, 2, 3)
    assert len(template.slots) == 12
    assert {slot.key for slot in template.slots} == {
        f"{lift}.{slot}"
        for lift in ("bench", "squat", "ohp", "deadlift")
        for slot in ("assistance.1", "assistance.2", "core")
    }
    assert all("wger" not in slot.key.lower() for slot in template.slots)

    with pytest.raises(FrozenInstanceError):
        template.version = 2  # type: ignore[misc]


def test_template_planned_stage_dates_are_calendar_based() -> None:
    start = date(2026, 9, 7)
    template = PETE_531_STRENGTH_TEMPLATE

    assert tuple(
        template.planned_stage_start(start, ordinal) for ordinal in range(4)
    ) == (
        date(2026, 9, 7),
        date(2026, 9, 14),
        date(2026, 10, 12),
        date(2026, 11, 9),
    )


def test_calendar_transition_policy_preserves_existing_sunday_semantics() -> None:
    policy = CalendarStrengthStageTransitionPolicy()
    stage = StrengthEpisodeStage(
        id=1,
        episode_id=1,
        ordinal=2,
        kind=StrengthStageKind.FIVE_THREE_ONE_BLOCK,
        block_number=2,
        planned_start_date=date(2026, 9, 7),
        duration_weeks=4,
        status=StrengthStageStatus.ACTIVE,
        generated_training_plan_id=9,
    )

    assert policy.is_eligible(stage, date(2026, 9, 27)) is False
    assert policy.is_eligible(stage, date(2026, 10, 3)) is False
    assert policy.is_eligible(stage, date(2026, 10, 4)) is True
