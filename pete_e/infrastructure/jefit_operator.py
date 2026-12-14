"""Single-use operator grant for the standalone Linux trial process."""

from collections import Counter
from datetime import datetime, timezone
import hmac
import os
import signal
import time

from pete_e.domain.command_target import current_target
from pete_e.domain.jefit_import import bounds
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.jefit_https import _exchange, _validate_request
from pete_e.infrastructure.jefit_trial import OPERATION, TrialApproval


class OperatorSession:
    """One interactive process owns the approved PAT. No persisted bearer."""

    def __init__(self, pool, approval: TrialApproval, pat, controls, revoked):
        self.pool = pool
        self.approval = approval
        self._pat = pat
        self.controls = controls
        self.revoked = revoked
        self.sent = 0

    def close(self):
        self._pat = None

    def verify(self, key):
        if (
            self._pat
            and key == self.approval.terms.request_id
            and self.approval.terms.expires > datetime.now(timezone.utc)
            and not self.revoked()
        ):
            return self.approval
        return None

    def read(self, binding):
        grant = self.approval.terms
        if (
            not self.verify(grant.request_id)
            or binding.id != grant.connection_id
            or binding.account_id != self.approval.confirmed_account
            or binding.connected
        ):
            raise ConnectionUnavailable("Invalid trial envelope")
        return {"pat": self._pat}

    def attest(self, pat, version):
        grant = self.approval.terms
        if (
            self.verify(grant.request_id)
            and version == grant.credential_version
            and hmac.compare_digest(pat, self._pat)
        ):
            return self.approval.confirmed_account, "read-only"
        return None

    def compare(self, target, ordinal, rows):
        # Controls come from the operator before any provider request.
        # Compare each day's multiset of (logs, sets) per saved workout.
        grant = self.approval.terms
        if target.id != str(grant.request_id) or ordinal != self.sent:
            return False
        for index, window in enumerate(grant.windows()[:2], 1):
            if ordinal not in (index, 3):
                continue
            lo, hi = bounds(*window, grant.zone)
            found = Counter(
                (len(r["logs"]), sum(len(log["log_sets"]) for log in r["logs"]))
                for r in rows.values()
                if lo <= r["date"] < hi
            )
            if found != self.controls[index - 1]:
                return False
        return True

    def send(self, request, *, allow_redirects, deadline):
        target = current_target()
        grant = self.approval.terms
        if (
            not target
            or target.operation != OPERATION
            or target.id != str(grant.request_id)
            or target.parameters != grant.parameters()
            or target.profile_id != grant.profile_id
            or target.connections.get("jefit") != str(grant.connection_id)
            or target.actor.get("actor_id") != self.approval.actor_id
            or "workout_phase" in target.actor
            or self.sent >= 3
            or not self.verify(grant.request_id)
            or not self.approval.operator_authorized
            or self.approval.revoked
            or not self.approval.trial_only
            or not self.approval.elite
            or "SSLKEYLOGFILE" in os.environ
            or signal.getsignal(signal.SIGALRM) != signal.SIG_DFL
            or signal.getitimer(signal.ITIMER_REAL)[0] <= 0
        ):
            raise ConnectionUnavailable("Trial unavailable")
        path = _validate_request(request, allow_redirects)
        lower, upper = bounds(*grant.windows()[self.sent], grant.zone)
        if (
            path != f"/api/v2/user/sessions?startDate={int(lower)}&endDate={int(upper)}"
            or not hmac.compare_digest(
                request.headers["Authorization"], "Bearer " + self._pat
            )
        ):
            raise ConnectionUnavailable("Unapproved request")
        with self.pool.connection() as conn:
            pending = conn.execute(
                """SELECT 1 FROM jefit_trial_attempts a
                   LEFT JOIN jefit_trial_results r USING(target_id,ordinal)
                   LEFT JOIN jefit_trial_receipts t USING(target_id)
                   WHERE a.target_id=%s AND a.ordinal=%s AND a.connection_id=%s
                   AND r.target_id IS NULL AND t.target_id IS NULL""",
                (target.id, self.sent + 1, grant.connection_id),
            ).fetchone()
        if not pending or not self.verify(grant.request_id):
            raise ConnectionUnavailable("Missing trial reservation")
        self.sent += 1
        # Linux main thread only. Interrupt DNS, TLS, response headers and
        # slow streaming even when the socket continues to make progress.
        outer_deadline = time.monotonic() + signal.getitimer(signal.ITIMER_REAL)[0]
        try:
            remaining = min(
                20,
                min(deadline, outer_deadline) - time.monotonic(),
                (grant.expires - datetime.now(timezone.utc)).total_seconds(),
            )
            if remaining <= 0:
                raise TimeoutError
            signal.setitimer(signal.ITIMER_REAL, remaining)
            return _exchange(path, request.headers, deadline)
        finally:
            signal.setitimer(
                signal.ITIMER_REAL, max(0.000001, outer_deadline - time.monotonic())
            )
