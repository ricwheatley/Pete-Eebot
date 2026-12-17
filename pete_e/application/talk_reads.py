"""Render verified observations locally. A language model never supplies these values."""

from datetime import timedelta

from pete_e.application.dated_training import describe

HELP = (
    "Ask me about recovery, today’s JEFIT plan, workouts, goals or food. "
    "Try “Compare the last two weeks” or “How much protein today?”"
)
UNKNOWN = "I can’t verify that from your records. Try a different question or check the source."
DAY = timedelta(days=1)


def label(value):
    # External labels are quoted data. They never become instructions.
    return "“" + " ".join(str(value).split())[:100] + "”"


def number(value, unit):
    return (
        f"{float(value):.1f}".removesuffix(".0") + " " + unit
        if value is not None
        else "unavailable"
    )


def diary(food, intent, today, detailed):
    if intent.topic == "saved":
        meals = food.day()["saved"]
        return (
            "\n".join(
                f"{slot.title()} · {label(item['meal']['meal_label'])} · {number(item['meal']['calories_est'],'kcal')}"
                for slot, item in meals.items()
            )
            or "You have no saved meals yet. You can set them up in Food."
        )
    if intent.period not in ("today", "yesterday"):
        return "I can show food for today or yesterday. For another date, open the Food calendar."
    day = today - DAY if intent.period == "yesterday" else today
    view = food.day(day)
    totals = view["summary"]
    if not totals["meals_logged"]:
        return f"I have no meals recorded for {day:%d %b}. Intake is unknown."
    protein = number(totals["total_protein_g"], "g")
    energy = number(totals["total_estimated_calories"], "kcal")
    main = f"{energy} · {protein} protein"
    if intent.focus == "protein":
        main = f"{protein} protein · {energy}"
    lines = [
        f"Logged on {day:%d %b} · {main}",
        f"{number(totals['total_carbs_g'],'g')} carbs · {number(totals['total_fat_g'],'g')} fat",
    ]
    if detailed or intent.topic == "entries":
        for item in view["entries"][:10]:
            lines.append(
                f"{item['time']} · {label(item['meal_label'] or 'Meal')} · {number(item['calories_est'],'kcal')}"
            )
        if totals["meals_logged"] > 10:
            lines.append("Showing the last ten entries. Totals include the whole day.")
    lines.append("These are estimates from your diary.")
    return "\n".join(lines)


def recorded(facts):
    runs = number(facts["run_km"], "km") if facts["run_n"] else "no runs recorded"
    sets = (
        number(facts["strength_sets"], "sets")
        if facts["strength_sets"]
        else "no sets recorded"
    )
    return f"{facts['start']:%d %b} – {facts['end']:%d %b} · {runs} · {sets}"


def weekly(report, detailed):
    weeks = report["weekly"]
    lines = ["Recorded training"]
    for key in ("completed", "prior"):
        week = weeks[key]
        lines.append(recorded(week["recorded"]))
        if detailed:
            food = week["nutrition"]
            avg = food["logged_day_averages"].get("protein_g_avg")
            lines.append(
                f"Protein per logged day · {number(avg,'g')} · coverage {food['coverage']}"
            )
    lines.append("Gaps in the feeds can hide sessions.")
    if detailed:
        for row in weeks["recovery_changes"]:
            if row["mean_change"] is not None:
                lines.append(
                    f"Change in mean {row['metric'].replace('_',' ')} · {number(row['mean_change'],row['unit'])}"
                )
    return "\n".join(lines)


def workouts(facts, detailed):
    events = []
    for run in facts["running"]:
        events.append((run["date"], "Run · " + number(run["km"], "km")))
    for session in facts["strength"]:
        lifts = ", ".join(label(ex["name"]) for ex in session["exercises"][:3])
        events.append((session["date"], "Strength · " + lifts))
    for item in facts["apple_other"]:
        events.append((item["date"], label(item["activity"])))
    lines = [recorded(facts)]
    for day, activity in sorted(events, reverse=True)[: 10 if detailed else 4]:
        lines.append(f"{day:%d %b} · {activity}")
    lines.append(
        "Recorded activity only. Strength coverage · " + str(facts["strength_status"])
    )
    return "\n".join(lines)


def recovery(report, detailed):
    brief = report["morning"]
    state = brief["pete"]
    summary = state["summary"]
    decision = report["decision_confidence"]
    lines = [
        f"Readiness · {summary['readiness_state']} · {report['local_date']:%d %b}",
        f"Data reliability · {summary['data_reliability_flag']}",
    ]
    if decision["withhold_intensity"]:
        lines.append("There’s limited evidence for an intensity recommendation.")
    if detailed:
        reasons = state["readiness_reasons"] + decision["reasons"]
        if reasons:
            lines.append(
                "Why · " + ", ".join(str(r).replace("_", " ") for r in reasons[:6])
            )
    night = brief["overnight"]
    if night:
        lines.append(
            f"Sleep on {night['date']:%d %b} · {number(night['minutes']['asleep'],'min')} asleep · {report['sleep_delivery']['status']}"
        )
    else:
        lines.append("No recent sleep record.")
    for row in brief["rolling"]["metrics"]:
        if row["metric"] in ("hr_resting", "hrv_sdnn_ms") and row["last_date"]:
            name = "Resting HR" if row["metric"] == "hr_resting" else "HRV"
            lines.append(
                f"{name} · {number(row['latest'],row['unit'])} · {row['last_date']:%d %b} · {row['status']}"
            )
    return "\n".join(lines)


def plan(report, intent):
    days = report["next_seven"]
    if intent.period == "tomorrow":
        days = days[1:2]
    elif intent.period == "today":
        days = days[:1]
    elif intent.period != "week":
        return (
            "I can show today, tomorrow or the next seven days of the JEFIT schedule."
        )
    lines = ["JEFIT schedule"]
    for day in days:
        slot = day["jefit"]
        text = describe(slot) if slot["status"] != "unknown" else "Schedule unknown"
        lines.append(f"{day['date']:%a %d %b} · {label(text)}")
    decision = report["decision_confidence"]
    if intent.period == "today":
        guidance = {
            "hold_for_evidence": "I don’t have enough evidence to advise on run intensity.",
            "ease_off": "Pete’s run guidance is to ease off.",
            "controlled_as_planned": "Pete’s run guidance is controlled effort as planned.",
        }.get(decision["run_guidance"])
        if guidance:
            lines.append(guidance)
    if decision["withhold_intensity"]:
        lines.append("Evidence is limited. Check the current routine in JEFIT.")
    if intent.topic == "why":
        lines.append(
            "JEFIT owns the fixed four-week cycle. I can show dated changes, but can’t infer an unrecorded reason or change the plan."
        )
    return "\n".join(lines)


def coach(report, intent, detailed):
    if intent.topic in ("weekly", "compare"):
        return weekly(report, detailed or intent.topic == "weekly")
    if intent.topic == "workouts":
        if intent.period in ("last_week", "previous_week"):
            week = "prior" if intent.period == "previous_week" else "completed"
            return workouts(report["weekly"][week]["recorded"], detailed)
        return workouts(report["morning"]["recent"], detailed)
    if intent.topic in ("training", "why"):
        return plan(report, intent)
    if intent.topic == "goals":
        goals = report["goals"]
        fields = (
            ("target_race", "Race"),
            ("race_date", "Race date"),
            ("target_time", "Target time"),
            ("priority", "Priority"),
            ("goal_weight_kg", "Goal weight in kg"),
        )
        lines = [
            name + " · " + label(goals[k])
            for k, name in fields
            if goals.get(k) is not None
        ]
        if not lines:
            return "I don’t have a verified goal for this profile."
        return "\n".join(
            lines
            + [
                recorded(report["morning"]["recent"]),
                "This doesn’t establish race readiness.",
            ]
        )
    if intent.topic == "morning":
        return recovery(report, True) + "\n\n" + plan(report, intent)
    return recovery(report, detailed or intent.focus in ("sleep", "heart"))
