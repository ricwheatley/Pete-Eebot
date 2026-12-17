"""Full ASGI owner-only contract. Replace only local data ports."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from pete_e.api_routes import web
from pete_e.application import release_diagnostics as diagnostics
from pete_e.application.exceptions import ForbiddenError
from pete_e.domain.auth import (
    ROLE_OWNER,
    ROLE_OPERATOR,
    ROLE_READ_ONLY,
    PROFILE_READ_ALL_SCOPE,
    AuthenticatedPrincipal,
)
from pete_e.infrastructure import release_evidence
from tests import test_morning_report_fastapi_contract as asgi

pytestmark = pytest.mark.contract
client = asgi.client
harness = asgi.harness
PATH = "/console/release"
SHA = "ba" * 20


@pytest.mark.parametrize("role", [None, ROLE_READ_ONLY, ROLE_OPERATOR, ROLE_OWNER])
def test_reject_before_collecting_any_evidence(role, client, harness, monkeypatch):
    monkeypatch.setattr(
        diagnostics, "overview", lambda *_: pytest.fail("unexpected evidence read")
    )
    if role:
        harness.authorize(client, role)
    if role == ROLE_OWNER:
        client.cookies.set("pete_standard_view", "1")
    result = client.get(PATH, follow_redirects=False)
    assert result.status_code == (303 if role in (None, ROLE_OWNER) else 403)
    if role:
        assert PATH not in [
            tool.href
            for tool in web.visible_account_tools(
                asgi._user(ROLE_READ_ONLY if role == ROLE_OWNER else role)
            )
        ]


def test_machine_mixed_auth_and_selectors_denied(client, harness, monkeypatch):
    monkeypatch.setattr(
        diagnostics, "overview", lambda *_: pytest.fail("unexpected evidence read")
    )
    for logged_in in (False, True):
        if logged_in:
            harness.authorize(client)
        for headers in (
            {"Authorization": "Bearer synthetic"},
            {"X-API-Key": "synthetic"},
        ):
            assert (
                client.get(PATH, headers=headers, follow_redirects=False).status_code
                == 403
            )
        assert (
            client.get(PATH + "?profile=other", follow_redirects=False).status_code
            == 403
        )
    assert client.post(PATH).status_code == 405


def test_even_global_machine_has_no_service_access():
    principal = AuthenticatedPrincipal.for_machine(
        "test", auth_scheme="api_key", scopes=(PROFILE_READ_ALL_SCOPE,)
    )
    with pytest.raises(ForbiddenError):
        diagnostics.overview(principal, lambda: pytest.fail("pool access"))


def test_owner_evidence_and_stale_warning(client, harness, monkeypatch):
    harness.authorize(client)
    assert PATH in [
        tool.href for tool in web.visible_account_tools(asgi._user(ROLE_OWNER))
    ]
    stamp = datetime(2026, 10, 3, tzinfo=timezone.utc)
    monkeypatch.setattr(
        release_evidence, "RUNNING_BUILD", release_evidence.Build(SHA, 1777777777)
    )
    monkeypatch.setattr(
        release_evidence,
        "read_schedule",
        lambda *_: release_evidence.ScheduleCheck("Matched", stamp, True),
    )
    monkeypatch.setattr(
        diagnostics.backup_report, "storage", lambda: "Latest dump unavailable"
    )
    monkeypatch.setattr(
        diagnostics.backup_report, "upload_status", lambda: "Upload failed"
    )
    monkeypatch.setattr(diagnostics, "get_database_url", lambda: "unused")
    monkeypatch.setattr(
        diagnostics,
        "inspect_database",
        lambda *a, **kw: SimpleNamespace(
            current_revision="private unknown revision",
            head_revision="known_head",
            pending_revisions=("known_head",),
            compatible=False,
            detail="private",
        ),
    )
    monkeypatch.setattr(web.dependencies, "get_dal", lambda: SimpleNamespace(pool=None))
    monkeypatch.setattr(
        diagnostics.release_reads,
        "summary",
        lambda *_: {
            "dependencies": {
                "profiles": 2,
                "unfenced": 1,
                "jefit": 1,
                "pending_chunks": 4,
            },
            "jobs": {"daily": {"status": "failed", "updated_at": stamp, "failures": 1}},
            "feeds": {"connections": 1, "sessions_current": 1, "routines_current": 0},
        },
    )
    result = client.get(PATH)
    assert result.status_code == 200
    assert "no-store" in result.headers["cache-control"]
    for term in (
        SHA,
        "Stale",
        "Matched",
        "Check migrations",
        "known_head",
        "Upload failed",
        "1 / 1",
        "0 / 1",
        "1 failed",
        "Pending delivery chunks",
        "Plans retired by R3",
        "Strength episodes retired by R3",
        "Active global cycles left unchanged",
        "No JEFIT cutover recorded",
        "Pete programming commands are retired for all profiles",
        "Retired programming requests without success",
        "No record",
    ):
        assert term in result.text
    assert "private" not in result.text
    assert "<form" not in result.text
    assert not harness.job_ids


def test_read_failures_do_not_leak_diagnostics(client, harness, monkeypatch):
    harness.authorize(client)

    def fail(*args, **kwargs):
        raise RuntimeError("private data")

    monkeypatch.setattr(diagnostics, "get_database_url", fail)
    monkeypatch.setattr(web.dependencies, "get_dal", fail)
    monkeypatch.setattr(diagnostics.backup_report, "storage", fail)
    monkeypatch.setattr(diagnostics.backup_report, "upload_status", fail)
    monkeypatch.setattr(release_evidence, "RUNNING_BUILD", None)
    result = client.get(PATH)
    assert result.status_code == 200
    assert "private data" not in result.text
    for term in (
        "No valid build stamp",
        "Profile counts unavailable",
        "Job history unavailable",
        "Schema check unavailable",
        "Local backup status unavailable",
    ):
        assert term in result.text
