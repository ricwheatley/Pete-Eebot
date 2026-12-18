"""Append one authenticated approval, serialised per profile."""

from datetime import date
import json
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from pete_e.application.coach_approvals import validate_event
from pete_e.infrastructure.coach_reads import evidence
from pete_e.infrastructure.jefit_dashboard import _STATUS
from psycopg.rows import dict_row


def approve(pool, owner_id, profile_id, approval):
    with pool.connection() as conn:
        row = conn.execute(
            """
            SELECT p.timezone FROM user_profiles p, auth_users u JOIN auth_user_roles a ON a.user_id=u.id
            WHERE u.id=%s AND u.is_active AND a.role_name='owner' AND p.id=%s AND p.is_active
            FOR UPDATE OF p FOR SHARE OF u,a
        """,
            (owner_id, profile_id),
        ).fetchone()
        if not row:
            raise ValueError("Unavailable")
        zone = row[0]
        existing = conn.execute(
            """SELECT profile_id, zone, actor, document - 'snapshot'
            FROM coach_approvals WHERE request_id=%s""",
            (approval.request_id,),
        ).fetchone()
        if existing:
            if existing != (
                profile_id,
                zone,
                str(owner_id),
                approval.event.model_dump(mode="json"),
            ):
                raise ValueError("Conflict")
            return
        now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        status = (
            conn.cursor(row_factory=dict_row)
            .execute(_STATUS + " AND c.profile_id=%s", (profile_id,))
            .fetchone()
            or {}
        )
        revisions, events = evidence(conn, profile_id, zone, status, now)
        doc = validate_event(
            approval.event,
            now.astimezone(ZoneInfo(zone)).date(),
            revisions,
            events,
            status.get("routine_state") == "current",
        )
        if doc["kind"] == "complete" and doc["complete"]:
            # A correction can move a meal off the day without changing the
            # latest timestamp of any remaining row.
            count = conn.execute(
                "SELECT count(*) FROM nutrition_log WHERE deleted_at IS NULL AND profile_id=%s AND local_date=%s",
                (profile_id, approval.event.date),
            ).fetchone()[0]
            if not count:
                raise ValueError("No logged meals")
            doc["snapshot"] = {"meals_logged": count}
        conn.execute(
            """INSERT INTO coach_approvals(request_id,profile_id,zone,actor,recorded,document)
            VALUES (%s,%s,%s,%s,%s,%s)""",
            (
                approval.request_id,
                profile_id,
                zone,
                str(owner_id),
                now,
                Jsonb(doc, dumps=lambda d: json.dumps(d, default=date.isoformat)),
            ),
        )
