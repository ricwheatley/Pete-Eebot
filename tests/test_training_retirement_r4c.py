"""R4C removes planner wiring while retaining scoped historical access."""

from importlib.util import find_spec
from pathlib import Path
import re

import pytest

from pete_e.application import composition
from pete_e.application.strength_completion import StrengthCompletionService
from pete_e.domain import strength_programme
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.strength_completion_repository import (
    StrengthCompletionRepository,
)
from pete_e.infrastructure.strength_programme_repository import (
    PostgresStrengthProgrammeRepository,
)

pytestmark = pytest.mark.contract


def test_no_programming_registration_or_catalogue_seeding():
    for module in (
        "pete_e.application.plan_duration",
        "pete_e.domain.planner_flags",
        "pete_e.domain.strength_difficulty",
    ):
        assert find_spec(module) is None
    assert not hasattr(composition, "provide_plan_generation_context_assembler")
    assert not hasattr(strength_programme, "PETE_531_STRENGTH_TEMPLATE")
    assert {
        "get_exercise_difficulty_cap",
        "seed_main_lifts",
        "seed_main_lifts_and_assistance",
        "seed_core_pool",
        "seed_exercise_programming_metadata",
        "seed_default_exercise_programming_metadata",
    }.isdisjoint(dir(PostgresDal))
    assert callable(PostgresStrengthProgrammeRepository._stage_from_row)


def test_completion_reporting_cannot_unlock_training():
    for layer in (StrengthCompletionService, StrengthCompletionRepository):
        assert callable(layer.record) and callable(layer.review)
        assert {"reassess", "difficulty"}.isdisjoint(dir(layer))


def test_historical_difficulty_and_exercise_metadata_have_no_runtime_writers():
    root = Path(__file__).resolve().parents[1]
    write = re.compile(
        r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE(?:\s+TABLE)?)\s+"
        r'(?:"?public"?\.)?"?(?:strength_difficulty_grants|strength_difficulty_current|'
        r"exercise_programming_metadata|exercise_difficulty_unlock_state)\b",
        re.I,
    )
    assert not [
        path.relative_to(root)
        for package in ("pete_e", "scripts")
        for path in (root / package).rglob("*.py")
        if write.search(path.read_text(encoding="utf-8"))
    ]
