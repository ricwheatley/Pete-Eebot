"""Profile-scoped Health Auto Export deliveries. No raw payloads or bearer values at rest."""

from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
import secrets
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg.rows import dict_row

from pete_e.domain.apple_delivery import FEEDS, WORKOUT_SILENCE, workout_state
from pete_e.infrastructure.apple_parser import AppleHealthParser
from pete_e.infrastructure.apple_writer import AppleHealthWriter


class Rejected(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def fingerprint(token):
    return sha256(token.encode()).hexdigest()


def authorized(pool, key):
    with pool.connection() as conn:
        return bool(
            conn.execute(
                """SELECT 1 FROM apple_push_feeds f
            JOIN user_profiles p ON p.id=f.profile_id AND p.is_active
            WHERE token_hash=%s""",
                (key,),
            ).fetchone()
        )


def manage(pool, profile_id, action, feed):
    with pool.connection() as conn, conn.transaction():
        if not conn.execute(
            "SELECT 1 FROM user_profiles WHERE id=%s AND is_active FOR UPDATE",
            (profile_id,),
        ).fetchone():
            raise Rejected(404, "Active profile required.")
        if action in ("issue", "revoke") and feed in FEEDS:
            token = "hae_" + secrets.token_urlsafe(32) if action == "issue" else None
            conn.execute(
                """INSERT INTO apple_push_feeds(profile_id,feed,token_hash) VALUES (%s,%s,%s)
                ON CONFLICT(profile_id,feed) DO UPDATE SET token_hash=excluded.token_hash,
                issued_at=clock_timestamp(),error=NULL,alerted_at=NULL""",
                (profile_id, feed, fingerprint(token) if token else None),
            )
            return token
        if action not in ("direct", "dropbox") or feed:
            raise Rejected(400, "Unknown Apple Health action.")
        if action == "direct":
            rows = overview(conn, profile_id)
            if len(rows) != 2 or any(r["state"] != "current" for r in rows):
                raise Rejected(409, "Verify both direct feeds first.")
        conn.execute(
            """INSERT INTO apple_push_mode VALUES (%s,%s)
            ON CONFLICT(profile_id) DO UPDATE SET direct=excluded.direct""",
            (profile_id, action == "direct"),
        )


def receipt_overview(conn, profile_id=None):
    """Keep receipt freshness strict for coaching, independent of alert policy."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
          SELECT p.id,p.slug,p.timezone,k.feed,coalesce(m.direct,false) AS direct,
            f.accepted_at,f.attempted_at,f.latest_day,f.records,f.skipped,f.error,f.alerted_at,
            f.token_hash IS NOT NULL AS enabled,
            f.accepted_at >= f.issued_at AS verified,
            now()-greatest(f.issued_at,f.accepted_at) AS silence,
            CASE WHEN f.token_hash IS NULL THEN 'disabled'
              WHEN f.error IS NOT NULL THEN 'failed'
              WHEN coalesce(f.accepted_at,f.issued_at)<f.issued_at OR f.accepted_at IS NULL THEN
                CASE WHEN f.issued_at <= now()-interval '24 hours' THEN 'no delivery' ELSE 'waiting' END
              WHEN f.accepted_at <= now()-interval '24 hours' THEN 'no delivery'
              WHEN f.skipped>0 THEN 'partial'
              WHEN k.feed='metrics' AND (f.latest_day IS NULL OR f.latest_day<(now() AT TIME ZONE p.timezone)::date-2) THEN 'stale data'
              ELSE 'current' END AS state
          FROM user_profiles p CROSS JOIN (VALUES ('metrics'),('workouts')) k(feed)
          LEFT JOIN apple_push_feeds f ON f.profile_id=p.id AND f.feed=k.feed
          LEFT JOIN apple_push_mode m ON m.profile_id=p.id
          WHERE p.is_active AND (%s::bigint IS NULL OR p.id=%s)
          ORDER BY p.is_default DESC,p.id,k.feed
        """,
            (profile_id, profile_id),
        ).fetchall()


def overview(conn, profile_id=None):
    rows = receipt_overview(conn, profile_id)
    for row in rows:
        if row["feed"] == "workouts":
            row["state"] = workout_state(
                row["state"], row["silence"], row["verified"], row["skipped"]
            )
    return rows


def health_sources(pool):
    """Report all direct feeds and retain only the existing legacy Dropbox check."""
    with pool.connection() as conn:
        rows = overview(conn)
        legacy = conn.execute(
            """SELECT profile_id FROM provider_connections
               WHERE provider='dropbox' AND legacy_default"""
        ).fetchone()
    direct = [row for row in rows if row["direct"]]
    fallback = {row["id"] for row in rows if not row["direct"]}
    return direct, legacy[0] if legacy and legacy[0] in fallback else None


def direct_status(pool, profile_id):
    with pool.connection() as conn:
        if not conn.execute(
            "SELECT 1 FROM apple_push_mode WHERE profile_id=%s AND direct",
            (profile_id,),
        ).fetchone():
            return None
        return {FEEDS[r["feed"]]: r["state"] for r in overview(conn, profile_id)}


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _parse(raw, feed, zone):
    root = json.loads(raw, object_pairs_hook=_unique)
    data = root["data"]
    items = data[feed]
    other = "workouts" if feed == "metrics" else "metrics"
    if (
        not isinstance(items, list)
        or data.get(other, []) != []
        or any(not isinstance(item, dict) for item in items)
    ):
        raise ValueError
    if feed == "metrics" and any(
        not isinstance(item.get("data"), list) or not item.get("name") for item in items
    ):
        raise ValueError
    digest = sha256(
        json.dumps(
            items, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    parsed = AppleHealthParser().parse(root)
    headers = parsed["workout_headers"]
    if len(headers) != (len(items) if feed == "workouts" else 0):
        raise ValueError
    if len({UUID(str(w.workout_id)) for w in headers}) != len(headers) or any(
        w.end_time < w.start_time for w in headers
    ):
        raise ValueError
    points = (
        parsed["daily_metric_points"]
        + parsed["hr_summaries"]
        + parsed["sleep_summaries"]
    )
    if feed == "metrics" and not points:
        raise ValueError
    days = [p.date.astimezone(zone).date() for p in points] + [
        w.start_time.astimezone(zone).date() for w in headers
    ]
    if days and max(days) > datetime.now(zone).date() + timedelta(days=1):
        raise ValueError
    for group in parsed.values():
        if isinstance(group, list):
            for row in group:
                for value in vars(row).values():
                    if isinstance(value, float) and not math.isfinite(value):
                        raise ValueError
    return digest, parsed, len(days), max(days, default=None)


def failed(pool, key, message):
    with pool.connection() as conn, conn.transaction():
        conn.execute(
            """UPDATE apple_push_feeds SET attempted_at=clock_timestamp(),error=%s,
                     alerted_at=CASE WHEN feed='workouts' AND error IS NULL THEN NULL ELSE alerted_at END
                     WHERE token_hash=%s""",
            (message, key),
        )


def ingest(pool, key, raw):
    try:
        with pool.connection() as conn, conn.transaction():
            conn.execute("SET LOCAL lock_timeout='5s'")
            conn.execute("SET LOCAL statement_timeout='35s'")
            row = conn.execute(
                """SELECT f.profile_id,f.feed,p.timezone FROM apple_push_feeds f
                JOIN user_profiles p ON p.id=f.profile_id AND p.is_active
                WHERE token_hash=%s FOR UPDATE OF f FOR SHARE OF p""",
                (key,),
            ).fetchone()
            if not row:
                raise Rejected(401, "Invalid upload token.")
            profile, feed, zone = row
            try:
                digest, parsed, count, latest = _parse(raw, feed, ZoneInfo(zone))
            except (
                ValueError,
                TypeError,
                KeyError,
                OverflowError,
                AttributeError,
                RecursionError,
                IndexError,
            ):
                raise Rejected(
                    422, "Check the JSON v2 export and selected feed."
                ) from None
            new = conn.execute(
                """INSERT INTO apple_push_receipts(profile_id,feed,digest)
                VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING 1""",
                (profile, feed, digest),
            ).fetchone()
            if new and count:
                writer = AppleHealthWriter(conn, profile_id=profile, strict_owner=True)
                writer.upsert_all(parsed)
            skipped = parsed["skipped_row_count"]
            conn.execute(
                """UPDATE apple_push_feeds SET attempted_at=clock_timestamp(),
                accepted_at=clock_timestamp(),latest_day=greatest(latest_day,%s), records=%s,
                skipped=%s,error=NULL,alerted_at=CASE WHEN %s=0 AND
                (feed='workouts' OR %s::date >= (now() AT TIME ZONE %s)::date-2)
                THEN NULL ELSE alerted_at END WHERE token_hash=%s""",
                (latest, count, skipped, skipped, latest, zone, key),
            )
            return {
                "feed": feed,
                "duplicate": not bool(new),
                "records": count,
                "skipped": skipped,
            }
    except Rejected as error:
        if error.status != 401:
            failed(pool, key, str(error))
        raise
    except Exception:
        failed(pool, key, "Write failed. Check ownership and database availability.")
        raise Rejected(503, "Could not save the export.") from None


def monitor(pool):
    from pete_e.application.alerts import AlertEvent, emit_alert

    with pool.connection() as conn:
        rows = overview(conn)
    quiet_profiles = {
        row["id"]
        for row in rows
        if row["feed"] == "workouts"
        and row["enabled"]
        and row["silence"] >= timedelta(hours=24)
        and row["state"] in WORKOUT_SILENCE
    }
    for row in rows:
        state = row["state"]
        if (
            state == "current"
            or (row["feed"] == "workouts" and state in WORKOUT_SILENCE)
            or (state == "disabled" and not row["direct"])
            or (state == "waiting" and not row["direct"])
        ):
            continue
        with pool.connection() as conn, conn.transaction():
            if not conn.execute(
                """UPDATE apple_push_feeds SET alerted_at=now()
                WHERE profile_id=%s AND feed=%s AND (alerted_at IS NULL OR alerted_at<now()-interval '12 hours')
                AND attempted_at IS NOT DISTINCT FROM %s RETURNING 1""",
                (row["id"], row["feed"], row["attempted_at"]),
            ).fetchone():
                continue
            label = "Metrics" if row["feed"] == "metrics" else "Workouts"
            if state == "no delivery" and row["id"] in quiet_profiles:
                label = "Metrics and Workouts"
            emit_alert(
                AlertEvent(
                    "apple_push",
                    "P2",
                    f"Apple Health {label} · {state}",
                    "Check delivery in Console → Maintenance → Apple Health.",
                    f"apple-push-{row['id']}-{row['feed']}-{state}",
                )
            )


if __name__ == "__main__":
    from pete_e.infrastructure.postgres_dal import get_pool

    monitor(get_pool())
