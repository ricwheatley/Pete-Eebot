"""Connection-owned export state machine; provider writes are never a transaction.

An unacknowledged POST has an unknown outcome, even if the worker died before
sending it. It is never inferred from a name or repeated. Known staging parents
can be retired safely; a lost root/custom-exercise create requires operator review.
"""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
from uuid import uuid4

from pete_e.domain.equipment import check_payload, resolve
from pete_e.infrastructure.equipment_repository import read_inventory
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.wger_client import WgerError
from pete_e.infrastructure import log_utils


class ExportOutcomeUnknown(ConnectionUnavailable):
    pass


class ExportVerificationFailed(ConnectionUnavailable):
    pass


def matches(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            k in actual and matches(actual[k], v) for k, v in expected.items()
        )
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if actual == expected:
        return True
    if actual is None or expected is None:
        return False
    try:
        return Decimal(str(actual)) == Decimal(str(expected))
    except InvalidOperation:
        return False


class WgerWriteJournal:
    def __init__(self, repository, client, intent):
        if (
            intent["connection_id"] != client.binding.id
            or intent["profile_id"] != client.binding.profile_id
        ):
            raise ConnectionUnavailable(
                "Export intent does not belong to this connection/profile"
            )
        self.repository = repository
        self.client = client
        self.binding = client.binding
        self.intent = intent
        self.section = "build"
        self.sequence = 0

    def read(self, path):
        try:
            return self.client._export_request("GET", path)
        except WgerError as exc:
            if exc.status_code == 404:
                return None
            raise

    def _authorize(self, method, path, body):
        parts = path.strip("/").split("/")
        kind = parts[0]
        if method == "POST":
            if len(parts) != 1:
                raise ConnectionUnavailable("Invalid export create endpoint")
            parents = {
                "day": ("routine", "routine"),
                "slot": ("day", "day"),
                "slot-entry": ("slot", "slot"),
                "exercise-translation": ("exercise", "exercise"),
            }
            if kind.endswith("-config"):
                parent = ("slot_entry", "slot-entry")
            else:
                parent = parents.get(kind)
            if parent:
                field, parent_kind = parent
                if not self.repository.owns(
                    self.binding,
                    parent_kind,
                    body.get(field),
                    intent_id=self.intent["id"],
                ):
                    raise ConnectionUnavailable(
                        "Export parent has no acknowledged ownership in this intent"
                    )
            elif kind not in ("routine", "exercise"):
                raise ConnectionUnavailable("Unsupported export resource")
        else:
            if len(parts) != 2 or kind != "routine":
                raise ConnectionUnavailable(
                    "Only owned routines support export mutation/cleanup"
                )
            allowed_intent = (
                self.intent["id"]
                if self.section != "cleanup"
                else self.intent["previous_intent_id"]
            )
            if allowed_intent is None:
                raise ConnectionUnavailable("No prior owned intent authorizes cleanup")
            if not self.repository.owns(
                self.binding, kind, int(parts[1]), intent_id=allowed_intent
            ):
                raise ConnectionUnavailable(
                    "Routine mutation requires acknowledged connection/intent ownership"
                )

    def request(self, method, path, body):
        self.sequence += 1
        key = f"{self.section}:{self.sequence:06d}"
        operation, fresh = self.repository.prepare(
            self.intent["id"], key, method, path, body
        )
        if operation["state"] == "done":
            return operation["response"]
        self._authorize(method, path, body)
        if method == "POST" and not fresh:
            raise ExportOutcomeUnknown(
                f"Export {self.intent['id']} operation {key}: create outcome unknown; no POST replay"
            )
        if method != "POST":
            # Reconcile even a first delete/patch; a prior worker may have lost its response.
            actual = self.read(path)
            if method == "DELETE" and actual is None:
                self.repository.acknowledge(self.binding, operation, None)
                return None
            if actual is None:
                raise ExportVerificationFailed(
                    "Owned staging routine is missing before promotion"
                )
            if method == "PATCH" and matches(actual, body):
                self.repository.acknowledge(self.binding, operation, actual)
                return actual
        try:
            response = self.client._export_request(
                method, path, **({"json": body} if method != "DELETE" else {})
            )
        except Exception:
            # Keep pending durably, including HTTP failures; status alone is not a commit protocol.
            raise ExportOutcomeUnknown(
                f"Export {self.intent['id']} operation {key}: provider outcome unknown"
            ) from None
        self.repository.acknowledge(self.binding, operation, response)
        return response

    def verify(self, *, promoted=False):
        self.verify_catalog()
        operations = self.repository.operations(self.intent["id"])
        creates = [
            op
            for op in operations
            if op["method"] == "POST" and op["operation_key"].startswith("build:")
        ]
        if not creates:
            raise ExportVerificationFailed("Export contains no acknowledged resources")
        for operation in creates:
            if operation["state"] != "done":
                raise ExportOutcomeUnknown(
                    f"Export {self.intent['id']} has an unresolved create"
                )
            kind = operation["path"].strip("/")
            remote_id = operation["response"]["id"]
            if not self.repository.owns(
                self.binding, kind, remote_id, intent_id=self.intent["id"]
            ):
                raise ExportVerificationFailed(
                    "Export resource mapping is absent or retired"
                )
            expected = operation["request"]
            if kind == "routine" and promoted:
                expected = routine_fields(self.intent["week_start"])
            actual = self.read(f"/{kind}/{remote_id}/")
            if not matches(actual, {"id": remote_id, **expected}) or (
                kind == "rest-config" and type(actual["value"]) is not int
            ):
                raise ExportVerificationFailed(
                    f"Export {self.intent['id']}: {kind}/{remote_id} readback differs"
                )

    def verify_catalog(self):
        from pete_e.application.wger_performance import bind_units
        bind_units(self.intent["payload"], self.client, replay=True)
        for remote_id, exercise_uuid in self.intent["exercise_uuids"].items():
            actual = self.read(f"/exercise/{remote_id}/")
            if not matches(actual, {"id": int(remote_id), "uuid": exercise_uuid}):
                raise ExportVerificationFailed(
                    "Exercise numeric ID does not match its recorded UUID on this installation"
                )


def routine_fields(start):
    return dict(
        name=f"Pete-E Week {start.isoformat()}",
        description=f"Automated plan for week starting {start.isoformat()}",
        start=start.isoformat(),
        end=(start + timedelta(days=6)).isoformat(),
    )


class WgerExportCoordinator:
    def __init__(self, repository, client, service):
        self.repository = repository
        self.client = client
        self.binding = client.binding
        self.service = service

    def pending(self, plan_id, week_number, start, request_key=None):
        intent = self.repository.pending(self.binding, start)
        if intent and (
            intent["plan_id"] != plan_id
            or intent["week_number"] != week_number
            or (request_key is not None and intent["request_key"] != request_key)
        ):
            raise ConnectionUnavailable(
                "Another durable export is pending for this connection/week; resume its recorded plan/key"
            )
        if intent is None and request_key is not None:
            intent = self.repository.by_request_key(self.binding, request_key)
            if intent and (
                intent["plan_id"],
                intent["week_number"],
                intent["week_start"],
            ) != (plan_id, week_number, start):
                raise ConnectionUnavailable(
                    "Export retry key belongs to another plan/week"
                )
        return intent

    def current_is_valid(self, current):
        if not current or current["phase"] != "complete":
            return False
        try:
            WgerWriteJournal(self.repository, self.client, current).verify(
                promoted=True
            )
            return True
        except ExportVerificationFailed:
            return False

    def exported(self, plan_id, week_number, start):
        current = self.repository.current(self.binding, start)
        return bool(
            current
            and current["plan_id"] == plan_id
            and current["week_number"] == week_number
            and self.current_is_valid(current)
        )

    def inventory(self):
        # The operational connection lease holds FOR SHARE on this profile.
        with self.repository.pool.connection() as conn:
            return read_inventory(conn, self.binding.profile_id)

    def check_loads(self, payload):
        identities = self.repository.catalog_identity(payload)
        self._checked_inventory = self.inventory()
        check_payload(payload, self._checked_inventory, identities, annotate=True)
        return identities

    def daily_load(self, entry, calculated):
        identity = entry["export_load"]["exercise_uuid"]
        audit = resolve(self._checked_inventory, identity, calculated)
        entry["daily_load"] = audit
        return audit["prescribed_kg"]

    def submit(self, *, plan_id, week_number, start, payload, request_key=None):
        exercise_uuids = self.check_loads(payload)
        digest = hashlib.sha256(
            json.dumps(
                {"payload": payload, "exercise_uuids": exercise_uuids}, sort_keys=True
            ).encode()
        ).hexdigest()
        current = self.repository.current(self.binding, start)
        if (
            request_key is None
            and current
            and current["plan_id"] == plan_id
            and current["week_number"] == week_number
        ):
            if current["payload_hash"] == digest and self.current_is_valid(current):
                return self.result(current, current["routine_id"])
        # A supplied key is the durable identity for deliberate equal-payload replacement.
        # Implicit retries recover pending work before preparing a new payload; completed
        # identical desired state reuses the verified current mapping above.
        intent = self.repository.begin(
            self.binding,
            plan_id=plan_id,
            week_number=week_number,
            week_start=start,
            payload=payload,
            exercise_uuids=exercise_uuids,
            payload_hash=digest,
            request_key=request_key or str(uuid4()),
        )
        return self.execute(intent)

    def execute(self, intent):
        log_utils.log_checkpoint(
            checkpoint="export_intent",
            outcome=intent["phase"],
            correlation={
                "intent_id": str(intent["id"]),
                "connection_id": str(self.binding.id),
                "plan_id": intent["plan_id"],
                "week_number": intent["week_number"],
            },
            summary={"installation_id": str(self.binding.installation_id)},
        )
        if intent["phase"] == "aborted":
            raise ConnectionUnavailable(
                f"Export {intent['id']} was aborted; use a new request key"
            )
        journal = WgerWriteJournal(self.repository, self.client, intent)
        start = intent["week_start"]
        fields = routine_fields(start)
        routine_id = self.repository.routine(self.binding, intent["id"])
        if intent["phase"] == "complete":
            # A replay of a superseded explicit request must not republish/delete anything.
            current = self.repository.current(self.binding, start)
            if (
                not current
                or current["id"] != intent["id"]
                or not self.current_is_valid(current)
            ):
                raise ConnectionUnavailable(
                    "Completed export is superseded or changed; use a new request key"
                )
            return self.result(intent, routine_id)
        if intent["phase"] in ("building", "verified"):
            journal.verify_catalog()
            check_payload(intent["payload"], self.inventory(), intent["exercise_uuids"])
        with self.client.export_requests(journal):
            if intent["phase"] == "published":
                # A crash after local publication must not retire the old routine
                # when the new one has subsequently disappeared or changed.
                journal.verify(promoted=True)
            if intent["phase"] == "building":
                payload = deepcopy(intent["payload"])
                # Custom catalog creates share this journal. Never discover/patch them by name.
                self.service._resolve_export_ids(payload)
                staging = self.client.create_routine(
                    name=f"PE S{intent['id'].hex[:20]}",
                    description=fields["description"] + " (staging)",
                    start=start,
                    end=start + timedelta(days=6),
                )
                routine_id = staging["id"]
                trace = self.service._write_payload_days(
                    payload=payload, start_date=start, routine_id=routine_id
                )
                self.service._verify_written_payload(payload=payload, api_trace=trace)
                journal.verify()
                self.repository.phase(intent["id"], "verified")
            if intent["phase"] in ("building", "verified"):
                journal.section, journal.sequence = "promote", 0
                self.client.update_routine(
                    routine_id,
                    name=fields["name"],
                    description=fields["description"],
                    start=start,
                    end=start + timedelta(days=6),
                )
                journal.verify(promoted=True)
                self.repository.publish(self.binding, intent, routine_id)
            journal.section, journal.sequence = "cleanup", 0
            previous = intent["previous_intent_id"]
            if previous:
                old_id = self.repository.routine(self.binding, previous)
                if old_id is not None:
                    self.client.delete_routine(old_id)
                    if journal.read(f"/routine/{old_id}/") is not None:
                        raise ExportVerificationFailed(
                            "Retired routine still exists; cleanup remains pending"
                        )
                    self.repository.deleted(self.binding, previous)
            self.repository.phase(intent["id"], "complete")
        return self.result(intent, routine_id)

    def abort_staging(self, intent):
        """Explicit recovery: retire only an acknowledged staging tree, never an unknown root.

        A published intent must finish cleanup. Unresolved custom catalog/root creates
        need external provenance review; no name/ID adoption is offered here.
        """
        if intent["phase"] not in ("building", "verified"):
            raise ConnectionUnavailable("Only unpublished staging can be aborted")
        operations = self.repository.operations(intent["id"])
        if any(
            op["method"] == "POST"
            and op["state"] == "pending"
            and op["path"] in ("/routine/", "/exercise/", "/exercise-translation/")
            for op in operations
        ):
            raise ExportOutcomeUnknown(
                f"Export {intent['id']} has an unknown root/catalog create; operator provenance review required"
            )
        routine_id = self.repository.routine(self.binding, intent["id"])
        if routine_id is not None:
            journal = WgerWriteJournal(self.repository, self.client, intent)
            journal.section = "abort"
            with self.client.export_requests(journal):
                self.client.delete_routine(routine_id)
                if journal.read(f"/routine/{routine_id}/") is not None:
                    raise ExportVerificationFailed("Staging cleanup is not confirmed")
            self.repository.deleted(self.binding, intent["id"])
        self.repository.phase(intent["id"], "aborted")

    @staticmethod
    def result(intent, routine_id):
        return dict(
            status="exported",
            routine_id=routine_id,
            intent_id=str(intent["id"]),
            connection_id=str(intent["connection_id"]),
            deleted_existing=intent["previous_intent_id"] is not None,
            days=len(intent["payload"].get("days", [])),
        )
