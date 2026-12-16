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

    def _check(self, facts, scope: HistoryWindow, *, archived=False) -> None:
        target = current_target()
        if (
            not facts["connection_id"]
            or type(facts["profile_id"]) is not int
            or facts["profile_id"] != scope.profile_id
            or facts["timezone"] != scope.timezone
            or (target and target.profile_id != scope.profile_id)
            or (
                target
                and not archived
                and target.connections.get("wger") != facts["connection_id"]
            )
        ):
            raise ValueError("Unrelated strength evidence")

    def strength(self, *, match_sets=False):
        try:
            history = self.completed()
        except ValueError:
            return dict(status="unavailable", load_status="unavailable", workouts=[])
        sessions = (
            history.saved
            if isinstance(history, SavedActivity)
            else (history.evidence.completed if history.evidence else ())
        )
        archive = self._archive()
        if not sessions:
            return archive
        rows = list(archive["workouts"])
        for session in sessions:
            for ref in dict.fromkeys(s.exercise_ref for s in session.sets):
                sets = [s for s in session.sets if s.exercise_ref == ref]
                weights = [float(s.weight_kg) for s in sets if s.weight_kg is not None]
                known = len(weights) == len(sets)
                rows.append(
                    dict(
                        source="jefit",
                        session_ref=session.session_ref,
                        workout_date=session.performed_at.astimezone(
                            ZoneInfo(self.profile.timezone)
                        ).date(),
                        exercise_id=ref,
                        sets=len(sets),
                        reps=sum(s.reps or 0 for s in sets),
                        top_weight_kg=max(weights, default=None),
                        avg_rir=None,
                        volume_kg=round(
                            sum(float(s.weight_kg) * s.reps for s in sets), 2
                        )
                        if known
                        else None,
                        load_status="known" if known else "unknown",
                        classification=sets[0].kind,
                        observations=[
                            dict(
                                reps=s.reps,
                                duration_seconds=float(s.duration_seconds)
                                if s.duration_seconds is not None
                                else None,
                                weight_kg=float(s.weight_kg)
                                if s.weight_kg is not None
                                else None,
                                type=s.set_type,
                                **(dict(side=s.side, kind=s.kind) if match_sets else {}),
                            )
                            for s in sets
                        ],
                    )
                )
        # These are window bests, never claim a lifetime PR from partial coverage.
        progression = {}
        for row in sorted(rows, key=lambda r: r["workout_date"]):
            if row.get("source") != "jefit":
                continue
            key = row["exercise_id"]
            stats = progression.setdefault(
                key, dict(sessions=0, best_weight_kg=None, best_reps=None)
            )
            stats["sessions"] += 1
            for obs in row["observations"]:
                for field in ("weight_kg", "reps"):
                    n = obs[field]
                    if n is not None and (
                        stats["best_" + field] is None or n > stats["best_" + field]
                    ):
                        stats["best_" + field] = n
                        stats["best_" + field + "_date"] = row["workout_date"]
            if row["top_weight_kg"] is not None:
                stats.setdefault("first_top_kg", row["top_weight_kg"])
                stats["latest_top_kg"] = row["top_weight_kg"]
                stats["change_kg"] = (
                    round(row["top_weight_kg"] - stats["first_top_kg"], 2)
                    if stats["sessions"] > 1
                    else None
                )
        return dict(
            status="partial",
            load_status="partial",
            workload_kg=None,
            window_progression=progression,
            connection_id=str(sessions[0].connection_id),
            workouts=sorted(rows, key=lambda w: w["workout_date"], reverse=True),
            observed_sessions=len(sessions),
            observed_days=len(
                {w["workout_date"] for w in rows if w.get("source") == "jefit"}
            ),
            observed_duration_seconds=sum(w.duration_seconds for w in sessions)
            if all(w.duration_seconds for w in sessions)
            else None,
        )

    def _retained(self, scope, end):
        rows = self.dal.archived_strength(
            scope.profile_id, self.start, end, scope.timezone
        )
        for row in rows:
            self._check(row, scope, archived=True)
            if not self.start <= row["workout_date"] <= end:
                raise ValueError("Outside historical partition")
            row.update(
                source="archive",
                load_status="known" if row["volume_kg"] is not None else "unknown",
            )
        return rows

    def _archive(self):
        unavailable = dict(status="unavailable", load_status="unavailable", workouts=[])
        try:
            scope = self._scope()
            end = self._wger_end()
            if end < self.start:
                return unavailable
            if self.switch() and callable(
                getattr(type(self.dal), "archived_strength", None)
            ):
                rows = self._retained(scope, end)
                return dict(
                    status="partial" if rows else "empty",
                    load_status="unavailable",
                    workouts=rows,
                )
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
        retained = []
        if (
            self.switch()
            and self.start <= end
            and callable(getattr(type(self.dal), "archived_strength", None))
        ):
            archive = self._retained(scope, end)
            for day in sorted({r["workout_date"] for r in archive}):
                items = [r for r in archive if r["workout_date"] == day]
                loads = [r["volume_kg"] for r in items]
                retained.append(
                    dict(
                        date=day,
                        strength_source="archive",
                        strength_status="partial",
                        strength_volume_kg=sum(loads) if None not in loads else None,
                        connection_id=items[0]["connection_id"],
                    )
                )
        rows = (
            []
            if end < self.start
            or retained
            or (
                self.switch()
                and callable(getattr(type(self.dal), "archived_strength", None))
            )
            else self.dal.get_strength_history_for_profile(
                scope.profile_id, self.start, end, timezone_name=scope.timezone
            )
        )
        result = retained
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
            sessions = (
                history.saved
                if isinstance(history, SavedActivity)
                else (history.evidence.completed if history.evidence else ())
            )
            if sessions:
                daily = {}
                for workout in sessions:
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
                    weighted = [s for s in workout.sets if s.kind == "weight_and_reps"]
                    if weighted:
                        activity["observed_volume_kg"] = activity.get(
                            "observed_volume_kg", 0
                        ) + sum(
                            float(s.weight_kg) * s.reps
                            for s in weighted
                            if s.weight_kg is not None
                        )
                        if any(s.weight_kg is None for s in weighted):
                            activity["unknown_load"] = True
                    activity["observed_sets"] += len(workout.sets)
                    activity["observed_reps"] += sum(s.reps or 0 for s in workout.sets)
                for activity in daily.values():
                    if not activity.pop("unknown_load", False):
                        activity["strength_volume_kg"] = activity.get(
                            "observed_volume_kg"
                        )
                result.extend(daily.values())
        return result
