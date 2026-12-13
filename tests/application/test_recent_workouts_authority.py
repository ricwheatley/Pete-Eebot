from datetime import date

import pytest

from pete_e.application.api_services import MetricsService
from pete_e.application.exceptions import ForbiddenError, NotFoundError
from pete_e.application.profile_service import (
    ProfileService,
    require_global_command,
    require_global_read,
)
from pete_e.domain.auth import (
    AuthenticatedPrincipal,
    GLOBAL_COMMAND_SCOPE,
    ROLE_OPERATOR,
    ROLE_OWNER,
)
from pete_e.domain.profile import UserProfile
from tests.application.test_profile_service import ProfileRepo, _principal, _machine


class WorkoutDal:
    def __init__(self):
        self.calls = []
        self.fail = False

    def get_recent_running_workouts_for_profile(self, profile_id, *, days, end_date):
        self.calls.append((profile_id, days, end_date))
        if self.fail:
            raise RuntimeError("scoped source offline")
        return [{"workout_id": f"run-{profile_id}", "workout_date": end_date}]

    def get_recent_running_workouts(self, **kwargs):
        pytest.fail("unrestricted running read")

    def get_recent_strength_workouts(self, **kwargs):
        pytest.fail("unrestricted strength read")


@pytest.mark.parametrize(
    "status", ["available", "partial", "empty", "unsupported", "unavailable", "stale"]
)
def test_strength_restoration_keeps_authority_window_and_availability(context, status):
    service, dal, _ = context
    calls = []
    workouts = (
        [{"exercise_id": 73, "volume_kg": None}]
        if status in {"available", "partial"}
        else []
    )

    def facts(profile_id, *, start_date, end_date):
        calls.append((profile_id, start_date, end_date))
        return {
            "profile_id": profile_id,
            "start_date": start_date,
            "end_date": end_date,
            "timezone": "Europe/London",
            "status": status,
            "load_status": "partial" if workouts else status,
            "workouts": workouts,
            "connection_id": "synthetic-owned-source",
        }

    dal.get_strength_facts_for_profile = facts
    result = service.recent_workouts(7, "2026-09-07", principal=_principal())
    assert calls == [(10, date(2026, 9, 1), date(2026, 9, 7))]
    assert result["strength"] == workouts
    assert result["data_quality"]["strength_status"] == status
    assert result["strength_evidence"]["connection_id"] == "synthetic-owned-source"
    with pytest.raises(NotFoundError):
        service.recent_workouts(principal=_principal(), profile_slug="bob")
    assert len(calls) == 1


def test_scoped_strength_failure_and_missing_tm_port_never_fall_back(context):
    service, dal, _ = context

    def fail(*args, **kwargs):
        raise OSError("source unavailable")

    dal.get_strength_facts_for_profile = fail
    dal.get_latest_training_maxes = lambda: pytest.fail("global TM fallback")
    dal.get_latest_training_max_date = lambda: pytest.fail("global TM date fallback")
    result = service.recent_workouts(principal=_principal())
    assert result["strength"] == []
    assert result["data_quality"]["strength_status"] == "unavailable"
    assert service._latest_training_maxes(10) == {}
    assert service._latest_training_max_date(10) is None


@pytest.fixture()
def context():
    repo = ProfileRepo()
    repo.profiles = {
        "alice": UserProfile(
            id=10, slug="alice", display_name="Alice", is_default=True
        ),
        "bob": UserProfile(id=20, slug="bob", display_name="Bob"),
    }
    repo.user_profiles = {7: ["alice"], 8: ["bob"]}
    dal = WorkoutDal()
    return MetricsService(dal, profile_service=ProfileService(repo)), dal, repo


@pytest.mark.parametrize(
    ("principal", "slug", "expected"),
    [
        (_principal(), None, 10),
        (_principal(8, roles=(ROLE_OPERATOR,)), None, 20),
        (_principal(), "alice", 10),
        (_principal(roles=(ROLE_OWNER,)), "bob", 20),
        (_machine(), "bob", 20),
    ],
)
def test_application_authorizes_before_scoped_read(context, principal, slug, expected):
    service, dal, _ = context
    result = service.recent_workouts(
        200, "2026-09-06", principal=principal, profile_slug=slug
    )
    assert dal.calls == [(expected, 90, date(2026, 9, 6))]
    assert result["running"] == [
        {"workout_id": f"run-{expected}", "workout_date": "2026-09-06"}
    ]
    assert result["strength"] == []
    assert result["data_quality"]["strength_available"] is False
    assert result["data_quality"]["strength_status"] == "unavailable"
    assert (
        result["data_quality"]["strength_reason"]
        == "profile_scoped_evidence_not_available"
    )


@pytest.mark.parametrize("slug", ["bob", "missing", None])
def test_unassigned_missing_and_omitted_profile_fail_without_reads(context, slug):
    service, dal, _ = context
    with pytest.raises(NotFoundError) as error:
        service.recent_workouts(
            principal=_principal(99, roles=(ROLE_OPERATOR,)), profile_slug=slug
        )
    assert (error.value.code, error.value.message) == (
        "profile_not_found",
        "Profile not found.",
    )
    assert dal.calls == []


def test_assignment_does_not_authorize_other_profile_or_missing_principal(context):
    service, dal, _ = context
    with pytest.raises(NotFoundError):
        service.recent_workouts(principal=_principal(), profile_slug="bob")
    with pytest.raises(TypeError):
        service.recent_workouts()
    assert dal.calls == []


def test_settings_only_global_reader_passes_null_lane_and_never_global_query():
    dal = WorkoutDal()
    result = MetricsService(dal).recent_workouts(principal=_machine())
    assert dal.calls[0][0] is None
    assert result["strength"] == []
    with pytest.raises(NotFoundError):
        MetricsService(dal).recent_workouts(principal=_principal())


def test_failure_and_missing_scoped_reader_are_unavailable_without_fallback(context):
    service, dal, _ = context
    dal.fail = True
    result = service.recent_workouts(principal=_principal())
    assert result["running"] == []
    assert result["data_quality"]["running_status"] == "unavailable"
    dal.get_recent_running_workouts_for_profile = None
    result = service.recent_workouts(principal=_principal())
    assert result["data_quality"]["running_status"] == "unavailable"


def test_empty_scoped_history_is_distinct_from_unavailable(context):
    service, dal, _ = context
    dal.get_recent_running_workouts_for_profile = lambda *a, **kw: []
    assert (
        service.recent_workouts(principal=_principal())["data_quality"][
            "running_status"
        ]
        == "empty"
    )


def test_global_read_is_not_global_command_authority():
    require_global_read(_machine())
    with pytest.raises(ForbiddenError, match="Global command"):
        require_global_command(_machine())
    with pytest.raises(ForbiddenError, match="Global read"):
        require_global_read(_principal(roles=(ROLE_OPERATOR,)))
    require_global_command(_principal(roles=(ROLE_OWNER,)))
    require_global_command(
        AuthenticatedPrincipal.for_machine(
            "command-test",
            auth_scheme="system",
            scopes=(GLOBAL_COMMAND_SCOPE,),
        )
    )


def test_global_notes_require_authority_at_application_boundary(context):
    service, dal, _ = context
    with pytest.raises(ForbiddenError):
        service.user_notes(principal=_principal(roles=(ROLE_OPERATOR,)))
    with pytest.raises(TypeError):
        service.user_notes()


@pytest.mark.parametrize(
    "change",
    [{"profile_id": 20}, {"start_date": date(2026, 9, 2)}, {"timezone": "UTC"}],
)
def test_mismatched_evidence_is_withheld_without_losing_runs(context, change):
    service, dal, _ = context

    def facts(profile_id, **window):
        return {
            **window,
            "profile_id": profile_id,
            "timezone": "Europe/London",
            "connection_id": "wrong",
            "status": "available",
            "load_status": "available",
            "workouts": [{"reps": 3}],
            **change,
        }

    dal.get_strength_facts_for_profile = facts
    result = service.recent_workouts(7, "2026-09-07", principal=_principal())
    assert result["running"] and result["strength"] == []
    assert "connection_id" not in result["strength_evidence"]
    assert result["data_quality"]["strength_status"] == "unavailable"
    history = result["completed_history"]
    assert history["status"] == "unavailable"
    assert (
        history["volume_kg_reps"]
        is history["set_count"]
        is history["duration_seconds"]
        is None
    )
