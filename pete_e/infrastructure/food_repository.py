"""Coordinate native receipts and existing nutrition persistence on one connection."""

from contextlib import contextmanager

from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from pete_e.application.exceptions import ConflictError, NotFoundError
from pete_e.domain.nutrition import nutrition_revision
from pete_e.infrastructure.postgres_dal import PostgresDal


class FoodRepository:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    @contextmanager
    def session(self, profile_id: int, *, write=False):
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(
            row_factory=dict_row
        ) as cur:
            if write:
                cur.execute("SET LOCAL lock_timeout = '4s'")
                # Serialize short commands and receipt checks for this profile only.
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"food:{profile_id}",),
                )
            else:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cur.execute(
                "SELECT 1 FROM user_profiles WHERE id=%s AND is_active", (profile_id,)
            )
            if not cur.fetchone():
                raise PermissionError
            yield FoodSession(cur, profile_id, PostgresDal.in_transaction(conn))


class FoodSession:
    def __init__(self, cur, profile_id, dal):
        self.cur = cur
        self.profile_id = profile_id
        self.dal = dal

    def catalogue(self):
        self.cur.execute(
            """
            SELECT DISTINCT ON (product_id) product_id::text AS product_id, revision, label
            FROM food_product_labels WHERE profile_id=%s ORDER BY product_id, revision DESC
        """,
            (self.profile_id,),
        )
        return self.cur.fetchall()

    def labels(self, keys):
        if not keys:
            return {}
        ids, versions = zip(*keys)
        self.cur.execute(
            """
            SELECT p.product_id::text AS product_id,p.revision,p.label
            FROM food_product_labels p
            JOIN unnest(%s::uuid[],%s::integer[]) AS wanted(product_id,revision)
              USING (product_id, revision)
            WHERE p.profile_id=%s
        """,
            (list(ids), list(versions), self.profile_id),
        )
        return {
            (row["product_id"], row["revision"]): row["label"]
            for row in self.cur.fetchall()
        }

    def insert_label(self, *, product_id, revision, event_id, digest, label, user_id):
        self.cur.execute(
            """
            INSERT INTO food_product_labels
                (profile_id,product_id,revision,event_id,request_hash,gtin,label,checked_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        """,
            (
                self.profile_id,
                product_id,
                revision,
                event_id,
                digest,
                label.gtin,
                Jsonb(label.model_dump(mode="json")),
                user_id,
            ),
        )

    def saved(self, today):
        self.cur.execute(
            """
            SELECT DISTINCT ON (s.slot) s.slot, s.version, s.meal,
              EXISTS (SELECT FROM nutrition_log n WHERE n.profile_id=s.profile_id
                AND n.deleted_at IS NULL AND n.saved_slot=s.slot AND n.saved_on=%s) AS logged
            FROM food_receipts s WHERE s.profile_id=%s AND s.action='save'
            ORDER BY s.slot, s.version DESC
        """,
            (today, self.profile_id),
        )
        return {row["slot"]: row for row in self.cur.fetchall()}

    def deleted(self, day):
        self.cur.execute(
            """SELECT id, updated_at, eaten_at, meal_label, calories_est
               FROM nutrition_log WHERE profile_id=%s AND local_date=%s
                 AND deleted_at IS NOT NULL ORDER BY deleted_at DESC, id DESC LIMIT 100""",
            (self.profile_id, day),
        )
        return [
            dict(
                id=row["id"],
                revision=nutrition_revision(row),
                eaten_at=row["eaten_at"],
                meal_label=row["meal_label"] or "Meal",
                calories_est=float(row["calories_est"]),
            )
            for row in self.cur.fetchall()
        ]

    def change_visibility(self, command, digest, actor_id):
        """Caller holds the profile advisory lock. Also serialize with external edits."""
        self.cur.execute(
            """SELECT id, updated_at, created_at, deleted_at, meal_label, calories_est
               FROM nutrition_log WHERE profile_id=%s AND id=%s FOR UPDATE""",
            (self.profile_id, command.log_id),
        )
        row = self.cur.fetchone()
        if not row:
            raise NotFoundError("Meal not found.")
        deleting = command.action == "delete"
        if nutrition_revision(row) != command.revision or deleting != (
            row["deleted_at"] is None
        ):
            raise ConflictError("This meal changed. Check the latest diary.")
        # Carry the precise native snapshot across the new revision, including
        # photo baselines. Legacy entries may have no native ingredient data.
        snapshot = self.snapshots([row["id"]]).get((row["id"], command.revision), {})
        snapshot.update(
            meal_label=row["meal_label"] or "Meal",
            calories_est=float(row["calories_est"]),
        )
        try:
            self.cur.execute(
                """UPDATE nutrition_log
                   SET deleted_at=CASE WHEN %s THEN clock_timestamp() END,
                       updated_at=greatest(clock_timestamp(),coalesce(updated_at,created_at)+interval '1 microsecond')
                   WHERE profile_id=%s AND id=%s RETURNING id,updated_at,local_date,deleted_at""",
                (deleting, self.profile_id, row["id"]),
            )
        except UniqueViolation as exc:
            if exc.diag.constraint_name != "food_daily_slot":
                raise
            raise ConflictError(
                "That saved meal is already logged for this day. Check Food first."
            ) from exc
        changed = self.cur.fetchone()
        if not changed or (changed["deleted_at"] is not None) != deleting:
            raise ConflictError("Could not verify the meal change.")
        self.cur.execute(
            """INSERT INTO food_receipts
               (profile_id,event_id,action,request_hash,meal,log_id,revision,local_date,actor_id,prior_revision)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                self.profile_id,
                command.event_id,
                command.action,
                digest,
                Jsonb(snapshot),
                changed["id"],
                nutrition_revision(changed),
                changed["local_date"],
                actor_id,
                command.revision,
            ),
        )

    def snapshots(self, log_ids):
        self.cur.execute(
            """
            SELECT log_id,revision,meal FROM food_receipts
            WHERE profile_id=%s AND log_id=ANY(%s::bigint[])
        """,
            (self.profile_id, log_ids),
        )
        return {
            (row["log_id"], row["revision"]): row["meal"] for row in self.cur.fetchall()
        }

    def analysis(self, request_id):
        self.cur.execute(
            """
            SELECT outcome, started_at, started_at > clock_timestamp() - interval '2 minutes' AS current
            FROM ai_usage WHERE profile_id=%s AND request_id=%s AND use_case='nutrition'
        """,
            (self.profile_id, request_id),
        )
        return self.cur.fetchone()

    def receipt(self, event_id):
        self.cur.execute(
            """
            SELECT action, request_hash, event_id, slot, version, log_id, revision, local_date, meal
            FROM food_receipts WHERE profile_id=%s AND event_id=%s
        """,
            (self.profile_id, event_id),
        )
        receipt = self.cur.fetchone()
        if receipt:
            return receipt
        self.cur.execute(
            """
            SELECT 'product' AS action, event_id, request_hash, product_id::text AS product_id, revision, label
            FROM food_product_labels WHERE profile_id=%s AND event_id=%s
        """,
            (self.profile_id, event_id),
        )
        return self.cur.fetchone()

    def record(self, *, event_id, action, digest, slot, version, meal, entry, previous):
        if action == "log":
            self.cur.execute(
                """UPDATE nutrition_log SET saved_slot=%s, saved_on=local_date
                   WHERE id=%s AND profile_id=%s AND saved_slot IS NULL AND deleted_at IS NULL""",
                (slot, entry["id"], self.profile_id),
            )
            if self.cur.rowcount != 1:
                raise ConflictError("Could not verify the saved meal.")
        self.cur.execute(
            """
            INSERT INTO food_receipts
              (profile_id,event_id,action,request_hash,slot,version,meal,log_id,revision,local_date,previous_entry)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
            (
                self.profile_id,
                event_id,
                action,
                digest,
                slot,
                version,
                Jsonb(meal),
                entry.get("id"),
                entry.get("revision"),
                entry.get("local_date"),
                Jsonb(previous) if previous else None,
            ),
        )
