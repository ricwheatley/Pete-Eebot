"""End-to-end HTTP and real PostgreSQL. No provider or Telegram traffic."""

from datetime import datetime, timezone, timedelta
from uuid import uuid4
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import apple_push, dependencies
from pete_e.application import alerts
from pete_e.cli import status
from pete_e.infrastructure import apple_push as store, coach_reads, postgres_dal
from pete_e.domain.daily_sync import DailySyncService
from tests.integration import test_provider_connections_integration as support

from tests.test_maintenance import session
from tests.test_web_console import ROLE_OWNER, ROLE_OPERATOR

runtime = support.runtime
pytestmark = pytest.mark.integration
URL = "/api/v1/health/ingest"
PAGE = "/console/maintenance/apple"


@pytest.fixture
def client(runtime, monkeypatch):
    monkeypatch.setattr(apple_push, "get_pool", lambda: runtime.pool)
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: runtime.pool)
    _, request = session(monkeypatch, ROLE_OWNER)
    c = TestClient(api.app)
    c.cookies.update(request.cookies)
    c.headers.update(request.headers)
    return c


def manage(c, profile, action, feed=""):
    return c.post(
        PAGE + "/manage",
        json={
            "profile_id": str(profile),
            "action": action,
            "feed": feed,
            "confirmation": action.upper(),
        },
    )


def issue(c, profile, feed):
    r = manage(c, profile, "issue", feed)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return {"Authorization": r.json()["upload_value"]}


def metrics(value=17):
    day = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    stamp = day + " 00:00:00 +0000"
    return {
        "data": {
            "metrics": [
                {
                    "name": "step_count",
                    "units": "count",
                    "data": [{"date": stamp, "qty": value, "source": "test"}],
                },
                {
                    "name": "heart_rate",
                    "data": [
                        {
                            "date": stamp,
                            "Min": 40,
                            "Avg": 60,
                            "Max": 92,
                            "source": "test",
                        }
                    ],
                },
                {
                    "name": "sleep_analysis",
                    "data": [
                        {
                            "date": stamp,
                            "sleepStart": stamp,
                            "sleepEnd": day + " 07:00:00 +0000",
                            "totalSleep": 7,
                            "source": "test",
                        }
                    ],
                },
            ]
        }
    }


def test_direct_end_to_end_and_switch(client, runtime, monkeypatch):
    c = client
    a = runtime.a
    assert c.get(PAGE).status_code == 200
    assert c.post(URL, json=metrics()).status_code == 401
    assert (
        c.post(
            URL, headers={"Authorization": "Bearer invalid"}, json=metrics()
        ).status_code
        == 401
    )
    m = issue(c, a, "metrics")
    w = issue(c, a, "workouts")
    assert m["Authorization"] not in c.get(PAGE).text
    assert c.post(URL, json=metrics(), headers=w).status_code == 422
    assert manage(c, a, "direct").status_code == 409
    empty = {"data": {"workouts": []}}
    assert c.post(URL, json=empty, headers=w).status_code == 200
    for value, duplicate in [(17, False), (17, True), (21, False), (17, True)]:
        r = c.post(URL, json=metrics(value), headers=m)
        assert r.status_code == 200, r.text
        assert r.json()["duplicate"] is duplicate
    with runtime.pool.connection() as conn:
        assert conn.execute(
            'SELECT value FROM "DailyMetric" WHERE profile_id=%s', (a,)
        ).fetchall() == [(21,)]
        for table in ("DailyHeartRateSummary", "DailySleepSummary"):
            assert conn.execute(
                f'SELECT count(*) FROM "{table}" WHERE profile_id=%s', (a,)
            ).fetchone() == (1,)
        assert not conn.execute("SELECT 1 FROM provider_source_checkpoints").fetchall()
    assert "Switch daily sync" in c.get(PAGE).text
    assert manage(c, a, "direct").status_code == 200
    assert store.direct_status(runtime.pool, a) == {
        "Health Metrics": "current",
        "Workouts": "current",
    }
    assert store.direct_status(runtime.pool, runtime.b) is None
    dropbox = Mock()
    service = DailySyncService(
        repository=postgres_dal.PostgresDal(runtime.pool),
        withings_source=Mock(),
        apple_ingestor=dropbox,
        profile_service=Mock(),
    )
    assert (
        service._ingest_apple(profile=Mock(id=a)).statuses["Apple Health"] == "direct"
    )
    dropbox.ingest.assert_not_called()
    assert manage(c, a, "dropbox").status_code == 200
    assert store.direct_status(runtime.pool, a) is None
    m2 = issue(c, a, "metrics")
    assert c.post(URL, json=metrics(), headers=m).status_code == 401
    assert manage(c, a, "direct").status_code == 409
    assert manage(c, a, "revoke", "metrics").status_code == 200
    assert c.post(URL, json=metrics(), headers=m2).status_code == 401
    c.headers.pop(dependencies.CSRF_HEADER_NAME)
    assert manage(c, a, "issue", "metrics").status_code == 403
    session(monkeypatch, ROLE_OPERATOR)
    assert c.get(PAGE).status_code == 403


def test_workout_correction_and_owner_conflict(client, runtime):
    workout_id = str(uuid4()).upper()
    workout = {
        "name": "Traditional Strength Training",
        "id": workout_id,
        "start": "2026-01-10 10:00:00 +0000",
        "end": "2026-01-10 10:30:00 +0000",
        "duration": 1800,
        "heartRateData": [
            {
                "date": "2026-01-10 10:01:00 +0000",
                "source": "test",
                "Min": 75,
                "Avg": 95,
                "Max": 115,
            }
        ],
    }
    data = {"data": {"workouts": [workout]}}
    a = issue(client, runtime.a, "workouts")
    b = issue(client, runtime.b, "workouts")
    assert client.post(URL, json=data, headers=a).status_code == 200
    workout["heartRateData"][0]["Avg"] = 102
    assert client.post(URL, json=data, headers=a).status_code == 200
    workout["heartRateData"][0]["Avg"] = 110
    assert client.post(URL, json=data, headers=b).status_code == 503
    with runtime.pool.connection() as conn:
        assert conn.execute(
            'SELECT profile_id,hr_avg FROM "Workout" JOIN "WorkoutHeartRate" USING(workout_id) WHERE workout_id=%s',
            (workout_id,),
        ).fetchall() == [(runtime.a, 102)]
        assert not conn.execute(
            "SELECT 1 FROM apple_push_receipts WHERE profile_id=%s", (runtime.b,)
        ).fetchall()
        assert not conn.execute("SELECT 1 FROM jefit_imports").fetchall()


def test_failures_and_monitor(client, runtime, monkeypatch):
    m = issue(client, runtime.a, "metrics")
    w = issue(client, runtime.a, "workouts")
    emit = Mock()
    monkeypatch.setattr(alerts, "emit_alert", emit)
    assert client.post(URL, headers=m, content=b"bad").status_code == 415
    assert (
        client.post(URL, headers=m, json={"data": {"metrics": []}}).status_code == 422
    )
    assert (
        client.post(URL, headers=w, json={"data": {"workouts": []}}).status_code == 200
    )
    monkeypatch.setattr(apple_push, "MAX_BYTES", 10)
    assert client.post(URL, headers=m, json=metrics()).status_code == 413
    store.monitor(runtime.pool)
    store.monitor(runtime.pool)
    assert emit.call_count == 1
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE apple_push_feeds SET issued_at=now()-interval '40 hours', accepted_at=now()-interval '30 hours' WHERE feed='workouts'"
        )
    store.monitor(runtime.pool)
    assert emit.call_count == 1
    assert emit.call_args.args[0].title == "Apple Health Metrics · failed"
    # A genuine upload failure still reaches Telegram, including straight after
    # an old silence warning from a previous release.
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE apple_push_feeds SET alerted_at=now() WHERE feed='workouts'"
        )
    assert client.post(URL, headers=w, json=metrics()).status_code == 413
    store.monitor(runtime.pool)
    store.monitor(runtime.pool)
    assert emit.call_count == 2
    assert emit.call_args.args[0].title == "Apple Health Workouts · failed"


def test_direct_overlaps_existing_import_and_distinguishes_stale_metrics(
    client, runtime
):
    # Seed the same profile and natural keys through the original Apple writer.
    from pete_e.infrastructure.apple_parser import AppleHealthParser
    from pete_e.infrastructure.apple_writer import AppleHealthWriter

    with runtime.pool.connection() as conn:
        AppleHealthWriter(conn, profile_id=runtime.a).upsert_all(
            AppleHealthParser().parse(metrics(5))
        )
    headers = issue(client, runtime.a, "metrics")
    old = metrics()
    for metric in old["data"]["metrics"]:
        metric["data"][0]["date"] = "2020-01-01 00:00:00 +0000"
    assert client.post(URL, headers=headers, json=old).status_code == 200
    with runtime.pool.connection() as conn:
        row = store.overview(conn, runtime.a)[0]
        assert row["accepted_at"] and row["state"] == "stale data"
    partial = metrics(6)
    partial["data"]["metrics"][0]["data"].append({})
    assert client.post(URL, headers=headers, json=partial).json()["skipped"] == 1
    with runtime.pool.connection() as conn:
        assert store.overview(conn, runtime.a)[0]["state"] == "partial"
    assert client.post(URL, headers=headers, json=metrics(7)).status_code == 200
    with runtime.pool.connection() as conn:
        assert store.overview(conn, runtime.a)[0]["state"] == "current"
        assert conn.execute(
            'SELECT value FROM "DailyMetric" WHERE profile_id=%s ORDER BY date',
            (runtime.a,),
        ).fetchall() == [(17,), (7,)]
    assert (
        client.post(URL, headers=headers, json={"data": {"workouts": []}}).status_code
        == 422
    )
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.b,)
        )
    assert manage(client, runtime.b, "issue", "metrics").status_code == 404


def test_quiet_workouts_keep_receipts_strict_and_recover(client, runtime, monkeypatch):
    emit = Mock()
    monkeypatch.setattr(alerts, "emit_alert", emit)
    m = issue(client, runtime.a, "metrics")
    w = issue(client, runtime.a, "workouts")
    empty = {"data": {"workouts": []}}
    assert client.post(URL, headers=m, json=metrics()).status_code == 200
    assert client.post(URL, headers=w, json=empty).status_code == 200
    assert manage(client, runtime.a, "direct").status_code == 200
    with runtime.pool.connection() as conn:
        # now() is fixed for the transaction, including the exact boundaries.
        for age, expected in (
            ("23:59:59", "current"),
            ("24 hours", "quiet"),
            ("167 hours 59 minutes 59 seconds", "quiet"),
            ("168 hours", "advisory"),
        ):
            conn.execute(
                """UPDATE apple_push_feeds SET issued_at=now()-interval '9 days',
                accepted_at=now()-%s::interval WHERE profile_id=%s AND feed='workouts'""",
                (age, runtime.a),
            )
            assert store.overview(conn, runtime.a)[1]["state"] == expected
    store.monitor(runtime.pool)
    emit.assert_not_called()
    assert coach_reads.syncs(runtime.pool, runtime.a)["workouts"][0] == "no delivery"
    check = status.check_apple_health()
    assert check.ok and "Advisory · No workout uploads for 7 days" in check.detail
    assert "Advisory · No workout uploads" in client.get(PAGE).text
    sync = DailySyncService(
        repository=postgres_dal.PostgresDal(runtime.pool),
        withings_source=Mock(),
        apple_ingestor=Mock(),
        profile_service=Mock(),
    )
    summary = sync._ingest_apple(profile=Mock(id=runtime.a)).statuses
    assert summary["Apple Health"] == "direct" and summary["Workouts"] == "advisory"
    assert manage(client, runtime.a, "direct").status_code == 409
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT alerted_at FROM apple_push_feeds WHERE profile_id=%s AND feed='workouts'",
            (runtime.a,),
        ).fetchone() == (None,)
    assert client.post(URL, headers=w, json=empty).json()["duplicate"]
    assert store.direct_status(runtime.pool, runtime.a)["Workouts"] == "current"
    assert "Advisory" not in status.check_apple_health().detail


def test_missing_metrics_one_p2_per_profile_even_when_both_feeds_quiet(
    client, runtime, monkeypatch
):
    emit = Mock()
    monkeypatch.setattr(alerts, "emit_alert", emit)
    for profile in (runtime.a, runtime.b):
        m = issue(client, profile, "metrics")
        w = issue(client, profile, "workouts")
        assert client.post(URL, headers=m, json=metrics()).status_code == 200
        assert (
            client.post(URL, headers=w, json={"data": {"workouts": []}}).status_code
            == 200
        )
        assert manage(client, profile, "direct").status_code == 200
    with runtime.pool.connection() as conn:
        conn.execute(
            """UPDATE apple_push_feeds SET issued_at=now()-interval '3 days',
          accepted_at=now()-interval '24 hours' WHERE feed='metrics' OR profile_id=%s""",
            (runtime.a,),
        )
        assert store.overview(conn, runtime.b)[0]["state"] == "no delivery"
    store.monitor(runtime.pool)
    store.monitor(runtime.pool)
    assert emit.call_count == 2
    assert {
        call.args[0].dedupe_key: (call.args[0].severity, call.args[0].title)
        for call in emit.call_args_list
    } == {
        f"apple-push-{runtime.a}-metrics-no delivery": (
            "P2",
            "Apple Health Metrics and Workouts · no delivery",
        ),
        f"apple-push-{runtime.b}-metrics-no delivery": (
            "P2",
            "Apple Health Metrics · no delivery",
        ),
    }
    assert not status.check_apple_health().ok


def test_unverified_workout_token_does_not_inherit_previous_success(
    client, runtime, monkeypatch
):
    emit = Mock()
    monkeypatch.setattr(alerts, "emit_alert", emit)
    m = issue(client, runtime.a, "metrics")
    w = issue(client, runtime.a, "workouts")
    assert client.post(URL, headers=m, json=metrics()).status_code == 200
    assert (
        client.post(URL, headers=w, json={"data": {"workouts": []}}).status_code == 200
    )
    assert manage(client, runtime.a, "direct").status_code == 200
    issue(client, runtime.a, "workouts")
    assert store.direct_status(runtime.pool, runtime.a)["Workouts"] == "waiting"
    store.monitor(runtime.pool)
    with runtime.pool.connection() as conn:
        conn.execute(
            """UPDATE apple_push_feeds SET issued_at=now()-interval '8 days',
           accepted_at=now()-interval '9 days' WHERE profile_id=%s AND feed='workouts'""",
            (runtime.a,),
        )
    store.monitor(runtime.pool)
    emit.assert_not_called()
    assert store.direct_status(runtime.pool, runtime.a)["Workouts"] == "unverified"
    assert manage(client, runtime.a, "direct").status_code == 409
    assert manage(client, runtime.a, "revoke", "workouts").status_code == 200
    store.monitor(runtime.pool)
    emit.assert_called_once()
    assert emit.call_args.args[0].title == "Apple Health Workouts · disabled"
