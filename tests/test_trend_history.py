from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import auth, dependencies, web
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
            DAY - timedelta(days=27),
            DAY,
            principal=AuthenticatedPrincipal.for_user(user),
            warm=True,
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


def test_snapshot_reuses_only_this_requests_authorised_rows(monkeypatch):
    from pete_e.application import api_services
    from pete_e.application.profile_workouts import ProfileWorkoutReader

    profiles, dal = Mock(), Mock()
    profiles.resolve_profile.return_value = PROFILE
    metrics = MetricsService(dal, profile_service=profiles)
    principal = AuthenticatedPrincipal.for_user(_user())
    strength = Mock(return_value=[{"date": DAY, "strength_volume_kg": 250}])
    monkeypatch.setattr(ProfileWorkoutReader, "daily", strength)
    monkeypatch.setattr(
        metrics, "_recent_workouts_for_profile", Mock(return_value={"running": []})
    )
    monkeypatch.setattr(metrics, "plan_context", Mock(return_value={}))
    alerts = Mock()
    monkeypatch.setattr(api_services.alerts, "emit_stale_ingest_if_needed", alerts)
    dal.get_health_history_for_profile.return_value = [{"date": DAY, "weight_kg": 80}]
    first = metrics.trend_snapshot(DAY, principal=principal)
    assert first["derived"]["strength_load_7d_kg"] == 250
    assert first["daily"]["metrics"]["strength_volume_kg"]["value"] == 250
    dal.get_health_history_for_profile.assert_called_once_with(
        1,
        DAY - timedelta(days=34),
        DAY,
        timezone_name=PROFILE.timezone,
        coach_only=True,
    )
    strength.assert_called_once()
    # A reassignment and missing data must not reuse the previous summary.
    profiles.resolve_profile.return_value = UserProfile(
        2, "second", "Second", timezone="UTC"
    )
    dal.get_health_history_for_profile.return_value = []
    strength.return_value = []
    second = metrics.trend_snapshot(DAY, principal=principal)
    assert second["baselines"]["weight_avg_7d_kg"] is None
    assert second["daily"]["metrics"] == {}
    assert second["data_quality"]["last_sync_at"] is None
    assert alerts.call_count == 2
    assert dal.get_health_history_for_profile.call_args.args[0] == 2
    assert dal.get_health_history_for_profile.call_args.kwargs["timezone_name"] == "UTC"
    profiles.resolve_profile.side_effect = PermissionError()
    with pytest.raises(PermissionError):
        metrics.trend_snapshot(DAY, principal=principal)
    assert profiles.resolve_profile.call_count == 3
    assert strength.call_count == dal.get_health_history_for_profile.call_count == 2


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
    metrics.trend_snapshot.return_value = {}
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


def test_partial_refresh_replaces_deleted_days_and_preserves_hard_expiry():
    from pete_e import trend_timing

    tick = [0]
    cache = TrendHistory(clock=lambda: tick[0])
    key = (PROFILE, START, DAY)
    older = {"date": DAY - timedelta(days=7), "steps": 1}
    cutoff = DAY - timedelta(days=6)
    full = Mock(
        return_value=[older, {"date": cutoff, "steps": 2}, {"date": DAY, "steps": 3}]
    )
    recent = Mock(return_value=[{"date": cutoff, "steps": 0}])

    def read(at, outcome, warm=False):
        tick[0] = at
        with trend_timing.capture() as trace:
            rows = cache.read(key, full, warm=warm, recent=recent)
            assert trace.cache == outcome
        return rows

    read(0, "full", warm=True)
    assert len(read(119, "hit")) == 3
    assert read(120, "recent") == [older, {"date": cutoff, "steps": 0}]
    recent.assert_called_once_with(cutoff)
    recent.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError):
        read(240, "recent")
    recent.side_effect = None
    assert read(241, "recent")[0] == older
    read(1799, "recent", warm=True)
    full.assert_called_once()
    full.return_value = []
    assert read(1800, "full") == []
    assert full.call_count == 2


def test_recent_health_refresh_preserves_rolling_age_and_live_strength(monkeypatch):
    from dataclasses import replace
    from pete_e.application.profile_workouts import ProfileWorkoutReader

    profiles, dal = Mock(), Mock()
    profiles.resolve_profile.return_value = replace(
        PROFILE, date_of_birth=date(1980, 1, 1)
    )
    tick = [0]
    metrics = MetricsService(dal, profile_service=profiles)
    metrics._trend_history = TrendHistory(clock=lambda: tick[0])
    principal = AuthenticatedPrincipal.for_user(_user())
    rows = [
        {"date": DAY - timedelta(days=i), "steps": i, "weight_kg": 70 + i}
        for i in range(15)
    ]
    dal.get_health_history_for_profile.side_effect = lambda _, start, end, **kw: [
        row for row in rows if start <= row["date"] <= end
    ]
    strength = Mock(return_value=[{"date": DAY, "strength_volume_kg": 12}])
    monkeypatch.setattr(ProfileWorkoutReader, "daily", strength)

    def read(**kw):
        return metrics.health_history_for_profile(START, DAY, principal=principal, **kw)

    read(warm=True)
    strength.assert_not_called()
    original = read()
    assert original[-1]["strength_volume_kg"] == 12
    strength.return_value = []
    assert read()[-1]["strength_volume_kg"] is None
    rows[0]["steps"] = 1234
    tick[0] = 120
    fresh = read()
    assert fresh[-1]["steps"] == 1234
    assert fresh[-7]["date"] == DAY - timedelta(days=6)
    assert fresh[-7]["body_age_years"] == original[-7]["body_age_years"]
    assert dal.get_health_history_for_profile.call_args.args == (
        1,
        DAY - timedelta(days=12),
        DAY,
    )
    assert dal.get_health_history_for_profile.call_count == 2


def test_timings_are_isolated_and_never_contain_raw_exceptions():
    from pete_e import trend_timing

    with trend_timing.capture() as first:
        with trend_timing.measure("coach", stage=True):
            with pytest.raises(RuntimeError), trend_timing.measure("health"):
                raise RuntimeError("private query and parameters")
    assert set(first.report()["ms"]) == {"coach", "coach_health"}
    assert first.report()["failed"] == ["coach_health"]
    assert "private" not in str(first.report())
    with trend_timing.capture() as second:
        assert second.report()["ms"] == {}
        assert second.report()["failed"] == []


@pytest.mark.parametrize(
    "role,view",
    [("operator", ""), ("read_only", ""), ("owner", "personal-1"), ("owner", "1")],
)
def test_chart_read_timings_only_visible_in_full_owner_view(monkeypatch, role, view):
    from tests.test_maintenance import session

    _, request = session(monkeypatch, role)
    request.cookies["pete_standard_view"] = view
    with TestClient(
        api.app, cookies=request.cookies, headers=request.headers
    ) as browser:
        for view in ("shell", "summary", "chart", "full"):
            response = browser.get("/console/trends", params={"view": view})
            assert response.status_code == 200
            assert "trend-timings" not in response.text


def test_wait_for_warm_read_tracks_wait_time_without_a_second_query(monkeypatch):
    from pete_e import trend_timing

    cache = TrendHistory()
    key = (PROFILE, START, DAY)
    started, waiting = Event(), Event()
    mark = trend_timing.cache

    def record(outcome, *args):
        mark(outcome, *args)
        if outcome == "wait":
            waiting.set()

    monkeypatch.setattr(trend_timing, "cache", record)

    def load():
        started.set()
        assert waiting.wait(3)
        return [{"date": DAY, "steps": 42}]

    with ThreadPoolExecutor(1) as executor:
        warm = executor.submit(cache.read, key, load, warm=True)
        assert started.wait(3)
        with trend_timing.capture() as trace:
            rows = cache.read(key, Mock(side_effect=AssertionError), warm=False)
        assert rows[0]["steps"] == 42
        assert trace.cache == "wait" and trace.durations["history_wait"] >= 0
        assert warm.result() == []


def test_calendar_and_profile_changes_require_a_full_read():
    from dataclasses import replace

    cache = TrendHistory()
    load = Mock(return_value=[])
    recent = Mock(side_effect=AssertionError)
    for profile, day in (
        (PROFILE, DAY),
        (PROFILE, DAY + timedelta(days=1)),
        (replace(PROFILE, timezone="America/New_York"), DAY),
        (replace(PROFILE, date_of_birth=date(1980, 2, 3)), DAY),
    ):
        cache.read(
            (profile, day - timedelta(days=365), day), load, warm=True, recent=recent
        )
    assert load.call_count == 4


def test_lightweight_shell_and_independently_authorised_sections(monkeypatch):
    import json
    from tests.test_maintenance import session

    _, request = session(monkeypatch, "owner")
    metrics = Mock()
    metrics.health_history_for_profile.return_value = [
        {"date": DAY - timedelta(days=28), "steps": 42},
        {"date": DAY - timedelta(days=27), "steps": 0},
        {"date": DAY, "steps": 8},
        {"date": DAY + timedelta(days=1), "steps": 99},
    ]
    metrics.trend_snapshot.return_value = {}
    monkeypatch.setattr(dependencies, "get_metrics_service", lambda: metrics)
    monkeypatch.setattr(web, "_operator_today", lambda: DAY)
    path = "/console/trends"
    with TestClient(
        api.app, cookies=request.cookies, follow_redirects=False
    ) as browser:
        shell = browser.get(path)
        assert shell.status_code == 200 and "no-store" in shell.headers["cache-control"]
        assert "Loading the last 28 days" in shell.text and "trends.js?v=" in shell.text
        assert "trend-data" not in shell.text and "trend-timings" not in shell.text
        for query in (
            "?view=chart&days=366",
            "?view=chart&days=-1",
            "?view=chart&days=x",
            "?view=invalid",
        ):
            assert browser.get(path + query).status_code == 400
        assert not metrics.mock_calls

        response = browser.get(path + "?view=chart")
        assert (
            response.status_code == 200
            and "no-store" in response.headers["cache-control"]
        )
        assert "trend-timings" in response.text and "trend-grid" not in response.text
        data = json.loads(
            response.text.split('id="trend-data">')[1].split("</script>")[0]
        )
        assert [row["steps"] for row in data["series"]] == [0, 8]
        assert metrics.health_history_for_profile.call_args.args == (
            DAY - timedelta(days=27),
            DAY,
        )
        metrics.trend_snapshot.assert_not_called()
        metrics.coach_state.assert_not_called()
        metrics.daily_summary_for_profile.assert_not_called()
        summary = browser.get(path + "?view=summary")
        assert (
            summary.status_code == 200
            and "no-store" in summary.headers["cache-control"]
        )
        assert "Readiness" in summary.text and "trend-data" not in summary.text
        metrics.trend_snapshot.assert_called_once()
        assert metrics.trend_snapshot.call_args.args == (DAY,)
        assert metrics.trend_snapshot.call_args.kwargs["principal"].user
        metrics.coach_state.assert_not_called()
        metrics.daily_summary_for_profile.assert_not_called()
        metrics.health_history_for_profile.assert_called_once()
        browser.cookies.clear()
        for suffix in ("", "?view=summary", "?view=chart&days=365", "?view=full"):
            assert browser.get(path + suffix).status_code == 303
        metrics.health_history_for_profile.assert_called_once()
        metrics.trend_snapshot.assert_called_once()


def test_progressive_chart_browser_behaviour():
    import subprocess

    subprocess.run(["node", "tests/browser/trends.test.cjs"], check=True, timeout=20)
