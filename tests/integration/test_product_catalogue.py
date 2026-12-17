"""Exercise the real profile and receipt boundaries without retailer lookups."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from uuid import uuid4

import pytest

from pete_e.application.exceptions import BadRequestError, ConflictError, NotFoundError
from pete_e.application.food import Add, Amend, Check, Meal, Preview, Product
from pete_e.domain.food_products import ProductRef
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.application.test_food_products import LABEL, portion
from tests.integration import test_food as food

runtime = food.runtime
browser = food.browser
pytestmark = pytest.mark.integration


def product(engine, label=LABEL, prior=None):
    return Product(
        action="product",
        event_id=uuid4(),
        scope=engine.scope,
        checked=True,
        label=label,
        revision=prior["revision"] if prior else 0,
        product_id=prior["product_id"] if prior else None,
    )


def meal(receipt, quantity=100, **overrides):
    ref = ProductRef(product_id=receipt["product_id"], revision=receipt["revision"])
    return Meal(
        meal_label="Bowl", ingredients=[portion(quantity, ref=ref)], **overrides
    )


def add(engine, value):
    return Add(event_id=uuid4(), scope=engine.scope, action="add", meal=value)


@pytest.mark.parametrize("runtime", ["20261230_food"], indirect=True)
def test_receipt_snapshot_and_revision_safe_recalculation(runtime):
    assert upgrade_database(runtime.dsn).current_revision == "20261231_product_labels"
    engine = food.service(runtime, runtime.a)
    create = product(engine)
    first = engine.execute(create)
    assert first == engine.execute(create)
    assert first == engine.execute(
        Check(event_id=create.event_id, action="check", scope=engine.scope)
    )
    with pytest.raises(ConflictError):
        engine.execute(create.model_copy(update={"checked": False}))
    saved = engine.execute(
        food.save(engine, meal=meal(first, 50, protein_g=400, carbs_g=400, fat_g=400))
    )
    assert saved["meal"]["protein_g"] == 5 and saved["meal"]["calories_est"] == 62.5
    changed = LABEL.model_copy(
        update={
            "nutrition": LABEL.nutrition.model_copy(
                update={"protein_g": 20, "estimated_total_calories": 180}
            )
        }
    )
    second = engine.execute(product(engine, changed, first))
    assert second["revision"] == 2 and len(engine.catalogue()["products"]) == 1
    with pytest.raises(ConflictError):
        engine.execute(product(engine, changed, first))
    command = food.log(engine)
    logged = engine.execute(command, now=food.NOW)
    assert logged == engine.execute(command)
    assert logged["meal"]["protein_g"] == 5
    view = engine.day(food.LOCAL)
    entry = view["entries"][0]
    assert entry["source"] == "product_label"
    assert entry["breakdown"][0]["label"]["nutrition"]["protein_g"] == 10
    assert entry["ingredients"][0]["name"] == "Fixture Synthetic cereal"
    correction = Amend(
        log_id=entry["id"],
        revision=entry["revision"],
        event_id=uuid4(),
        action="amend",
        scope=engine.scope,
        meal=meal(first, 30),
    )
    amended = engine.execute(correction)
    assert amended["log_id"] == entry["id"] and amended["meal"]["protein_g"] == 3
    assert engine.day(food.LOCAL)["summary"]["total_estimated_calories"] == 37.5
    with pytest.raises(ConflictError):
        engine.execute(correction.model_copy(update={"event_id": uuid4()}))
    new = engine.execute(add(engine, meal(second, 30)))
    assert new["meal"]["protein_g"] == 6
    assert upgrade_database(runtime.dsn).compatible
    assert engine.execute(command) == logged
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT revision,checked_by FROM food_product_labels ORDER BY revision"
        ).fetchall() == [(1, 1), (2, 1)]


def test_isolation_barcode_concurrency_and_explicit_override(runtime):
    a, b = (food.service(runtime, key) for key in (runtime.a, runtime.b))
    request = product(a)
    with ThreadPoolExecutor(max_workers=2) as pool:
        r1, r2 = pool.map(a.execute, (request, request))
    assert r1 == r2
    with pytest.raises(ConflictError):
        a.execute(product(a, LABEL.model_copy(update={"barcode": "02000000000008"})))
    assert b.catalogue()["products"] == []
    with pytest.raises(NotFoundError):
        b.execute(product(b, prior=r1))
    with pytest.raises(NotFoundError):
        b.execute(Check(action="check", scope=b.scope, event_id=request.event_id))
    with pytest.raises(BadRequestError):
        b.execute(add(b, meal(r1)))
    with pytest.raises(BadRequestError):
        b.preview(Preview(scope=b.scope, ingredients=meal(r1).ingredients))
    assert b.day()["entries"] == []
    assert b.execute(product(b))["product_id"] != r1["product_id"]
    with pytest.raises(BadRequestError):
        a.execute(product(a, LABEL.model_copy(update={"checked_on": date.max})))
    with pytest.raises(BadRequestError):
        a.execute(product(a).model_copy(update={"checked": False}))
    custom = meal(
        r1,
        50,
        override=True,
        protein_g=8,
        carbs_g=6,
        fat_g=1,
        estimated_total_calories=75,
    )
    receipt = a.execute(add(a, custom))
    assert (
        receipt["meal"]["totals"]["protein_g"] == 5
        and receipt["meal"]["protein_g"] == 8
    )
    assert a.day()["entries"][0]["source"] == "manual_override"
    assert a.day()["summary"]["total_estimated_calories"] == 75
    with pytest.raises(BadRequestError):
        a.execute(add(a, meal(r1, 10000)))
    assert a.day()["summary"]["meals_logged"] == 1


def test_old_manual_receipts_and_saved_meals_survive(runtime):
    from hashlib import sha256
    import json

    engine = food.service(runtime, runtime.a)
    cmd = food.save(engine)
    wire = cmd.model_dump(mode="json")
    snapshot = wire["meal"]
    snapshot.pop("override")
    for item in snapshot["ingredients"]:
        item.pop("product")
        item.pop("estimate")
    digest = sha256(json.dumps(wire, separators=(",", ":")).encode()).hexdigest()
    from psycopg.types.json import Jsonb

    with runtime.pool.connection() as conn:
        conn.execute(
            """INSERT INTO food_receipts
            (profile_id,action,event_id,slot,version,request_hash,meal)
            VALUES (%s,'save',%s,'breakfast',1,%s,%s)""",
            (
                runtime.a,
                cmd.event_id,
                digest,
                Jsonb(snapshot | {"calories_est": 245.0}),
            ),
        )
    assert engine.execute(cmd)["version"] == 1
    assert engine.execute(food.log(engine))["meal"]["calories_est"] == 245
