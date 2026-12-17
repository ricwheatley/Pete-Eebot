"""Browser-only usage report access."""

import pytest
from fastapi.testclient import TestClient
from pete_e import api
from tests.test_maintenance import session

pytestmark = pytest.mark.contract
PATH = "/console/ai-usage"


@pytest.mark.parametrize(
    "role,standard",
    [("read_only", False), ("owner", True), ("owner", False), ("operator", False)],
)
def test_account_usage_access(monkeypatch, role, standard):
    _, request = session(monkeypatch, role)
    if standard:
        request.cookies["pete_standard_view"] = "1"
    with TestClient(
        api.app,
        cookies=request.cookies,
        headers=request.headers,
        follow_redirects=False,
    ) as client:
        account = client.get("/console/account")
        permitted = role != "read_only" and not standard
        assert account.status_code == 200
        assert (f'href="{PATH}"' in account.text) == permitted
        if not permitted:
            assert client.get(PATH).status_code == (303 if standard else 403)
    with TestClient(api.app, follow_redirects=False) as anonymous:
        assert anonymous.get(PATH).status_code == 303


def test_installed_shortcuts_open_only_authenticated_pages(monkeypatch):
    import json
    from PIL import Image
    from pete_e.api_routes.web import STATIC_DIR

    manifest = json.loads((STATIC_DIR / "pete.webmanifest").read_text())
    assert manifest["id"] == manifest["start_url"] == "/console"
    assert manifest["display"] == "standalone"
    assert {i["sizes"] for i in manifest["icons"]} >= {"192x192", "512x512"}
    for item in manifest["icons"]:
        with Image.open(STATIC_DIR / item["src"].split("/")[-1]) as image:
            assert image.size == tuple(map(int, item["sizes"].split("x")))
            assert image.format == "PNG"
    paths = [item["url"] for item in manifest["shortcuts"]]
    assert paths == ["/console/food", "/console/talk", "/console/plan"]
    with TestClient(api.app, follow_redirects=False) as client:
        for path in paths + ["/console/ai-usage", "/console/account"]:
            response = client.get(path)
            assert response.status_code == 303 and response.headers[
                "location"
            ].startswith("/login?")
            assert "no-store" in response.headers["cache-control"]
    _, request = session(monkeypatch, "operator")
    with TestClient(
        api.app, cookies=request.cookies, headers=request.headers
    ) as client:
        account = client.get("/console/account")
        assert "no-store" in account.headers["cache-control"]
        assert 'href="#main-content"' in account.text
        assert "Add Pete to your Home Screen" in account.text
        assert account.text.index("/console/food") < account.text.index("/console/plan")
