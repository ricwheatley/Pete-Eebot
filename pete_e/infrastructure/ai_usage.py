"""Short transactions only. Every worker shares the same UTC budget."""

from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from pete_e.domain.ai import Policy, Reply, Route, UseCase


_BUDGET = """
    SELECT coalesce(%(at)s::timestamptz,statement_timestamp()) AS as_of,
      coalesce(sum(coalesce(estimated_nusd,held_nusd)) FILTER
        (WHERE started_at >= date_trunc('day',coalesce(%(at)s::timestamptz,statement_timestamp()),'UTC')),0) AS day,
      coalesce(sum(coalesce(estimated_nusd,held_nusd)),0) AS month,
      coalesce(sum(held_nusd) FILTER
        (WHERE started_at >= date_trunc('day',coalesce(%(at)s::timestamptz,statement_timestamp()),'UTC')),0) AS day_held,
      coalesce(sum(held_nusd),0) AS month_held
    FROM ai_usage WHERE started_at >= date_trunc('month',coalesce(%(at)s::timestamptz,statement_timestamp()),'UTC')
"""


class UsageLedger:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def reserve(
        self, request_id: UUID, profile_id: int, use_case: UseCase, policy: Policy
    ) -> bool:
        if not policy.enabled or profile_id not in policy.profiles:
            raise PermissionError
        route = policy.routes[use_case]
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SET LOCAL lock_timeout = '3s'")
            conn.execute("SELECT pg_advisory_xact_lock(804152, 1)")
            if not conn.execute(
                "SELECT 1 FROM user_profiles WHERE id=%s AND is_active FOR SHARE",
                (profile_id,),
            ).fetchone():
                raise PermissionError
            # Take the timestamp after acquiring the lock, in the same snapshot as the sums.
            with conn.cursor(row_factory=dict_row) as cur:
                budget = cur.execute(_BUDGET, {"at": None}).fetchone()
            allowed = (
                budget["day"] + route.reservation <= policy.daily_nusd
                and budget["month"] + route.reservation <= policy.monthly_nusd
            )
            conn.execute(
                """
                INSERT INTO ai_usage
                (request_id,profile_id,started_at,model,use_case,pricing_version,outcome,held_nusd)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """,
                (
                    request_id,
                    profile_id,
                    budget["as_of"],
                    route.model,
                    use_case.value,
                    route.pricing_version,
                    "pending" if allowed else "limited",
                    route.reservation if allowed else 0,
                ),
            )
            return allowed

    def finish(
        self, request_id: UUID, reply: Reply, latency_ms: int, route: Route
    ) -> None:
        usage = reply.usage
        # Unknown billing stays reserved, including crashes and malformed usage.
        cost = (
            route.estimate(usage)
            if usage
            else (0 if reply.outcome in ("rate_limited", "rejected") else None)
        )
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(804152, 1)")
            result = conn.execute(
                """
                UPDATE ai_usage SET outcome=%s, attempts=%s, latency_ms=%s,
                    input_tokens=%s,cached_tokens=%s,cache_write_tokens=%s,output_tokens=%s,
                    reasoning_tokens=%s,estimated_nusd=%s,
                    held_nusd=CASE WHEN %s THEN 0 ELSE held_nusd END
                WHERE request_id=%s AND outcome='pending'
            """,
                (
                    reply.outcome,
                    reply.attempts,
                    latency_ms,
                    usage and usage.input_tokens,
                    usage and usage.cached_tokens,
                    usage and usage.cache_write_tokens,
                    usage and usage.output_tokens,
                    usage and usage.reasoning_tokens,
                    cost,
                    cost is not None,
                    request_id,
                ),
            )
            if result.rowcount != 1:
                raise RuntimeError("No pending reservation")

    def summary(self, profile_id: int) -> list[dict]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            return self._summary(cur, profile_id)

    @staticmethod
    def _summary(cur, profile_id):
        cur.execute(
            """
                SELECT period, model, use_case, pricing_version, outcome, count(*) AS requests,
                  sum(input_tokens) AS input_tokens, sum(cached_tokens) AS cached_tokens,
                  sum(cache_write_tokens) AS cache_write_tokens, sum(output_tokens) AS output_tokens,
                  sum(reasoning_tokens) AS reasoning_tokens, sum(estimated_nusd) AS estimated_nusd,
                  sum(held_nusd) AS held_nusd, round(avg(latency_ms)) AS mean_latency_ms
                FROM ai_usage CROSS JOIN (VALUES ('day'),('month')) AS periods(period)
                WHERE profile_id=%s AND started_at >= date_trunc(period,transaction_timestamp(),'UTC')
                GROUP BY period,model,use_case,pricing_version,outcome
                ORDER BY period, model, use_case, pricing_version, outcome
            """,
            (profile_id,),
        )
        return cur.fetchall()

    def snapshot(self, profile_id: int, *, shared: bool = False) -> dict:
        """Bounded read for one authorised profile. Only owners see budget totals."""
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(
            row_factory=dict_row
        ) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '3s'")
            cur.execute(
                "SELECT transaction_timestamp() AS as_of FROM user_profiles WHERE id=%s AND is_active",
                (profile_id,),
            )
            active = cur.fetchone()
            if not active:
                raise PermissionError
            budget = None
            if shared:
                cur.execute(_BUDGET, {"at": active["as_of"]})
                budget = cur.fetchone()
            summary = self._summary(cur, profile_id)
            cur.execute(
                """
                SELECT (started_at AT TIME ZONE 'UTC')::date AS day,
                       count(*) AS requests, sum(estimated_nusd) AS estimated_nusd,
                       sum(held_nusd) AS held_nusd
                FROM ai_usage
                WHERE profile_id=%s AND started_at >=
                    date_trunc('day',transaction_timestamp(),'UTC') - interval '144 hours'
                GROUP BY day ORDER BY day
            """,
                (profile_id,),
            )
            days = cur.fetchall()
            # A current hold can predate the latest 20 requests.
            cur.execute(
                """
                SELECT request_id, started_at, use_case, outcome, held_nusd, latency_ms
                FROM ai_usage WHERE profile_id=%s AND held_nusd > 0
                  AND started_at >= date_trunc('month', transaction_timestamp(), 'UTC')
                ORDER BY started_at DESC, request_id DESC LIMIT 10
                """,
                (profile_id,),
            )
            holds = cur.fetchall()
            cur.execute(
                """
                SELECT request_id, started_at, model, use_case, pricing_version,
                       outcome, attempts, latency_ms, input_tokens, cached_tokens,
                       cache_write_tokens, output_tokens, reasoning_tokens,
                       estimated_nusd, held_nusd
                FROM ai_usage WHERE profile_id=%s
                ORDER BY started_at DESC, request_id DESC LIMIT 20
            """,
                (profile_id,),
            )
            return dict(
                as_of=active["as_of"],
                summary=summary,
                days=days,
                holds=holds,
                recent=cur.fetchall(),
                budget=budget,
            )
