"""Exercise the private adapter against real FastAPI and disposable PostgreSQL only."""

import hashlib
import json
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pete_e import api
from pete_e.api_routes import dependencies, nutrition
from pete_e.application.nutrition_service import NutritionService
from pete_e.application.profile_service import ProfileService
from pete_e.infrastructure.postgres_dal import PostgresDal
from tests.integration import test_provider_connections_integration as support

runtime = support.runtime
pytestmark = pytest.mark.integration
BASE = "/api/v1/nutrition/log-macros"
MEAL = {
    "timestamp": "2026-06-18T23:15:00Z", "client_event_id": "synthetic-1",
    "protein_g": 40, "carbs_g": 65, "fat_g": 18, "fiber_g": 7, "alcohol_g": 0,
    "meal_label": "Test", "confidence": "low", "source": "photo_estimate",
    "notes": "Fixture", "context": "dinner", "estimated_total_calories": None,
}


@pytest.fixture
def client(runtime, monkeypatch):
    token = "pe_nut_" + secrets.token_hex(32)
    settings = dependencies.settings
    monkeypatch.setattr(settings, "PETEEEBOT_NUTRITION_KEY_SHA256", SecretStr(hashlib.sha256(token.encode()).hexdigest()))
    monkeypatch.setattr(settings, "PETEEEBOT_NUTRITION_PROFILE_ID", runtime.b)
    monkeypatch.setattr(settings, "PETEEEBOT_NUTRITION_WRITES", True)
    monkeypatch.setattr(dependencies, "_edge_security_repository", dependencies.PostgresEdgeSecurityRepository(runtime.pool))
    profiles = ProfileService(dependencies.PostgresProfileRepository(runtime.pool))
    meals = NutritionService(PostgresDal(runtime.pool))
    monkeypatch.setattr(nutrition, "get_nutrition_service", lambda: meals)
    monkeypatch.setattr(nutrition, "get_profile_service", lambda: profiles)
    with TestClient(api.app, headers={"Authorization": "Bearer " + token}) as test:
        yield test


def test_restricted_identity(client, runtime, monkeypatch):
    settings = dependencies.settings
    assert client.get("/api/v1/metrics_overview?date=2026-05-01").status_code == 401
    assert client.post("/nutrition/log-macros", json=MEAL).status_code == 403
    assert client.get(BASE + "?profile=b&log_id=1").status_code == 403
    assert client.post(BASE, json=MEAL, headers={"Authorization": "Bearer bad"}).status_code == 401
    assert client.post(BASE, json=MEAL, headers={"X-API-Key": "mixed"}).status_code == 401
    for bad in ({"profile_id": runtime.a}, {"photo": "x"}, {"timestamp": "2026-05-01"},
                {"fat_g": True}, {"client_event_id": None}, {"fiber_g": 501}):
        assert client.post(BASE, json=MEAL | bad).status_code == 400
    monkeypatch.setattr(settings, "PETEEEBOT_NUTRITION_WRITES", False)
    assert client.post(BASE, json=MEAL).status_code == 403
    assert client.get(BASE).status_code == 400
    assert client.get(BASE + "?client_event_id=a&log_id=1").status_code == 400
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.b,))
        assert conn.execute("SELECT COUNT(*) FROM nutrition_log").fetchone()[0] == 0
    assert client.get(BASE + "?log_id=1").status_code == 403
    monkeypatch.setattr(settings, "PETEEEBOT_NUTRITION_PROFILE_ID", None)
    assert client.get(BASE + "?log_id=1").status_code == 401
    monkeypatch.setattr(settings, "PETEEEBOT_NUTRITION_PROFILE_ID", runtime.a)
    monkeypatch.setattr(settings, "PETEEEBOT_NUTRITION_KEY_SHA256", None)
    assert client.get(BASE + "?log_id=1").status_code == 401


def test_create_race_conflict_update_and_owner(client, runtime, monkeypatch):
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(lambda _: client.post(BASE, json=MEAL), range(2)))
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert all(r.headers["cache-control"] == "no-store" for r in responses)
    assert sorted(r.json()["duplicate"] for r in responses) == [False, True]
    saved = client.get(BASE + "?client_event_id=synthetic-1").json()
    assert saved["local_date"] == "2026-06-19" and saved["calories_est"] == 582
    assert "raw_payload_json" not in saved
    assert client.post(BASE, json=MEAL | {"notes": "changed"}).status_code == 409
    assert client.post(BASE, json=MEAL | {"client_event_id": "other"}).status_code == 409
    key = str(saved["id"])
    url = BASE + "/" + key
    read = BASE + "?log_id=" + key
    match = {"If-Match": '"' + saved["revision"] + '"'}
    assert client.patch(url, json={"fiber_g": 3}).status_code == 400
    for bad in ({}, {"protein_g": None}, {"client_event_id": "x"}, {"fat_g": 500, "carbs_g": 500},
                {"protein_g": 0, "fat_g": 0, "carbs_g": 0}):
        assert client.patch(url, json=bad, headers=match).status_code == 400
    edit = {"alcohol_g": 5, "fiber_g": None, "protein_g": 85}
    result = client.patch(url, json=edit, headers=match)
    assert result.status_code == 200, result.text
    updated = result.json()
    assert updated["revision"] != saved["revision"] and updated["calories_est"] == 797
    assert updated["warnings"] == ["high_protein_single_entry"]
    assert client.get(read).json() == updated
    assert client.patch(url, json=edit, headers=match).status_code == 409
    assert client.post(BASE, json=MEAL).status_code == 409
    summary = "/api/v1/nutrition/daily-summary?date=2026-06-19"
    assert client.get(summary).json()["total_estimated_calories"] == 797
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_PROFILE_ID", runtime.a)
    assert client.get(summary).json()["meals_logged"] == 0
    assert client.get(read).status_code == 404
    assert client.get(BASE + "?client_event_id=synthetic-1").status_code == 404
    assert client.patch(url, json=edit, headers=match).status_code == 404
    assert client.post(BASE, json=MEAL).json()["duplicate"] is False


def test_read_rate_limit(client):
    for _ in range(dependencies.DEFAULT_COMMAND_RATE_LIMIT_MAX_REQUESTS):
        assert client.get(BASE + "?log_id=1").status_code == 404
    assert client.get(BASE + "?log_id=1").status_code == 429


def test_sites_worker_to_postgres(client, runtime):
    run_worker(client, runtime)


def run_worker(client, runtime, *options):
    """Bridge the real worker's synthetic requests directly to the in-process ASGI client."""
    script = Path(__file__).resolve().parents[2] / "integrations/chatgpt/test/bridge.js"
    with subprocess.Popen(
        ["node", str(script), *options], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as worker:
        try:
            for line in worker.stdout:
                request = json.loads(line)
                path = request["path"]
                assert path.startswith("/api/v1/nutrition/")
                headers = {"Content-Type": "application/json"}
                if "accessRevision" in request:
                    headers["X-Nutrition-Revision"] = request["accessRevision"]
                if "revision" in request:
                    headers["If-Match"] = request["revision"]
                response = client.request(
                    request["method"], path, headers=headers, content=request.get("body"),
                )
                print(json.dumps({"status": response.status_code, "data": response.json()}),
                      file=worker.stdin, flush=True)
            assert worker.wait(timeout=10) == 0
        finally:
            if worker.poll() is None:
                worker.kill()
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT profile_id, protein_g, calories_est FROM nutrition_log"
        ).fetchall() == [(runtime.b, 50, 667)]


def test_edit_collision_rollback_and_day_change(client):
    first = client.post(BASE, json=MEAL).json()
    second = client.post(BASE, json=MEAL | {"client_event_id": "synthetic-2", "protein_g": 20}).json()
    url = BASE + "/" + str(second["id"])
    match = {"If-Match": '"' + second["revision"] + '"'}
    assert client.patch(url, json={"protein_g": first["protein_g"]}, headers=match).status_code == 409
    assert client.get(BASE + "?client_event_id=synthetic-2").json() == second
    edit = {"timestamp": "2026-06-17T19:30:00+01:00", "estimated_total_calories": 0}
    moved = client.patch(url, json=edit, headers=match).json()
    assert moved["local_date"] == "2026-06-17"
    assert moved["calories_est"] == 0
    match = {"If-Match": '"' + moved["revision"] + '"'}
    cleared = client.patch(url, json={"estimated_total_calories": None}, headers=match).json()
    assert cleared["calories_est"] == 502
    summary = "/api/v1/nutrition/daily-summary?date=2026-06-"
    assert client.get(summary + "19").json()["meals_logged"] == 1
    assert client.get(summary + "17").json()["total_estimated_calories"] == 502
