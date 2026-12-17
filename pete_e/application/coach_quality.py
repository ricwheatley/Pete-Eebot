"""Freshness and evidence gates independent of Pete's qualitative rating."""

from datetime import datetime, time, timedelta, timezone

from pete_e.application.coach_sessions import dated_runs
from pete_e.domain.jefit_routine import daily_slot

DAY = timedelta(days=1)


def latest(events, kind, day=None):
    return next(
        (
            e
            for e in reversed(events)
            if e["kind"] == kind and (day is None or e.get("date") == day.isoformat())
        ),
        {},
    )


def inputs(events, today):
    check = latest(events, "check_in", today)
    restrictions = [
        dict(start=e["start"], end=e["end"], restriction=e["restriction"])
        for e in events
        if e["kind"] == "restriction" and e["start"] <= today.isoformat() <= e["end"]
    ]
    benchmarks = [
        {k: e[k] for k in ("date", "metric", "value", "unit")}
        for e in events
        if e["kind"] == "benchmark"
    ]
    return (
        dict(
            status="reported" if check else "not_captured",
            date=check.get("date"),
            check_in=check.get("check_in"),
        ),
        restrictions,
        sorted(benchmarks, key=lambda b: b["date"])[-12:],
    )


def delivery(events, now):
    by = latest(events, "delivery").get("by")
    if not by:
        return None
    local = datetime.combine(now.date(), time.fromisoformat(by), now.tzinfo)
    return local.astimezone(timezone.utc).astimezone(now.tzinfo)


def delivered(feed, now, end=None):
    receipt = feed["last_success"]
    return bool(
        feed["status"] == "current"
        and receipt
        and receipt.astimezone(now.tzinfo).date() == now.date()
        and feed["observed_date"] == now.date()
        and receipt.timestamp() <= now.timestamp()
        and (end is None or receipt.timestamp() >= end.timestamp())
    )


def sleep_quality(night, events, now, feed):
    today = now.date()
    expected = delivery(events, now)
    wear = latest(events, "wear", today).get("wear")
    if not night or night["date"] != today:
        state = "missing"
        if expected and now.timestamp() < expected.timestamp():
            state = "pending"
        elif expected and not delivered(feed, now):
            state = "delayed"
        if wear == "partial":
            state = "partial_wear"
    else:
        start, end = night["start"], night["end"]
        valid = (
            start
            and end
            and end.date() == today
            and end.timestamp() <= now.timestamp()
            and start.timestamp() < end.timestamp()
            and (night["minutes"]["asleep"] or 0) > 0
        )
        state = "unverified"
        if valid and delivered(feed, now, end):
            if wear == "full":
                state = "full"
            elif wear is None and coherent_interval(night):
                state = "observed"
        elif expected and not delivered(feed, now, end):
            state = "pending" if now.timestamp() < expected.timestamp() else "delayed"
        if wear == "partial":
            state = "partial_wear"
        night.update(
            coverage=state,
            full_night_confirmed={"full": True, "partial_wear": False}.get(state),
        )
    return dict(status=state, expected_by=expected, wear=wear)


def coherent_interval(night):
    # Sufficient for conservative effort guidance only. No inference of full wear.
    minutes = night["minutes"]
    elapsed = night["elapsed_minutes"]
    return (
        night["classified_minutes"] is not None
        and all(v is not None and v >= 0 for v in minutes.values())
        and abs(float(night["classified_minutes"]) - elapsed) <= 2
        and abs(float(minutes["asleep"] + minutes["awake"]) - elapsed) <= 2
        and min(
            abs(float(minutes["total"]) - elapsed),
            abs(float(minutes["total"]) - float(minutes["asleep"])),
        )
        <= 2
    )


def source_status(dal, profile, status, rows, meal, now, events):
    feeds = dal.coach_source_syncs(profile.id)

    def source(
        state="unverified",
        synced=None,
        day=None,
        n=None,
        *,
        stamp=None,
        ttl=None,
        coverage=None,
        expected=None,
        through=None,
    ):
        expires = (
            synced.astimezone(timezone.utc) + timedelta(seconds=ttl) if synced and ttl else None
        )
        if state == "current" and (not synced or synced > now or (expires and expires < now)):
            state = "stale"
        return dict(
            status=state,
            last_success=synced,
            observed_at=stamp,
            observed_date=day,
            expected_by=expected,
            through=through,
            fresh_until=expires,
            coverage=coverage or state,
            records=n,
        )

    expected = delivery(events, now)

    def last(key):
        return next((r["date"] for r in reversed(rows) if r.get(key) is not None), None)

    def slot(routine):
        if status.get("fresh_seconds"):
            return daily_slot(now.replace(second=0, microsecond=0), routine)

    health = source(*feeds.get("metrics", ()), ttl=86400, expected=expected)
    # A replay updates the HTTP receipt but cannot advance observation dates.
    if health["status"] == "current":
        if health["observed_date"] != now.date():
            health["coverage"] = "stale" if health["observed_date"] else "missing"
        elif any(
            last(key) != now.date() for key in ("hr_resting", "hrv_sdnn_ms", "sleep_asleep_minutes")
        ):
            health["coverage"] = "partial"

    return dict(
        apple_health=health,
        apple_workouts=source(*feeds.get("workouts", ()), ttl=86400),
        jefit=source(
            status["state"],
            status.get("synced"),
            stamp=status.get("workout"),
            coverage=status.get("coverage"),
            through=status.get("through"),
            expected=slot(False),
            ttl=status.get("fresh_seconds"),
        ),
        jefit_routine=source(
            status.get("routine_state") or "missing",
            status.get("routine_synced"),
            expected=slot(True),
            stamp=(status.get("routine") or {}).get("updated"),
            ttl=status.get("fresh_seconds"),
        ),
        withings=source(day=last("weight_kg")),
        dropbox=source(),
        wger=source(*feeds.get("wger", ())),
        nutrition_log=source(
            "not_applicable",
            day=meal["date"] if meal else None,
            stamp=meal["last_meal"] if meal else None,
        ),
        active_plan=source("not_applicable"),
    )


def confidence(report, status, switched):
    sources = report["sources"]
    brief = report["morning"]
    today = report["local_date"]
    reasons = []
    critical = ["apple_health", "apple_workouts"]
    if switched:
        critical += ["jefit", "jefit_routine"]
        if status.get("coverage") != "complete":
            reasons.append("strength_coverage_unverified")
        if (status.get("through") or today - 2 * DAY) < today - DAY:
            reasons.append("strength_history_lag")
        if report["next_seven"][0]["jefit"]["status"] == "unknown":
            reasons.append("unknown_prescription")
    elif (
        sources["wger"]["status"] != "available"
        or not sources["wger"]["last_success"]
        or (
            report["generated_at"].timestamp() - sources["wger"]["last_success"].timestamp() > 86400
        )
    ):
        reasons.append("strength_history_unverified")
    for name in critical:
        source = sources[name]
        if source["status"] != "current":
            reasons.append(name + "_unverified")
        elif name == "apple_health" and not delivered(source, report["generated_at"]):
            reasons.append("apple_health_evidence_missing")
        elif (
            name.startswith("jefit")
            and source["expected_by"]
            and (
                source["expected_by"].timestamp() <= report["generated_at"].timestamp()
                and source["last_success"].astimezone(report["generated_at"].tzinfo).date() != today
            )
        ):
            reasons.append(name + "_overdue")
    if report["sleep_delivery"]["status"] != "full":
        reasons.append("sleep_" + report["sleep_delivery"]["status"])
    if report["constraints"] or report["subjective"]["check_in"] in {
        "illness",
        "pain",
        "fatigue",
    }:
        reasons.append("owner_caution")
    if not switched and report["next_seven"][0]["plan_status"] == "missing":
        reasons.append("unknown_plan")
    if brief:
        if brief["pete"]["summary"]["data_reliability_flag"] != "high":
            reasons.append("low_reliability")
        for metric in brief["baseline"]["metrics"]:
            if metric["last_date"] != today or metric["n"] < 7:
                reasons.append(metric["metric"] + "_insufficient")
    else:
        reasons.append("weekly_context_only")
    planned_run = brief and (
        dated_runs(report["next_seven"][0]["jefit"])
        if switched
        else any(item["discipline"] == "running" for item in brief["fixed_plan"]["items"])
    )
    if planned_run and not brief["recent"]["run_n"]:
        reasons.append("running_history_missing")
    run = run_guidance(brief, reasons) if planned_run else "not_applicable"
    if run == "ease_off":
        reasons.append("run_caution")
        reasons.extend((brief["adaptive_suggestion"] or {}).get("reasons", []))
    return dict(
        run_guidance=run,
        status="limited" if reasons else "supported",
        withhold_intensity=bool(reasons),
        reasons=reasons,
    )


def run_guidance(brief, reasons):
    """Allow only the prescribed run at controlled effort, never a progression."""
    # A corroborated sleep interval can support effort advice without proving
    # continuous wear. Lifting coverage cannot establish or veto run readiness.
    if set(reasons) - {"strength_coverage_unverified", "sleep_observed"}:
        return "hold_for_evidence"
    summary = brief["pete"]["summary"]
    if (brief["adaptive_suggestion"] or {}).get("should_adjust") or summary["readiness_state"] in (
        "red",
        "amber",
    ):
        return "ease_off"
    if summary["readiness_state"] != "green":
        return "hold_for_evidence"
    return "controlled_as_planned"
