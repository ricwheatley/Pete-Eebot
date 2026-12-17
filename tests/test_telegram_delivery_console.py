"""Owner console and transport contracts. No Telegram requests leave the tests."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pete_e.api_routes import dependencies
from pete_e.application import telegram_setup
from pete_e.application.exceptions import ServiceUnavailableError
from pete_e.domain.auth import ROLE_OPERATOR, ROLE_READ_ONLY
from pete_e.infrastructure.telegram_client import TelegramClient
from tests import test_morning_report_fastapi_contract as asgi

pytestmark = pytest.mark.contract
client = asgi.client
harness = asgi.harness
PATH = "/console/telegram-delivery"
START = PATH + "/code"
LINK = PATH + "/link"
INPUT = dict(profile_id="41", confirmation="LINK TELEGRAM", code="0012345678")


@pytest.mark.parametrize("role", [ROLE_READ_ONLY, ROLE_OPERATOR])
def test_owner_session_required(client, harness, role, monkeypatch):
    monkeypatch.setattr(dependencies, "get_dal", lambda: pytest.fail("database access"))
    assert client.post(START, json={"profile_id": "41"}).status_code == 401
    csrf = harness.authorize(client, role)
    assert client.get(PATH).status_code == 403
    for action in [LINK, START]:
        result = client.post(
            action, json=INPUT, headers={dependencies.CSRF_HEADER_NAME: csrf}
        )
        assert result.status_code == 403


def test_reject_mixed_auth_csrf_and_standard_view(client, harness, monkeypatch):
    monkeypatch.setattr(dependencies, "get_dal", lambda: pytest.fail("database access"))
    csrf = harness.authorize(client)
    for action in [LINK, START]:
        assert client.post(action, json=INPUT).status_code == 403
        for header in ["Authorization", "X-API-Key"]:
            headers = {header: "synthetic", dependencies.CSRF_HEADER_NAME: csrf}
            assert client.post(action, headers=headers, json=INPUT).status_code == 403
            assert client.get(PATH, headers=headers).status_code == 403
    assert client.get(PATH + "?profile_id=1").status_code == 403
    client.cookies.set("pete_standard_view", str(harness.user_service.user.id))
    assert client.get(PATH, follow_redirects=False).status_code == 303
    assert (
        client.post(
            LINK, json=INPUT, headers={dependencies.CSRF_HEADER_NAME: csrf}
        ).status_code
        == 403
    )


def test_explicit_link_and_exact_payload_only(client, harness, monkeypatch):
    csrf = harness.authorize(client)
    pool = object()
    monkeypatch.setattr(dependencies, "get_dal", lambda: SimpleNamespace(pool=pool))
    rate = Mock()
    monkeypatch.setattr(dependencies, "enforce_command_rate_limit", rate)
    monkeypatch.setattr(
        telegram_setup,
        "overview",
        lambda *_: [
            dict(id=41, slug="first", history=0, eligible=0),
            dict(id=42, slug="prior", history=1, eligible=0),
            dict(id=43, slug="current", history=1, eligible=1),
        ],
    )
    verify = Mock(return_value="Success")
    monkeypatch.setattr(telegram_setup, "verify", verify)
    page = client.get(PATH)
    assert page.status_code == 200
    assert "no-store" in page.headers["cache-control"]
    assert page.text.count("Send verification code") == 1
    assert "previous assignments" in page.text and "Recipient selected" in page.text

    def post(action, data):
        return client.post(
            action, json=data, headers={dependencies.CSRF_HEADER_NAME: csrf}
        )

    for extra in ("bot_id", "chat_id", "user_id", "telegram_user_id"):
        assert post(LINK, {**INPUT, extra: "42"}).status_code == 400
    assert post(LINK, dict(INPUT, confirmation="wrong")).status_code == 400
    assert post(LINK, dict(INPUT, code=None)).status_code == 400
    assert post(START, INPUT).status_code == 400
    verify.assert_not_called()
    assert post(START, dict(profile_id="41")).status_code == 200
    assert rate.call_args.kwargs == dict(max_requests=3, window_seconds=600)
    assert verify.call_args.kwargs == {"code": None}
    linked = post(LINK, INPUT)
    assert linked.status_code == 200 and "no-store" in linked.headers["cache-control"]
    assert rate.call_args.kwargs == dict(max_requests=5, window_seconds=600)
    principal, db, session, profile = verify.call_args.args
    assert (
        principal.is_owner
        and db is pool
        and session == asgi.SESSION_TOKEN
        and profile == 41
    )
    assert verify.call_args.kwargs == {"code": INPUT["code"]}
    verify.side_effect = RuntimeError("private identifier")
    failure = post(LINK, INPUT)
    assert failure.status_code == 503
    for private in ["private identifier", INPUT["code"], asgi.SESSION_TOKEN]:
        assert private not in str(harness.audit_events) + failure.text + linked.text


@pytest.mark.parametrize(
    "chat_id,kind",
    [(123, "private"), (123, "group"), (777, "private"), (True, "private")],
)
def test_telegram_destination_uses_verified_configured_private_chat(chat_id, kind):
    http = Mock()
    http.get.return_value.json.return_value = dict(ok=True, result=dict(id=99))
    http.post.return_value.json.return_value = dict(
        ok=True, result=dict(id=chat_id, type=kind)
    )
    client = TelegramClient(token="synthetic", chat_id="123", http_client=http)
    if chat_id == 123 and kind == "private":
        assert client.private_setup_destination() == ("99", "123")
    else:
        with pytest.raises(ValueError):
            client.private_setup_destination()
    assert http.get.call_args.args[0].endswith("/getMe")
    assert http.post.call_args.args[0].endswith("/getChat")
    assert http.post.call_args.kwargs["json"] == {"chat_id": "123"}


def test_group_or_unavailable_chat_cannot_receive_code(monkeypatch):
    http = Mock()
    client = TelegramClient(token="synthetic", chat_id="-100", http_client=http)
    monkeypatch.setattr(telegram_setup, "TelegramClient", lambda: client)
    monkeypatch.setattr(telegram_setup, "overview", lambda *_: [dict(id=41, history=0)])
    with pytest.raises(ServiceUnavailableError):
        telegram_setup.verify(SimpleNamespace(is_owner=True), object(), "example", 41)
    http.get.assert_not_called()
    http.post.assert_not_called()
