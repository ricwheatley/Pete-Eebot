"""Project local-day prescriptions exclusively from retained revisions and explicit events."""

from collections import Counter
from datetime import date, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

Record = dict[str, Any]

WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()


def exercises(day: Record) -> list[Record]:
    result = []
    for exercise in day["exercises"]:
        targets = Counter(t for t in exercise["targets"] if t)
        result.append(
            dict(
                name=exercise.get("name") or None,
                sets=len(exercise["targets"]),
                targets=[f"{n} × {target}" for target, n in targets.items()],
            )
        )
    return result


def selected_days(revision: Record, mapping: Record | None, day: date) -> list[Record]:
    days = revision["routine"].get("days", [])
    if not days or len({str(d["id"]) for d in days}) != len(days):
        return []
    if mapping:
        offset = (day - date.fromisoformat(mapping["anchor"])).days % (
            7 * mapping["weeks"]
        )
        return [d for d in days if mapping["offsets"].get(str(d["id"])) == offset]
    if len({d.get("week") for d in days}) > 1:
        return []
    return [d for d in days if str(d.get("weekday")).lower() == WEEKDAYS[day.weekday()]]


def cycle_identity(revision: Record) -> tuple[Any, ...]:
    routine = revision["routine"]
    return (
        revision["grant_id"],
        routine.get("id"),
        routine.get("indexing"),
        [
            (d["id"], d.get("week"), d.get("index"), d.get("weekday"), d.get("rest"))
            for d in routine.get("days", [])
        ],
    )


class Calendar:
    def __init__(
        self,
        revisions: list[Record],
        events: list[Record],
        today: date,
        current: bool,
        *,
        first_day: date | None = None,
    ) -> None:
        self.first_day = first_day
        self.revisions = revisions
        self.today = today
        self.current = current
        self.maps = [e for e in events if e["kind"] == "schedule"]
        self.links: dict[tuple[str, str], list[Record]] = {}
        for event in events:
            if "session_id" in event:
                key = (event["original"], event["session_id"])
                self.links.setdefault(key, []).append(event)

    def original(self, day: date) -> tuple[Record | None, bool, list[Record]]:
        revision = next(
            (r for r in reversed(self.revisions) if r["effective"] <= day), None
        )
        if not revision:
            return None, False, []
        # Keep the approved anchor across target edits, but never revive an
        # old map after an intervening cycle, identity or weekday change.
        compatible = set()
        for candidate in reversed(self.revisions):
            if candidate["effective"] > day:
                continue
            if cycle_identity(candidate) != cycle_identity(revision):
                break
            compatible.add(candidate["revision"])
        mapping = max(
            (
                m
                for m in reversed(self.maps)
                if m["revision"] in compatible and m["effective"] <= day.isoformat()
            ),
            key=lambda e: e["effective"],
            default=None,
        )
        selected = selected_days(revision, mapping, day)
        sessions = []
        if mapping and not selected:
            offset = (day - date.fromisoformat(mapping["anchor"])).days % (
                7 * mapping["weeks"]
            )
            return revision, offset in mapping.get("rest_offsets", []), []
        rest = bool(selected) and all(
            d.get("rest") is True and not d["exercises"] for d in selected
        )
        if any(d.get("rest") for d in selected) and not rest:
            return revision, False, []
        for d in selected:
            if d.get("rest") or not d["exercises"]:
                continue
            key = (revision["grant_id"], revision["routine"]["id"], d["id"], day)
            ref = str(uuid5(NAMESPACE_URL, "pete/jefit/" + "/".join(map(str, key))))
            sessions.append(
                dict(
                    session_id=ref,
                    original=day,
                    scheduled=day,
                    revision=revision["revision"],
                    effective=revision["effective"],
                    name=d.get("name"),
                    exercises=exercises(d),
                    changes=[],
                    substitution=None,
                    outcome="unknown",
                    performed_on=None,
                )
            )
        return revision, rest, sessions

    @staticmethod
    def unknown(day: date) -> Record:
        return dict(
            date=day,
            status="unknown",
            revision=None,
            effective=None,
            sessions=[],
            moved_out=[],
        )

    def day(self, day: date) -> Record:
        if (self.first_day and day < self.first_day) or (
            day >= self.today and not self.current
        ):
            return self.unknown(day)
        revision, rest, base = self.original(day)
        slots = {s["session_id"]: s for s in base}
        moved_out = []
        for (original, ref), chain in self.links.items():
            if self.first_day and date.fromisoformat(original) < self.first_day:
                continue
            if original != day.isoformat() and not any(
                e.get("to") == day.isoformat() for e in chain
            ):
                continue
            pinned = next(
                (r for r in self.revisions if r["revision"] == chain[0]["revision"]),
                None,
            )
            if not pinned:
                continue
            session = chain[0]["snapshot"].copy()
            session.update(
                original=date.fromisoformat(original),
                scheduled=date.fromisoformat(original),
                effective=pinned["effective"],
                changes=[],
            )
            for event in chain:
                kind = event["kind"]
                previous = session["scheduled"]
                if kind == "move":
                    session["scheduled"] = date.fromisoformat(event["to"])
                elif kind == "substitute":
                    session["substitution"] = event["replacement"]
                else:
                    session.update(
                        outcome=event["outcome"], performed_on=event.get("performed_on")
                    )
                session["changes"].append(
                    dict(
                        kind=kind,
                        from_date=previous,
                        to_date=session["scheduled"],
                        replacement=event.get("replacement"),
                        outcome=event.get("outcome"),
                    )
                )
            slots.pop(ref, None)
            if session["scheduled"] == day:
                slots[ref] = session
            else:
                moved_out.append(session)
        state = "scheduled" if slots else ("rest" if rest else "unknown")
        return dict(
            date=day,
            status=state,
            revision=revision["revision"] if revision else None,
            effective=revision["effective"] if revision else None,
            sessions=list(slots.values()),
            moved_out=moved_out,
        )

    def week(self, start: date) -> list[Record]:
        return [self.day(start + timedelta(days=i)) for i in range(7)]
