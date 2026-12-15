"""Reviewed, bounded reports. No shell, user SQL, network calls or credential reads."""

from dataclasses import dataclass
from typing import Callable
from psycopg.rows import dict_row

from pete_e.infrastructure import backup_report


def _rows(query):
    from pete_e.infrastructure.postgres_dal import get_pool

    with get_pool().connection() as conn, conn.transaction(), conn.cursor(
        row_factory=dict_row
    ) as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL statement_timeout = '15s'")
        cur.execute("SET LOCAL lock_timeout = '2s'")
        return cur.execute(query).fetchall()


def jefit():
    rows = _rows("""
        SELECT p.slug, c.connected, p.timezone=c.timezone_name AS zone_ok,
          g.id IS NOT NULL AS authorized, dp.grant_id IS NOT NULL AS daily,
          d.grant_id IS NOT NULL AS activated, f.boundary AT TIME ZONE p.timezone AS boundary,
          rb.profile_id IS NOT NULL AS rolled_back, s.grant_id IS NOT NULL AS stopped,
          g.expires_at <= now() AS expired,
          g.version=(SELECT version FROM jefit_credentials WHERE connection_id=c.id
            ORDER BY sequence DESC LIMIT 1) AS current_version,
          EXISTS (SELECT FROM auth_users u JOIN auth_user_roles a ON a.user_id=u.id
            WHERE u.id::text=g.approved_by AND u.is_active AND a.role_name='owner') AS owner_active,
          EXISTS (SELECT FROM jefit_continuous WHERE grant_id=g.id) AS ongoing,
          (SELECT min(start_date) FROM jefit_daily_reads WHERE grant_id=g.id
              AND coverage IN ('empty','partial')) AS oldest,
          (SELECT coverage FROM jefit_daily_reads WHERE grant_id=g.id
              AND end_date<run_date-1 ORDER BY revision DESC LIMIT 1) AS backfill,
          (SELECT max(reserved_at) AT TIME ZONE p.timezone FROM jefit_trial_attempts
            WHERE connection_id=c.id) AS attempted,
          (SELECT max(observed_at) AT TIME ZONE p.timezone FROM jefit_daily_reads
            WHERE grant_id=g.id AND end_date=run_date-1 AND coverage IN ('empty','partial')) AS synced,
          r.synced_at AT TIME ZONE p.timezone AS routine,
          (SELECT max(date) FROM archived_strength_sets WHERE profile_id=p.id) AS archived
        FROM user_profiles p LEFT JOIN provider_connections c ON c.profile_id=p.id AND c.provider='jefit'
        LEFT JOIN LATERAL (SELECT * FROM jefit_read_grants WHERE connection_id=c.id
          ORDER BY approved_at DESC LIMIT 1) g ON true
        LEFT JOIN jefit_daily_policies dp ON dp.grant_id=g.id
        LEFT JOIN jefit_cutover_decisions d ON d.grant_id=g.id
        LEFT JOIN workout_source_fences f ON f.profile_id=p.id
        LEFT JOIN workout_source_rollbacks rb ON rb.profile_id=p.id
        LEFT JOIN jefit_read_stops s ON s.grant_id=g.id
        LEFT JOIN jefit_routines r ON r.grant_id=g.id
        WHERE p.is_active ORDER BY p.id LIMIT 21
    """)
    sections = []
    for row in rows[:20]:
        issues = []
        if row["connected"] is None:
            issues.append("No connection")
        else:
            if not row["connected"]:
                issues.append("Disconnected")
            if not row["zone_ok"]:
                issues.append("Timezone mismatch")
            if row["rolled_back"]:
                issues.append("Cutover rolled back")
            if not row["authorized"]:
                issues.append("No read grant")
            else:
                for key, label in (
                    ("current_version", "Credential version changed"),
                    ("owner_active", "Approving owner unavailable"),
                    ("daily", "Grant does not allow daily reads"),
                    ("activated", "Daily activation missing"),
                    ("boundary", "History boundary missing"),
                ):
                    if not row[key]:
                        issues.append(label)
                if row["expired"]:
                    issues.append("Expired grant")
                if row["stopped"]:
                    issues.append("Grant stopped")
        lines = [row["slug"]]
        if row["activated"] and row["daily"]:
            lines.append("Daily activation recorded")
            if row["ongoing"]:
                lines.append("Continuous reads enabled")
                lines.append(
                    f"Earliest successful read starts · {row['oldest'] or 'unavailable'}"
                )
                lines.append(f"Last historical read · {row['backfill'] or 'none'}")
        lines.extend(issues)
        for key, label in (
            ("boundary", "First JEFIT day"),
            ("archived", "Last retained workout"),
            ("attempted", "Last request reservation"),
            ("synced", "Daily sync"),
            ("routine", "Routine import"),
        ):
            lines.append(f"{label} · {row[key] or 'unavailable'}")
        sections.append("\n".join(lines))
    return _sections(rows, sections)


def apple():
    rows = _rows("""
        WITH profiles AS (
          SELECT id,slug,timezone,(now() AT TIME ZONE timezone)::date AS today
          FROM user_profiles WHERE is_active ORDER BY id LIMIT 21
        )
        SELECT p.slug,p.today, count(DISTINCT day) AS covered,
            count(DISTINCT day) FILTER (WHERE kind='metrics') AS metrics,
            count(DISTINCT day) FILTER (WHERE kind='heart') AS heart,
            count(DISTINCT day) FILTER (WHERE kind='sleep') AS sleep,
            max(day) AS latest
        FROM profiles p LEFT JOIN LATERAL (
            SELECT DISTINCT (date AT TIME ZONE p.timezone)::date AS day,'metrics' AS kind
            FROM "DailyMetric" WHERE profile_id=p.id
              AND date >= ((p.today-50)::timestamp AT TIME ZONE p.timezone)
              AND date < (p.today::timestamp AT TIME ZONE p.timezone)
            UNION ALL SELECT date, 'heart' FROM "DailyHeartRateSummary"
              WHERE profile_id=p.id AND date BETWEEN p.today-50 AND p.today-1
            UNION ALL SELECT date, 'sleep' FROM "DailySleepSummary"
              WHERE profile_id=p.id AND date BETWEEN p.today-50 AND p.today-1
        ) observations ON true GROUP BY p.id,p.slug,p.today ORDER BY p.id
    """)
    return _sections(
        rows,
        [
            f"{r['slug']} · 50 days before {r['today']}\n"
            f"Any Apple data {r['covered']}/50 · Missing {50-r['covered']}\n"
            f"Metrics {r['metrics']} · Heart rate {r['heart']} · Sleep {r['sleep']}\n"
            f"Latest day in window · {r['latest'] or 'unavailable'}"
            for r in rows[:20]
        ],
    )


def _sections(rows, sections):
    if len(rows) > 20:
        sections.append("Showing the first 20 profiles only.")
    return "\n\n".join(sections) or "No active profiles."


@dataclass(frozen=True)
class Package:
    title: str
    description: str
    run: Callable[[], str]


PACKAGES = {
    "backup": Package(
        "Backup and storage",
        "Check free space, the latest local dump, Dropbox upload status and recent failures.",
        backup_report.report,
    ),
    "jefit": Package(
        "JEFIT activation",
        "Check the latest grant, history boundary and import times in each profile’s timezone.",
        jefit,
    ),
    "apple": Package(
        "Apple Health coverage",
        "Count days with saved metrics, heart rate and sleep over the last 50 complete days.",
        apple,
    ),
}


def execute(package):
    try:
        return package.run()
    except Exception:
        # Job failures are persisted. Never put an exception containing a DSN
        # or a provider response into the job ledger.
        raise RuntimeError(
            "Report unavailable. Check database and service access."
        ) from None
