"""Isolated trial command. Only the explicit operator console supplies live ports."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import time
from uuid import UUID

from pete_e.domain.command_target import current_target
from pete_e.domain.jefit_import import bounds
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.jefit_connection import _sessions_request
from pete_e.infrastructure.jefit_reader import SessionsReader, _validate
from pete_e.infrastructure.jefit_trial_ledger import TrialLedger, delay_seconds

OPERATION = "jefit_trial_read"


@dataclass(frozen=True, repr=False)
class TrialGrant:
    """Expected terms, never self-authorizing. The verifier must reload the grant."""

    request_id: UUID
    connection_id: UUID
    profile_id: int
    zone: str
    first: date
    expires: datetime
    per_minute: int
    credential_version: UUID

    def parameters(self):
        if (
            not isinstance(self.request_id, UUID)
            or not isinstance(self.connection_id, UUID)
            or not isinstance(self.credential_version, UUID)
            or type(self.profile_id) is not int
            or self.profile_id <= 0
            or type(self.per_minute) is not int
            or not 1 <= self.per_minute <= 2**31 - 1
            or self.expires.utcoffset() is None
            or type(self.first) is not date
        ):
            raise ValueError("Invalid trial limits")
        last = self.first + timedelta(days=1)
        for start, end in self.windows():
            lower, upper = bounds(start, end, self.zone)
            if lower < 0 or upper <= lower:
                raise ValueError("Unsupported source dates")
        return dict(
            version=1,
            connection=str(self.connection_id),
            zone=self.zone,
            start=self.first.isoformat(),
            end=last.isoformat(),
            expires=self.expires.astimezone(timezone.utc).isoformat(),
            credential_version=str(self.credential_version),
            per_minute=self.per_minute,
            cap=3,
        )

    def windows(self):
        last = self.first + timedelta(days=1)
        return ((self.first, self.first), (last, last), (self.first, last))


@dataclass(frozen=True, repr=False)
class TrialApproval:
    """Fresh independent decision for one reserved source and one request UUID."""

    terms: TrialGrant
    actor_id: str
    confirmed_account: str
    operator_authorized: bool
    elite: bool
    trial_only: bool
    revoked: bool

    def permits(self, target, binding, grant):
        return (
            self.terms == grant
            and self.actor_id == target.actor["actor_id"]
            and self.confirmed_account == binding.account_id
            and self.operator_authorized is True
            and self.elite is True
            and self.trial_only is True
            and self.revoked is False
        )


def validated_rows(response, account, lower, upper):
    if response.headers.get("Age", "0") != "0":
        raise ValueError
    rows, _ = SessionsReader.parse(response, 1, None, 0)
    if not rows or _validate(rows, account, set(), set(), lower, upper):
        raise ValueError
    if any(
        row.get("unit_system") != "metric"
        or any(
            log.get("unit_system") != "metric"
            or log["record_type"] not in {"weight_and_reps", "reps"}
            or len({item["index"] for item in log["log_sets"]}) != len(log["log_sets"])
            or any(type(item.get("reps")) is not int for item in log["log_sets"])
            for log in row["logs"]
        )
        for row in rows
    ):
        raise ValueError
    return {(row["id"], row["local_id"]): row for row in rows}


class TrialCommand:
    """All three reads need independent controls. No default transport."""

    def __init__(
        self, registry, trial_credentials, *, verify, attest, compare, transport
    ):
        self.registry = registry
        self.commands = CommandTargetRepository(registry.pool)
        self.ledger = TrialLedger(registry.pool)
        self.credentials = trial_credentials
        self.verify = verify
        self.attest = attest
        self.compare = compare
        self.transport = transport

    def run(self, principal, grant):
        if current_target() is not None:
            raise ConnectionUnavailable("Nested trial execution is forbidden")
        deadline = time.monotonic() + 60
        target = self.commands.prepare(
            principal=principal,
            operation=OPERATION,
            profile_id=grant.profile_id,
            target_id=grant.request_id,
            expected_zone=grant.zone,
            parameters=grant.parameters(),
        )
        with self.commands.execution(target.id) as (retained, profile):
            if (
                retained != target
                or target.timezone_name != grant.zone
                or profile["timezone"] != grant.zone
                or "workout_phase" in target.actor
                or grant.windows()[-1][1] >= target.local_date
            ):
                raise ConnectionUnavailable("Invalid trial calendar or phase")
            binding = self.registry.select(
                "jefit", profile_id=grant.profile_id, connection_id=grant.connection_id
            )
            with self.registry.lease(binding, require_connected=False) as conn:
                active = conn.execute(
                    "SELECT connected FROM provider_connections WHERE id=%s",
                    (binding.id,),
                ).fetchone()[0]
                if active or binding.timezone_name != grant.zone:
                    raise ConnectionUnavailable("Inactive trial reservation required")
                prior = self.ledger.prior(target)
                if prior:
                    return prior
                return self._capture(target, binding, grant, deadline)

    def _request(self, target, binding, grant, lower, upper, deadline):
        # Both independent ports must revalidate the exact protected credential
        # generation. A successful HTTP response is never scope evidence.
        approval = self.verify(grant.request_id)
        if not isinstance(approval, TrialApproval) or not approval.permits(
            target, binding, grant
        ):
            raise ValueError
        request = _sessions_request(
            binding,
            self.credentials.read(binding),
            lambda pat: self.attest(pat, grant.credential_version),
            {"startDate": int(lower), "endDate": int(upper)},
        )
        if datetime.now(timezone.utc) >= grant.expires or time.monotonic() >= deadline:
            raise TimeoutError
        return request

    def _capture(self, target, binding, grant, deadline):
        singles = {}
        for ordinal, (start, end) in enumerate(grant.windows(), 1):
            lower, upper = bounds(start, end, grant.zone)
            try:
                self._request(target, binding, grant, lower, upper, deadline)
            except TimeoutError:
                return self.ledger.stop(target, "expired")
            except Exception:
                return self.ledger.stop(target, "denied")
            if not self.ledger.reserve(target, binding, ordinal):
                return self.ledger.stop(target, "limit")
            try:
                request = self._request(target, binding, grant, lower, upper, deadline)
            except Exception:
                return self.ledger.finish(target, ordinal, "denied")
            try:
                remaining = (grant.expires - datetime.now(timezone.utc)).total_seconds()
                send_deadline = min(deadline, time.monotonic() + min(20, remaining))
                if time.monotonic() >= send_deadline:
                    return self.ledger.finish(target, ordinal, "expired")
                response = self.transport(
                    request, allow_redirects=False, deadline=send_deadline
                )
                status = response.status_code
                if type(status) is not int:
                    raise ValueError
            except Exception:
                # A lost response might have been a throttle. Leave the slot open.
                return self.ledger.stop(target, "uncertain")
            if status == 429:
                delay = delay_seconds(response.headers.get("Retry-After"))
                return self.ledger.finish(target, ordinal, "throttled", delay)
            if time.monotonic() >= send_deadline:
                return self.ledger.finish(target, ordinal, "expired")
            if status != 200:
                return self.ledger.finish(
                    target, ordinal, "access" if status in (401, 403) else "unexpected"
                )
            try:
                rows = validated_rows(response, binding.account_id, lower, upper)
                if self.compare(target, ordinal, rows) is not True:
                    outcome = "disagreed"
                elif ordinal == 3:
                    outcome = "agreed" if rows == singles else "disagreed"
                elif any(
                    {key[i] for key in singles} & {key[i] for key in rows}
                    for i in (0, 1)
                ):
                    outcome = "disagreed"
                else:
                    singles.update(rows)
                    outcome = None
                self._request(target, binding, grant, lower, upper, deadline)
            except Exception:
                outcome = "unexpected"
            result = self.ledger.finish(target, ordinal, outcome)
            if result:
                return result
