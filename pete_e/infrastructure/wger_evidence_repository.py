"""Source-owned Wger observations. Callers hold the immutable source lease.

Imports retain raw responses and normalized revisions; only current pointers are
reconciled. The legacy wger_logs table is never read, attributed or deleted here.
"""

from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from decimal import Decimal
import json
from uuid import uuid4, uuid5, NAMESPACE_URL

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pete_e.domain import schedule_rules
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.wger_workouts import WgerLiftEvidence


def json_value(value):
    return json.loads(json.dumps(value, default=str, sort_keys=True))


def remote_id(value):
    # API v2 / pinned 2.5 uses positive integer table PKs, not UUIDs.
    if isinstance(value, bool) or not str(value).isdigit() or int(value) < 1:
        raise ValueError("Wger evidence requires a positive integer resource ID")
    return int(value)


def prescribed_side(cur, binding, raw, row, slot):
    """Recover only an acknowledged entry's intended side, never completion.

    Resolve exact journal parents. Day/slot orders address the immutable
    intent arrays, including any custom entries, irrespective of names.
    """
    if not slot or not row.performance or row.performance["laterality"] != "unilateral":
        return None
    cur.execute("""
        WITH objects AS (
            SELECT o.intent_id,o.remote_id,o.resource_type,p.request
            FROM wger_export_objects o
            JOIN wger_export_operations p USING(intent_id,operation_key)
            WHERE o.connection_id=%s AND o.installation_id=%s AND p.state='done'
        )
        SELECT i.payload->'days'->((d.request->>'order')::int-1)
                     ->'exercises'->((s.request->>'order')::int-1) AS entry,
               r.remote_id AS routine
        FROM objects e
        JOIN objects s ON s.intent_id=e.intent_id AND s.resource_type='slot'
            AND s.remote_id=(e.request->>'slot')::bigint
        JOIN objects d ON d.intent_id=e.intent_id AND d.resource_type='day'
            AND d.remote_id=(s.request->>'day')::bigint
        JOIN objects r ON r.intent_id=e.intent_id AND r.resource_type='routine'
            AND r.remote_id=(d.request->>'routine')::bigint
        JOIN wger_export_intents i ON i.id=e.intent_id
        WHERE i.phase IN ('published','complete') AND i.profile_id=%s
          AND e.resource_type='slot-entry' AND e.remote_id=%s
          AND (e.request->>'exercise')::int=%s
    """,(binding.id,binding.installation_id,binding.profile_id,slot,row.exercise_id))
    match = cur.fetchone()
    if not match or raw.get("routine") not in (None,match["routine"]):
        return None
    entry = match["entry"] or {}
    if entry.get("exercise") != row.exercise_id or (entry.get("details") or {}).get("performance") != row.performance:
        return None
    return entry.get("side")


class PostgresWgerEvidenceRepository:
    def __init__(self, pool):
        self.pool = pool

    @contextmanager
    def cursor(self):
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                yield cur

    def _source(self, cur, binding):
        from pete_e.infrastructure.workout_switch import load_switch

        if load_switch(cur, binding.profile_id):
            raise ConnectionUnavailable("Wger reconciliation and assessments fenced")
        # Serialize even trusted direct repository writes; normal ingest additionally
        # holds 13a's lifecycle lease across the provider fetch.
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,14))", (str(binding.id),)
        )
        cur.execute("SELECT * FROM provider_connections WHERE id=%s", (binding.id,))
        row = cur.fetchone()
        from pete_e.infrastructure.connection_repository import (
            PostgresConnectionRepository,
        )

        if (
            not row
            or not row["connected"]
            or binding.provider != "wger"
            or PostgresConnectionRepository._from_row(row).identity()
            != binding.identity()
        ):
            raise ConnectionUnavailable("Wger evidence source identity is unavailable")
        cur.execute(
            "SELECT is_active FROM user_profiles WHERE id=%s FOR SHARE",
            (binding.profile_id,),
        )
        profile = cur.fetchone()
        if not profile or not profile["is_active"]:
            raise ConnectionUnavailable("Wger evidence profile is inactive")
        cur.execute(
            "INSERT INTO wger_evidence_installations VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (binding.installation_id, binding.server_url),
        )
        cur.execute(
            """INSERT INTO wger_evidence_sources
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

    def _key(self, cur, binding, kind, value):
        value = remote_id(value)
        cur.execute(
            """INSERT INTO wger_evidence_keys VALUES (%s,%s,%s,%s)
               ON CONFLICT DO NOTHING""",
            (binding.installation_id, kind, value, binding.id),
        )
        cur.execute(
            """SELECT connection_id FROM wger_evidence_keys
               WHERE installation_id=%s AND resource_type=%s AND remote_id=%s""",
            (binding.installation_id, kind, value),
        )
        if cur.fetchone()["connection_id"] != binding.id:
            raise ConnectionUnavailable("Wger resource is reserved to another source")
        return value

    def _window(self, cur, binding, import_id, start_date, end_date):
        cur.execute(
            """INSERT INTO wger_evidence_days (connection_id,date,import_id)
               SELECT %s, d::date, %s FROM generate_series(%s::date,%s::date,'1 day') d
               ON CONFLICT (connection_id,date) DO UPDATE
               SET import_id=EXCLUDED.import_id, invalidated=false""",
            (binding.id, import_id, start_date, end_date),
        )

    def failure(self, *, binding, start_date, end_date):
        if start_date > end_date:
            return
        with self.cursor() as cur:
            self._source(cur, binding)
            import_id = uuid4()
            cur.execute(
                """INSERT INTO wger_evidence_imports
                (id,connection_id,start_date,end_date,status,complete,raw_logs,omissions)
                VALUES (%s,%s,%s,%s,'unavailable',false,'[]','[]')""",
                (import_id, binding.id, start_date, end_date),
            )
            self._window(cur, binding, import_id, start_date, end_date)

    def reconcile(
        self,
        *,
        binding,
        import_id,
        start_date,
        end_date,
        workout_sets,
        omissions,
        raw_logs,
        exercise_uuids,
    ):
        if start_date > end_date:
            raise ValueError("start_date must be on or before end_date")
        if any(not start_date <= row.day <= end_date for row in workout_sets):
            raise ValueError("Accepted evidence lies outside its authorized window")
        in_window = [
            row
            for row in omissions
            if start_date <= row.day <= end_date and row.status != "excluded"
        ]
        records = [*workout_sets, *in_window]
        ids = [remote_id(row.source_id) for row in records]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate Wger evidence IDs in response")
        raw_by_id = {remote_id(row["id"]): row for row in raw_logs}
        if len(raw_by_id) != len(raw_logs):
            raise ValueError("Duplicate Wger response IDs")
        if set(ids) - raw_by_id.keys():
            raise ValueError("Normalized evidence has no source response")
        if in_window:
            status = (
                "partial"
                if workout_sets
                else (
                    "unsupported"
                    if all(row.status == "unsupported" for row in in_window)
                    else "unavailable"
                )
            )
        else:
            status = "available" if workout_sets else "empty"
        with self.cursor() as cur:
            self._source(cur, binding)
            cur.execute("SELECT * FROM wger_evidence_imports WHERE id=%s", (import_id,))
            previous = cur.fetchone()
            if previous:
                if (
                    previous["connection_id"],
                    previous["start_date"],
                    previous["end_date"],
                    previous["raw_logs"],
                    previous["omissions"],
                    previous["complete"],
                ) != (
                    binding.id,
                    start_date,
                    end_date,
                    json_value(raw_logs),
                    json_value([asdict(row) for row in omissions]),
                    True,
                ):
                    raise ConnectionUnavailable(
                        "Import retry identity differs from its retained response"
                    )
                # A lost commit response can be retried; never republish an older
                # snapshot over a later successful window.
                return len(workout_sets)
            cur.execute(
                "SELECT id,uuid FROM wger_exercise WHERE id=ANY(%s)",
                (sorted({row.exercise_id for row in records}),),
            )
            catalog = {row["id"]: row["uuid"] for row in cur.fetchall()}
            if any(row.exercise_id not in catalog for row in workout_sets):
                raise ValueError("Wger catalogue is missing accepted exercise IDs")
            if any(
                str(catalog[row.exercise_id])
                != str(exercise_uuids.get(row.exercise_id))
                for row in workout_sets
            ):
                raise ValueError("Source exercise UUID differs from the local catalog")
            cur.execute(
                """INSERT INTO wger_evidence_imports
                (id,connection_id,start_date,end_date,status,complete,raw_logs,omissions)
                VALUES (%s,%s,%s,%s,%s,true,%s,%s)""",
                (
                    import_id,
                    binding.id,
                    start_date,
                    end_date,
                    status,
                    Jsonb(json_value(raw_logs)),
                    Jsonb(json_value([asdict(row) for row in omissions])),
                ),
            )
            # A returned immutable ID can move from an older date. Invalidate the
            # old day's coverage; removing that stale pointer does not prove empty.
            cur.execute(
                """UPDATE wger_evidence_days d SET invalidated=true
                FROM wger_evidence_current c JOIN wger_evidence_rows r
                  ON (r.import_id,r.connection_id,r.remote_id)=(c.import_id,c.connection_id,c.remote_id)
                WHERE c.connection_id=%s AND c.remote_id=ANY(%s)
                  AND d.connection_id=c.connection_id AND d.date=r.date
                  AND r.date NOT BETWEEN %s AND %s""",
                (binding.id, ids, start_date, end_date),
            )
            cur.execute(
                """DELETE FROM wger_evidence_current c USING wger_evidence_rows r
                WHERE (r.import_id,r.connection_id,r.remote_id)=(c.import_id,c.connection_id,c.remote_id)
                  AND c.connection_id=%s AND (r.date BETWEEN %s AND %s OR c.remote_id=ANY(%s))""",
                (binding.id, start_date, end_date, ids),
            )
            from pete_e.infrastructure.equipment_repository import reviewed_rules
            from pete_e.domain.performance_targets import snapshot
            rules = reviewed_rules(cur.connection, {r.exercise_id for r in workout_sets})
            for row in records:
                log_id = self._key(cur, binding, "workoutlog", row.source_id)
                raw_session = raw_by_id[log_id].get(
                    "session", raw_by_id[log_id].get("workout")
                )
                session_id = (
                    self._key(cur, binding, "workoutsession", raw_session)
                    if raw_session not in (None, "")
                    else None
                )
                omitted = getattr(row, "reason", None)
                raw = raw_by_id[log_id]
                slot = remote_id(raw["slot_entry"]) if raw.get("slot_entry") is not None else None
                if not omitted:
                    rule = rules.get(row.exercise_id)
                    if row.performance != (snapshot(rule) if rule else None):
                        raise ValueError("Performance metadata changed during import")
                side = None if omitted else prescribed_side(cur,binding,raw,row,slot)
                cur.execute(
                    """INSERT INTO wger_evidence_rows
                    (import_id,connection_id,remote_id,session_id,date,performed_at,exercise_id,
                     exercise_uuid,set_number,reps,weight_kg,rir,omission_reason,
                     duration_seconds,performance,prescribed_side,slot_entry_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        import_id,
                        binding.id,
                        log_id,
                        session_id,
                        row.day,
                        row.performed_at,
                        row.exercise_id,
                        exercise_uuids.get(row.exercise_id),
                        None if omitted else row.set_number,
                        None if omitted else row.reps,
                        None if omitted else row.weight_kg,
                        None if omitted else row.rir,
                        str(omitted) if omitted else None,
                        None if omitted else row.duration_seconds,
                        None if omitted or not row.performance else Jsonb(row.performance),
                        side,slot,
                    ),
                )
                cur.execute(
                    "INSERT INTO wger_evidence_current VALUES (%s,%s,%s)",
                    (binding.id, log_id, import_id),
                )
            self._window(cur, binding, import_id, start_date, end_date)
        return len(workout_sets)

    def read(self, binding, *, exercise_ids, start_date, end_date):
        with self.cursor() as cur:
            return self._read(cur, binding, exercise_ids, start_date, end_date)

    def _read(self, cur, binding, exercise_ids, start_date, end_date):
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,14))", (str(binding.id),)
        )
        if exercise_ids is None:
            cur.execute(
                """SELECT DISTINCT r.exercise_id FROM wger_evidence_current c
                JOIN wger_evidence_rows r USING (connection_id,remote_id,import_id)
                WHERE c.connection_id=%s AND r.date BETWEEN %s AND %s""",
                (binding.id, start_date, end_date),
            )
            exercise_ids = [row["exercise_id"] for row in cur.fetchall()]
        if start_date is None:
            cur.execute(
                "SELECT min(date) AS first FROM wger_evidence_days WHERE connection_id=%s AND date<=%s",
                (binding.id, end_date),
            )
            start_date = cur.fetchone()["first"] or end_date
        cur.execute(
            """SELECT r.*, (r.omission_reason IS NOT NULL OR e.uuid=r.exercise_uuid) IS TRUE AS catalog_matches
            FROM wger_evidence_current c JOIN wger_evidence_rows r
              ON (r.import_id,r.connection_id,r.remote_id)=(c.import_id,c.connection_id,c.remote_id)
            LEFT JOIN wger_exercise e ON e.id=r.exercise_id
            WHERE c.connection_id=%s AND r.exercise_id=ANY(%s) AND r.date BETWEEN %s AND %s
            ORDER BY r.date,r.set_number,r.remote_id""",
            (binding.id, list(exercise_ids), start_date, end_date),
        )
        rows = tuple(cur.fetchall())
        # Preserve revision fingerprints for unchanged pre-W04 assessments.
        for row in rows:
            for key in ("duration_seconds","performance","prescribed_side","slot_entry_id"):
                if row[key] is None:
                    del row[key]
        cur.execute(
            """SELECT d.date,d.import_id,d.invalidated,i.complete,i.status,i.observed_at
            FROM wger_evidence_days d JOIN wger_evidence_imports i
              ON (i.id,i.connection_id)=(d.import_id,d.connection_id)
            WHERE d.connection_id=%s AND d.date BETWEEN %s AND %s ORDER BY d.date""",
            (binding.id, start_date, end_date),
        )
        return WgerLiftEvidence(
            binding,
            start_date,
            end_date,
            tuple(sorted(exercise_ids)),
            rows,
            tuple(cur.fetchall()),
        )

    @contextmanager
    def for_profile(self, profile_id, *, start_date, end_date):
        from pete_e.infrastructure.connection_repository import (
            PostgresConnectionRepository,
        )

        if (
            isinstance(profile_id, bool)
            or not isinstance(profile_id, int)
            or profile_id < 1
        ):
            raise ConnectionUnavailable("Strength facts require a persisted profile")
        if start_date > end_date:
            raise ValueError("Invalid strength observation window")
        registry = PostgresConnectionRepository(self.pool)
        binding = registry.select("wger", profile_id=profile_id)
        with registry.lease(binding, history_end=end_date):
            with self.cursor() as cur:
                yield self._read(cur, binding, None, start_date, end_date)

    def latest_training_max_rows(self, profile_id):
        """No legacy/older-value fallback after a latest verified input goes stale.

        Historical assessments do not expire by age. Every revision and coverage
        pointer in their retained selection must still match; refetches require
        explicit recomputation, even when normalized values happen to agree.
        """
        from pete_e.infrastructure.connection_repository import (
            PostgresConnectionRepository,
        )

        registry = PostgresConnectionRepository(self.pool)
        try:
            binding = registry.select("wger", profile_id=profile_id)
            with registry.lease(binding):
                with self.cursor() as cur:
                    cur.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s,14))",
                        (str(binding.id),),
                    )
                    cur.execute(
                        """SELECT DISTINCT ON (t.lift_code) t.*, a.evidence, a.results,
                        'profile' AS ownership_source
                        FROM training_max t JOIN wger_strength_assessments a
                          ON a.id=t.source_assessment_id AND a.profile_id=t.profile_id
                        WHERE t.profile_id=%s AND a.connection_id=%s
                        ORDER BY t.lift_code,t.measured_at DESC,t.id DESC""",
                        (profile_id, binding.id),
                    )
                    candidates = cur.fetchall()
                    eligible = []
                    for row in candidates:
                        saved = row.pop("evidence")
                        results = row.pop("results")
                        if not any(
                            result["lift_code"] == row["lift_code"]
                            and float(result["tm_kg"]) == float(row["tm_kg"])
                            for result in results
                        ):
                            continue
                        if str(row["measured_at"]) != saved["end_date"]:
                            continue
                        current = self._read(
                            cur,
                            binding,
                            saved["exercise_ids"],
                            date.fromisoformat(saved["start_date"]),
                            date.fromisoformat(saved["end_date"]),
                        )
                        if (
                            current.status == "available"
                            and json_value(asdict(current)) == saved
                        ):
                            eligible.append(row)
                    return eligible
        except ConnectionUnavailable:
            return []

    @contextmanager
    def for_plan(self, plan_id, *, exercise_ids, start_date, end_date):
        from pete_e.infrastructure.connection_repository import (
            PostgresConnectionRepository,
        )

        registry = PostgresConnectionRepository(self.pool)
        with self.cursor() as cur:
            cur.execute("SELECT profile_id FROM training_plans WHERE id=%s", (plan_id,))
            row = cur.fetchone()
        if not row or row["profile_id"] is None:
            raise ConnectionUnavailable(
                "Scoped evidence requires a persisted plan owner"
            )
        binding = registry.select("wger", profile_id=row["profile_id"])
        with registry.lease(binding) as conn:
            owner = conn.execute(
                "SELECT profile_id FROM training_plans WHERE id=%s FOR SHARE",
                (plan_id,),
            ).fetchone()
            if not owner or owner[0] != binding.profile_id:
                raise ConnectionUnavailable(
                    "Plan owner changed during evidence selection"
                )
            conn.execute(
                """SELECT s.id FROM strength_episode_stages s
                JOIN strength_programme_episodes e ON e.id=s.episode_id
                WHERE s.generated_training_plan_id=%s FOR SHARE OF s,e""",
                (plan_id,),
            )
            yield self.read(
                binding,
                exercise_ids=exercise_ids,
                start_date=start_date,
                end_date=end_date,
            )

    def save_assessment(self, evidence, *, plan_id, week_number, results):
        binding = evidence.binding
        evidence_payload = json_value(asdict(evidence))
        results_payload = json_value(results)
        assessment_id = uuid5(
            NAMESPACE_URL,
            json.dumps(
                [
                    str(binding.id),
                    plan_id,
                    week_number,
                    evidence_payload,
                    results_payload,
                ],
                sort_keys=True,
            ),
        )
        with self.cursor() as cur:
            self._source(cur, binding)
            current = self._read(
                cur,
                binding,
                evidence.exercise_ids,
                evidence.start_date,
                evidence.end_date,
            )
            if current != evidence or evidence.status not in {"available", "empty"}:
                raise ConnectionUnavailable(
                    "Assessment input evidence changed or is unavailable"
                )
            current.lift_history()
            cur.execute(
                "SELECT profile_id FROM training_plans WHERE id=%s FOR SHARE",
                (plan_id,),
            )
            owner = cur.fetchone()
            if not owner or owner["profile_id"] != binding.profile_id:
                raise ConnectionUnavailable("Assessment plan does not own the evidence")
            cur.execute(
                """INSERT INTO wger_strength_assessments
                (id,connection_id,profile_id,plan_id,week_number,evidence,results)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (
                    assessment_id,
                    binding.id,
                    binding.profile_id,
                    plan_id,
                    week_number,
                    Jsonb(evidence_payload),
                    Jsonb(results_payload),
                ),
            )
            for result in results:
                if (result["plan_id"], result["week_number"]) != (plan_id, week_number):
                    raise ValueError("Assessment target mismatch")
                selected = next(
                    (
                        row
                        for row in evidence.rows
                        if (row["import_id"], row["remote_id"])
                        == (result["input_import_id"], result["input_remote_id"])
                    ),
                    None,
                )
                if (
                    selected is None
                    or selected["omission_reason"]
                    or selected["weight_kg"] is None
                ):
                    raise ValueError("Assessment result lacks an accepted source input")
                weight, reps = float(selected["weight_kg"]), selected["reps"]
                e1rm = weight * (1 + reps / 30.0)
                if (
                    schedule_rules.LIFT_CODE_BY_ID.get(selected["exercise_id"])
                    != result["lift_code"]
                    or not 1 <= reps <= 20
                    or weight <= 0
                    or (
                        selected["date"],
                        reps,
                        weight,
                        round(e1rm, 1),
                        round(e1rm * 0.9 / 2.5) * 2.5,
                    )
                    != (
                        result["test_date"],
                        result["test_reps"],
                        result["test_weight_kg"],
                        result["e1rm_kg"],
                        result["tm_kg"],
                    )
                ):
                    raise ValueError("Assessment result differs from its source input")
                cur.execute(
                    """INSERT INTO wger_strength_assessment_inputs VALUES (%s,%s,%s,%s,%s)
                               ON CONFLICT DO NOTHING""",
                    (
                        assessment_id,
                        binding.id,
                        selected["import_id"],
                        selected["remote_id"],
                        result["lift_code"],
                    ),
                )
                params = {
                    **result,
                    "profile_id": binding.profile_id,
                    "assessment_id": assessment_id,
                    "measured_at": evidence.end_date,
                }
                cur.execute(
                    """INSERT INTO strength_test_result
                    (profile_id,plan_id,week_number,lift_code,test_date,test_reps,test_weight_kg,e1rm_kg,tm_kg,source_assessment_id)
                    VALUES (%(profile_id)s,%(plan_id)s,%(week_number)s,%(lift_code)s,%(test_date)s,
                      %(test_reps)s,%(test_weight_kg)s,%(e1rm_kg)s,%(tm_kg)s,%(assessment_id)s)
                    ON CONFLICT (plan_id,week_number,lift_code) DO UPDATE SET
                      test_date=EXCLUDED.test_date,test_reps=EXCLUDED.test_reps,test_weight_kg=EXCLUDED.test_weight_kg,
                      e1rm_kg=EXCLUDED.e1rm_kg,tm_kg=EXCLUDED.tm_kg,source_assessment_id=EXCLUDED.source_assessment_id
                    WHERE strength_test_result.profile_id=EXCLUDED.profile_id RETURNING id""",
                    params,
                )
                if not cur.fetchone():
                    raise ValueError("Assessment result ownership conflict")
                cur.execute(
                    """INSERT INTO training_max
                    (profile_id,lift_code,tm_kg,source,measured_at,source_assessment_id)
                    VALUES (%(profile_id)s,%(lift_code)s,%(tm_kg)s,'AMRAP_EPLEY',%(measured_at)s,%(assessment_id)s)
                    ON CONFLICT (profile_id,lift_code,measured_at) WHERE profile_id IS NOT NULL
                    DO UPDATE SET tm_kg=EXCLUDED.tm_kg,source=EXCLUDED.source,source_assessment_id=EXCLUDED.source_assessment_id""",
                    params,
                )
        return assessment_id

    def save_calibration(self, evidence, *, plan_id, updates):
        """Recheck source inputs and every target owner before a scoped update."""
        with self.cursor() as cur:
            self._source(cur, evidence.binding)
            current = self._read(
                cur,
                evidence.binding,
                evidence.exercise_ids,
                evidence.start_date,
                evidence.end_date,
            )
            from pete_e.domain.strength_facts import evidence_status

            if current != evidence or evidence_status(evidence) != "available":
                raise ConnectionUnavailable(
                    "Calibration input evidence changed or is stale"
                )
            current.lift_history()
            ids = [item.workout_id for item in updates]
            cur.execute(
                """SELECT w.id,w.exercise_id,w.details,w.target_weight_kg FROM training_plan_workouts w
                JOIN training_plan_weeks week ON week.id=w.week_id
                JOIN training_plans plan ON plan.id=week.plan_id
                WHERE plan.id=%s AND plan.profile_id=%s AND w.id=ANY(%s)
                FOR UPDATE OF w""",
                (plan_id, evidence.binding.profile_id, ids),
            )
            targets = {row["id"]: row for row in cur.fetchall()}
            if set(targets) != set(ids):
                raise ConnectionUnavailable("Calibration target ownership changed")
            for item in updates:
                before = targets[item.workout_id]["target_weight_kg"]
                if (float(before) if before is not None else None) != item.before:
                    raise ConnectionUnavailable("Calibration target value changed")
            from pete_e.infrastructure.equipment_repository import read_inventory, catalog
            from pete_e.domain.equipment import resolve

            inventory = read_inventory(cur.connection, evidence.binding.profile_id)
            identities = catalog(cur.connection, {row["exercise_id"] for row in targets.values()})
            for item in updates:
                row = targets[item.workout_id]
                if not item.load_audit or item.before is None or item.exercise_id != row["exercise_id"]:
                    raise ConnectionUnavailable("Missing calibration load provenance")
                audit = resolve(inventory, identities.get(item.exercise_id), Decimal(item.load_audit["calculated_kg"]))
                details = row["details"] or {}
                rule = details.get("performance")
                if rule and (rule["exercise_uuid"] != audit["exercise_uuid"] or
                             rule["kind"] != "weighted_repetitions" or rule["laterality"] != "bilateral"):
                    raise ConnectionUnavailable("Incompatible calibration prescription")
                history = details.setdefault("load_history", [])
                if audit != item.load_audit or audit["prescribed_kg"] != item.after or (
                    history and (history[-1]["exercise_uuid"] != audit["exercise_uuid"] or history[-1]["kind"] != audit["kind"])
                ):
                    raise ConnectionUnavailable("Calibration equipment changed")
                history.append(dict(audit, before_kg=item.before))
                cur.execute(
                    "UPDATE training_plan_workouts SET target_weight_kg=%s, details=%s WHERE id=%s",
                    (item.after, Jsonb(details), item.workout_id),
                )
