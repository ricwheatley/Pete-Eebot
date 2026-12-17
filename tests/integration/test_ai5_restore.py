"""Rehearse restoring native state with synthetic profiles and a fake provider."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from psycopg_pool import ConnectionPool

from pete_e.application.exceptions import NotFoundError
from pete_e.domain.ai import UseCase
from pete_e.infrastructure.ai_usage import UsageLedger
from pete_e.infrastructure.schema_migrations import inspect_database
from pete_e.infrastructure.talk_repository import TalkRepository
from tests.integration import test_food as food
from tests.integration import test_product_catalogue as products
from tests.integration import test_talk_integration as talk

pytestmark = pytest.mark.integration
runtime = food.runtime
browser = food.browser
food_ai = food.food_ai
enabled = talk.enabled


@pytest.fixture
def restore(disposable_database_factory):
    # CI has CREATE DATABASE but does not require server-matched dump utilities.
    def copy(source):
        return disposable_database_factory("ai5restore", template_dsn=source)

    return copy


def test_recover_native_state(runtime, browser, enabled, restore):
    engine = food.service(runtime, runtime.a)
    label = engine.execute(products.product(engine))
    engine.execute(food.save(engine, meal=products.meal(label, 50)))
    command = food.log(engine)
    receipt = engine.execute(command)
    catalogue = engine.catalogue()

    store = TalkRepository(runtime.pool, runtime.a, 1)
    store.preference("brief")
    store.preference("sleep", field="focus")
    first = talk.send(browser, talk.message(runtime, "Log a slice of bread"))
    updated = talk.send(
        browser, talk.message(runtime, "I only ate half of that.", first)
    )
    assert updated["answer"]["topic"] == "amended"
    assert updated["answer"]["log_id"] == first["answer"]["log_id"]
    before = engine.day()
    assert len(before["entries"]) == 2
    cleared = talk.send(browser, talk.message(runtime))
    store.clear(UUID(cleared["thread_id"]), 1)

    ledger = UsageLedger(runtime.pool)
    assert ledger.reserve(uuid4(), runtime.a, UseCase.NUTRITION, enabled.policy)
    costs = ledger.summary(runtime.a)
    assert any(row["held_nusd"] for row in costs)
    assert any(row["estimated_nusd"] for row in costs)
    runtime.pool.close()

    restored = restore(runtime.dsn)
    assert inspect_database(restored).compatible
    with ConnectionPool(restored, min_size=1, max_size=2) as pool:
        clone = SimpleNamespace(pool=pool)
        recovered = food.service(clone, runtime.a)
        assert recovered.execute(command) == receipt
        assert recovered.day() == before
        assert recovered.catalogue() == catalogue
        assert not food.service(clone, runtime.b).day()["entries"]
        assert not food.service(clone, runtime.b).catalogue()["products"]

        conversations = TalkRepository(pool, runtime.a, 1)
        history = conversations.history()
        assert (history["detail"], history["focus"]) == ("brief", "sleep")
        assert history["version"] == 2
        assert (
            conversations.event(UUID(updated["event_id"]))["answer"]
            == updated["answer"]
        )
        with pytest.raises(NotFoundError):
            conversations.event(UUID(cleared["event_id"]))
        with pytest.raises(NotFoundError):
            TalkRepository(pool, runtime.b, 1).event(UUID(updated["event_id"]))
        assert UsageLedger(pool).summary(runtime.a) == costs
        assert not UsageLedger(pool).summary(runtime.b)
