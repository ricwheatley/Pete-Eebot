"""Synthetic contract for the private, date-only coaching read."""

import hashlib
import secrets
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pete_e import api
from pete_e.api_routes import dependencies, metrics
from pete_e.application.api_services import MetricsService
from pete_e.application.profile_service import ProfileService
from pete_e.domain.profile import UserProfile
from tests.edge_security_fakes import InMemoryEdgeSecurityRepository

pytestmark = pytest.mark.contract
BASE = "/api/v1/coach_state"
DAY = "2026-08-22"
READ = f"{BASE}?date={DAY}"


class SyntheticData:
    profile = UserProfile(20, "second", "Second")
    empty = False

    def get_profile_by_id(self, profile_id):
        assert profile_id == 20
        return self.profile

    def get_health_history_for_profile(self, profile_id, start_date, end_date, **kwargs):
        assert profile_id == 20
        if self.empty:
            return []
        return [
            dict(date=end_date - timedelta(days=i), weight_kg=79 if i < 7 else 80,
                 sleep_asleep_minutes=420, hr_resting=50, hrv_sdnn_ms=60)
            for i in range(14)
        ]

    def jefit_status(self, profile_id):
        assert profile_id == 20
        return {"state": "current", "routine_state": "current"}


@pytest.fixture
def adapter(monkeypatch):
    token = "pe_coach_" + secrets.token_hex(32)
    digest = SecretStr(hashlib.sha256(token.encode()).hexdigest())
    monkeypatch.setattr(metrics.settings, "PETEEEBOT_COACH_KEY_SHA256", digest)
    monkeypatch.setattr(metrics.settings, "PETEEEBOT_COACH_PROFILE_ID", 20)
    data = SyntheticData()
    service = MetricsService(data, profile_service=ProfileService(data))
    monkeypatch.setattr(metrics, "get_metrics_service", lambda: service)
    edge = InMemoryEdgeSecurityRepository()
    monkeypatch.setattr(dependencies, "get_edge_security_repository", lambda: edge)
    monkeypatch.setattr("pete_e.application.api_services.alerts.emit_stale_ingest_if_needed",
                        lambda **kwargs: pytest.fail("read emitted an alert"))
    with TestClient(api.app, headers={"Authorization": "Bearer " + token}) as client:
        yield client, data


def test_bound_read_and_missing_observations(adapter):
    client, data = adapter
    response = client.get(READ)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    state = response.json()
    assert state["date"] == DAY
    assert state["summary"]["readiness_state"] == "green"
    assert state["baselines"]["weight_avg_7d_kg"] == 79
    assert state["derived"]["weight_rate_pct_bw_per_week"] == -1.25
    assert state["derived"]["sleep_debt_7d_minutes"] == 0
    assert state["data_quality"]["reliability_flag"] == "high"
    assert state["workout_data_quality"]["running_available"] is False
    assert not {"profile", "recent_workouts", "nutrition", "goal_state"} & state.keys()
    data.empty = True
    missing = client.get(READ).json()
    assert all(value is None for value in missing["derived"].values())
    assert all(value is None for value in missing["baselines"].values())
    assert missing["data_quality"]["last_sync_at"] is None
    assert missing["data_quality"]["stale_days"] is None
    assert missing["summary"]["data_reliability_flag"] == "low"


def test_reject_other_profiles_routes_and_credentials(adapter, monkeypatch):
    client, data = adapter
    for extra in ("profile=first", "profile_id=10", "url=x", "date=2026-08-21"):
        assert client.get(READ + "&" + extra).status_code == 403
    for invalid in ("20260822", "2026-02-29"):
        assert client.get(BASE + "?date=" + invalid).status_code == 400
    assert client.get("/coach_state?date=" + DAY).status_code == 403
    assert client.get("/api/v1/metrics_overview?date=" + DAY).status_code == 401
    assert client.post("/api/v1/nutrition/log-macros", json={}).status_code == 401
    assert client.post(READ).status_code == 405
    assert client.get(READ, headers={"X-API-Key": "mixed"}).status_code == 401
    for prefix in ("pe_nut_", "pe_coach_"):
        headers = {"Authorization": "Bearer " + prefix + secrets.token_hex(32)}
        assert client.get(READ, headers=headers).status_code == 401
    for other in (None, UserProfile(10, "first", "First"), UserProfile(20, "second", "Second", is_active=False)):
        data.profile = other
        assert client.get(READ).status_code == 403
    data.profile = UserProfile(20, "second", "Second")
    monkeypatch.setattr(metrics.settings, "PETEEEBOT_COACH_PROFILE_ID", None)
    assert client.get(READ).status_code == 401

    monkeypatch.setattr(metrics.settings, "PETEEEBOT_COACH_PROFILE_ID", 20)
    monkeypatch.setattr(metrics.settings, "PETEEEBOT_COACH_KEY_SHA256", None)
    assert client.get(READ).status_code == 401
    del client.headers["authorization"]
    assert client.get(READ).status_code == 401


def test_report_credential_and_selector_denials(adapter):
    client, data = adapter
    path = "/api/v1/coach_report?report=weekly"
    for extra in ("profile=first", "profile_id=10", "url=x", "report=morning", "date=2026-09-07"):
        assert client.get(path + "&" + extra).status_code == 403
    assert client.get("/coach_report?report=weekly").status_code == 403
    assert client.get("/api/v1/coach_report?report=custom").status_code == 400
    assert client.post(path).status_code == 405
    assert client.get(path, headers={"X-API-Key":"mixed"}).status_code == 401
    assert client.get(path, headers={"Authorization":"Bearer pe_nut_"+secrets.token_hex(32)}).status_code == 401
    data.profile = UserProfile(10,"other","Other")
    assert client.get(path).status_code == 403
    del client.headers["authorization"]
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-API-Key":"general"}).status_code == 401


def test_read_throttle_uses_no_persistent_counters(adapter, monkeypatch):
    client, _ = adapter
    monkeypatch.setattr(metrics, "DEFAULT_COMMAND_RATE_LIMIT_MAX_REQUESTS", 1)
    monkeypatch.setattr(dependencies, "get_edge_security_repository",
                        lambda: pytest.fail("no persistent rate counter"))
    assert client.get(READ).status_code == 200
    assert client.get(READ).status_code == 429
