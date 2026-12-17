"""Short transactions only. Every worker shares the same UTC budget."""

from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from pete_e.domain.ai import Policy, Reply, Route, UseCase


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
            now, day, month = conn.execute("""
                SELECT statement_timestamp(),
                  coalesce(sum(coalesce(estimated_nusd,held_nusd)) FILTER
                    (WHERE started_at >= date_trunc('day',statement_timestamp(),'UTC')),0),
                  coalesce(sum(coalesce(estimated_nusd,held_nusd)),0)
                FROM ai_usage WHERE started_at >= date_trunc('month',statement_timestamp(),'UTC')
            """).fetchone()
            allowed = (
                day + route.reservation <= policy.daily_nusd
                and month + route.reservation <= policy.monthly_nusd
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
                    now,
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
            cur.execute(
                """
                SELECT period, model, use_case, pricing_version, outcome, count(*) AS requests,
                  sum(input_tokens) AS input_tokens, sum(cached_tokens) AS cached_tokens,
                  sum(cache_write_tokens) AS cache_write_tokens, sum(output_tokens) AS output_tokens,
                  sum(reasoning_tokens) AS reasoning_tokens, sum(estimated_nusd) AS estimated_nusd,
                  sum(held_nusd) AS held_nusd, round(avg(latency_ms)) AS mean_latency_ms
                FROM ai_usage CROSS JOIN (VALUES ('day'),('month')) AS periods(period)
                WHERE profile_id=%s AND started_at >= date_trunc(period,statement_timestamp(),'UTC')
                GROUP BY period,model,use_case,pricing_version,outcome
                ORDER BY period, model, use_case, pricing_version, outcome
            """,
                (profile_id,),
            )
            return cur.fetchall()
