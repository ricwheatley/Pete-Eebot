"""Serialize policy edits and freeze rest in the owned plan transaction."""

from copy import deepcopy
from dataclasses import replace
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from pete_e.domain import rest_policy, schedule_rules
from pete_e.domain.command_target import current_target
from pete_e.infrastructure.equipment_repository import catalog


def read_policy(conn, profile_id, *, writing=False):
    target = current_target()
    if (
        type(profile_id) is not int
        or profile_id < 1
        or (target and target.profile_id != profile_id)
    ):
        raise ValueError("Exact profile required")
    with conn.cursor(row_factory=tuple_row) as cur:
        lock = "FOR UPDATE" if writing else "FOR SHARE"
        cur.execute(
            f"SELECT id FROM user_profiles WHERE id=%s AND is_active {lock}",
            (profile_id,),
        )
        if not cur.fetchone():
            raise ValueError("Active profile required")
        cur.execute(
            """SELECT revision, groups_map, overrides FROM profile_rest_policy
            WHERE profile_id=%s ORDER BY revision DESC LIMIT 1""",
            (profile_id,),
        )
        return cur.fetchone() or (0, {}, {})


def update_policy(pool, *, principal, profile_id, expected_revision, groups, overrides):
    if not principal or not principal.can_manage_profiles or current_target():
        raise PermissionError("Local profile management required")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("Invalid expected revision")
    groups, overrides = deepcopy((groups, overrides))
    rest_policy.validate(groups, overrides)
    with pool.connection() as conn:
        revision, previous, old_overrides = read_policy(conn, profile_id, writing=True)
        if expected_revision == revision - 1 and (groups, overrides) == (
            previous,
            old_overrides,
        ):
            return revision
        if expected_revision != revision:
            raise ValueError("Stale rest revision")
        with conn.cursor() as cur:
            cur.execute(
                "SELECT uuid FROM wger_exercise WHERE uuid=ANY(%s::uuid[]) FOR SHARE",
                (list(overrides),),
            )
            if cur.rowcount != len(overrides):
                raise ValueError("Unknown catalog UUID")
            cur.execute(
                """INSERT INTO profile_rest_policy(profile_id,revision,groups_map,overrides,actor)
                VALUES (%s,%s,%s,%s,%s)""",
                (
                    profile_id,
                    revision + 1,
                    Jsonb(groups),
                    Jsonb(overrides),
                    principal.actor_id,
                ),
            )
        return revision + 1


def freeze_rest(conn, profile_id, plan):
    ids = {
        w.exercise_id
        for week in plan.plan_weeks
        for w in week.workouts
        if w.exercise_id is not None
    }
    # Empty plans and notes without a prescription retain their original DML.
    if not ids and not any(
        w.is_cardio
        or (w.details or {}).get("session_type") == schedule_rules.STRETCH_SESSION_TYPE
        for week in plan.plan_weeks
        for w in week.workouts
    ):
        return plan
    revision, groups, overrides = read_policy(conn, profile_id)
    identities = catalog(conn, ids) if overrides else {}
    metadata = deepcopy(plan.metadata or {})
    weeks = []
    for week in plan.plan_weeks:
        workouts, decisions = [], []
        for ordinal, row in enumerate(week.workouts, 1):
            details = dict(row.details or {})
            if "rest_policy" in details:
                raise ValueError("Generated rest cannot be supplied")
            role = schedule_rules.classify_exercise(row.exercise_id)
            if details.get("session_type") == schedule_rules.STRETCH_SESSION_TYPE:
                group = "mobility"
            elif row.is_cardio or role == "cardio":
                group = "conditioning"
            else:
                group = details.pop("rest_group", role)
            if group != "other":
                identity = identities.get(row.exercise_id)
                seconds, source = rest_policy.resolve(
                    group, week.week_number, identity, groups, overrides
                )
                if seconds is not None:
                    policy = dict(
                        group=group, seconds=seconds, source=source, revision=revision
                    )
                    if source == "exercise":
                        policy["exercise_uuid"] = identity
                    row = replace(row, details={**details, "rest_policy": policy})
                    decisions.append(
                        dict(
                            policy,
                            ordinal=ordinal,
                            exercise_id=row.exercise_id,
                            day=row.day_of_week,
                        )
                    )
            workouts.append(row)
        if decisions:
            trace = metadata.setdefault("plan_decision_trace", {}).setdefault(
                str(week.week_number), []
            )
            if not trace:
                trace.append({"stage": "rest", "payload": {}})
            trace[-1]["payload"]["rest"] = decisions
        weeks.append(replace(week, workouts=tuple(workouts)))
    return replace(plan, metadata=metadata or plan.metadata, plan_weeks=tuple(weeks))
