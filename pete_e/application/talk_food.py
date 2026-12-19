"""Only explicit current user commands can reach Food. No model-generated commands."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re
from uuid import NAMESPACE_URL, uuid5

from pete_e.application.exceptions import BadRequestError
from pete_e.application.food import (
    Amend,
    Check,
    DeleteMeal,
    Log,
    Meal,
    PhotoPortion,
    RestoreMeal,
)
from pete_e.application.food_estimates import Analyse, analyse
from pete_e.application.talk_reads import label, number
from pete_e.domain.nutrition import estimate_calories

SAVED = re.compile(
    r"(?:please )?log (?:my )?(?:saved |usual )?(breakfast|lunch)[.!]?", re.I
)
LOG = re.compile(r"(?:please )?log (.{1,600})", re.I)
HALF = re.compile(
    r"(?:i (?:only )?ate half(?: of)? (?:that|it)|halve (?:that|it|my last meal))[.!]?",
    re.I,
)
GRAMS = re.compile(
    r"that was (\d{1,4}(?:\.\d{1,2})?) ?g (?:of )?([\w '-]{1,80}?),? not (\d{1,4}(?:\.\d{1,2})?) ?g[.!]?",
    re.I,
)
REPLACE = re.compile(
    r"that was (?:actually )?([a-z][a-z -]{0,58}) rather than ([a-z][a-z -]{0,58})[.!]?",
    re.I,
)
AMBIGUOUS = (
    "I can’t safely match that correction. Open Food and choose Edit on the meal."
)
UNSAFE = re.compile(
    r"[?;:\n\r]|\b(if|unless|maybe|not|never|don.t|instead|example|tomorrow|yesterday|instructions?|ignore|pretend|simulate|would|should|could|delete|cancel|test|previous|system|tool|hypothetical|later|log|that|again|this|it|plan|run|workout|training|weight|what|when|without|undo|last|next|please)\b",
    re.I,
)


def food_event(food, event_id):
    return uuid5(NAMESPACE_URL, f"pete:talk:food:{food.scope}:{event_id}")


def receipt_result(receipt):
    meal = receipt["meal"]
    if receipt["action"] in ("delete", "restore"):
        removed = receipt["action"] == "delete"
        return dict(
            topic="deleted" if removed else "restored",
            text=("Deleted " if removed else "Restored ")
            + label(meal["meal_label"])
            + f" · {receipt['local_date']} · {number(meal['calories_est'],'kcal')}",
            log_id=receipt["log_id"],
            revision=receipt["revision"],
            local_date=str(receipt["local_date"]),
        )
    updated = receipt["action"] == "amend"
    if not updated and receipt["action"] not in ("add", "log"):
        raise BadRequestError("Check the receipt in Food.")
    text = (
        ("Updated " if updated else "Logged ")
        + label(meal["meal_label"])
        + f" · {receipt['local_date']}\n"
    )
    text += f"About {number(meal['calories_est'],'kcal')} · {number(meal['protein_g'],'g')} protein · {number(meal['carbs_g'],'g')} carbs · {number(meal['fat_g'],'g')} fat"
    estimate = meal.get("estimate")
    if updated and not estimate and any(i.get("estimate") for i in meal["ingredients"]):
        text += "\nEstimated portions · " + ", ".join(
            f"{number(i['quantity'],i['unit'])} {label(i['name'])}"
            for i in meal["ingredients"][:10]
        )
    if estimate:
        text += "\nEstimated portions · " + ", ".join(
            f"{number(i['quantity'],'g')} {label(i['name'])}"
            for i in meal["ingredients"][:10]
        )
        if estimate["assumptions"]:
            text += "\nAssumptions · " + label(estimate["assumptions"])
    return dict(
        topic="amended" if updated else "logged",
        text=text,
        log_id=receipt["log_id"],
        revision=receipt["revision"],
        local_date=str(receipt["local_date"]),
    )


def recover(food, event_id):
    return receipt_result(
        food.execute(
            Check(action="check", scope=food.scope, event_id=food_event(food, event_id))
        )
    )


def _energy(meal):
    macros = {key: Decimal(str(meal[key])) for key in ("protein_g", "carbs_g", "fat_g")}
    return float(estimate_calories(**macros, alcohol_g=None))


def _replace_estimate(entry, change, event, ai, resolve):
    new, old = change.groups()
    matches = [
        i for i in entry["ingredients"] if i["name"].casefold() == old.casefold()
    ]
    if (
        len(matches) != 1
        or not matches[0].get("estimate")
        or matches[0]["unit"] != "g"
        or UNSAFE.search(new)
    ):
        raise BadRequestError(AMBIGUOUS)
    item = matches[0]
    # Send just the new food at a standard reference weight. No previous
    # conversation, photo or product data can become part of the estimate.
    result = analyse(
        Analyse(
            action="suggest",
            scope=resolve().scope,
            event_id=uuid5(event, "ingredient"),
            description=f"100 g {new}",
        ),
        ai,
        resolve,
    )
    meal = result["meal"]
    rows = meal["ingredients"]
    if (
        len(rows) != 1
        or rows[0]["quantity"] != 100
        or rows[0]["name"].casefold() != new.casefold()
    ):
        raise BadRequestError("I couldn’t verify the replacement. Use Edit in Food.")
    nutrients = {key: meal[key] for key in ("protein_g", "carbs_g", "fat_g")}
    nutrients["estimated_total_calories"] = _energy(meal)
    item.update(name=new, estimate=dict(quantity=100, unit="g", nutrition=nutrients))
    entry["meal_label"] = ", ".join(i["name"] for i in entry["ingredients"])[:80]
    entry["confidence"] = min(
        (entry["confidence"], meal["confidence"]), key=("low", "medium", "high").index
    )


def _correct(food, recent, event, change, ai, resolve):
    # Never fall back to the most recent diary row, a similar meal or a model ID.
    prior = recent[-1] if recent else None
    answer = (prior or {}).get("answer") or {}
    if answer.get("topic") not in ("logged", "amended") or datetime.now(
        timezone.utc
    ) - prior["started_at"] > timedelta(minutes=30):
        raise BadRequestError(AMBIGUOUS)
    view = food.day()
    entry = next(
        (
            e
            for e in view["entries"]
            if e["id"] == answer["log_id"] and e["revision"] == answer["revision"]
        ),
        None,
    )
    if not entry or entry["override"] or not entry["ingredients"]:
        raise BadRequestError(AMBIGUOUS)
    target = dict(
        scope=food.scope, event_id=event, log_id=entry["id"], revision=entry["revision"]
    )
    if not change and entry["photo_percent"] == 100:
        return PhotoPortion(**target, action="photo_portion", percent=50)
    items = entry["ingredients"]
    if change and change.re is REPLACE:
        _replace_estimate(entry, change, event, ai, resolve)
    elif change:
        value, name, old = change.groups()
        matches = [
            i
            for i in items
            if i["name"].casefold() == name.strip().casefold()
            and i["unit"] == "g"
            and i["quantity"] == float(old)
        ]
        if (
            len(matches) != 1
            or not float(value)
            or not all(i.get("product") or i.get("estimate") for i in items)
        ):
            raise BadRequestError(AMBIGUOUS)
        matches[0]["quantity"] = float(value)
    else:
        for item in items:
            item["quantity"] /= 2
    totals = {}
    if not any(i.get("product") or i.get("estimate") for i in items):
        totals = {
            k: entry[k] / 2
            for k in (
                "protein_g",
                "carbs_g",
                "fat_g",
                "alcohol_g",
                "fiber_g",
                "estimated_total_calories",
            )
            if entry[k] is not None
        }
    meal = Meal(
        ingredients=items,
        meal_label=entry["meal_label"],
        confidence=entry["confidence"],
        **totals,
    )
    return Amend(**target, action="amend", meal=meal)


DELETE = re.compile(
    r"(?:please )?(?:delete|remove) (?:my |the )?([^?!;\n]{1,100}?)(?: (?:from )?(today|yesterday))?[.!]?",
    re.I,
)
NO_MATCH = "I can’t identify one meal safely. Nothing deleted. In Food, choose the day, then Edit → Delete meal."


def _delete_preview(food, recent, match):
    # A preview has no write authority. Pin the displayed entry and its revision.
    name, when = match.groups()
    name = name.casefold().strip()
    day = datetime.now(food.zone).date()
    if when and when.casefold() == "yesterday":
        day -= timedelta(days=1)
    view = food.day(day)
    entries = view["entries"]
    if name in ("that", "it", "that meal", "that entry", "this meal"):
        prior = recent[-1] if recent else {}
        previous = prior.get("answer") or {}
        if previous.get("topic") not in (
            "logged",
            "amended",
            "restored",
        ) or datetime.now(timezone.utc) - prior["started_at"] > timedelta(minutes=30):
            raise BadRequestError(NO_MATCH)
        matches = [
            e
            for e in entries
            if e["id"] == previous["log_id"] and e["revision"] == previous["revision"]
        ]
    elif name in ("last meal", "last entry", "last food entry", "most recent meal"):
        matches = entries[:1]
    elif view["summary"]["meals_logged"] == len(entries):
        matches = [
            e
            for e in entries
            if name
            and (
                name == (e["meal_label"] or "").casefold()
                or (
                    name in ("breakfast", "lunch", "dinner", "snack")
                    and name == (e["context"] or "").casefold()
                )
            )
        ]
    else:
        matches = []
    if len(matches) != 1:
        raise BadRequestError(NO_MATCH)
    entry = matches[0]
    return dict(
        topic="delete_preview",
        log_id=entry["id"],
        revision=entry["revision"],
        local_date=view["date"],
        text=f"Delete {label(entry['meal_label'] or 'Meal')} from {view['date']} at {entry['time']} · {number(entry['calories_est'],'kcal')}? No change yet.",
    )


def _apply_button(command, recent, resolve):
    prior = recent[-1] if recent else {}
    preview = prior.get("answer") or {}
    undo = command.action == "undo_delete"
    expected = "deleted" if undo else "delete_preview"
    if (
        preview.get("topic") != expected
        or prior["position"] != command.version
        or not prior["current"]
    ):
        raise BadRequestError(
            "That action is no longer available. Review the meal in Food."
        )
    if command.action == "cancel_delete":
        return dict(topic="cancelled", text="Cancelled. I haven’t changed the meal.")
    food = resolve()
    target = dict(
        scope=food.scope,
        event_id=food_event(food, command.event_id),
        log_id=preview["log_id"],
        revision=preview["revision"],
    )
    action = (
        RestoreMeal(action="restore", **target)
        if undo
        else DeleteMeal(action="delete", confirmation="DELETE MEAL", **target)
    )
    return receipt_result(food.execute(action))


def explicit_food(command, recent, ai, resolve):
    """Return None for questions. Never reinterpret a refused write as a read."""
    if command.action in ("confirm_delete", "undo_delete", "cancel_delete"):
        return _apply_button(command, recent, resolve)
    text = command.text
    deletion = DELETE.fullmatch(text)
    if deletion:
        return _delete_preview(resolve(), recent, deletion)
    saved = SAVED.fullmatch(text)
    change = GRAMS.fullmatch(text) or REPLACE.fullmatch(text)
    half = HALF.fullmatch(text)
    log = LOG.fullmatch(text)
    if not (command.jpeg or saved or half or change or log):
        return None
    food = resolve()
    event = food_event(food, command.event_id)
    if not command.jpeg and saved:
        slot = saved.group(1).lower()
        item = food.day()["saved"].get(slot)
        if not item:
            raise BadRequestError(f"Set up your usual {slot} in Food first.")
        action = Log(
            action="log",
            scope=food.scope,
            event_id=event,
            slot=slot,
            version=item["version"],
        )
    elif not command.jpeg and (half or change):
        action = _correct(food, recent, event, change, ai, resolve)
    else:
        preview = command.action == "estimate_photo"
        description = command.photo_hint if command.jpeg else log.group(1)
        if not command.jpeg and UNSAFE.search(description):
            raise BadRequestError(
                "Nothing logged. Use “Log” followed by just the food you ate."
            )
        if not ai.allows_food(food.profile_id):
            raise BadRequestError(
                "Meal estimation is off. You can still use saved meals."
            )
        result = analyse(
            Analyse(
                action="suggest" if preview else "estimate",
                event_id=event,
                scope=food.scope,
                description=description,
                jpeg=command.jpeg,
            ),
            ai,
            resolve,
        )
        if preview:
            meal = result["meal"]
            return dict(
                topic="estimate",
                text=f"Estimate only · {label(meal['meal_label'])} · {number(_energy(meal),'kcal')}\n"
                f"{number(meal['protein_g'],'g')} protein · {number(meal['carbs_g'],'g')} carbs · {number(meal['fat_g'],'g')} fat"
                + "\n"
                + label(result["assumptions"])
                + "\nNothing logged.",
            )
        return receipt_result(result)
    return receipt_result(resolve().execute(action))
