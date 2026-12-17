"""Retained script names are inert even with historic flags."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "script", ["generate_plan", "run_sunday_review", "weekly_calibration"]
)
def test_manual_programming_disabled(script):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts." + script,
            "--start-date",
            "2025-10-27",
            "--dry-run",
        ],
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0 and "programming is retired" in result.stderr
    assert not result.stdout
