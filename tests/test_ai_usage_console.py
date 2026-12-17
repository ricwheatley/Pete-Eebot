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
