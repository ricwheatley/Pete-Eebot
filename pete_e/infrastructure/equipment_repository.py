"""Inventory writes serialize with generation and the provider's profile lease."""

from dataclasses import replace
from copy import deepcopy

from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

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


def normalize_plan(conn, profile_id, plan):
    ids = {
        w.exercise_id
        for week in plan.plan_weeks
        for w in week.workouts
        if w.target_weight_kg is not None
    }
    if not ids:
        return plan
    inventory = read_inventory(conn, profile_id)
    identities = catalog(conn, ids)
    metadata = deepcopy(plan.metadata or {})
    weeks = []
    for week in plan.plan_weeks:
        workouts = []
        loads = []
        for row in week.workouts:
            if row.target_weight_kg is not None:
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
            workouts.append(row)
        if loads:
            trace = metadata.setdefault("plan_decision_trace", {}).setdefault(
                str(week.week_number), []
            )
            if not trace:
                trace.append({"stage": "equipment", "payload": {}})
            trace[-1]["payload"]["loads"] = loads
        weeks.append(replace(week, workouts=tuple(workouts)))
    return replace(plan, metadata=metadata, plan_weeks=tuple(weeks))


def calibration_load(conn, profile_id, updates):
    inventory = read_inventory(conn, profile_id)
    identities = catalog(conn, {item.exercise_id for item in updates})
    return [
        resolve(inventory, identities.get(item.exercise_id), item.after)
        for item in updates
    ]
