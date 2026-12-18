"""Operational delivery policy. A quiet phone does not establish workout freshness."""

from datetime import timedelta

FEEDS = {"metrics": "Health Metrics", "workouts": "Workouts"}
WORKOUT_SILENCE = {"quiet", "advisory", "waiting", "unverified"}
WORKOUT_DETAILS = {
    "quiet": "No recent workouts received",
    "advisory": "Advisory · No workout uploads for 7 days or more",
    "unverified": "Advisory · No upload with this token for 7 days or more",
}


def workout_state(
    receipt: str, silence: timedelta, verified: bool | None, skipped: int | None
) -> str:
    """Preserve explicit failures and keep a new token pending until its first receipt."""
    if receipt != "no delivery":
        return receipt
    advisory = silence >= timedelta(days=7)
    if not verified:
        return "unverified" if advisory else "waiting"
    if skipped:
        return "partial"
    return "advisory" if advisory else "quiet"


def delivery_ok(feed: str, state: str) -> bool:
    return state == "current" or (feed == "workouts" and state in {"quiet", "advisory"})


def direct_ok(statuses: dict[str, str]) -> bool:
    """Daily sync receives the two display labels, not internal feed keys."""
    return all(
        delivery_ok(key, statuses.get(label, "")) for key, label in FEEDS.items()
    )


def detail(feed: str, state: str) -> str:
    return WORKOUT_DETAILS.get(state, state) if feed == "workouts" else state
