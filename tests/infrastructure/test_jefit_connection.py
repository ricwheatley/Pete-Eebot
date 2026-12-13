"""Synthetic identity only. No network, scope discovery or session admission."""

from datetime import date
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pete_e.domain.provider_connection import ConnectionUnavailable, ProviderConnection
from pete_e.infrastructure.connection_credentials import ConnectionCredentials
from pete_e.infrastructure.jefit_connection import JefitProbe, SESSIONS

SOURCE = ProviderConnection(uuid4(), 1, "jefit", "701", "UTC", connected=False)
DAY = date(2026, 10, 25)


def probe(send, attest=lambda pat: ("701", "read-only")):
    return JefitProbe(attest=attest, transport=send, start=DAY, end=DAY)


def reply(*owners, status=200):
    return SimpleNamespace(
        status_code=status,
        headers={
            "content-type": "application/json",
            "Location": "https://other.invalid",
        },
        content=json.dumps(
            {
                "data": [
                    {"id": 901, "local_id": 31, "user_id": owner} for owner in owners
                ]
            }
        ).encode(),
    )


@pytest.mark.parametrize(
    "method",
    [
        "POST",
        "PATCH",
        "PUT",
        "DELETE",
        "HEAD",
        "OPTIONS",
        "TRACE",
        "CONNECT",
        "get",
        "GET ",
    ],
)
def test_only_get(method):
    with pytest.raises(ConnectionUnavailable):
        probe(lambda *a, **kw: pytest.fail()).verify(
            SOURCE, {"pat": "synthetic"}, method=method
        )


@pytest.mark.parametrize(
    "url",
    [
        SESSIONS.replace("https:", "http:"),
        SESSIONS.replace("www.", "name@www."),
        SESSIONS.replace(".com", ".com.evil.invalid"),
        SESSIONS.replace(".com", ".com:444"),
        SESSIONS + "?x=1",
        SESSIONS + "/../routines",
        "//other.invalid",
    ],
)
def test_only_fixed_sessions_url(url):
    with pytest.raises(ConnectionUnavailable):
        probe(lambda *a, **kw: pytest.fail()).verify(
            SOURCE, {"pat": "synthetic"}, url=url
        )


@pytest.mark.parametrize("status", [200, 301, 302, 303, 307, 308, 401, 403, 429, 503])
def test_request_boundary(status, caplog):
    seen = []

    def send(request, *, allow_redirects):
        seen.append(
            (
                request.method,
                request.url,
                allow_redirects,
                request.headers["Authorization"],
            )
        )
        return reply(701, status=status)

    check = probe(send)
    if status == 200:
        assert check.verify(SOURCE, {"pat": "synthetic"}) == "701"
    else:
        with pytest.raises(ConnectionUnavailable):
            check.verify(SOURCE, {"pat": "synthetic"})
    assert seen == [
        (
            "GET",
            SESSIONS + "?startDate=2026-10-25&endDate=2026-10-25",
            False,
            "Bearer synthetic",
        )
    ]
    assert "synthetic" not in caplog.text


@pytest.mark.parametrize(
    "owners", [(), (701, 702), ("701",), (None,), (True,), (701.0,)]
)
def test_no_empty_or_conflicting_ownership(owners):
    with pytest.raises(ConnectionUnavailable):
        probe(lambda *a, **kw: reply(*owners)).verify(SOURCE, {"pat": "synthetic"})


@pytest.mark.parametrize(
    "claim", [None, ("701", None), ("701", "read-write"), ("702", "read-only")]
)
def test_independent_exact_scope_before_transport(claim):
    with pytest.raises(ConnectionUnavailable):
        probe(lambda *a, **kw: pytest.fail(), lambda pat: claim).verify(
            SOURCE, {"pat": "synthetic"}
        )


def test_redaction_and_protected_envelope(tmp_path, caplog):
    def fail(request, **kw):
        raise RuntimeError(request.headers["Authorization"])

    with pytest.raises(ConnectionUnavailable) as error:
        probe(fail).verify(SOURCE, {"pat": "synthetic"})
    assert error.value.__context__ is None
    assert "synthetic" not in str(error.value) + caplog.text
    store = ConnectionCredentials(tmp_path)
    with pytest.raises(ConnectionUnavailable):
        store.write(SOURCE, {"pat": "synthetic", "password": "invalid"})
    store.write(SOURCE, {"pat": "synthetic"})
    assert store.read(SOURCE) == {"pat": "synthetic"}
    assert not (tmp_path / f"{SOURCE.id}.json").stat().st_mode & 0o077


@pytest.mark.parametrize(
    "body",
    [
        b'{"data":[{"user_id":701}]}',
        b'{"data":[{"id":1,"local_id":2,"user_id":702,"user_id":701}]}',
        b'{"data":[{"id":1,"local_id":2,"user_id":701}],"next":"more"}',
        b'{"data":null}',
        b"{}",
        b"",
    ],
)
def test_reject_ambiguous_or_malformed_identity(body):
    response = reply(701)
    response.content = body
    with pytest.raises(ConnectionUnavailable):
        probe(lambda *a, **kw: response).verify(SOURCE, {"pat": "synthetic"})
