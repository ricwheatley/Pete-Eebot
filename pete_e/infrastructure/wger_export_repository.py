"""Durable Wger intents, acknowledged object authority and current week pointers.

Callers hold the connection lease across the workflow. Each method commits its
own short transaction, so a provider failure cannot roll back the write-ahead log.
"""

from contextlib import contextmanager
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pete_e.domain.provider_connection import ConnectionUnavailable


class PostgresWgerExportRepository:
    def __init__(self, pool):
        self.pool = pool

    @contextmanager
    def cursor(self):
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                yield cur

    @contextmanager
    def plan_lease(self, binding, plan_id):
        with self.cursor() as cur:
            cur.execute(
                "SELECT profile_id FROM training_plans WHERE id=%s FOR SHARE",
                (plan_id,),
            )
            row = cur.fetchone()
            if not row or row["profile_id"] != binding.profile_id:
                raise ConnectionUnavailable(
                    "Export requires the persisted plan owner; null plans are export-ineligible"
                )
            yield

    def source(self, binding):
        with self.cursor() as cur:
            cur.execute(
                "INSERT INTO wger_export_installations (installation_id,server_url) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                (binding.installation_id, binding.server_url),
            )
            cur.execute(
                """INSERT INTO wger_export_sources
                (connection_id,profile_id,installation_id,server_url,account_id)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (
                    binding.id,
                    binding.profile_id,
                    binding.installation_id,
                    binding.server_url,
                    binding.account_id,
                ),
            )
            cur.execute(
                "SELECT * FROM wger_export_sources WHERE connection_id=%s",
                (binding.id,),
            )
            row = cur.fetchone()
            if not row or any(
                row[k] != getattr(binding, k)
                for k in ("profile_id", "installation_id", "server_url", "account_id")
            ):
                raise ConnectionUnavailable("Export source identity mismatch")

    def pending(self, binding, week_start):
        with self.cursor() as cur:
            cur.execute(
                """SELECT * FROM wger_export_intents WHERE connection_id=%s AND week_start=%s
                        AND phase NOT IN ('complete','aborted')""",
                (binding.id, week_start),
            )
            return cur.fetchone()

    def by_request_key(self, binding, request_key):
        with self.cursor() as cur:
            cur.execute(
                "SELECT * FROM wger_export_intents WHERE connection_id=%s AND request_key=%s",
                (binding.id, request_key),
            )
            return cur.fetchone()

    def current(self, binding, week_start):
        with self.cursor() as cur:
            cur.execute(
                """SELECT i.*, w.routine_id FROM wger_export_weeks w
                        JOIN wger_export_intents i ON i.id=w.intent_id
                        WHERE w.connection_id=%s AND w.week_start=%s""",
                (binding.id, week_start),
            )
            return cur.fetchone()

    def begin(
        self,
        binding,
        *,
        plan_id,
        week_number,
        week_start,
        payload,
        exercise_uuids,
        payload_hash,
        request_key,
    ):
        with self.cursor() as cur:
            cur.execute(
                "SELECT * FROM wger_export_intents WHERE connection_id=%s AND request_key=%s",
                (binding.id, request_key),
            )
            existing = cur.fetchone()
            if existing:
                if (
                    existing["plan_id"],
                    existing["week_number"],
                    existing["week_start"],
                    existing["payload_hash"],
                ) != (plan_id, week_number, week_start, payload_hash):
                    raise ConnectionUnavailable(
                        "Export retry key conflicts with its immutable intent"
                    )
                return existing
            cur.execute(
                "SELECT intent_id FROM wger_export_weeks WHERE connection_id=%s AND week_start=%s",
                (binding.id, week_start),
            )
            previous = cur.fetchone()
            cur.execute(
                """INSERT INTO wger_export_intents
                        (id,connection_id,profile_id,plan_id,week_number,week_start,request_key,payload_hash,payload,exercise_uuids,previous_intent_id)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (
                    uuid4(),
                    binding.id,
                    binding.profile_id,
                    plan_id,
                    week_number,
                    week_start,
                    request_key,
                    payload_hash,
                    Jsonb(payload),
                    Jsonb(exercise_uuids),
                    previous["intent_id"] if previous else None,
                ),
            )
            return cur.fetchone()

    def catalog_identity(self, payload):
        ids = sorted(
            {
                entry["exercise"]
                for day in payload.get("days", [])
                for entry in day.get("exercises", [])
                if entry.get("exercise") is not None
            }
        )
        if not ids:
            return {}
        with self.cursor() as cur:
            cur.execute("SELECT id,uuid FROM wger_exercise WHERE id=ANY(%s)", (ids,))
            result = {str(row["id"]): str(row["uuid"]) for row in cur.fetchall()}
        if len(result) != len(ids):
            raise ConnectionUnavailable(
                "Export exercise is absent from the UUID catalog"
            )
        return result

    def operations(self, intent_id):
        with self.cursor() as cur:
            cur.execute(
                "SELECT * FROM wger_export_operations WHERE intent_id=%s ORDER BY operation_key",
                (intent_id,),
            )
            return cur.fetchall()

    def get(self, binding, intent_id):
        with self.cursor() as cur:
            cur.execute(
                "SELECT * FROM wger_export_intents WHERE connection_id=%s AND id=%s",
                (binding.id, intent_id),
            )
            row = cur.fetchone()
            if row is None:
                raise ConnectionUnavailable("No export intent for this connection")
            return row

    def prepare(self, intent_id, key, method, path, body):
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO wger_export_operations (intent_id,operation_key,method,path,request)
                        VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
                (intent_id, key, method, path, Jsonb(body)),
            )
            row = cur.fetchone()
            if row:
                return row, True
            cur.execute(
                "SELECT * FROM wger_export_operations WHERE intent_id=%s AND operation_key=%s",
                (intent_id, key),
            )
            row = cur.fetchone()
            if (row["method"], row["path"], row["request"]) != (method, path, body):
                raise ConnectionUnavailable(
                    "Export retry diverged from the recorded provider request"
                )
            return row, False

    def acknowledge(self, binding, operation, response):
        with self.cursor() as cur:
            if operation["method"] == "POST":
                remote_id = response.get("id") if isinstance(response, dict) else None
                if (
                    isinstance(remote_id, bool)
                    or not isinstance(remote_id, int)
                    or remote_id <= 0
                ):
                    raise ConnectionUnavailable(
                        "Provider create response has no valid resource ID; outcome needs review"
                    )
                cur.execute(
                    """INSERT INTO wger_export_objects
                            (connection_id,installation_id,resource_type,remote_id,intent_id,operation_key)
                            VALUES (%s,%s,%s,%s,%s,%s)""",
                    (
                        binding.id,
                        binding.installation_id,
                        operation["path"].strip("/"),
                        remote_id,
                        operation["intent_id"],
                        operation["operation_key"],
                    ),
                )
            cur.execute(
                """UPDATE wger_export_operations SET state='done',response=%s
                        WHERE intent_id=%s AND operation_key=%s AND state='pending'""",
                (Jsonb(response), operation["intent_id"], operation["operation_key"]),
            )

    def owns(self, binding, resource_type, remote_id, *, intent_id=None):
        with self.cursor() as cur:
            cur.execute(
                """SELECT intent_id FROM wger_export_objects WHERE connection_id=%s
                        AND installation_id=%s AND resource_type=%s AND remote_id=%s AND NOT deleted""",
                (binding.id, binding.installation_id, resource_type, remote_id),
            )
            row = cur.fetchone()
            return bool(row and (intent_id is None or row["intent_id"] == intent_id))

    def routine(self, binding, intent_id):
        with self.cursor() as cur:
            cur.execute(
                """SELECT remote_id FROM wger_export_objects WHERE connection_id=%s
                        AND intent_id=%s AND resource_type='routine' AND NOT deleted""",
                (binding.id, intent_id),
            )
            row = cur.fetchone()
            return row["remote_id"] if row else None

    def phase(self, intent_id, phase):
        with self.cursor() as cur:
            cur.execute(
                "UPDATE wger_export_intents SET phase=%s WHERE id=%s",
                (phase, intent_id),
            )

    def publish(self, binding, intent, routine_id):
        with self.cursor() as cur:
            cur.execute(
                "SELECT phase FROM wger_export_intents WHERE id=%s FOR UPDATE",
                (intent["id"],),
            )
            if cur.fetchone()["phase"] not in ("verified", "published"):
                raise ConnectionUnavailable(
                    "Only verified export intents can be published"
                )
            cur.execute(
                "SELECT intent_id FROM wger_export_weeks WHERE connection_id=%s AND week_start=%s FOR UPDATE",
                (binding.id, intent["week_start"]),
            )
            current = cur.fetchone()
            current_id = current["intent_id"] if current else None
            if current_id not in (intent["previous_intent_id"], intent["id"]):
                raise ConnectionUnavailable(
                    "Current export mapping changed; refusing stale publication"
                )
            # Pointer and phase commit together, including equal-payload replacements.
            cur.execute(
                """INSERT INTO wger_export_weeks (connection_id,week_start,intent_id,routine_id)
                        VALUES (%s,%s,%s,%s) ON CONFLICT (connection_id,week_start)
                        DO UPDATE SET intent_id=EXCLUDED.intent_id,routine_id=EXCLUDED.routine_id""",
                (binding.id, intent["week_start"], intent["id"], routine_id),
            )
            cur.execute(
                "UPDATE wger_export_intents SET phase='published' WHERE id=%s",
                (intent["id"],),
            )

    def deleted(self, binding, intent_id):
        with self.cursor() as cur:
            # Routine deletion cascades only its nested resources at the provider.
            cur.execute(
                """UPDATE wger_export_objects SET deleted=true WHERE connection_id=%s AND intent_id=%s
                        AND resource_type NOT IN ('exercise','exercise-translation')""",
                (binding.id, intent_id),
            )
