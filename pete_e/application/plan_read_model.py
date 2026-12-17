from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Sequence

from pete_e.application.dated_training import read_training


@dataclass
class PlanReadModel:
    """Read-model responsible for plan snapshot retrieval and row normalization."""

    dal: Any

    def plan_for_day(
        self,
        target_date: date,
        *,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        training = read_training(self.dal, profile_id)
        if training:
            return training.preview(target_date, 1)
        if profile_id is None:
            columns, rows = self.dal.get_plan_for_day(target_date)
        else:
            reader = getattr(self.dal, "get_plan_for_day_for_profile", None)
            if not callable(reader):
                raise RuntimeError("profile-aware day-plan reads are unavailable")
            columns, rows = reader(profile_id, target_date)
        return {
            "columns": list(columns or []),
            "rows": self._normalise_rows(columns, rows),
        }

    def plan_for_week(
        self,
        start_date: date,
        *,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        training = read_training(self.dal, profile_id)
        if training:
            return training.preview(start_date, 7)
        if profile_id is None:
            columns, rows = self.dal.get_plan_for_week(start_date)
        else:
            reader = getattr(self.dal, "get_plan_for_week_for_profile", None)
            if not callable(reader):
                raise RuntimeError("profile-aware week-plan reads are unavailable")
            columns, rows = reader(profile_id, start_date)
        return {
            "columns": list(columns or []),
            "rows": self._normalise_rows(columns, rows),
        }

    def load_day_context(
        self,
        target_date: date,
        *,
        profile_id: int | None = None,
    ) -> List[Dict[str, Any]]:
        """Load normalized daily plan rows suitable for trainer/context consumers."""

        snapshot = self.plan_for_day(target_date, profile_id=profile_id)
        return list(snapshot.get("rows") or [])

    def decision_trace_for_profile(
        self,
        *,
        profile_id: int | None,
        plan_id: int,
        week_number: int,
    ) -> Dict[str, Any] | None:
        """Read a trace only when the persisted plan owner is authorized."""

        loader = getattr(self.dal, "get_plan_decision_trace_for_profile", None)
        if not callable(loader):
            raise RuntimeError("profile-aware decision-trace reads are unavailable")
        trace = loader(profile_id, plan_id, week_number)
        if trace is None:
            return None
        return {
            "plan_id": plan_id,
            "week_number": week_number,
            "trace": list(trace),
        }

    @staticmethod
    def _normalise_rows(
        columns: Sequence[str] | None,
        rows: Iterable[Sequence[Any] | Dict[str, Any]] | None,
    ) -> List[Dict[str, Any]]:
        if not rows:
            return []

        column_index = {name: idx for idx, name in enumerate(columns or [])}
        normalised: List[Dict[str, Any]] = []
        for row in rows:
            if isinstance(row, dict):
                normalised.append(dict(row))
                continue
            if not isinstance(row, Sequence) or isinstance(row, (str, bytes)):
                continue

            record: Dict[str, Any] = {}
            for name, idx in column_index.items():
                try:
                    record[name] = row[idx]
                except (IndexError, TypeError):
                    continue
            if record:
                normalised.append(record)
        return normalised
