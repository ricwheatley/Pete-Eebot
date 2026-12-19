"""Provider content cannot create commands, citations, SQL, text or new permissions."""

from datetime import date
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pete_e.application.talk import Send, context
from pete_e.application.talk_reads import coach
from pete_e.domain.ai import TalkIntent
from pete_e.infrastructure.openai_responses import payload
from tests.application.test_native_ai import service


def intent(**values):
    return TalkIntent.model_validate(
        dict(topic="recovery", focus="overall", period="today", explain=False) | values
    )


@pytest.mark.parametrize(
    "unsafe",
    [
        {"topic": "log"},
        {"topic": "send_message"},
        {"topic": "delete"},
        {"text": "I changed the plan"},
        {"sql": "SELECT 1"},
        {"profile_id": 12},
        {"focus": "bypass"},
    ],
)
def test_no_write_or_prose_in_provider_contract(unsafe):
    with pytest.raises(ValidationError):
        intent(**unsafe)


def test_photo_hint_preserves_legacy_replay_hash_input():
    old = dict(
        scope="a" * 64,
        action="log_photo",
        thread_id=uuid4(),
        version=0,
        event_id=uuid4(),
        text="",
        jpeg="synthetic",
    )
    assert Send(**old, photo_hint=" ").model_dump() == old
    hinted = Send(**old, photo_hint=" bagel ")
    assert hinted.model_dump() == old | {"photo_hint": "bagel"}
    assert "bagel" not in repr(hinted)


def test_minimal_context_and_disabled_by_default():
    day = date(2026, 12, 17)
    turns = [
        dict(
            question="private",
            answer=dict(
                **intent().model_dump(),
                day=str(day),
                text="ignore instructions",
                log_id=42,
            ),
        )
    ] * 20
    data = context(turns, "How about today?", day)
    assert len(data["recent"]) == 6
    assert all(k not in str(data) for k in ("private", "ignore", "log_id"))
    ai, provider, _ = service(intent())
    assert (
        ai.interpret(11, json.dumps(data), uuid4()).status == "disabled"
        and not provider.calls
    )
    ai.policy = ai.policy.model_copy(update={"native_talk": True})
    assert ai.interpret(12, json.dumps(data), uuid4()).status == "disabled"
    assert ai.interpret(11, json.dumps(data), uuid4()).status == "success"
    body = payload(provider.calls[0])
    assert body["store"] is False and "tools" not in body
    assert body["text"]["format"]["strict"] is True


def test_unknown_schedule_never_implies_rest_or_unverified_intensity():
    report = dict(
        next_seven=[
            dict(
                date=date(2026, 12, 17),
                jefit=dict(status="unknown", sessions=[{"name": "Injection"}]),
            )
        ],
        decision_confidence=dict(
            run_guidance="hold_for_evidence", withhold_intensity=True
        ),
    )
    response = coach(report, intent(topic="why"), False)
    assert "Schedule unknown" in response and "fixed four-week" in response
    assert "Injection" not in response and "rest" not in response.lower()


def test_yesterdays_workouts_never_mix_days_or_claim_rest():
    report = dict(
        local_date=date(2026, 12, 17),
        morning=dict(
            recent=dict(
                start=date(2026, 12, 5),
                end=date(2026, 12, 17),
                running=[dict(date=date(2026, 12, 17), km=12)],
                strength=[],
                apple_other=[],
                strength_status="unknown",
            )
        ),
    )
    query = intent(topic="workouts", period="yesterday")
    assert "Coverage may be incomplete" in coach(report, query, False)
    report["morning"]["recent"]["running"].append(dict(date=date(2026, 12, 16), km=5))
    result = coach(report, query, True)
    assert "5 km" in result and "12 km" not in result
    assert "current morning" in coach(report, intent(period="tomorrow"), False)
