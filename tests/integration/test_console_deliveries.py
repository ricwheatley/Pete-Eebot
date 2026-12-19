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
        # 28 visible days plus six days of rolling calculation context.
        assert history.call_args.args == (runtime.a, today - timedelta(days=33), today)
        for _ in range(2):
            assert browser.get("/console/trends").status_code == 200
            chart = browser.get("/console/trends?view=chart")
            assert '"cache": "hit"' in chart.text
            assert history.call_count == 1
        summary = browser.get("/console/trends?view=summary")
        assert "Readiness" in summary.text
        assert history.call_count == 3
        assert all(
            (end - start).days < 60
            for _, start, end in (call.args for call in history.call_args_list)
        )
        for _ in range(2):
            page = browser.get("/console/trends?view=full")
            assert (
                page.status_code == 200 and "no-store" in page.headers["cache-control"]
            )
            assert 'value="weight_kg"' in page.text and '"days": [[' in page.text
        calls = [call.args for call in history.call_args_list]
        assert sum((end - start).days >= 365 for _, start, end in calls) == 1
        assert len(calls) >= 3 and all(profile == runtime.a for profile, _, _ in calls)


def test_trends_measures_live_postgres_and_limits_recent_query(runtime, monkeypatch):
    import json
    from pete_e.application.trend_history import TrendHistory
    from pete_e.application.profile_workouts import ProfileWorkoutReader
    from pete_e.domain.provider_connection import ConnectionUnavailable

    _, request = session(monkeypatch)
    dal = postgres_dal.PostgresDal(runtime.pool)
    metrics = MetricsService(
        dal, profile_service=ProfileService(PostgresProfileRepository(runtime.pool))
    )
    clock = [0]
    metrics._trend_history = TrendHistory(clock=lambda: clock[0])
    monkeypatch.setattr(dependencies, "get_metrics_service", lambda: metrics)
    today = dependencies.operator_today()
    with runtime.pool.connection() as connection:
        connection.execute(
            """INSERT INTO withings_daily(profile_id,date,weight_kg)
            SELECT %s,%s::date-i,80 FROM generate_series(0,365) i""",
            (runtime.a, today),
        )
        connection.execute(
            "INSERT INTO withings_daily(profile_id,date,weight_kg) VALUES (%s,%s,999)",
            (runtime.b, today),
        )

    # This synthetic profile deliberately has no strength connection. Verify
    # that the optional read fails closed and its duration remains visible.
    profile = PostgresProfileRepository(runtime.pool).get_default_profile()
    with pytest.raises(ConnectionUnavailable):
        ProfileWorkoutReader(dal, profile, today, today).daily()

    def payload(html, name):
        return json.loads(html.split(f'id="trend-{name}">')[1].split("</script>")[0])

    def visit(at, outcome):
        clock[0] = at
        response = browser.get("/console/trends?view=full")
        assert response.status_code == 200
        report = payload(response.text, "timings")
        assert report["cache"] == outcome
        stages = report["ms"]
        assert {
            "history_strength",
            "coach_sql",
            "daily_sql",
            "coach_workouts",
            "coach_plan",
        } <= stages.keys()
        assert ("history_sql" in stages) == (outcome != "hit")
        assert stages["coach_health"] >= stages["coach_sql"] >= 0
        assert report["failed"] == [
            "history_strength",
            "coach_strength",
            "daily_strength",
        ]
        data = payload(response.text, "data")
        weight = [m["key"] for m in data["metrics"]].index("weight_kg") + 1
        values = [row[weight] for row in data["days"]]
        assert len(values) == 366 and 999 not in values
        return values[0], values[-1]

    with TestClient(
        api.app, cookies=request.cookies, headers=request.headers
    ) as browser:
        assert visit(0, "full") == (80, 80)
        with runtime.pool.connection() as connection:
            connection.execute(
                "UPDATE withings_daily SET weight_kg=81 WHERE profile_id=%s",
                (runtime.a,),
            )
        assert visit(119, "hit") == (80, 80)
        assert visit(120, "recent") == (80, 81)
        assert visit(1800, "full") == (81, 81)
        for days in (28, 90, 180, 365):
            response = browser.get(f"/console/trends?view=chart&days={days}")
            assert response.status_code == 200
            data = payload(response.text, "data")
            assert len(data["days"]) == days
            assert data["days"][0][0] == (today - timedelta(days=days - 1)).isoformat()
            assert data["days"][-1][0] == today.isoformat()
            assert all(999 not in row for row in data["days"])
            assert "coach_sql" not in payload(response.text, "timings")["ms"]
