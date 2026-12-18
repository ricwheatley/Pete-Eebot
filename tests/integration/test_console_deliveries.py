"""Read paths use disposable profile-owned measurements without provider calls."""

from datetime import datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import dependencies
from pete_e.application.api_services import MetricsService, StatusService
from pete_e.application.profile_service import ProfileService
from pete_e.cli import status
from pete_e.infrastructure import apple_push, postgres_dal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from tests.integration import test_provider_connections_integration as support
from tests.test_maintenance import session

runtime = support.runtime
pytestmark = pytest.mark.integration


def test_selected_delivery_and_profile_scoped_account(runtime, monkeypatch):
    pool = runtime.pool
    today = datetime.now(ZoneInfo("Europe/London")).date()
    runtime.repository.register(support.binding(runtime.a, "dropbox"))
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: pool)
    client = Mock()
    client.return_value.ping.return_value = "do not show account identifiers"
    monkeypatch.setattr(status, "provide_apple_dropbox_client", client)
    for feed in apple_push.FEEDS:
        apple_push.manage(pool, runtime.a, "issue", feed)
    with pool.connection() as conn:
        conn.execute(
            """UPDATE apple_push_feeds SET accepted_at=clock_timestamp(),
            latest_day=%s,skipped=0 WHERE profile_id=%s""",
            (today, runtime.a),
        )
        conn.execute(
            """INSERT INTO withings_daily(profile_id,date,weight_kg)
            VALUES (%s,%s,NULL),(%s,%s,85),(%s,%s,90)""",
            (runtime.a, today, runtime.a, today - timedelta(days=1), runtime.b, today),
        )
    apple_push.manage(pool, runtime.a, "direct", "")
    check = status.check_apple_health()
    assert check.ok and check.name == "Apple Health API"
    assert (
        "Health Metrics · current" in check.detail
        and "Workouts · current" in check.detail
    )
    _, request = session(monkeypatch)
    profiles = ProfileService(PostgresProfileRepository(pool))
    dal = postgres_dal.PostgresDal(pool)
    metrics = MetricsService(dal, profile_service=profiles)
    status_service = StatusService(dal)
    monkeypatch.setattr(dependencies, "get_metrics_service", lambda: metrics)
    monkeypatch.setattr(dependencies, "get_profile_service", lambda: profiles)
    monkeypatch.setattr(dependencies, "get_status_service", lambda: status_service)
    with TestClient(
        api.app, cookies=request.cookies, headers=request.headers
    ) as browser:
        page = browser.get("/console/account")
        assert "no-store" in page.headers["cache-control"]
        assert "Apple Health API" in page.text and "Last accepted" in page.text
        assert "Past data" in page.text and "Data today" not in page.text
        assert "Last sync ·" not in page.text
        with pool.connection() as conn:
            conn.execute(
                """UPDATE withings_daily SET weight_kg=80 WHERE profile_id=%s AND date=%s""",
                (runtime.a, today),
            )
            conn.execute(
                """UPDATE apple_push_feeds SET error='private error'
                WHERE profile_id=%s AND feed='workouts'""",
                (runtime.a,),
            )
        html = browser.get("/console/account").text
        assert "Data today" in html and "Workouts · failed" in html
        assert "private error" not in html
        assert not status.check_apple_health().ok
        client.assert_not_called()
        browser.cookies.set("pete_standard_view", "1")
        standard = browser.get("/console/account").text
        assert "Data today" not in standard and "Last accepted" not in standard
    apple_push.manage(pool, runtime.a, "dropbox", "")
    result = status.check_apple_health()
    assert "Dropbox" in result.name and "identifiers" not in result.detail
    client.assert_called_once_with(
        profile_id=runtime.a, request_timeout=status.DEFAULT_TIMEOUT_SECONDS
    )


def test_launch_warms_profile_history_without_caching_readiness(runtime, monkeypatch):
    _, request = session(monkeypatch)
    profiles = ProfileService(PostgresProfileRepository(runtime.pool))
    dal = postgres_dal.PostgresDal(runtime.pool)
    metrics = MetricsService(dal, profile_service=profiles)
    history = Mock(wraps=dal.get_health_history_for_profile)
    monkeypatch.setattr(dal, "get_health_history_for_profile", history)
    monkeypatch.setattr(dependencies, "get_metrics_service", lambda: metrics)
    today = dependencies.operator_today()
    with runtime.pool.connection() as conn:
        conn.execute(
            """INSERT INTO withings_daily(profile_id,date,weight_kg)
            SELECT %s,%s::date-i,80 FROM generate_series(0,365) i""",
            (runtime.a, today),
        )
    with TestClient(
        api.app, cookies=request.cookies, headers=request.headers
    ) as browser:
        assert browser.get("/console").status_code == 200
        assert history.call_count == 1
        for _ in range(2):
            page = browser.get("/console/trends")
            assert (
                page.status_code == 200 and "no-store" in page.headers["cache-control"]
            )
            assert 'value="weight_kg"' in page.text and '"days": [[' in page.text
        calls = [call.args for call in history.call_args_list]
        assert sum((end - start).days >= 365 for _, start, end in calls) == 1
        assert len(calls) >= 3 and all(profile == runtime.a for profile, _, _ in calls)
