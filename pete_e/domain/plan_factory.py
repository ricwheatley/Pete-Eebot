# pete_e/domain/plan_factory.py
"""
Contains the business logic for constructing different types of training plans.
This factory creates in-memory representations of plans, which are then
persisted by an application service.
"""
from __future__ import annotations
import hashlib
import random
from datetime import date
from typing import Dict, Any, List, Mapping, Optional

from pete_e.domain.configuration import get_settings
from pete_e.domain.planner_flags import PlannerFeatureFlags
from pete_e.domain import schedule_rules
from pete_e.domain.repositories import PlanRepository
from pete_e.domain.prescription_validation import calculate_target_weight
from pete_e.domain.running_planner import RunningGoal, RunningPlanner
from pete_e.domain.strength_programme import (
    PETE_531_STRENGTH_TEMPLATE,
    StrengthProgrammeTemplate,
    StrengthSlotAssignment,
)
from pete_e.domain.coordinator_evidence import project as project_coordinator_evidence
from pete_e.domain.plan_generation_context import PlanGenerationContext
from pete_e.domain.unified_load_coordinator import UnifiedLoadCoordinator

class PlanFactory:
    """Creates structured, in-memory representations of training plans."""

    def __init__(
        self,
        plan_repository: PlanRepository,
        *,
        planner_feature_flags: PlannerFeatureFlags | None = None,
    ):
        """
        Requires a PlanRepository to fetch necessary data like assistance pools
        and core exercise IDs.
        """
        self.plan_repository = plan_repository
        self.planner_feature_flags = (
            planner_feature_flags
            if planner_feature_flags is not None
            else get_settings().planner_feature_flags
        )
        self.running_planner = RunningPlanner()

    def _pick_random(self, items: List[Any], k: int) -> List[Any]:
        """Safely picks k random items from a list."""
        if not items:
            return []
        k = min(k, len(items))
        return random.sample(items, k)

    def _get_target_weight(self, tms: Dict[str, float], lift_id: int, percent: float, *, profile_id: int | None) -> Optional[float]:
        """Calculates the target weight from a training max and percentage."""
        lift_code = schedule_rules.LIFT_CODE_BY_ID.get(lift_id)
        if not lift_code:
            return None
        
        training_max = tms.get(lift_code)
        if training_max is None:
            return None
            
        return calculate_target_weight(training_max, percent, legacy_grid=profile_id is None)

    def _workout_sort_key(self, workout: Dict[str, Any]) -> tuple[int, int, str]:
        details = workout.get("details")
        return (
            int(workout.get("day_of_week") or 0),
            schedule_rules.workout_display_order(
                is_cardio=bool(workout.get("is_cardio")),
                exercise_id=workout.get("exercise_id"),
                workout_type=workout.get("type"),
                details=details if isinstance(details, dict) else None,
            ),
            str(workout.get("scheduled_time") or ""),
        )
        """Perform workout sort key."""

    def create_unified_531_block_plan(
        self,
        start_date: date,
        training_maxes: Dict[str, float],
        *,
        running_goal: RunningGoal | None = None,
        health_metrics: List[Dict[str, Any]] | None = None,
        recent_runs: List[Dict[str, Any]] | None = None,
        slot_assignments: Mapping[str, StrengthSlotAssignment] | None = None,
        profile_id: int | None = None,
        snapshot: PlanGenerationContext | None = None,
    ) -> Dict[str, Any]:
        """Build a 4-week 5/3/1 block via the unified coordinator."""
        coordinator = UnifiedLoadCoordinator(feature_flags=self.planner_feature_flags)
        evidence = None
        observation_cutoff = None
        if snapshot is not None:
            if (
                snapshot.generation_date != start_date
                or snapshot.athlete_ref.profile_id != profile_id
                or snapshot.training_maxes != training_maxes
            ):
                raise ValueError("Factory inputs disagree with snapshot")
            evidence = project_coordinator_evidence(snapshot)
            observation_cutoff = snapshot.observation_cutoff
            running_goal = snapshot.running_goal
            health_metrics = snapshot.copy_health_observations()
            recent_runs = snapshot.copy_running_observations()
        weeks_in_plan = 4
        plan_weeks: List[Dict[str, Any]] = []
        trace_by_week: Dict[str, List[Dict[str, Any]]] = {}

        supplied_assignments = (
            self._validate_slot_assignments(slot_assignments)
            if slot_assignments is not None
            else None
        )
        if supplied_assignments is None:
            difficulty_state = self._load_difficulty_state(
                min(start_date, snapshot.command_day) if snapshot and snapshot.command_day else start_date,
                profile_id=profile_id,
            )
            difficulty_cap = self._difficulty_cap_from_state(difficulty_state)
            core_candidates = self._get_core_candidates(difficulty_cap)
            core_candidate_count = len(core_candidates)
            assistance_candidate_counts: Dict[str, int] = {}
        else:
            difficulty_cap = max(
                assignment.difficulty_cap_used
                for assignment in supplied_assignments.values()
            )
            difficulty_state = {
                "current_cap": difficulty_cap,
                "source": "strength_episode_slot_assignments",
                "evidence": {"available": True, "persisted_assignment": True},
            }
            core_candidates = []
            core_candidate_count = max(
                supplied_assignments[f"{lift_code}.core"].eligible_candidate_count
                for lift_code in ("bench", "squat", "ohp", "deadlift")
            )
            assistance_candidate_counts = {
                lift_code: max(
                    supplied_assignments[
                        f"{lift_code}.assistance.1"
                    ].eligible_candidate_count,
                    supplied_assignments[
                        f"{lift_code}.assistance.2"
                    ].eligible_candidate_count,
                )
                for lift_code in ("bench", "squat", "ohp", "deadlift")
            }

        def rest_slot(group: str) -> dict:
            # Carry the template role through the mapper independently of labels.
            return {"details": {"rest_group": group}} if profile_id is not None else {}

        for week_num in range(1, weeks_in_plan + 1):
            is_deload_week = (week_num == 4)
            week_workouts: List[Dict[str, Any]] = []

            strength_candidates = []
            for dow, main_lift_id in schedule_rules.MAIN_LIFT_BY_DOW.items():
                # 1. Add Cardio/Blaze Session
                blaze_time = schedule_rules.BLAZE_TIMES.get(dow)
                if blaze_time:
                    week_workouts.append({
                        "day_of_week": dow, "exercise_id": schedule_rules.BLAZE_ID,
                        "sets": 1, "reps": 1, "is_cardio": True,
                        "scheduled_time": blaze_time.strftime("%H:%M:%S")
                    })

                session_start = len(week_workouts)
                # 2. Add Main Lift (classic 5/3/1 sets)
                slot_time = schedule_rules.weight_slot_for_day(dow)
                slot_str = slot_time.strftime("%H:%M:%S") if slot_time else None
                for index, set_scheme in enumerate(schedule_rules.get_main_set_scheme(week_num)):
                    percent = set_scheme["percent"]
                    target_weight = self._get_target_weight(training_maxes, main_lift_id, percent, profile_id=profile_id)
                    week_workouts.append({
                        "day_of_week": dow,
                        "exercise_id": main_lift_id,
                        **rest_slot("warmup" if not is_deload_week and index < 3 else "main"),
                        "sets": set_scheme.get("sets", 1),
                        "reps": set_scheme["reps"],
                        "percent_1rm": percent,
                        "rir_cue": set_scheme.get("rir"),
                        "target_weight_kg": target_weight,
                        "is_cardio": False,
                        "scheduled_time": slot_str,
                    })
                
                assistance_start = len(week_workouts) - session_start
                # 3. Add Assistance Lifts
                lift_code = schedule_rules.LIFT_CODE_BY_ID.get(
                    main_lift_id,
                    str(main_lift_id),
                )
                if supplied_assignments is None:
                    assistance_candidates = self._get_assistance_candidates(
                        main_lift_id,
                        difficulty_cap,
                    )
                    assistance_candidate_counts[lift_code] = len(assistance_candidates)
                    chosen_assistance = self._pick_random(assistance_candidates, 2)
                    chosen_core = self._pick_random(core_candidates, 1)
                else:
                    chosen_assistance = [
                        supplied_assignments[f"{lift_code}.assistance.1"],
                        supplied_assignments[f"{lift_code}.assistance.2"],
                    ]
                    chosen_core = [supplied_assignments[f"{lift_code}.core"]]
                
                if chosen_assistance:
                    a1_scheme = schedule_rules.ASSISTANCE_1
                    week_workouts.append({
                        "day_of_week": dow,
                        "exercise_id": self._candidate_exercise_id(chosen_assistance[0]),
                        "programmed_difficulty": self._candidate_difficulty(chosen_assistance[0]),
                        **rest_slot("assistance"),
                        "sets": a1_scheme["sets"] - (1 if is_deload_week else 0),
                        "reps": a1_scheme["reps_low"], "rir_cue": a1_scheme["rir_cue"], "is_cardio": False,
                        "scheduled_time": slot_str,
                    })
                if len(chosen_assistance) > 1:
                    a2_scheme = schedule_rules.ASSISTANCE_2
                    week_workouts.append({
                        "day_of_week": dow,
                        "exercise_id": self._candidate_exercise_id(chosen_assistance[1]),
                        "programmed_difficulty": self._candidate_difficulty(chosen_assistance[1]),
                        **rest_slot("assistance"),
                        "sets": a2_scheme["sets"] - (1 if is_deload_week else 0),
                        "reps": a2_scheme["reps_low"], "rir_cue": a2_scheme["rir_cue"], "is_cardio": False,
                        "scheduled_time": slot_str,
                    })

                assistance_end = len(week_workouts) - session_start
                # 4. Add Core Work
                if chosen_core:
                    core_scheme = schedule_rules.CORE_SCHEME
                    week_workouts.append({
                        "day_of_week": dow,
                        "exercise_id": self._candidate_exercise_id(chosen_core[0]),
                        "programmed_difficulty": self._candidate_difficulty(chosen_core[0]),
                        **rest_slot("core"),
                        "sets": core_scheme["sets"] - (1 if is_deload_week else 0),
                        "reps": core_scheme["reps_low"], "rir_cue": core_scheme["rir_cue"], "is_cardio": False,
                        "scheduled_time": slot_str,
                    })

                strength_candidates.append(self._strength_session(
                    week_workouts[session_start:], main_lift_id,
                    range(assistance_start, assistance_end),
                ))

            run_workouts = self.running_planner.build_week_sessions(
                week_number=week_num,
                goal=running_goal,
                health_metrics=health_metrics,
                recent_runs=recent_runs,
                plan_start_date=start_date,
                observation_cutoff=observation_cutoff,
            )
            run_candidates = [self._run_candidate_from_workout(item) for item in run_workouts]
            context = coordinator.assemble_context(
                plan_start_date=start_date,
                week_number=week_num,
                goal_phase="deload" if is_deload_week else "build",
                evidence=evidence,
            )
            budget = coordinator.compute_budget(context)
            candidates = coordinator.generate_candidates(
                context, budget, strength_candidates=strength_candidates, run_candidates=run_candidates
            )
            feasible = coordinator.apply_constraints(context, candidates)
            finalized = coordinator.finalize_week(context, feasible, budget)
            week_workouts = [w for w in week_workouts if w.get("is_cardio")]
            changes = []
            for candidate in finalized:
                effective, updates = self._effective_workouts(candidate)
                week_workouts.extend(effective)
                changes.extend(updates)
            trace_by_week[str(week_num)] = coordinator.week_trace(week_num, changes)

            self._add_stretch_routines(week_workouts)

            week_workouts.sort(key=self._workout_sort_key)

            plan_weeks.append({"week_number": week_num, "workouts": week_workouts})

        return {
            "start_date": start_date,
            "weeks": weeks_in_plan,
            "plan_weeks": plan_weeks,
            "metadata": {
                "planner_version": "unified_load_coordinator_v2",
                "planner_feature_flags": self.planner_feature_flags.to_dict(),
                "planner_feature_flag_overrides": self.planner_feature_flags.non_default_flags(),
                "planner_feature_flag_effects": self._feature_flag_effects(trace_by_week),
                "plan_decision_trace": trace_by_week,
                "exercise_difficulty": {
                    "current_cap": difficulty_cap,
                    "source": difficulty_state.get("source"),
                    "evidence": difficulty_state.get("evidence", {}),
                    "selection": {
                        "core_candidate_count": core_candidate_count,
                        "assistance_candidate_counts": assistance_candidate_counts,
                    },
                },
            },
        }

    def create_531_block_plan(
        self,
        start_date: date,
        training_maxes: Dict[str, float],
        *,
        running_goal: RunningGoal | None = None,
        health_metrics: List[Dict[str, Any]] | None = None,
        recent_runs: List[Dict[str, Any]] | None = None,
        slot_assignments: Mapping[str, StrengthSlotAssignment] | None = None,
    ) -> Dict[str, Any]:
        """Backward-compatible alias for unified 5/3/1 block planning."""
        return self.create_unified_531_block_plan(
            start_date,
            training_maxes,
            running_goal=running_goal,
            health_metrics=health_metrics,
            recent_runs=recent_runs,
            slot_assignments=slot_assignments,
        )

    def select_strength_slot_assignments(
        self,
        template: StrengthProgrammeTemplate,
        *,
        as_of_date: date,
        profile_id: int | None = None,
    ) -> tuple[StrengthSlotAssignment, ...]:
        """Choose every semantic slot once using the existing candidate policy."""

        difficulty_state = self._load_difficulty_state(
            as_of_date, profile_id=profile_id
        )
        difficulty_cap = self._difficulty_cap_from_state(difficulty_state)
        core_candidates = self._get_core_candidates(difficulty_cap)
        if not core_candidates:
            raise ValueError("no eligible core candidates are available")

        assignments: list[StrengthSlotAssignment] = []
        lift_id_by_code = {
            lift_code: lift_id
            for lift_id, lift_code in schedule_rules.LIFT_CODE_BY_ID.items()
        }
        template_slot_keys = {slot.key for slot in template.slots}
        for lift_code in ("bench", "squat", "ohp", "deadlift"):
            main_lift_id = lift_id_by_code[lift_code]
            assistance_candidates = self._get_assistance_candidates(
                main_lift_id,
                difficulty_cap,
            )
            chosen_assistance = self._pick_random(assistance_candidates, 2)
            if len(chosen_assistance) != 2:
                raise ValueError(
                    f"strength episode requires two assistance candidates for {lift_code}"
                )
            chosen_core = self._pick_random(core_candidates, 1)
            if not chosen_core:
                raise ValueError(
                    f"strength episode requires one core candidate for {lift_code}"
                )

            assistance_hash = self._candidate_pool_hash(assistance_candidates)
            core_hash = self._candidate_pool_hash(core_candidates)
            for position, candidate in enumerate(chosen_assistance, start=1):
                slot_key = f"{lift_code}.assistance.{position}"
                if slot_key not in template_slot_keys:
                    raise ValueError(f"template is missing semantic slot {slot_key}")
                assignments.append(
                    self._slot_assignment(
                        slot_key=slot_key,
                        candidate=candidate,
                        difficulty_cap=difficulty_cap,
                        candidate_pool_hash=assistance_hash,
                        eligible_candidate_count=len(assistance_candidates),
                        template=template,
                    )
                )
            core_key = f"{lift_code}.core"
            if core_key not in template_slot_keys:
                raise ValueError(f"template is missing semantic slot {core_key}")
            assignments.append(
                self._slot_assignment(
                    slot_key=core_key,
                    candidate=chosen_core[0],
                    difficulty_cap=difficulty_cap,
                    candidate_pool_hash=core_hash,
                    eligible_candidate_count=len(core_candidates),
                    template=template,
                )
            )

        selected = {assignment.slot_key for assignment in assignments}
        if selected != template_slot_keys:
            missing = ", ".join(sorted(template_slot_keys - selected))
            raise ValueError(f"strength episode slot selection is incomplete: {missing}")
        return tuple(assignments)

    @staticmethod
    def _strength_session(workouts: list[dict], main_lift_id: int, assistance: range) -> dict:
        lift = schedule_rules.LIFT_CODE_BY_ID[main_lift_id]
        lower = lift in {"squat", "deadlift"}
        return {
            "source": "strength",
            "workouts": workouts,
            "assistance": assistance,
            "session_type": "strength",
            "required": True,
            "day_of_week": workouts[0]["day_of_week"],
            "lower_body": lower,
            "lift": lift,
            "intensity_tag": "heavy_top_set" if any(
                row.get("percent_1rm", 0) >= 85 for row in workouts
            ) else "moderate",
            "volume_sets": sum(workouts[i]["sets"] for i in assistance),
            "stress": sum(
                row["sets"] * (1.8 if lower and row.get("percent_1rm") else 1.2)
                for row in workouts
            ),
        }

    @staticmethod
    def _run_candidate_from_workout(workout: dict) -> dict:
        details = workout["details"]
        kind = details["session_type"]
        long_run = kind == "long_run"
        quality = {"intervals": "high", "tempo": "high", "steady": "moderate"}.get(kind, "easy")
        stress = 6.0 if quality == "high" else 4.0
        if long_run:
            stress = 8.0 if details["steps"][0]["distance_km"] >= 10 else 7.0
        return {
            "source": "run",
            "workout": workout,
            "session_type": "long_run" if long_run else "run",
            "day_of_week": workout["day_of_week"],
            "quality": quality,
            "stress": stress,
            "optional": bool(workout.get("optional")),
            "required": not workout.get("optional"),
        }

    @staticmethod
    def _effective_workouts(candidate: dict) -> tuple[list[dict], list[dict]]:
        """Project only surviving candidates. Trace differences from actual rows."""
        changes = []
        if candidate["source"] == "run":
            row = dict(candidate["workout"])
            if candidate["quality"] == "moderate" and row["details"]["session_type"] in {"intervals", "tempo"}:
                previous = row["details"]["session_type"]
                row.update(comment="Steady run", details=schedule_rules.steady_run_details())
                changes.append({
                    "day": row["day_of_week"],
                    "previous_type": previous,
                    "session_type": row["details"]["session_type"],
                })
            return [row], changes

        rows = [dict(row) for row in candidate["workouts"]]
        slots = candidate["assistance"]
        excess = sum(rows[i]["sets"] for i in slots) - candidate["volume_sets"]
        for _ in range(excess):
            index = max(slots, key=lambda i: rows[i]["sets"])
            if rows[index]["sets"] <= 1:
                raise ValueError("Assistance cap cannot remove a required exercise")
            rows[index]["sets"] -= 1
        for i in slots:
            previous = candidate["workouts"][i]["sets"]
            if rows[i]["sets"] != previous:
                changes.append({
                    "day": rows[i]["day_of_week"],
                    "exercise_id": rows[i]["exercise_id"],
                    "previous_sets": previous,
                    "sets": rows[i]["sets"],
                })
        return rows, changes

    def _difficulty_cap_from_state(self, state: Dict[str, Any] | None) -> int:
        if not isinstance(state, dict):
            return 2
        try:
            cap = int(state.get("current_cap", 2))
        except (TypeError, ValueError):
            cap = 2
        return max(1, min(10, cap))

    def _load_difficulty_state(
        self, as_of_date: date, *, profile_id: int | None = None
    ) -> Dict[str, Any]:
        cap_loader = getattr(
            self.plan_repository,
            "get_exercise_difficulty_cap",
            None,
        )
        if callable(cap_loader):
            if profile_id is not None:
                return cap_loader(as_of_date=as_of_date, profile_id=profile_id)
            return cap_loader(as_of_date=as_of_date)
        return {
            "current_cap": 2,
            "source": "planner-default",
            "evidence": {"available": False},
        }

    def _validate_slot_assignments(
        self,
        assignments: Mapping[str, StrengthSlotAssignment],
    ) -> dict[str, StrengthSlotAssignment]:
        normalized = dict(assignments)
        expected = {slot.key for slot in PETE_531_STRENGTH_TEMPLATE.slots}
        if set(normalized) != expected:
            missing = ", ".join(sorted(expected - set(normalized)))
            extra = ", ".join(sorted(set(normalized) - expected))
            raise ValueError(
                "episode slot assignments must exactly fill the template "
                f"(missing={missing or 'none'}, extra={extra or 'none'})"
            )
        for slot_key, assignment in normalized.items():
            if assignment.slot_key != slot_key or assignment.exercise_id < 1:
                raise ValueError(f"invalid persisted assignment for slot {slot_key}")
        return normalized

    def _slot_assignment(
        self,
        *,
        slot_key: str,
        candidate: Any,
        difficulty_cap: int,
        candidate_pool_hash: str,
        eligible_candidate_count: int,
        template: StrengthProgrammeTemplate,
    ) -> StrengthSlotAssignment:
        exercise_id = self._candidate_exercise_id(candidate)
        if exercise_id is None:
            raise ValueError(f"selected slot {slot_key} has no exercise identity")
        return StrengthSlotAssignment(
            slot_key=slot_key,
            exercise_id=exercise_id,
            programmed_difficulty=self._candidate_difficulty(candidate),
            difficulty_cap_used=difficulty_cap,
            selection_policy_version=(
                f"{template.key}/v{template.version}/episode-random-v1"
            ),
            candidate_pool_hash=candidate_pool_hash,
            eligible_candidate_count=eligible_candidate_count,
        )

    def _candidate_pool_hash(self, candidates: List[Any]) -> str:
        normalized = sorted(
            self._normalise_candidates(candidates),
            key=lambda item: (
                int(item["exercise_id"] or 0),
                int(item["difficulty"] or 0),
            ),
        )
        identity = "|".join(
            f"{item['exercise_id']}:{item['difficulty']}" for item in normalized
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def _normalise_candidates(self, items: List[Any]) -> List[Dict[str, int | None]]:
        candidates: List[Dict[str, int | None]] = []
        for item in items or []:
            if isinstance(item, StrengthSlotAssignment):
                exercise_id = item.exercise_id
                difficulty = item.programmed_difficulty
            elif isinstance(item, dict):
                exercise_id = item.get("exercise_id")
                difficulty = item.get("difficulty")
            else:
                exercise_id = item
                difficulty = None
            try:
                parsed_id = int(exercise_id)
            except (TypeError, ValueError):
                continue
            try:
                parsed_difficulty = int(difficulty) if difficulty is not None else None
            except (TypeError, ValueError):
                parsed_difficulty = None
            candidates.append(
                {"exercise_id": parsed_id, "difficulty": parsed_difficulty}
            )
        return candidates

    def _get_assistance_candidates(
        self,
        main_lift_id: int,
        difficulty_cap: int,
    ) -> List[Dict[str, int | None]]:
        loader = getattr(self.plan_repository, "get_assistance_candidates_for", None)
        raw = (
            loader(main_lift_id, max_difficulty=difficulty_cap)
            if callable(loader)
            else self.plan_repository.get_assistance_pool_for(main_lift_id)
        )
        candidates = self._normalise_candidates(raw)
        if candidates:
            return candidates

        defaults = [
            item
            for item in schedule_rules.default_assistance_candidates_for(main_lift_id)
            if item["difficulty"] <= difficulty_cap
        ]
        if defaults:
            return self._normalise_candidates(defaults)
        return self._normalise_candidates(
            schedule_rules.default_assistance_candidates_for(main_lift_id)
        )

    def _get_core_candidates(self, difficulty_cap: int) -> List[Dict[str, int | None]]:
        loader = getattr(self.plan_repository, "get_core_candidates", None)
        raw = (
            loader(max_difficulty=difficulty_cap)
            if callable(loader)
            else self.plan_repository.get_core_pool_ids()
        )
        candidates = self._normalise_candidates(raw)
        if candidates:
            return candidates

        defaults = [
            item
            for item in schedule_rules.default_core_candidates()
            if item["difficulty"] <= difficulty_cap
        ]
        if defaults:
            return self._normalise_candidates(defaults)
        return self._normalise_candidates(schedule_rules.default_core_candidates())

    def _candidate_exercise_id(self, candidate: Any) -> int | None:
        normalised = self._normalise_candidates([candidate])
        return normalised[0]["exercise_id"] if normalised else None

    def _candidate_difficulty(self, candidate: Any) -> int | None:
        normalised = self._normalise_candidates([candidate])
        return normalised[0]["difficulty"] if normalised else None

    def _feature_flag_effects(self, trace_by_week: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        effects: List[Dict[str, Any]] = []
        for week, traces in trace_by_week.items():
            for item in traces:
                if item.get("reason_code") == "feature_flag_applied":
                    effects.append({
                        "week_number": int(week),
                        "stage": item.get("stage"),
                        "detail": item.get("detail"),
                        "payload": item.get("payload") or {},
                    })
        return effects

    def _add_stretch_routines(self, week_workouts: List[Dict[str, Any]]) -> None:
        for dow in sorted(schedule_rules.TRAINING_DAY_STRETCH_ROUTINE_BY_DOW):
            stretch_details = schedule_rules.stretch_routine_for_day(dow)
            if not stretch_details:
                continue
            week_workouts.append(
                {
                    "day_of_week": dow,
                    "exercise_id": None,
                    "exercise_name": stretch_details["display_name"],
                    "sets": 0,
                    "reps": 0,
                    "is_cardio": False,
                    "type": schedule_rules.MOBILITY_WORKOUT_TYPE,
                    "comment": stretch_details["display_name"],
                    "recovery_focused": True,
                    "details": stretch_details,
                }
            )
        """Perform add stretch routines."""

    def create_strength_test_plan(
        self,
        start_date: date,
        training_maxes: Dict[str, float],
        *,
        running_goal: RunningGoal | None = None,
        health_metrics: List[Dict[str, Any]] | None = None,
        recent_runs: List[Dict[str, Any]] | None = None,
        observation_cutoff: date | None = None,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        """Builds a 1-week AMRAP strength test plan. Returns a structured dictionary."""
        week_workouts: List[Dict[str, Any]] = []

        # Add Blaze entries
        for dow, blaze_time in schedule_rules.BLAZE_TIMES.items():
            week_workouts.append({
                "day_of_week": dow, "exercise_id": schedule_rules.BLAZE_ID,
                "sets": 1, "reps": 1, "is_cardio": True, "scheduled_time": blaze_time.strftime("%H:%M:%S")
            })
        
        # Add AMRAP test main lifts
        for dow, ex_id in zip([1, 2, 4, 5], schedule_rules.TEST_WEEK_LIFT_ORDER):
            percent = schedule_rules.TEST_WEEK_PCTS[ex_id]
            target_weight = self._get_target_weight(training_maxes, ex_id, percent, profile_id=profile_id)
            week_workouts.append({
                "day_of_week": dow, "exercise_id": ex_id, "sets": 1, "reps": 1, "slot": "main",
                "percent_1rm": percent, "target_weight_kg": target_weight, "is_cardio": False,
                "scheduled_time": schedule_rules.weight_slot_for_day(dow).strftime("%H:%M:%S"),
                "comment": "AMRAP Test"
            })

        week_workouts.extend(
            self.running_planner.build_week_sessions(
                week_number=1,
                goal=running_goal,
                health_metrics=health_metrics,
                recent_runs=recent_runs,
                plan_start_date=start_date,
                observation_cutoff=observation_cutoff,
            )
        )
        self._add_stretch_routines(week_workouts)
        week_workouts.sort(key=self._workout_sort_key)
        
        plan_week = {"week_number": 1, "workouts": week_workouts, "is_test": True}
        return {"start_date": start_date, "weeks": 1, "plan_weeks": [plan_week]}
