"""Fresh command service graph with deferred source construction."""


class DeferredService:
    """Construct an unused provider only when this operation actually needs it."""

    def __init__(self, factory):
        self.factory = factory
        self.instance = None

    def __getattr__(self, name):
        if self.instance is None:
            self.instance = self.factory()
        return getattr(self.instance, name)


def command_container():
    from pete_e.domain.workout_switch import fenced
    from pete_e.infrastructure.di_container import build_container
    from pete_e.domain.daily_sync import DailySyncService, AppleHealthIngestor
    from pete_e.domain.wger_workouts import WgerWorkoutIngestor
    from pete_e.infrastructure.postgres_dal import PostgresDal
    from pete_e.infrastructure.withings_client import WithingsClient
    from pete_e.infrastructure.wger_client import WgerClient
    from pete_e.application.composition import (
        provide_wger_client,
        provide_profile_service,
    )

    container = build_container()
    container.register(
        WgerClient, factory=lambda c: DeferredService(provide_wger_client)
    )
    container.register(
        DailySyncService,
        factory=lambda c: DailySyncService(
            repository=c.resolve(PostgresDal),
            withings_source=DeferredService(lambda: c.resolve(WithingsClient)),
            apple_ingestor=DeferredService(lambda: c.resolve(AppleHealthIngestor)),
            wger_ingestor=None if fenced() else DeferredService(lambda: c.resolve(WgerWorkoutIngestor)),
            profile_service=provide_profile_service(dal=c.resolve(PostgresDal)),
        ),
    )
    return container
