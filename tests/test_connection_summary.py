from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from pete_e.application.api_services import StatusService
from pete_e.application.connection_summary import health_rows
from pete_e.cli import status
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.domain.profile import UserProfile
from pete_e.infrastructure import apple_push, postgres_dal
from tests.test_web_console import _user


def test_mixed_sources_only_check_selected_dropbox_and_sanitize_failures(monkeypatch):
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: object())
    feeds = [dict(id=2, feed=feed, state="current") for feed in apple_push.FEEDS]
    sources = Mock(return_value=(feeds, 1))
    monkeypatch.setattr(apple_push, "health_sources", sources)
    client = Mock()
    client.return_value.ping.side_effect = RuntimeError("private details invalid_grant")
    monkeypatch.setattr(status, "provide_apple_dropbox_client", client)
    emit = Mock()
    monkeypatch.setattr(status.alerts, "emit_auth_expiry_if_needed", emit)
    result = status.check_apple_health(2)
    assert not result.ok and "private" not in result.detail
    emit.assert_called_once_with(provider="Dropbox", detail="invalid_grant")
    client.assert_called_once_with(profile_id=1, request_timeout=2)
    sources.side_effect = RuntimeError("database unavailable")
    assert not status.check_apple_health().ok
    assert client.call_count == 1


def test_measurement_does_not_hide_targeted_job_failure():
    now = datetime.now(timezone.utc)
    dal = Mock()
    dal.health_delivery_evidence.return_value = {
        "feeds": [
            dict(direct=True, feed="metrics", state="partial", accepted_at=now),
            dict(direct=True, feed="workouts", state="current", accepted_at=now),
        ],
        "withings": dict(measured=now, day=None, connected=True),
        "job": dict(
            operation="sync",
            completed_at=now,
            status="failed",
            result_summary="Sync summary: run=daily | days=3 | attempts=1 | result=failed | Apple Health=direct, Withings=failed",
        ),
    }
    principal = AuthenticatedPrincipal.for_user(_user("owner"))
    evidence = StatusService(dal).health_deliveries(
        UserProfile(1, "demo", "Demo"), principal=principal
    )
    apple, scale = health_rows(evidence, "Europe/London")
    assert apple["label"] == "Check feeds" and "partial" in apple["details"][0]
    assert scale["tone"] == "danger"
    assert scale["details"][0].startswith("Measured ")
    assert scale["details"][1].startswith("Sync failed ")


def test_workout_silence_is_informational_only_for_verified_workouts():
    from pete_e.domain.apple_delivery import direct_ok, workout_state

    now = datetime.now(timezone.utc)
    for state, label, text in [
        ("quiet", "Metrics current", "No recent workouts received"),
        ("advisory", "Advisory", "No workout uploads for 7 days or more"),
        ("failed", "Failed", "failed"),
        ("partial", "Check feeds", "partial"),
        ("unverified", "Check feeds", "No upload with this token"),
    ]:
        evidence = dict(
            feeds=[
                dict(direct=True, feed="metrics", state="current", accepted_at=now),
                dict(direct=True, feed="workouts", state=state, accepted_at=now),
            ],
            withings=dict(measured=None, day=None, connected=True),
        )
        apple, _ = health_rows(evidence, "Europe/London")
        assert apple["label"] == label
        assert text in apple["details"][1] and "Last accepted" in apple["details"][1]
        assert direct_ok({"Health Metrics": "current", "Workouts": state}) == (
            state in {"quiet", "advisory"}
        )
    assert not direct_ok({"Health Metrics": "quiet", "Workouts": "current"})
    assert not direct_ok({"Health Metrics": "current"})
    assert workout_state("no delivery", timedelta(days=9), True, 2) == "partial"
