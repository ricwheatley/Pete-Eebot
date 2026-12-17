"""Owner console projection. Each channel can independently be unavailable."""

from datetime import datetime, timezone

from pete_e.application.exceptions import ForbiddenError
from pete_e.application.profile_service import require_global_read
from pete_e.infrastructure import backup_report, release_evidence, release_reads
from pete_e.infrastructure.db_conn import get_database_url
from pete_e.infrastructure.schema_migrations import inspect_database, load_manifest

JOB_LABELS = {
    "deploy": "Deployment",
    "sync": "Startup sync",
    "daily": "Weekday daily",
    "sunday_review": "Sunday review",
    "message_resend": "Weekly plan",
}


def _available(read):
    try:
        return read()
    except Exception:
        # Never surface raw exceptions, connection strings or tracebacks.
        return None


def _schema():
    result = inspect_database(get_database_url(), timeout=2)
    known = {item.revision for item in load_manifest()}
    return dict(
        compatible=result.compatible,
        current=result.current_revision
        if result.current_revision in known
        else "Unrecognised or absent",
        required=result.head_revision,
        pending=len(result.pending_revisions),
    )


def overview(principal, pool_factory):
    if not principal.is_owner:
        raise ForbiddenError("Owner session required")
    require_global_read(principal)
    now = datetime.now(timezone.utc)
    build = release_evidence.RUNNING_BUILD
    return dict(
        generated=now,
        sha=build.sha if build else None,
        schedule=release_evidence.read_schedule(build, now),
        schema=_available(_schema),
        storage=_available(backup_report.storage),
        upload=_available(backup_report.upload_status),
        database=_available(lambda: release_reads.summary(pool_factory())),
        job_labels=JOB_LABELS,
    )
