"""R4A regression boundary. New episodes and max updates have no runtime writer."""

from datetime import date
from inspect import signature
from pathlib import Path
import re

import pytest

from pete_e.application import composition
from pete_e.application.exceptions import ConflictError
from pete_e.application.orchestrator import Orchestrator
from pete_e.application.profile_command_dispatch import execute_saved
from pete_e.domain.command_target import CommandTarget, target_scope
from pete_e.domain.plan_factory import PlanFactory
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.strength_programme_repository import (
    PostgresStrengthProgrammeRepository,
)
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
)
from tests.di_utils import build_stub_container


def test_daily_and_weekly_messages_need_no_programme_services():
    assert {"plan_service", "cycle_service", "strength_programme_service"}.isdisjoint(
        signature(Orchestrator).parameters
    )
    for provider in (
        "provide_plan_service",
        "provide_strength_programme_episode_service",
        "provide_cycle_service",
    ):
        assert not hasattr(composition, provider)
    orchestrator = Orchestrator(container=build_stub_container(dal=object()))
    assert callable(orchestrator.build_daily_summary_message)
    assert callable(orchestrator.build_weekly_plan_message)
    for name in (
        "plan_generation_service",
        "strength_programme_service",
        "cycle_rollover_workflow",
        "run_end_to_end_week",
        "run_cycle_rollover",
        "generate_and_deploy_next_plan",
        "generate_strength_test_week",
    ):
        assert not hasattr(orchestrator, name)


@pytest.mark.parametrize(
    "operation",
    [
        "plan",
        "generate_plan",
        "lets-begin",
        "strength_assessment",
        "strength_test_week",
        "sunday_review",
        "cycle_rollover",
        "repair-plan-targets",
    ],
)
def test_historical_requests_are_denied_before_loading_any_collaborators(
    operation, monkeypatch
):
    def unexpected(*args, **kwargs):
        pytest.fail("Retired request attempted to construct an orchestrator")

    monkeypatch.setattr(Orchestrator, "__init__", unexpected)
    request = CommandTarget(
        "synthetic", 20, {}, operation, {}, "Europe/London", date(2026, 5, 31), {}, ()
    )
    with target_scope(request), pytest.raises(ConflictError) as error:
        execute_saved(request)
    assert error.value.code == "programming_retired"


def test_removed_writer_interfaces_and_retained_evidence():
    assert callable(PostgresDal.get_latest_training_maxes_for_profile)
    assert callable(PostgresDal.get_plan_decision_trace_for_profile)
    assert callable(PostgresStrengthProgrammeRepository.get_for_profile)
    assert callable(PostgresWgerEvidenceRepository.latest_training_max_rows)
    for service, names in (
        (
            PostgresDal,
            (
                "upsert_training_max",
                "upsert_profile_training_max",
                "insert_strength_test_result",
                "insert_profile_strength_test_result",
                "persist_managed_strength_assessment",
            ),
        ),
        (PostgresWgerEvidenceRepository, ("save_assessment",)),
        (
            PostgresStrengthProgrammeRepository,
            ("create_episode", "link_stage_plan", "complete_and_create_successor"),
        ),
        (
            PlanFactory,
            (
                "create_531_block_plan",
                "create_unified_531_block_plan",
                "create_strength_test_plan",
            ),
        ),
    ):
        assert set(names).isdisjoint(dir(service))


def test_no_runtime_sql_writers_for_retained_strength_history():
    # SQL migrations, including R3, have a different audited execution path.
    write = re.compile(
        r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE(?:\s+TABLE)?)\s+"
        r'(?:"?public"?\.)?"?(?:training_max|strength_test_result|strength_programme_episodes|'
        r"strength_episode_stages|strength_slot_assignments|wger_strength_assessments|"
        r"wger_strength_assessment_inputs)\b",
        re.I,
    )
    root = Path(__file__).resolve().parents[1]
    assert not [
        str(path.relative_to(root))
        for package in ("pete_e", "scripts")
        for path in (root / package).rglob("*.py")
        if write.search(path.read_text(encoding="utf-8"))
    ]
