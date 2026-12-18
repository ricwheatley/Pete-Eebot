"""Synthetic meal deletion, restoration and replay against PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest

from pete_e.application.exceptions import ConflictError, NotFoundError, DataAccessError
from pete_e.application.food import Check, DeleteMeal, RestoreMeal
from pete_e.application.nutrition_service import NutritionService
from pete_e.infrastructure import coach_reads
from pete_e.infrastructure.food_repository import FoodSession
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_food as food

pytestmark = pytest.mark.integration
runtime = food.runtime
browser = food.browser
food_ai = food.food_ai
LOCAL = food.LOCAL
NOW = food.NOW


def target(engine, receipt):
    return dict(
        scope=engine.scope,
        event_id=uuid4(),
        log_id=receipt["log_id"],
        revision=receipt["revision"],
    )


def delete(engine, receipt):
    return DeleteMeal(
        action="delete", confirmation="DELETE MEAL", **target(engine, receipt)
    )


def undo(engine, receipt):
    return RestoreMeal(action="restore", **target(engine, receipt))


def test_delete_undo_replay_totals_and_scope(runtime):
    engine = food.service(runtime, runtime.a)
    other = food.service(runtime, runtime.b)
    engine.execute(food.save(engine))
    original = engine.execute(food.log(engine), now=NOW)
    command = delete(engine, original)
    with pytest.raises(NotFoundError):
        other.execute(delete(other, original))
    with pytest.raises(ConflictError):
        other.execute(command)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(engine.execute, [command, command]))
    assert a == b and a["revision"] != original["revision"]
    assert (
        engine.execute(
            Check(scope=engine.scope, action="check", event_id=command.event_id)
        )
        == a
    )
    assert not other.day(LOCAL)["deleted"]
    view = engine.day(LOCAL)
    assert not view["entries"] and view["summary"]["meals_logged"] == 0
    assert view["summary"]["total_estimated_calories"] == 0
    assert view["deleted"][0]["revision"] == a["revision"]
    dal = PostgresDal(runtime.pool)
    nutrition = NutritionService(dal)
    assert not coach_reads.nutrition_days(runtime.pool, runtime.a, LOCAL, LOCAL)
    assert (
        dal.get_nutrition_daily_summaries_for_profile(runtime.a, LOCAL, LOCAL)[0][
            "meals_logged"
        ]
        == 0
    )
    assert not dal.get_nutrition_log_for_profile(
        runtime.a, log_id=a["log_id"], client_event_id=None
    )
    with pytest.raises(NotFoundError):
        nutrition.update_log_for_profile(runtime.a, a["log_id"], {"fat_g": 1})
    with pytest.raises(ConflictError):
        engine.execute(delete(engine, original))
    with pytest.raises(ConflictError):
        engine.execute(undo(engine, original))
    restore = undo(engine, a)
    restored = engine.execute(restore)
    assert engine.execute(restore) == restored
    assert restored["revision"] not in (original["revision"], a["revision"])
    assert engine.execute(command) == a  # old receipt cannot reapply the deletion
    current = engine.day(LOCAL)
    assert current["summary"]["total_estimated_calories"] == 245
    assert current["entries"][0]["id"] == original["log_id"]
    assert current["entries"][0]["ingredients"][0]["quantity"] == 60
    assert not current["deleted"]
    assert (
        coach_reads.nutrition_days(runtime.pool, runtime.a, LOCAL, LOCAL)[0][
            "protein_g"
        ]
        == 10
    )
    with runtime.pool.connection() as conn:
        rows = conn.execute(
            "SELECT action,actor_id,prior_revision FROM food_receipts WHERE actor_id IS NOT NULL ORDER BY created_at"
        ).fetchall()
    assert rows == [("delete", 1, original["revision"]), ("restore", 1, a["revision"])]


def test_saved_replacement_blocks_double_consumption(runtime, monkeypatch):
    engine = food.service(runtime, runtime.a)
    engine.execute(food.save(engine))
    first = engine.execute(food.log(engine), now=NOW)
    with monkeypatch.context() as m:
        m.setattr(FoodSession, "receipt", lambda *args: None)
        with pytest.raises(DataAccessError):
            engine.execute(delete(engine, first))
    assert len(engine.day(LOCAL)["entries"]) == 1
    receipt = engine.execute(delete(engine, first))
    second = engine.execute(food.log(engine), now=NOW + timedelta(minutes=1))
    with pytest.raises(ConflictError, match="already logged"):
        engine.execute(undo(engine, receipt))
    assert engine.day(LOCAL)["entries"][0]["id"] == second["log_id"]
    engine.execute(delete(engine, second))
    engine.execute(undo(engine, receipt))
    assert engine.day(LOCAL)["summary"]["meals_logged"] == 1


@pytest.mark.parametrize("runtime", ["20270102_coaching_focus"], indirect=True)
def test_upgrade_backfills_active_saved_slot_without_changing_old_revision(runtime):
    with runtime.pool.connection() as conn:
        log_id = conn.execute(
            """INSERT INTO nutrition_log
            (profile_id,dedupe_fingerprint,eaten_at,local_date,protein_g,carbs_g,fat_g,
             calories_est,source,confidence,raw_payload_json)
            VALUES (%s,'sample',%s,%s,10,40,5,245,'saved_meal','medium','{}') RETURNING id""",
            (runtime.a, NOW, LOCAL),
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO food_receipts
              (profile_id,event_id,action,request_hash,slot,version,meal,log_id,revision,local_date)
              VALUES (%s,%s,'log','sample','breakfast',1,'{}',%s,'sample',%s)""",
            (runtime.a, uuid4(), log_id, LOCAL),
        )
    for _ in range(2):
        assert (
            upgrade_database(runtime.dsn).current_revision == "20270104_body_measurements"
        )
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT saved_slot,saved_on,deleted_at,updated_at FROM nutrition_log WHERE id=%s",
            (log_id,),
        ).fetchone() == ("breakfast", LOCAL, None, None)


def test_delete_photo_requires_confirmation_and_undo_keeps_adjustments(
    runtime, browser, food_ai
):
    from base64 import b64encode
    from tests.application.test_native_ai import picture
    from pete_e.api_routes import dependencies

    path = "/console/food"
    engine = food.service(runtime, runtime.a)
    photo = browser.post(
        path + "/estimate",
        json=dict(
            scope=engine.scope,
            action="estimate",
            event_id=str(uuid4()),
            jpeg=b64encode(picture()).decode(),
        ),
    )
    assert photo.status_code == 200
    original = photo.json()
    body = delete(engine, original).model_dump(mode="json")
    assert browser.post(path, json=body | {"confirmation": ""}).status_code == 400
    assert (
        browser.post(
            path, json=body, headers={dependencies.CSRF_HEADER_NAME: "wrong"}
        ).status_code
        == 403
    )
    assert (
        browser.post(
            path, json=body | {"scope": food.service(runtime, runtime.b).scope}
        ).status_code
        == 409  # Stale Food scope is a conflict, as for edits.
    )
    assert len(engine.day()["entries"]) == 1
    result = browser.post(path, json=body)
    assert result.status_code == 200 and result.json()["action"] == "delete"
    assert 'data-restore="0"' in browser.get(path).text
    check = dict(action="check", scope=engine.scope, event_id=body["event_id"])
    assert browser.post(path, json=check).json() == result.json()
    restored = browser.post(
        path, json=undo(engine, result.json()).model_dump(mode="json")
    )
    assert restored.status_code == 200
    entry = engine.day()["entries"][0]
    assert entry["photo_percent"] == 100 and entry["ingredients"]
    half = dict(
        action="photo_portion",
        percent=50,
        log_id=entry["id"],
        revision=entry["revision"],
        scope=engine.scope,
        event_id=str(uuid4()),
    )
    assert browser.post(path, json=half).status_code == 200
    assert engine.day()["entries"][0]["photo_percent"] == 50 and len(food_ai.calls) == 1


def test_deleted_external_event_cannot_be_replayed_or_edited(runtime):
    nutrition = NutritionService(
        PostgresDal(runtime.pool), timezone_name="Europe/London"
    )
    payload = dict(
        client_event_id="synthetic-123",
        protein_g=10,
        carbs_g=30,
        fat_g=4,
        meal_label="External",
    )
    entry = nutrition.log_macros_for_profile(runtime.a, payload, now=NOW)
    engine = food.service(runtime, runtime.a)
    receipt = engine.execute(
        delete(engine, dict(log_id=entry["id"], revision=entry["revision"]))
    )
    with pytest.raises(ConflictError, match="deleted"):
        nutrition.log_macros_for_profile(runtime.a, payload, now=NOW)
    with pytest.raises(NotFoundError):
        nutrition.get_log_for_profile(
            runtime.a, log_id=None, client_event_id=payload["client_event_id"]
        )
    assert not engine.day(LOCAL)["entries"]
    engine.execute(undo(engine, receipt))
    recovered = nutrition.get_log_for_profile(
        runtime.a, log_id=None, client_event_id=payload["client_event_id"]
    )
    assert recovered["id"] == entry["id"] and recovered["revision"] != entry["revision"]
    assert recovered["meal_label"] == "External"


def test_restore_copy_keeps_deleted_entry_out_until_undo(
    runtime, disposable_database_factory
):
    from types import SimpleNamespace
    from psycopg_pool import ConnectionPool

    engine = food.service(runtime, runtime.a)
    engine.execute(food.save(engine))
    logged = engine.execute(food.log(engine), now=NOW)
    event = delete(engine, logged)
    receipt = engine.execute(event)
    runtime.pool.close()
    dsn = disposable_database_factory("restoremeal", template_dsn=runtime.dsn)
    with ConnectionPool(dsn, min_size=1, max_size=2) as pool:
        clone = food.service(SimpleNamespace(pool=pool), runtime.a)
        assert not clone.day(LOCAL)["entries"]
        assert clone.execute(event) == receipt
        clone.execute(undo(clone, receipt))
        assert clone.day(LOCAL)["entries"][0]["id"] == logged["log_id"]
