"""Browser pairing and bearer authorisation with disposable PostgreSQL and no live records."""

import hashlib
import secrets
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import dependencies, nutrition
from pete_e.application.nutrition_service import NutritionService
from pete_e.application.profile_service import ProfileService
from pete_e.domain.auth import ROLE_OPERATOR, ROLE_OWNER
from pete_e.infrastructure import postgres_dal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from tests.integration import test_provider_connections_integration as support
from tests.integration.test_nutrition_adapter import BASE, MEAL
from tests.test_maintenance import session

runtime = support.runtime
pytestmark = pytest.mark.integration
PAGE = "/console/maintenance/nutrition"
MANAGE = PAGE + "/manage"
SUMMARY = "/api/v1/nutrition/daily-summary?date=2026-06-19"


@pytest.fixture
def setup(runtime, monkeypatch):
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: runtime.pool)
    monkeypatch.setattr(dependencies, "_edge_security_repository", dependencies.PostgresEdgeSecurityRepository(runtime.pool))
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_KEY_SHA256", None)
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_PROFILE_ID", None)
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_WRITES", False)
    with runtime.pool.connection() as conn:
        conn.execute(
            """INSERT INTO auth_users(id, username, username_normalized, password_hash)
               VALUES (1, 'reader-test', 'reader-test', 'synthetic')"""
        )
        conn.execute("INSERT INTO auth_user_roles(user_id, role_name) VALUES (1, 'owner')")
    _, request = session(monkeypatch, ROLE_OWNER)
    events = []
    monkeypatch.setattr(dependencies, "audit_command_event", lambda *args, **kwargs: events.append(kwargs))
    profiles = ProfileService(PostgresProfileRepository(runtime.pool))
    meals = NutritionService(postgres_dal.PostgresDal(runtime.pool))
    monkeypatch.setattr(nutrition, "get_profile_service", lambda: profiles)
    monkeypatch.setattr(nutrition, "get_nutrition_service", lambda: meals)
    token = "pe_nut_" + secrets.token_hex(32)
    fingerprint = hashlib.sha256(token.encode()).hexdigest()
    form = {"profile_id": str(runtime.b), "action": "pair", "confirmation": "READ", "fingerprint": fingerprint}
    with TestClient(api.app, cookies=request.cookies, headers=request.headers) as owner, \
            TestClient(api.app, headers={"Authorization": "Bearer " + token}) as reader:
        yield SimpleNamespace(owner=owner, reader=reader, form=form, meals=meals, events=events, token=token)


def revoke_form(runtime):
    with runtime.pool.connection() as conn:
        key = conn.execute("SELECT pairing_id FROM nutrition_reader").fetchone()[0]
    return {"action": "revoke", "pairing_id": str(key), "confirmation": "REVOKE"}


def test_reader_is_explicit_scoped_read_only_and_revocable(setup, runtime):
    owner, reader, form = setup.owner, setup.reader, setup.form
    page = owner.get(PAGE)
    assert page.status_code == 200 and "Choose an active profile" in page.text
    assert page.headers["cache-control"] == "no-store"
    assert reader.get(SUMMARY).status_code == 401
    accepted = owner.post(MANAGE, json=form)
    assert accepted.status_code == 200, accepted.text
    assert accepted.headers["cache-control"] == "no-store"
    assert owner.post(MANAGE, json=form | {"profile_id": str(runtime.a)}).status_code == 409
    old_revoke = revoke_form(runtime)
    panel = owner.get(PAGE).text
    assert old_revoke["pairing_id"] in panel and "Revoke access" in panel
    assert form["fingerprint"] not in panel + accepted.text + str(setup.events)
    assert setup.token not in panel + accepted.text + str(setup.events)
    a = setup.meals.log_macros_for_profile(runtime.a, MEAL, timezone_name="Europe/London")
    b = setup.meals.log_macros_for_profile(runtime.b, MEAL, timezone_name="Europe/London")
    assert reader.get(SUMMARY).json()["meals_logged"] == 1
    assert reader.get(BASE, params={"log_id": a["id"]}).status_code == 404
    assert reader.get(BASE, params={"client_event_id": MEAL["client_event_id"]}).json()["id"] == b["id"]
    assert reader.get(SUMMARY + "&profile=a").status_code == 403
    assert reader.get(SUMMARY, headers={"Authorization": "Bearer pe_nut_" + secrets.token_hex(32)}).status_code == 401
    assert reader.post(BASE, json=MEAL).status_code == 403
    assert reader.patch(BASE + "/" + str(b["id"]), json={"fat_g": 20},
                        headers={"If-Match": '"' + b["revision"] + '"'}).status_code == 403
    assert reader.get("/api/v1/metrics_overview?date=2026-06-19").status_code == 401
    assert owner.post(MANAGE, json=old_revoke).status_code == 200
    assert reader.get(SUMMARY).status_code == 401
    assert owner.post(MANAGE, json=form).status_code == 200
    assert owner.post(MANAGE, json=old_revoke).status_code == 409
    assert reader.get(SUMMARY).status_code == 200


def test_reader_cannot_bypass_disabled_profile_owner_or_server_controls(setup, runtime, monkeypatch):
    owner, reader, form = setup.owner, setup.reader, setup.form
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.a,))
    assert owner.post(MANAGE, json=form | {"profile_id": str(runtime.a)}).status_code == 409
    assert owner.post(MANAGE, json=form).status_code == 200
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_WRITES", True)
    assert reader.get(SUMMARY).status_code == 401
    assert reader.post(BASE, json=MEAL).status_code == 401
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_WRITES", False)
    assert reader.get(SUMMARY).status_code == 200
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.b,))
    assert reader.get(SUMMARY).status_code == 401
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_active=true WHERE id=%s", (runtime.b,))
        conn.execute("DELETE FROM auth_user_roles WHERE user_id=1")
    assert reader.get(SUMMARY).status_code == 401
    assert "Access suspended" in owner.get(PAGE).text


def test_only_owner_with_csrf_can_pair_explicitly(setup, monkeypatch):
    owner, reader, form = setup.owner, setup.reader, setup.form
    for invalid in ({"writes": "true"}, {"confirmation": "YES"}, {"profile_id": "0"},
                    {"fingerprint": setup.token}, {"profile_id": None}, {"action": "write"}):
        assert owner.post(MANAGE, json=form | invalid).status_code == 400
    assert reader.post(MANAGE, json=form).status_code == 401
    assert reader.get(PAGE, follow_redirects=False).status_code == 303
    assert owner.post(MANAGE, json=form, headers={dependencies.CSRF_HEADER_NAME: "invalid"}).status_code == 403
    session(monkeypatch, ROLE_OPERATOR)
    assert owner.get(PAGE).status_code == 403
    assert owner.post(MANAGE, json=form).status_code == 403
    assert reader.get(SUMMARY).status_code == 401


ACCESS = "/api/v1/nutrition/access"


def switch_form(runtime, *, enable=True):
    return revoke_form(runtime) | {
        "action": "enable_writes" if enable else "disable_writes",
        "confirmation": "WRITE" if enable else "READ",
    }


@pytest.mark.parametrize("runtime", ["20261225_nutrition_reader"], indirect=True)
def test_upgrade_preserves_existing_pairing_without_granting_writes(setup, runtime):
    from pete_e.infrastructure.schema_migrations import upgrade_database

    assert setup.owner.post(MANAGE, json=setup.form).status_code == 200
    previous = revoke_form(runtime)
    upgrade_database(runtime.dsn)
    assert revoke_form(runtime) == previous
    assert setup.reader.get(ACCESS).json() == {
        "management": "console", "writes_enabled": False, "revision": None,
    }
    assert setup.reader.get(SUMMARY).status_code == 200
    assert setup.reader.post(BASE, json=MEAL).status_code == 403


def test_permission_changes_are_explicit_reversible_and_bound_to_one_pairing(setup, runtime):
    owner, reader = setup.owner, setup.reader
    assert owner.get(ACCESS).status_code == 401
    assert owner.post(MANAGE, json=setup.form).status_code == 200
    form = switch_form(runtime)
    page = owner.get(PAGE).text
    assert "Enable logging and corrections" in page and "Return to read-only" not in page
    assert owner.post(MANAGE, json=form | {"confirmation": "READ"}).status_code == 400
    assert owner.post(MANAGE, json=form | {"profile_id": str(runtime.a)}).status_code == 400
    assert owner.post(MANAGE, json=form, headers={dependencies.CSRF_HEADER_NAME: "bad"}).status_code == 403
    assert reader.post(MANAGE, json=form).status_code == 401
    assert reader.get(ACCESS).json()["writes_enabled"] is False
    assert owner.post(MANAGE, json=form).status_code == 200
    page = owner.get(PAGE).text
    assert "Return to read-only" in page and "Enable logging and corrections" not in page
    access = reader.get(ACCESS)
    assert access.headers["cache-control"] == "no-store"
    assert access.json()["writes_enabled"] is True
    revision = {"X-Nutrition-Revision": access.json()["revision"]}
    assert reader.post(BASE, json=MEAL).status_code == 409
    assert reader.post(BASE, json=MEAL, headers=revision).status_code == 200
    assert reader.post(BASE + "?profile=a", json=MEAL, headers=revision).status_code == 403
    other = setup.meals.log_macros_for_profile(runtime.a, MEAL, timezone_name="Europe/London")
    assert reader.patch(BASE + "/" + str(other["id"]), json={"fat_g": 30},
                        headers=revision | {"If-Match": '"' + other["revision"] + '"'}).status_code == 404
    assert owner.post(MANAGE, json=switch_form(runtime, enable=False)).status_code == 200
    assert reader.get(ACCESS).json()["writes_enabled"] is False
    assert reader.get(SUMMARY).json()["meals_logged"] == 1
    assert reader.post(BASE, json=MEAL, headers=revision).status_code == 403
    assert owner.post(MANAGE, json=form).status_code == 409
    assert owner.post(MANAGE, json=switch_form(runtime)).status_code == 200
    assert reader.post(BASE, json=MEAL, headers=revision).status_code == 409
    assert owner.post(MANAGE, json=revoke_form(runtime)).status_code == 200
    assert reader.get(ACCESS).status_code == 401
    assert owner.post(MANAGE, json=setup.form).status_code == 200
    assert reader.get(ACCESS).json()["writes_enabled"] is False


def test_only_granting_owner_can_elevate_an_active_pairing(setup, runtime, monkeypatch):
    from uuid import UUID

    from pete_e.application.exceptions import ConflictError
    from pete_e.infrastructure import nutrition_reader

    assert setup.owner.post(MANAGE, json=setup.form).status_code == 200
    form = switch_form(runtime)
    with runtime.pool.connection() as conn:
        conn.execute(
            """INSERT INTO auth_users(id, username, username_normalized, password_hash)
               VALUES (2, 'other-owner', 'other-owner', 'synthetic')"""
        )
        conn.execute("INSERT INTO auth_user_roles(user_id, role_name) VALUES (2, 'owner')")
    with pytest.raises(ConflictError):
        nutrition_reader.set_write_access(pairing_id=UUID(form["pairing_id"]), owner_id=2, enable=True)
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.b,))
    assert setup.owner.post(MANAGE, json=form).status_code == 409
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_active=true WHERE id=%s", (runtime.b,))
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_PROFILE_ID", runtime.b)
    assert setup.owner.post(MANAGE, json=form).status_code == 409
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_NUTRITION_PROFILE_ID", None)
    session(monkeypatch, ROLE_OPERATOR)
    assert setup.owner.post(MANAGE, json=form).status_code == 403


def test_console_permission_through_worker_and_database(setup, runtime):
    from tests.integration.test_nutrition_adapter import run_worker

    assert setup.owner.post(MANAGE, json=setup.form).status_code == 200
    assert setup.owner.post(MANAGE, json=switch_form(runtime)).status_code == 200
    run_worker(setup.reader, runtime, "--console")
    assert setup.owner.post(MANAGE, json=switch_form(runtime, enable=False)).status_code == 200
    assert setup.reader.get(ACCESS).json()["writes_enabled"] is False
    assert setup.reader.get(SUMMARY).json()["total_estimated_calories"] == 667
