"""Account labels separate delivery, task outcome and observation time."""

from datetime import datetime
from zoneinfo import ZoneInfo

from pete_e.domain import apple_delivery


def health_rows(evidence, timezone_name):
    zone = ZoneInfo(timezone_name)
    feeds = evidence["feeds"]
    observed = evidence["withings"]

    today = datetime.now(zone).date()

    def local(stamp):
        stamp = stamp.astimezone(zone)
        if stamp.date() == today:
            return stamp.strftime("today at %H:%M")
        return stamp.strftime("%d %b %Y %H:%M")

    apple = dict(name="Apple Health", icon="HRV", details=[], tone="neutral")
    if feeds[0]["direct"]:
        labels = {"metrics": "Metrics", "workouts": "Workouts"}
        states = {feed["state"] for feed in feeds}
        if "failed" in states:
            apple.update(label="Failed", tone="danger")
        elif {f["feed"] for f in feeds} == labels.keys() and all(
            apple_delivery.delivery_ok(f["feed"], f["state"]) for f in feeds
        ):
            if states == {"current"}:
                apple.update(label="Current", tone="ok")
            else:
                apple.update(
                    label="Advisory" if "advisory" in states else "Metrics current"
                )
        else:
            apple.update(label="Check feeds")
        for feed in feeds:
            detail = labels[feed["feed"]]
            if feed["state"] != "current":
                detail += " · " + apple_delivery.detail(feed["feed"], feed["state"])
            if feed["accepted_at"]:
                detail += " · Last accepted " + local(feed["accepted_at"])
            apple["details"].append(detail)
        apple["name"] = "Apple Health API"
    else:
        apple["label"] = "Dropbox"
        checkpoint = observed["checkpoint"]
        apple["details"].append(
            "Last file " + local(checkpoint) if checkpoint else "No file recorded"
        )

    scale = dict(name="Withings", icon="Weight", details=[], tone="neutral")
    day, measured = observed["day"], observed["measured"]
    if measured and (not day or measured.astimezone(zone).date() >= day):
        day = measured.astimezone(zone).date()
        scale["details"].append("Measured " + local(measured))
    elif day:
        scale["details"].append("Measured " + day.strftime("%d %b %Y"))
    if observed["connected"] is False:
        scale.update(label="Disconnected", tone="danger")
    elif day == today:
        scale.update(label="Data today", tone="ok")
    elif day and day > today:
        scale.update(label="Check date")
    else:
        scale.update(label="Past data" if day else "No readings")
    if evidence.get("completed"):
        failed = evidence["outcome"] == "failed"
        scale["details"].append(
            ("Sync failed " if failed else "Synced ") + local(evidence["completed"])
        )
        if failed:
            scale.update(label="Check sync", tone="danger")
    return [apple, scale]
