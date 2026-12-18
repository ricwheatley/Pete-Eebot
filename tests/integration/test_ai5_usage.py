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
            assert budget["windows"][0]["estimate"] == 180
            assert budget["windows"][0]["held"] == 3200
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


PATH = "/console/ai-usage"


def test_unavailable_food_hold_survives_recent_list_and_stays_private(
    runtime, browser, food_ai, monkeypatch
):
    from pete_e.application import composition
    from tests.integration.test_photo_food import photo

    ai = composition.provide_ai_service()
    ledger = UsageLedger(runtime.pool)
    other = record(ledger, runtime.b, configured(runtime), Reply("timeout"))
    engine = food.service(runtime, runtime.a)
    calls = []

    def unavailable(request):
        calls.append(request.id)
        return Reply("unavailable")

    monkeypatch.setattr(food_ai, "respond", unavailable)
    failed = browser.post("/console/food/estimate", json=photo(engine))
    assert failed.status_code == 400 and "cost is unknown" in failed.text
    assert not engine.day()["entries"]
    (held,) = calls
    for _ in range(21):
        record(
            ledger,
            runtime.a,
            ai,
            Reply(
                "success", usage=Usage(input_tokens=1, cached_tokens=0, output_tokens=1)
            ),
        )
    html = browser.get(PATH).text
    totals, holds = html.split("Budget holds", 1)
    assert "Estimated spend" in totals and usd(21 * 30) in totals
    assert usd(ROUTE.reservation) not in totals
    assert str(held) in holds and str(other) not in html
    assert "unexpected status" in holds and "AI replied" in html
    assert str(held) not in html.split("Latest requests", 1)[1]
    assert calls == [held]
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE ai_usage SET started_at=started_at-interval '2 months' WHERE request_id=%s",
            (held,),
        )
    assert "Budget holds" not in browser.get(PATH).text


def test_page_is_scoped_escaped_and_never_contacts_ai(
    runtime, browser, food_ai, monkeypatch
):
    from pete_e.application import composition
    from tests.test_maintenance import session
    from fastapi.testclient import TestClient
    from pete_e import api

    ai = composition.provide_ai_service()
    ledger = UsageLedger(runtime.pool)
    assert "No requests yet" in browser.get(PATH).text
    other = record(ledger, runtime.b, configured(runtime), Reply("transport_error"))
    # One outcome group can contain both metered and unmetered failures.
    record(ledger, runtime.a, ai, Reply("invalid_response"))
    measured = Usage(input_tokens=10, cached_tokens=0, output_tokens=2)
    record(ledger, runtime.a, ai, Reply("invalid_response", usage=measured))
    event = record(ledger, runtime.a, ai, Reply("timeout"))
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE ai_usage SET model='<script>alert(1)</script>' WHERE request_id=%s",
            (event,),
        )
    page = browser.get(PATH)
    assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
    assert "Shared budget" not in page.text and "Provider ·" not in page.text
    assert str(event) in page.text and str(other) not in page.text
    assert "&lt;script&gt;" in page.text and "<script>alert" not in page.text
    assert "Timeout" in page.text and "held" in page.text
    group = page.text.split("synthetic · 2 requests", 1)[1].split("</summary>", 1)[0]
    assert usd(ROUTE.estimate(measured)) in group
    assert f"{usd(ROUTE.reservation)} held" in group
    assert browser.get(PATH + "?profile_id=1").status_code == 403
    assert (
        browser.get(PATH, headers={"Authorization": "Bearer synthetic"}).status_code
        == 403
    )
    assert browser.get(PATH, headers={"X-API-Key": "synthetic"}).status_code == 403
    assert browser.post(PATH, json={}).status_code == 405
    with monkeypatch.context() as owner:
        _, request = session(owner, ROLE_OWNER)
        from pete_e.api_routes import dependencies
        from pete_e.application.profile_service import ProfileService
        from pete_e.infrastructure.profile_repository import PostgresProfileRepository
        from pete_e.infrastructure.postgres_dal import PostgresDal

        owner.setattr(dependencies, "get_dal", lambda: PostgresDal(runtime.pool))
        owner.setattr(
            dependencies,
            "get_profile_service",
            lambda: ProfileService(PostgresProfileRepository(runtime.pool)),
        )
        with TestClient(
            api.app, cookies=request.cookies, headers=request.headers
        ) as client:
            html = client.get(PATH).text
            assert "Shared budget" in html and "Provider · Configured" in html
            assert "available to start" in html and "estimated + " in html
            assert str(other) not in html and "Transport error" not in html
    assert not food_ai.calls
    monkeypatch.setattr(
        composition, "provide_ai_service", lambda: AIService("disabled")
    )
    disabled = browser.get(PATH).text
    assert "Food AI off" in disabled and str(event) in disabled

    def fail(*args, **kwargs):
        raise RuntimeError("sensitive simulated diagnostics")

    monkeypatch.setattr(UsageLedger, "snapshot", fail)
    outage = browser.get(PATH).text
    assert (
        "Usage unavailable" in outage
        and "sensitive" not in outage
        and "$0.00" not in outage
    )
