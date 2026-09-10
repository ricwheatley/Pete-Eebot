"""Explicit local reporting authority; no provider mutation or default selection."""

from pete_e.infrastructure.postgres_dal import get_pool
from pete_e.infrastructure.strength_completion_repository import (
    StrengthCompletionRepository,
)


class StrengthCompletionService:
    def __init__(self, repository=None):
        self.repository = (
            repository
            if repository is not None
            else StrengthCompletionRepository(get_pool())
        )

    @staticmethod
    def _authorize(principal):
        if principal is None or not principal.can_manage_profiles:
            raise PermissionError(
                "Completion reporting requires profile management authority"
            )

    def review(self, *, principal, **kwargs):
        self._authorize(principal)
        return self.repository.review(**kwargs)

    def record(self, request, *, principal):
        self._authorize(principal)
        return self.repository.record(request, actor=principal.actor_id)

    def reassess(self, profile_id, *, principal):
        self._authorize(principal)
        return self.repository.difficulty(profile_id, reassess=True)
