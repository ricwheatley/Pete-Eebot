"""Dropbox rotation contract. All remote calls use an in-memory inventory."""

from datetime import date
from types import SimpleNamespace
import os
import subprocess

import pytest

from pete_e.infrastructure import backup_retention as r
from scripts import upload_backup_to_dropbox as uploader

pytestmark = pytest.mark.contract


class Remote:
    def __init__(self):
        self.identity = {"folder": "id:base"}
        self.root = r.folder()
        self.files = {}
        self.deleted = []
        self.users_get_space_usage = lambda: SimpleNamespace(
            used=1,
            allocation=SimpleNamespace(
                is_individual=lambda: True,
                get_individual=lambda: SimpleNamespace(allocated=100),
            ),
        )
        self.base = r.FolderMetadata(
            name="backups", id="id:base", path_display=self.root
        )
        for n in range(1, 9):
            self.add(f"2020010{n}T010000Z")

    def verify(self):
        assert self.base.id == self.identity["folder"]

    def add(self, stamp):
        for kind in ("env", "postgres"):
            name = f"{kind}_{stamp}.enc"
            path = f"{self.root}/{stamp}/{name}"
            self.files[path] = r.FileMetadata(
                name=name,
                path_display=path,
                id="id:" + name,
                rev="a" * 12,
                size=100,
                content_hash="b" * 64,
            )
        return {f.name: f.rev for f in self.files.values() if stamp in f.name}

    def files_get_metadata(self, path, **kwargs):
        if path == self.root:
            return self.base
        assert kwargs["include_has_explicit_shared_members"]
        if path not in self.files:
            from dropbox.files import GetMetadataError, LookupError

            raise uploader.ApiError(
                "request", GetMetadataError.path(LookupError.not_found), None, None
            )
        return self.files[path]

    def files_list_folder(self, path, **kwargs):
        assert kwargs["include_has_explicit_shared_members"]
        return SimpleNamespace(
            entries=list(self.files.values())[:3], has_more=True, cursor="next"
        )

    def files_list_folder_continue(self, cursor):
        assert cursor == "next"
        return SimpleNamespace(entries=list(self.files.values())[3:], has_more=False)

    def files_delete_v2(self, path, parent_rev):
        assert parent_rev == self.files[path].rev
        self.deleted.append(self.files.pop(path).name)


@pytest.fixture
def remote(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_ROOT", str(tmp_path))
    monkeypatch.setenv("DROPBOX_BACKUP_DIR", "/backups")
    dbx = Remote()
    monkeypatch.setattr(r, "client", lambda: dbx)
    monkeypatch.setattr(r, "destination", lambda: dbx.identity)
    return dbx


def preview():
    r.execute("preview", 1, r.DEFAULT)
    return r.read_state()["preview"]


def test_calendar_buckets():
    stamps = [
        d + "T120000Z"
        for d in [
            "20251231",
            "20260101",
            "20260102",
            "20260105",
            "20260106",
            "20260107",
            "20260108",
            "20260109",
        ]
    ]
    keep = r.select(stamps, r.DEFAULT, set(), date(2026, 1, 9))
    assert "monthly" in keep[stamps[0]]
    assert stamps[1] not in keep and "weekly" in keep[stamps[2]]
    assert "daily" in keep[stamps[3]] and "newest" in keep[stamps[-1]]


@pytest.mark.parametrize(
    "issue", ["owner", "token", "expired", "changed", "verification", "folder"]
)
def test_fail_closed(remote, monkeypatch, issue):
    token = preview()["token"]
    if issue == "expired":
        monkeypatch.setattr(r.time, "time", lambda: 9999999999)
    if issue == "changed":
        next(iter(remote.files.values())).rev = "f" * 12
    if issue == "folder":
        remote.base.id = "id:other"

    def reject(*args):
        assert issue == "verification"
        raise RuntimeError("private detail")

    monkeypatch.setattr(r, "verify_anchor", reject)
    with pytest.raises(r.Rejected) as err:
        r.execute(
            "approve",
            2 if issue == "owner" else 1,
            "wrong" if issue == "token" else token,
        )
    assert "private detail" not in str(err.value)
    assert not remote.deleted and not r.read_state()["enabled"]


def test_rotation(remote, monkeypatch, tmp_path):
    monkeypatch.setattr(r, "verify_anchor", lambda dbx, plan: max(plan["keep"]))
    remote.add("20180101T010000Z")
    remote.files.pop("/backups/20180101T010000Z/env_20180101T010000Z.enc")
    remote.add("latest")
    remote.add("20180201T010000Z")
    remote.files[
        "/backups/20180201T010000Z/env_20180201T010000Z.enc"
    ].has_explicit_shared_members = True
    p = preview()
    assert not remote.deleted and p["plan"]["reclaim"] == 600
    assert (tmp_path / ".retention.json").stat().st_mode & 0o777 == 0o600
    r.execute("approve", 1, p["token"])
    assert len(remote.deleted) == 6
    with pytest.raises(r.Rejected):
        r.execute("approve", 1, p["token"])
    remote.add("20210101T010000Z")
    for i in (2, 3):
        stamp = f"2021010{i}T010000Z"
        r.after_upload(remote, stamp, remote.add(stamp), "deployment")
    assert len(remote.deleted) == 10
    assert all("2020010" in name for name in remote.deleted)
    r.execute("pause", 1, None)
    stamp = "20210104T010000Z"
    r.after_upload(remote, stamp, remote.add(stamp), "deployment")
    assert len(remote.deleted) == 10 and not r.read_state()["enabled"]


def test_anchor(remote, tmp_path, monkeypatch):
    stamp = "20200108T010000Z"
    staging = tmp_path / "cloud-staging"
    staging.mkdir()
    monkeypatch.setenv("BACKUP_ENCRYPTION_PASSPHRASE", os.urandom(16).hex())
    for f in remote.files.values():
        if stamp in f.name:
            path = staging / f.name
            subprocess.run(
                [
                    "openssl",
                    "enc",
                    "-aes-256-cbc",
                    "-pbkdf2",
                    "-salt",
                    "-out",
                    str(path),
                    "-pass",
                    "env:BACKUP_ENCRYPTION_PASSPHRASE",
                ],
                input=b"probe",
                check=True,
            )
            f.content_hash = r.content_hash(path)
            f.size = path.stat().st_size
    probe = tmp_path / "pg_restore"
    probe.write_text('#!/bin/sh\ntest "$1" = --list && grep -q probe\n')
    probe.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:" + os.environ["PATH"])
    plan = preview()["plan"]
    assert r.verify_anchor(remote, plan) == stamp
    path.write_bytes(b"corrupt")
    with pytest.raises(r.Rejected):
        r.verify_anchor(remote, plan)


def test_upload_checks_before_latest(remote, monkeypatch, tmp_path):
    stamp = "20220101T010000Z"
    paths = [tmp_path / f"{name}_{stamp}.enc" for name in ("env", "postgres")]
    for path in paths:
        path.write_bytes(b"test")
    calls = []

    def upload(data, path, **kwargs):
        calls.append(path)
        return SimpleNamespace(
            size=len(data),
            path_lower=path.lower(),
            rev="a" * 12,
            content_hash="bad" if len(calls) == 2 else r.content_hash(paths[0]),
        )

    remote.files_upload = upload

    def create(path):
        remote.files[path] = r.FolderMetadata(
            name=path.split("/")[-1], id="id:sub", path_lower=path.lower()
        )
        return SimpleNamespace(metadata=remote.files[path])

    remote.files_create_folder_v2 = create
    args = SimpleNamespace(
        target_dir="/backups/" + stamp, latest_dir="/backups/latest", files=paths
    )
    with pytest.raises(ValueError):
        uploader.upload(args)
    assert not any("latest" in path for path in calls)
    with pytest.raises(r.Rejected, match="already exists"):
        uploader.upload(args)
    remote.files.pop(args.target_dir)
    uploader.upload(args)
    assert calls[-1] == "/backups/latest/postgres_latest.enc"
    assert not remote.deleted


def test_pressure_alert_once_per_day(remote, monkeypatch):
    messages = []
    allocation = SimpleNamespace(
        is_individual=lambda: True,
        get_individual=lambda: SimpleNamespace(allocated=100),
    )
    remote.users_get_space_usage = lambda: SimpleNamespace(
        used=85, allocation=allocation
    )
    monkeypatch.setattr(r, "notify", messages.append)
    for i in (1, 2):
        stamp = f"2022010{i}T010000Z"
        r.after_upload(remote, stamp, remote.add(stamp), "deployment")
    assert len(messages) == 1 and "85%" in messages[0]
    assert not remote.deleted and r.read_state()["usage"]["used"] == 85


def test_daily_job_requires_approval(tmp_path, monkeypatch):
    import sys

    (tmp_path / ".env").write_text(
        "DATABASE_URL=postgresql:///test\nBACKUP_CLOUD_UPLOAD=0\n"
    )
    for key, value in {
        "ENV_FILE": tmp_path / ".env",
        "PROJECT_ROOT": tmp_path,
        "BACKUP_ROOT": tmp_path / "backups",
        "PYTHON_BIN": sys.executable,
        "PATH": f"{tmp_path}:" + os.environ["PATH"],
    }.items():
        monkeypatch.setenv(key, str(value))
    for name, body in (("pg_dump", 'echo archive > "$3"'), ("pg_restore", "exit 0")):
        path = tmp_path / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o700)
    cmd = ["bash", "scripts/backup_db.sh", "--daily"]
    subprocess.run(cmd, check=True)
    dump = tmp_path / "backups/postgres/latest.dump"
    assert not dump.exists()
    from pete_e.infrastructure import backup_destination as d

    identity = {"path": d.folder().lower(), "folder": "id:base"}
    d.atomic(d.manifest(), identity)
    monkeypatch.setenv("DROPBOX_BACKUP_PIN", d.fingerprint(identity))
    r.save({**r.read_state(), "enabled": True, "approved_by": 1, "root": "id:base"})
    subprocess.run(cmd, check=True)
    assert dump.read_text() == "archive\n"


def test_recursive_listing_includes_root_and_canonical_paths(remote):
    remote.files[remote.root] = remote.base
    for entry in remote.files.values():
        entry.path_lower = entry.path_display.lower()
        if isinstance(entry, r.FileMetadata):
            entry.path_display = None
    plan = preview()["plan"]
    assert len(plan["sets"]) == 8 and plan["reclaim"] == 600
    assert plan["ignored"] == 0 and not remote.deleted


@pytest.mark.parametrize("path", ["/backups", "/backups-other", "/other", None])
def test_unverified_folder_blocks_review(remote, path):
    remote.files["unexpected"] = r.FolderMetadata(
        name="other", id="id:other", path_display=path
    )
    with pytest.raises(r.Rejected):
        preview()
    assert not remote.deleted and not r.read_state().get("preview")


def test_conflicting_canonical_path_blocks_review(remote):
    next(iter(remote.files.values())).path_lower = "/other/file"
    with pytest.raises(r.Rejected):
        preview()
    assert not remote.deleted
