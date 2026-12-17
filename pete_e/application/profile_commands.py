"""Common CLI, HTTP, scheduler and Telegram command boundary."""

from contextlib import contextmanager
from uuid import uuid4

from pete_e.application.retired_programming import retired
from pete_e.domain.auth import (
    AuthenticatedPrincipal,
    GLOBAL_COMMAND_SCOPE,
    PROFILE_READ_ALL_SCOPE,
)
from pete_e.domain.command_target import current_target
from pete_e.infrastructure.command_target_repository import CommandTargetRepository


PROFILE_OPERATIONS = frozenset(
    {
        "sync",
        "jefit_sync",
        "withings_sync",
        "apple_ingest",
        "message_preview",
        "message_resend",
        "morning_report_preview",
        "morning_report_send",
        "refresh-withings",
        "daily",
        "message",
        "morning-report",
        "withings-sync",
        "ingest-apple",
    }
)


def local_principal(name="profile-cli", *, scheme="cli"):
    return AuthenticatedPrincipal.for_machine(
        name, auth_scheme=scheme, scopes=(GLOBAL_COMMAND_SCOPE, PROFILE_READ_ALL_SCOPE)
    )


def prepare_command(
    *,
    principal,
    operation,
    parameters,
    profile_id=None,
    profile_slug=None,
    request_key=None,
    repository=None,
):
    # Recognise legacy callers only so the repository can check the original
    # profile authority before denying admission. Never persist these requests.
    if operation not in PROFILE_OPERATIONS and not retired(operation):
        raise ValueError("Unsupported profile operation")
    from pete_e.application.exceptions import BadRequestError
    from uuid import UUID

    try:
        if request_key is not None:
            UUID(str(request_key))
    except (ValueError, TypeError, AttributeError) as exc:
        raise BadRequestError(
            "request_key/Idempotency-Key must be a UUID",
            code="invalid_command_identity",
        ) from exc
    return (repository or CommandTargetRepository()).prepare(
        principal=principal,
        operation=operation,
        parameters=parameters,
        profile_id=profile_id,
        profile_slug=profile_slug,
        target_id=request_key,
    )


def run_target(target, *, callback=None, job_service=None):
    from pete_e.application.jobs import ApplicationJobService
    from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository

    from pete_e.config import settings

    service = job_service or ApplicationJobService(
        PostgresApplicationJobRepository(),
        lease_seconds=settings.PETEEEBOT_JOB_LEASE_SECONDS,
        heartbeat_interval_seconds=settings.PETEEEBOT_JOB_HEARTBEAT_SECONDS,
        recovery_interval_seconds=settings.PETEEEBOT_JOB_RECOVERY_SECONDS,
    )
    try:
        target = CommandTargetRepository(service.repository.pool).authorize_execution(
            target.id
        )
        if target.operation == "jefit_trial_read":
            raise ValueError("Trial receipts require the isolated trial command")
        if target.operation == "jefit_capture":
            raise ValueError("JEFIT reads require their dedicated command")
        # Success is a durable terminal receipt. Failed/abandoned attempts retain the target.
        with service.repository.pool.connection() as conn:
            prior = conn.execute(
                "SELECT id FROM application_jobs WHERE command_target_id=%s AND status='succeeded' ORDER BY created_at LIMIT 1",
                (target.id,),
            ).fetchone()
        if prior:
            return service.repository.get(prior[0])
        if callback is None and "cli_arguments" in target.parameters:
            raise ValueError("Stored CLI commands require the CLI retry adapter")
        from pete_e.application.profile_command_dispatch import execute_saved

        return service.run_callback(
            job_id=f"{target.operation}-{uuid4().hex}",
            operation=target.operation,
            callback=callback or (lambda: execute_saved(target)),
            requester=None,
            request_id=target.id,
            correlation_id=target.id,
            request_summary={**target.parameters, "profile_id": target.profile_id},
            auth_scheme=target.actor["auth_scheme"],
            command_target=target,
            timeout_seconds=None,
        )
    finally:
        if job_service is None:
            service.close(wait=True)


@contextmanager
def inherited_target_scope():
    """The child owns a live authority/resource barrier independently of its parent."""
    import os
    from pete_e.application.exceptions import ConflictError

    target_id = os.environ.get("PETEEEBOT_COMMAND_TARGET_ID")
    if current_target() is not None or not target_id:
        yield
        return
    repository = CommandTargetRepository()
    with repository.execution(target_id):
        repository.require_live_claim(
            target_id,
            os.environ.get("PETEEEBOT_COMMAND_JOB_ID"),
            os.environ.get("PETEEEBOT_COMMAND_JOB_TOKEN"),
        )
        with repository.pool.connection() as conn:
            complete = conn.execute(
                "SELECT id FROM application_jobs WHERE command_target_id=%s AND status='succeeded' LIMIT 1",
                (target_id,),
            ).fetchone()
        if complete:
            raise ConflictError("Command already completed", code="command_completed")
        yield
