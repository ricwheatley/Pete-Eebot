# (Functional **interface**) Abstract DataAccessLayer (DB repository interface)

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from datetime import date


class DataAccessLayer(ABC):
    """
    Abstract Base Class for Pete-Eebot's PostgreSQL Data Access Layer.
    Defines clean, DB-native operations for all sources and derived data.
    """

    # -------------------------------------------------------------------------
    # Source saves
    # -------------------------------------------------------------------------
    @abstractmethod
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
        pass
        """Perform save withings daily."""

    @abstractmethod
    def save_withings_measure_groups(
        self,
        *,
        day: date,
        measure_groups: List[Dict[str, Any]],
    ) -> None:
        """Persist raw Withings measure groups for future-proof analysis."""
        pass

    def save_withings_daily_for_profile(
        self,
        profile_id: int | None,
        day: date,
        weight_kg: Optional[float],
        body_fat_pct: Optional[float],
        muscle_pct: Optional[float],
        water_pct: Optional[float],
        **body_composition: Optional[float],
    ) -> None:
        """Persist one health day into an explicit ownership lane."""

        raise NotImplementedError("profile-aware Withings persistence is unavailable")

    def save_withings_measure_groups_for_profile(
        self,
        profile_id: int | None,
        *,
        day: date,
        measure_groups: List[Dict[str, Any]],
    ) -> None:
        """Persist provider observations into an explicit ownership lane."""

        raise NotImplementedError("profile-aware Withings persistence is unavailable")

    @abstractmethod
    def save_wger_log(self, day: date, exercise_id: int, set_number: int,
                      reps: int, weight_kg: Optional[float], rir: Optional[float]) -> None:
        pass
        """Perform save wger log."""

    @abstractmethod
    def load_lift_log(
        self,
        exercise_ids: Optional[List[int]] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        *,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        """Return lift log entries grouped by exercise id."""
        pass

    # -------------------------------------------------------------------------
    # Summaries (read-only views)
    # -------------------------------------------------------------------------
    def get_health_history_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
        *,
        timezone_name: str = "Europe/London",
    ) -> List[Dict[str, Any]]:
        """Return health observations from exactly one authorized profile scope."""

        raise NotImplementedError("profile-aware health persistence is unavailable")

    def get_recent_running_workouts_for_profile(
        self,
        profile_id: int | None,
        *,
        days: int = 14,
        end_date: Optional[date] = None,
    ) -> List[Dict[str, Any]]:
        """Return provider runs from exactly one authorized profile scope."""

        raise NotImplementedError("profile-aware running persistence is unavailable")

    def get_latest_training_maxes(self) -> Dict[str, Optional[float]]:
        return {}
        """Perform get latest training maxes."""

    @abstractmethod
    def get_data_for_validation(self, week_start: date) -> Dict[str, Any]:
        """Return all data required for validation for the supplied week."""
        pass

    def get_data_for_validation_for_profile(
        self,
        profile_id: int,
        week_start: date,
    ) -> Dict[str, Any]:
        """Return validation data for exactly one persisted profile plan."""

        raise NotImplementedError("profile-aware validation data is unavailable")

    @abstractmethod
    def refresh_daily_summary(self, days: int = 7) -> None:
        pass
        """Perform refresh daily summary."""

    @abstractmethod
    def compute_body_age_for_date(self, target_date: date, *, birth_date: date) -> None:
        pass
        """Perform compute body age for date."""

    @abstractmethod
    def compute_body_age_for_range(
        self,
        start_date: date,
        end_date: date,
        *,
        birth_date: date,
    ) -> None:
        pass
        """Perform compute body age for range."""

    # -------------------------------------------------------------------------
    # Training plans
    # -------------------------------------------------------------------------
    @abstractmethod
    def save_training_plan(self, plan: dict, start_date: date) -> int:
        """Insert plan, weeks, workouts. Return plan_id."""
        pass

    @abstractmethod
    def get_plan(self, plan_id: int) -> Dict[str, Any]:
        pass
        """Perform get plan."""

    @abstractmethod
    def find_plan_by_start_date(self, start_date: date) -> Optional[Dict[str, Any]]:
        pass
        """Perform find plan by start date."""

    @abstractmethod
    def mark_plan_active(self, plan_id: int) -> None:
        pass
        """Perform mark plan active."""

    # -------------------------------------------------------------------------
    # Active plan and plan weeks
    # ------------------------------------------------------------------------- 
    @abstractmethod
    def get_active_plan(self) -> Optional[Dict[str, Any]]:
        pass
        """Perform get active plan."""

    def get_active_plan_for_profile(
        self,
        profile_id: int,
    ) -> Optional[Dict[str, Any]]:
        """Return the active plan owned by exactly one persisted profile."""

        raise NotImplementedError("profile-aware active-plan reads are unavailable")

    def get_effective_active_plan_for_profile(
        self,
        profile_id: int,
    ) -> Optional[Dict[str, Any]]:
        """Return profile-owned active plan, otherwise the legacy active plan."""

        raise NotImplementedError("profile-effective active-plan reads are unavailable")

    @abstractmethod
    def get_plan_week_rows(self, plan_id: int, week_number: int) -> List[Dict[str, Any]]:
        pass
        """Perform get plan week rows."""

    @abstractmethod
    def update_workout_targets(self, updates: List[Dict[str, Any]]) -> None:
        pass
        """Perform update workout targets."""

    @abstractmethod
    def refresh_plan_view(self) -> None:
        pass
        """Perform refresh plan view."""

    @abstractmethod
    def refresh_actual_view(self) -> None:
        pass
        """Perform refresh actual view."""

    @abstractmethod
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
        """Atomically converge effective values from baseline and record the decision."""
        pass

    # -------------------------------------------------------------------------
    # Wger Catalog Upserts
    # -------------------------------------------------------------------------
    @abstractmethod
    def upsert_wger_categories(self, categories: List[Dict[str, Any]]) -> None:
        pass
        """Perform upsert wger categories."""

    @abstractmethod
    def upsert_wger_equipment(self, equipment: List[Dict[str, Any]]) -> None:
        pass
        """Perform upsert wger equipment."""

    @abstractmethod
    def upsert_wger_muscles(self, muscles: List[Dict[str, Any]]) -> None:
        pass
        """Perform upsert wger muscles."""

    @abstractmethod
    def upsert_wger_exercises(self, exercises: List[Dict[str, Any]]) -> None:
        pass
        """Perform upsert wger exercises."""

    # -------------------------------------------------------------------------
    # Validation logs
    # -------------------------------------------------------------------------
    @abstractmethod
    def save_validation_log(self, tag: str, adjustments: List[str]) -> None:
        pass
        """Perform save validation log."""
