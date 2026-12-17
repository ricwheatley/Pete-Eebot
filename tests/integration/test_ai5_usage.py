"""Private, read-only ledger views against disposable PostgreSQL."""

from uuid import uuid4

import pytest

from pete_e.application.ai_service import AIService
from pete_e.application.usage_report import usd, usage_view
from pete_e.domain.ai import Policy, Reply, Usage, UseCase
from pete_e.domain.auth import ROLE_OPERATOR, ROLE_OWNER
from pete_e.infrastructure.ai_usage import UsageLedger
from tests.integration import test_food as food
from tests.integration.test_ai_usage import ROUTE
from tests.test_web_console import _user

pytestmark = pytest.mark.integration
runtime = food.runtime
browser = food.browser
food_ai = food.food_ai


def configured(runtime):
    return AIService(
        "configured",
        policy=Policy(
            enabled=True,
            native_food=True,
            profiles=(runtime.a, runtime.b),
            daily_nusd=4000,
            monthly_nusd=6000,
            routes={UseCase.NUTRITION: ROUTE},
        ),
    )


def record(ledger, profile, ai, reply):
    event = uuid4()
    assert ledger.reserve(event, profile, UseCase.NUTRITION, ai.policy)
    ledger.finish(event, reply, 125, ROUTE)
    return event


def test_private_costs_shared_admission_and_unknown_amounts(runtime, browser):
    from pete_e.api_routes import dependencies

    ai = configured(runtime)
    ledger = UsageLedger(runtime.pool)
    profiles = dependencies.get_profile_service()
    success = Reply(
        "success",
        usage=Usage(
            input_tokens=20,
            cached_tokens=10,
            output_tokens=3,
            reasoning_tokens=1,
            cache_write_tokens=5,
        ),
    )
    record(ledger, runtime.a, ai, success)
    record(ledger, runtime.a, ai, Reply("timeout"))
    other = record(ledger, runtime.b, ai, Reply("transport_error"))
    assert not ledger.reserve(uuid4(), runtime.a, UseCase.NUTRITION, ai.policy)
    for role in (ROLE_OWNER, ROLE_OPERATOR):
        report = usage_view(_user(role), profiles, ledger, ai)
        assert report["today"] == {
            **report["month"],
            "groups": report["today"]["groups"],
        }
        period = report["month"]
        assert (
            period["estimate"],
            period["held"],
            period["limited"],
            period["requests"],
        ) == (180, 1600, 1, 3)
        assert (
            period["input_tokens"] == 20
            and period["cached_tokens"] == 10
            and period["output_tokens"] == 3
        )
        assert len(report["days"]) == 7 and report["days"][-1]["estimate"] == 180
        assert len(report["recent"]) == 3 and other not in {
            r["request_id"] for r in report["recent"]
        }
        if role == ROLE_OWNER:
            budget = report["budget"]
            assert budget["windows"][0]["left"] == 620
            assert budget["routes"][0]["blocked"]
        else:
            assert report["budget"] is None
    assert usd(180) == "$0.00000018" and usd(None) == "Unknown"
    assert usd(0) == "$0.00" and usd(1_230_000_000) == "$1.23"


def test_utc_boundaries_history_and_disabled_provider(runtime, browser):
    from pete_e.api_routes import dependencies

    ledger = UsageLedger(runtime.pool)
    with runtime.pool.connection() as conn:
        for day in range(25):
            conn.execute(
                """
                INSERT INTO ai_usage(request_id,profile_id,started_at,model,use_case,pricing_version,
                                    outcome,estimated_nusd,held_nusd)
                VALUES (%s,%s,date_trunc('month',statement_timestamp(),'UTC') - %s * interval '24 hours',
                        'old-model','probe','v1','success',7,0)
            """,
                (uuid4(), runtime.a, day),
            )
    report = usage_view(
        _user(ROLE_OPERATOR),
        dependencies.get_profile_service(),
        ledger,
        AIService("disabled"),
    )
    assert report["budget"] is None and not report["food"] and not report["talk"]
    assert report["month"]["estimate"] == 7
    assert report["today"]["estimate"] == (7 if report["as_of"].day == 1 else 0)
    assert len(report["recent"]) == 20
    assert report["recent"][0]["started_at"].hour == 0
    assert sum(day["requests"] for day in report["days"]) == max(
        0, 8 - report["as_of"].day
    )
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.a,)
        )
    with pytest.raises(PermissionError):
        ledger.snapshot(runtime.a)
