from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import auth, dependencies
from pete_e.application.api_services import MetricsService
from pete_e.application.trend_history import TrendHistory
from pete_e.application.web_console import WebConsoleReadModel
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.domain.profile import UserProfile
from tests.edge_security_fakes import InMemoryEdgeSecurityRepository
from tests.test_browser_auth import _UserService
from tests.test_web_console import _user


DAY = date(2026, 12, 18)
START = DAY - timedelta(days=365)
PROFILE = UserProfile(1, "first", "First")


def test_login_waits_for_mfa_and_authenticated_launch_warms(monkeypatch):
    user = _user()
    edge = InMemoryEdgeSecurityRepository()
    monkeypatch.setattr(dependencies, "get_edge_security_repository", lambda: edge)
    service = _UserService(user, mfa_code="123456")
    monkeypatch.setattr(auth, "get_user_service", lambda: service)
    monkeypatch.setattr(dependencies, "get_user_service", lambda: service)
    metrics = Mock()
    monkeypatch.setattr(dependencies, "get_metrics_service", lambda: metrics)
    monkeypatch.setattr(dependencies, "operator_today", lambda: DAY)
    history = metrics.health_history_for_profile
    with TestClient(
        api.app, base_url="https://testserver", follow_redirects=False
    ) as client:
        assert client.get("/console").status_code == 303
        payload = {"login": "pete", "password": "password123"}
        assert client.post("/auth/login", json=payload).json()["mfa_required"]
        history.assert_not_called()
        assert client.post("/auth/login", json=dict(payload, mfa_code="123456")).json()[
            "authenticated"
        ]
        history.assert_called_once_with(
            START, DAY, principal=AuthenticatedPrincipal.for_user(user), warm=True
        )
        history.side_effect = RuntimeError("offline")
        assert client.get("/console").status_code == 200
        assert history.call_count == 2


def test_warm_cache_rechecks_authority_and_profile_on_every_request():
    profiles, dal = Mock(), Mock()
    profiles.resolve_profile.return_value = PROFILE
    dal.get_health_history_for_profile.return_value = [{"date": DAY, "steps": 10}]
    metrics = MetricsService(dal, profile_service=profiles)
    principal = AuthenticatedPrincipal.for_user(_user())

    def read(**kw):
        return metrics.health_history_for_profile(START, DAY, principal=principal, **kw)

    read(warm=True)
    read()[0]["steps"] = 20
    assert read()[0]["steps"] == 10
    assert dal.get_health_history_for_profile.call_count == 1
    profiles.resolve_profile.return_value = UserProfile(2, "second", "Second")
    dal.get_health_history_for_profile.return_value = [{"date": DAY, "steps": 30}]
    assert read()[0]["steps"] == 30
    profiles.resolve_profile.side_effect = PermissionError()
    with pytest.raises(PermissionError):
        read()
    assert profiles.resolve_profile.call_count == 5


def test_coalesce_expire_and_retry_failed_fill():
    tick = [1]
    cache = TrendHistory(clock=lambda: tick[0])
    key = (PROFILE, START, DAY)
    entered, release = Event(), Event()

    def block():
        entered.set()
        assert release.wait(3)
        return [{"steps": 0}]

    load = Mock(side_effect=block)
    with ThreadPoolExecutor(2) as executor:
        warm = executor.submit(cache.read, key, load, warm=True)
        assert entered.wait(3)
        cache.read(key, load, warm=True)
        click = executor.submit(cache.read, key, load, warm=False)
        release.set()
        warm.result()
        assert click.result() == [{"steps": 0}]
    load.assert_called_once()
    tick[0] += 120
    load.side_effect = [RuntimeError(), [{"steps": 1}]]
    with pytest.raises(RuntimeError):
        cache.read(key, load, warm=True)
    assert cache.read(key, load, warm=False) == [{"steps": 1}]


def test_dense_chart_preserves_zero_and_missing_values():
    metrics = Mock()
    metrics.health_history_for_profile.return_value = [
        {
            "date": START + timedelta(days=n),
            "steps": n,
            "weight_kg": None if n == 0 else 70,
        }
        for n in range(366)
    ]
    metrics.coach_state.return_value = {}
    metrics.daily_summary_for_profile.return_value = {}
    model = WebConsoleReadModel(
        metrics_service=metrics,
        nutrition_service=None,
        plan_service=None,
        status_service=None,
    )
    chart = model.trends(
        target_date=DAY, principal=AuthenticatedPrincipal.for_user(_user())
    )["chart"]
    assert "series" not in chart
    assert [m["key"] for m in chart["metrics"]] == ["steps", "weight_kg"]
    assert chart["days"][0] == [START.isoformat(), 0, None]
    assert chart["days"][-1] == [DAY.isoformat(), 365, 70]
