"""Native food transactions against isolated synthetic profiles."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pete_e.application.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    DataAccessError,
)
from pete_e.application.food import Add, Amend, Check, FoodService, Log, Meal, Save
from pete_e.domain.profile import UserProfile
from pete_e.infrastructure.food_repository import FoodRepository, FoodSession
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_provider_connections_integration as support

runtime = support.runtime
pytestmark = pytest.mark.integration
NOW = datetime(2026, 6, 18, 23, 30, tzinfo=timezone.utc)
LOCAL = date(2026, 6, 19)
MEAL = Meal(
    meal_label="Oats",
    protein_g=10,
    carbs_g=40,
    fat_g=5,
    ingredients=[dict(name="Oats", quantity=60, unit="g")],
)


def service(runtime, profile_id):
    return FoodService(
        FoodRepository(runtime.pool), UserProfile(profile_id, "test", "Demo"), 1
    )


def save(engine, version=0, meal=MEAL):
    return Save(
        scope=engine.scope,
        event_id=uuid4(),
        action="save",
        slot="breakfast",
        version=version,
        meal=meal,
    )


def log(engine):
    return Log(
        scope=engine.scope, event_id=uuid4(), action="log", slot="breakfast", version=1
    )


@pytest.mark.parametrize("runtime", ["20261229_ai_usage"], indirect=True)
def test_immutable_versions_replay_and_amendment(runtime):
    assert upgrade_database(runtime.dsn).current_revision == "20261230_food"
    engine = service(runtime, runtime.a)
    initial = save(engine)
    saved = engine.execute(initial)
    assert saved["version"] == 1 and saved == engine.execute(initial)
    with pytest.raises(ConflictError):
        engine.execute(save(engine))
    command = log(engine)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: engine.execute(command, now=NOW), range(2)))
    assert results[0] == results[1]
    original = results[0]
    assert original["local_date"] == LOCAL
    assert (
        engine.execute(
            Check(action="check", event_id=command.event_id, scope=engine.scope)
        )
        == original
    )
    with pytest.raises(ConflictError):
        engine.execute(log(engine), now=NOW)
    with pytest.raises(ConflictError):
        engine.execute(command.model_copy(update={"slot": "lunch"}))
    replacement = MEAL.model_copy(update={"meal_label": "Muesli", "fat_g": 9.0})
    assert engine.execute(save(engine, 1, replacement))["version"] == 2
    with pytest.raises(ConflictError):
        engine.execute(log(engine))
    view = engine.day(LOCAL)
    assert view["saved"]["breakfast"]["meal"]["meal_label"] == "Muesli"
    assert len(view["entries"]) == 1
    entry = view["entries"][0]
    assert entry["meal_label"] == "Oats" and entry["ingredients"][0]["quantity"] == 60
    assert view["summary"]["total_estimated_calories"] == 245
    assert entry["time"] == "00:30"
    half = Meal(
        meal_label="Half the oats",
        protein_g=5,
        carbs_g=20,
        fat_g=2.5,
        ingredients=[dict(name="Oats", quantity=30, unit="g")],
    )
    edit = Amend(
        event_id=uuid4(),
        scope=engine.scope,
        action="amend",
        revision=entry["revision"],
        log_id=entry["id"],
        meal=half,
    )
    receipt = engine.execute(edit)
    assert receipt == engine.execute(edit)
    assert engine.execute(command) == original
    assert receipt["log_id"] == entry["id"] and receipt["revision"] != entry["revision"]
    with pytest.raises(ConflictError):
        engine.execute(edit.model_copy(update={"event_id": uuid4()}))
    assert upgrade_database(runtime.dsn).compatible
    view = engine.day(LOCAL)
    assert view["entries"][0]["ingredients"][0]["quantity"] == 30
    assert view["summary"]["total_estimated_calories"] == 122.5
    assert view["summary"]["meals_logged"] == 1
    with runtime.pool.connection() as conn:
        previous = conn.execute(
            "SELECT previous_entry FROM food_receipts WHERE action='amend'"
        ).fetchone()[0]
        assert previous["meal_label"] == "Oats"


def test_isolation_invalid_inputs_and_manual_log(runtime):
    a, b = (service(runtime, key) for key in (runtime.a, runtime.b))
    a.execute(save(a))
    assert not b.day()["saved"]
    with pytest.raises(ConflictError):
        b.execute(log(a))
    with pytest.raises(ConflictError):
        b.execute(log(b))
    event = Add(scope=a.scope, action="add", event_id=uuid4(), meal=MEAL)
    receipt = a.execute(event)
    assert a.day()["entries"][0]["client_event_id"] == f"food-{event.event_id}"
    with pytest.raises(NotFoundError):
        b.execute(Check(action="check", scope=b.scope, event_id=event.event_id))
    with pytest.raises(NotFoundError):
        b.execute(
            Amend(
                event_id=uuid4(),
                scope=b.scope,
                action="amend",
                log_id=receipt["log_id"],
                revision=receipt["revision"],
                meal=MEAL,
            )
        )
    assert b.day()["summary"]["meals_logged"] == 0
    with pytest.raises(BadRequestError):
        b.execute(save(b, meal=MEAL.model_copy(update={"fat_g": 501})))
    with pytest.raises(ValidationError):
        Meal.model_validate(MEAL.model_dump() | {"profile_id": runtime.b})


def test_rollback_between_entry_and_receipt(runtime, monkeypatch):
    engine = service(runtime, runtime.a)
    event = Add(scope=engine.scope, action="add", event_id=uuid4(), meal=MEAL)
    with monkeypatch.context() as patch:
        patch.setattr(FoodSession, "record", lambda *a, **kw: None)
        with pytest.raises(DataAccessError, match="Could not verify the receipt"):
            engine.execute(event)
    assert not engine.day()["entries"]
    engine.execute(event)
    assert len(engine.day()["entries"]) == 1
