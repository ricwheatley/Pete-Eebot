"""Exercise the pinned SDK without opening a socket, including OAuth serialization."""

import json
from urllib.parse import parse_qs
from uuid import uuid4

import dropbox
import pytest
import requests

from pete_e.infrastructure import backup_destination as d, backup_retention as r
from scripts import upload_backup_to_dropbox as uploader
from tests.dropbox_accounts import credentials, accounts

pytestmark = pytest.mark.contract


@pytest.fixture
def destination(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_ROOT", str(tmp_path))
    monkeypatch.setenv("DROPBOX_BACKUP_DIR", "/Backups")

    def enroll():
        candidate = tmp_path / "candidate"
        d.atomic(candidate, credentials("a"))
        opts = dict(local_id=str(uuid4()), mode="app-folder")
        pin = d.fingerprint(d.install(candidate, **opts))
        monkeypatch.setenv("DROPBOX_BACKUP_PIN", pin)
        return d.install(candidate, **opts, approval=pin)

    return enroll


def test_real_sdk_separates_default_team_home_and_rejects_reduced_grant(
    destination, monkeypatch, tmp_path
):
    scope = " ".join(d.SCOPES)
    calls = []

    def send(self, request, **kwargs):
        assert "Dropbox-API-Path-Root" not in request.headers
        route = request.path_url
        calls.append(route)
        if route == "/oauth2/token":
            assert parse_qs(request.body)["scope"] == [" ".join(d.SCOPES)]
            body = dict(access_token="synthetic", expires_in=14400, scope=scope)
        elif route == "/2/users/get_current_account":
            body = dict(
                account_id="dbid:" + "A" * 35,
                email="same@example.invalid",
                email_verified=True,
                disabled=False,
                name=dict(
                    display_name="Alex Smith",
                    given_name="Alex",
                    surname="Smith",
                    familiar_name="Alex",
                    abbreviated_name="AS",
                ),
                locale="en",
                referral_link="https://example.invalid",
                is_paired=False,
                account_type={".tag": "business"},
                root_info={
                    ".tag": "team",
                    "root_namespace_id": "456",
                    "home_namespace_id": "123",
                    "home_path": "/Alex",
                },
            )
        elif route == "/2/files/get_metadata":
            assert json.loads(request.body)["path"] == "/Backups"
            body = {
                ".tag": "folder",
                "name": "Backups",
                "path_display": "/Backups",
                "path_lower": "/backups",
                "id": "id:original",
            }
        else:
            pytest.fail("Unexpected Dropbox request")
        response = requests.Response()
        response.url = request.url
        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps(body).encode()
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    identity = destination()
    assert (identity["namespace"], identity["home"]) == ("456", "123")
    assert d.Verified().identity == identity
    scope = "account_info.read files.metadata.read"
    d.atomic(tmp_path / "new", credentials("renewed"))
    calls.clear()
    with pytest.raises(d.Rejected, match="permissions"):
        d.install(tmp_path / "new", rotate=True)
    assert calls == ["/oauth2/token"]
    assert d.local() == (identity, credentials("a"))


@pytest.mark.parametrize(
    "issue", ["shared-file", "shared-folder", "unexpected-path", "timestamp-collision"]
)
def test_reject_unsafe_upload_before_first_write(
    destination, issue, monkeypatch, tmp_path
):
    a, b = accounts(monkeypatch)
    destination()
    stamp = "20250101T010000Z"
    latest = "/Backups/latest"
    target = "/Backups/" + stamp
    a.entries[latest] = dropbox.files.FolderMetadata(
        name="latest", id="id:child", path_lower=latest.lower()
    )
    if issue == "shared-file":
        path = latest + "/postgres_latest.enc"
        a.entries[path] = dropbox.files.FileMetadata(
            name="postgres_latest.enc",
            id="id:shared",
            rev="a" * 12,
            path_lower=path.lower(),
            has_explicit_shared_members=True,
        )
    elif issue == "shared-folder":
        a.entries[latest].shared_folder_id = "123"
    elif issue == "unexpected-path":
        a.entries[latest].path_lower = "/other/latest"
    else:
        a.entries[target] = a.entries[latest]
    paths = [tmp_path / f"{name}_{stamp}.enc" for name in ("postgres", "env")]
    for path in paths:
        path.write_bytes(b"encrypted")
    with pytest.raises(d.Rejected):
        uploader.main(
            ["--target-dir", target, "--latest-dir", latest, *map(str, paths)]
        )
    assert not a.writes and not b.writes


@pytest.mark.parametrize(
    "issue", ["link", "readable", "wrong-root", "no-owner", "string-flag"]
)
def test_restored_state_needs_protected_approval(
    destination, monkeypatch, tmp_path, issue
):
    accounts(monkeypatch)
    identity = destination()
    state = r.read_state()
    state.update(
        {
            "enabled": True,
            "approved_by": 1,
            "root": identity["folder"],
        }
    )
    if issue == "wrong-root":
        state["root"] = "id:other"
    elif issue == "no-owner":
        del state["approved_by"]
    elif issue == "string-flag":
        state["enabled"] = "false"
    r.save(state)
    path = tmp_path / ".retention.json"
    if issue == "link":
        path.rename(tmp_path / "original")
        path.symlink_to(tmp_path / "original")
    if issue == "readable":
        path.chmod(0o644)
    assert not r.read_state()["enabled"]


def test_reject_paths_outside_authorised_folder(destination, monkeypatch):
    a, b = accounts(monkeypatch)
    destination()
    client = d.Verified()
    with pytest.raises(d.Rejected):
        client.files_delete_v2("/Backups-other/file", parent_rev="a" * 12)
    with pytest.raises(d.Rejected):
        client.files_upload(b"encrypted", "/Backups/../other")
    with pytest.raises(d.Rejected):
        client.files_create_folder_v2("/Backups")
    with pytest.raises(d.Rejected):
        client.files_delete_v2("/Backups/file")
    assert not a.writes and not b.writes


@pytest.mark.parametrize(
    "issue", ["account", "folder", "receipt", "post-delete", "stable"]
)
def test_auto_prune_rechecks_identity_between_metadata_and_delete(
    destination, monkeypatch, tmp_path, issue
):
    """An account change after checking the first candidate must stop the delete."""
    import os
    import subprocess

    a, b = accounts(monkeypatch)
    identity = destination()
    old, incoming = "20200101T010000Z", "20250101T010000Z"
    staging = tmp_path / "cloud-staging"
    staging.mkdir()
    monkeypatch.setenv("CLOUD_STAGING_DIR", str(staging))
    monkeypatch.delenv("BACKUP_ENCRYPTION_KEY_FILE", raising=False)
    monkeypatch.setenv("BACKUP_ENCRYPTION_PASSPHRASE", os.urandom(16).hex())
    probe = tmp_path / "pg_restore"
    probe.write_text('#!/bin/sh\ntest "$1" = --list && grep -q probe\n')
    probe.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + ":" + os.environ["PATH"])
    uploaded = {}
    for stamp in (old, incoming):
        directory = f"/Backups/{stamp}"
        a.entries[directory] = dropbox.files.FolderMetadata(
            name=stamp,
            id="id:" + stamp,
            path_display=directory,
            path_lower=directory.lower(),
        )
        for kind in ("env", "postgres"):
            name = f"{kind}_{stamp}.enc"
            local = staging / name
            subprocess.run(
                [
                    "openssl",
                    "enc",
                    "-aes-256-cbc",
                    "-pbkdf2",
                    "-salt",
                    "-out",
                    str(local),
                    "-pass",
                    "env:BACKUP_ENCRYPTION_PASSPHRASE",
                ],
                input=b"probe",
                check=True,
            )
            path = f"/Backups/{stamp}/{name}"
            a.entries[path] = dropbox.files.FileMetadata(
                name=name,
                id="id:" + kind + stamp,
                path_lower=path.lower(),
                path_display=path,
                size=local.stat().st_size,
                content_hash=r.content_hash(local),
                rev="a" * 12,
            )
            if stamp == incoming:
                uploaded[name] = "a" * 12

    a.files_list_folder = lambda *args, **kwargs: dropbox.files.ListFolderResult(
        entries=list(a.entries.values()), has_more=False, cursor="next"
    )
    dbx = d.Verified()
    _, sets, _, _ = r.inventory(dbx)
    state = r.read_state()
    state.update(
        {
            "approved_by": 1,
            "enabled": True,
            "root": identity["folder"],
            "kinds": {old: "scheduled"},
            "managed": {old: r.fingerprint(sets[old])},
        }
    )
    r.save(state)
    original = a.files_get_metadata

    checked = 0
    changed = False

    def switch(path, **kwargs):
        nonlocal checked, changed
        result = original(path, **kwargs)
        if path.endswith(f"env_{old}.enc"):
            checked += 1
            # First the batch preflight, then the final candidate check.
            if checked == 2:
                if issue == "account":
                    a.account = b.account
                elif issue == "folder":
                    a.entries[f"/Backups/{old}"].id = "id:changed"
                elif issue == "receipt":
                    r.read_state().receipt.unlink()
                changed = True
        return result

    a.files_get_metadata = switch
    if issue in ("stable", "post-delete"):

        def delete(path, parent_rev):
            assert a.entries[path].rev == parent_rev and old in path
            a.writes.append(path)
            del a.entries[path]
            if issue == "post-delete":
                a.entries[f"/Backups/{old}"].id = "id:changed"

        a.files_delete_v2 = delete
        if issue == "post-delete":
            with r.locked(), pytest.raises(d.Rejected, match="changed"):
                r.after_upload(
                    dbx, incoming, uploaded, "scheduled", parent_id="id:" + incoming
                )
            assert len(a.writes) == 1
            assert (
                not r.read_state()["enabled"] and r.read_state()["retention_incomplete"]
            )
            return
        with r.locked():
            r.after_upload(
                dbx, incoming, uploaded, "scheduled", parent_id="id:" + incoming
            )
        assert changed and len(a.writes) == 2 and r.read_state()["enabled"]
        return
    with r.locked(), pytest.raises(d.Rejected, match="mismatch|changed"):
        r.after_upload(dbx, incoming, uploaded, "scheduled", parent_id="id:" + incoming)
    assert changed and not r.read_state()["enabled"]
    if issue != "receipt":
        assert r.read_state()["retention_incomplete"]
    assert not a.writes and not b.writes


@pytest.mark.parametrize("phase", ["start", "append", "finish", "small"])
def test_folder_swap_stops_upload_batch(destination, monkeypatch, tmp_path, phase):
    from types import SimpleNamespace

    a, b = accounts(monkeypatch)
    destination()
    stamp = "20250101T010000Z"
    parent = "/Backups/" + stamp
    paths = [tmp_path / f"{name}_{stamp}.enc" for name in ("postgres", "env")]
    for path in paths:
        path.write_bytes(b"encrypted")

    def create(path):
        assert path == parent
        a.entries[path] = dropbox.files.FolderMetadata(
            name=stamp, id="id:child", path_lower=path.lower()
        )
        return SimpleNamespace(metadata=a.entries[path])

    operations = []

    def change(step):
        operations.append(step)
        if step == phase:
            a.entries[parent].id = "id:changed"

    def start(data):
        change("start")
        return SimpleNamespace(session_id="session")

    def upload(data, path, **kwargs):
        change("small")

    def append(data, cursor):
        change("append")

    def finish(data, cursor, commit):
        change("finish")

    a.files_create_folder_v2 = create
    a.files_upload = upload
    a.files_upload_session_start = start
    a.files_upload_session_append_v2 = append
    a.files_upload_session_finish = finish
    if phase != "small":
        monkeypatch.setattr(uploader, "SMALL_UPLOAD_LIMIT", 2)
        monkeypatch.setattr(uploader, "CHUNK_SIZE", 3)
    with pytest.raises(d.Rejected, match="subfolder changed"):
        uploader.main(
            [
                "--target-dir",
                parent,
                "--latest-dir",
                "/Backups/latest",
                *map(str, paths),
            ]
        )
    assert operations[-1] == phase and not a.writes and not b.writes
    assert "verified" not in r.read_state()


def test_reject_receipt_in_backup_tree(destination, monkeypatch, tmp_path):
    accounts(monkeypatch)
    destination()
    monkeypatch.setenv("DROPBOX_RETENTION_AUTHORITY_DIR", str(tmp_path / "authority"))
    assert r.read_state()["unreadable"]
    with pytest.raises(d.Rejected):
        r.execute("preview", 1, r.DEFAULT)
