"""Native, private Talk. Only a current browser command can cause a write."""

from datetime import datetime
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import Field, TypeAdapter, model_validator

from pete_e.application import pete_voice, talk_food, talk_reads
from pete_e.application.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    DataAccessError,
)
from pete_e.domain.ai import TalkIntent
from pete_e.domain.food_products import Input


class Scoped(Input):
    scope: str = Field(pattern=r"^[a-f0-9]{64}$")


class Send(Scoped):
    action: Literal[
        "send",
        "log_photo",
        "estimate_photo",
        "confirm_delete",
        "undo_delete",
        "cancel_delete",
    ]
    thread_id: UUID
    version: int = Field(ge=0, lt=2147483646)
    event_id: UUID
    text: str = Field(default="", max_length=2048, repr=False)
    # Keep old event hashes stable and keep hints out of conversational commands.
    photo_hint: str = Field(
        default="", max_length=120, repr=False, exclude_if=lambda value: not value
    )
    jpeg: str | None = Field(
        default=None, min_length=1, max_length=4 * 1024 * 1024, repr=False
    )

    @model_validator(mode="after")
    def check_input(self):
        if self.photo_hint and (not self.jpeg or "\x00" in self.photo_hint):
            raise ValueError("A hint needs a food photo")
        if self.action == "send":
            if self.jpeg is not None or not self.text:
                raise ValueError("Message required")
        elif self.action in ("confirm_delete", "undo_delete", "cancel_delete"):
            if self.jpeg is not None or self.text or not self.version:
                raise ValueError("Use the button on the last message.")
        elif not self.jpeg or self.text:
            raise ValueError("Select just the food photo")
        if "\x00" in self.text:
            raise ValueError("Invalid message")
        return self


class Check(Scoped):
    action: Literal["check"]
    event_id: UUID


class Clear(Scoped):
    action: Literal["clear"]
    thread_id: UUID
    version: int = Field(gt=0, lt=2147483647)
    confirmation: Literal["CLEAR TALK"]


class Preference(Scoped):
    action: Literal["preference"]
    detail: Literal["brief", "detailed"] | None


class Focus(Scoped):
    action: Literal["focus"]
    focus: Literal["running", "strength", "protein", "sleep"] | None


COMMAND = TypeAdapter(
    Annotated[Send | Check | Clear | Preference | Focus, Field(discriminator="action")]
)
DIRECT = {
    "how recovered am i?": "recovery",
    "what training should i do today?": "training",
    "how much protein today?": "nutrition",
    "compare the last two weeks": "compare",
    "show my saved meals": "saved",
    "morning report": "morning",
    "weekly report": "weekly",
    "help": "help",
    "why?": "follow_up",
    "explain that": "follow_up",
    "how am i progressing towards my goal?": "goals",
}
TOPICS = {
    "nutrition",
    "entries",
    "saved",
    "morning",
    "weekly",
    "training",
    "workouts",
    "recovery",
    "compare",
    "goals",
    "why",
}


def context(recent, question, day):
    # Deliberately omit previous prose, model output, names, health values,
    # receipt identifiers and images. Re-read facts for each follow-up.
    topics = []
    for item in recent[-6:]:
        answer = item.get("answer") or {}
        topic = answer.get("topic")
        if topic in TOPICS:
            topics.append({k: answer[k] for k in ("topic", "focus", "period", "day")})
        elif topic in ("logged", "amended", "deleted", "restored"):
            topics.append(
                {
                    "topic": "entries",
                    "period": "today",
                    "focus": "overall",
                    "day": answer["local_date"],
                }
            )
    return dict(today=day.isoformat(), recent=topics, question=question)


def _public(row):
    return {k: row[k] for k in ("thread_id", "event_id", "position", "answer")}


class TalkService:
    def __init__(self, store, food, ai, report, resolve_food):
        self.store = store
        self.food = food
        self.ai = ai
        self.report = report
        self.resolve_food = resolve_food
        self.scope = sha256(f"talk:{food.scope}".encode()).hexdigest()

    @property
    def enabled(self):
        return self.ai.allows_talk(self.food.profile_id)

    def view(self, thread_id=None, before=None):
        page = self.store.history(thread_id, before)
        for item in page["turns"]:
            item["time"] = (
                item["started_at"].astimezone(self.food.zone).strftime("%d %b · %H:%M")
            )
        return dict(
            **page,
            scope=self.scope,
            profile_name=self.food.profile_name,
            enabled=self.enabled,
            photos=self.enabled and self.ai.allows_food(self.food.profile_id),
        )

    def execute(self, command):
        if self.scope != command.scope:
            raise ConflictError("Your profile changed. Reload the conversation.")
        if isinstance(command, Clear):
            self.store.clear(command.thread_id, command.version)
            return dict(cleared=True)
        if isinstance(command, Preference):
            return dict(detail=self.store.preference(command.detail))
        if isinstance(command, Focus):
            return dict(focus=self.store.preference(command.focus, field="focus"))
        if isinstance(command, Check):
            return self._check(self.store.event(command.event_id))
        if not self.enabled:
            raise ForbiddenError("Chat is off for this profile.")
        if command.jpeg and not self.ai.allows_food(self.food.profile_id):
            raise ForbiddenError("Photo estimates are off.")
        return self._send(command)

    def _check(self, row):
        if row["answer"]:
            return _public(row)
        # A committed food receipt can outlive a lost Talk response. No retry.
        try:
            answer = talk_food.recover(self.food, row["event_id"])
        except (NotFoundError, ConflictError, BadRequestError):
            if row["current"]:
                raise DataAccessError("Still waiting for a receipt.") from None
            answer = dict(
                topic="unavailable",
                text="I couldn’t verify that request. Check Food before logging again.",
            )
        return _public(self.store.finish(row["event_id"], answer))

    def _fresh(self):
        current = self.resolve_food()
        if current.scope != self.food.scope:
            raise ForbiddenError("Your profile changed. Reload the conversation.")
        return current

    def _send(self, command):
        digest = sha256(command.model_dump_json().encode()).hexdigest()
        question = (
            command.text
            or {
                "confirm_delete": "Delete meal",
                "undo_delete": "Undo deletion",
                "cancel_delete": "Cancel deletion",
                "log_photo": "Log food photo",
                "estimate_photo": "Estimate food photo only",
            }[command.action]
        )
        row, recent, detail = self.store.begin(command, digest, question)
        if row:
            return self._check(row)

        def resolve():
            food = self._fresh()
            row = self.store.event(command.event_id)
            if row["answer"] or not row["current"]:
                raise ConflictError("This message expired. Check Food.")
            return food

        try:
            if pete_voice.safety_stop(command.text):
                result = dict(topic="safety", text=pete_voice.STOP)
            else:
                result = talk_food.explicit_food(command, recent, self.ai, resolve)
            if result is None:
                result = self._reply(command, recent, detail)
        except (BadRequestError, ConflictError) as exc:
            result = dict(topic="clarify", text=exc.message)
        except (ForbiddenError, NotFoundError):
            result = dict(
                topic="unavailable",
                text="That information is unavailable. Check your profile.",
            )
        except Exception:
            # Do not turn an uncertain database commit into a success or retry.
            self._fresh()
            return self._check(self.store.event(command.event_id))
        self._fresh()
        return _public(self.store.finish(command.event_id, result))

    def _reply(self, command, recent, detail):
        day = datetime.now(self.food.zone).date()
        data = context(recent, command.text, day)
        shortcut = DIRECT.get(command.text.casefold())
        if shortcut:
            intent = TalkIntent(
                topic=shortcut,
                period="today",
                focus="protein" if shortcut == "nutrition" else "overall",
                explain=shortcut == "follow_up",
            )
        else:
            request_id = uuid5(
                NAMESPACE_URL, f"pete:talk:{self.scope}:{command.event_id}"
            )
            outcome = self.ai.interpret(
                self.food.profile_id, json.dumps(data, ensure_ascii=False), request_id
            )
            if outcome.status != "success" or not isinstance(outcome.value, TalkIntent):
                text = "I couldn’t interpret that. Try one of the quick questions."
                if outcome.status == "limited":
                    text = "AI spending limit reached. Quick questions still work."
                return dict(topic="unavailable", text=text)
            intent = outcome.value
        self._fresh()
        if intent.topic == "safety":
            return dict(topic="safety", text=pete_voice.STOP)
        if intent.topic == "follow_up":
            previous = (recent[-1].get("answer") or {}) if recent else {}
            if previous.get("topic") == "safety":
                return dict(topic="safety", text=pete_voice.STOP)
            if (
                not data["recent"]
                or previous.get("topic")
                not in TOPICS | {"logged", "amended", "deleted", "restored"}
                or data["recent"][-1]["day"] != day.isoformat()
            ):
                return dict(
                    topic="clarify",
                    text="Which meal, report or training day do you mean?",
                )
            last = data["recent"][-1]
            intent = intent.model_copy(
                update={
                    "topic": last["topic"],
                    "period": last["period"] if shortcut else intent.period,
                    "focus": last["focus"]
                    if intent.focus == "overall"
                    else intent.focus,
                }
            )
        if intent.topic not in TOPICS:
            response = {
                "greeting": "Hello! How are you feeling today? " + talk_reads.HELP,
                "thanks": "You’re welcome. Give me a shout when you need me.",
                "help": talk_reads.HELP,
            }.get(intent.topic, "I’m not sure what you mean. " + talk_reads.HELP)
            return dict(topic=intent.topic, text=response)
        # A recent safety stop cannot be bypassed by a different read intent.
        if intent.topic in {"training", "recovery", "why", "morning", "goals"} and any(
            (turn.get("answer") or {}).get("topic") == "safety" for turn in recent
        ):
            return dict(topic="safety", text=pete_voice.STOP)
        detailed = (
            detail == "detailed"
            or intent.explain
            or (detail is None and intent.topic == "recovery")
        )
        try:
            if intent.topic in ("nutrition", "entries", "saved"):
                text = talk_reads.diary(self.food, intent, day, detailed)
                source = "Food diary"
            else:
                weekly = intent.topic in ("weekly", "compare") or (
                    intent.topic == "workouts"
                    and intent.period in ("last_week", "previous_week")
                )
                kind = "weekly" if weekly else "morning"
                report = self.report(kind)
                if report["local_date"] != day or report["report"] != kind:
                    raise ValueError("Report date changed")
                focus = (
                    self.store.focus()
                    if intent.topic in ("morning", "weekly", "compare")
                    else None
                )
                text = talk_reads.coach(report, intent, detailed, focus)
                source = "Weekly report" if weekly else "Morning report"
        except Exception:
            return dict(topic="unavailable", text=talk_reads.UNKNOWN)
        return dict(
            text=text, source=source, day=day.isoformat(), **intent.model_dump()
        )
