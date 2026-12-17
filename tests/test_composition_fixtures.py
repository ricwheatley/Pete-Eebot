from __future__ import annotations


from pete_e.application.orchestrator import Orchestrator
from tests.di_utils import _NoopDailySyncService
from pete_e.infrastructure.postgres_dal import PostgresDal

from tests.di_utils import build_contract_container


class _DalStub:
    def get_active_plan(self):
        return None


def test_contract_fixture_only_needs_daily_dependencies():
    container = build_contract_container(dal=_DalStub())

    orchestrator = Orchestrator(container=container, daily_sync_service=_NoopDailySyncService())

    assert not hasattr(orchestrator, "validation_service")
    assert isinstance(container.resolve(PostgresDal), _DalStub)
