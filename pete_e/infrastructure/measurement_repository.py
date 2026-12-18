"""Append-only daily measurements. Keep the latest version per profile and day."""

from datetime import date

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from pete_e.application.body_measurements import Reading
from pete_e.application.exceptions import ConflictError, ForbiddenError


class MeasurementRepository:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def history(self, profile_id: int, day: date) -> tuple[list[dict], str | None]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (local_date) local_date, revision, tape_cm, skinfolds_mm,
                       equation, age_years, body_fat_pct
                FROM body_measurements WHERE profile_id=%s AND local_date<=%s
                ORDER BY local_date DESC, revision DESC LIMIT 15
            """,
                (profile_id, day),
            )
            rows = cur.fetchall()
            cur.execute(
                """
                SELECT equation FROM (
                    SELECT DISTINCT ON (local_date) equation, local_date FROM body_measurements
                    WHERE profile_id=%s AND local_date<=%s ORDER BY local_date DESC, revision DESC
                ) AS latest WHERE equation IS NOT NULL ORDER BY local_date DESC LIMIT 1
            """,
                (profile_id, day),
            )
            previous = cur.fetchone()
            return rows, previous["equation"] if previous else None

    def append(
        self,
        profile_id: int,
        user_id: int,
        reading: Reading,
        age: int | None,
        result: float | None,
    ) -> int:
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(
            row_factory=dict_row
        ) as cur:
            cur.execute("SET LOCAL lock_timeout = '4s'")
            cur.execute(
                "SELECT 1 FROM user_profiles WHERE id=%s AND is_active FOR UPDATE",
                (profile_id,),
            )
            if not cur.fetchone():
                raise ForbiddenError()
            cur.execute(
                """
                SELECT revision, event_id, recorded_by, tape_cm, skinfolds_mm, equation, age_years
                FROM body_measurements WHERE profile_id=%s AND local_date=%s
                ORDER BY revision DESC LIMIT 1
            """,
                (profile_id, reading.day),
            )
            current = cur.fetchone()
            if (current["revision"] if current else 0) != reading.revision:
                if current == dict(
                    revision=reading.revision + 1,
                    event_id=reading.event_id,
                    recorded_by=user_id,
                    tape_cm=reading.tape_cm,
                    skinfolds_mm=reading.skinfolds_mm,
                    equation=reading.equation,
                    age_years=age,
                ):
                    return reading.revision + 1
                raise ConflictError(
                    "These measurements have changed. Reload before editing."
                )
            cur.execute(
                """
                INSERT INTO body_measurements
                  (profile_id, local_date, revision, event_id, recorded_by, tape_cm,
                   skinfolds_mm, equation, age_years, body_fat_pct)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING revision
            """,
                (
                    profile_id,
                    reading.day,
                    reading.revision + 1,
                    reading.event_id,
                    user_id,
                    Jsonb(reading.tape_cm),
                    Jsonb(reading.skinfolds_mm),
                    reading.equation,
                    age,
                    result,
                ),
            )
            saved = cur.fetchone()
            if not saved:
                raise ConflictError(
                    "This submission has already been used. Reload before editing."
                )
            return saved["revision"]
