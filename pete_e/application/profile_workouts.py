"""Local history for a profile already resolved by the caller's authority boundary."""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from pete_e.domain.workout_switch import switch_for
from pete_e.domain.command_target import current_target, date_in_zone
from pete_e.domain.profile import UserProfile
from pete_e.domain.workout_evidence import HistoryWindow, ObservedHistory, SavedActivity


STATUSES = {"available", "partial", "unsupported", "stale", "empty", "unavailable"}


class ProfileWorkoutReader:
    def __init__(
        self,
        dal,
        profile: UserProfile,
        start: date,
        cutoff: date,
        *,
        approved_history=None,
    ):
        self.approved_history = approved_history
        self.dal = dal
        self.profile = profile
        self.start = start
        self.cutoff = cutoff

    def _scope(self) -> HistoryWindow:
        target = current_target()
        if (
            not self.profile.is_active
            or self.profile.id is None
            or (
                target
                and (
                    target.profile_id != self.profile.id
                    or target.timezone_name != self.profile.timezone
                )
            )
        ):
            raise ValueError("Workout profile unavailable")
        return HistoryWindow(
            self.profile.id, self.profile.timezone, self.start, self.cutoff
        )

    def switch(self):
        scope = self._scope()
        switch = switch_for(self.dal, scope.profile_id)
        if switch and switch.source_zone != scope.timezone:
            raise ValueError("Workout calendar changed")
        return switch

    def _wger_end(self):
        switch = self.switch()
        return min(self.cutoff, switch.last_wger_day) if switch else self.cutoff

    def selected_history(self, history: ObservedHistory):
        """Partition a proven window against the current fence."""
        if history.window != self._scope():
            raise ValueError("Unrelated history")
        target = current_target()
        if (
            history.evidence
            and target
            and target.connections.get("jefit") != str(history.evidence.connection_id)
        ):
            raise ValueError("Unrelated source")
        if (
            isinstance(history, SavedActivity)
            and target
            and target.connections.get("jefit") != str(history.saved[0].connection_id)
        ):
            raise ValueError("Unrelated daily source")
        switch = self.switch()
        if switch is None:
            return ObservedHistory(history.window), ()
        return switch.partition(history)

    def reviewed_capture(self, repository, binding, approval=None) -> ObservedHistory:
        """Explicit offline rehearsal. Normal reports never issue approvals."""
        scope = self._scope()
        switch = self.switch()
        if switch is None or switch.rolled_back or scope.start < switch.first_day:
            return ObservedHistory(scope)
        return self.selected_history(repository.review(binding, scope, approval))[0]

    def completed(self, *, synthetic: ObservedHistory | None = None) -> ObservedHistory:
        if synthetic is not None:
            return self.selected_history(synthetic)[0]
        scope = self._scope()
        if self.approved_history is not None:
            try:
                return self.selected_history(self.approved_history(scope))[0]
            except Exception:
                return ObservedHistory(scope)
        loader = getattr(type(self.dal), "approved_jefit_history", None)
        if callable(loader):
            try:
                switch = self.switch()
                if switch and not switch.rolled_back:
                    target = current_target()
                    today = date_in_zone(scope.timezone)
                    if target:
                        today = min(today, target.local_date)
                    start = max(scope.start, switch.first_day)
                    cutoff = min(scope.cutoff, today - timedelta(days=1))
                    if start <= cutoff:
                        closed = HistoryWindow(
                            scope.profile_id, scope.timezone, start, cutoff
                        )
                        history = loader(self.dal, closed)
                        if (
                            history.evidence or isinstance(history, SavedActivity)
                        ) and history.window == closed:
                            return ProfileWorkoutReader(
                                self.dal, self.profile, start, cutoff
                            ).selected_history(history)[0]
            except Exception:
                return ObservedHistory(scope)
        return ObservedHistory(scope)

    def _check(self, facts, scope: HistoryWindow) -> None:
        target = current_target()
        if (
            not facts["connection_id"]
            or type(facts["profile_id"]) is not int
            or facts["profile_id"] != scope.profile_id
            or facts["timezone"] != scope.timezone
            or (target and target.connections.get("wger") != facts["connection_id"])
        ):
            raise ValueError("Unrelated strength evidence")

    def strength(self):
        unavailable = dict(status="unavailable", load_status="unavailable", workouts=[])
        try:
            scope = self._scope()
            end = self._wger_end()
            if end < self.start:
                return unavailable
            loader = getattr(self.dal, "get_strength_facts_for_profile", None)
            if not callable(loader):
                return unavailable
            facts = loader(scope.profile_id, start_date=self.start, end_date=end)
            self._check(facts, scope)
            if facts["start_date"] != self.start or facts["end_date"] != end:
                return unavailable
            if (
                facts["status"] not in STATUSES
                or facts["load_status"] not in STATUSES
                or not isinstance(facts["workouts"], list)
                or (
                    facts["status"] not in {"available", "partial"}
                    and facts["workouts"]
                )
                or (
                    facts["status"] != "available"
                    and facts["load_status"] == "available"
                )
            ):
                return unavailable
            if end < self.cutoff:
                if any(
                    not self.start <= w["workout_date"] <= end
                    for w in facts["workouts"]
                ):
                    return unavailable
                return {**facts, "load_status": "unavailable", "workload_kg": None}
            return facts
        except Exception:
            return unavailable

    def daily(self):
        scope = self._scope()
        end = self._wger_end()
        rows = (
            []
            if end < self.start
            else self.dal.get_strength_history_for_profile(
                scope.profile_id, self.start, end, timezone_name=scope.timezone
            )
        )
        result = []
        dates = set()
        for row in rows:
            self._check(row, scope)
            if (
                not self.start <= row["date"] <= end
                or row["date"] in dates
                or (result and row["connection_id"] != result[0]["connection_id"])
                or row["strength_status"] not in STATUSES
                or (
                    row["strength_status"] != "available"
                    and row["strength_volume_kg"] is not None
                )
            ):
                raise ValueError("Unrelated strength day")
            dates.add(row["date"])
            result.append(
                {
                    key: row[key]
                    for key in (
                        "date",
                        "strength_volume_kg",
                        "strength_status",
                        "connection_id",
                    )
                }
            )
        if end < self.cutoff:
            history = self.completed()
            if isinstance(history, SavedActivity):
                daily = {}
                for workout in history.saved:
                    day = workout.performed_at.astimezone(
                        ZoneInfo(scope.timezone)
                    ).date()
                    if day <= end:
                        raise ValueError("Overlapping workout sources")
                    activity = daily.setdefault(
                        day,
                        dict(
                            date=day,
                            strength_status="partial",
                            strength_volume_kg=None,
                            connection_id=str(workout.connection_id),
                            strength_source="jefit",
                            observed_sets=0,
                            observed_reps=0,
                        ),
                    )
                    activity["observed_sets"] += len(workout.sets)
                    activity["observed_reps"] += sum(s.reps or 0 for s in workout.sets)
                result.extend(daily.values())
        return result
