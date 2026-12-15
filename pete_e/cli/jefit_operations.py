"""Private, interactive, single-action owner console. No background entry."""

from datetime import date, datetime
from getpass import getpass, GetPassWarning
import json
import logging
import os
import sys
from uuid import UUID, uuid4
import warnings

from pete_e.application.user_service import UserService
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.domain.jefit_review import SaveReview, private_summary
from pete_e.infrastructure.jefit_operations import JefitOperations, ReadDecision
from pete_e.infrastructure.jefit_readiness import require


def confirm(text):
    require(input(f"Type {text} to confirm: ") == text)


def expiry():
    value = datetime.fromisoformat(input("Expiry (ISO timestamp with offset): "))
    require(value.utcoffset() is not None)
    return value


def owner(users):
    user = users.authenticate_user(getpass("Pete login: "), getpass("Pete password: "))
    require(user and user.has_role("owner"))
    if users.user_requires_mfa(user):
        require(users.verify_mfa_code(user, getpass("Second factor: ")))
    return AuthenticatedPrincipal.for_user(user)


def review(api, principal, capture, *, approve):
    source, window, row, trees = api.inspect_capture(principal, capture)
    digest, coverage, issues, observed = row
    print(
        "Profile",
        source.profile_id,
        "connection",
        source.id,
        "calendar",
        window.timezone,
        window.start,
        window.cutoff,
    )
    print("Observed", observed, coverage, issues, "digest", digest)
    for facts, omissions in trees:
        print(private_summary(facts, omissions, window.timezone))
        if approve:
            print(json.dumps(facts, ensure_ascii=True), omissions)
    if not approve:
        return
    require(coverage == "partial" and trees)
    require(getpass("Digest of the privately reviewed capture: ") == digest)
    pairs = frozenset(
        tuple(map(int, s.split("/")))
        for s in getpass(
            "All explicitly saved session id/local_id pairs, space separated: "
        ).split()
    )
    confirm("ACCOUNT AND READ ONLY SCOPE VERIFIED")
    confirm("CURRENT SAVED TREES VERIFIED")
    confirm("FRESH COMPLETE WINDOW VERIFIED")
    confirm("INDIVIDUAL POUNDS VERIFIED")
    until = expiry()
    confirm("APPROVE PERFORMED WORK")
    decision = SaveReview(
        window,
        source.id,
        source.account_id,
        capture,
        pairs,
        operator_approved=True,
        identity_and_scope_verified=True,
        current_trees_verified=True,
        fresh_complete_window_verified=True,
        individual_pounds_verified=True,
    )
    api.approve(principal, decision, digest=digest, expires_at=until)
    print("Review recorded.")


def run(action, api, principal):
    if action in {"inspect", "approve", "withdraw"}:
        capture = UUID(input("Capture UUID: "))
        if action == "withdraw":
            confirm("WITHDRAW REVIEW")
            api.revoke(principal, capture)
            print("Review withdrawn.")
            return
        return review(api, principal, capture, approve=action == "approve")

    profile = int(input("Persisted profile ID: "))
    require(profile > 0)
    if action == "stage":
        zone = input("Source IANA zone: ")
        version = UUID(input("Independent proof version: "))
        account = getpass("Numeric account ID: ")
        source = api.stage(
            principal,
            profile_id=profile,
            account=account,
            zone=zone,
            version=version,
            pat=getpass("Read-only PAT: "),
        )
        print("Staged disconnected source", source.id)
        return
    connection = UUID(input("Connection UUID: "))
    if action in {"activate-daily", "import-routine"}:
        grant = UUID(input("Daily grant UUID: "))
        if action == "activate-daily":
            first = date.fromisoformat(
                input("First JEFIT date in the source timezone: ")
            )
            confirm("ENABLE ONGOING JEFIT SESSIONS ROUTINE AND HISTORY")
            api.activate_daily(principal, profile, connection, grant, first)
        else:
            from pete_e.infrastructure.jefit_connection import _unique_fields

            with open(input("Current-routine JSON path: "), "rb") as handle:
                payload = handle.read(1048577)
            require(len(payload) <= 1048576)
            body = json.loads(payload, object_pairs_hook=_unique_fields)
            confirm("IMPORT CURRENT JEFIT ROUTINE")
            api.import_routine(principal, profile, connection, grant, body)
        return
    if action == "status":
        total, unresolved, missing, backoff = api.status(principal, profile, connection)
        print(
            "Account reservations",
            total,
            "unresolved",
            unresolved,
            "missing imports",
            missing,
            "backoff",
            backoff,
        )
        return
    if action == "stop":
        confirm("STOP READS")
        api.stop(principal, profile, connection)
        print("Disconnected. Revoke the PAT and proof separately.")
        return
    zone = input("Source IANA zone: ")
    first = last = None
    if action != "authorize-daily":
        first = date.fromisoformat(input("First authorized day (YYYY-MM-DD): "))
        last = date.fromisoformat(input("Last authorized day inclusive (YYYY-MM-DD): "))
    rate = int(input("Shared rolling minute limit: "))
    if action in {"authorize-reads", "authorize-daily"}:
        version = UUID(input("Staged version: "))
        cap = (
            None
            if action == "authorize-daily"
            else int(input("Total requests for this grant: "))
        )
        fresh = int(input("Maximum observation age in seconds: "))
        overlap = None
        if action == "authorize-daily":
            overlap = int(input("Rolling closed days per daily read (1-366): "))
            confirm("SAVED ACTIVITY AND INDIVIDUAL POUNDS")
        decision = ReadDecision(
            profile,
            connection,
            version,
            zone,
            first,
            last,
            cap,
            rate,
            fresh,
            expiry(),
            overlap,
        )
        print(decision)
        confirm("EXTERNAL READERS COORDINATED")
        confirm(
            "AUTHORIZE DAILY READS"
            if overlap is not None
            else "AUTHORIZE PRODUCTION READS ONLY"
        )
        print("Read grant", api.authorize_reads(principal, decision))
        return
    require(action == "capture")
    grant = UUID(input("Read grant UUID: "))
    identifier = input("Original request UUID for replay, blank for new: ")
    key = UUID(identifier) if identifier else uuid4()
    print("Request", key, "profile", profile, "zone", zone, first, last, flush=True)
    confirm("ONE READ")
    result = api.capture(
        principal,
        profile_id=profile,
        connection_id=connection,
        zone=zone,
        grant_id=grant,
        request_id=key,
        start=first,
        end=last,
        per_minute=rate,
    )
    print("Capture", result.revision, result.coverage, result.omissions)


def main():
    actions = (
        "stage",
        "authorize-reads",
        "activate-daily",
        "import-routine",
        "authorize-daily",
        "capture",
        "inspect",
        "approve",
        "withdraw",
        "stop",
        "status",
    )
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit("Choose one action from " + ", ".join(actions))
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    require(
        os.geteuid() != 0
        and all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr))
    )
    warnings.simplefilter("error", GetPassWarning)
    logging.disable(logging.CRITICAL)
    from pete_e.infrastructure.postgres_dal import get_pool, get_database_url
    from pete_e.infrastructure.schema_migrations import inspect_database
    from pete_e.infrastructure.user_repository import PostgresUserRepository

    require(inspect_database(get_database_url()).compatible)
    pool = get_pool()
    principal = owner(UserService(PostgresUserRepository(pool)))
    run(sys.argv[1], JefitOperations(pool), principal)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        sys.exit(
            "Stopped. Check the restricted ledger privately. Never repeat an uncertain send."
        )
