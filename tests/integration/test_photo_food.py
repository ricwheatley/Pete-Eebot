"""Real Food receipts and synthetic images. No live providers or catalogue setup."""

import json
from base64 import b64encode
from uuid import uuid4

import pytest

from tests.application.test_native_ai import picture
from tests.integration import test_food as food

runtime = food.runtime
browser = food.browser
food_ai = food.food_ai
pytestmark = pytest.mark.integration
PATH = "/console/food"


def photo(engine):
    return dict(
        action="estimate",
        scope=engine.scope,
        event_id=str(uuid4()),
        jpeg=b64encode(picture()).decode(),
    )


def test_photo_hint_is_part_of_one_estimate_and_receipt(runtime, browser, food_ai):
    engine = food.service(runtime, runtime.a)
    command = photo(engine) | {"description": "rag pudding"}
    assert 'id="photo-hint"' in browser.get(PATH).text
    result = browser.post(PATH + "/estimate", json=command)
    assert result.status_code == 200
    assert browser.post(PATH + "/estimate", json=command).json() == result.json()
    changed = command | {"description": "bagel"}
    assert browser.post(PATH + "/estimate", json=changed).status_code == 409
    (call,) = food_ai.calls
    assert call.jpeg and call.text == "rag pudding"
    assert "rag pudding" not in call.instructions
    assert "similar dishes" in call.instructions and not call.allow_daily_totals
    (entry,) = engine.day()["entries"]
    assert entry["source"] == "photo_estimate"
    assert "rag pudding" not in result.text


@pytest.mark.parametrize("camera", [False, True])
def test_single_snack_with_assumed_weight(runtime, browser, food_ai, camera):
    from pete_e.application.ai_service import Ingredient, MealEstimate

    engine = food.service(runtime, runtime.a)
    request = photo(engine)
    if not camera:
        del request["jpeg"]
        request["description"] = "Milk chocolate & biscuit advent calendar piece"
    # Synthetic portion only. Calories must come from the macros, not the model.
    food_ai.value = MealEstimate(
        confidence="medium",
        assumptions="Assumed one small 6 g piece of generic filled chocolate.",
        ingredients=[
            Ingredient(
                name="Filled chocolate",
                grams=6,
                kcal=100,
                protein_g=0.4,
                carbs_g=3.1,
                fat_g=2,
            )
        ],
    )
    response = browser.post(PATH + "/estimate", json=request)
    assert response.status_code == 200, response.text
    assert browser.post(PATH + "/estimate", json=request).json() == response.json()
    (call,) = food_ai.calls
    assert (
        "singular piece" in call.instructions and "rough estimate" in call.instructions
    )
    assert call.text == (
        "Estimate the visible food." if camera else request["description"]
    )
    assert bool(call.jpeg) == camera
    (entry,) = engine.day()["entries"]
    assert entry["source"] == ("photo_estimate" if camera else "text_estimate")
    assert entry["ingredients"][0]["quantity"] == 6
    assert entry["notes"] == food_ai.value.assumptions
    assert engine.day()["summary"]["total_estimated_calories"] == 32


@pytest.mark.parametrize("camera", [False, True])
def test_no_identifiable_food_stops_after_one_call(runtime, browser, food_ai, camera):
    engine = food.service(runtime, runtime.a)
    request = photo(engine)
    if not camera:
        del request["jpeg"]
        request["description"] = "Something in a wrapper"
    food_ai.value = food_ai.value.model_copy(update={"ingredients": []})
    response = browser.post(PATH + "/estimate", json=request)
    assert response.status_code == 400
    assert "Nothing logged" in response.json()["error"]["message"]
    assert not engine.day()["entries"] and len(food_ai.calls) == 1


def portion(engine, receipt, percent):
    return dict(
        action="photo_portion",
        scope=engine.scope,
        event_id=str(uuid4()),
        revision=receipt["revision"],
        log_id=receipt["log_id"],
        percent=percent,
    )


def test_photo_alone_and_absolute_portion_corrections(runtime, browser, food_ai):
    engine = food.service(runtime, runtime.a)
    request = photo(engine)
    response = browser.post(PATH + "/estimate", json=request)
    assert response.status_code == 200
    original = response.json()
    assert len(food_ai.calls) == 1
    assert "rough estimate" in food_ai.calls[0].instructions
    assert original["meal"]["calories_est"] == 138
    assert not engine.catalogue()["products"]
    assert browser.post(PATH + "/estimate", json=request).json() == original
    assert engine.day()["entries"][0]["photo_percent"] == 100
    previous = original
    for percent in (50, 75, 150, 200, 100):
        change = portion(engine, previous, percent)
        updated = browser.post(PATH, json=change)
        assert updated.status_code == 200, updated.text
        receipt = updated.json()
        assert receipt["action"] == "amend"
        assert receipt["log_id"] == original["log_id"]
        assert receipt["revision"] != previous["revision"]
        assert browser.post(PATH, json=change).json() == receipt
        check = dict(scope=engine.scope, event_id=change["event_id"], action="check")
        assert browser.post(PATH, json=check).json() == receipt
        assert browser.post(PATH, json=portion(engine, previous, 50)).status_code == 409
        day = engine.day()
        assert day["summary"]["total_estimated_calories"] == 138 * percent / 100
        (entry,) = day["entries"]
        assert entry["photo_percent"] == percent
        assert entry["source"] == "photo_estimate"
        assert entry["ingredients"][0]["quantity"] == 50 * percent / 100
        assert entry["ingredients"][0]["estimate"]["quantity"] == 50
        assert entry["notes"] == food_ai.value.assumptions
        previous = receipt
    assert len(food_ai.calls) == 1
    assert browser.post(PATH + "/estimate", json=request).json() == original


def test_photo_portion_checks_ownership_revision_csrf_and_source(
    runtime, browser, food_ai
):
    from pete_e.api_routes import dependencies
    from pete_e.application.food import COMMAND
    from pete_e.application.exceptions import ConflictError

    engine = food.service(runtime, runtime.a)
    other = food.service(runtime, runtime.b)
    receipt = browser.post(PATH + "/estimate", json=photo(engine)).json()
    change = portion(engine, receipt, 50)
    assert (
        browser.post(
            PATH, json=change, headers={dependencies.CSRF_HEADER_NAME: "invalid"}
        ).status_code
        == 403
    )
    assert browser.post(PATH, json=change | {"scope": other.scope}).status_code == 409
    for forged in (
        {"percent": 0},
        {"percent": "50"},
        {"percent": 101},
        {"meal": {}},
        {"photo_origin": receipt["revision"]},
    ):
        assert browser.post(PATH, json=change | forged).status_code == 400
    with pytest.raises(ConflictError):
        other.execute(COMMAND.validate_json(json.dumps(portion(other, receipt, 50))))
    assert not other.day()["entries"]
    assert engine.day()["summary"]["total_estimated_calories"] == 138
    edit = browser.post(
        PATH,
        json=dict(
            action="amend",
            scope=engine.scope,
            event_id=str(uuid4()),
            log_id=receipt["log_id"],
            revision=receipt["revision"],
            meal=food.MEAL.model_dump(),
        ),
    ).json()
    assert browser.post(PATH, json=portion(engine, edit, 50)).status_code == 409
    assert engine.day()["entries"][0]["photo_percent"] is None
    assert engine.day()["summary"]["total_estimated_calories"] == 245
    assert len(food_ai.calls) == 1


def test_unclear_photo_invites_retake_and_never_logs(runtime, browser, food_ai):
    engine = food.service(runtime, runtime.a)
    food_ai.value = food_ai.value.model_copy(update={"confidence": "low"})
    result = browser.post(PATH + "/estimate", json=photo(engine))
    assert result.status_code == 400
    assert "another photo" in result.json()["error"]["message"]
    assert "add a hint" in result.json()["error"]["message"]
    assert not engine.day()["entries"]


def test_camera_first_only_today_and_with_consent(runtime, browser, food_ai):
    from pete_e.application.composition import provide_ai_service

    engine = food.service(runtime, runtime.a)
    page = browser.get(PATH).text
    assert (
        page.index('data-photo="camera"')
        < page.index('data-photo="library"')
        < page.index('id="show-description"')
        < page.index('class="food-total"')
        < page.index('id="add-food"')
    )
    assert 'capture="environment"' in page
    assert "data-photo=" not in browser.get(PATH + "?day=2020-01-01").text
    assert "data-percent=" not in page
    assert not food_ai.calls
    receipt = browser.post(PATH + "/estimate", json=photo(engine)).json()
    ai = provide_ai_service()
    ai.policy = ai.policy.model_copy(update={"native_food": False})
    disabled = browser.get(PATH).text
    assert "data-photo=" not in disabled and 'id="camera"' not in disabled
    assert 'id="photo-hint"' not in disabled
    assert "Photo logging is off" in disabled
    assert (
        'data-percent="50"' in disabled
        and 'data-revision="' + receipt["revision"] + '"' in disabled
    )
    assert browser.post(PATH + "/estimate", json=photo(engine)).status_code == 403
    assert browser.post(PATH, json=portion(engine, receipt, 50)).status_code == 200
    assert engine.day()["summary"]["total_estimated_calories"] == 69
    assert len(food_ai.calls) == 1


def test_browser_photo_upload_recovery():
    """Exercise the actual shipped event handlers with synthetic HTTP responses."""
    import subprocess

    subprocess.run(
        ["node", "tests/browser/food_upload.test.cjs"], check=True, timeout=20
    )
