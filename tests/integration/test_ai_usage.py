"""Exercise admission and recovery using the guarded disposable PostgreSQL fixture."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from pete_e.domain.ai import Policy, Reply, Route, Usage, UseCase
from pete_e.infrastructure.ai_usage import UsageLedger
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_provider_connections_integration as support

runtime = support.runtime
pytestmark = pytest.mark.integration

ROUTE = Route(
    model="synthetic",
    pricing_version="test",
    max_input_tokens=100,
    max_output_tokens=20,
    input_nusd=10,
    cached_nusd=1,
    cache_write_extra_nusd=2,
    output_nusd=20,
)


@pytest.mark.parametrize("runtime", ["20261228_training_retirement"], indirect=True)
def test_upgrade_and_cross_worker_budget(runtime):
    assert upgrade_database(runtime.dsn).current_revision == "20270104_body_measurements"
    ledger = UsageLedger(runtime.pool)
    assert ROUTE.reservation == 1600
    policy = Policy(
        enabled=True,
        profiles=(runtime.a, runtime.b),
        daily_nusd=1600,
        monthly_nusd=1700,
        routes={UseCase.PROBE: ROUTE},
    )
    requests = [(uuid4(), profile) for profile in policy.profiles]

    def reserve(args):
        return ledger.reserve(*args, UseCase.PROBE, policy)

    with ThreadPoolExecutor(max_workers=2) as pool:
        admitted = list(pool.map(reserve, requests))
    assert sum(admitted) == 1
    request_id, profile = requests[admitted.index(True)]
    other = requests[admitted.index(False)][1]
    assert ledger.summary(other)[0]["outcome"] == "limited"
    assert ledger.summary(profile)[0]["held_nusd"] == 1600
    usage = Usage(
        input_tokens=20,
        cached_tokens=10,
        output_tokens=3,
        reasoning_tokens=1,
        cache_write_tokens=5,
    )
    ledger.finish(request_id, Reply("invalid_response", usage=usage), 12, ROUTE)
    with pytest.raises(RuntimeError):
        ledger.finish(request_id, Reply("success", usage=usage), 12, ROUTE)
    assert upgrade_database(runtime.dsn).compatible
    summary = ledger.summary(profile)
    assert [row["period"] for row in summary] == ["day", "month"]
    assert all(
        row["estimated_nusd"] == 180 and row["held_nusd"] == 0 for row in summary
    )
    assert not ledger.reserve(
        uuid4(), other, UseCase.PROBE, policy.model_copy(update={"daily_nusd": 2000})
    )
    assert not ledger.reserve(
        uuid4(), other, UseCase.PROBE, policy.model_copy(update={"monthly_nusd": 2000})
    )


def test_unknown_charge_and_profile_gate(runtime):
    ledger = UsageLedger(runtime.pool)
    policy = Policy(
        enabled=True,
        profiles=(runtime.a,),
        daily_nusd=1600,
        monthly_nusd=1600,
        routes={UseCase.PROBE: ROUTE},
    )
    with pytest.raises(PermissionError):
        ledger.reserve(uuid4(), runtime.b, UseCase.PROBE, policy)
    assert ledger.summary(runtime.b) == []
    request_id = uuid4()
    assert ledger.reserve(request_id, runtime.a, UseCase.PROBE, policy)
    ledger.finish(request_id, Reply("timeout"), 300, ROUTE)
    row = ledger.summary(runtime.a)[0]
    assert row["estimated_nusd"] is None and row["held_nusd"] == 1600
    assert not ledger.reserve(uuid4(), runtime.a, UseCase.PROBE, policy)
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE ai_usage SET started_at=started_at-interval '2 months'")
    assert ledger.summary(runtime.a) == []
    assert ledger.reserve(uuid4(), runtime.a, UseCase.PROBE, policy)
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.a,)
        )
    with pytest.raises(PermissionError):
        ledger.reserve(uuid4(), runtime.a, UseCase.PROBE, policy)


def test_composed_read_cannot_cross_profiles_or_send_results(
    runtime, tmp_path, monkeypatch
):
    from datetime import datetime, timezone
    import json
    import requests
    from pete_e.application.composition import provide_ai_service
    from pete_e.application.nutrition_service import NutritionService
    from pete_e.config import settings
    from pete_e.infrastructure import postgres_dal
    from pete_e.infrastructure.profile_repository import PostgresProfileRepository
    from tests.integration.test_nutrition_adapter import MEAL

    policy = Policy(
        enabled=True,
        profiles=(runtime.a, runtime.b),
        daily_nusd=10000,
        monthly_nusd=10000,
        routes={UseCase.CONVERSATION: ROUTE},
    )
    path = tmp_path / "policy.json"
    key = tmp_path / "openai.key"
    path.write_text(policy.model_dump_json())
    key.write_text("synthetic")
    for file in (path, key):
        file.chmod(0o600)
    monkeypatch.setattr(settings, "PETEEEBOT_AI_CONFIG_FILE", path)
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: runtime.pool)
    profiles = PostgresProfileRepository(runtime.pool)
    meals = NutritionService(postgres_dal.PostgresDal(runtime.pool))
    meals.log_macros_for_profile(
        runtime.a,
        MEAL | {"timestamp": datetime.now(timezone.utc).isoformat()},
        timezone_name="Europe/London",
        strict_replay=True,
    )
    bodies = []

    def fake_post(self, url, **kwargs):
        bodies.append(kwargs["json"])
        result = requests.Response()
        result.status_code = 200
        result._content = json.dumps(
            {
                "status": "completed",
                "usage": {"input_tokens": 6, "output_tokens": 4},
                "output": [
                    {
                        "type": "function_call",
                        "name": "read_daily_totals",
                        "arguments": "{}",
                        "status": "completed",
                    }
                ],
            }
        ).encode()
        result._content_consumed = True
        return result

    monkeypatch.setattr(requests.Session, "post", fake_post)
    engine = provide_ai_service()
    for identifier, expected in ((runtime.a, 40), (runtime.b, 0)):
        result = engine.converse(
            profiles.get_profile_by_id(identifier), "Protein today?", daily_reader=meals
        )
        assert result.status == "daily_totals"
        assert result.value["total_protein_g"] == expected
        rows = UsageLedger(runtime.pool).summary(identifier)
        assert rows[0]["requests"] == 1 and rows[0]["estimated_nusd"] == 140
    assert len(bodies) == 2 and bodies[0] == bodies[1]
    assert "total_protein_g" not in json.dumps(bodies)
