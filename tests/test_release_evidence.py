from datetime import datetime, timedelta, timezone
import subprocess
from types import SimpleNamespace

import pytest

from pete_e.cli import release_check
from pete_e.infrastructure import release_evidence as evidence

NOW = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)
SHA = "ab" * 20
BUILD = evidence.Build(SHA, int(NOW.timestamp()) - 30)


@pytest.fixture
def receipt(tmp_path, monkeypatch):
    path = tmp_path / "schedule.check"
    monkeypatch.setattr(evidence, "receipt_path", lambda: path)
    monkeypatch.setattr(evidence, "RUNNING_BUILD", BUILD)
    monkeypatch.setattr(
        release_check, "time", SimpleNamespace(time=lambda: NOW.timestamp())
    )
    return path


def test_build_stamp_validation_and_process_pinning(monkeypatch, tmp_path):
    stamp = tmp_path / "build.txt"
    monkeypatch.setattr(evidence, "package_resource", lambda *args: stamp)
    assert evidence.read_build() is None
    for bad in ("", SHA, "0" * 40 + " 1777777777\n", SHA + " 1777777777\nextra"):
        stamp.write_text(bad)
        assert evidence.read_build() is None
    stamp.write_text(f"{SHA} {BUILD.stamped}\n")
    assert evidence.read_build() == BUILD
    monkeypatch.setattr(evidence, "RUNNING_BUILD", evidence.read_build())
    stamp.write_text("changed checkout")
    assert evidence.RUNNING_BUILD == BUILD


@pytest.mark.parametrize(
    "result,expected",
    [
        (b"expected\n", "Matched"),
        (b"private command\n", "Mismatch"),
        (None, "Unavailable"),
        ("timeout", "Unavailable"),
    ],
)
def test_install_receipt_is_bounded_and_private(receipt, monkeypatch, result, expected):
    def read(command, **kwargs):
        assert command == ["crontab", "-l"] and kwargs["timeout"] == 5
        if result == "timeout":
            raise subprocess.TimeoutExpired(command, 5)
        return SimpleNamespace(stdout=result, returncode=int(result is None))

    monkeypatch.setattr(
        release_check.cron_manager, "build_crontab_from_csv", lambda: "expected\n"
    )
    monkeypatch.setattr(release_check.subprocess, "run", read)
    assert not release_check.record("c" * 40)
    assert not receipt.exists()
    assert release_check.record(SHA) is (expected == "Matched")
    assert receipt.stat().st_mode & 0o777 == 0o600
    assert b"private" not in receipt.read_bytes()
    check = evidence.read_schedule(BUILD, NOW)
    assert check == evidence.ScheduleCheck(expected, NOW)
    assert evidence.read_schedule(BUILD, NOW + timedelta(days=1)).stale
    assert (
        evidence.read_schedule(BUILD, NOW - timedelta(seconds=1)).state == "Unavailable"
    )
    for other in (
        evidence.Build(SHA, BUILD.stamped + 1),
        evidence.Build("c" * 40, BUILD.stamped),
    ):
        assert evidence.read_schedule(other, NOW).state == "Different build"
    receipt.chmod(0o644)
    assert evidence.read_schedule(BUILD, NOW).state == "Unavailable"


def test_missing_invalid_or_linked_receipts_fail_closed(receipt):
    assert evidence.read_schedule(BUILD, NOW).state == "Unavailable"
    assert evidence.read_schedule(None, NOW).state == "Unavailable"
    receipt.write_bytes(b"untrusted " * 200)
    receipt.chmod(0o600)
    assert evidence.read_schedule(BUILD, NOW).state == "Unavailable"
    target = receipt.rename(receipt.with_suffix(".old"))
    target.write_text(f"{SHA} {BUILD.stamped} {int(NOW.timestamp())} match\n")
    receipt.symlink_to(target)
    assert evidence.read_schedule(BUILD, NOW).state == "Unavailable"
