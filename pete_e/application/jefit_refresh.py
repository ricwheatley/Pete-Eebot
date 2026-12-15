"""Run provider reads once per console command, outside multi-source retries."""

import json
import subprocess
import sys

from pete_e.application.sync import SyncResult


class JefitRefresh:
    def __init__(self):
        self.statuses = {}

    def prepare(self, target, claim):
        if not (target.actor.get("workout_phase") or "").startswith("jefit:"):
            if target.operation == "jefit_sync":
                self.statuses = {"JEFIT": "activation required"}
            return
        self.statuses = {"JEFIT": "refresh failed"}
        try:
            child = subprocess.run(
                [sys.executable, "-m", "pete_e.cli.jefit_manual"],
                input=json.dumps([target.id, claim.id, claim.ownership_token]).encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                # Three waits of up to 61s plus three bounded 20s requests.
                timeout=270,
            )
            sessions, routine, history = json.loads(child.stdout)
            if (
                sessions
                not in (
                    "partial",
                    "empty",
                    "activation required",
                    "unavailable",
                    "review required",
                    "rate limited",
                    "blocked or rate limited",
                )
                or routine
                not in (
                    "refreshed",
                    "unavailable",
                    "skipped",
                    "rate limited",
                    "blocked or rate limited",
                    "access denied",
                    "unexpected response",
                )
                or history
                not in (
                    "one interval read",
                    "review required",
                    "up to date or scheduled",
                    "deferred",
                    "blocked or rate limited",
                    "skipped",
                    "unavailable",
                )
            ):
                return
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            return
        self.statuses = {
            "JEFIT": {
                "partial": "refreshed (partial coverage)",
                "empty": "refreshed (no sessions)",
            }.get(sessions, sessions),
            "JEFIT routine": routine,
            "JEFIT history": history,
        }

    def merge(self, result):
        result.source_statuses.update(self.statuses)
        for name, state in self.statuses.items():
            if state in (
                "activation required",
                "refresh failed",
                "unavailable",
                "review required",
                "rate limited",
                "blocked or rate limited",
                "access denied",
                "unexpected response",
            ):
                result.success = False
                if name not in result.failed_sources:
                    result.failed_sources.append(name)
        return result

    def standalone(self):
        if not self.statuses:
            raise RuntimeError("JEFIT refresh did not run")
        return self.merge(SyncResult(True, 1, [], {}, "JEFIT", []))
