"""Verify owner User view against real browser services and a synthetic provider."""

from base64 import b64encode
from uuid import uuid4

import pytest

from pete_e.api_routes import dependencies
from pete_e.application.api_services import StatusService
from tests.application.test_native_ai import picture
from tests.integration import test_food as food, test_talk_integration as talk
from tests.test_web_console import _UserService, _user

pytestmark = pytest.mark.integration
runtime = food.runtime
browser = food.browser
food_ai = food.food_ai
enabled = talk.enabled


def test_personal_food_and_talk_keep_owner_scope_and_protections(
    runtime, browser, enabled, food_ai, monkeypatch
):
    owner = _UserService(_user("owner"))
    monkeypatch.setattr(dependencies, "get_user_service", lambda: owner)
    status = StatusService(dependencies.get_dal())
    monkeypatch.setattr(dependencies, "get_status_service", lambda: status)
    browser.cookies.set("pete_standard_view", "personal-1")
    with runtime.pool.connection() as conn:
        conn.execute("INSERT INTO apple_push_mode VALUES (%s,true)", (runtime.a,))
    account = browser.get("/console/account").text
    assert "Apple Health API" in account and "No readings" in account
    engine = food.service(runtime, runtime.a)
    path = "/console/food"
    assert 'capture="environment"' in browser.get(path).text
    assert browser.get(path + "/products").status_code == 200
    assert browser.get("/console/talk").status_code == 200
    photo = dict(
        scope=engine.scope,
        action="estimate",
        jpeg=b64encode(picture()).decode(),
        event_id=str(uuid4()),
    )
    estimate = path + "/estimate"
    for headers in (
        {dependencies.CSRF_HEADER_NAME: "invalid"},
        {"Authorization": "Bearer test"},
    ):
        assert browser.post(estimate, json=photo, headers=headers).status_code == 403
    other = food.service(runtime, runtime.b)
    assert (
        browser.post(estimate, json=photo | {"scope": other.scope}).status_code == 403
    )
    assert not food_ai.calls
    result = browser.post(estimate, json=photo)
    assert (
        result.status_code == 200
        and result.json() == browser.post(estimate, json=photo).json()
    )
    assert len(food_ai.calls) == 1
    assert (
        browser.post(path, json=food.save(engine).model_dump(mode="json")).status_code
        == 200
    )
    assert (
        browser.post(path, json=food.log(engine).model_dump(mode="json")).status_code
        == 200
    )
    receipt = talk.send(browser, talk.message(runtime, "Log a slice of bread"))
    assert receipt["answer"]["topic"] == "logged"
    assert len(engine.day()["entries"]) == 3 and not other.day()["entries"]
    browser.cookies.delete("pete_standard_view")
    assert engine.scope in browser.get(path).text
