"""Same-email qualification through the actual destination boundary, no live probes."""

import json
from uuid import uuid4

import pytest

from scripts import dropbox_destination as cli, upload_backup_to_dropbox as uploader
from pete_e.infrastructure import backup_destination as d, backup_retention as r
from tests.dropbox_accounts import accounts, credentials

pytestmark = pytest.mark.contract


@pytest.fixture
def enrolled(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_ROOT", str(tmp_path))
    monkeypatch.setenv("DROPBOX_BACKUP_DIR", "/Backups")
    a, b = accounts(monkeypatch)
    candidate = tmp_path / "candidate"
    d.atomic(candidate, credentials("a"))
    opts = dict(local_id=str(uuid4()), mode="app-folder")
    identity = d.install(candidate, **opts)
    assert not d.manifest().exists()
    pin = d.fingerprint(identity)
    monkeypatch.setenv("DROPBOX_BACKUP_PIN", pin)
    d.install(candidate, **opts, approval=pin)
    return a, b, candidate, identity


def test_rotation_and_persistence(enrolled, monkeypatch):
    a, b, path, identity = enrolled
    assert a.account.email == b.account.email
    d.atomic(path, credentials("b"))
    with pytest.raises(d.Rejected, match="account mismatch"):
        d.install(path, rotate=True)
    assert d.Verified().identity == identity
    a.account.email = "changed@example.invalid"
    d.atomic(path, credentials("renewed"))
    with r.locked():
        assert cli.main(["rotate", "--candidate", str(path)]) == 1
        with pytest.raises(r.Rejected, match="already running"):
            r.execute("preview", 1, r.DEFAULT)
    with monkeypatch.context() as m:
        m.setattr(d.os, "replace", lambda *args: (_ for _ in ()).throw(OSError()))
        with pytest.raises(OSError):
            d.install(path, rotate=True)
    assert d.local() == (identity, credentials("a"))
    assert cli.main(["rotate", "--candidate", str(path)]) == 0
    assert d.local() == (identity, credentials("renewed"))


@pytest.mark.parametrize(
    "issue",
    ["token", "folder", "namespace", "home", "account", "missing", "revoked", "scope"],
)
def test_no_mutation(enrolled, tmp_path, issue, capsys):
    a, b, path, identity = enrolled
    state = r.read_state()
    state.update(
        {
            "enabled": True,
            "approved_by": 1,
            "root": identity["folder"],
            "managed": {"old": "fingerprint"},
        }
    )
    r.save(state)
    active = d.Verified()
    if issue == "token":
        d.atomic(
            d.credential_path(identity),
            dict(destination=identity, credentials=credentials("b")),
        )
    elif issue == "folder":
        a.base.id = "id:replacement"
    elif issue == "namespace":
        a.account.root_info.root_namespace_id = "999"
    elif issue == "home":
        a.account.root_info.home_namespace_id = "999"
    elif issue == "account":
        a.account.account_id = "x" * 40
    elif issue == "missing":
        a.account = object()
    else:
        a.error = (
            "invalid_grant" if issue == "revoked" else "invalid_scope"
        ) + " private-detail"
        assert cli.main(["check"]) == 1
        output = capsys.readouterr().err
        assert ("revoked" if issue == "revoked" else "permissions") in output
        assert "private-detail" not in output
    stamp = "20250101T010000Z"
    paths = [tmp_path / f"{name}_{stamp}.enc" for name in ("env", "postgres")]
    for item in paths:
        item.write_bytes(b"encrypted")
    with pytest.raises(d.Rejected):
        uploader.main(
            [
                "--target-dir",
                "/Backups/" + stamp,
                "--latest-dir",
                "/Backups/latest",
                *map(str, paths),
            ]
        )
    with pytest.raises(d.Rejected):
        r.execute("preview", 1, r.DEFAULT)
    if issue in ("folder", "namespace", "home", "account", "missing"):
        with pytest.raises(d.Rejected):
            r.after_upload(active, stamp, {}, "scheduled", parent_id="id:child")
        with pytest.raises((ValueError, d.Rejected)):
            active.files_delete_v2("/Backups/old", parent_rev="a" * 12)
    assert not a.writes and not b.writes


def test_legacy_and_cross_destination(enrolled, monkeypatch, tmp_path):
    a, b, path, identity = enrolled
    policy = {**r.DEFAULT, "days": 9}
    legacy = dict(
        policy=policy,
        enabled=True,
        managed={"old": "x"},
        verified="old",
        usage={"used": 1},
    )
    d.atomic(tmp_path / ".retention.json", legacy)
    state = r.read_state()
    assert state["policy"] == policy and not state["enabled"] and not state["managed"]
    assert "verified" not in state and "usage" not in state
    r.execute("preview", 1, policy)
    assert json.loads(next(tmp_path.glob(".retention-archive-*")).read_text()) == legacy
    token = r.read_state()["preview"]["token"]
    d.atomic(path, credentials("b"))
    opts = dict(local_id=str(uuid4()), mode="app-folder")
    other = d.install(path, **opts)
    d.manifest().rename(tmp_path / "retired")
    pin = d.fingerprint(other)
    d.install(path, approval=pin, **opts)
    with pytest.raises(d.Rejected, match="pin"):
        d.Verified()
    monkeypatch.setenv("DROPBOX_BACKUP_PIN", pin)
    assert d.Verified().identity == other
    with pytest.raises(d.Rejected, match="Preview"):
        r.execute("approve", 1, token)
    assert not a.writes and not b.writes and not r.read_state()["enabled"]


@pytest.mark.parametrize("incomplete", [False, True])
def test_chunked_upload_holds_destination_through_latest(
    enrolled, tmp_path, monkeypatch, incomplete
):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from dropbox.files import FolderMetadata

    a, b, candidate, identity = enrolled
    d.atomic(candidate, credentials("renewed"))
    stamp = "20250101T010000Z"
    paths = [tmp_path / f"{name}_{stamp}.enc" for name in ("env", "postgres")]
    for item in paths:
        item.write_bytes(b"encrypted")
    monkeypatch.setattr(uploader, "SMALL_UPLOAD_LIMIT", 2)
    monkeypatch.setattr(uploader, "CHUNK_SIZE", 3)
    commits = []

    def create(path):
        assert path in ("/Backups/" + stamp, "/Backups/latest")
        a.entries[path] = FolderMetadata(
            name=path.split("/")[-1],
            id="id:" + path.split("/")[-1],
            path_lower=path.lower(),
        )
        return SimpleNamespace(metadata=a.entries[path])

    create("/Backups/latest")
    for name in ("env", "postgres"):
        path = f"/Backups/latest/{name}_latest.enc"
        a.entries[path] = d.dropbox.files.FileMetadata(
            name=path.split("/")[-1],
            path_lower=path.lower(),
            rev="a" * 12,
            id="id:" + name,
        )

    def start(data):
        with ThreadPoolExecutor() as executor:
            with pytest.raises(d.Rejected, match="already running"):
                executor.submit(d.install, candidate, rotate=True).result()
            with pytest.raises(d.Rejected, match="already running"):
                executor.submit(r.execute, "preview", 1, r.DEFAULT).result()
        assert data == b"enc"
        return SimpleNamespace(session_id="test")

    def finish(data, cursor, commit):
        assert data == b"ted" and cursor.offset == 6
        assert commit.mode.is_update() == ("/latest/" in commit.path)
        assert commit.strict_conflict
        commits.append(commit.path)
        a.entries[commit.path] = d.dropbox.files.FileMetadata(
            name=commit.path.split("/")[-1],
            id="id:file" + str(len(commits)),
            size=9,
            rev="a" * 12,
            path_lower=commit.path.lower(),
            content_hash=r.content_hash(paths[0]),
        )
        return a.entries[commit.path]

    if incomplete:

        def unavailable():
            raise RuntimeError("missing_scope")

        a.users_get_space_usage = unavailable
        monkeypatch.setattr(r, "notify", lambda message: None)
    a.files_create_folder_v2 = create
    a.files_upload_session_start = start
    a.files_upload_session_append_v2 = lambda data, cursor: None
    a.files_upload_session_finish = finish
    assert uploader.main(
        [
            "--target-dir",
            "/Backups/" + stamp,
            "--latest-dir",
            "/Backups/latest",
            *map(str, paths),
        ]
    ) == (23 if incomplete else 0)
    assert r.read_state()["retention_incomplete"] is incomplete
    assert len(commits) == 4 and commits[-1] == "/Backups/latest/postgres_latest.enc"
    assert r.read_state()["verified"] == stamp
    assert d.local() == (identity, credentials("a"))


def test_legacy_token_never_enrolls(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_ROOT", str(tmp_path))
    for key, value in credentials("a").items():
        monkeypatch.setenv("DROPBOX_" + key.upper(), value)
    monkeypatch.setattr(
        d.dropbox, "Dropbox", lambda **kw: pytest.fail("global credential used")
    )
    with pytest.raises(d.Rejected, match="unenrolled"):
        d.Verified()
    assert not d.manifest().exists()
