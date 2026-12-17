"""Durable command inputs and delivery journal; jobs retain execution ownership."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pete_e.application.retired_programming import require_supported_operation
from pete_e.application.exceptions import ConflictError, ForbiddenError, NotFoundError
from pete_e.domain.auth import GLOBAL_COMMAND_SCOPE
from pete_e.domain.command_target import CommandTarget, date_in_zone, target_scope
from pete_e.infrastructure.workout_switch import command_phase


def retained_wger_import(pool, binding, import_id, start_date, end_date):
    """Exact job retries return the committed observation without a new fetch/revision."""
    from datetime import date, datetime
    from pete_e.domain.wger_workouts import (
        WgerWorkoutImportSummary,
        WgerWorkoutIngestResult,
        WgerWorkoutOmission,
        WgerOutcomeOmissionReason,
    )

    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT * FROM wger_evidence_imports WHERE id=%s AND connection_id=%s AND start_date=%s AND end_date=%s AND complete",
            (import_id, binding.id, start_date, end_date),
        )
        row = cur.fetchone()
        if not row:
            return None
        cur.execute(
            "SELECT count(*) AS accepted,count(duration_seconds) AS timed FROM wger_evidence_rows WHERE import_id=%s AND omission_reason IS NULL",
            (import_id,),
        )
        counts = cur.fetchone()
        accepted = counts["accepted"]
    omissions = tuple(
        WgerWorkoutOmission(
            source_id=o["source_id"],
            exercise_id=o["exercise_id"],
            performed_at=datetime.fromisoformat(o["performed_at"]),
            day=date.fromisoformat(o["day"]),
            reason=WgerOutcomeOmissionReason(o["reason"]),
            session_id=o.get("session_id"),
        )
        for o in row["omissions"]
    )
    return WgerWorkoutIngestResult(
        success=True,
        statuses={"Wger": "ok"},
        summary=WgerWorkoutImportSummary(
            start_date=start_date,
            end_date=end_date,
            fetched=len(row["raw_logs"]),
            accepted=accepted,
            timed=counts["timed"],
            skipped=len(omissions),
            stored=accepted,
            omissions=omissions,
            connection_id=binding.id,
            import_id=import_id,
        ),
    )


def _api_epoch():
    from pete_e.config import settings

    configured = settings.PETEEEBOT_API_KEY
    key = (
        configured.get_secret_value()
        if hasattr(configured, "get_secret_value")
        else str(configured or "")
    )
    return sha256(key.encode()).hexdigest() if key else None


def get_pool():
    # Explicit trial pools must never load production settings.
    from pete_e.infrastructure.postgres_dal import get_pool as default_pool

    return default_pool()


class CommandTargetRepository:
    def __init__(self, pool=None):
        self.pool = pool if pool is not None else get_pool()

    @staticmethod
    def _target(row):
        return CommandTarget(
            id=str(row["id"]),
            profile_id=row["profile_id"],
            actor=row["actor"],
            operation=row["operation"],
            parameters=row["parameters"],
            timezone_name=row["timezone_name"],
            local_date=row["local_date"],
            connections=row["connections"],
            recipients=tuple(row["recipients"]),
            initial_plan_id=row["initial_plan_id"],
        )

    def get(self, target_id):
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT * FROM profile_command_targets WHERE id=%s",
                (UUID(str(target_id)),),
            )
            row = cur.fetchone()
            if not row:
                raise NotFoundError(
                    "Command target not found", code="command_not_found"
                )
            return self._target(row)

    @staticmethod
    def actor(principal):
        if principal is None:
            raise ForbiddenError("Command principal required", code="command_forbidden")
        if principal.user is None and not principal.has_scope(GLOBAL_COMMAND_SCOPE):
            raise ForbiddenError("Command scope required", code="command_forbidden")
        actor = principal.audit_fields()
        if principal.user is not None:
            actor["username"] = principal.user.username
        if principal.auth_scheme == "api_key":
            if principal.machine_client_id != "primary-api-key":
                raise ForbiddenError("Unknown machine", code="command_forbidden")
            actor["credential_epoch"] = _api_epoch()
        return actor

    @staticmethod
    def _authorize(cur, actor, profile_id, *, operate=True):
        cur.execute("SELECT * FROM user_profiles WHERE id=%s FOR SHARE", (profile_id,))
        profile = cur.fetchone()
        if not profile or not profile["is_active"]:
            raise NotFoundError("Profile not found", code="profile_not_found")
        user_id = actor.get("user_id")
        if user_id is not None:
            cur.execute(
                "SELECT is_active FROM auth_users WHERE id=%s FOR SHARE", (user_id,)
            )
            user = cur.fetchone()
            cur.execute(
                "SELECT role_name FROM auth_user_roles WHERE user_id=%s FOR SHARE",
                (user_id,),
            )
            roles = {r["role_name"] for r in cur.fetchall()}
            cur.execute(
                "SELECT profile_id FROM auth_user_profiles WHERE user_id=%s AND profile_id=%s FOR SHARE",
                (user_id, profile_id),
            )
            assigned = cur.fetchone()
            if (
                not user
                or not user["is_active"]
                or (operate and not roles.intersection({"owner", "operator"}))
                or ("owner" not in roles and not assigned)
            ):
                raise NotFoundError("Profile not found", code="profile_not_found")
        elif actor.get("auth_scheme") == "api_key":
            if (
                not actor.get("credential_epoch")
                or actor["credential_epoch"] != _api_epoch()
            ):
                raise ForbiddenError(
                    "Machine authority revoked", code="command_authority_revoked"
                )
        elif actor.get("auth_scheme") not in {
            "cli",
            "system",
        } or GLOBAL_COMMAND_SCOPE not in actor.get("scopes", []):
            raise ForbiddenError(
                "Command authority revoked", code="command_authority_revoked"
            )
        return profile

    def prepare(
        self,
        *,
        principal,
        operation,
        parameters,
        target_id=None,
        profile_id=None,
        profile_slug=None,
        now=None,
        expected_zone=None,
        parent_sync_id=None,
    ):
        if profile_id is not None and (
            isinstance(profile_id, bool)
            or not isinstance(profile_id, int)
            or profile_id <= 0
        ):
            raise ValueError("A positive persisted profile ID is required")
        actor = self.actor(principal)
        if parent_sync_id is not None:
            if operation != "jefit_capture" or actor.get("machine_client_id") != "jefit-daily":
                raise ValueError("Invalid manual sync parent")
            actor["parent_sync_id"] = str(UUID(str(parent_sync_id)))
        if parameters.get("reply_recipient"):
            actor.update(auth_scheme="telegram", principal_kind="telegram_user")
        target_id = UUID(str(target_id)) if target_id else uuid4()
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 1600))",
                (str(target_id),),
            )
            cur.execute(
                "SELECT * FROM profile_command_targets WHERE id=%s", (target_id,)
            )
            existing = cur.fetchone()
            if existing:
                if (
                    existing["actor_key"] != principal.actor_id
                    or existing["actor"]["auth_scheme"] != actor["auth_scheme"]
                    or existing["actor"].get("parent_sync_id") != actor.get("parent_sync_id")
                    or existing["operation"] != operation
                    or existing["parameters"] != parameters
                    or (profile_id is not None and profile_id != existing["profile_id"])
                ):
                    raise ConflictError(
                        "Request identity already has different inputs",
                        code="command_identity_conflict",
                    )
                if profile_slug is not None:
                    cur.execute(
                        "SELECT id FROM user_profiles WHERE slug=%s", (profile_slug,)
                    )
                    selected = cur.fetchone()
                    if not selected or selected["id"] != existing["profile_id"]:
                        raise ConflictError(
                            "Request identity already targets another profile",
                            code="command_identity_conflict",
                        )
                self._authorize(cur, actor, existing["profile_id"])
                # Recheck the ORIGINAL authority too: a new login/key cannot upgrade a retry.
                self._authorize_request(cur, self._target(existing))
                return self._target(existing)
            if profile_id is None:
                cur.execute(
                    "SELECT id FROM user_profiles WHERE is_active AND (%s::text IS NULL OR slug=%s) ORDER BY is_default DESC, slug",
                    (profile_slug, profile_slug),
                )
                candidates = cur.fetchall()
                for candidate in candidates:
                    try:
                        self._authorize(cur, actor, candidate["id"])
                    except NotFoundError:
                        continue
                    profile_id = candidate["id"]
                    break
            profile = self._authorize(cur, actor, profile_id)
            require_supported_operation(operation)
            phase = command_phase(cur, profile_id, profile["timezone"], operation, parameters)
            if phase:
                actor["workout_phase"] = phase
            if expected_zone is not None and expected_zone != profile["timezone"]:
                raise ConflictError(
                    "Schedule timezone changed during selection",
                    code="schedule_zone_changed",
                )
            if profile_slug is not None and profile["slug"] != profile_slug:
                raise NotFoundError("Profile not found", code="profile_not_found")
            cur.execute(
                "SELECT provider,id FROM provider_connections WHERE profile_id=%s ORDER BY id",
                (profile_id,),
            )
            connections = {r["provider"]: str(r["id"]) for r in cur.fetchall()}
            recipients = self._eligible_recipients(cur, profile_id)
            if parameters.get("reply_recipient"):
                self._authorize_sender(
                    cur, profile_id, actor, parameters["reply_recipient"]
                )
                if parameters["reply_recipient"] not in recipients:
                    raise ForbiddenError(
                        "Reply recipient unavailable", code="recipient_unavailable"
                    )
                recipients = [parameters["reply_recipient"]]
            cur.execute(
                """INSERT INTO profile_command_targets
                (id,profile_id,actor_key,actor,operation,parameters,timezone_name,local_date,connections,recipients)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (
                    target_id,
                    profile_id,
                    principal.actor_id,
                    Jsonb(actor),
                    operation,
                    Jsonb(parameters),
                    profile["timezone"],
                    date_in_zone(profile["timezone"], now),
                    Jsonb(connections),
                    Jsonb(recipients),
                ),
            )
            return self._target(cur.fetchone())

    @staticmethod
    def _authorize_sender(cur, profile_id, actor, recipient_id):
        cur.execute(
            """SELECT id FROM profile_delivery_recipients WHERE id=%s
                     AND profile_id=%s AND user_id=%s AND active FOR SHARE""",
            (recipient_id, profile_id, actor.get("user_id")),
        )
        if not cur.fetchone():
            raise ForbiddenError("Sender assignment revoked", code="telegram_forbidden")

    def _authorize_request(self, cur, target):
        profile = self._authorize(cur, target.actor, target.profile_id)
        require_supported_operation(target.operation)
        phase = command_phase(cur, target.profile_id, profile["timezone"], target.operation, target.parameters)
        if phase != target.actor.get("workout_phase"):
            raise ConflictError("Workout source changed", code="workout_phase_changed")
        reply = target.parameters.get("reply_recipient")
        if reply:
            self._authorize_sender(cur, target.profile_id, target.actor, reply)
        return profile

    def require_live_claim(self, target_id, job_id, token):
        """Recheck the worker fence after waiting on the transaction barrier."""
        with self.pool.connection() as conn:
            live = conn.execute(
                """SELECT 1 FROM application_jobs j JOIN application_operation_locks l
                   ON l.job_id=j.id AND l.worker_id=j.worker_id AND l.ownership_token=j.ownership_token
                   WHERE j.id=%s AND j.command_target_id=%s AND j.ownership_token=%s
                   AND j.status='running' AND j.lease_expires_at > now() AND l.expires_at > now()""",
                (job_id, target_id, token),
            ).fetchone()
        if not live:
            raise ConflictError("Command claim expired", code="command_claim_expired")

    def authorize_jefit(self, cur, target, binding):
        """Hold live assignment locks in the same transaction as the source."""
        from pete_e.domain.provider_connection import ConnectionUnavailable

        cur.execute(
            "SELECT * FROM profile_command_targets WHERE id=%s FOR SHARE",
            (UUID(str(target.id)),),
        )
        row = cur.fetchone()
        if (
            not row
            or self._target(row) != target
            or target.profile_id != binding.profile_id
            or target.connections.get("jefit") != str(binding.id)
        ):
            raise ConnectionUnavailable("JEFIT source outside retained target")
        self._authorize_request(cur, target)

    def authorize_execution(self, target_id):
        target = self.get(target_id)
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            self._authorize_request(cur, target)
        return target

    @contextmanager
    def execution(self, target_id):
        target = self.get(target_id)
        # This transaction is a non-expiring execution barrier even if a job lease is lost.
        # Profile-local work is independent. Schema/deploy-wide jobs use the exclusive side.
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT pg_advisory_xact_lock_shared(1600160016)")
            cur.execute(
                "SELECT pg_advisory_xact_lock(160016, %s)", (target.profile_id,)
            )
            profile = self._authorize_request(cur, target)
            # The stored timezone/date is execution identity; lifecycle is live authority.
            with target_scope(target):
                yield replace(target), profile

    def authorize_visibility(self, target_id, principal):
        target = self.get(target_id)
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            self._authorize(
                cur, self.actor(principal), target.profile_id, operate=False
            )
        return target

    def _eligible_recipients(self, cur, profile_id):
        cur.execute(
            "SELECT id,user_id FROM profile_delivery_recipients WHERE profile_id=%s AND active ORDER BY id FOR SHARE",
            (profile_id,),
        )
        recipients = []
        for row in cur.fetchall():
            try:
                self._authorize(
                    cur, {"user_id": row["user_id"]}, profile_id, operate=False
                )
            except NotFoundError:
                continue
            recipients.append(str(row["id"]))
        return recipients

    def delivery_setup(self, principal):
        """Use the same selection rules as new requests. Expose counts only."""
        if not principal.is_owner:
            raise ForbiddenError()
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT p.id, p.slug, count(r.id) AS history
                   FROM user_profiles p
                   LEFT JOIN profile_delivery_recipients r ON r.profile_id=p.id
                   WHERE p.is_active GROUP BY p.id ORDER BY p.slug"""
            )
            profiles = cur.fetchall()
            for profile in profiles:
                profile["eligible"] = len(self._eligible_recipients(cur, profile["id"]))
            return profiles

    def bind_recipient(
        self, *, principal, profile_id, user_id, bot_id, telegram_user_id, chat_id,
        first_only=False,
    ):
        if not principal.can_manage_profiles:
            raise ForbiddenError(
                "Recipient management requires owner authority",
                code="recipient_forbidden",
            )
        # Private chats only; a group chat alone does not authenticate its members.
        if str(chat_id) != str(telegram_user_id) or not str(chat_id).isdigit():
            raise ValueError("An explicit Telegram private user/chat pair is required")
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            if first_only:
                if not principal.is_owner or principal.user.id != user_id:
                    raise ForbiddenError()
                # Serialise first-time setup with other bindings. Even a revoked
                # row consumes the setup opportunity and prevents proof replay.
                cur.execute("SELECT id FROM user_profiles WHERE id=%s FOR UPDATE", (profile_id,))
                cur.execute("SELECT 1 FROM profile_delivery_recipients WHERE profile_id=%s", (profile_id,))
                if cur.fetchone():
                    raise ConflictError("Recipient history exists. Review delivery settings on the server.")
            if principal.user is not None:
                self._authorize(cur, self.actor(principal), profile_id)
                cur.execute(
                    "SELECT 1 FROM auth_user_roles WHERE user_id=%s AND role_name='owner'",
                    (principal.user.id,),
                )
                if not cur.fetchone():
                    raise ForbiddenError(
                        "Owner authority revoked", code="recipient_forbidden"
                    )
            self._authorize(cur, {"user_id": user_id}, profile_id, operate=False)
            cur.execute(
                """INSERT INTO profile_delivery_recipients (id,profile_id,user_id,bot_id,telegram_user_id,chat_id)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (profile_id,bot_id,chat_id) WHERE active DO NOTHING""",
                (
                    uuid4(),
                    profile_id,
                    user_id,
                    str(bot_id),
                    str(telegram_user_id),
                    str(chat_id),
                ),
            )
            cur.execute(
                "SELECT * FROM profile_delivery_recipients WHERE profile_id=%s AND user_id=%s AND bot_id=%s AND chat_id=%s AND active",
                (profile_id, user_id, str(bot_id), str(chat_id)),
            )
            row = cur.fetchone()
            if not row:
                raise ConflictError("Chat already assigned", code="recipient_conflict")
            return row

    def telegram_target(self, *, bot_id, user_id, chat_id, profile_slug):
        if not profile_slug or str(user_id) != str(chat_id):
            raise ForbiddenError(
                "Explicit profile and private sender required",
                code="telegram_forbidden",
            )
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT r.* FROM profile_delivery_recipients r JOIN user_profiles p ON p.id=r.profile_id
                WHERE r.active AND r.bot_id=%s AND r.telegram_user_id=%s AND r.chat_id=%s AND p.slug=%s""",
                (str(bot_id), str(user_id), str(chat_id), profile_slug),
            )
            rows = cur.fetchall()
            if len(rows) != 1:
                raise ForbiddenError(
                    "Telegram assignment unavailable", code="telegram_forbidden"
                )
            self._authorize(cur, {"user_id": rows[0]["user_id"]}, rows[0]["profile_id"])
            return rows[0]

    def deliver(self, target, message, *, message_key, sender, bot_identity):
        target = self.authorize_execution(target.id)
        if not target.recipients:
            raise ConflictError(
                "No authorized delivery recipient was selected. An owner can check "
                "Account → Telegram delivery. A new binding applies only to new requests.",
                code="recipient_unavailable",
            )
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO profile_command_messages (target_id,message_key,body) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (target.id, message_key, message),
            )
            message = conn.execute(
                "SELECT body FROM profile_command_messages WHERE target_id=%s AND message_key=%s",
                (target.id, message_key),
            ).fetchone()[0]
        # Journal each exact chunk before transport. Telegram has no idempotency key:
        # pending is unknown and is never blindly retried.
        for recipient_id in target.recipients:
            for index, offset in enumerate(range(0, len(message), 4000)):
                key = f"{message_key}:{index}"
                body = message[offset : offset + 4000]
                with self.pool.connection() as conn, conn.cursor(
                    row_factory=dict_row
                ) as cur:
                    cur.execute(
                        "SELECT * FROM profile_delivery_recipients WHERE id=%s FOR SHARE",
                        (recipient_id,),
                    )
                    recipient = cur.fetchone()
                    if (
                        not recipient
                        or not recipient["active"]
                        or recipient["profile_id"] != target.profile_id
                    ):
                        raise ForbiddenError(
                            "Recipient revoked", code="recipient_revoked"
                        )
                    if str(bot_identity()) != recipient["bot_id"]:
                        raise ForbiddenError(
                            "Telegram bot identity mismatch",
                            code="recipient_bot_mismatch",
                        )
                    self._authorize(
                        cur,
                        {"user_id": recipient["user_id"]},
                        target.profile_id,
                        operate=False,
                    )
                    cur.execute(
                        "SELECT * FROM profile_command_deliveries WHERE target_id=%s AND recipient_id=%s AND message_key=%s",
                        (target.id, recipient_id, key),
                    )
                    previous = cur.fetchone()
                    if previous:
                        if previous["status"] == "sent":
                            continue
                        raise ConflictError(
                            "Delivery outcome unknown; review required",
                            code="delivery_unknown",
                        )
                    cur.execute(
                        "INSERT INTO profile_command_deliveries (target_id,profile_id,recipient_id,message_key,body) VALUES (%s,%s,%s,%s,%s)",
                        (target.id, target.profile_id, recipient_id, key, body),
                    )
                # Recheck and hold recipient/user/assignment authority across transport.
                with self.pool.connection() as conn, conn.cursor(
                    row_factory=dict_row
                ) as cur:
                    cur.execute(
                        "SELECT * FROM profile_delivery_recipients WHERE id=%s FOR SHARE",
                        (recipient_id,),
                    )
                    recipient = cur.fetchone()
                    if not recipient["active"]:
                        raise ForbiddenError(
                            "Recipient revoked", code="recipient_revoked"
                        )
                    self._authorize(
                        cur,
                        {"user_id": recipient["user_id"]},
                        target.profile_id,
                        operate=False,
                    )
                    self._authorize(cur, target.actor, target.profile_id)
                    if not sender(body, chat_id=recipient["chat_id"]):
                        raise ConflictError(
                            "Delivery outcome unknown; review required",
                            code="delivery_unknown",
                        )
                    cur.execute(
                        "UPDATE profile_command_deliveries SET status='sent' WHERE target_id=%s AND recipient_id=%s AND message_key=%s",
                        (target.id, recipient_id, key),
                    )
        return True
