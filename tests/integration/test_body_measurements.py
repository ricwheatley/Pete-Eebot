"""Real PostgreSQL, synthetic browser identities and readings."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
import re
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from pete_e import api
from pete_e.application.body_measurements import Measurements, Reading
from pete_e.application.exceptions import ConflictError
from pete_e.domain.profile import UserProfile
from pete_e.infrastructure.measurement_repository import MeasurementRepository
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_food as food
from tests.test_maintenance import session

pytestmark = pytest.mark.integration
runtime = food.runtime
browser = food.browser
PATH = "/console/measurements"
DAY = "2024-05-02"
FOLDS = dict(chest=12, abdomen=20, thigh=16)


def reading(browser):
    page = browser.get(PATH + "?day=" + DAY)
    assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
    scope = re.search('data-scope="([0-9a-f]{64})"', page.text).group(1)
    return dict(
        scope=scope,
        day=DAY,
        event_id=str(uuid4()),
        revision=0,
        tape_cm=dict(waist=81.2, left_thigh=55, right_thigh=54),
        skinfolds_mm={},
    )


@pytest.mark.parametrize("runtime", ["20270103_meal_visibility"], indirect=True)
def test_upgrade_replay_and_correction(runtime, browser):
    assert (
        upgrade_database(runtime.dsn).current_revision == "20270104_body_measurements"
    )
    initial = reading(browser)
    receipt = browser.post(PATH, json=initial)
    assert receipt.status_code == 200 and receipt.json() == dict(day=DAY, revision=1)
    assert browser.post(PATH, json=initial).json() == receipt.json()
    assert browser.post(PATH, json=initial | dict(day="2024-05-01")).status_code == 409
    assert (
        browser.post(PATH, json=initial | dict(tape_cm=dict(chest=90))).status_code
        == 409
    )
    corrected = initial | dict(
        revision=1,
        event_id=str(uuid4()),
        equation="men",
        age_years=40,
        skinfolds_mm=FOLDS,
    )
    assert browser.post(PATH, json=corrected).json()["revision"] == 2
    assert browser.post(PATH, json=initial).status_code == 409
    assert (
        upgrade_database(runtime.dsn).current_revision == "20270104_body_measurements"
    )
    page = browser.get(PATH + "?day=" + DAY).text
    assert "15.6% estimated body fat" in page and "Waist 81.2 cm" in page
    assert page.count("Left thigh 55 cm") == 1
    assert 'value="men" selected' in browser.get(PATH + "?day=2024-05-03").text
    assert "81.2 cm" not in browser.get(PATH + "?day=2024-05-01").text
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT revision FROM body_measurements WHERE profile_id=%s ORDER BY revision",
            (runtime.a,),
        ).fetchall() == [(1,), (2,)]


def test_age_from_profile_and_skinfold_validation(runtime, browser):
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET date_of_birth='1984-05-02' WHERE id=%s",
            (runtime.a,),
        )
    command = reading(browser) | dict(
        tape_cm={},
        equation="women",
        skinfolds_mm=dict(triceps=12, suprailiac=20, thigh=16),
    )
    for invalid in [
        dict(day="2999-01-01"),
        dict(age_years=39),
        dict(body_fat_pct=50),
        dict(tape_cm=dict(unknown=5)),
        dict(day="1999-03-31"),
        dict(skinfolds_mm=FOLDS),
        dict(skinfolds_mm={}),
        dict(skinfolds_mm=dict(thigh=9)),
    ]:
        assert browser.post(PATH, json=command | invalid).status_code == 400
    assert browser.post(PATH, json=command).status_code == 200
    page = browser.get(PATH + "?day=" + DAY).text
    assert "20.7% estimated body fat" in page and "women · age 40" in page
    assert "1984-05-02" not in page


def test_profile_fences_and_browser_boundary(runtime, browser):
    command = reading(browser)
    with TestClient(api.app, follow_redirects=False) as anonymous:
        assert anonymous.get(PATH).status_code == 303
        assert anonymous.post(PATH, json=command).status_code == 401
    assert browser.get(PATH + "?profile_id=1").status_code == 403
    assert (
        browser.post(PATH, json=command | dict(profile_id=runtime.b)).status_code == 400
    )
    assert (
        browser.post(PATH, json=command, headers={"X-CSRF-Token": "wrong"}).status_code
        == 403
    )
    assert (
        browser.post(
            PATH, json=command, headers={"Authorization": "Bearer fake"}
        ).status_code
        == 403
    )
    assert (
        browser.post(
            PATH, json=command | dict(equation="men", skinfolds_mm=FOLDS)
        ).status_code
        == 400
    )
    assert browser.post(PATH, json=command).status_code == 200
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE auth_user_profiles SET profile_id=%s WHERE user_id=1", (runtime.b,)
        )
    assert browser.post(PATH, json=command).status_code == 409
    assert "81.2 cm" not in browser.get(PATH).text
    with runtime.pool.connection() as conn:
        conn.execute("DELETE FROM auth_user_profiles WHERE user_id=1")
    assert browser.post(PATH, json=command).status_code == 404


def test_concurrent_edits(runtime, browser):
    command = reading(browser)
    service = Measurements(
        MeasurementRepository(runtime.pool), UserProfile(runtime.a, "a", "a"), 1
    )

    def submit(value):
        payload = command | dict(
            day=date.fromisoformat(DAY), event_id=uuid4(), tape_cm=dict(waist=value)
        )
        try:
            return service.save(Reading(**payload))
        except ConflictError:
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, [83, 84])) == [0, 1]


@pytest.mark.parametrize("role", ["read_only", "owner"])
def test_read_only_and_owner_preview_denied(monkeypatch, role):
    _, request = session(monkeypatch, role)
    if role == "owner":
        request.cookies["pete_standard_view"] = "1"
    with TestClient(
        api.app,
        headers=request.headers,
        cookies=request.cookies,
        follow_redirects=False,
    ) as client:
        assert client.get(PATH).status_code == (303 if role == "owner" else 403)
        assert client.post(PATH, json={}).status_code == 403


def test_personal_view_links_and_measurements(runtime, browser, monkeypatch):
    from pete_e.api_routes import dependencies
    from tests.test_web_console import _UserService, _user

    owner = _UserService(_user("owner"))
    monkeypatch.setattr(dependencies, "get_user_service", lambda: owner)
    browser.cookies.set("pete_standard_view", "personal-1")
    assert 'href="/console/measurements"' in browser.get("/console/trends").text
    assert "Log a brew" in browser.get("/console/food").text
    payload = reading(browser) | dict(tape_cm=dict(left_arm=32.3))
    assert browser.post(PATH, json=payload).status_code == 200
    browser.cookies.delete("pete_standard_view")
    assert "Left upper arm 32.3 cm" in browser.get(PATH).text
    assert "<details open>" in browser.get(PATH + "?day=" + DAY).text
