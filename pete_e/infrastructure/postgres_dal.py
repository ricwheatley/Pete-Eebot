# pete_e/infrastructure/postgres_dal.py
"""
The single, consolidated Data Access Layer for all PostgreSQL interactions.
This class implements the DataAccessLayer interface and handles all database
reads, writes, and catalog management.
"""
from __future__ import annotations

from pete_e.domain.command_target import current_target, local_today
import json
import hashlib
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Json
from psycopg_pool import ConnectionPool

from pete_e.config import settings
from pete_e.infrastructure.db_conn import get_database_url
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.plan_persistence import (
    normalize_full_plan,
    write_full_plan,
    write_full_plan_for_profile,
)
from pete_e.domain import schedule_rules
from pete_e.domain.exercise_performance import ExercisePerformance
from pete_e.domain.repositories import PlanRepository

# --- Connection Pool Management ---
_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()
_PLAN_GENERATION_LOCK_KEY = 7041917001

_ASSISTANCE_METADATA_FLAG_BY_MAIN_LIFT = {
    schedule_rules.BENCH_ID: "eligible_bench_assistance",
    schedule_rules.SQUAT_ID: "eligible_squat_assistance",
    schedule_rules.OHP_ID: "eligible_ohp_assistance",
    schedule_rules.DEADLIFT_ID: "eligible_deadlift_assistance",
}

_EXERCISE_DIFFICULTY_INITIAL_CAP = 2
_EXERCISE_DIFFICULTY_MIN_COMPLETION_RATIO = 0.75
_EXERCISE_DIFFICULTY_FIRST_UNLOCK_DAYS = 365
_EXERCISE_DIFFICULTY_FIRST_UNLOCK_SESSIONS = 24
_EXERCISE_DIFFICULTY_NEXT_UNLOCK_DAYS = 56
_EXERCISE_DIFFICULTY_NEXT_UNLOCK_SESSIONS = 8


def _json_dumps_safe(value: Any) -> str:
    return json.dumps(value, default=str)


def _is_pool_closed(pool: ConnectionPool | None) -> bool:
    return getattr(pool, "closed", False) is True

def _create_pool() -> ConnectionPool:
    db_url = get_database_url()
    return ConnectionPool(conninfo=db_url, min_size=1, max_size=32)
    """Perform create pool."""

def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None or _is_pool_closed(_pool):
        with _pool_lock:
            if _pool is None or _is_pool_closed(_pool):
                _pool = _create_pool()
    return _pool
    """Perform get pool."""

# --- Data Access Layer ---
class PostgresDal(PlanRepository):
    """PostgreSQL implementation of the Data Access Layer."""

    def __init__(self, pool: Optional[ConnectionPool] = None):
        self._uses_shared_pool = pool is None
        self._pool = pool or get_pool()
        """Initialize this object."""

    @property
    def pool(self) -> ConnectionPool:
        if self._uses_shared_pool and _is_pool_closed(self._pool):
            self._pool = get_pool()
        return self._pool

    @pool.setter
    def pool(self, value: ConnectionPool) -> None:
        self._pool = value
        self._uses_shared_pool = False

    @contextmanager
    def _get_cursor(self, use_dict_row: bool = True):
        row_factory = dict_row if use_dict_row else None
        with self.pool.connection() as conn:
            cursor_factory = conn.cursor(row_factory=row_factory) if use_dict_row else conn.cursor()
            with cursor_factory as cur:
                if use_dict_row:
                    cur.row_factory = dict_row
                yield cur
        """Perform get cursor."""

    def connection(self):
        """Provide a context manager for a pooled database connection."""
        return self.pool.connection()
    
    def close(self) -> None:
        if self._uses_shared_pool:
            return
        if self.pool and not _is_pool_closed(self.pool):
            self.pool.close()
            log_utils.info("Database connection pool closed.")
        """Perform close."""

    @staticmethod
    def _core_pool_table_exists(cur) -> bool:
        cur.execute("SELECT to_regclass('public.core_pool');")
        row = cur.fetchone()
        if not row:
            return False
        return bool(row[0])
        """Perform core pool table exists."""

    @staticmethod
    def _programming_metadata_table_exists(cur) -> bool:
        cur.execute("SELECT to_regclass('public.exercise_programming_metadata');")
        row = cur.fetchone()
        if not row:
            return False
        return bool(row[0])
        """Perform programming metadata table exists."""

    @staticmethod
    def _difficulty_unlock_state_table_exists(cur) -> bool:
        cur.execute("SELECT to_regclass('public.exercise_difficulty_unlock_state');")
        row = cur.fetchone()
        if not row:
            return False
        return bool(row[0])
        """Perform difficulty unlock state table exists."""

    @contextmanager
    def hold_plan_generation_lock(self):
        """Serialize plan generation and export across processes."""

        if current_target() is not None:
            # The outer durable execution holds the non-expiring profile barrier.
            yield
            return

        with self.pool.connection() as conn:
            conn.autocommit = True
            with conn.cursor(row_factory=None) as cur:
                log_utils.info("Waiting for plan generation lock.")
                cur.execute("SELECT pg_advisory_lock(%s);", (_PLAN_GENERATION_LOCK_KEY,))
                log_utils.info("Plan generation lock acquired.")
                try:
                    yield
                finally:
                    cur.execute(
                        "SELECT pg_advisory_unlock(%s);",
                        (_PLAN_GENERATION_LOCK_KEY,),
                    )
                    log_utils.info("Plan generation lock released.")

    # ----------------------------------------------
    # --- Plan & Block Management ---
    # ----------------------------------------------
    def save_full_plan(self, plan_dict: Dict[str, Any]) -> int:
        if current_target() is not None:
            raise ValueError("Profile commands cannot persist null-owned plans")
        plan = normalize_full_plan(plan_dict)
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=None) as cur:
                try:
                    conn.autocommit = False
                    plan_id = write_full_plan(cur, plan)
                    conn.commit()
                    log_utils.info(
                        f"Persisted training plan {plan_id} starting {plan.start_date} spanning {plan.total_weeks} week(s)."
                    )
                    return plan_id
                except Exception:
                    conn.rollback()
                    raise
        """Perform save full plan."""

    def save_full_plan_for_profile(
        self,
        profile_id: int,
        plan_dict: Dict[str, Any],
    ) -> int:
        """Atomically replace only one persisted profile's active plan."""

        self._require_profile_id(profile_id)
        target = current_target()
        if target is not None and profile_id != target.profile_id:
            raise ValueError("Command cannot write another profile's plan")
        plan = normalize_full_plan(plan_dict)
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=None) as cur:
                try:
                    conn.autocommit = False
                    plan_id = write_full_plan_for_profile(cur, plan, profile_id)
                    if target is not None:
                        cur.execute("UPDATE training_plans SET command_target_id=%s WHERE id=%s AND profile_id=%s", (target.id, plan_id, profile_id))
                    conn.commit()
                    log_utils.info(
                        "Persisted training plan "
                        f"{plan_id} for profile {profile_id} starting "
                        f"{plan.start_date} spanning {plan.total_weeks} week(s)."
                    )
                    return plan_id
                except Exception:
                    conn.rollback()
                    raise

    @staticmethod
    def _require_profile_id(profile_id: object) -> int:
        if (
            not isinstance(profile_id, int)
            or isinstance(profile_id, bool)
            or profile_id < 1
        ):
            raise ValueError("profile_id must be a positive persisted profile ID")
        PostgresDal._check_command_profile(profile_id)
        return profile_id

    @staticmethod
    def _check_command_profile(profile_id: object) -> None:
        command = current_target()
        if command is not None and command.profile_id != profile_id:
            raise ValueError("Profile is outside the command target")

    def get_assistance_pool_for(self, main_lift_id: int) -> List[int]:
        cap_state = self.get_exercise_difficulty_cap()
        max_difficulty = int(cap_state.get("current_cap", _EXERCISE_DIFFICULTY_INITIAL_CAP))
        return [
            int(candidate["exercise_id"])
            for candidate in self.get_assistance_candidates_for(
                main_lift_id,
                max_difficulty=max_difficulty,
            )
        ]
        """Perform get assistance pool for."""

    def get_assistance_candidates_for(
        self,
        main_lift_id: int,
        *,
        max_difficulty: int,
    ) -> List[Dict[str, Any]]:
        role_column = _ASSISTANCE_METADATA_FLAG_BY_MAIN_LIFT.get(main_lift_id)
        if role_column is None:
            return []
        max_difficulty = max(1, min(10, int(max_difficulty)))
        with self._get_cursor(use_dict_row=False) as cur:
            if not self._programming_metadata_table_exists(cur):
                return self._default_assistance_candidates(main_lift_id, max_difficulty)

        query = (
            sql.SQL(
                """
                SELECT exercise_id, difficulty
                FROM exercise_programming_metadata
                WHERE {role_column} = true
                  AND difficulty BETWEEN 1 AND %s
                ORDER BY difficulty, exercise_id
                """
            ).format(role_column=sql.Identifier(role_column))
        )
        with self._get_cursor(use_dict_row=True) as cur:
            cur.execute(query, (max_difficulty,))
            rows = cur.fetchall()
        candidates = [
            {"exercise_id": int(row["exercise_id"]), "difficulty": int(row["difficulty"])}
            for row in rows
        ]
        if candidates:
            return candidates
        log_utils.warn(
            "No metadata-rated assistance candidates for "
            f"main_lift_id={main_lift_id} at difficulty cap {max_difficulty}; "
            "falling back to curated defaults."
        )
        return self._default_assistance_candidates(main_lift_id, max_difficulty)
        """Perform get assistance candidates for."""

    def get_core_pool_ids(self) -> List[int]:
        cap_state = self.get_exercise_difficulty_cap()
        max_difficulty = int(cap_state.get("current_cap", _EXERCISE_DIFFICULTY_INITIAL_CAP))
        return [
            int(candidate["exercise_id"])
            for candidate in self.get_core_candidates(max_difficulty=max_difficulty)
        ]
        """Perform get core pool ids."""

    def get_core_candidates(self, *, max_difficulty: int) -> List[Dict[str, Any]]:
        max_difficulty = max(1, min(10, int(max_difficulty)))
        with self._get_cursor(use_dict_row=False) as cur:
            if not self._programming_metadata_table_exists(cur):
                return self._default_core_candidates(max_difficulty)

        query = """
            SELECT exercise_id, difficulty
            FROM exercise_programming_metadata
            WHERE eligible_core = true
              AND difficulty BETWEEN 1 AND %s
            ORDER BY difficulty, exercise_id
        """
        with self._get_cursor(use_dict_row=True) as cur:
            cur.execute(query, (max_difficulty,))
            rows = cur.fetchall()
        candidates = [
            {"exercise_id": int(row["exercise_id"]), "difficulty": int(row["difficulty"])}
            for row in rows
        ]
        if candidates:
            return candidates
        log_utils.warn(
            "No metadata-rated core candidates at difficulty cap "
            f"{max_difficulty}; falling back to curated defaults."
        )
        return self._default_core_candidates(max_difficulty)
        """Perform get core candidates."""

    def _default_assistance_candidates(
        self,
        main_lift_id: int,
        max_difficulty: int,
    ) -> List[Dict[str, Any]]:
        candidates = [
            item
            for item in schedule_rules.default_assistance_candidates_for(main_lift_id)
            if item["difficulty"] <= max_difficulty
        ]
        if candidates:
            return candidates
        return schedule_rules.default_assistance_candidates_for(main_lift_id)
        """Perform default assistance candidates."""

    def _default_core_candidates(self, max_difficulty: int) -> List[Dict[str, Any]]:
        candidates = [
            item
            for item in schedule_rules.default_core_candidates()
            if item["difficulty"] <= max_difficulty
        ]
        if candidates:
            return candidates
        return schedule_rules.default_core_candidates()
        """Perform default core candidates."""

    def get_exercise_difficulty_cap(
        self, as_of_date: date | None = None, *, profile_id: int | None = None
    ) -> Dict[str, Any]:
        """Select reported-completion grants for the exact persisted profile."""
        if profile_id is not None:
            self._require_profile_id(profile_id)
            from pete_e.infrastructure.strength_completion_repository import (
                StrengthCompletionRepository,
            )

            return StrengthCompletionRepository(self.pool).difficulty(
                profile_id, as_of_date=as_of_date
            )
        return {
            "current_cap": _EXERCISE_DIFFICULTY_INITIAL_CAP,
            "profile_id": profile_id,
            "source": "scoped_initial_cap",
            "evidence": {
                "available": False,
                "status": "unavailable",
                "reason": "prescription_completion_linkage_unavailable",
            },
        }

    def _exercise_difficulty_evidence(
        self,
        *,
        as_of_date: date,
        current_cap: int,
        last_unlocked_at: datetime | None,
    ) -> Dict[str, Any]:
        window_start = as_of_date - timedelta(weeks=26)
        window_end = as_of_date - timedelta(days=1)
        comparison_cap = min(current_cap, 2) if current_cap < 3 else current_cap

        with self._get_cursor(use_dict_row=True) as cur:
            cur.execute("SELECT MIN(date) AS first_log_date FROM wger_logs;")
            first_log_row = cur.fetchone() or {}
            first_log_date = first_log_row.get("first_log_date")

            cur.execute(
                """
                WITH planned AS (
                    SELECT
                        (tp.start_date + (((tw.week_number - 1) * 7) + (tpw.day_of_week - 1)))::date AS workout_date,
                        tpw.exercise_id,
                        COALESCE(tpw.programmed_difficulty, epm.difficulty) AS difficulty
                    FROM training_plan_workouts tpw
                    JOIN training_plan_weeks tw ON tw.id = tpw.week_id
                    JOIN training_plans tp ON tp.id = tw.plan_id
                    JOIN exercise_programming_metadata epm ON epm.exercise_id = tpw.exercise_id
                    WHERE tpw.exercise_id IS NOT NULL
                      AND (
                          epm.eligible_core
                          OR epm.eligible_bench_assistance
                          OR epm.eligible_squat_assistance
                          OR epm.eligible_ohp_assistance
                          OR epm.eligible_deadlift_assistance
                      )
                )
                SELECT
                    COUNT(*) FILTER (
                        WHERE workout_date BETWEEN %s AND %s
                          AND difficulty BETWEEN 1 AND %s
                    )::int AS planned_sessions,
                    COUNT(*) FILTER (
                        WHERE workout_date BETWEEN %s AND %s
                          AND difficulty BETWEEN 1 AND %s
                          AND EXISTS (
                              SELECT 1
                              FROM wger_logs wl
                              WHERE wl.date = planned.workout_date
                                AND wl.exercise_id = planned.exercise_id
                          )
                    )::int AS completed_sessions,
                    COUNT(*) FILTER (
                        WHERE workout_date BETWEEN %s AND %s
                          AND difficulty = %s
                          AND EXISTS (
                              SELECT 1
                              FROM wger_logs wl
                              WHERE wl.date = planned.workout_date
                                AND wl.exercise_id = planned.exercise_id
                          )
                    )::int AS completed_sessions_at_current_cap
                FROM planned;
                """,
                (
                    window_start,
                    window_end,
                    comparison_cap,
                    window_start,
                    window_end,
                    comparison_cap,
                    window_start,
                    window_end,
                    current_cap,
                ),
            )
            completion_row = cur.fetchone() or {}

            cur.execute(
                """
                SELECT
                    wl.exercise_id,
                    wl.date,
                    SUM(wl.reps)::float AS total_reps,
                    SUM(COALESCE(wl.weight_kg, 0) * wl.reps)::float AS total_volume
                FROM wger_logs wl
                JOIN exercise_programming_metadata epm ON epm.exercise_id = wl.exercise_id
                WHERE wl.date BETWEEN %s AND %s
                  AND epm.difficulty BETWEEN 1 AND %s
                  AND (
                      epm.eligible_core
                      OR epm.eligible_bench_assistance
                      OR epm.eligible_squat_assistance
                      OR epm.eligible_ohp_assistance
                      OR epm.eligible_deadlift_assistance
                  )
                GROUP BY wl.exercise_id, wl.date
                ORDER BY wl.exercise_id, wl.date;
                """,
                (window_start, window_end, comparison_cap),
            )
            progress_rows = cur.fetchall()

        planned_sessions = int(completion_row.get("planned_sessions") or 0)
        completed_sessions = int(completion_row.get("completed_sessions") or 0)
        completed_current_cap = int(
            completion_row.get("completed_sessions_at_current_cap") or 0
        )
        completion_ratio = (
            completed_sessions / planned_sessions
            if planned_sessions > 0
            else 0.0
        )
        nondeclining_count = self._nondeclining_exercise_count(progress_rows)
        history_days = (
            (as_of_date - first_log_date).days
            if isinstance(first_log_date, date)
            else 0
        )
        if last_unlocked_at is None:
            days_since_last_unlock = 999999
        else:
            days_since_last_unlock = max(
                0,
                (as_of_date - last_unlocked_at.date()).days,
            )

        return {
            "as_of_date": as_of_date.isoformat(),
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "first_strength_log_date": first_log_date.isoformat()
            if isinstance(first_log_date, date)
            else None,
            "strength_history_days": history_days,
            "planned_sessions": planned_sessions,
            "completed_sessions": completed_sessions,
            "completion_ratio": round(completion_ratio, 3),
            "nondeclining_exercise_count": nondeclining_count,
            "completed_sessions_at_current_cap": completed_current_cap,
            "days_since_last_unlock": days_since_last_unlock,
        }
        """Perform exercise difficulty evidence."""

    def _nondeclining_exercise_count(self, rows: List[Dict[str, Any]]) -> int:
        by_exercise: Dict[int, List[Dict[str, Any]]] = {}
        for row in rows:
            exercise_id = row.get("exercise_id")
            if exercise_id is None:
                continue
            by_exercise.setdefault(int(exercise_id), []).append(row)

        count = 0
        for exercise_rows in by_exercise.values():
            if len(exercise_rows) < 2:
                continue
            first = exercise_rows[0]
            last = exercise_rows[-1]
            first_volume = float(first.get("total_volume") or 0.0)
            last_volume = float(last.get("total_volume") or 0.0)
            first_reps = float(first.get("total_reps") or 0.0)
            last_reps = float(last.get("total_reps") or 0.0)
            if max(first_volume, last_volume) > 0:
                if last_volume >= first_volume:
                    count += 1
            elif last_reps >= first_reps:
                count += 1
        return count
        """Perform nondeclining exercise count."""

    def _next_exercise_difficulty_cap(
        self,
        current_cap: int,
        evidence: Dict[str, Any],
    ) -> int:
        completion_ratio = float(evidence.get("completion_ratio") or 0.0)
        if current_cap < 3:
            if (
                int(evidence.get("strength_history_days") or 0)
                >= _EXERCISE_DIFFICULTY_FIRST_UNLOCK_DAYS
                and int(evidence.get("completed_sessions") or 0)
                >= _EXERCISE_DIFFICULTY_FIRST_UNLOCK_SESSIONS
                and completion_ratio >= _EXERCISE_DIFFICULTY_MIN_COMPLETION_RATIO
                and int(evidence.get("nondeclining_exercise_count") or 0) >= 3
            ):
                return 3
            return current_cap

        if current_cap >= 10:
            return current_cap

        if (
            int(evidence.get("days_since_last_unlock") or 0)
            >= _EXERCISE_DIFFICULTY_NEXT_UNLOCK_DAYS
            and int(evidence.get("completed_sessions_at_current_cap") or 0)
            >= _EXERCISE_DIFFICULTY_NEXT_UNLOCK_SESSIONS
            and completion_ratio >= _EXERCISE_DIFFICULTY_MIN_COMPLETION_RATIO
        ):
            return current_cap + 1
        return current_cap
        """Perform next exercise difficulty cap."""

    def create_block_and_plan(self, start_date: date, weeks: int = 4) -> Tuple[int, List[int]]:
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=None) as cur:
                try:
                    conn.autocommit = False
                    cur.execute(
                        "UPDATE training_plans SET is_active = false "
                        "WHERE is_active = true AND profile_id IS NULL;"
                    )
                    cur.execute("INSERT INTO training_plans(start_date, weeks, is_active) VALUES (%s, %s, true) RETURNING id;", (start_date, weeks))
                    plan_id = cur.fetchone()[0]
                    week_ids: List[int] = []
                    for w in range(1, weeks + 1):
                        cur.execute("INSERT INTO training_plan_weeks(plan_id, week_number) VALUES (%s, %s) RETURNING id;", (plan_id, w))
                        week_ids.append(cur.fetchone()[0])
                    conn.commit()
                    return plan_id, week_ids
                except Exception:
                    conn.rollback()
                    raise
        """Perform create block and plan."""

    def insert_workout(self, **kwargs) -> None:
        sql = "INSERT INTO training_plan_workouts (week_id, day_of_week, exercise_id, sets, baseline_sets, reps, rir, baseline_rir, percent_1rm, target_weight_kg, scheduled_time, is_cardio, comment, optional, recovery_focused, details, programmed_difficulty) VALUES (%(week_id)s, %(day_of_week)s, %(exercise_id)s, %(sets)s, %(sets)s, %(reps)s, %(rir_cue)s, %(rir_cue)s, %(percent_1rm)s, %(target_weight_kg)s, %(scheduled_time)s, %(is_cardio)s, %(comment)s, %(optional)s, %(recovery_focused)s, %(details)s, %(programmed_difficulty)s);"
        kwargs.setdefault("programmed_difficulty", None)
        with self._get_cursor() as cur:
            cur.execute(sql, kwargs)
        """Perform insert workout."""

    def get_active_plan(self) -> Optional[Dict[str, Any]]:
        """Return only the active null-profile legacy plan."""
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")

        return self._get_single_active_plan(
            "profile_id IS NULL",
            (),
            lane="legacy",
        )

    def get_active_plan_for_profile(
        self,
        profile_id: int,
    ) -> Optional[Dict[str, Any]]:
        """Return only the active plan owned by exactly one profile."""

        self._require_profile_id(profile_id)
        return self._get_single_active_plan(
            "profile_id = %s",
            (profile_id,),
            lane=f"profile {profile_id}",
        )

    def get_plan_owner(self, plan_id: int) -> Dict[str, Any] | None:
        """Return only the ownership key required by internal readiness routing."""

        with self._get_cursor() as cur:
            cur.execute(
                "SELECT profile_id FROM training_plans WHERE id = %s LIMIT 1;",
                (plan_id,),
            )
            row = cur.fetchone()
        return {"profile_id": row.get("profile_id")} if isinstance(row, dict) else None

    def _get_single_active_plan(
        self,
        ownership_predicate: str,
        params: tuple[object, ...],
        *,
        lane: str,
    ) -> Optional[Dict[str, Any]]:
        query = f"""
            SELECT *
            FROM training_plans
            WHERE is_active = true
              AND {ownership_predicate}
            ORDER BY id DESC
        """
        with self._get_cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall()
        if len(rows) > 1:
            raise RuntimeError(f"multiple active training plans exist in the {lane} lane")
        return rows[0] if rows else None

    def get_effective_active_plan_for_profile(
        self,
        profile_id: int,
    ) -> Optional[Dict[str, Any]]:
        """Prefer one profile's plan, with whole-plan legacy fallback."""

        self._require_profile_id(profile_id)
        owned = self.get_active_plan_for_profile(profile_id)
        lifecycle = self._get_active_strength_plan_link(profile_id)
        if lifecycle is not None:
            if owned is None:
                raise RuntimeError(
                    f"active strength episode {lifecycle['episode_id']} has no "
                    f"active plan for profile {profile_id}"
                )
            linked_plan_id = lifecycle.get("generated_training_plan_id")
            if linked_plan_id is None or int(linked_plan_id) != int(owned["id"]):
                raise RuntimeError(
                    f"active plan {owned['id']} for profile {profile_id} does not "
                    "match the active strength episode stage"
                )
        if owned is not None:
            return owned
        if current_target() is not None:
            return None
        return self.get_active_plan()

    def get_default_profile_id(self) -> int | None:
        """Return the persisted active default profile, if one exists."""

        target = current_target()
        if target is not None:
            return target.profile_id

        with self._get_cursor(use_dict_row=False) as cur:
            cur.execute(
                """
                SELECT id
                FROM user_profiles
                WHERE is_default = true AND is_active = true
                ORDER BY id
                """
            )
            rows = cur.fetchall()
        if len(rows) > 1:
            raise RuntimeError("multiple active default profiles exist")
        return int(rows[0][0]) if rows else None

    def get_effective_active_plan_for_default_profile(
        self,
    ) -> Optional[Dict[str, Any]]:
        """Resolve the trusted operator default profile, or use legacy only."""

        profile_id = self.get_default_profile_id()
        if profile_id is None:
            return self.get_active_plan()
        return self.get_effective_active_plan_for_profile(profile_id)

    def _get_active_strength_plan_link(
        self,
        profile_id: int,
    ) -> Dict[str, Any] | None:
        with self._get_cursor() as cur:
            cur.execute(
                """
                SELECT
                    episode.id AS episode_id,
                    stage.id AS stage_id,
                    stage.generated_training_plan_id
                FROM strength_programme_episodes AS episode
                LEFT JOIN strength_episode_stages AS stage
                  ON stage.episode_id = episode.id
                 AND stage.status = 'active'
                WHERE episode.profile_id = %s
                  AND episode.status = 'active'
                ORDER BY episode.id, stage.id
                """,
                (profile_id,),
            )
            rows = cur.fetchall()
        if len(rows) > 1:
            raise RuntimeError(
                f"profile {profile_id} has ambiguous active strength lifecycle state"
            )
        return rows[0] if rows else None

    def get_plan_week_reference(self, week_start: date) -> Optional[Dict[str, Any]]:
        """Resolve an existing stored plan week without changing plan state."""

        sql = """
            SELECT
                tp.id AS plan_id,
                tp.start_date AS plan_start_date,
                tp.weeks,
                tp.is_active,
                tw.id AS week_id,
                tw.week_number,
                (tp.start_date + ((tw.week_number - 1) * INTERVAL '7 days'))::date AS week_start
            FROM training_plans tp
            JOIN training_plan_weeks tw ON tw.plan_id = tp.id
            WHERE (tp.start_date + ((tw.week_number - 1) * INTERVAL '7 days'))::date = %s
              AND tp.profile_id IS NULL
            ORDER BY tp.is_active DESC, tp.id DESC
            LIMIT 1;
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (week_start,))
            return cur.fetchone()

    def get_plan_week_reference_for_profile(
        self,
        profile_id: int,
        week_start: date,
    ) -> Optional[Dict[str, Any]]:
        """Resolve an exact week from the profile's effective active plan."""

        plan = self.get_effective_active_plan_for_profile(profile_id)
        if plan is None:
            return None
        sql = """
            SELECT
                tp.id AS plan_id,
                tp.start_date AS plan_start_date,
                tp.weeks,
                tp.is_active,
                tw.id AS week_id,
                tw.week_number,
                (tp.start_date + ((tw.week_number - 1) * INTERVAL '7 days'))::date AS week_start
            FROM training_plans tp
            JOIN training_plan_weeks tw ON tw.plan_id = tp.id
            WHERE tp.id = %s
              AND (tp.start_date + ((tw.week_number - 1) * INTERVAL '7 days'))::date = %s
            ORDER BY tw.week_number
            LIMIT 1;
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (int(plan["id"]), week_start))
            return cur.fetchone()

    def get_plan_week_rows(self, plan_id: int, week_number: int) -> List[Dict[str, Any]]:
        main_lift_ids = ", ".join(str(exercise_id) for exercise_id in schedule_rules.MAIN_LIFT_IDS)
        sql = f"""
            SELECT
                tpw.*,
                tw.week_number,
                tw.is_test,
                tp.profile_id AS plan_profile_id,
                (tp.start_date + ((tw.week_number - 1) * INTERVAL '7 days'))::date
                    AS week_start,
                ex.name AS exercise_name
            FROM training_plan_workouts tpw
            JOIN training_plan_weeks tw ON tw.id = tpw.week_id
            JOIN training_plans tp ON tp.id = tw.plan_id
            LEFT JOIN wger_exercise ex ON ex.id = tpw.exercise_id
            WHERE tw.plan_id = %s
              AND tw.week_number = %s
            ORDER BY
                tpw.day_of_week,
                COALESCE(
                    (tpw.details ->> 'sequence_order')::int,
                    CASE
                        WHEN tpw.is_cardio THEN 15
                        WHEN tpw.exercise_id IN ({main_lift_ids}) THEN 20
                        ELSE 25
                    END
                ),
                tpw.scheduled_time NULLS LAST,
                tpw.id;
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (plan_id, week_number))
            return cur.fetchall()
        """Perform get plan week rows."""

    def get_plan_decision_trace(self, plan_id: int, week_number: int) -> List[Dict[str, Any]]:
        with self._get_cursor(use_dict_row=True) as cur:
            cur.execute("SELECT metadata FROM training_plans WHERE id = %s;", (plan_id,))
            row = cur.fetchone() or {}
        metadata = row.get("metadata") if isinstance(row, dict) else None
        return self._decision_trace_from_metadata(metadata, week_number)
        """Perform get plan decision trace."""

    def get_plan_decision_trace_for_profile(
        self,
        profile_id: int | None,
        plan_id: int,
        week_number: int,
    ) -> List[Dict[str, Any]] | None:
        """Return a trace only through persisted plan ownership or safe legacy fallback."""

        if profile_id is None:
            query = """
                SELECT candidate.metadata
                FROM training_plans AS candidate
                WHERE candidate.id = %s
                  AND candidate.profile_id IS NULL
                  AND candidate.is_active = true
                  AND (
                      SELECT count(*)
                      FROM training_plans AS active_legacy
                      WHERE active_legacy.profile_id IS NULL
                        AND active_legacy.is_active = true
                  ) = 1
            """
            params: tuple[object, ...] = (plan_id,)
        else:
            self._require_profile_id(profile_id)
            query = """
                SELECT candidate.metadata
                FROM training_plans AS candidate
                WHERE candidate.id = %s
                  AND (
                      candidate.profile_id = %s
                      OR (
                          candidate.profile_id IS NULL
                          AND candidate.is_active = true
                          AND NOT EXISTS (
                              SELECT 1
                              FROM training_plans AS owned_active
                              WHERE owned_active.profile_id = %s
                                AND owned_active.is_active = true
                          )
                          AND NOT EXISTS (
                              SELECT 1
                              FROM strength_programme_episodes AS episode
                              WHERE episode.profile_id = %s
                                AND episode.status = 'active'
                          )
                          AND (
                              SELECT count(*)
                              FROM training_plans AS active_legacy
                              WHERE active_legacy.profile_id IS NULL
                                AND active_legacy.is_active = true
                          ) = 1
                      )
                  )
            """
            params = (plan_id, profile_id, profile_id, profile_id)

        with self._get_cursor(use_dict_row=True) as cur:
            cur.execute(query, params)
            row = cur.fetchone()
        if not isinstance(row, dict):
            return None
        return self._decision_trace_from_metadata(row.get("metadata"), week_number)

    @staticmethod
    def _decision_trace_from_metadata(
        metadata: object,
        week_number: int,
    ) -> List[Dict[str, Any]]:
        if not isinstance(metadata, dict):
            return []
        trace_by_week = metadata.get("plan_decision_trace")
        if not isinstance(trace_by_week, dict):
            return []
        traces = trace_by_week.get(str(week_number)) or trace_by_week.get(week_number)
        if not isinstance(traces, list):
            return []
        return [item for item in traces if isinstance(item, dict)]

    def _preview_rows(self, active, start, *, days):
        """Read only the selected active plan and exact prescription dates.

        Historical sp_plan_for_* functions return later weeks too and omit
        structured instructions. Keep their leading columns for consumers.
        """
        if active is None:
            return [], []
        with self._get_cursor(use_dict_row=False) as cur:
            cur.execute(
                """
                SELECT p.start_date + (w.week_number-1)*7 + r.day_of_week-1 AS workout_date,
                       r.day_of_week, r.scheduled_time,
                       COALESCE(r.details->>'display_name', NULLIF(r.comment,''), e.name,
                                'Planned session') AS exercise_name,
                       r.sets, r.reps, r.target_weight_kg, r.programmed_difficulty,
                       r.details, r.is_cardio, r.exercise_id, r.optional
                FROM training_plans p
                JOIN training_plan_weeks w ON w.plan_id=p.id
                JOIN training_plan_workouts r ON r.week_id=w.id
                LEFT JOIN wger_exercise e ON e.id=r.exercise_id
                WHERE p.id=%s AND p.is_active AND p.profile_id IS NOT DISTINCT FROM %s
                  AND p.start_date + (w.week_number-1)*7 + r.day_of_week-1 BETWEEN %s AND %s
                ORDER BY workout_date,
                         COALESCE((r.details->>'sequence_order')::int, CASE WHEN r.is_cardio THEN 15 ELSE 20 END),
                         r.scheduled_time, r.id
                """,
                (active["id"], active["profile_id"], start, start + timedelta(days=days - 1)),
            )
            columns = [column.name for column in cur.description]
            rows = cur.fetchall()
        if days == 1:
            return columns[:1] + columns[2:], [row[:1] + row[2:] for row in rows]
        return columns, rows

    def get_plan_for_day(self, target_date: date) -> Tuple[List[str], List[Tuple[Any, ...]]]:
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        return self._preview_rows(self.get_active_plan(), target_date, days=1)
        """Perform get plan for day."""

    def get_plan_for_week(self, start_date: date) -> Tuple[List[str], List[Tuple[Any, ...]]]:
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        return self._preview_rows(self.get_active_plan(), start_date, days=7)
        """Perform get plan for week."""

    def get_plan_for_day_for_profile(
        self,
        profile_id: int,
        target_date: date,
    ) -> Tuple[List[str], List[Tuple[Any, ...]]]:
        self._require_profile_id(profile_id)
        active = self.get_effective_active_plan_for_profile(profile_id)
        return self._preview_rows(active, target_date, days=1)

    def get_plan_for_week_for_profile(
        self,
        profile_id: int,
        start_date: date,
    ) -> Tuple[List[str], List[Tuple[Any, ...]]]:
        self._require_profile_id(profile_id)
        active = self.get_effective_active_plan_for_profile(profile_id)
        return self._preview_rows(active, start_date, days=7)

    def get_week_ids_for_plan(self, plan_id: int) -> Dict[int, int]:
        sql = "SELECT id, week_number FROM training_plan_weeks WHERE plan_id = %s;"
        out: Dict[int, int] = {}
        with self._get_cursor() as cur:
            cur.execute(sql, (plan_id,))
            for r in cur.fetchall():
                out[r["week_number"]] = r["id"]
        return out
        """Perform get week ids for plan."""

    def find_plan_by_start_date(self, start_date: date) -> Optional[Dict[str, Any]]:
        sql = """
            SELECT *
            FROM training_plans
            WHERE start_date = %s AND profile_id IS NULL
            ORDER BY id DESC
            LIMIT 1;
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (start_date,))
            return cur.fetchone()
        """Perform find plan by start date."""

    def find_plan_by_start_date_for_profile(
        self,
        profile_id: int,
        start_date: date,
    ) -> Optional[Dict[str, Any]]:
        self._require_profile_id(profile_id)
        sql = """
            SELECT *
            FROM training_plans
            WHERE start_date = %s
              AND (profile_id = %s OR profile_id IS NULL)
            ORDER BY (profile_id = %s) DESC NULLS LAST, id DESC
            LIMIT 1;
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (start_date, profile_id, profile_id))
            return cur.fetchone()

    def has_any_plan(self) -> bool:
        with self._get_cursor(use_dict_row=False) as cur:
            cur.execute("SELECT EXISTS (SELECT 1 FROM training_plans);")
            row = cur.fetchone()
            return bool(row[0]) if row else False
        """Perform has any plan."""

    def update_workout_targets(self, updates: List[Dict[str, Any]]) -> None:
        if not updates:
            return
        payload = [
            (item.get("target_weight_kg"), item.get("workout_id"))
            for item in updates
            if item.get("workout_id") is not None
        ]
        if not payload:
            return
        with self._get_cursor() as cur:
            cur.executemany(
                "UPDATE training_plan_workouts SET target_weight_kg = %s WHERE id = %s",
                payload,
            )
        """Perform update workout targets."""

    def apply_plan_adjustment(
        self,
        *,
        plan_id: int,
        week_number: int,
        week_start_date: date,
        policy_version: str,
        source_data_hash: str,
        baseline_prescription_hash: str,
        set_multiplier: float,
        rir_increment: int,
        source_summary: Dict[str, Any],
        decision_payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Atomically apply a readiness decision from immutable workout baselines."""

        with self.pool.connection() as conn:
            with conn.transaction():
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        """
                        SELECT tw.id
                        FROM training_plan_weeks tw
                        WHERE tw.plan_id = %s AND tw.week_number = %s
                        FOR UPDATE OF tw;
                        """,
                        (plan_id, week_number),
                    )
                    week = cur.fetchone()
                    if not week:
                        raise ValueError(
                            f"plan {plan_id} does not contain week {week_number}"
                        )
                    week_id = int(week["id"])

                    cur.execute(
                        """
                        INSERT INTO plan_readiness_adjustments (
                            plan_id,
                            week_id,
                            week_number,
                            week_start_date,
                            policy_version,
                            source_data_hash,
                            baseline_prescription_hash,
                            set_multiplier,
                            rir_increment,
                            source_summary,
                            decision_json
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (
                            plan_id,
                            week_id,
                            policy_version,
                            source_data_hash,
                            baseline_prescription_hash
                        ) DO NOTHING
                        RETURNING id;
                        """,
                        (
                            plan_id,
                            week_id,
                            week_number,
                            week_start_date,
                            policy_version,
                            source_data_hash,
                            baseline_prescription_hash,
                            set_multiplier,
                            rir_increment,
                            Json(source_summary, dumps=_json_dumps_safe),
                            Json(decision_payload, dumps=_json_dumps_safe),
                        ),
                    )
                    inserted = cur.fetchone()
                    created = inserted is not None
                    if inserted is None:
                        cur.execute(
                            """
                            SELECT id
                            FROM plan_readiness_adjustments
                            WHERE plan_id = %s
                              AND week_id = %s
                              AND policy_version = %s
                              AND source_data_hash = %s
                              AND baseline_prescription_hash = %s;
                            """,
                            (
                                plan_id,
                                week_id,
                                policy_version,
                                source_data_hash,
                                baseline_prescription_hash,
                            ),
                        )
                        inserted = cur.fetchone()
                    if inserted is None:  # pragma: no cover - protected by lock and constraint
                        raise RuntimeError("failed to resolve readiness adjustment ledger row")
                    adjustment_id = int(inserted["id"])

                    cur.execute(
                        """
                        UPDATE training_plan_workouts
                        SET
                            sets = GREATEST(1, ROUND(baseline_sets * %s)::int),
                            rir = CASE
                                WHEN baseline_rir IS NULL AND %s = 0 THEN NULL
                                WHEN baseline_rir IS NULL THEN %s
                                ELSE baseline_rir + %s
                            END
                        WHERE week_id = %s
                          AND is_cardio = false
                          AND baseline_sets > 0;
                        """,
                        (
                            set_multiplier,
                            rir_increment,
                            rir_increment,
                            rir_increment,
                            week_id,
                        ),
                    )
                    cur.execute(
                        """
                        SELECT
                            id AS workout_id,
                            baseline_sets,
                            sets AS effective_sets,
                            baseline_rir,
                            rir AS effective_rir
                        FROM training_plan_workouts
                        WHERE week_id = %s
                          AND is_cardio = false
                          AND baseline_sets > 0
                        ORDER BY id;
                        """,
                        (week_id,),
                    )
                    result_snapshot = cur.fetchall()
                    cur.execute(
                        """
                        UPDATE plan_readiness_adjustments
                        SET result_snapshot = %s
                        WHERE id = %s;
                        """,
                        (
                            Json(result_snapshot, dumps=_json_dumps_safe),
                            adjustment_id,
                        ),
                    )
                    cur.execute(
                        """
                        UPDATE training_plan_weeks
                        SET effective_readiness_adjustment_id = %s
                        WHERE id = %s;
                        """,
                        (adjustment_id, week_id),
                    )

        log_utils.info(
            f"Applied readiness adjustment {adjustment_id} to plan {plan_id}, week {week_number}."
        )
        return {"adjustment_id": adjustment_id, "created": created}

    def apply_plan_backoff(
        self,
        week_start_date: date,
        set_multiplier: float,
        rir_increment: int,
    ) -> None:
        """Compatibility wrapper using a stable legacy adjustment identity."""

        with self._get_cursor() as cur:
            cur.execute(
                """
                SELECT id, start_date, weeks
                FROM training_plans
                WHERE is_active = true
                  AND profile_id IS NULL
                ORDER BY id DESC
                LIMIT 1;
                """
            )
            plan = cur.fetchone()
            if not plan:
                cur.execute(
                    """
                    SELECT id, start_date, weeks
                    FROM training_plans
                    WHERE start_date <= %s
                      AND profile_id IS NULL
                    ORDER BY start_date DESC
                    LIMIT 1;
                    """,
                    (week_start_date,),
                )
                plan = cur.fetchone()
        if not plan:
            log_utils.warn(
                f"Skipped plan back-off: no plan matched week starting {week_start_date.isoformat()}."
            )
            return
        week_number = ((week_start_date - plan["start_date"]).days // 7) + 1
        if not (1 <= week_number <= plan["weeks"]):
            log_utils.warn(
                f"Skipped plan back-off: computed week {week_number} outside plan bounds for plan_id={plan['id']}."
            )
            return
        rows = self.get_plan_week_rows(int(plan["id"]), week_number)
        baseline = [
            {
                "workout_id": row.get("id"),
                "baseline_sets": row.get("baseline_sets", row.get("sets")),
                "baseline_rir": row.get("baseline_rir", row.get("rir")),
            }
            for row in rows
        ]
        baseline_hash = hashlib.sha256(
            json.dumps(baseline, default=str, sort_keys=True).encode("utf-8")
        ).hexdigest()
        source_hash = hashlib.sha256(
            f"legacy:{week_start_date}:{set_multiplier}:{rir_increment}".encode("utf-8")
        ).hexdigest()
        self.apply_plan_adjustment(
            plan_id=int(plan["id"]),
            week_number=week_number,
            week_start_date=week_start_date,
            policy_version="legacy-apply-plan-backoff-v1",
            source_data_hash=source_hash,
            baseline_prescription_hash=baseline_hash,
            set_multiplier=set_multiplier,
            rir_increment=rir_increment,
            source_summary={"legacy_call": True},
            decision_payload={
                "set_multiplier": set_multiplier,
                "rir_increment": rir_increment,
            },
        )
        """Perform apply plan backoff."""

    # ----------------------------------------------
    # --- Strength Test & Training Max Management ---
    # ----------------------------------------------
    def create_test_week_plan(self, start_date: date) -> Tuple[int, int]:
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=None) as cur:
                try:
                    conn.autocommit = False
                    cur.execute(
                        "UPDATE training_plans SET is_active = false "
                        "WHERE is_active = true AND profile_id IS NULL;"
                    )
                    cur.execute("INSERT INTO training_plans(start_date, weeks, is_active) VALUES (%s, 1, true) RETURNING id;", (start_date,))
                    plan_id = cur.fetchone()[0]
                    cur.execute("INSERT INTO training_plan_weeks(plan_id, week_number, is_test) VALUES (%s, 1, true) RETURNING id;", (plan_id,))
                    week_id = cur.fetchone()[0]
                    conn.commit()
                    return plan_id, week_id
                except Exception:
                    conn.rollback()
                    raise
        """Perform create test week plan."""

    def get_latest_test_week(self) -> Optional[Dict[str, Any]]:
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        sql = """
            SELECT
                tw.id AS week_id,
                tw.week_number,
                tw.is_test,
                tp.id AS plan_id,
                tp.start_date,
                tp.weeks
            FROM training_plan_weeks tw
            JOIN training_plans tp ON tp.id = tw.plan_id
            WHERE tw.is_test = true
              AND tp.profile_id IS NULL
            ORDER BY tp.start_date DESC, tp.id DESC
            LIMIT 1;
        """
        with self._get_cursor() as cur:
            cur.execute(sql)
            return cur.fetchone()
        """Perform get latest test week."""

    def get_strength_assessment_plan_context(
        self,
        plan_id: int,
    ) -> Optional[Dict[str, Any]]:
        """Return authoritative episode/stage ownership for one assessment plan."""

        sql = """
            SELECT
                tp.id AS plan_id,
                tp.start_date,
                tp.weeks,
                count(tw.id) AS persisted_week_count,
                min(tw.week_number) AS week_number,
                bool_and(tw.is_test) AS is_test,
                stage.id AS stage_id,
                stage.episode_id,
                stage.ordinal AS stage_ordinal,
                stage.stage_kind,
                stage.status AS stage_status,
                tp.profile_id AS plan_profile_id,
                episode.profile_id AS episode_profile_id,
                episode.status AS episode_status
            FROM training_plans AS tp
            LEFT JOIN training_plan_weeks AS tw
              ON tw.plan_id = tp.id
            LEFT JOIN strength_episode_stages AS stage
              ON stage.generated_training_plan_id = tp.id
            LEFT JOIN strength_programme_episodes AS episode
              ON episode.id = stage.episode_id
            WHERE tp.id = %s
            GROUP BY tp.id, stage.id, episode.id
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (plan_id,))
            return cur.fetchone()

    def insert_strength_test_result(self, **kwargs) -> None:
        """Idempotently persist legacy null-profile strength-test evidence."""

        self._insert_strength_test_result(profile_id=None, values=kwargs)

    def insert_profile_strength_test_result(
        self,
        *,
        profile_id: int,
        **kwargs: Any,
    ) -> None:
        """Idempotently persist strength-test evidence owned by one profile."""

        if profile_id < 1:
            raise ValueError("managed strength-test evidence requires a profile_id")
        self._insert_strength_test_result(profile_id=profile_id, values=kwargs)

    def _insert_strength_test_result(
        self,
        *,
        profile_id: int | None,
        values: Dict[str, Any],
    ) -> None:
        sql = """
            INSERT INTO strength_test_result (
                profile_id,
                plan_id,
                week_number,
                lift_code,
                test_date,
                test_reps,
                test_weight_kg,
                e1rm_kg,
                tm_kg
            ) VALUES (
                %(profile_id)s,
                %(plan_id)s,
                %(week_number)s,
                %(lift_code)s,
                %(test_date)s,
                %(test_reps)s,
                %(test_weight_kg)s,
                %(e1rm_kg)s,
                %(tm_kg)s
            )
            ON CONFLICT (plan_id, week_number, lift_code) DO UPDATE SET
                test_date = EXCLUDED.test_date,
                test_reps = EXCLUDED.test_reps,
                test_weight_kg = EXCLUDED.test_weight_kg,
                e1rm_kg = EXCLUDED.e1rm_kg,
                tm_kg = EXCLUDED.tm_kg
            WHERE strength_test_result.profile_id
                  IS NOT DISTINCT FROM EXCLUDED.profile_id
              AND strength_test_result.source_assessment_id IS NULL
            RETURNING id
        """
        params = dict(values)
        params["profile_id"] = profile_id
        with self._get_cursor() as cur:
            cur.execute(sql, params)
            if cur.fetchone() is None:
                raise ValueError(
                    "strength-test result ownership conflicts with the existing row"
                )

    def upsert_training_max(self, lift_code: str, tm_kg: float, measured_at: date, source: str) -> None:
        """Idempotently persist one legacy null-profile training max."""

        sql = """
            INSERT INTO training_max (
                profile_id, lift_code, tm_kg, source, measured_at
            )
            VALUES (NULL, %s, %s, %s, %s)
            ON CONFLICT (lift_code, measured_at)
                WHERE profile_id IS NULL
            DO UPDATE SET
                tm_kg = EXCLUDED.tm_kg,
                source = EXCLUDED.source
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (lift_code, tm_kg, source, measured_at))

    def upsert_profile_training_max(
        self,
        *,
        profile_id: int,
        lift_code: str,
        tm_kg: float,
        measured_at: date,
        source: str,
    ) -> None:
        """Idempotently persist one profile-owned training max."""

        if profile_id < 1:
            raise ValueError("managed training-max writes require a profile_id")
        sql = """
            INSERT INTO training_max (
                profile_id, lift_code, tm_kg, source, measured_at
            )
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (profile_id, lift_code, measured_at)
                WHERE profile_id IS NOT NULL
            DO UPDATE SET
                tm_kg = EXCLUDED.tm_kg,
                source = EXCLUDED.source
            WHERE training_max.source_assessment_id IS NULL
            RETURNING id
        """
        with self._get_cursor() as cur:
            cur.execute(
                sql,
                (profile_id, lift_code, tm_kg, source, measured_at),
            )
            if cur.fetchone() is None:
                raise ValueError("Unverified write cannot replace source-owned evidence")

    def get_latest_training_maxes(self) -> Dict[str, Optional[float]]:
        """Return only the deterministic legacy null-profile training maxes."""
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")

        sql = """
            SELECT DISTINCT ON (lift_code) lift_code, tm_kg
            FROM training_max
            WHERE profile_id IS NULL
            ORDER BY lift_code, measured_at DESC, id DESC
        """
        out: Dict[str, Optional[float]] = {}
        with self._get_cursor() as cur:
            cur.execute(sql)
            for row in cur.fetchall():
                out[row["lift_code"]] = row["tm_kg"]
        return out

    def get_latest_training_maxes_for_profile(
        self,
        profile_id: int,
    ) -> Dict[str, Optional[float]]:
        """Return current source-verified owned maxima; no null-owned fallback."""

        return {
            str(row["lift_code"]): row["tm_kg"]
            for row in self.get_training_max_evidence_for_profile(profile_id)
        }

    def get_latest_training_max_sources_for_profile(
        self,
        profile_id: int,
    ) -> Dict[str, str]:
        """Return the ownership source selected for each effective lift value."""

        return {
            str(row["lift_code"]): str(row["ownership_source"])
            for row in self.get_training_max_evidence_for_profile(profile_id)
        }

    def get_training_max_evidence_for_profile(
        self,
        profile_id: int,
    ) -> List[Dict[str, Any]]:
        self._require_profile_id(profile_id)
        from pete_e.infrastructure.wger_evidence_repository import (
            PostgresWgerEvidenceRepository,
        )

        return PostgresWgerEvidenceRepository(self.pool).latest_training_max_rows(
            profile_id
        )

    def get_latest_training_max_date(self) -> Optional[date]:
        """Return the latest date in legacy null-profile training-max history."""
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")

        sql = "SELECT MAX(measured_at) AS latest FROM training_max WHERE profile_id IS NULL;"
        with self._get_cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone()
            if not row or not row.get("latest"):
                return None
            latest = row["latest"]
            return latest.date() if isinstance(latest, datetime) else latest

    def get_latest_training_max_date_for_profile(
        self,
        profile_id: int,
    ) -> Optional[date]:
        """Return the latest measurement date among the effective per-lift values."""

        rows = self.get_training_max_evidence_for_profile(profile_id)
        dates = [row["measured_at"] for row in rows if row.get("measured_at")]
        return max(dates) if dates else None
    
    # ----------------------------------------------
    # --- Wger & Withings Log Management ---
    # ----------------------------------------------
    def save_withings_daily(
        self,
        day: date,
        weight_kg: Optional[float],
        body_fat_pct: Optional[float],
        muscle_pct: Optional[float],
        water_pct: Optional[float],
        *,
        fat_free_mass_kg: Optional[float] = None,
        fat_mass_kg: Optional[float] = None,
        muscle_mass_kg: Optional[float] = None,
        water_mass_kg: Optional[float] = None,
        bone_mass_kg: Optional[float] = None,
        visceral_fat_index: Optional[float] = None,
        bmr_kcal_day: Optional[float] = None,
        nerve_health_score_feet: Optional[float] = None,
        metabolic_age_years: Optional[float] = None,
    ) -> None:
        """Persist into the NULL-owned lane for trusted legacy callers."""

        self._save_withings_daily(
            None,
            day,
            weight_kg,
            body_fat_pct,
            muscle_pct,
            water_pct,
            fat_free_mass_kg=fat_free_mass_kg,
            fat_mass_kg=fat_mass_kg,
            muscle_mass_kg=muscle_mass_kg,
            water_mass_kg=water_mass_kg,
            bone_mass_kg=bone_mass_kg,
            visceral_fat_index=visceral_fat_index,
            bmr_kcal_day=bmr_kcal_day,
            nerve_health_score_feet=nerve_health_score_feet,
            metabolic_age_years=metabolic_age_years,
        )

    def save_withings_daily_for_profile(
        self,
        profile_id: int | None,
        day: date,
        weight_kg: Optional[float],
        body_fat_pct: Optional[float],
        muscle_pct: Optional[float],
        water_pct: Optional[float],
        *,
        fat_free_mass_kg: Optional[float] = None,
        fat_mass_kg: Optional[float] = None,
        muscle_mass_kg: Optional[float] = None,
        water_mass_kg: Optional[float] = None,
        bone_mass_kg: Optional[float] = None,
        visceral_fat_index: Optional[float] = None,
        bmr_kcal_day: Optional[float] = None,
        nerve_health_score_feet: Optional[float] = None,
        metabolic_age_years: Optional[float] = None,
    ) -> None:
        """Persist one Withings day into exactly the resolved ownership lane."""

        self._save_withings_daily(
            profile_id,
            day,
            weight_kg,
            body_fat_pct,
            muscle_pct,
            water_pct,
            fat_free_mass_kg=fat_free_mass_kg,
            fat_mass_kg=fat_mass_kg,
            muscle_mass_kg=muscle_mass_kg,
            water_mass_kg=water_mass_kg,
            bone_mass_kg=bone_mass_kg,
            visceral_fat_index=visceral_fat_index,
            bmr_kcal_day=bmr_kcal_day,
            nerve_health_score_feet=nerve_health_score_feet,
            metabolic_age_years=metabolic_age_years,
        )

    def _save_withings_daily(
        self,
        profile_id: int | None,
        day: date,
        weight_kg: Optional[float],
        body_fat_pct: Optional[float],
        muscle_pct: Optional[float],
        water_pct: Optional[float],
        *,
        fat_free_mass_kg: Optional[float] = None,
        fat_mass_kg: Optional[float] = None,
        muscle_mass_kg: Optional[float] = None,
        water_mass_kg: Optional[float] = None,
        bone_mass_kg: Optional[float] = None,
        visceral_fat_index: Optional[float] = None,
        bmr_kcal_day: Optional[float] = None,
        nerve_health_score_feet: Optional[float] = None,
        metabolic_age_years: Optional[float] = None,
    ) -> None:
        sql = """
            INSERT INTO withings_daily (
                profile_id,
                date,
                weight_kg,
                body_fat_pct,
                muscle_pct,
                water_pct,
                fat_free_mass_kg,
                fat_mass_kg,
                muscle_mass_kg,
                water_mass_kg,
                bone_mass_kg,
                visceral_fat_index,
                bmr_kcal_day,
                nerve_health_score_feet,
                metabolic_age_years
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING health_record_id
        """
        update_sql = """
            UPDATE withings_daily
               SET weight_kg = %s,
                   body_fat_pct = %s,
                   muscle_pct = %s,
                   water_pct = %s,
                   fat_free_mass_kg = %s,
                   fat_mass_kg = %s,
                   muscle_mass_kg = %s,
                   water_mass_kg = %s,
                   bone_mass_kg = %s,
                   visceral_fat_index = %s,
                   bmr_kcal_day = %s,
                   nerve_health_score_feet = %s,
                   metabolic_age_years = %s
             WHERE profile_id IS NOT DISTINCT FROM %s
               AND date = %s
        """
        values = (
            profile_id,
            day,
            weight_kg,
            body_fat_pct,
            muscle_pct,
            water_pct,
            fat_free_mass_kg,
            fat_mass_kg,
            muscle_mass_kg,
            water_mass_kg,
            bone_mass_kg,
            visceral_fat_index,
            bmr_kcal_day,
            nerve_health_score_feet,
            metabolic_age_years,
        )
        update_values = (
            weight_kg,
            body_fat_pct,
            muscle_pct,
            water_pct,
            fat_free_mass_kg,
            fat_mass_kg,
            muscle_mass_kg,
            water_mass_kg,
            bone_mass_kg,
            visceral_fat_index,
            bmr_kcal_day,
            nerve_health_score_feet,
            metabolic_age_years,
            profile_id,
            day,
        )
        with self._get_cursor() as cur:
            cur.execute(sql, values)
            if cur.fetchone() is None:
                cur.execute(update_sql, update_values)
        """Perform save withings daily."""

    @staticmethod
    def _epoch_to_timestamp(value: Any) -> Optional[datetime]:
        if value in (None, ""):
            return None
        try:
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            return None
        """Perform epoch to timestamp."""

    def save_withings_measure_groups(
        self,
        *,
        day: date,
        measure_groups: List[Dict[str, Any]],
    ) -> None:
        """Persist NULL-owned raw groups for trusted legacy callers."""

        self._save_withings_measure_groups(None, day=day, measure_groups=measure_groups)

    def save_withings_measure_groups_for_profile(
        self,
        profile_id: int | None,
        *,
        day: date,
        measure_groups: List[Dict[str, Any]],
    ) -> None:
        """Persist raw groups into exactly the resolved ownership lane."""

        self._save_withings_measure_groups(
            profile_id,
            day=day,
            measure_groups=measure_groups,
        )

    def _save_withings_measure_groups(
        self,
        profile_id: int | None,
        *,
        day: date,
        measure_groups: List[Dict[str, Any]],
    ) -> None:
        if not measure_groups:
            return

        sql_text = """
            INSERT INTO withings_measure_groups (
                profile_id,
                grpid,
                day,
                measured_at,
                created_at_source,
                modified_at_source,
                category,
                attrib,
                comment,
                device_id,
                hash_device_id,
                model,
                model_id,
                timezone_name,
                raw_payload_json
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            ON CONFLICT DO NOTHING;
        """
        update_sql = """
            UPDATE withings_measure_groups
               SET day = %s,
                   measured_at = %s,
                   created_at_source = %s,
                   modified_at_source = %s,
                   category = %s,
                   attrib = %s,
                   comment = %s,
                   device_id = %s,
                   hash_device_id = %s,
                   model = %s,
                   model_id = %s,
                   timezone_name = %s,
                   raw_payload_json = %s
             WHERE profile_id IS NOT DISTINCT FROM %s
               AND grpid = %s;
        """
        values: List[tuple[Any, ...]] = []
        update_values: List[tuple[Any, ...]] = []
        for group in measure_groups:
            grpid = group.get("grpid")
            if grpid is None:
                continue
            values.append(
                (
                    profile_id,
                    int(grpid),
                    day,
                    self._epoch_to_timestamp(group.get("date")),
                    self._epoch_to_timestamp(group.get("created")),
                    self._epoch_to_timestamp(group.get("modified")),
                    group.get("category"),
                    group.get("attrib"),
                    group.get("comment"),
                    group.get("deviceid"),
                    group.get("hash_deviceid"),
                    group.get("model"),
                    group.get("modelid"),
                    group.get("timezone"),
                    Json(group),
                )
            )
            update_values.append(
                (
                    day,
                    self._epoch_to_timestamp(group.get("date")),
                    self._epoch_to_timestamp(group.get("created")),
                    self._epoch_to_timestamp(group.get("modified")),
                    group.get("category"),
                    group.get("attrib"),
                    group.get("comment"),
                    group.get("deviceid"),
                    group.get("hash_deviceid"),
                    group.get("model"),
                    group.get("modelid"),
                    group.get("timezone"),
                    Json(group),
                    profile_id,
                    int(grpid),
                )
            )

        if not values:
            return

        with self._get_cursor() as cur:
            cur.executemany(sql_text, values)
            cur.executemany(update_sql, update_values)
        """Perform save withings measure groups."""

    def insert_nutrition_log(self, record: Dict[str, Any]) -> tuple[Dict[str, Any], bool]:
        """Insert a null-owned nutrition event for trusted legacy callers."""

        return self._insert_nutrition_log(record, profile_id=None)

    def insert_nutrition_log_for_profile(
        self,
        profile_id: int | None,
        record: Dict[str, Any],
    ) -> tuple[Dict[str, Any], bool]:
        """Insert a nutrition event into exactly the resolved ownership lane."""

        return self._insert_nutrition_log(record, profile_id=profile_id)

    def _insert_nutrition_log(
        self,
        record: Dict[str, Any],
        *,
        profile_id: int | None,
    ) -> tuple[Dict[str, Any], bool]:
        """Insert an event, returning only a duplicate from the same owner lane."""

        sql_text = """
            WITH inserted AS (
                INSERT INTO nutrition_log (
                    profile_id,
                    client_event_id,
                    dedupe_fingerprint,
                    eaten_at,
                    local_date,
                    protein_g,
                    carbs_g,
                    fat_g,
                    alcohol_g,
                    fiber_g,
                    estimated_total_calories,
                    calories_est,
                    source,
                    context,
                    confidence,
                    meal_label,
                    notes,
                    raw_payload_json
                ) VALUES (
                    %(profile_id)s,
                    %(client_event_id)s,
                    %(dedupe_fingerprint)s,
                    %(eaten_at)s,
                    %(local_date)s,
                    %(protein_g)s,
                    %(carbs_g)s,
                    %(fat_g)s,
                    %(alcohol_g)s,
                    %(fiber_g)s,
                    %(estimated_total_calories)s,
                    %(calories_est)s,
                    %(source)s,
                    %(context)s,
                    %(confidence)s,
                    %(meal_label)s,
                    %(notes)s,
                    %(raw_payload_json)s
                )
                ON CONFLICT DO NOTHING
                RETURNING *
            )
            SELECT inserted.*, false AS duplicate
            FROM inserted
            UNION ALL
            SELECT nl.*, true AS duplicate
            FROM nutrition_log nl
            WHERE NOT EXISTS (SELECT 1 FROM inserted)
              AND nl.profile_id IS NOT DISTINCT FROM %(profile_id)s
              AND (
                  nl.dedupe_fingerprint = %(dedupe_fingerprint)s
                  OR (
                      %(client_event_id)s IS NOT NULL
                      AND nl.client_event_id = %(client_event_id)s
                  )
              )
            ORDER BY duplicate ASC
            LIMIT 1;
        """
        params = dict(record)
        params["profile_id"] = profile_id
        params["raw_payload_json"] = Json(record.get("raw_payload_json") or {})
        with self._get_cursor() as cur:
            cur.execute(sql_text, params)
            row = cur.fetchone()

        if not row:
            raise RuntimeError("Nutrition log insert did not return a row.")
        payload = dict(row)
        duplicate = bool(payload.pop("duplicate", False))
        return payload, duplicate



    def update_nutrition_log(self, log_id: int, patch: Dict[str, Any]) -> Dict[str, Any]:
        if not patch:
            with self._get_cursor() as cur:
                cur.execute("SELECT * FROM nutrition_log WHERE id = %s", (log_id,))
                row = cur.fetchone()
            if not row:
                raise KeyError(log_id)
            payload = dict(row)
            payload["previous_local_date"] = payload.get("local_date")
            return payload

        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT * FROM nutrition_log WHERE id = %s FOR UPDATE", (log_id,))
                existing = cur.fetchone()
                if not existing:
                    raise KeyError(log_id)
                existing = dict(existing)

                values = dict(existing)
                values.update(patch)
                calories = values.get("estimated_total_calories")
                if calories is None:
                    calories = (values["protein_g"] * 4) + (values["carbs_g"] * 4) + (values["fat_g"] * 9)
                    if values.get("alcohol_g") is not None:
                        calories += values["alcohol_g"] * 7
                values["calories_est"] = calories

                set_fields = [
                    "protein_g","carbs_g","fat_g","alcohol_g","fiber_g","estimated_total_calories",
                    "calories_est","source","context","confidence","meal_label","notes","eaten_at","local_date"
                ]
                set_sql = ", ".join(f"{field} = %({field})s" for field in set_fields)
                values["id"] = log_id
                cur.execute(
                    f"UPDATE nutrition_log SET {set_sql}, updated_at = now() WHERE id = %(id)s RETURNING *",
                    values,
                )
                updated = dict(cur.fetchone())
                updated["previous_local_date"] = existing.get("local_date")
                return updated

    def update_nutrition_log_for_profile(
        self,
        profile_id: int | None,
        log_id: int,
        patch: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Update only a row authorized by persisted profile/default state."""

        ownership_sql = """
            id = %(id)s
            AND (
                profile_id = %(profile_id)s::bigint
                OR (
                    profile_id IS NULL
                    AND (
                        %(profile_id)s::bigint IS NULL
                        OR EXISTS (
                            SELECT 1
                            FROM user_profiles AS requested_profile
                            WHERE requested_profile.id = %(profile_id)s::bigint
                              AND requested_profile.is_default = true
                              AND requested_profile.is_active = true
                        )
                    )
                )
            )
        """
        params = {"id": log_id, "profile_id": profile_id}
        if not patch:
            with self._get_cursor() as cur:
                cur.execute(
                    f"SELECT * FROM nutrition_log WHERE {ownership_sql}",
                    params,
                )
                row = cur.fetchone()
            if not row:
                raise KeyError(log_id)
            payload = dict(row)
            payload["previous_local_date"] = payload.get("local_date")
            return payload

        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"SELECT * FROM nutrition_log WHERE {ownership_sql} FOR UPDATE",
                    params,
                )
                existing_row = cur.fetchone()
                if not existing_row:
                    raise KeyError(log_id)
                existing = dict(existing_row)

                values = dict(existing)
                values.update(patch)
                calories = values.get("estimated_total_calories")
                if calories is None:
                    calories = (
                        (values["protein_g"] * 4)
                        + (values["carbs_g"] * 4)
                        + (values["fat_g"] * 9)
                    )
                    if values.get("alcohol_g") is not None:
                        calories += values["alcohol_g"] * 7
                values["calories_est"] = calories

                set_fields = [
                    "protein_g", "carbs_g", "fat_g", "alcohol_g", "fiber_g",
                    "estimated_total_calories", "calories_est", "source", "context",
                    "confidence", "meal_label", "notes", "eaten_at", "local_date",
                ]
                set_sql = ", ".join(f"{field} = %({field})s" for field in set_fields)
                values["id"] = log_id
                values["profile_id"] = profile_id
                cur.execute(
                    f"""
                    UPDATE nutrition_log
                    SET {set_sql}, updated_at = now()
                    WHERE {ownership_sql}
                    RETURNING *
                    """,
                    values,
                )
                updated_row = cur.fetchone()
                if not updated_row:
                    raise KeyError(log_id)
                updated = dict(updated_row)
                updated["previous_local_date"] = existing.get("local_date")
                return updated

    def refresh_daily_summary_range(self, *dates: date | None) -> None:
        valid_dates = sorted({d for d in dates if d is not None})
        if not valid_dates:
            return
        start_date = valid_dates[0]
        end_date = valid_dates[-1]
        with self._get_cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(1600160018)")
            cur.execute("SELECT sp_refresh_daily_summary(%s, %s);", (start_date, end_date))

    def get_nutrition_daily_summary(self, target_date: date) -> Dict[str, Any]:
        """Return aggregate nutrition totals for one local date."""

        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        sql_text = """
            WITH entries AS (
                SELECT *
                FROM nutrition_log
                WHERE local_date = %s
            )
            SELECT
                %s::date AS local_date,
                COALESCE(SUM(protein_g), 0)::numeric AS protein_g,
                COALESCE(SUM(carbs_g), 0)::numeric AS carbs_g,
                COALESCE(SUM(fat_g), 0)::numeric AS fat_g,
                COALESCE(SUM(alcohol_g), 0)::numeric AS alcohol_g,
                COALESCE(SUM(fiber_g), 0)::numeric AS fiber_g,
                COALESCE(SUM(calories_est), 0)::numeric AS calories_est,
                COUNT(*)::int AS meals_logged,
                COALESCE(
                    (
                        SELECT jsonb_object_agg(source, entry_count)
                        FROM (
                            SELECT source, COUNT(*)::int AS entry_count
                            FROM entries
                            GROUP BY source
                        ) source_counts
                    ),
                    '{}'::jsonb
                ) AS source_breakdown,
                COALESCE(
                    (
                        SELECT jsonb_object_agg(confidence, entry_count)
                        FROM (
                            SELECT confidence, COUNT(*)::int AS entry_count
                            FROM entries
                            GROUP BY confidence
                        ) confidence_counts
                    ),
                    '{}'::jsonb
                ) AS confidence_breakdown,
                MAX(created_at) AS last_logged_at
            FROM entries;
        """
        with self._get_cursor() as cur:
            cur.execute(sql_text, (target_date, target_date))
            row = cur.fetchone() or {}
        return dict(row)

    def get_nutrition_daily_summary_for_profile(
        self,
        profile_id: int | None,
        target_date: date,
    ) -> Dict[str, Any]:
        """Aggregate one profile plus its persisted default legacy lane."""

        self._check_command_profile(profile_id)
        sql_text = """
            WITH entries AS (
                SELECT nl.*
                FROM nutrition_log AS nl
                WHERE nl.local_date = %(target_date)s
                  AND (
                      nl.profile_id = %(profile_id)s::bigint
                      OR (
                          nl.profile_id IS NULL AND %(allow_legacy)s
                          AND (
                              %(profile_id)s::bigint IS NULL
                              OR EXISTS (
                                  SELECT 1
                                  FROM user_profiles AS requested_profile
                                  WHERE requested_profile.id = %(profile_id)s::bigint
                                    AND requested_profile.is_default = true
                                    AND requested_profile.is_active = true
                              )
                          )
                      )
                  )
            )
            SELECT
                %(target_date)s::date AS local_date,
                COALESCE(SUM(protein_g), 0)::numeric AS protein_g,
                COALESCE(SUM(carbs_g), 0)::numeric AS carbs_g,
                COALESCE(SUM(fat_g), 0)::numeric AS fat_g,
                COALESCE(SUM(alcohol_g), 0)::numeric AS alcohol_g,
                COALESCE(SUM(fiber_g), 0)::numeric AS fiber_g,
                COALESCE(SUM(calories_est), 0)::numeric AS calories_est,
                COUNT(*)::int AS meals_logged,
                COALESCE(
                    (
                        SELECT jsonb_object_agg(source, entry_count)
                        FROM (
                            SELECT source, COUNT(*)::int AS entry_count
                            FROM entries
                            GROUP BY source
                        ) source_counts
                    ),
                    '{}'::jsonb
                ) AS source_breakdown,
                COALESCE(
                    (
                        SELECT jsonb_object_agg(confidence, entry_count)
                        FROM (
                            SELECT confidence, COUNT(*)::int AS entry_count
                            FROM entries
                            GROUP BY confidence
                        ) confidence_counts
                    ),
                    '{}'::jsonb
                ) AS confidence_breakdown,
                MAX(created_at) AS last_logged_at
            FROM entries;
        """
        params = {"allow_legacy": current_target() is None, "profile_id": profile_id, "target_date": target_date}
        with self._get_cursor() as cur:
            cur.execute(sql_text, params)
            row = cur.fetchone() or {}
        return dict(row)

    def get_nutrition_logs(self, target_date: date, *, limit: int = 25) -> List[Dict[str, Any]]:
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        safe_limit = max(1, min(int(limit or 25), 100))
        sql_text = """
            SELECT *
            FROM nutrition_log
            WHERE local_date = %s
            ORDER BY eaten_at DESC, id DESC
            LIMIT %s
        """
        with self._get_cursor() as cur:
            cur.execute(sql_text, (target_date, safe_limit))
            return [dict(row) for row in cur.fetchall()]

    def get_nutrition_logs_for_profile(
        self,
        profile_id: int | None,
        target_date: date,
        *,
        limit: int = 25,
    ) -> List[Dict[str, Any]]:
        """Return only logs in the resolved profile/default legacy scope."""

        self._check_command_profile(profile_id)
        safe_limit = max(1, min(int(limit or 25), 100))
        sql_text = """
            SELECT nl.*
            FROM nutrition_log AS nl
            WHERE nl.local_date = %(target_date)s
              AND (
                  nl.profile_id = %(profile_id)s::bigint
                  OR (
                      nl.profile_id IS NULL AND %(allow_legacy)s
                      AND (
                          %(profile_id)s::bigint IS NULL
                          OR EXISTS (
                              SELECT 1
                              FROM user_profiles AS requested_profile
                              WHERE requested_profile.id = %(profile_id)s::bigint
                                AND requested_profile.is_default = true
                                AND requested_profile.is_active = true
                          )
                      )
                  )
              )
            ORDER BY nl.eaten_at DESC, nl.id DESC
            LIMIT %(limit)s
        """
        with self._get_cursor() as cur:
            cur.execute(
                sql_text,
                {
                    "allow_legacy": current_target() is None, "profile_id": profile_id,
                    "target_date": target_date,
                    "limit": safe_limit,
                },
            )
            return [dict(row) for row in cur.fetchall()]

    def get_nutrition_daily_summaries(self, start_date: date, end_date: date) -> List[Dict[str, Any]]:
        """Return one nutrition aggregate row per local date in the requested range."""

        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        sql_text = """
            WITH days AS (
                SELECT generate_series(%s::date, %s::date, interval '1 day')::date AS local_date
            ),
            aggregates AS (
                SELECT
                    local_date,
                    SUM(protein_g)::numeric AS protein_g,
                    SUM(carbs_g)::numeric AS carbs_g,
                    SUM(fat_g)::numeric AS fat_g,
                    SUM(alcohol_g)::numeric AS alcohol_g,
                    SUM(fiber_g)::numeric AS fiber_g,
                    SUM(calories_est)::numeric AS calories_est,
                    COUNT(*)::int AS meals_logged
                FROM nutrition_log
                WHERE local_date BETWEEN %s AND %s
                GROUP BY local_date
            )
            SELECT
                days.local_date AS date,
                COALESCE(aggregates.protein_g, 0)::numeric AS protein_g,
                COALESCE(aggregates.carbs_g, 0)::numeric AS carbs_g,
                COALESCE(aggregates.fat_g, 0)::numeric AS fat_g,
                COALESCE(aggregates.alcohol_g, 0)::numeric AS alcohol_g,
                COALESCE(aggregates.fiber_g, 0)::numeric AS fiber_g,
                COALESCE(aggregates.calories_est, 0)::numeric AS calories_est,
                COALESCE(aggregates.meals_logged, 0)::int AS meals_logged
            FROM days
            LEFT JOIN aggregates ON aggregates.local_date = days.local_date
            ORDER BY days.local_date ASC;
        """
        with self._get_cursor() as cur:
            cur.execute(sql_text, (start_date, end_date, start_date, end_date))
            return cur.fetchall()

    def get_nutrition_daily_summaries_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
    ) -> List[Dict[str, Any]]:
        """Return date aggregates within one resolved profile/default scope."""

        self._check_command_profile(profile_id)
        sql_text = """
            WITH days AS (
                SELECT generate_series(
                    %(start_date)s::date,
                    %(end_date)s::date,
                    interval '1 day'
                )::date AS local_date
            ),
            aggregates AS (
                SELECT
                    nl.local_date,
                    SUM(nl.protein_g)::numeric AS protein_g,
                    SUM(nl.carbs_g)::numeric AS carbs_g,
                    SUM(nl.fat_g)::numeric AS fat_g,
                    SUM(nl.alcohol_g)::numeric AS alcohol_g,
                    SUM(nl.fiber_g)::numeric AS fiber_g,
                    SUM(nl.calories_est)::numeric AS calories_est,
                    COUNT(*)::int AS meals_logged
                FROM nutrition_log AS nl
                WHERE nl.local_date BETWEEN %(start_date)s AND %(end_date)s
                  AND (
                      nl.profile_id = %(profile_id)s::bigint
                      OR (
                          nl.profile_id IS NULL AND %(allow_legacy)s
                          AND (
                              %(profile_id)s::bigint IS NULL
                              OR EXISTS (
                                  SELECT 1
                                  FROM user_profiles AS requested_profile
                                  WHERE requested_profile.id = %(profile_id)s::bigint
                                    AND requested_profile.is_default = true
                                    AND requested_profile.is_active = true
                              )
                          )
                      )
                  )
                GROUP BY nl.local_date
            )
            SELECT
                days.local_date AS date,
                COALESCE(aggregates.protein_g, 0)::numeric AS protein_g,
                COALESCE(aggregates.carbs_g, 0)::numeric AS carbs_g,
                COALESCE(aggregates.fat_g, 0)::numeric AS fat_g,
                COALESCE(aggregates.alcohol_g, 0)::numeric AS alcohol_g,
                COALESCE(aggregates.fiber_g, 0)::numeric AS fiber_g,
                COALESCE(aggregates.calories_est, 0)::numeric AS calories_est,
                COALESCE(aggregates.meals_logged, 0)::int AS meals_logged
            FROM days
            LEFT JOIN aggregates ON aggregates.local_date = days.local_date
            ORDER BY days.local_date ASC;
        """
        with self._get_cursor() as cur:
            cur.execute(
                sql_text,
                {
                    "allow_legacy": current_target() is None, "profile_id": profile_id,
                    "start_date": start_date,
                    "end_date": end_date,
                },
            )
            return cur.fetchall()

    def save_wger_log(self, day: date, exercise_id: int, set_number: int, reps: int, weight_kg: Optional[float], rir: Optional[float]) -> None:
        sql = "INSERT INTO wger_logs (date, exercise_id, set_number, reps, weight_kg, rir) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (date, exercise_id, set_number) DO UPDATE SET reps = EXCLUDED.reps, weight_kg = EXCLUDED.weight_kg, rir = EXCLUDED.rir;"
        with self._get_cursor() as cur:
            cur.execute(sql, (day, exercise_id, set_number, reps, weight_kg, rir))
        """Perform save wger log."""

    @staticmethod
    def _missing_wger_exercise_ids(cur, exercise_ids: List[int]) -> List[int]:
        if not exercise_ids:
            return []
        cur.execute(
            "SELECT id FROM wger_exercise WHERE id = ANY(%s);",
            (exercise_ids,),
        )
        present = {
            int(row["id"] if isinstance(row, dict) else row[0])
            for row in cur.fetchall()
        }
        return sorted(set(exercise_ids) - present)

    def validate_wger_exercise_ids(self, exercise_ids: Sequence[int]) -> None:
        """Ensure every workout-log exercise exists in the local catalogue."""

        normalized = sorted({int(exercise_id) for exercise_id in exercise_ids})
        with self._get_cursor() as cur:
            missing = self._missing_wger_exercise_ids(cur, normalized)
        if missing:
            missing_text = ", ".join(str(exercise_id) for exercise_id in missing)
            raise ValueError(
                "Wger catalogue is missing exercise id(s): "
                f"{missing_text}. Run the Wger catalogue sync first."
            )

    @staticmethod
    def _require_wger_evidence_source(binding):
        from pete_e.domain.provider_connection import ConnectionUnavailable
        if binding is None or binding.provider != "wger" or not binding.legacy_default:
            raise ConnectionUnavailable("Wger evidence requires the executable immutable source")

    def reconcile_wger_logs(self, *, binding, import_id, start_date, end_date,
                            workout_sets, omissions, raw_logs, exercise_uuids) -> int:
        """Bound ingestion only; the caller holds its source lease across fetch/write."""
        from pete_e.infrastructure.wger_evidence_repository import PostgresWgerEvidenceRepository
        self._require_wger_evidence_source(binding)
        return PostgresWgerEvidenceRepository(self.pool).reconcile(
            binding=binding, import_id=import_id, start_date=start_date, end_date=end_date,
            workout_sets=workout_sets, omissions=omissions, raw_logs=raw_logs, exercise_uuids=exercise_uuids,
        )

    def record_wger_import_failure(self, *, binding, start_date, end_date):
        self._require_wger_evidence_source(binding)
        from pete_e.infrastructure.wger_evidence_repository import PostgresWgerEvidenceRepository
        PostgresWgerEvidenceRepository(self.pool).failure(
            binding=binding, start_date=start_date, end_date=end_date,
        )

    def wger_evidence_for_plan(self, plan_id, *, exercise_ids, start_date, end_date):
        from pete_e.infrastructure.wger_evidence_repository import PostgresWgerEvidenceRepository
        return PostgresWgerEvidenceRepository(self.pool).for_plan(
            plan_id, exercise_ids=exercise_ids, start_date=start_date, end_date=end_date,
        )

    def persist_managed_strength_assessment(self, evidence, *, plan_id, week_number, results):
        self._require_wger_evidence_source(evidence.binding)
        from pete_e.infrastructure.wger_evidence_repository import PostgresWgerEvidenceRepository
        return PostgresWgerEvidenceRepository(self.pool).save_assessment(
            evidence, plan_id=plan_id, week_number=week_number, results=results,
        )

    def persist_wger_calibration(self, evidence, *, plan_id, updates):
        self._require_wger_evidence_source(evidence.binding)
        from pete_e.infrastructure.wger_evidence_repository import PostgresWgerEvidenceRepository
        return PostgresWgerEvidenceRepository(self.pool).save_calibration(
            evidence, plan_id=plan_id, updates=updates,
        )

    def load_lift_log(self, exercise_ids: List[int], start_date: Optional[date] = None, end_date: Optional[date] = None, *, profile_id: int | None = None) -> Dict[str, Any]:
        """Explicit profile reads use only scoped evidence; omitted/null is retained legacy history.

        Managed decisions must use wger_evidence_for_plan to retain the lease and
        availability through their writes. This compatibility reader never unions owners.
        """
        if profile_id is not None:
            from pete_e.infrastructure.connection_repository import PostgresConnectionRepository
            from pete_e.infrastructure.wger_evidence_repository import PostgresWgerEvidenceRepository
            registry = PostgresConnectionRepository(self.pool)
            binding = registry.select("wger", profile_id=profile_id)
            with registry.lease(binding):
                evidence = PostgresWgerEvidenceRepository(self.pool).read(
                    binding, exercise_ids=exercise_ids,
                    start_date=start_date, end_date=end_date or local_today(date.today),
                )
                return evidence.lift_history()
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        out: Dict[str, List[Dict[str, Any]]] = {}
        sql_parts = ["SELECT * FROM wger_logs WHERE exercise_id = ANY(%s)"]
        params: List[Any] = [exercise_ids]
        if start_date:
            sql_parts.append("AND date >= %s")
            params.append(start_date)
        if end_date:
            sql_parts.append("AND date <= %s")
            params.append(end_date)
        sql_parts.append("ORDER BY date, set_number;")
        
        with self._get_cursor() as cur:
            cur.execute(" ".join(sql_parts), params)
            for row in cur.fetchall():
                out.setdefault(str(row["exercise_id"]), []).append(row)
        return out
        """Perform load lift log."""
        
    # ----------------------------------------------
    # --- Wger Catalog & Seeding ---
    # ----------------------------------------------
    def seed_exercise_performance_metadata(self) -> None:
        """Seed unknown UUID rules, preserving every existing reviewed value."""
        with self._get_cursor() as cur:
            cur.execute("""
                INSERT INTO exercise_performance_metadata (exercise_uuid)
                SELECT uuid FROM wger_exercise
                ON CONFLICT (exercise_uuid) DO NOTHING
            """)

    def save_exercise_performance_metadata(self, metadata: ExercisePerformance) -> None:
        """Store explicitly supplied catalog rules; never infer them from names.

        This trusted DAL boundary is not a public edit API or ownership binding.
        UUID rules may be curated before the exercise is present locally.
        """
        with self._get_cursor() as cur:
            cur.execute("""
                INSERT INTO exercise_performance_metadata (
                    exercise_uuid, kind, performance_unit, load_unit, laterality,
                    repetition_interpretation, metadata_source
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (exercise_uuid) DO UPDATE SET
                    kind = EXCLUDED.kind,
                    performance_unit = EXCLUDED.performance_unit,
                    load_unit = EXCLUDED.load_unit,
                    laterality = EXCLUDED.laterality,
                    repetition_interpretation = EXCLUDED.repetition_interpretation,
                    metadata_source = EXCLUDED.metadata_source
            """, (
                metadata.exercise_uuid, metadata.kind.value,
                metadata.performance_unit.value, metadata.load_unit.value,
                metadata.laterality.value, metadata.repetition_interpretation.value,
                metadata.metadata_source,
            ))

    def get_exercise_performance_metadata(
        self, exercise_ids: Sequence[int]
    ) -> Dict[int, ExercisePerformance]:
        """Resolve current single-installation IDs through UUID, never by name.

        Missing catalog IDs are absent from the result. A known catalog exercise
        without rules gets explicit unknown metadata. DB failures propagate.
        This lookup does not retrofit metadata onto historical plans or outcomes.
        """
        if not exercise_ids:
            return {}
        with self._get_cursor() as cur:
            cur.execute("""
                SELECT e.id, e.uuid, m.kind, m.performance_unit, m.load_unit,
                       m.laterality, m.repetition_interpretation, m.metadata_source
                FROM wger_exercise e
                LEFT JOIN exercise_performance_metadata m ON m.exercise_uuid = e.uuid
                WHERE e.id = ANY(%s)
            """, (list(exercise_ids),))
            rows = cur.fetchall()
        return {
            row["id"]: ExercisePerformance(
                exercise_uuid=row["uuid"],
                **({key: row[key] for key in (
                    "kind", "performance_unit", "load_unit", "laterality",
                    "repetition_interpretation", "metadata_source",
                )} if row["kind"] is not None else {}),
            )
            for row in rows
        }

    def upsert_wger_categories(self, categories: List[Dict[str, Any]]) -> None:
        rows = [
            {"id": item["id"], "name": item.get("name") or ""}
            for item in categories
            if item.get("id") is not None and item.get("name")
        ]
        self._bulk_upsert("wger_category", rows, ["id"], ["name"])
        """Perform upsert wger categories."""

    def upsert_wger_equipment(self, equipment: List[Dict[str, Any]]) -> None:
        rows = [
            {"id": item["id"], "name": item.get("name") or ""}
            for item in equipment
            if item.get("id") is not None and item.get("name")
        ]
        self._bulk_upsert("wger_equipment", rows, ["id"], ["name"])
        """Perform upsert wger equipment."""

    def upsert_wger_muscles(self, muscles: List[Dict[str, Any]]) -> None:
        rows = []
        for item in muscles:
            if item.get("id") is None or not item.get("name"):
                continue
            rows.append(
                {
                    "id": item["id"],
                    "name": item.get("name") or "",
                    "name_en": item.get("name_en"),
                    "is_front": bool(item.get("is_front", False)),
                }
            )
        self._bulk_upsert("wger_muscle", rows, ["id"], ["name", "name_en", "is_front"])
        """Perform upsert wger muscles."""

    def _bulk_upsert(self, table_name: str, data: List[Dict[str, Any]], conflict_keys: List[str], update_keys: List[str]):
        if not data:
            return
        cols = list(data[0].keys())
        placeholders = sql.SQL(",").join(sql.Placeholder() * len(cols))
        conflict_action = sql.SQL("DO UPDATE SET {updates}").format(updates=sql.SQL(",").join(sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(k), sql.Identifier(k)) for k in update_keys)) if update_keys else sql.SQL("DO NOTHING")
        stmt = sql.SQL("INSERT INTO {table} ({cols}) VALUES ({p}) ON CONFLICT ({c_keys}) {action}").format(table=sql.Identifier(table_name), cols=sql.SQL(",").join(map(sql.Identifier, cols)), p=placeholders, c_keys=sql.SQL(",").join(map(sql.Identifier, conflict_keys)), action=conflict_action)
        values = [[row.get(c) for c in cols] for row in data]
        with self._get_cursor() as cur:
            cur.executemany(stmt, values)
            log_utils.info(f"Upserted {len(data)} rows into \"{table_name}\".")
        """Perform bulk upsert."""

    def upsert_wger_exercises_and_relations(self, exercises: List[Dict[str, Any]]):
        if not exercises:
            return
        exercise_data = [{"id": ex["id"], "uuid": ex["uuid"], "name": ex["name"], "description": ex["description"], "category_id": ex["category_id"]} for ex in exercises]
        self._bulk_upsert("wger_exercise", exercise_data, ["id"], ["uuid", "name", "description", "category_id"])
        equipment, primary, secondary, exercise_ids = [], [], [], [ex["id"] for ex in exercises]
        for ex in exercises:
            for eq_id in ex["equipment_ids"]:
                equipment.append({"exercise_id": ex["id"], "equipment_id": eq_id})
            for m_id in ex["primary_muscle_ids"]:
                primary.append({"exercise_id": ex["id"], "muscle_id": m_id})
            for m_id in ex["secondary_muscle_ids"]:
                secondary.append({"exercise_id": ex["id"], "muscle_id": m_id})
        with self._get_cursor() as cur:
            cur.execute(
                "DELETE FROM wger_exercise_equipment WHERE exercise_id = ANY(%s)",
                (exercise_ids,),
            )
            cur.execute(
                "DELETE FROM wger_exercise_muscle_primary WHERE exercise_id = ANY(%s)",
                (exercise_ids,),
            )
            cur.execute(
                "DELETE FROM wger_exercise_muscle_secondary WHERE exercise_id = ANY(%s)",
                (exercise_ids,),
            )
        if equipment:
            self._bulk_upsert(
                "wger_exercise_equipment",
                equipment,
                ["exercise_id", "equipment_id"],
                [],
            )
        if primary:
            self._bulk_upsert(
                "wger_exercise_muscle_primary",
                primary,
                ["exercise_id", "muscle_id"],
                [],
            )
        if secondary:
            self._bulk_upsert(
                "wger_exercise_muscle_secondary",
                secondary,
                ["exercise_id", "muscle_id"],
                [],
            )
        """Perform upsert wger exercises and relations."""

    def seed_main_lifts(self, main_lift_ids: List[int]) -> None:
        main_lift_id_list = [int(exercise_id) for exercise_id in main_lift_ids]
        with self._get_cursor() as cur:
            cur.execute(
                'UPDATE wger_exercise SET is_main_lift = true WHERE id = ANY(%s)',
                (main_lift_id_list,),
            )
        log_utils.info("Seeding of main lift flags complete.")
        """Perform seed main lifts."""

    def seed_main_lifts_and_assistance(self, main_lift_ids: List[int], assistance_pool_data: List[Tuple[int, List[Any]]]):
        main_lift_id_list = [int(exercise_id) for exercise_id in main_lift_ids]
        self.seed_main_lifts(main_lift_id_list)
        with self._get_cursor() as cur:
            assistance_values = []
            for main, assists in assistance_pool_data:
                for assist in assists:
                    if isinstance(assist, tuple):
                        assist_id, difficulty = assist
                    else:
                        assist_id, difficulty = assist, 5
                    assistance_values.append((main, assist_id, difficulty))
            cur.execute(
                "UPDATE assistance_pool SET difficulty = 0 WHERE main_exercise_id = ANY(%s)",
                (main_lift_id_list,),
            )
            if assistance_values:
                stmt = sql.SQL("""
                    INSERT INTO assistance_pool (main_exercise_id, assistance_exercise_id, difficulty)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (main_exercise_id, assistance_exercise_id)
                    DO UPDATE SET difficulty = EXCLUDED.difficulty
                """)
                cur.executemany(stmt, assistance_values)
        self.seed_default_exercise_programming_metadata(
            assistance_pool_data=assistance_pool_data,
            core_pool_data=schedule_rules.DEFAULT_CORE_POOL_DATA,
        )
        log_utils.info("Seeding of main lifts and assistance pools complete.")
        """Perform seed main lifts and assistance."""

    def seed_core_pool(self, core_pool_ids: List[int]) -> None:
        if not core_pool_ids:
            return
        with self._get_cursor() as cur:
            cur.execute(
                """
                INSERT INTO core_pool (exercise_id)
                SELECT id
                FROM wger_exercise
                WHERE id = ANY(%s)
                ON CONFLICT DO NOTHING
                """,
                (core_pool_ids,),
            )
        log_utils.info("Seeding of core pool complete.")
        """Perform seed core pool."""

    def seed_exercise_programming_metadata(self, exercise_ids: List[int]) -> None:
        if not exercise_ids:
            return
        with self._get_cursor() as cur:
            cur.execute(
                """
                INSERT INTO exercise_programming_metadata (exercise_id)
                SELECT id
                FROM wger_exercise
                WHERE id = ANY(%s)
                ON CONFLICT (exercise_id) DO NOTHING
                """,
                (exercise_ids,),
            )
        log_utils.info("Seeded missing exercise programming metadata rows.")
        """Perform seed exercise programming metadata."""

    def seed_default_exercise_programming_metadata(
        self,
        *,
        assistance_pool_data: List[Tuple[int, List[Any]]],
        core_pool_data: List[Tuple[int, int]],
    ) -> None:
        rows = self._default_programming_metadata_rows(
            assistance_pool_data=assistance_pool_data,
            core_pool_data=core_pool_data,
        )
        if not rows:
            return
        stmt = """
            INSERT INTO exercise_programming_metadata (
                exercise_id,
                difficulty,
                eligible_core,
                eligible_bench_assistance,
                eligible_squat_assistance,
                eligible_ohp_assistance,
                eligible_deadlift_assistance,
                notes,
                metadata_source
            )
            SELECT
                %(exercise_id)s,
                %(difficulty)s,
                %(eligible_core)s,
                %(eligible_bench_assistance)s,
                %(eligible_squat_assistance)s,
                %(eligible_ohp_assistance)s,
                %(eligible_deadlift_assistance)s,
                %(notes)s,
                'seed'
            WHERE EXISTS (
                SELECT 1
                FROM wger_exercise
                WHERE id = %(exercise_id)s
            )
            ON CONFLICT (exercise_id) DO NOTHING
        """
        with self._get_cursor() as cur:
            cur.executemany(stmt, rows)
        log_utils.info("Seeded default exercise programming metadata.")
        """Perform seed default exercise programming metadata."""

    def _default_programming_metadata_rows(
        self,
        *,
        assistance_pool_data: List[Tuple[int, List[Any]]],
        core_pool_data: List[Tuple[int, int]],
    ) -> List[Dict[str, Any]]:
        rows: Dict[int, Dict[str, Any]] = {}

        def ensure_row(exercise_id: int, difficulty: int, notes: str) -> Dict[str, Any]:
            row = rows.setdefault(
                exercise_id,
                {
                    "exercise_id": exercise_id,
                    "difficulty": difficulty,
                    "eligible_core": False,
                    "eligible_bench_assistance": False,
                    "eligible_squat_assistance": False,
                    "eligible_ohp_assistance": False,
                    "eligible_deadlift_assistance": False,
                    "notes": notes,
                },
            )
            if row["difficulty"] == 0 or (difficulty > 0 and difficulty < row["difficulty"]):
                row["difficulty"] = difficulty
            if notes and notes not in str(row.get("notes") or ""):
                row["notes"] = "; ".join(part for part in (row.get("notes"), notes) if part)
            return row

        role_by_main = {
            schedule_rules.BENCH_ID: "eligible_bench_assistance",
            schedule_rules.SQUAT_ID: "eligible_squat_assistance",
            schedule_rules.OHP_ID: "eligible_ohp_assistance",
            schedule_rules.DEADLIFT_ID: "eligible_deadlift_assistance",
        }

        for main_lift_id, assists in assistance_pool_data:
            role_flag = role_by_main.get(main_lift_id)
            if role_flag is None:
                continue
            for assist in assists:
                if isinstance(assist, tuple):
                    assist_id, difficulty = assist
                else:
                    assist_id, difficulty = assist, 0
                row = ensure_row(
                    int(assist_id),
                    int(difficulty),
                    "Seeded from curated assistance defaults.",
                )
                if int(difficulty) > 0:
                    row[role_flag] = True

        for exercise_id, difficulty in core_pool_data:
            row = ensure_row(
                int(exercise_id),
                int(difficulty),
                "Seeded from curated core defaults.",
            )
            if int(difficulty) > 0:
                row["eligible_core"] = True

        return list(rows.values())
        """Perform default programming metadata rows."""

    # ----------------------------------------------
    # --- Metrics, Summaries & Views ---
    # ----------------------------------------------
    def get_health_history_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
        *,
        timezone_name: str = "Europe/London",
    ) -> List[Dict[str, Any]]:
        """Derive health rows from exactly one authorized ownership scope.

        Natural-key duplicates across the owned and legacy lanes are ranked
        before aggregation. Owned Apple observations win at
        ``metric/device/timestamp``, heart-rate and sleep summaries win at
        ``device/date``, and Withings values win independently per metric at
        ``date`` so legacy can fill only genuinely missing values.
        """

        command = current_target()
        if command is not None and profile_id != command.profile_id:
            raise ValueError("Command health profile mismatch")
        if start_date > end_date:
            return []
        sql_text = """
            WITH access AS (
                SELECT
                    %(profile_id)s::bigint AS profile_id,
                    (
                        %(profile_id)s::bigint IS NULL
                        OR EXISTS (
                            SELECT 1
                            FROM user_profiles AS requested_profile
                            WHERE requested_profile.id = %(profile_id)s::bigint
                              AND requested_profile.is_default = true
                              AND requested_profile.is_active = true
                        )
                    ) AND %(allow_legacy)s AS may_read_legacy
            ),
            withings_owned AS (
                SELECT w.*
                FROM withings_daily AS w, access
                WHERE access.profile_id IS NOT NULL
                  AND w.profile_id = access.profile_id
                  AND w.date BETWEEN %(start_date)s AND %(end_date)s
            ),
            withings_legacy AS (
                SELECT w.*
                FROM withings_daily AS w, access
                WHERE access.may_read_legacy
                  AND w.profile_id IS NULL
                  AND w.date BETWEEN %(start_date)s AND %(end_date)s
            ),
            withings AS (
                SELECT
                    COALESCE(owned.date, legacy.date) AS date,
                    COALESCE(owned.weight_kg, legacy.weight_kg) AS weight_kg,
                    COALESCE(owned.body_fat_pct, legacy.body_fat_pct) AS body_fat_pct,
                    COALESCE(owned.muscle_pct, legacy.muscle_pct) AS muscle_pct,
                    COALESCE(owned.water_pct, legacy.water_pct) AS water_pct,
                    COALESCE(owned.fat_free_mass_kg, legacy.fat_free_mass_kg)
                        AS fat_free_mass_kg,
                    COALESCE(owned.fat_mass_kg, legacy.fat_mass_kg) AS fat_mass_kg,
                    COALESCE(owned.muscle_mass_kg, legacy.muscle_mass_kg)
                        AS muscle_mass_kg,
                    COALESCE(owned.water_mass_kg, legacy.water_mass_kg) AS water_mass_kg,
                    COALESCE(owned.bone_mass_kg, legacy.bone_mass_kg) AS bone_mass_kg,
                    COALESCE(owned.visceral_fat_index, legacy.visceral_fat_index)
                        AS visceral_fat_index,
                    COALESCE(owned.bmr_kcal_day, legacy.bmr_kcal_day) AS bmr_kcal_day,
                    COALESCE(
                        owned.nerve_health_score_feet,
                        legacy.nerve_health_score_feet
                    ) AS nerve_health_score_feet,
                    COALESCE(owned.metabolic_age_years, legacy.metabolic_age_years)
                        AS metabolic_age_years
                FROM withings_owned AS owned
                FULL JOIN withings_legacy AS legacy USING (date)
            ),
            apple_authorized AS (
                SELECT
                    dm.*,
                    row_number() OVER (
                        PARTITION BY dm.metric_id, dm.device_id, dm.date
                        ORDER BY (dm.profile_id IS NOT NULL) DESC, dm.health_record_id DESC
                    ) AS ownership_rank
                FROM "DailyMetric" AS dm, access
                WHERE dm.date >= (%(start_date)s::timestamp AT TIME ZONE %(timezone_name)s)
                  AND dm.date < ((%(end_date)s::date + 1)::timestamp AT TIME ZONE %(timezone_name)s)
                  AND (
                      dm.profile_id = access.profile_id
                      OR (access.may_read_legacy AND dm.profile_id IS NULL)
                  )
            ),
            apple_metrics AS (
                SELECT
                    (dm.date AT TIME ZONE %(timezone_name)s)::date AS date,
                    SUM(dm.value) FILTER (WHERE mt.name = 'step_count') AS steps,
                    SUM(dm.value) FILTER (WHERE mt.name = 'apple_exercise_time')
                        AS exercise_minutes,
                    SUM(dm.value) FILTER (WHERE mt.name = 'active_energy') * 0.239006
                        AS calories_active,
                    SUM(dm.value) FILTER (WHERE mt.name = 'basal_energy_burned') * 0.239006
                        AS calories_resting,
                    SUM(dm.value) FILTER (WHERE mt.name = 'apple_stand_time')
                        AS stand_minutes,
                    SUM(dm.value) FILTER (WHERE mt.name = 'distance_walking_running') * 1000
                        AS distance_m,
                    SUM(dm.value) FILTER (WHERE mt.name = 'flights_climbed')
                        AS flights_climbed,
                    AVG(dm.value) FILTER (WHERE mt.name = 'respiratory_rate')
                        AS respiratory_rate,
                    AVG(dm.value) FILTER (WHERE mt.name = 'walking_heart_rate_average')
                        AS walking_hr_avg,
                    AVG(dm.value) FILTER (WHERE mt.name = 'blood_oxygen_saturation')
                        AS blood_oxygen_saturation,
                    AVG(dm.value) FILTER (
                        WHERE mt.name = 'apple_sleeping_wrist_temperature'
                    ) AS wrist_temperature,
                    SUM(dm.value) FILTER (WHERE mt.name = 'time_in_daylight')
                        AS time_in_daylight,
                    AVG(dm.value) FILTER (WHERE mt.name = 'cardio_recovery')
                        AS cardio_recovery,
                    AVG(dm.value) FILTER (WHERE mt.name = 'resting_heart_rate')
                        AS hr_resting,
                    AVG(dm.value) FILTER (WHERE mt.name = 'hrv_sdnn_ms') AS hrv_sdnn_ms,
                    AVG(dm.value) FILTER (WHERE mt.name = 'vo2_max') AS vo2_max
                FROM apple_authorized AS dm
                JOIN "MetricType" AS mt ON mt.metric_id = dm.metric_id
                WHERE dm.ownership_rank = 1
                GROUP BY (dm.date AT TIME ZONE %(timezone_name)s)::date
            ),
            hr_authorized AS (
                SELECT
                    hr.*,
                    row_number() OVER (
                        PARTITION BY hr.device_id, hr.date
                        ORDER BY (hr.profile_id IS NOT NULL) DESC, hr.health_record_id DESC
                    ) AS ownership_rank
                FROM "DailyHeartRateSummary" AS hr, access
                WHERE hr.date BETWEEN %(start_date)s AND %(end_date)s
                  AND (
                      hr.profile_id = access.profile_id
                      OR (access.may_read_legacy AND hr.profile_id IS NULL)
                  )
            ),
            heart_rate AS (
                SELECT
                    date,
                    MIN(hr_min) AS hr_min,
                    AVG(hr_avg) AS hr_avg,
                    MAX(hr_max) AS hr_max
                FROM hr_authorized
                WHERE ownership_rank = 1
                GROUP BY date
            ),
            sleep_authorized AS (
                SELECT
                    sleep.*,
                    row_number() OVER (
                        PARTITION BY sleep.device_id, sleep.date
                        ORDER BY
                            (sleep.profile_id IS NOT NULL) DESC,
                            sleep.health_record_id DESC
                    ) AS ownership_rank
                FROM "DailySleepSummary" AS sleep, access
                WHERE sleep.date BETWEEN %(start_date)s AND %(end_date)s
                  AND (
                      sleep.profile_id = access.profile_id
                      OR (access.may_read_legacy AND sleep.profile_id IS NULL)
                  )
            ),
            sleep AS (
                SELECT DISTINCT ON (date)
                    date,
                    total_sleep_hrs,
                    core_hrs,
                    deep_hrs,
                    rem_hrs,
                    awake_hrs
                FROM sleep_authorized
                WHERE ownership_rank = 1
                ORDER BY date, total_sleep_hrs DESC, health_record_id DESC
            ),
            dates AS (
                SELECT date FROM withings
                UNION SELECT date FROM apple_metrics
                UNION SELECT date FROM heart_rate
                UNION SELECT date FROM sleep
            )
            SELECT
                dates.date,
                w.weight_kg,
                w.body_fat_pct,
                w.muscle_pct,
                w.water_pct,
                w.fat_free_mass_kg,
                w.fat_mass_kg,
                w.muscle_mass_kg,
                w.water_mass_kg,
                w.bone_mass_kg,
                w.visceral_fat_index,
                w.bmr_kcal_day,
                w.nerve_health_score_feet,
                w.metabolic_age_years,
                am.steps,
                am.exercise_minutes,
                am.calories_active,
                am.calories_resting,
                am.stand_minutes,
                am.distance_m,
                am.flights_climbed,
                am.respiratory_rate,
                am.walking_hr_avg,
                am.blood_oxygen_saturation,
                am.wrist_temperature,
                am.time_in_daylight,
                am.cardio_recovery,
                am.hr_resting,
                am.hrv_sdnn_ms,
                am.vo2_max,
                hr.hr_avg,
                hr.hr_max,
                hr.hr_min,
                (sleep.total_sleep_hrs * 60)::numeric AS sleep_total_minutes,
                ((sleep.core_hrs + sleep.deep_hrs + sleep.rem_hrs) * 60)::numeric
                    AS sleep_asleep_minutes,
                (sleep.rem_hrs * 60)::numeric AS sleep_rem_minutes,
                (sleep.deep_hrs * 60)::numeric AS sleep_deep_minutes,
                (sleep.core_hrs * 60)::numeric AS sleep_core_minutes,
                (sleep.awake_hrs * 60)::numeric AS sleep_awake_minutes
            FROM dates
            LEFT JOIN withings AS w USING (date)
            LEFT JOIN apple_metrics AS am USING (date)
            LEFT JOIN heart_rate AS hr USING (date)
            LEFT JOIN sleep USING (date)
            ORDER BY dates.date ASC;
        """
        with self._get_cursor() as cur:
            cur.execute(
                sql_text,
                {
                    "profile_id": profile_id,
                    "start_date": start_date,
                    "end_date": end_date,
                    "timezone_name": timezone_name,
                    "allow_legacy": current_target() is None,
                },
            )
            return [dict(row) for row in cur.fetchall()]

    def get_strength_facts_for_profile(self, profile_id, *, start_date, end_date):
        from pete_e.infrastructure.scoped_strength_repository import (
            ScopedStrengthRepository,
        )

        return ScopedStrengthRepository(self.pool).facts(
            profile_id, start_date, end_date
        )

    def get_strength_history_for_profile(
        self, profile_id, start_date, end_date, *, timezone_name
    ):
        from pete_e.infrastructure.scoped_strength_repository import (
            ScopedStrengthRepository,
        )

        return ScopedStrengthRepository(self.pool).history(
            profile_id, start_date, end_date, timezone_name=timezone_name
        )

    def get_global_strength_history(
        self,
        start_date: date,
        end_date: date,
    ) -> List[Dict[str, Any]]:
        """Return only the deliberately global Wger strength-volume fact."""
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")

        sql_text = """
            SELECT
                date,
                SUM(COALESCE(weight_kg, 0) * COALESCE(reps, 0)) AS strength_volume_kg
            FROM wger_logs
            WHERE date BETWEEN %s AND %s
            GROUP BY date
            ORDER BY date ASC;
        """
        with self._get_cursor() as cur:
            cur.execute(sql_text, (start_date, end_date))
            return [dict(row) for row in cur.fetchall()]

    def get_global_strength_metrics_overview(
        self,
        target_date: date,
    ) -> Tuple[List[str], List[Tuple[Any, ...]]]:
        """Return Big Four overview rows without reading global health."""
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")

        sql_text = """
            SELECT * FROM sp_get_exercise_volume_overview(615, %s)
            UNION ALL
            SELECT * FROM sp_get_exercise_volume_overview(73, %s)
            UNION ALL
            SELECT * FROM sp_get_exercise_volume_overview(184, %s)
            UNION ALL
            SELECT * FROM sp_get_exercise_volume_overview(566, %s)
        """
        with self._get_cursor() as cur:
            cur.execute(sql_text, (target_date,) * 4)
            rows = cur.fetchall()
            columns = [desc.name for desc in cur.description] if cur.description else []
        return columns, rows

    def get_daily_summary(self, target_date: date) -> Optional[Dict[str, Any]]:
        """Return the trusted legacy global daily_summary row for a date."""
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        if not isinstance(target_date, date):
            raise TypeError("target_date must be a date instance")

        sql = "SELECT * FROM daily_summary WHERE date = %s LIMIT 1;"
        with self._get_cursor() as cur:
            cur.execute(sql, (target_date,))
            row = cur.fetchone()

        if not row:
            return None
        return dict(row)

    def get_historical_data(self, start_date: date, end_date: date) -> List[Dict[str, Any]]:
        """Return trusted legacy global daily_summary history."""
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")

        sql = "SELECT * FROM daily_summary WHERE date BETWEEN %s AND %s ORDER BY date ASC;"
        with self._get_cursor() as cur:
            cur.execute(sql, (start_date, end_date))
            return cur.fetchall()
        """Perform get historical data."""

    def get_data_for_validation(self, week_start: date) -> Dict[str, Any]:
        """Return validation data for the null-profile legacy plan lane."""

        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        return self._get_data_for_validation(
            week_start,
            profile_id=None,
            plan_id=None,
        )

    def get_data_for_validation_for_profile(
        self,
        profile_id: int,
        week_start: date,
    ) -> Dict[str, Any]:
        """Return validation data selected from exactly one profile plan lane."""

        self._require_profile_id(profile_id)
        return self._get_data_for_validation(
            week_start,
            profile_id=profile_id,
            plan_id=None,
        )

    def get_data_for_validation_for_plan(
        self,
        plan_id: int,
        week_start: date,
    ) -> Dict[str, Any]:
        """Return scoped training comparisons for exactly one persisted plan."""

        owner = self.get_plan_owner(plan_id)
        if owner is None:
            raise ValueError("plan is unavailable")
        raw_profile_id = owner.get("profile_id")
        profile_id = int(raw_profile_id) if raw_profile_id is not None else None
        return self._get_data_for_validation(
            week_start,
            profile_id=profile_id,
            plan_id=plan_id,
        )

    def _get_data_for_validation(
        self,
        week_start: date,
        *,
        profile_id: int | None,
        plan_id: int | None,
    ) -> Dict[str, Any]:
        """Select the plan before obtaining source-owned training comparisons.

        Health is deliberately absent here. ``ValidationService`` adds it from
        the profile-scoped source boundary after the plan owner is known.
        """

        self._check_command_profile(profile_id)
        if not isinstance(week_start, date):
            raise TypeError("week_start must be a date instance")

        previous_week_start = week_start - timedelta(days=7)
        previous_week_end = week_start - timedelta(days=1)

        sql = """
            WITH candidate_plan AS (
                SELECT id, start_date, weeks
                FROM training_plans
                WHERE profile_id IS NOT DISTINCT FROM %(profile_id)s
                  AND (
                      (%(plan_id)s IS NULL AND is_active = TRUE)
                      OR id = %(plan_id)s
                  )
                ORDER BY id DESC
                LIMIT 1
            ),
            fallback_plan AS (
                SELECT id, start_date, weeks
                FROM training_plans
                WHERE %(plan_id)s IS NULL
                  AND %(profile_id)s IS NULL
                  AND start_date = %(week_start)s
                  AND profile_id IS NULL
                ORDER BY id DESC
                LIMIT 1
            ),
            selected_plan AS (
                SELECT *
                FROM (
                    SELECT cp.id, cp.start_date, cp.weeks, 1 AS priority FROM candidate_plan cp
                    UNION ALL
                    SELECT fp.id, fp.start_date, fp.weeks, 2 AS priority FROM fallback_plan fp
                ) ranked
                ORDER BY priority
                LIMIT 1
            ),
            plan_context AS (
                SELECT
                    sp.id AS plan_id,
                    sp.start_date,
                    sp.weeks,
                    ((%(week_start)s::date - sp.start_date) / 7)::int + 1 AS upcoming_week_number,
                    GREATEST(((%(week_start)s::date - sp.start_date) / 7)::int, 0) AS prior_week_number,
                    %(previous_week_start)s::date AS prior_week_start,
                    %(previous_week_end)s::date AS prior_week_end
                FROM selected_plan sp
            )
            SELECT
                '[]'::json AS historical_rows,
                '[]'::json AS planned_rows,
                '[]'::json AS actual_rows,
                (SELECT row_to_json(pc) FROM plan_context pc) AS plan
        """

        params = {
            "profile_id": profile_id,
            "plan_id": plan_id,
            "week_start": week_start,
            "previous_week_start": previous_week_start,
            "previous_week_end": previous_week_end,
        }

        with self._get_cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone() or {}

        def _normalise_date_fields(
            records: Any, date_keys: Tuple[str, ...] = ("date",)
        ) -> List[Any]:
            """Ensure JSON-aggregated rows have :class:`date` instances where expected."""

            if not isinstance(records, list):
                return [] if records is None else list(records)

            normalised: List[Any] = []
            for record in records:
                if not isinstance(record, dict):
                    normalised.append(record)
                    continue

                updated = dict(record)
                for key in date_keys:
                    value = updated.get(key)
                    if isinstance(value, date):
                        continue
                    if isinstance(value, datetime):
                        updated[key] = value.date()
                        continue
                    if isinstance(value, str):
                        try:
                            updated[key] = date.fromisoformat(value)
                        except ValueError:
                            # Leave the original value untouched if it isn't ISO formatted.
                            pass
                normalised.append(updated)

            return normalised

        historical_rows = _normalise_date_fields(row.get("historical_rows") or [])
        planned_rows = row.get("planned_rows") or []
        actual_rows = _normalise_date_fields(row.get("actual_rows") or [])
        plan_info = row.get("plan")
        if isinstance(plan_info, dict):
            plan_info = dict(plan_info)
            for key in ("start_date", "prior_week_start", "prior_week_end"):
                value = plan_info.get(key)
                if isinstance(value, datetime):
                    plan_info[key] = value.date()
                elif isinstance(value, str):
                    try:
                        plan_info[key] = date.fromisoformat(value)
                    except ValueError:
                        continue

        strength = {
            "status": "unavailable",
            "reason": "legacy_plan_has_no_source_authority",
        }
        planned_rows, actual_rows = [], []
        if profile_id is not None and isinstance(plan_info, dict):
            from pete_e.infrastructure.scoped_strength_repository import (
                ScopedStrengthRepository,
            )

            strength = ScopedStrengthRepository(self.pool).comparison(
                profile_id, plan_info["plan_id"], previous_week_start, previous_week_end
            )
            if strength["status"] == "available":
                planned_rows, actual_rows = (
                    strength["planned_rows"],
                    strength["actual_rows"],
                )
        return {
            "plan": plan_info,
            "strength_evidence": strength,
            "historical_rows": historical_rows,
            "planned_rows": planned_rows,
            "actual_rows": actual_rows,
        }

    def get_historical_metrics(self, days: int) -> List[Dict[str, Any]]:
        """Return trusted legacy global daily_summary history."""

        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        sql = "SELECT * FROM daily_summary ORDER BY date DESC LIMIT %s;"
        with self._get_cursor() as cur:
            cur.execute(sql, (days,))
            return list(reversed(cur.fetchall()))
        """Perform get historical metrics."""

    def get_recent_running_workouts(
        self,
        *,
        days: int = 180,
        end_date: date | None = None,
    ) -> List[Dict[str, Any]]:
        """Return recent Apple workouts that are explicitly running sessions."""

        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        resolved_end = end_date or date.today()
        resolved_start = resolved_end - timedelta(days=max(1, days) - 1)
        sql = """
            SELECT
                w.workout_id,
                w.start_time::date AS workout_date,
                w.start_time,
                wt.name AS workout_type,
                w.duration_sec,
                w.total_distance_km,
                CASE
                    WHEN w.total_distance_km > 0
                    THEN ROUND((w.duration_sec / 60.0 / w.total_distance_km)::numeric, 2)
                    ELSE NULL
                END AS pace_min_per_km,
                ROUND(avg(hr.hr_avg)::numeric, 1) AS avg_hr,
                max(hr.hr_max) AS max_hr,
                ROUND(w.elevation_gain_m::numeric, 1) AS elevation_gain_m
            FROM "Workout" w
            JOIN "WorkoutType" wt ON wt.type_id = w.type_id
            LEFT JOIN "WorkoutHeartRate" hr ON hr.workout_id = w.workout_id
            WHERE w.start_time::date BETWEEN %s AND %s
              AND w.total_distance_km IS NOT NULL
              AND w.total_distance_km > 0
              AND (
                  lower(wt.name) LIKE '%%run%%'
                  OR lower(wt.name) LIKE '%%jog%%'
              )
            GROUP BY
                w.workout_id,
                w.start_time,
                wt.name,
                w.duration_sec,
                w.total_distance_km,
                w.elevation_gain_m
            ORDER BY w.start_time DESC;
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (resolved_start, resolved_end))
            return cur.fetchall()

    def get_recent_running_workouts_for_profile(
        self,
        profile_id: int | None,
        *,
        days: int = 180,
        end_date: date | None = None,
    ) -> List[Dict[str, Any]]:
        """Return Apple running sessions from one authorized ownership scope.

        The active persisted default may combine its owned rows with NULL-owned
        legacy rows. Other persisted profiles receive only their rows, while a
        settings-only identity receives only the legacy lane. Apple workout UUID
        is the source natural identity, so distinct same-day sessions remain
        distinct and an exact identity can be returned at most once.
        """

        self._check_command_profile(profile_id)
        resolved_end = end_date or local_today(date.today)
        resolved_start = resolved_end - timedelta(days=max(1, days) - 1)
        sql = """
            WITH access AS (
                SELECT
                    %(profile_id)s::bigint AS profile_id,
                    (
                        %(profile_id)s::bigint IS NULL
                        OR EXISTS (
                            SELECT 1
                            FROM user_profiles AS requested_profile
                            WHERE requested_profile.id = %(profile_id)s::bigint
                              AND requested_profile.is_default = true
                              AND requested_profile.is_active = true
                        )
                    ) AND %(allow_legacy)s AS may_read_legacy
            ),
            authorized_workouts AS (
                SELECT
                    w.*,
                    row_number() OVER (
                        PARTITION BY w.workout_id
                        ORDER BY (w.profile_id IS NOT NULL) DESC
                    ) AS ownership_rank
                FROM "Workout" AS w, access
                WHERE w.start_time::date BETWEEN %(start_date)s AND %(end_date)s
                  AND (
                      w.profile_id = access.profile_id
                      OR (access.may_read_legacy AND w.profile_id IS NULL)
                  )
            )
            SELECT
                w.workout_id,
                w.start_time::date AS workout_date,
                w.start_time,
                wt.name AS workout_type,
                w.duration_sec,
                w.total_distance_km,
                CASE
                    WHEN w.total_distance_km > 0
                    THEN ROUND((w.duration_sec / 60.0 / w.total_distance_km)::numeric, 2)
                    ELSE NULL
                END AS pace_min_per_km,
                ROUND(avg(hr.hr_avg)::numeric, 1) AS avg_hr,
                max(hr.hr_max) AS max_hr,
                ROUND(w.elevation_gain_m::numeric, 1) AS elevation_gain_m
            FROM authorized_workouts AS w
            JOIN "WorkoutType" AS wt ON wt.type_id = w.type_id
            LEFT JOIN "WorkoutHeartRate" AS hr ON hr.workout_id = w.workout_id
            WHERE w.ownership_rank = 1
              AND w.total_distance_km IS NOT NULL
              AND w.total_distance_km > 0
              AND (
                  lower(wt.name) LIKE '%%run%%'
                  OR lower(wt.name) LIKE '%%jog%%'
              )
            GROUP BY
                w.workout_id,
                w.start_time,
                wt.name,
                w.duration_sec,
                w.total_distance_km,
                w.elevation_gain_m
            ORDER BY w.start_time DESC, w.workout_id;
        """
        with self._get_cursor() as cur:
            cur.execute(
                sql,
                {
                    "allow_legacy": current_target() is None, "profile_id": profile_id,
                    "start_date": resolved_start,
                    "end_date": resolved_end,
                },
            )
            return cur.fetchall()

    def get_recent_strength_workouts(
        self,
        *,
        days: int = 14,
        end_date: date | None = None,
    ) -> List[Dict[str, Any]]:
        """Return recent strength logs grouped by day and exercise."""

        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        resolved_end = end_date or date.today()
        resolved_start = resolved_end - timedelta(days=max(1, days) - 1)
        sql = """
            SELECT
                wl.date AS workout_date,
                wl.exercise_id,
                ex.name AS exercise_name,
                COUNT(*)::int AS sets,
                SUM(wl.reps)::int AS reps,
                ROUND(SUM(COALESCE(wl.weight_kg, 0) * wl.reps)::numeric, 1) AS volume_kg,
                ROUND(MAX(wl.weight_kg)::numeric, 1) AS top_weight_kg,
                ROUND(AVG(wl.rir)::numeric, 1) AS avg_rir
            FROM wger_logs wl
            LEFT JOIN wger_exercise ex ON ex.id = wl.exercise_id
            WHERE wl.date BETWEEN %s AND %s
            GROUP BY wl.date, wl.exercise_id, ex.name
            ORDER BY wl.date DESC, volume_kg DESC NULLS LAST, wl.exercise_id;
        """
        with self._get_cursor() as cur:
            cur.execute(sql, (resolved_start, resolved_end))
            return cur.fetchall()

    def get_metrics_overview(self, target_date: date) -> Tuple[List[str], List[Tuple[Any, ...]]]:
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        return self._call_function("sp_metrics_overview", target_date)
        """Perform get metrics overview."""

    def record_coach_voice_payload(
        self,
        *,
        message_type: str,
        schema_version: str,
        request_payload: Dict[str, Any],
        prompt_messages: List[Dict[str, str]],
        response_text: str | None,
        fallback_text: str,
        final_text: str,
        model: str | None,
        status: str,
        duration_ms: int | None,
        error: str | None,
    ) -> None:
        sql_text = """
            INSERT INTO coach_voice_payloads (
                message_type,
                schema_version,
                model,
                status,
                duration_ms,
                request_payload,
                prompt_messages,
                response_text,
                fallback_text,
                final_text,
                error
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        with self._get_cursor() as cur:
            cur.execute(
                sql_text,
                (
                    message_type,
                    schema_version,
                    model,
                    status,
                    duration_ms,
                    Json(request_payload or {}, dumps=_json_dumps_safe),
                    Json(prompt_messages or [], dumps=_json_dumps_safe),
                    response_text,
                    fallback_text,
                    final_text,
                    error,
                ),
            )
        """Perform record coach voice payload."""
    
    def refresh_daily_summary(self, days: int = 7) -> None:
        end_date = local_today(date.today)
        start_date = end_date - timedelta(days=days)
        with self._get_cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(1600160018)")
            cur.execute("SELECT sp_refresh_daily_summary(%s, %s);", (start_date, end_date))
            cur.execute("SELECT sp_upsert_body_age_range(%s, %s, %s);", (start_date, end_date, settings.USER_DATE_OF_BIRTH))
            cur.execute("SELECT sp_refresh_daily_summary(%s, %s);", (start_date, end_date))
        log_utils.info(f"Refreshed body_age_daily and daily_summary for last {days} days.")
        """Perform refresh daily summary."""


    def get_plan_muscle_volume(self, plan_id: int, week_number: int) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM plan_muscle_volume WHERE plan_id = %s AND week_number = %s;"
        with self._get_cursor() as cur:
            cur.execute(sql, (plan_id, week_number))
            return cur.fetchall()
        """Perform get plan muscle volume."""

    def get_actual_muscle_volume(self, start_date: date, end_date: date) -> List[Dict[str, Any]]:
        if current_target() is not None:
            raise ValueError("Explicit profile commands cannot read global personal facts")
        sql = "SELECT * FROM actual_muscle_volume WHERE date BETWEEN %s AND %s;"
        with self._get_cursor() as cur:
            cur.execute(sql, (start_date, end_date))
            return cur.fetchall()
        """Perform get actual muscle volume."""

    def refresh_plan_view(self) -> None:
        with self._get_cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(1600160018)")
            cur.execute("REFRESH MATERIALIZED VIEW plan_muscle_volume;")
        """Perform refresh plan view."""
    
    def refresh_actual_view(self) -> None:
        with self._get_cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(1600160018)")
            cur.execute("REFRESH MATERIALIZED VIEW actual_muscle_volume;")
        """Perform refresh actual view."""

    # ----------------------------------------------
    # --- Export & Validation Logging ---
    # ----------------------------------------------
    # Historical wger_export_log rows are retained by migration only. Operational
    # exports use PostgresWgerExportRepository; unscoped skip/write ports are retired.
    def save_validation_log(self, tag: str, adjustments: List[str]) -> None:
        # This was just a log message, so we'll keep it that way.
        log_utils.info(f"[VALIDATION] {tag}: {adjustments}")
        """Perform save validation log."""
    def _call_function(self, function_name: str, *params: Any) -> Tuple[List[str], List[Tuple[Any, ...]]]:
        """Execute a SQL function and return column names and rows."""
        with self._get_cursor(use_dict_row=False) as cur:
            if params:
                placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in params)
                stmt = sql.SQL("SELECT * FROM {function_name}({params});").format(
                    function_name=sql.Identifier(function_name),
                    params=placeholders,
                )
            else:
                stmt = sql.SQL("SELECT * FROM {function_name}();").format(
                    function_name=sql.Identifier(function_name)
                )

            cur.execute(stmt, params)
            rows = cur.fetchall()
            columns = [desc[0] for desc in cur.description]
        return columns, rows
