"""Inventory writes serialize with generation and the provider's profile lease."""

from dataclasses import replace
from copy import deepcopy

from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from pete_e.domain.exercise_performance import ExercisePerformance
from pete_e.domain.performance_targets import snapshot, validate_target
from pete_e.domain.performance_display import sides
from pete_e.domain.command_target import current_target
from pete_e.domain.equipment import EquipmentError, resolve, validate_inventory


def read_inventory(conn, profile_id, *, writing=False):
    command = current_target()
    if (
        type(profile_id) is not int
        or profile_id < 1
        or (command and command.profile_id != profile_id)
    ):
        raise EquipmentError("Exact profile required")
    with conn.cursor(row_factory=tuple_row) as cur:
        lock = "FOR UPDATE" if writing else "FOR SHARE"
        cur.execute(
            f"SELECT id FROM user_profiles WHERE id=%s AND is_active {lock}",
            (profile_id,),
        )
        if not cur.fetchone():
            raise EquipmentError("Active profile required")
        cur.execute(
            "SELECT revision,inventory FROM profile_equipment WHERE profile_id=%s ORDER BY revision DESC LIMIT 1",
            (profile_id,),
        )
        return cur.fetchone() or (0, {})


def update_inventory(pool, *, principal, profile_id, expected_revision, inventory):
    if not principal or not principal.can_manage_profiles or current_target():
        raise PermissionError("Local profile management required")
    if type(expected_revision) is not int or expected_revision < 0:
        raise EquipmentError("Invalid expected revision")
    inventory = deepcopy(inventory)
    validate_inventory(inventory)
    with pool.connection() as conn:
        revision, current = read_inventory(conn, profile_id, writing=True)
        if expected_revision == revision - 1 and current == inventory:
            return revision
        if expected_revision != revision:
            raise EquipmentError("Stale equipment revision")
        with conn.cursor() as cur:
            cur.execute(
                "SELECT uuid FROM wger_exercise WHERE uuid=ANY(%s::uuid[]) FOR SHARE",
                (list(inventory),),
            )
            if cur.rowcount != len(inventory):
                raise EquipmentError("Unknown catalog UUID")
            cur.execute(
                """INSERT INTO profile_equipment(profile_id,revision,inventory,actor)
                          VALUES (%s,%s,%s,%s)""",
                (profile_id, revision + 1, Jsonb(inventory), principal.actor_id),
            )
        return revision + 1


def catalog(conn, ids):
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            "SELECT id,uuid::text FROM wger_exercise WHERE id=ANY(%s) FOR SHARE",
            (list(ids),),
        )
        return dict(cur.fetchall())


def reviewed_rules(conn, ids):
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            """SELECT e.id,m.exercise_uuid,m.kind,m.performance_unit,m.load_unit,
                m.laterality,m.repetition_interpretation,m.metadata_source
            FROM wger_exercise e JOIN exercise_performance_metadata m ON e.uuid=m.exercise_uuid
            WHERE e.id=ANY(%s) AND m.kind <> 'unknown' FOR SHARE""",
            (list(ids),),
        )
        return {key: ExercisePerformance(*fields) for key, *fields in cur.fetchall()}


def normalize_plan(conn, profile_id, plan, raw_plan):
    ids = {
        w.exercise_id
        for week in plan.plan_weeks
        for w in week.workouts
        if w.exercise_id is not None or w.target_weight_kg is not None
    }
    if not ids:
        return plan
    rules = reviewed_rules(conn, ids)
    # Check source numbers before the legacy mapper's permissive int coercion.
    for week in raw_plan["plan_weeks"]:
        for raw in week.get("workouts") or ():
            if raw.get("exercise_id") in rules and not raw.get("is_cardio"):
                for field in ("sets", "reps"):
                    value = raw.get(field)
                    if value is not None and type(value) is not int:
                        raise ValueError("Expected integer performance counts")
    if not rules and all(
        w.target_weight_kg is None
        and not ({"performance", "duration_seconds"} & (w.details or {}).keys())
        for week in plan.plan_weeks
        for w in week.workouts
    ):
        return plan
    inventory = read_inventory(conn, profile_id)
    identities = catalog(conn, ids)
    metadata = deepcopy(plan.metadata or {})
    weeks = []
    for week in plan.plan_weeks:
        workouts = []
        loads = []
        targets = []
        for row in week.workouts:
            details = dict(row.details or {})
            rule = rules.get(row.exercise_id)
            if row.is_cardio or details.get("session_type") == "stretch_routine":
                rule = None
            if rule:
                if (
                    details.get("generation_equipment_revision", inventory[0])
                    != inventory[0]
                ):
                    raise EquipmentError("Inventory changed during generation")
                expected = snapshot(rule)
                if details.setdefault("performance", expected) != expected:
                    raise ValueError("Changed exercise performance rule")
                validate_target(
                    details, row.sets, row.reps, row.target_weight_kg, row.percent_1rm
                )
                row = replace(row, details=details)
            elif (
                "performance" in details
                or "duration_seconds" in details
                and not row.is_cardio
            ):
                raise ValueError("Explicit exercise rule required")
            if row.target_weight_kg is not None and not (
                rule and row.target_weight_kg == 0
            ):
                audit = resolve(
                    inventory, identities.get(row.exercise_id), row.target_weight_kg
                )
                loads.append(
                    dict(
                        audit,
                        day=row.day_of_week,
                        exercise_id=row.exercise_id,
                        ordinal=len(workouts) + 1,
                    )
                )
                row = replace(
                    row,
                    target_weight_kg=audit["prescribed_kg"],
                    details={**(row.details or {}), "load_history": [audit]},
                )
            if rule:
                targets.append(
                    dict(
                        ordinal=len(workouts) + 1,
                        exercise_id=row.exercise_id,
                        day=row.day_of_week,
                        rule=expected,
                        sets=row.sets,
                        reps=row.reps,
                        duration_seconds=details.get("duration_seconds"),
                        external_load_kg=row.target_weight_kg,
                        sides=list(sides(expected)),
                    )
                )
            workouts.append(row)
        if loads or targets:
            trace = metadata.setdefault("plan_decision_trace", {}).setdefault(
                str(week.week_number), []
            )
            if not trace:
                trace.append({"stage": "equipment", "payload": {}})
            if loads:
                trace[-1]["payload"]["loads"] = loads
            if targets:
                trace[-1]["payload"]["performance_targets"] = targets
        weeks.append(replace(week, workouts=tuple(workouts)))
    return replace(plan, metadata=metadata, plan_weeks=tuple(weeks))


def calibration_load(conn, profile_id, updates):
    inventory = read_inventory(conn, profile_id)
    identities = catalog(conn, {item.exercise_id for item in updates})
    return [
        resolve(inventory, identities.get(item.exercise_id), item.after)
        for item in updates
    ]
