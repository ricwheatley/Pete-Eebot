"""Native food transactions against isolated synthetic profiles."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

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
    assert upgrade_database(runtime.dsn).current_revision == "20270104_body_measurements"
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


@pytest.fixture
def browser(runtime, monkeypatch):
    from fastapi.testclient import TestClient
    from pete_e import api
    from pete_e.api_routes import dependencies
    from pete_e.application.profile_service import ProfileService
    from pete_e.domain.auth import ROLE_OPERATOR
    from pete_e.infrastructure.profile_repository import PostgresProfileRepository
    from pete_e.infrastructure.postgres_dal import PostgresDal
    from tests.test_maintenance import session

    _, request = session(monkeypatch, ROLE_OPERATOR)
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO auth_users(id,username,username_normalized,password_hash) VALUES (1,'demo','demo','synthetic')"
        )
        conn.execute(
            "INSERT INTO auth_user_profiles(user_id,profile_id) VALUES (1,%s)",
            (runtime.a,),
        )
    profiles = ProfileService(PostgresProfileRepository(runtime.pool))
    monkeypatch.setattr(dependencies, "get_dal", lambda: PostgresDal(runtime.pool))
    monkeypatch.setattr(dependencies, "get_profile_service", lambda: profiles)
    with TestClient(
        api.app, cookies=request.cookies, headers=request.headers
    ) as client:
        yield client


def test_browser_session_and_receipts(runtime, browser):
    import re
    import json
    from pete_e.api_routes import dependencies
    from pete_e import api
    from fastapi.testclient import TestClient

    path = "/console/food"
    with TestClient(api.app, follow_redirects=False) as anonymous:
        assert anonymous.get(path).status_code == 303
        assert anonymous.post(path, json={}).status_code == 401
    page = browser.get(path)
    assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
    assert "Quick log" in page.text and 'href="/console/food"' in page.text
    scope = re.search('data-scope="([0-9a-f]{64})"', page.text).group(1)
    assert scope == service(runtime, runtime.a).scope
    payload = save(service(runtime, runtime.a)).model_dump(mode="json")
    payload["meal"]["meal_label"] = "<script>alert(1)</script>"
    assert (
        browser.post(
            path, json=payload, headers={dependencies.CSRF_HEADER_NAME: "wrong"}
        ).status_code
        == 403
    )
    assert (
        browser.post(
            path, json=payload, headers={"Authorization": "Bearer fake"}
        ).status_code
        == 403
    )
    assert (
        browser.post(path, json=payload | {"profile_id": runtime.b}).status_code == 400
    )
    assert browser.post(path, json=payload | {"bad": "x" * 66000}).status_code == 413
    assert not service(runtime, runtime.a).day()["saved"]
    saved = browser.post(path, json=payload)
    assert saved.status_code == 200 and saved.json()["version"] == 1
    assert "<script>alert" not in browser.get(path).text
    assert "no-store" in saved.headers["cache-control"]
    command = log(service(runtime, runtime.a)).model_dump(mode="json")
    receipt = browser.post(path, json=command)
    assert receipt.status_code == 200 and receipt.json()["log_id"]
    check = dict(action="check", scope=scope, event_id=command["event_id"])
    assert browser.post(path, json=check).json() == receipt.json()
    page = browser.get(path)
    state = json.loads(
        re.search('<template id="food-state">(.*?)</template>', page.text).group(1)
    )
    assert state["summary"]["meals_logged"] == 1
    assert state["entries"][0]["id"] == receipt.json()["log_id"]
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE auth_user_profiles SET profile_id=%s WHERE user_id=1", (runtime.b,)
        )
    assert browser.post(path, json=check).status_code == 409
    assert (
        browser.post(
            path, json=check | {"scope": service(runtime, runtime.b).scope}
        ).status_code
        == 404
    )
    assert not service(runtime, runtime.b).day()["entries"]


@pytest.mark.parametrize("role", ["read_only", "owner"])
def test_standard_and_read_only_view_cannot_write_food(monkeypatch, role):
    from fastapi.testclient import TestClient
    from pete_e import api
    from tests.test_maintenance import session

    _, request = session(monkeypatch, role)
    if role == "owner":
        request.cookies["pete_standard_view"] = "1"
    with TestClient(
        api.app,
        cookies=request.cookies,
        headers=request.headers,
        follow_redirects=False,
    ) as client:
        assert client.post("/console/food", json={}).status_code == 403
        assert client.post("/console/food/preview", json={}).status_code == 403
        assert (
            client.post(
                "/console/food/estimate", json={"action": "upload_check"}
            ).status_code
            == 403
        )
        assert client.get("/console/food/products").status_code == 403
        assert client.get("/console/food").status_code == (
            303 if role == "owner" else 403
        )


@pytest.fixture
def food_ai(runtime, monkeypatch):
    from pete_e.application import composition
    from pete_e.application.ai_service import AIService, Ingredient, MealEstimate
    from pete_e.domain.ai import Policy, Reply, Usage, UseCase
    from pete_e.infrastructure.ai_image import clean_jpeg
    from pete_e.infrastructure.ai_usage import UsageLedger
    from tests.integration.test_ai_usage import ROUTE

    class Synthetic:
        def __init__(self):
            self.calls = []
            self.value = MealEstimate(
                confidence="medium",
                assumptions="One portion, no butter.",
                ingredients=[
                    Ingredient(
                        name="Bread",
                        grams=50,
                        kcal=800,
                        protein_g=5,
                        carbs_g=25,
                        fat_g=2,
                    )
                ],
            )

        def respond(self, request):
            self.calls.append(request)
            return Reply(
                "success",
                usage=Usage(input_tokens=20, cached_tokens=2, output_tokens=10),
                value=self.value,
            )

    provider = Synthetic()
    ai = AIService(
        "configured",
        provider=provider,
        ledger=UsageLedger(runtime.pool),
        clean_image=clean_jpeg,
        policy=Policy(
            enabled=True,
            native_food=True,
            profiles=(runtime.a,),
            daily_nusd=100000,
            monthly_nusd=200000,
            routes={UseCase.NUTRITION: ROUTE},
        ),
    )
    monkeypatch.setattr(composition, "provide_ai_service", lambda: ai)
    return provider


def test_estimation_requires_separate_opt_in(runtime, browser, food_ai, monkeypatch):
    from pete_e.application.composition import provide_ai_service

    ai = provide_ai_service()
    command = dict(
        event_id=str(uuid4()),
        scope=service(runtime, runtime.a).scope,
        action="estimate",
        description="Toast",
    )
    ai.policy = ai.policy.model_copy(update={"native_food": False})
    assert "Take photo" not in browser.get("/console/food").text
    assert browser.post("/console/food/estimate", json=command).status_code == 403
    assert not food_ai.calls


def test_mocked_photo_and_text_logging(runtime, browser, food_ai):
    import base64
    from tests.application.test_native_ai import picture
    from pete_e.infrastructure.ai_usage import UsageLedger

    page = browser.get("/console/food")
    assert 'capture="environment"' in page.text
    engine = service(runtime, runtime.a)
    path = "/console/food/estimate"
    command = dict(
        event_id=str(uuid4()),
        scope=engine.scope,
        action="estimate",
        description="Toast",
    )
    assert (
        browser.post(path, json=command | {"jpeg": "not an image!"}).status_code == 400
    )
    assert (
        browser.post(
            path, json=command | {"scope": service(runtime, runtime.b).scope}
        ).status_code
        == 403
    )
    assert not food_ai.calls
    suggestion = browser.post(
        path, json=command | {"action": "suggest", "event_id": str(uuid4())}
    )
    assert suggestion.json()["meal"]["protein_g"] == 5
    assert not engine.day()["entries"]
    receipt = browser.post(path, json=command)
    assert receipt.status_code == 200, receipt.text
    assert browser.post(path, json=command).json() == receipt.json()
    assert (
        browser.post(path, json=command | {"description": "Something else"}).status_code
        == 409
    )
    assert len(food_ai.calls) == 2
    jpeg = base64.b64encode(picture()).decode()
    photo = browser.post(
        path, json=command | {"event_id": str(uuid4()), "description": "", "jpeg": jpeg}
    )
    assert photo.status_code == 200
    assert b"private metadata" not in food_ai.calls[-1].jpeg
    assert len(food_ai.calls) == 3
    day = engine.day()
    assert day["summary"]["total_estimated_calories"] == 276
    assert {e["source"] for e in day["entries"]} == {"text_estimate", "photo_estimate"}
    assert day["entries"][0]["ingredients"][0]["quantity"] == 50
    with runtime.pool.connection() as conn:
        for table in ("food_receipts", "nutrition_log", "ai_usage"):
            rows = conn.execute(f"SELECT to_jsonb(t)::text FROM {table} t").fetchall()
            assert rows and all(jpeg not in row[0] for row in rows)
    assert UsageLedger(runtime.pool).summary(runtime.a)[0]["requests"] == 3
    food_ai.value = food_ai.value.model_copy(update={"confidence": "low"})
    assert (
        browser.post(path, json=command | {"event_id": str(uuid4())}).status_code == 400
    )
    assert engine.day()["summary"]["meals_logged"] == 2
    engine.execute(save(engine))
    engine.execute(log(engine))
    assert len(food_ai.calls) == 4


def test_lost_analysis_response_is_fenced_while_in_flight(runtime, browser, food_ai):
    from threading import Event

    engine = service(runtime, runtime.a)
    command = dict(
        event_id=str(uuid4()),
        scope=engine.scope,
        action="estimate",
        description="Toast",
    )
    started, release = Event(), Event()
    respond = food_ai.respond

    def slow(request):
        started.set()
        assert release.wait(8)
        return respond(request)

    food_ai.respond = slow
    path = "/console/food/estimate"
    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(browser.post, path, json=command)
        try:
            assert started.wait(4)
            assert browser.post(path, json=command).status_code == 503
            assert (
                browser.post(
                    "/console/food",
                    json={key: command[key] for key in ("scope", "event_id")}
                    | {"action": "check"},
                ).status_code
                == 503
            )
        finally:
            release.set()
        assert request.result().status_code == 200
    assert len(food_ai.calls) == 1 and engine.day()["summary"]["meals_logged"] == 1


def test_upload_check_uses_real_route_without_analysis_or_consumption(
    runtime, browser, food_ai, monkeypatch
):
    from pete_e.api_routes.dependencies import CSRF_HEADER_NAME
    from pete_e.application import composition
    from pete_e.infrastructure.ai_usage import UsageLedger

    path = "/console/food/estimate"
    engine = service(runtime, runtime.a)
    event = str(uuid4())
    payload = dict(
        action="upload_check", scope=engine.scope, event_id=event, padding="A"
    )
    monkeypatch.setattr(
        composition, "provide_ai_service", lambda: pytest.fail("unexpected AI access")
    )
    for size in (4096, 224 * 1024):
        response = browser.post(path, json=payload | {"padding": "A" * size})
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
        assert response.json() == dict(
            action="upload_check", event_id=event, bytes=len(response.request.content)
        )
    for field in (
        {"padding": "not allowed"},
        {"padding": "A" * (224 * 1024 + 1)},
        {"jpeg": "ignored?"},
        {"action": "estimate"},
        {"description": "anything"},
    ):
        assert browser.post(path, json=payload | field).status_code == 400
    assert (
        browser.post(
            path, json=payload | {"scope": service(runtime, runtime.b).scope}
        ).status_code
        == 403
    )
    assert (
        browser.post(
            path, json=payload, headers={CSRF_HEADER_NAME: "wrong"}
        ).status_code
        == 403
    )
    assert not UsageLedger(runtime.pool).summary(runtime.a)
    assert not engine.day()["entries"]
    with pytest.raises(NotFoundError):
        engine.execute(Check(scope=engine.scope, event_id=UUID(event), action="check"))
    assert not food_ai.calls


def test_one_tap_brew_is_repeatable_without_ai(runtime, browser, food_ai, monkeypatch):
    import json
    import re

    path = "/console/food"
    from datetime import timedelta

    class Clock(datetime):
        instant = NOW

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz)

    monkeypatch.setattr("pete_e.application.food.datetime", Clock)
    page = browser.get(path).text
    assert "Log a brew" in page and "89 ml semi-skimmed milk" in page
    assert "add-brew" not in browser.get(path + "?day=2025-01-01").text
    state = json.loads(
        re.search('<template id="food-state">(.*?)</template>', page).group(1)
    )
    payload = dict(
        action="add", scope=state["scope"], event_id=str(uuid4()), meal=state["brew"]
    )
    first = browser.post(path, json=payload)
    assert first.status_code == 200, first.text
    assert browser.post(path, json=payload).json() == first.json()
    # Preserve the existing same-second duplicate guard, even for a new event ID.
    assert (
        browser.post(path, json=payload | {"event_id": str(uuid4())}).status_code == 409
    )
    Clock.instant += timedelta(minutes=30)
    second = browser.post(path, json=payload | {"event_id": str(uuid4())}).json()
    assert "log_id" in second, second
    assert first.json()["log_id"] != second["log_id"]
    engine = service(runtime, runtime.a)
    day = engine.day()
    assert day["summary"]["meals_logged"] == 2
    milk = day["entries"][0]
    assert milk["source"] == "ingredient_estimate"
    assert milk["ingredients"][0]["quantity"] == 89
    assert milk["ingredients"][0]["unit"] == "ml"
    assert milk["calories_est"] == 43.61
    assert (milk["protein_g"], milk["carbs_g"], milk["fat_g"]) == (3.2, 4.27, 1.51)
    assert not food_ai.calls and not service(runtime, runtime.b).day()["entries"]
