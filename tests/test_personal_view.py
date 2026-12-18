"""An owner's personal navigation must remain separate from read-only preview."""

import pytest
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import web
from tests.test_maintenance import session

pytestmark = pytest.mark.contract


def test_personal_view_keeps_everyday_pages_and_blocks_admin(monkeypatch):
    _, request = session(monkeypatch)
    with TestClient(
        api.app,
        cookies=request.cookies,
        headers=request.headers,
        follow_redirects=False,
    ) as browser:
        browser.cookies.set("pete_standard_view", "personal-1")
        account = browser.get("/console/account").text
        assert (
            'data-view-owner="personal-1"' in account
            and 'aria-checked="true"' in account
        )
        assert (
            "Apple Health" in account and "Withings" in account and "JEFIT" in account
        )
        assert "Read-only preview" not in account
        assert "<h2>Tools</h2>" not in account
        for path in [tool.href for tool in web.ACCOUNT_TOOLS] + [
            "/console/ai-usage",
            "/console/maintenance/apple",
        ]:
            assert f'href="{path}"' not in account
            blocked = browser.get(path)
            assert (
                blocked.status_code == 303 and blocked.headers["location"] == "/console"
            )
        for path in [
            "/console/operations/run-sync",
            "/console/maintenance/apple/manage",
            "/console/nutrition/logs",
        ]:
            assert browser.post(path, json={}).status_code == 403
        assert browser.get("/console/history.json").status_code == 403
        for path in (
            "/console?view=full",
            "/console/nutrition",
            "/console/plan",
            "/console/trends",
        ):
            page = browser.get(path)
            assert (
                page.status_code == 200 and "no-store" in page.headers["cache-control"]
            )
            assert (
                'href="/console/food"' in page.text
                and 'href="/console/talk"' in page.text
            )
            assert "Save nutrition log" not in page.text
        browser.cookies.delete("pete_standard_view")
        assert 'href="/console/admin"' in browser.get("/console/account").text


def test_view_cookie_does_not_grant_roles(monkeypatch):
    _, request = session(monkeypatch, "read_only")
    request.cookies["pete_standard_view"] = "personal-1"
    with TestClient(
        api.app,
        cookies=request.cookies,
        headers=request.headers,
        follow_redirects=False,
    ) as browser:
        account = browser.get("/console/account").text
        assert "data-view-owner" not in account and "Withings" not in account
        assert 'href="/console/nutrition"' in account
        for path in ["/console/food", "/console/talk"]:
            assert browser.get(path).status_code == 403
            assert browser.post(path, json={}).status_code == 403


@pytest.mark.parametrize(
    "role,view", [("owner", ""), ("owner", "personal-1"), ("operator", "")]
)
def test_pete_tab_reuses_app_icon_and_conversation_route(monkeypatch, role, view):
    _, request = session(monkeypatch, role)
    request.cookies["pete_standard_view"] = view
    with TestClient(api.app, cookies=request.cookies, headers=request.headers) as client:
        page = client.get("/console/account")
        assert page.status_code == 200
        tab = page.text.split('href="/console/talk"', 1)[1].split("</a>", 1)[0]
        assert f'src="{web.CONSOLE_ASSETS["touch"]}" alt=""' in tab
        assert tab.split("</span>", 1)[1].strip() == "Pete"
