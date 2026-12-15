"""Append-only trial metadata. Each write commits independently of the source lease."""

import re


def delay_seconds(header):
    if isinstance(header, str) and re.fullmatch("[0-9]{1,9}", header):
        return int(header)
    return None  # Unknown deadline blocks indefinitely.


class TrialLedger:
    def __init__(self, pool):
        self.pool = pool

    def prior(self, target):
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT outcome FROM jefit_trial_receipts WHERE target_id=%s",
                (target.id,),
            ).fetchone()
            if row:
                return row[0]
            if conn.execute(
                "SELECT 1 FROM jefit_trial_attempts WHERE target_id=%s", (target.id,)
            ).fetchone():
                # Interrupted even between successful sends. Never resume this UUID.
                return self._receipt(conn, target, "uncertain")
        return None

    @staticmethod
    def _receipt(conn, target, outcome):
        conn.execute(
            "INSERT INTO jefit_trial_receipts(target_id,outcome) VALUES (%s,%s)",
            (target.id, outcome),
        )
        return outcome

    def stop(self, target, outcome):
        with self.pool.connection() as conn:
            return self._receipt(conn, target, outcome)

    @staticmethod
    def request_delay(conn, connection_id, limit):
        """Seconds to an open rolling window, or None for a hard block.

        Advisory outside reserve(). The locked reservation always rechecks.
        """
        # A 429 can commit before the import transaction fails. Even a
        # settled slot then needs reconciliation, across all generations.
        # Trial reads intentionally never have a workout import.
        blocked, recent, prior_limit, wait = conn.execute(
            """SELECT bool_or(r.target_id IS NULL OR r.blocked_until > clock_timestamp()
                          OR (t.operation='jefit_capture' AND NOT (t.parameters ? 'routine') AND i.target_id IS NULL)),
                      count(*) FILTER (WHERE r.finished_at >= statement_timestamp() - interval '60 seconds'),
                      min((t.parameters->>'per_minute')::integer)
                          FILTER (WHERE r.finished_at >= statement_timestamp() - interval '60 seconds'),
               EXTRACT(EPOCH FROM max(r.finished_at) + interval '60 seconds' - statement_timestamp())
               FROM jefit_trial_attempts a LEFT JOIN jefit_trial_results r USING(target_id, ordinal)
               JOIN profile_command_targets t ON t.id=a.target_id
               LEFT JOIN jefit_imports i ON i.target_id=a.target_id
               WHERE a.connection_id=%s""",
            (connection_id,),
        ).fetchone()
        if blocked:
            return None
        if recent >= min(limit, prior_limit or limit):
            return max(0.0, float(wait)) + 0.1
        return 0

    def reserve(self, target, binding, ordinal):
        # One lifetime connection per account, across all tokens. The source
        # lock also serializes command execution. Never hold this extra
        # transaction open over I/O or reuse the caller's transaction.
        with self.pool.connection() as conn:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 4606))",
                (binding.account_id,),
            )
            if target.operation == "jefit_capture":
                allowed = conn.execute(
                    """SELECT EXISTS (SELECT FROM jefit_continuous WHERE grant_id=l.grant_id) OR l.request_cap > (
                    SELECT count(*) FROM jefit_trial_attempts a
                    JOIN profile_command_targets t ON t.id=a.target_id
                    WHERE a.connection_id=%s AND t.operation='jefit_capture'
                    AND t.parameters->>'grant'=l.grant_id::text)
                    FROM jefit_read_limits l WHERE l.grant_id=%s""",
                    (binding.id, target.parameters["grant"]),
                ).fetchone()
                if not allowed or not allowed[0]:
                    return False
            limit = target.parameters["per_minute"]
            if self.request_delay(conn, binding.id, limit) != 0:
                return False
            conn.execute(
                """INSERT INTO jefit_trial_attempts(target_id,ordinal,connection_id)
                   VALUES (%s,%s,%s)""",
                (target.id, ordinal, binding.id),
            )
            return True

    def finish(self, target, ordinal, outcome, delay=0):
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO jefit_trial_results(target_id,ordinal,blocked_until)
                   VALUES (%s,%s,COALESCE(clock_timestamp() + %s::integer * interval '1 second',
                                          'infinity'::timestamptz))""",
                (target.id, ordinal, delay),
            )
            if outcome:
                return self._receipt(conn, target, outcome)
