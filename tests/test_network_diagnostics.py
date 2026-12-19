"""Session-only network measurements with fixed, bounded test traffic."""

import re
import subprocess
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import dependencies
from tests.test_maintenance import session

pytestmark = pytest.mark.contract
PATH = "/console/maintenance/network"


def test_owner_samples_and_timing(monkeypatch):
    _, request = session(monkeypatch)
    limit = Mock()
    monkeypatch.setattr(dependencies, "enforce_command_rate_limit", limit)
    with TestClient(
        api.app, cookies=request.cookies, headers=request.headers
    ) as client:
        assert f'href="{PATH}"' in client.get("/console/maintenance").text
        page = client.get(PATH)
        assert page.status_code == 200
        assert "Test Wi-Fi" in page.text and "Test 5G" in page.text
        assert re.search('data-network-scope="[0-9a-f]{24}"', page.text)
        assert request.cookies[dependencies.session_cookie_name()] not in page.text
        assert PATH not in api.app.openapi()["paths"]
        ping = client.get(PATH + "/ping")
        download = client.get(PATH + "/download")
        assert ping.content == b"pete"
        assert len(download.content) == 256 * 1024
        assert download.headers["content-type"] == "application/octet-stream"
        assert "content-encoding" not in download.headers
        assert limit.call_count == 2
        assert limit.call_args.args[1] == "network_sample"
        assert limit.call_args.kwargs == {"max_requests": 30, "window_seconds": 60}
        for response in (page, ping, download, client.get("/console/account")):
            assert "no-store" in response.headers["cache-control"]
            assert re.fullmatch(
                r"pete;dur=\d+\.\d{2}", response.headers["server-timing"]
            )
            assert "timing-allow-origin" not in response.headers
        assert client.get(PATH + "/other").status_code == 404
        limit.side_effect = HTTPException(status_code=429)
        limited = client.get(PATH + "/ping")
        assert limited.status_code == 429 and "server-timing" not in limited.headers


@pytest.mark.parametrize(
    "role,view",
    [("read_only", ""), ("operator", ""), ("owner", "1"), ("owner", "personal-1")],
)
def test_only_full_owner_view(monkeypatch, role, view):
    _, request = session(monkeypatch, role)
    request.cookies["pete_standard_view"] = view
    with TestClient(
        api.app,
        cookies=request.cookies,
        headers=request.headers,
        follow_redirects=False,
    ) as client:
        account = client.get("/console/account")
        assert "data-network-scope" not in account.text
        assert "server-timing" not in account.headers
        assert client.get(PATH).status_code == (303 if view else 403)
        assert client.get(PATH + "/download").status_code == 403


def test_samples_require_browser_session_and_csrf(monkeypatch):
    _, request = session(monkeypatch)
    with TestClient(api.app, follow_redirects=False) as client:
        assert client.get(PATH).status_code == 303
        assert client.get(PATH + "/ping").status_code == 401
        client.cookies.update(request.cookies)
        assert client.get(PATH + "/ping").status_code == 403
        client.headers.update(request.headers)
        for path in (PATH, PATH + "/download"):
            assert client.get(path + "?size=1").status_code == 403
            for header in ("Authorization", "X-API-Key"):
                assert client.get(path, headers={header: "invalid"}).status_code == 403


def test_phone_network_sampling_and_opt_in_page_timing():
    subprocess.run(["node", "tests/browser/network.test.cjs"], check=True, timeout=20)
