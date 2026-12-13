from __future__ import annotations

from tests.profile_command_support import isolated_command_targets  # noqa: F401

from dataclasses import dataclass
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes import auth, dependencies, metrics, nutrition, plan
from pete_e.application.api_services import MetricsService, PlanService as ApiPlanService
from pete_e.application.exceptions import NotFoundError
from pete_e.application.nutrition_service import NutritionService
from pete_e.application.profile_service import ProfileService
from pete_e.application.running_goal import RunningGoalResolver
from pete_e.application.user_service import UserService
from pete_e.domain.auth import (
    AuthenticatedPrincipal,
    AuthUser,
    ROLE_OPERATOR,
    ROLE_OWNER,
    StoredUser,
    UserSession,
)
from pete_e.domain.profile import UserProfile
from pete_e.domain.running_planner import RunningGoal
from tests.edge_security_fakes import InMemoryEdgeSecurityRepository


pytestmark = pytest.mark.contract


class _SessionRepository:
    """In-memory application port used with the real UserService and password/session code."""

    def __init__(self) -> None:
        self.users: dict[int, StoredUser] = {}
        self.logins: dict[str, StoredUser] = {}
        self.sessions: dict[str, UserSession] = {}
        self._next_user_id = 1
        self._next_session_id = 1

    def create_user(
        self,
        *,
        username,
        username_normalized,
        email,
        email_normalized,
        display_name,
        password_hash,
        roles,
    ):
        user = AuthUser(
            id=self._next_user_id,
            username=username,
            email=email,
            display_name=display_name,
            roles=roles,
            is_active=True,
        )
        self._next_user_id += 1
        stored = StoredUser(user=user, password_hash=password_hash)
        self.users[user.id] = stored
        self.logins[username_normalized] = stored
        if email_normalized:
            self.logins[email_normalized] = stored
        return user

    def get_user_by_login(self, login_normalized):
        return self.logins.get(login_normalized)

    def record_successful_login(self, user_id, when):
        return None

    def create_session(self, *, user_id, token_hash, expires_at, ip_address=None, user_agent=None):
        session = UserSession(
            id=self._next_session_id,
            user_id=user_id,
            created_at=datetime.now(timezone.utc),
            expires_at=expires_at,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        self._next_session_id += 1
        self.sessions[token_hash] = session
        return session

    def get_user_for_active_session(self, token_hash, now):
        session = self.sessions.get(token_hash)
        if session is None or session.revoked_at is not None or session.expires_at <= now:
            return None
        stored = self.users.get(session.user_id)
        return stored.user if stored and stored.user.is_active else None

    def touch_session(self, token_hash, when):
        return None


class _ProfileRepository:
    def __init__(self, profiles: list[UserProfile], assignments: dict[int, list[str]]) -> None:
        self.profiles = {profile.slug: profile for profile in profiles}
        self.assignments = assignments

    def get_default_profile(self):
        return next((profile for profile in self.profiles.values() if profile.is_default), None)

    def get_profile_by_slug(self, slug):
        return self.profiles.get(slug)

    def get_default_profile_for_user(self, user_id):
        assigned = self.list_profiles_for_user(user_id)
        return next((profile for profile in assigned if profile.is_default), assigned[0] if assigned else None)

    def get_profile_by_slug_for_user(self, user_id, slug):
        if slug not in self.assignments.get(user_id, []):
            return None
        return self.profiles.get(slug)

    def list_profiles_for_user(self, user_id):
        return [self.profiles[slug] for slug in self.assignments.get(user_id, [])]

    def list_profiles(self):
        return list(self.profiles.values())


class _NutritionDal:
    def __init__(self, *, default_profile_id: int = 10) -> None:
        self.default_profile_id = default_profile_id
        self.rows: dict[int, dict] = {}
        self.next_id = 1
        self.profile_calls: list[tuple] = []

    def _allowed(self, row: dict, profile_id: int | None) -> bool:
        owner = row.get("profile_id")
        return owner == profile_id or (
            owner is None
            and (profile_id is None or profile_id == self.default_profile_id)
        )

    def insert_nutrition_log_for_profile(self, profile_id, record):
        self.profile_calls.append(("insert", profile_id))
        for row in self.rows.values():
            if row.get("profile_id") != profile_id:
                continue
            if row["dedupe_fingerprint"] == record["dedupe_fingerprint"] or (
                record.get("client_event_id") is not None
                and row.get("client_event_id") == record.get("client_event_id")
            ):
                return dict(row), True
        row = {"id": self.next_id, **record, "profile_id": profile_id}
        self.rows[self.next_id] = row
        self.next_id += 1
        return dict(row), False

    def update_nutrition_log_for_profile(self, profile_id, log_id, patch):
        self.profile_calls.append(("update", profile_id, log_id))
        row = self.rows.get(log_id)
        if row is None or not self._allowed(row, profile_id):
            raise KeyError(log_id)
        previous_date = row["local_date"]
        row.update(patch)
        if row.get("estimated_total_calories") is not None:
            row["calories_est"] = row["estimated_total_calories"]
        elif any(
            field in patch
            for field in ("protein_g", "carbs_g", "fat_g", "alcohol_g")
        ):
            row["calories_est"] = (
                (row["protein_g"] * 4)
                + (row["carbs_g"] * 4)
                + (row["fat_g"] * 9)
                + ((row.get("alcohol_g") or 0) * 7)
            )
        return {**row, "previous_local_date": previous_date}

    def get_nutrition_daily_summary_for_profile(self, profile_id, target_date):
        self.profile_calls.append(("summary", profile_id, target_date))
        rows = [
            row
            for row in self.rows.values()
            if row["local_date"] == target_date and self._allowed(row, profile_id)
        ]
        return {
            "local_date": target_date,
            "protein_g": sum(row["protein_g"] for row in rows),
            "carbs_g": sum(row["carbs_g"] for row in rows),
            "fat_g": sum(row["fat_g"] for row in rows),
            "alcohol_g": sum((row.get("alcohol_g") or 0) for row in rows),
            "fiber_g": sum((row.get("fiber_g") or 0) for row in rows),
            "calories_est": sum(row["calories_est"] for row in rows),
            "meals_logged": len(rows),
            "source_breakdown": {},
            "confidence_breakdown": {},
            "last_logged_at": None,
        }

    def get_nutrition_daily_summaries_for_profile(
        self,
        profile_id,
        start_date,
        end_date,
    ):
        current = start_date
        rows = []
        while current <= end_date:
            summary = self.get_nutrition_daily_summary_for_profile(
                profile_id,
                current,
            )
            rows.append({**summary, "date": current})
            current = date.fromordinal(current.toordinal() + 1)
        return rows

    def get_nutrition_logs_for_profile(self, profile_id, target_date, *, limit=25):
        self.profile_calls.append(("logs", profile_id, target_date))
        return [
            dict(row)
            for row in sorted(
                self.rows.values(),
                key=lambda item: (item["eaten_at"], item["id"]),
                reverse=True,
            )
            if row["local_date"] == target_date and self._allowed(row, profile_id)
        ][:limit]

    def refresh_daily_summary_range(self, *dates):
        return None


class _MetricsDal:
    def __init__(self, nutrition_dal: _NutritionDal) -> None:
        self.nutrition_dal = nutrition_dal
        self.plan_reads: list[tuple[str, int]] = []
        self.trace_reads: list[tuple[int | None, int, int]] = []
        self.health_reads: list[int | None] = []
        self.trace_owners = {
            1_001: 10,
            1_002: 10,
            2_001: 20,
        }

    def get_historical_data(self, start_date, end_date):
        return []

    def get_health_history_for_profile(
        self,
        profile_id,
        start_date,
        end_date,
        **kwargs,
    ):
        del start_date, kwargs
        self.health_reads.append(profile_id)
        weights = {10: 70.0, 20: 90.0}
        weight = weights.get(profile_id)
        return [{"date": end_date, "weight_kg": weight}] if weight is not None else []

    def get_recent_running_workouts(self, *, days, end_date):
        return []

    def get_recent_strength_workouts(self, *, days, end_date):
        return []

    def get_nutrition_daily_summaries(self, start_date, end_date):
        return []

    def get_nutrition_daily_summaries_for_profile(
        self,
        profile_id,
        start_date,
        end_date,
    ):
        return self.nutrition_dal.get_nutrition_daily_summaries_for_profile(
            profile_id,
            start_date,
            end_date,
        )

    def get_active_plan(self):
        return None

    def get_effective_active_plan_for_profile(self, profile_id: int):
        self.plan_reads.append(("context", profile_id))
        return {
            "id": (profile_id * 100) + 1,
            "command_target_id": "private-job-receipt",
            "profile_id": profile_id,
            "start_date": datetime(2026, 8, 17, tzinfo=timezone.utc).date(),
            "weeks": 4,
            "is_active": True,
        }

    def get_plan_for_day_for_profile(self, profile_id: int, target_date):
        self.plan_reads.append(("day", profile_id))
        return ["workout_date", "exercise_name"], [
            (target_date, f"Profile {profile_id} day")
        ]

    def get_plan_for_week_for_profile(self, profile_id: int, start_date):
        self.plan_reads.append(("week", profile_id))
        return ["workout_date", "exercise_name"], [
            (start_date, f"Profile {profile_id} week")
        ]

    def get_plan_decision_trace_for_profile(
        self,
        profile_id: int | None,
        plan_id: int,
        week_number: int,
    ):
        self.trace_reads.append((profile_id, plan_id, week_number))
        if self.trace_owners.get(plan_id) != profile_id:
            return None
        return [{"stage": f"profile-{profile_id}", "reason_code": "authorized"}]

    def get_latest_training_maxes(self):
        return {}

    def get_latest_training_max_date(self):
        return None


class _GoalRepository:
    def __init__(self) -> None:
        self.goals = {
            10: RunningGoal(target_race="alice-10k"),
            20: RunningGoal(target_race="bob-marathon"),
        }
        self.reads: list[int] = []

    def get_for_profile(self, profile_id: int) -> RunningGoal | None:
        self.reads.append(profile_id)
        return self.goals.get(profile_id)


@dataclass
class _ContractContext:
    alice_client: TestClient
    bob_client: TestClient
    owner_client: TestClient
    machine_client: TestClient
    alice: AuthUser
    bob: AuthUser
    metrics_service: MetricsService
    goal_repository: _GoalRepository
    metrics_dal: _MetricsDal
    nutrition_dal: _NutritionDal


@pytest.fixture()
def contract_context(monkeypatch: pytest.MonkeyPatch):
    user_service = UserService(_SessionRepository())
    alice = user_service.create_user(username="alice", password="alice-pass", roles=(ROLE_OPERATOR,))
    bob = user_service.create_user(username="bob", password="bob-password", roles=(ROLE_OPERATOR,))
    user_service.create_user(username="owner", password="owner-pass", roles=(ROLE_OWNER,))
    profile_repository = _ProfileRepository(
        profiles=[
            UserProfile(
                id=10,
                slug="alice-profile",
                display_name="Alice Athlete",
                height_cm=165,
                goal_weight_kg=60,
                timezone="Europe/London",
                is_default=True,
            ),
            UserProfile(
                id=20,
                slug="bob-profile",
                display_name="Bob Athlete",
                height_cm=190,
                goal_weight_kg=95,
                timezone="Europe/London",
            ),
        ],
        assignments={alice.id: ["alice-profile"], bob.id: ["bob-profile"]},
    )
    goal_repository = _GoalRepository()
    profile_service = ProfileService(profile_repository)
    nutrition_dal = _NutritionDal()
    metrics_dal = _MetricsDal(nutrition_dal)
    metrics_service = MetricsService(
        metrics_dal,
        profile_service=profile_service,
        running_goal_resolver=RunningGoalResolver(
            settings_source=dependencies.settings,
            repository=goal_repository,
        ),
    )

    monkeypatch.setattr(dependencies, "get_user_service", lambda: user_service)
    edge_repository = InMemoryEdgeSecurityRepository()
    monkeypatch.setattr(dependencies, "get_edge_security_repository", lambda: edge_repository)
    monkeypatch.setattr(auth, "get_user_service", lambda: user_service)
    monkeypatch.setattr(metrics, "get_metrics_service", lambda: metrics_service)
    monkeypatch.setattr(metrics, "get_profile_service", lambda: profile_service)
    monkeypatch.setattr(nutrition, "get_profile_service", lambda: profile_service)
    monkeypatch.setattr(
        nutrition,
        "get_nutrition_service",
        lambda: NutritionService(nutrition_dal),
    )
    monkeypatch.setattr(plan, "get_profile_service", lambda: profile_service)
    monkeypatch.setattr(plan, "get_plan_service", lambda: ApiPlanService(metrics_dal))
    monkeypatch.setattr(dependencies.settings, "PETEEEBOT_API_KEY", "profile-contract-key", raising=False)
    monkeypatch.setattr(
        "pete_e.application.api_services.alerts.emit_stale_ingest_if_needed",
        lambda **_kwargs: False,
    )

    with (
        TestClient(api.app) as alice_client,
        TestClient(api.app) as bob_client,
        TestClient(api.app) as owner_client,
        TestClient(api.app) as machine_client,
    ):
        alice_login = alice_client.post(
            "/api/v1/auth/login",
            json={"login": "alice", "password": "alice-pass"},
        )
        bob_login = bob_client.post(
            "/api/v1/auth/login",
            json={"login": "bob", "password": "bob-password"},
        )
        owner_login = owner_client.post(
            "/api/v1/auth/login",
            json={"login": "owner", "password": "owner-pass"},
        )
        assert alice_login.status_code == 200
        assert bob_login.status_code == 200
        assert owner_login.status_code == 200
        yield _ContractContext(
            alice_client=alice_client,
            bob_client=bob_client,
            owner_client=owner_client,
            machine_client=machine_client,
            alice=alice,
            bob=bob,
            metrics_service=metrics_service,
            goal_repository=goal_repository,
            metrics_dal=metrics_dal,
            nutrition_dal=nutrition_dal,
        )


def _error_contract(response) -> tuple[int, str, str]:
    error = response.json()["error"]
    return response.status_code, error["code"], error["message"]


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(dependencies.csrf_cookie_name())
    assert token
    return {dependencies.CSRF_HEADER_NAME: token}


def _nutrition_payload(*, event_id: str, protein_g: int = 40) -> dict:
    return {
        "protein_g": protein_g,
        "carbs_g": 50,
        "fat_g": 10,
        "timestamp": "2026-08-22T12:00:00+00:00",
        "client_event_id": event_id,
        "source": "authorization-contract",
    }


def test_profile_owned_nutrition_create_summary_and_explicit_update_are_isolated(
    contract_context,
) -> None:
    ctx = contract_context
    alice_create = ctx.alice_client.post(
        "/api/v1/nutrition/log-macros",
        params={"profile": "alice-profile"},
        json=_nutrition_payload(event_id="alice-meal"),
        headers=_csrf_headers(ctx.alice_client),
    )
    bob_create = ctx.bob_client.post(
        "/api/v1/nutrition/log-macros",
        params={"profile": "bob-profile"},
        json=_nutrition_payload(event_id="bob-meal", protein_g=20),
        headers=_csrf_headers(ctx.bob_client),
    )

    assert alice_create.status_code == bob_create.status_code == 200
    alice_id = alice_create.json()["id"]
    bob_id = bob_create.json()["id"]
    assert ctx.nutrition_dal.rows[alice_id]["profile_id"] == 10
    assert ctx.nutrition_dal.rows[bob_id]["profile_id"] == 20
    assert "profile_id" not in alice_create.json()

    alice_summary = ctx.alice_client.get(
        "/api/v1/nutrition/daily-summary",
        params={"date": "2026-08-22", "profile": "alice-profile"},
    )
    bob_summary = ctx.bob_client.get(
        "/api/v1/nutrition/daily-summary",
        params={"date": "2026-08-22", "profile": "bob-profile"},
    )
    assert alice_summary.json()["meals_logged"] == 1
    assert alice_summary.json()["total_protein_g"] == 40.0
    assert bob_summary.json()["meals_logged"] == 1
    assert bob_summary.json()["total_protein_g"] == 20.0

    own_update = ctx.alice_client.patch(
        f"/api/v1/nutrition/log-macros/{alice_id}",
        params={"profile": "alice-profile"},
        json={"protein_g": 45},
        headers=_csrf_headers(ctx.alice_client),
    )
    wrong_profile = ctx.alice_client.patch(
        f"/api/v1/nutrition/log-macros/{bob_id}",
        params={"profile": "alice-profile"},
        json={"protein_g": 99},
        headers=_csrf_headers(ctx.alice_client),
    )
    missing = ctx.alice_client.patch(
        "/api/v1/nutrition/log-macros/99999",
        params={"profile": "alice-profile"},
        json={"protein_g": 99},
        headers=_csrf_headers(ctx.alice_client),
    )

    assert own_update.status_code == 200
    assert own_update.json()["protein_g"] == 45.0
    assert ctx.nutrition_dal.rows[bob_id]["protein_g"] == 20
    assert _error_contract(wrong_profile) == _error_contract(missing) == (
        404,
        "nutrition_log_not_found",
        "Nutrition log not found.",
    )


def test_nutrition_profile_resolution_precedes_reads_and_writes(contract_context) -> None:
    ctx = contract_context
    calls_before = list(ctx.nutrition_dal.profile_calls)

    denied_read = ctx.alice_client.get(
        "/api/v1/nutrition/daily-summary",
        params={"date": "2026-08-22", "profile": "bob-profile"},
    )
    denied_write = ctx.alice_client.post(
        "/api/v1/nutrition/log-macros",
        params={"profile": "bob-profile"},
        json=_nutrition_payload(event_id="denied"),
        headers=_csrf_headers(ctx.alice_client),
    )

    assert _error_contract(denied_read) == _error_contract(denied_write) == (
        404,
        "profile_not_found",
        "Profile not found.",
    )
    assert ctx.nutrition_dal.profile_calls == calls_before


def test_nutrition_omitted_profile_is_principal_aware_and_global_readers_may_select(
    contract_context,
) -> None:
    ctx = contract_context
    alice = ctx.alice_client.post(
        "/api/v1/nutrition/log-macros",
        json=_nutrition_payload(event_id="alice-default"),
        headers=_csrf_headers(ctx.alice_client),
    )
    bob = ctx.bob_client.post(
        "/api/v1/nutrition/log-macros",
        json=_nutrition_payload(event_id="bob-default"),
        headers=_csrf_headers(ctx.bob_client),
    )
    owner = ctx.owner_client.post(
        "/api/v1/nutrition/log-macros",
        params={"profile": "bob-profile"},
        json=_nutrition_payload(event_id="owner-for-bob"),
        headers=_csrf_headers(ctx.owner_client),
    )
    machine = ctx.machine_client.post(
        "/api/v1/nutrition/log-macros",
        params={"profile": "bob-profile"},
        json=_nutrition_payload(event_id="machine-for-bob"),
        headers={"X-API-Key": "profile-contract-key"},
    )

    assert alice.status_code == bob.status_code == owner.status_code == machine.status_code == 200
    assert ctx.nutrition_dal.rows[alice.json()["id"]]["profile_id"] == 10
    for response in (bob, owner, machine):
        assert ctx.nutrition_dal.rows[response.json()["id"]]["profile_id"] == 20


def test_default_profile_gets_legacy_plus_owned_without_double_counting(contract_context) -> None:
    ctx = contract_context
    service = NutritionService(ctx.nutrition_dal)
    legacy = service.log_macros_for_profile(
        None,
        _nutrition_payload(event_id="legacy-meal", protein_g=10),
    )
    owned = ctx.alice_client.post(
        "/api/v1/nutrition/log-macros",
        params={"profile": "alice-profile"},
        json=_nutrition_payload(event_id="owned-meal", protein_g=30),
        headers=_csrf_headers(ctx.alice_client),
    )

    alice_summary = ctx.alice_client.get(
        "/api/v1/nutrition/daily-summary",
        params={"date": "2026-08-22", "profile": "alice-profile"},
    )
    bob_summary = ctx.bob_client.get(
        "/api/v1/nutrition/daily-summary",
        params={"date": "2026-08-22", "profile": "bob-profile"},
    )
    denied_legacy_update = ctx.bob_client.patch(
        f"/api/v1/nutrition/log-macros/{legacy['id']}",
        params={"profile": "bob-profile"},
        json={"protein_g": 90},
        headers=_csrf_headers(ctx.bob_client),
    )
    default_legacy_update = ctx.alice_client.patch(
        f"/api/v1/nutrition/log-macros/{legacy['id']}",
        params={"profile": "alice-profile"},
        json={"protein_g": 15},
        headers=_csrf_headers(ctx.alice_client),
    )

    assert owned.status_code == 200
    assert alice_summary.json()["meals_logged"] == 2
    assert alice_summary.json()["total_protein_g"] == 40.0
    assert bob_summary.json()["meals_logged"] == 0
    assert _error_contract(denied_legacy_update) == (
        404,
        "nutrition_log_not_found",
        "Nutrition log not found.",
    )
    assert default_legacy_update.status_code == 200
    assert default_legacy_update.json()["protein_g"] == 15.0


def test_coach_state_nutrition_context_uses_the_authorized_profile_scope(
    contract_context,
) -> None:
    ctx = contract_context
    for client, profile, event_id, protein in (
        (ctx.alice_client, "alice-profile", "alice-coach", 40),
        (ctx.bob_client, "bob-profile", "bob-coach", 20),
    ):
        created = client.post(
            "/api/v1/nutrition/log-macros",
            params={"profile": profile},
            json=_nutrition_payload(event_id=event_id, protein_g=protein),
            headers=_csrf_headers(client),
        )
        assert created.status_code == 200

    alice = ctx.alice_client.get(
        "/api/v1/coach_state",
        params={"date": "2026-08-22", "profile": "alice-profile"},
    )
    bob = ctx.bob_client.get(
        "/api/v1/coach_state",
        params={"date": "2026-08-22", "profile": "bob-profile"},
    )

    assert alice.status_code == bob.status_code == 200
    assert alice.json()["nutrition"]["last_7d"]["protein_g_avg"] == 40.0
    assert bob.json()["nutrition"]["last_7d"]["protein_g_avg"] == 20.0


def test_health_summary_endpoints_resolve_before_scoped_source_reads(
    contract_context,
) -> None:
    ctx = contract_context

    alice_summary = ctx.alice_client.get(
        "/api/v1/daily_summary",
        params={"date": "2026-08-22", "profile": "alice-profile"},
    )
    bob_overview = ctx.owner_client.get(
        "/api/v1/metrics_overview",
        params={"date": "2026-08-22", "profile": "bob-profile"},
    )
    reads_before_denial = list(ctx.metrics_dal.health_reads)
    denied = ctx.alice_client.get(
        "/api/v1/daily_summary",
        params={"date": "2026-08-22", "profile": "bob-profile"},
    )

    assert alice_summary.status_code == bob_overview.status_code == 200
    assert alice_summary.json()["metrics"]["weight_kg"]["value"] == 70.0
    weight_row = next(
        row for row in bob_overview.json()["rows"] if row[0] == "weight"
    )
    assert weight_row[1] == 90.0
    assert _error_contract(denied) == (
        404,
        "profile_not_found",
        "Profile not found.",
    )
    assert ctx.metrics_dal.health_reads == reads_before_denial


def test_health_summary_openapi_documents_optional_profile_selection() -> None:
    schema = api.app.openapi()
    for path in ("/api/v1/metrics_overview", "/api/v1/daily_summary"):
        parameters = {
            item["name"]: item
            for item in schema["paths"][path]["get"]["parameters"]
        }
        assert parameters["profile"]["required"] is False


def test_nutrition_openapi_documents_optional_profile_selection() -> None:
    schema = api.app.openapi()
    for path, method in (
        ("/api/v1/nutrition/log-macros", "post"),
        ("/api/v1/nutrition/log-macros/{log_id}", "patch"),
        ("/api/v1/nutrition/daily-summary", "get"),
    ):
        parameters = {
            item["name"]: item
            for item in schema["paths"][path][method]["parameters"]
        }
        assert parameters["profile"]["required"] is False


def test_settings_only_identity_retains_null_owned_create_read_and_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dal = _NutritionDal()
    monkeypatch.setattr(nutrition, "get_profile_service", lambda: ProfileService())
    monkeypatch.setattr(
        nutrition,
        "get_nutrition_service",
        lambda: NutritionService(dal),
    )
    monkeypatch.setattr(
        dependencies.settings,
        "PETEEEBOT_API_KEY",
        "settings-nutrition-key",
        raising=False,
    )
    monkeypatch.setattr(
        nutrition,
        "enforce_command_rate_limit",
        lambda *_args, **_kwargs: None,
    )
    headers = {"X-API-Key": "settings-nutrition-key"}

    with TestClient(api.app) as client:
        created = client.post(
            "/api/v1/nutrition/log-macros",
            json=_nutrition_payload(event_id="settings-legacy"),
            headers=headers,
        )
        summary = client.get(
            "/api/v1/nutrition/daily-summary",
            params={"date": "2026-08-22"},
            headers=headers,
        )
        updated = client.patch(
            f"/api/v1/nutrition/log-macros/{created.json()['id']}",
            json={"protein_g": 50},
            headers=headers,
        )

    assert created.status_code == summary.status_code == updated.status_code == 200
    assert dal.rows[created.json()["id"]]["profile_id"] is None
    assert summary.json()["meals_logged"] == 1
    assert updated.json()["protein_g"] == 50.0


def test_profile_nutrition_api_rejects_body_owner_and_fails_closed_without_dal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(nutrition, "get_profile_service", lambda: ProfileService())
    monkeypatch.setattr(
        nutrition,
        "get_nutrition_service",
        lambda: NutritionService(object()),
    )
    monkeypatch.setattr(
        nutrition,
        "enforce_command_rate_limit",
        lambda *_args, **_kwargs: None,
    )
    headers = {"X-API-Key": "test-api-key"}

    with TestClient(api.app) as client:
        rejected_owner = client.post(
            "/api/v1/nutrition/log-macros",
            json={**_nutrition_payload(event_id="claimed-owner"), "profile_id": 99},
            headers=headers,
        )
        unavailable = client.get(
            "/api/v1/nutrition/daily-summary",
            params={"date": "2026-08-22"},
            headers=headers,
        )

    assert _error_contract(rejected_owner) == (
        400,
        "invalid_nutrition_payload",
        "profile_id is not accepted in a nutrition payload.",
    )
    assert _error_contract(unavailable) == (
        503,
        "data_access_failed",
        "Profile-aware nutrition persistence is unavailable.",
    )


def test_nutrition_api_maps_profile_repository_failure_to_data_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _UnavailableProfiles:
        def resolve_profile(self, profile_slug, *, principal):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(nutrition, "get_profile_service", _UnavailableProfiles)

    with TestClient(api.app) as client:
        response = client.get(
            "/api/v1/nutrition/daily-summary",
            params={"date": "2026-08-22"},
            headers={"X-API-Key": "test-api-key"},
        )

    assert _error_contract(response) == (
        503,
        "data_access_failed",
        "Failed to resolve nutrition profile.",
    )


def test_real_sessions_scope_coach_and_goal_metadata_without_enumeration(contract_context) -> None:
    ctx = contract_context

    own_coach = ctx.alice_client.get(
        "/api/v1/coach_state",
        params={"date": "2026-08-22", "profile": "alice-profile"},
    )
    denied_coach = ctx.alice_client.get(
        "/api/v1/coach_state",
        params={"date": "2026-08-22", "profile": "bob-profile"},
    )
    denied_goal = ctx.alice_client.get(
        "/api/v1/goal_state",
        params={"profile": "bob-profile"},
    )
    missing_goal = ctx.alice_client.get(
        "/api/v1/goal_state",
        params={"profile": "missing-profile"},
    )
    bob_default = ctx.bob_client.get(
        "/api/v1/goal_state",
    )

    assert own_coach.status_code == 200
    assert own_coach.json()["profile"]["slug"] == "alice-profile"
    assert own_coach.json()["goal_state"]["running_goal"]["target_race"] == "alice-10k"
    assert bob_default.status_code == 200
    assert bob_default.json()["profile"]["slug"] == "bob-profile"
    assert bob_default.json()["running_goal"]["target_race"] == "bob-marathon"
    assert _error_contract(denied_coach) == (404, "profile_not_found", "Profile not found.")
    assert _error_contract(denied_goal) == _error_contract(missing_goal)
    for denied in (denied_coach, denied_goal):
        assert set(denied.json()) == {"error"}
        assert set(denied.json()["error"]) == {"code", "message", "correlation_id"}


def test_machine_api_key_has_explicit_global_profile_read_scope(contract_context) -> None:
    ctx = contract_context
    headers = {"X-API-Key": "profile-contract-key"}

    bob_goal = ctx.machine_client.get(
        "/api/v1/goal_state",
        params={"profile": "bob-profile"},
        headers=headers,
    )
    default_goal = ctx.machine_client.get("/api/v1/goal_state", headers=headers)

    assert bob_goal.status_code == 200
    assert bob_goal.json()["profile"]["slug"] == "bob-profile"
    assert default_goal.status_code == 200
    assert default_goal.json()["profile"]["slug"] == "alice-profile"


def test_plan_routes_authorize_profile_and_preserve_public_shapes(contract_context) -> None:
    ctx = contract_context

    own_context = ctx.alice_client.get(
        "/api/v1/plan_context",
        params={"date": "2026-08-24", "profile": "alice-profile"},
    )
    own_day = ctx.alice_client.get(
        "/api/v1/plan_for_day",
        params={"date": "2026-08-24", "profile": "alice-profile"},
    )
    own_week = ctx.alice_client.get(
        "/api/v1/plan_for_week",
        params={"start_date": "2026-08-24", "profile": "alice-profile"},
    )
    denied = ctx.alice_client.get(
        "/api/v1/plan_context",
        params={"date": "2026-08-24", "profile": "bob-profile"},
    )
    missing = ctx.alice_client.get(
        "/api/v1/plan_context",
        params={"date": "2026-08-24", "profile": "missing-profile"},
    )

    assert own_context.status_code == own_day.status_code == own_week.status_code == 200
    assert "profile_id" not in own_context.json()["active_plan"]
    assert "command_target_id" not in own_context.json()["active_plan"]
    assert own_day.json()["columns"] == ["workout_date", "exercise_name"]
    assert own_week.json()["columns"] == ["workout_date", "exercise_name"]
    assert own_day.json()["rows"][0]["exercise_name"] == "Profile 10 day"
    assert own_week.json()["rows"][0]["exercise_name"] == "Profile 10 week"
    assert _error_contract(denied) == _error_contract(missing)
    assert ("context", 20) not in ctx.metrics_dal.plan_reads
    assert ctx.metrics_dal.plan_reads[-3:] == [
        ("context", 10),
        ("day", 10),
        ("week", 10),
    ]


def test_explicit_plan_trace_ids_are_authorized_against_the_resolved_profile(
    contract_context,
) -> None:
    ctx = contract_context

    active = ctx.alice_client.get(
        "/api/v1/plan_decision_trace",
        params={"profile": "alice-profile", "plan_id": 1_001, "week_number": 1},
    )
    historical = ctx.alice_client.get(
        "/api/v1/plan_decision_trace",
        params={"profile": "alice-profile", "plan_id": 1_002, "week_number": 2},
    )
    wrong_profile = ctx.alice_client.get(
        "/api/v1/plan_decision_trace",
        params={"profile": "alice-profile", "plan_id": 2_001, "week_number": 1},
    )
    missing = ctx.alice_client.get(
        "/api/v1/plan_decision_trace",
        params={"profile": "alice-profile", "plan_id": 9_999, "week_number": 1},
    )

    assert active.status_code == historical.status_code == 200
    assert set(active.json()) == {"plan_id", "week_number", "trace"}
    assert active.json()["trace"] == [
        {"stage": "profile-10", "reason_code": "authorized"}
    ]
    assert historical.json()["plan_id"] == 1_002
    assert _error_contract(wrong_profile) == _error_contract(missing) == (
        404,
        "plan_not_found",
        "Plan not found.",
    )


def test_trace_profile_selection_is_principal_aware_before_the_plan_read(
    contract_context,
) -> None:
    ctx = contract_context

    omitted = ctx.alice_client.get(
        "/api/v1/plan_decision_trace",
        params={"plan_id": 1_001, "week_number": 1},
    )
    reads_before_denial = list(ctx.metrics_dal.trace_reads)
    unassigned = ctx.alice_client.get(
        "/api/v1/plan_decision_trace",
        params={"profile": "bob-profile", "plan_id": 2_001, "week_number": 1},
    )

    assert omitted.status_code == 200
    assert ctx.metrics_dal.trace_reads[-1] == (10, 1_001, 1)
    assert _error_contract(unassigned) == (
        404,
        "profile_not_found",
        "Profile not found.",
    )
    assert ctx.metrics_dal.trace_reads == reads_before_denial


def test_owner_and_trusted_machine_may_select_any_existing_profile_trace(
    contract_context,
) -> None:
    ctx = contract_context
    params = {"profile": "bob-profile", "plan_id": 2_001, "week_number": 1}

    owner = ctx.owner_client.get("/api/v1/plan_decision_trace", params=params)
    machine = ctx.machine_client.get(
        "/api/v1/plan_decision_trace",
        params=params,
        headers={"X-API-Key": "profile-contract-key"},
    )

    assert owner.status_code == machine.status_code == 200
    assert owner.json() == machine.json()
    assert owner.json()["trace"][0]["stage"] == "profile-20"


def test_decision_trace_openapi_documents_optional_profile_selection() -> None:
    operation = api.app.openapi()["paths"]["/api/v1/plan_decision_trace"]["get"]
    parameters = {item["name"]: item for item in operation["parameters"]}

    assert parameters["profile"]["required"] is False
    assert parameters["plan_id"]["required"] is True
    assert parameters["week_number"]["required"] is True


def test_settings_only_identity_can_request_only_the_active_legacy_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _SettingsTraceDal:
        def __init__(self) -> None:
            self.reads: list[tuple[int | None, int, int]] = []

        def get_plan_decision_trace_for_profile(
            self,
            profile_id: int | None,
            plan_id: int,
            week_number: int,
        ):
            self.reads.append((profile_id, plan_id, week_number))
            return [] if profile_id is None and plan_id == 77 else None

    dal = _SettingsTraceDal()
    monkeypatch.setattr(plan, "get_profile_service", lambda: ProfileService())
    monkeypatch.setattr(plan, "get_plan_service", lambda: ApiPlanService(dal))

    with TestClient(api.app) as client:
        active_legacy = client.get(
            "/api/v1/plan_decision_trace",
            params={"plan_id": 77, "week_number": 1},
            headers={"X-API-Key": "test-api-key"},
        )
        other = client.get(
            "/api/v1/plan_decision_trace",
            params={"plan_id": 78, "week_number": 1},
            headers={"X-API-Key": "test-api-key"},
        )

    assert active_legacy.status_code == 200
    assert active_legacy.json() == {"plan_id": 77, "week_number": 1, "trace": []}
    assert _error_contract(other) == (404, "plan_not_found", "Plan not found.")
    assert dal.reads == [(None, 77, 1), (None, 78, 1)]


def test_direct_metrics_service_calls_require_and_enforce_the_principal(contract_context) -> None:
    ctx = contract_context
    alice_principal = AuthenticatedPrincipal.for_user(ctx.alice)

    own_goal = ctx.metrics_service.goal_state(principal=alice_principal, profile_slug="alice-profile")

    assert own_goal["profile"]["slug"] == "alice-profile"
    assert own_goal["running_goal"]["target_race"] == "alice-10k"
    assert ctx.goal_repository.reads == [10]
    with pytest.raises(NotFoundError):
        ctx.metrics_service.coach_state(
            "2026-08-22",
            principal=alice_principal,
            profile_slug="bob-profile",
        )
    with pytest.raises(NotFoundError):
        ctx.metrics_service.goal_state(principal=alice_principal, profile_slug="bob-profile")
    assert ctx.goal_repository.reads == [10]
    with pytest.raises(TypeError):
        ctx.metrics_service.goal_state(profile_slug="alice-profile")  # type: ignore[call-arg]


def test_denied_profile_audit_does_not_claim_a_resolved_private_profile(
    contract_context,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = []
    monkeypatch.setattr(
        "pete_e.application.profile_service.log_utils.log_event",
        lambda **fields: events.append(fields),
    )

    response = contract_context.alice_client.get(
        "/api/v1/goal_state",
        params={"profile": "bob-profile"},
    )

    denied = [event for event in events if event.get("event") == "profile_authorization"][-1]
    assert response.status_code == 404
    assert denied["actor_id"] == f"user:{contract_context.alice.id}"
    assert denied["requested_profile_slug"] == "bob-profile"
    assert denied["outcome"] == "denied"
    assert "profile_id" not in denied


@pytest.mark.parametrize("prefix", ["", "/api/v1"])
def test_recent_workouts_route_resolves_authority_and_hides_global_strength(contract_context, monkeypatch, prefix):
    ctx = contract_context
    reads = []

    def scoped(profile_id, *, days, end_date):
        reads.append(profile_id)
        return [{"workout_id": f"run-{profile_id}", "workout_date": end_date}]

    def forbidden(*args, **kwargs):
        pytest.fail("global workout read")

    monkeypatch.setattr(ctx.metrics_dal, "get_recent_running_workouts_for_profile", scoped, raising=False)
    monkeypatch.setattr(ctx.metrics_dal, "get_recent_running_workouts", forbidden)
    monkeypatch.setattr(ctx.metrics_dal, "get_recent_strength_workouts", forbidden)
    path = prefix + "/recent_workouts"
    for client, expected in ((ctx.alice_client, 10), (ctx.bob_client, 20)):
        response = client.get(path, params={"end_date": "2026-09-06"})
        assert response.status_code == 200
        assert response.json()["running"][0]["workout_id"] == f"run-{expected}"
        assert response.json()["strength"] == []
        assert response.json()["data_quality"]["strength_status"] == "unavailable"
    assert reads == [10, 20]
    errors = [ctx.alice_client.get(path, params={"profile": slug}) for slug in ("bob-profile", "missing")]
    assert _error_contract(errors[0]) == _error_contract(errors[1]) == (404, "profile_not_found", "Profile not found.")
    assert reads == [10, 20]
    for client, headers in ((ctx.owner_client, {}), (ctx.machine_client, {"X-API-Key": "profile-contract-key"})):
        assert client.get(path, params={"profile": "bob-profile"}, headers=headers).status_code == 200
    ctx.metrics_service._profile_service.repository.assignments.clear()
    assert ctx.alice_client.get(path).status_code == 404
    assert ctx.machine_client.get(path).status_code == 401


@pytest.mark.parametrize("path", [
    "/user_notes", "/logs", "/metrics", "/status", "/console/logs", "/console/alerts",
    "/console/history.json", "/console/status",
])
def test_global_reports_deny_assignment_scoped_operator(contract_context, path):
    response = contract_context.alice_client.get(path)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "global_read_required"


@pytest.mark.parametrize("path", [
    "/run_pete_plan_async?weeks=4&start_date=2026-09-07",
    "/api/v1/run_pete_plan_async?weeks=4&start_date=2026-09-07",
    "/sync", "/console/operations/generate-plan", "/console/operations/lets-begin",
    "/console/operations/run-sync", "/console/operations/run-withings-sync",
    "/console/operations/ingest-apple", "/console/operations/replace-wger-week",
    "/console/operations/run-sunday-review", "/console/operations/preview-message",
    "/console/operations/resend-message", "/console/operations/morning-report-preview",
    "/console/operations/morning-report-send",
])
def test_unassigned_commands_deny_operator_before_creating_work(contract_context, monkeypatch, path):
    def forbidden(*args, **kwargs):
        pytest.fail("denied command must not create a job")
    from types import SimpleNamespace
    jobs = SimpleNamespace(enqueue_subprocess=forbidden, enqueue_callback=forbidden, run_callback=forbidden)
    monkeypatch.setattr(dependencies, "get_job_service", lambda: jobs)
    monkeypatch.setattr(plan, "get_job_service", lambda: jobs)
    client = contract_context.alice_client
    from pete_e.api_routes.web import COMMAND_CONFIRMATIONS
    operation = {"generate-plan":"plan", "lets-begin":"lets_begin", "run-sync":"sync", "run-withings-sync":"withings_sync", "ingest-apple":"apple_ingest", "replace-wger-week":"wger_week_replace", "run-sunday-review":"sunday_review", "resend-message":"message_resend", "morning-report-send":"morning_report_send"}.get(path.rsplit("/",1)[-1])
    payload = {"confirmation": COMMAND_CONFIRMATIONS.get(operation, ""), "start_date":"2026-09-07", "start_date_confirmation":"2026-09-07", "week_start":"2026-09-07", "message_type":"summary", "profile":"unassigned"}
    response = client.post(path, headers=_csrf_headers(client), json=payload)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "profile_not_found"


def test_plan_command_owner_and_machine_enqueue_selected_target(contract_context, monkeypatch):
    from types import SimpleNamespace
    calls = []
    jobs = SimpleNamespace(enqueue_subprocess=lambda **kw: calls.append(kw))
    monkeypatch.setattr(plan, "get_job_service", lambda: jobs)
    monkeypatch.setattr(dependencies, "get_job_service", lambda: jobs)
    monkeypatch.setattr(plan, "enforce_command_rate_limit", lambda *a: None)
    for client, headers in (
        (contract_context.owner_client, {}),
        (contract_context.machine_client, {"X-API-Key": "profile-contract-key"}),
    ):
        if not headers:
            headers = _csrf_headers(client)
        response = client.post("/api/v1/run_pete_plan_async?weeks=4&start_date=2026-09-07", headers=headers)
        assert response.status_code == 200
        assert response.json()["status"] == "queued"
    assert len(calls) == 2
    assert all(call["command"][-5:] == ["plan", "--weeks", "4", "--start-date", "2026-09-07"] for call in calls)


@pytest.mark.parametrize("method", ["overview_for_profile", "daily_summary_for_profile", "health_history_for_profile", "coach_state"])
def test_public_profile_reports_never_join_global_strength(contract_context, monkeypatch, method):
    ctx = contract_context
    def forbidden(*args, **kwargs):
        pytest.fail("public profile report must not load global strength")
    for name in ("get_global_strength_history", "get_global_strength_metrics_overview", "get_recent_strength_workouts"):
        monkeypatch.setattr(ctx.metrics_dal, name, forbidden, raising=False)
    principal = AuthenticatedPrincipal.for_user(ctx.alice)
    args = (date(2026, 8, 1), date(2026, 9, 6)) if method == "health_history_for_profile" else ("2026-09-06",)
    getattr(ctx.metrics_service, method)(*args, principal=principal)


def test_browser_cannot_inject_health_reader_into_coach_state(contract_context):
    ctx = contract_context
    from pete_e.application.profile_health import ProfileHealthReader
    principal = AuthenticatedPrincipal.for_user(ctx.alice)
    profile = ctx.metrics_service._profile_service.resolve_profile(principal=principal)
    reader = ProfileHealthReader(ctx.metrics_dal, profile, target_date=date(2026, 9, 6))
    with pytest.raises(NotFoundError):
        ctx.metrics_service.coach_state("2026-09-06", principal=principal, health_reader=reader)
