"""Report reads against two distinct profiles on a disposable PostgreSQL server."""

from datetime import date
import hashlib
import json
import secrets
import subprocess

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pete_e import api
from pete_e.api_routes import dependencies, metrics
from pete_e.application import coach_reports
from pete_e.application.composition import provide_metrics_service
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.strength_completion_repository import StrengthCompletionRepository
from tests.integration import test_strength_completion_integration as support
from tests.test_coach_reports import NOW

runtime = support.runtime
pytestmark = pytest.mark.integration


def test_profile_only_report_and_exact_outcome(runtime, monkeypatch):
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO wger_exercise(id,uuid,name) VALUES (73,gen_random_uuid(),'Bench')"
        )
        device = conn.execute(
            """INSERT INTO "Device"(name) VALUES ('Watch') RETURNING device_id"""
        ).fetchone()[0]
        for owner, weight in [(runtime.a, 101), (runtime.b, 74)]:
            conn.execute(
                "INSERT INTO withings_daily(date,profile_id,weight_kg) VALUES ('2026-06-14',%s,%s)",
                (owner, weight),
            )
        conn.execute(
            """INSERT INTO nutrition_log(profile_id,local_date,eaten_at,protein_g,carbs_g,
          fat_g,calories_est,source,confidence,dedupe_fingerprint,raw_payload_json,notes)
          VALUES (%s,'2026-06-14','2026-06-14 07:12+00',25,30,10,310,'test','high','test','{}','secret')""",
            (runtime.b,),
        )
        conn.execute(
            """INSERT INTO "DailySleepSummary"(profile_id,device_id,date,sleep_start,sleep_end,
            total_sleep_hrs,core_hrs,deep_hrs,rem_hrs,awake_hrs)
            VALUES (%s,%s,'2026-06-15','2026-06-14 22:30','2026-06-15 05:30',7,4,1,1.5,0.5)""",
            (runtime.b, device),
        )
        conn.execute(
            """WITH kind AS (INSERT INTO "WorkoutType"(name) VALUES ('Test Run') RETURNING type_id)
          INSERT INTO "Workout"(workout_id,profile_id,type_id,device_id,start_time,end_time,duration_sec,total_distance_km)
          SELECT gen_random_uuid(),%s,type_id,%s,'2026-06-07 23:15','2026-06-07 23:45',1800,5 FROM kind""",
            (runtime.b, device),
        )
    start = date(2026, 6, 8)
    repo = StrengthCompletionRepository(runtime.pool)
    for owner in [runtime.a, runtime.b]:
        (workout,) = support.plan(runtime, owner, count=1, start=start)
        support.report(repo, owner, workout, performed=date(2026, 6, 9))
    dal = PostgresDal(runtime.pool)
    service = provide_metrics_service(dal=dal)
    monkeypatch.setattr(metrics, "get_metrics_service", lambda: service)
    monkeypatch.setattr(
        dependencies,
        "_edge_security_repository",
        dependencies.PostgresEdgeSecurityRepository(runtime.pool),
    )
    build = coach_reports.build_report
    monkeypatch.setattr(coach_reports, "build_report", lambda *args: build(*args, now=NOW))
    token = "pe_coach_" + secrets.token_hex(32)
    monkeypatch.setattr(metrics.settings, "PETEEEBOT_COACH_PROFILE_ID", runtime.b)
    monkeypatch.setattr(
        metrics.settings,
        "PETEEEBOT_COACH_KEY_SHA256",
        SecretStr(hashlib.sha256(token.encode()).hexdigest()),
    )
    from pete_e.application.orchestrator import Orchestrator
    from pete_e.application.morning_report import MorningReportOperation
    from pete_e.infrastructure.jefit_operations import JefitOperations
    from unittest.mock import Mock

    forbidden = Mock(side_effect=AssertionError("read triggered a command"))
    for method in (
        "run_weekly_calibration",
        "run_cycle_rollover",
        "run_daily_sync",
        "run_withings_only_sync",
        "send_telegram_message",
    ):
        monkeypatch.setattr(Orchestrator, method, forbidden)
    monkeypatch.setattr(MorningReportOperation, "execute", forbidden)
    monkeypatch.setattr(JefitOperations, "daily", forbidden)
    path = "/api/v1/coach_report?report="
    with TestClient(api.app, headers={"Authorization": "Bearer " + token}) as client:
        # A sequence survives rollback, so even swallowed write attempts fail the test.
        with runtime.pool.connection() as conn:
            conn.execute("""
                CREATE SEQUENCE read_guard;
                CREATE FUNCTION track_write() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN PERFORM nextval('read_guard'); RETURN NULL; END $$;
                DO $$ DECLARE t regclass; BEGIN
                  FOR t IN SELECT oid FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r'
                  LOOP EXECUTE format('CREATE TRIGGER guard_write BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION track_write()',t);
                  END LOOP;
                END $$;
            """)
        for kind in ["morning", "weekly"]:
            response = client.get(path + kind)
            assert response.status_code == 200, response.text
            forbidden.assert_not_called()
            with runtime.pool.connection() as conn:
                assert not conn.execute("SELECT is_called FROM read_guard").fetchone()[0]
            assert response.headers["cache-control"] == "no-store"
            result = response.json()
            assert result["latest_logged_day"]["protein_g"] == 25
            assert "secret" not in response.text
            subprocess.run(
                [
                    "node",
                    "--input-type=module",
                    "-e",
                    """
                import { setup } from './integrations/chatgpt/test/support.js';
                import { readFileSync } from 'node:fs';
                import assert from 'node:assert/strict';
                const data=JSON.parse(readFileSync(0,'utf8'));
                const { call, env }=await setup();
                env.PETE_COACH_TOKEN='pe_coach_'+'b'.repeat(64);
                globalThis.fetch=async()=>Response.json(data);
                assert.deepEqual((await call('get_coach_report',{report:data.report})).report,data);
            """,
                ],
                input=json.dumps(result),
                text=True,
                check=True,
            )
            if kind == "morning":
                assert result[kind]["pete"]["baselines"]["weight_avg_7d_kg"] == 74
                assert result[kind]["overnight"]["start"] == "2026-06-14T23:30:00+01:00"
            else:
                completed = result[kind]["completed"]
                assert completed["recorded"]["run_km"] == 5
                assert len(completed["reported_outcomes"]) == 1
                assert completed["reported_outcomes"][0]["performed_on"] == "2026-06-09"
        with runtime.pool.connection() as conn:
            conn.execute("UPDATE training_plan_workouts SET reps=6 WHERE id=%s", (workout,))
        assert client.get(path + "weekly").json()["weekly"]["completed"]["reported_outcomes"] == []


def test_separate_owner_approval(runtime, monkeypatch):
    from uuid import uuid4
    from tests.test_maintenance import session
    from pete_e.domain.auth import ROLE_OPERATOR
    from pete_e.infrastructure.coach_reads import evidence

    with runtime.pool.connection() as conn:
        conn.execute("""INSERT INTO auth_users(id, username, username_normalized, password_hash)
               VALUES (1, 'approval-test', 'approval-test', 'synthetic')""")
        conn.execute("INSERT INTO auth_user_roles(user_id, role_name) VALUES (1, 'owner')")
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_COACH_PROFILE_ID", runtime.b)
    path = "/console/coach/approve"
    payload = dict(
        approved=True, request_id=str(uuid4()), event=dict(kind="priority", priority="Race")
    )
    _, request = session(monkeypatch)
    monkeypatch.setattr(dependencies, "get_dal", lambda: PostgresDal(runtime.pool))
    with TestClient(api.app, cookies=request.cookies, headers=request.headers) as client:
        for key in ["authorization", "x-api-key"]:
            assert (
                client.post(
                    path, json=payload, headers={key: "Bearer pe_coach_" + "a" * 64}
                ).status_code
                == 403
            )
        assert client.post(path, json=dict(payload, profile_id=runtime.a)).status_code == 422
        for _ in range(2):
            assert client.post(path, json=payload).status_code == 200
        payload["event"]["priority"] = "Strength"
        assert client.post(path, json=payload).status_code == 422
        complete = dict(
            approved=True,
            request_id=str(uuid4()),
            event=dict(kind="complete", date="2025-06-01", complete=True),
        )
        assert client.post(path, json=complete).status_code == 422
        with runtime.pool.connection() as conn:
            conn.execute(
                """INSERT INTO nutrition_log(profile_id,local_date,eaten_at,protein_g,carbs_g,
          fat_g,calories_est,source,confidence,dedupe_fingerprint,raw_payload_json)
          VALUES (%s,'2025-06-01','2025-06-01 07:12+00',25,30,10,310,'test','high','meal','{}')""",
                (runtime.b,),
            )
        assert client.post(path, json=complete).status_code == 200
        client.headers.pop(dependencies.CSRF_HEADER_NAME)
        assert client.post(path, json=payload).status_code == 403
    _, request = session(monkeypatch, ROLE_OPERATOR)
    with TestClient(api.app, cookies=request.cookies, headers=request.headers) as client:
        assert client.post(path, json=payload).status_code == 403
    with runtime.pool.connection() as conn:
        now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        assert not evidence(conn, runtime.a, "Europe/London", {}, now)[1]
        events = evidence(conn, runtime.b, "Europe/London", {}, now)[1]
        assert len(events) == 2 and events[0]["priority"] == "Race"
        assert events[1]["snapshot"] == {"meals_logged": 1}
