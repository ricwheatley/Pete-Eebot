"""Rehearse independent approval against immutable synthetic captures."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.domain.command_target import target_scope
from pete_e.domain.profile import UserProfile
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.workout_evidence import HistoryWindow
from pete_e.infrastructure.jefit_evidence_repository import (
    PostgresJefitEvidenceRepository,
)
from pete_e.infrastructure.postgres_dal import PostgresDal
from tests.infrastructure.test_jefit_verification import (
    DAY,
    approval,
    data,
    harness,
    save,
)
from tests.integration import test_jefit_connection_integration as identity
from tests.integration.test_profile_commands_integration import target
from tests.integration.test_workout_switch import stage

runtime = identity.runtime
pytestmark = pytest.mark.integration


def test_saved_web_mobile_then_absent(runtime):
    zone = "Europe/London"
    binding = identity.service(runtime).bind_jefit(
        principal=identity.ADMIN,
        profile_id=runtime.a,
        timezone_name=zone,
        account_id="701",
        pat="first",
    )
    stage(runtime)
    window = HistoryWindow(runtime.a, zone, DAY - timedelta(days=1), DAY)
    history = ProfileWorkoutReader(
        PostgresDal(runtime.pool), UserProfile(runtime.a, "a", "A"), window.start, DAY
    )
    repo = PostgresJefitEvidenceRepository(runtime.repository, runtime.credentials)
    h = harness(data(), data(), data(save()), data(save(1)), data(save(2)), data())
    captures = []
    for i, volume in enumerate([None, None, "250", "282.5", "342.5", None]):
        command = target(
            runtime,
            profile=runtime.a,
            operation="jefit_evidence_offline",
            parameters={"start": window.start.isoformat(), "end": DAY.isoformat()},
        )
        with target_scope(command):
            receipt = repo.ingest(binding, h.reader)
            captures.append((command, receipt))
            assert not receipt.completed and not history.completed().evidence
            proof = approval(binding, window, receipt.revision)
            assert not repo.review(binding, window).evidence
            with pytest.raises(ConnectionUnavailable):
                repo.review(binding, replace(window, profile_id=runtime.b), proof)
            reviewed = repo.review(binding, window, proof)
            report = history.reviewed_capture(repo, binding, proof).report()
            if volume is None:
                assert receipt.coverage == "empty"
                assert report["workout_count"] is report["volume_kg_reps"] is None
                if i == 5:
                    assert "missing_session" in receipt.omissions
                continue
            assert report["workout_count"] == 1 and report["set_count"] == 2
            assert abs(Decimal(report["volume_kg_reps"]) - Decimal(volume)) < Decimal(
                "0.001"
            )
            assert report["source"] == "jefit" and report["freshness"] == "verified"
            assert (
                report["cutoff"] == DAY.isoformat() and report["coverage"] == "complete"
            )
            assert all(
                s.set_type == "warm-up" for s in reviewed.evidence.completed[0].sets
            )
            assert report["duration_seconds"] is None
            if i > 2:
                assert "revision_uncertain" in receipt.omissions
                assert not repo.review(
                    binding, window, replace(proof, capture=captures[-2][1].revision)
                ).evidence
    for command, receipt in captures:
        with target_scope(command):
            assert repo.ingest(binding, h.reader) == receipt
            assert not repo.review(
                binding, window, approval(binding, window, receipt.revision)
            ).evidence
    assert len(h.calls) == 6
    with runtime.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jefit_imports").fetchone() == (6,)
        rows = conn.execute("""SELECT facts FROM jefit_sessions JOIN jefit_imports USING(target_id)
                               ORDER BY revision""").fetchall()
        assert len(rows) == 3
        trees = [row for (row,) in rows]
        assert [r["edit_time"] - trees[0]["edit_time"] for r in trees] == [0, 148, 291]
        assert [str(r["total_weight"]) for r in trees] == ["249.9996", "622", "342.499"]
        assert [r["logs"][0]["record"] for r in trees] == ["36.83", "83.59", "37.92"]
        sets = [r["logs"][0]["log_sets"] for r in trees]
        assert [[s["local_id"] for s in pair] for pair in sets] == [
            [500, 501],
            [600, 601],
            [600, 601],
        ]
        assert [[s["reps"] for s in pair] for pair in sets] == [[4, 4], [4, 5], [6, 5]]
        assert sets[1][0]["weight"] != sets[2][0]["weight"]
