"""Render verified observations locally. A language model never supplies these values."""

from datetime import timedelta

from pete_e.application import pete_voice
from pete_e.application.dated_training import describe

HELP = (
    "Ask me about recovery, today’s JEFIT plan, workouts, goals or food. "
    "Try “Compare the last two weeks” or “How much protein today?” To remove an entry, say “Delete my last meal” and check it before confirming."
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
    main = f"Your diary for {day:%d %b} comes to about {energy}, including {protein} of protein."
    if intent.focus == "protein":
        main = (
            f"You’ve logged about {protein} of protein for {day:%d %b} across {totals['meals_logged']} "
            + ("meal." if totals["meals_logged"] == 1 else "meals.")
        )
    lines = [main]
    if detailed or intent.focus != "protein":
        lines.append(
            f"{number(totals['total_carbs_g'],'g')} carbs · {number(totals['total_fat_g'],'g')} fat"
        )
    if detailed or intent.topic == "entries":
        for item in view["entries"][:10]:
            lines.append(
                f"{item['time']} · {label(item['meal_label'] or 'Meal')} · {number(item['calories_est'],'kcal')}"
            )
        if totals["meals_logged"] > 10:
            lines.append("Showing the last ten entries. Totals include the whole day.")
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
    recent = weeks["completed"]["recorded"]["run_km"]
    prior = weeks["prior"]["recorded"]["run_km"]
    if recent is not None and prior is not None:
        diff = recent - prior
        lines.append(
            f"Last week’s recorded distance was {number(abs(diff),'km')} "
            + ("higher." if diff > 0 else "lower.")
            if diff
            else "Recorded distance was unchanged."
        )
    lines.append("Gaps in the feeds can hide sessions.")
    if detailed:
        for row in weeks["recovery_changes"]:
            if row["mean_change"] is not None:
                lines.append(
                    f"Change in mean {row['metric'].replace('_',' ')} · {number(row['mean_change'],row['unit'])}"
                )
    return "\n".join(lines)


def workouts(facts, detailed, only_day=None):
    events = []
    for run in facts["running"]:
        events.append((run["date"], "Run · " + number(run["km"], "km")))
    for session in facts["strength"]:
        lifts = ", ".join(label(ex["name"]) for ex in session["exercises"][:3])
        events.append((session["date"], "Strength · " + lifts))
    for item in facts["apple_other"]:
        events.append((item["date"], label(item["activity"])))
    if only_day is not None:
        if not facts["start"] <= only_day <= facts["end"]:
            return "That day falls outside the recent workout report."
        events = [item for item in events if item[0] == only_day]
        if not events:
            return f"No workout appears in the report for {only_day:%d %b}. Coverage may be incomplete."
        lines = [f"Recorded on {only_day:%d %b}"]
    else:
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
        f"Readiness is {summary['readiness_state']} for {report['local_date']:%d %b}.",
        pete_voice.readiness(state),
    ]
    if detailed and summary["data_reliability_flag"] != "low":
        derived = state["derived"]
        debt = derived.get("sleep_debt_7d_minutes")
        if debt:
            lines.append(
                f"Your calculated sleep debt over seven days is {number(debt, 'min')}."
            )
        for key, name, unit in (
            ("rhr_delta_vs_28d_bpm", "Resting heart rate", "bpm"),
            ("hrv_delta_vs_28d_ms", "HRV", "ms"),
        ):
            delta = derived.get(key)
            if delta is not None and abs(delta) >= 0.05:
                direction = "above" if delta > 0 else "below"
                lines.append(
                    f"{name} averaged {number(abs(delta),unit)} {direction} your 28-day baseline over the last seven days."
                )
    night = brief["overnight"]
    if night:
        lines.append(
            f"Sleep on {night['date']:%d %b} · {number(night['minutes']['asleep'],'min')} asleep · "
            + report["sleep_delivery"]["status"].replace("_", " ")
        )
    else:
        lines.append("No recent sleep record.")
    if detailed:
        for row in brief["rolling"]["metrics"]:
            if row["metric"] in ("hr_resting", "hrv_sdnn_ms") and row["last_date"]:
                name = "Resting HR" if row["metric"] == "hr_resting" else "HRV"
                lines.append(
                    f"{name} · {number(row['latest'],row['unit'])} · {row['last_date']:%d %b} · {row['status']}"
                )
    if decision["withhold_intensity"]:
        lines.append(
            pete_voice.evidence_gaps(decision)
            or "Evidence for intensity advice is limited."
        )
    return "\n".join(filter(None, lines))


def plan(report, intent):
    days = report["next_seven"]
    if not days or any(
        day["date"] != report.get("local_date", days[0]["date"]) + DAY * index
        for index, day in enumerate(days)
    ):
        return "Schedule unknown. I can’t verify the dates in this report."
    if intent.period == "tomorrow":
        days = days[1:2]
    elif intent.period == "today":
        days = days[:1]
    elif intent.period != "week":
        return (
            "I can show today, tomorrow or the next seven days of the JEFIT schedule."
        )
    decision = report["decision_confidence"]
    routine = report.get("sources", {}).get("jefit_routine", {})
    current = routine.get("status") == "current" and not {
        "jefit_routine_overdue",
        "jefit_routine_unverified",
    }.intersection(decision.get("reasons", []))
    lines = ["JEFIT schedule"]
    if not current:
        lines.append("I can’t verify the latest routine. Check JEFIT before you train.")
    changed = False
    for day in days:
        slot = day["jefit"]
        when = day["date"]
        if not current or slot.get("date") != when:
            text = "Schedule unknown"
        else:
            # Report slots retain original targets and names for audit. Only
            # show the approved replacement and never transfer those targets.
            sessions = [
                {**s, "name": s["substitution"] or s["name"]}
                for s in slot["sessions"]
                if slot["status"] == "scheduled"
            ]
            moved = slot.get("moved_out", [])
            changed |= bool(
                moved
                or any(
                    s["substitution"] or s["scheduled"] != s["original"]
                    for s in sessions
                )
            )
            text = describe({**slot, "sessions": sessions, "moved_out": moved})
            if when > report["local_date"] and slot["status"] != "unknown":
                text += " (provisional)"
        lines.append(f"{when:%a %d %b} · {label(text)}")
    if (
        intent.period == "today"
        and current
        and days
        and days[0]["jefit"].get("date") == days[0]["date"]
        and days[0]["jefit"]["status"] == "scheduled"
    ):
        if not pete_voice.caution(report):
            lines.append(pete_voice.run_advice(decision))
    if intent.topic != "morning" and decision["withhold_intensity"]:
        lines.append(
            pete_voice.evidence_gaps(decision)
            or "Evidence for intensity advice is limited."
        )
    if intent.topic == "why" or (intent.explain and intent.topic == "training"):
        if intent.period == "today" and report.get("morning"):
            lines.append(pete_voice.readiness(report["morning"]["pete"]))
        lines.append(
            "There’s an approved change on record."
            if changed
            else "I can’t verify a move or substitution for that date."
        )
        lines.append(
            "JEFIT manages the fixed four-week cycle. I can explain the evidence, but I can’t change the plan or infer a reason that wasn’t recorded."
        )
    return "\n".join(filter(None, lines))


def basis(report):
    brief = report["morning"]
    lines = [
        "I check sleep debt and compare the last seven days of heart data with your 28-day baseline."
    ]
    for row in brief["baseline"]["metrics"]:
        name = {"hr_resting": "Resting heart rate", "hrv_sdnn_ms": "HRV"}.get(
            row["metric"]
        )
        if name and row["n"]:
            lines.append(
                f"{name} · {number(row['mean'],row['unit'])} across {row['n']} days, latest {row['last_date']:%d %b} ({row['status']})."
            )
    if brief["pete"]["summary"]["data_reliability_flag"] == "low":
        lines.append(
            "Check when your health data last synced before relying on this rating."
        )
    elif report["decision_confidence"]["withhold_intensity"]:
        lines.append(
            "Readiness alone can’t tell me how hard to run. I also check the training history and how complete the data is."
        )
    return "\n".join(lines)


def focus_note(report, focus):
    """Summarise the chosen observation from this snapshot, never set a target."""
    if not focus:
        return ""
    week = report.get("weekly")
    if week:
        period = week["completed"]
        facts = period["recorded"]
        metrics = period["recovery"]["metrics"]
    else:
        period = report["morning"]
        facts = period["recent"]
        metrics = period["rolling"]["metrics"]
    dates = f"{facts['start']:%d %b}–{facts['end']:%d %b}"
    if focus == "sleep":
        row = next((m for m in metrics if m["metric"] == "sleep_asleep_minutes"), None)
        if not row or not row["n"]:
            return "Sleep · No recorded nights in this window."
        return f"Sleep · {number(row['mean'],'min')} asleep on average across {row['n']} recorded nights, latest {row['last_date']:%d %b}."
    if focus == "protein":
        if week:
            diary = period["nutrition"]
            avg = diary["logged_day_averages"].get("protein_g_avg")
            return f"Protein · {number(avg,'g')} per logged day, {len(diary['logged_dates'])} days logged. Diary coverage is {diary['coverage']}."
        diary = period["yesterday_nutrition"]
        if not diary:
            return "Protein · No diary entries yesterday. Intake is unknown."
        return f"Protein · About {number(diary['protein_g'],'g')} logged yesterday. A diary can miss meals."
    if focus == "running":
        return (
            f"Running · {dates} · {number(facts['run_km'],'km')} across {facts['run_n']} recorded runs."
            if facts["run_n"]
            else f"Running · No runs recorded for {dates}."
        )
    if focus == "strength":
        return f"Strength · {dates} · {number(facts['strength_sets'],'sets')} recorded. Coverage is {facts['strength_status']}."
    return ""


def coach(report, intent, detailed, focus=None):
    text = _answer(report, intent, detailed)
    if intent.topic in (
        "weekly",
        "compare",
        "morning",
        "recovery",
        "training",
        "why",
        "goals",
    ):
        warning = pete_voice.caution(report)
        if warning:
            text = warning + "\n\n" + text
    if (
        intent.explain
        and intent.period == "today"
        and intent.topic in ("recovery", "morning")
    ):
        text += "\n\n" + basis(report)
    if intent.topic in ("morning", "weekly", "compare") and focus:
        note = focus_note(report, focus)
        if note:
            text += "\n\nYour focus · " + note
    return text


def _answer(report, intent, detailed):
    if intent.topic in ("weekly", "compare"):
        return weekly(report, detailed or intent.topic == "weekly")
    if intent.topic == "workouts":
        if intent.period in ("last_week", "previous_week"):
            week = "prior" if intent.period == "previous_week" else "completed"
            return workouts(report["weekly"][week]["recorded"], detailed)
        if intent.period == "tomorrow":
            return "For future sessions, ask me about the JEFIT plan."
        yesterday = report["local_date"] - DAY if intent.period == "yesterday" else None
        return workouts(report["morning"]["recent"], detailed, yesterday)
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
        markers = [
            m
            for m in goals.get("benchmarks", [])
            if str(m["date"]) <= report["local_date"].isoformat()
        ]
        if markers:
            latest = markers[-1]
            unit = latest["unit"]
            if unit not in {"s", "min", "km", "kg", "m", "reps", "bpm"}:
                unit = label(unit)
            lines.append(
                f"Benchmark · {latest['date']} · {label(latest['metric'])} · {number(latest['value'],unit)}"
            )
            earlier = next(
                (
                    m
                    for m in reversed(markers[:-1])
                    if m["metric"] == latest["metric"]
                    and m["unit"] == latest["unit"]
                    and m["date"] < latest["date"]
                ),
                None,
            )
            if earlier:
                change = latest["value"] - earlier["value"]
                if change:
                    direction = "higher" if change > 0 else "lower"
                    lines.append(
                        f"That’s {number(abs(change),unit)} {direction} than on {earlier['date']}."
                    )
                else:
                    lines.append(f"That matches your result on {earlier['date']}.")
            else:
                lines.append(
                    "I don’t have a comparable earlier benchmark to judge the trend."
                )
        else:
            lines.append("I don’t have a dated benchmark to judge your progress.")
        return "\n".join(
            lines
            + [
                recorded(report["morning"]["recent"]),
                "This doesn’t establish race readiness.",
            ]
        )
    if intent.period != "today":
        return "I can only verify the current morning report and readiness."
    if intent.topic == "morning":
        return recovery(report, True) + "\n\n" + plan(report, intent)
    text = recovery(report, detailed or intent.focus in ("sleep", "heart"))
    if not pete_voice.caution(report) and report["decision_confidence"][
        "run_guidance"
    ] in ("ease_off", "hold_for_evidence"):
        text += "\n" + pete_voice.run_advice(report["decision_confidence"])
    return text
