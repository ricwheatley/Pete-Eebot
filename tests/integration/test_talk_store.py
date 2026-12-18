from types import SimpleNamespace
from uuid import uuid4

import pytest

from pete_e.application.exceptions import ConflictError, NotFoundError
from pete_e.infrastructure.schema_migrations import upgrade_database
from pete_e.infrastructure.talk_repository import TalkRepository
from tests.integration import test_food as food

runtime = food.runtime

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("runtime", ["20261231_product_labels"], indirect=True)
def test_upgrade_private_threads_bounded_context_and_erasure(runtime):
    assert upgrade_database(runtime.dsn).current_revision == "20270104_body_measurements"
    with runtime.pool.connection() as conn:
        conn.execute("""INSERT INTO auth_users(id,username,username_normalized,password_hash)
                      VALUES(1,'demo','demo','fake'),(2,'other','other','fake')""")
    a = TalkRepository(runtime.pool, runtime.a, 1)
    b = TalkRepository(runtime.pool, runtime.b, 1)
    other = TalkRepository(runtime.pool, runtime.a, 2)
    thread = uuid4()
    assert a.preference("brief") == "brief"
    for index in range(42):
        cmd = SimpleNamespace(event_id=uuid4(), thread_id=thread, version=index)
        seen, recent, detail = a.begin(cmd, "hash", "private question")
        assert not seen and len(recent) == min(index, 6) and detail == "brief"
        assert a.begin(cmd, "hash", "private question")[0]["answer"] is None
        with pytest.raises(ConflictError):
            a.clear(thread, index + 1)
        a.finish(cmd.event_id, {"text": f"turn {index}"})
    assert a.history()["turns"][0]["position"] == 3
    assert len(a.history(thread, 3)["turns"]) == 2
    for store in (b, other):
        assert not store.history()["threads"] and not store.history()["detail"]
        with pytest.raises(NotFoundError):
            store.history(thread)
        with pytest.raises(NotFoundError):
            store.event(cmd.event_id)
        with pytest.raises(ConflictError):
            store.clear(thread, 42)
    with pytest.raises(ConflictError):
        a.clear(thread, 41)
    a.clear(thread, 42)
    assert a.preference(None) is None
    assert not a.history()["threads"]
    with pytest.raises(ConflictError):
        a.begin(cmd, "hash", "private question")
    with pytest.raises(ConflictError):
        a.finish(cmd.event_id, {"text": "late"})
    with runtime.pool.connection() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM talk_turns WHERE cleared AND answer IS NULL AND question IS NULL AND request_hash IS NULL"
            ).fetchone()[0]
            == 42
        )
    assert upgrade_database(runtime.dsn).compatible


@pytest.mark.parametrize("runtime", ["20270101_native_talk"], indirect=True)
def test_existing_reply_setting_survives_focus_upgrade(runtime):
    from psycopg.errors import CheckViolation

    with runtime.pool.connection() as conn:
        conn.execute("""INSERT INTO auth_users(id,username,username_normalized,password_hash)
                      VALUES(1,'demo','demo','fake'),(2,'other','other','fake')""")
        conn.execute("INSERT INTO talk_preferences VALUES (%s,1,'brief')", (runtime.a,))
    assert upgrade_database(runtime.dsn).current_revision == "20270104_body_measurements"
    a = TalkRepository(runtime.pool, runtime.a, 1)
    assert a.history()["detail"] == "brief" and a.focus() is None
    assert a.preference("protein", field="focus") == "protein"
    assert a.history()["detail"] == "brief"
    assert TalkRepository(runtime.pool, runtime.a, 2).focus() is None
    assert TalkRepository(runtime.pool, runtime.b, 1).focus() is None
    with pytest.raises(CheckViolation):
        a.preference("ignore constraints", field="focus")
    a.preference(None)
    assert a.focus() == "protein"
    a.preference(None, field="focus")
    with runtime.pool.connection() as conn:
        assert not conn.execute("SELECT FROM talk_preferences").fetchall()
    assert upgrade_database(runtime.dsn).compatible
