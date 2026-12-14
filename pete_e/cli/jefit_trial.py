"""Standalone Ubuntu operator console. No Pete settings, service or job dispatch."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from getpass import getpass, GetPassWarning
import logging
import os
from pathlib import Path
import re
import resource
import secrets
import stat
import signal
import subprocess
import sys
import time
from uuid import uuid4
import warnings
from zoneinfo import ZoneInfo

import psycopg
from psycopg_pool import ConnectionPool

from pete_e.application.profile_commands import local_principal
from pete_e.domain.provider_connection import ProviderConnection
from pete_e.infrastructure.connection_repository import PostgresConnectionRepository
from pete_e.infrastructure.jefit_operator import OperatorSession
from pete_e.infrastructure.jefit_trial import TrialApproval, TrialCommand, TrialGrant
from pete_e.infrastructure.schema_migrations import inspect_database, upgrade_database

ZONE = "Europe/London"
NAME = "pete-j06l"
DB = "pete_j06l"
ROOT = Path.home() / ".pete-j06l"


def _private(path, directory=False):
    info = path.lstat()
    if (
        info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)
    ):
        raise PermissionError
    if not directory:
        return path.read_text(encoding="ascii")


def _docker(*args, password=None):
    env = {"PATH": os.environ["PATH"], "HOME": str(Path.home())}
    if password:
        env["POSTGRES_PASSWORD"] = password
    return subprocess.run(
        ["docker", "--host=unix:///var/run/docker.sock", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    ).stdout.strip()


def _database():
    _private(ROOT, True)
    container = _private(ROOT / "container")
    password = _private(ROOT / "db-key")
    if not re.fullmatch("[0-9a-f]{64}", container) or not re.fullmatch(
        "[0-9a-f]{64}", password
    ):
        raise ValueError
    if _docker("inspect", "--format", "{{.Id}}", NAME) != container:
        raise ValueError
    port = _docker("port", container, "5432/tcp")
    if not re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", port):
        raise ValueError
    return psycopg.conninfo.make_conninfo(
        host="127.0.0.1",
        port=port.split(":")[1],
        dbname=DB,
        user=DB,
        password=password,
        connect_timeout=3,
        sslmode="disable",
        options="-c statement_timeout=5000 -c lock_timeout=3000",
    )


def _prepare():
    # Exclusive creation is deliberate. Never reset a trial or attach to a
    # pre-existing database. No user-supplied DSN or Pete configuration.
    ROOT.mkdir(mode=0o700)
    password = secrets.token_hex(32)
    (ROOT / "db-key").write_text(password)
    container = _docker(
        "run",
        "-d",
        "--name",
        NAME,
        "-p",
        "127.0.0.1::5432",
        "-e",
        "POSTGRES_PASSWORD",
        "-e",
        f"POSTGRES_USER={DB}",
        "-e",
        f"POSTGRES_DB={DB}",
        "postgres:15",
        "-c",
        "log_statement=none",
        "-c",
        "log_min_error_statement=panic",
        "-c",
        "log_parameter_max_length_on_error=0",
        password=password,
    )
    (ROOT / "container").write_text(container)
    dsn = _database()
    for _ in range(60):
        try:
            with psycopg.connect(dsn) as conn:
                if conn.execute(
                    "SELECT current_database(),current_user"
                ).fetchone() != (DB, DB):
                    raise ValueError
            break
        except psycopg.OperationalError:
            time.sleep(1)
    else:
        raise TimeoutError
    if not upgrade_database(dsn).compatible:
        raise ValueError
    (ROOT / "ready").touch(exist_ok=False)


def _controls(value):
    # One entry per saved workout, including deliberately shortened saves.
    result = Counter()
    for part in value.split():
        if not re.fullmatch("[1-9][0-9]{0,3}/[1-9][0-9]{0,4}", part):
            raise ValueError
        logs, sets = map(int, part.split("/"))
        if logs > sets:
            raise ValueError
        result[logs, sets] += 1
    if not result:
        raise ValueError
    return result


def _revoked():
    try:
        (ROOT / "revoked").lstat()
    except FileNotFoundError:
        return False
    return True


def _run(pool):
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise PermissionError
    if _revoked() or (ROOT / "consumed").exists():
        raise PermissionError
    with pool.connection() as conn:
        if conn.execute(
            "SELECT 1 FROM provider_connections UNION ALL SELECT 1 FROM profile_command_targets LIMIT 1"
        ).fetchone():
            raise PermissionError
        (profile,) = conn.execute(
            "SELECT id FROM user_profiles WHERE slug='default' AND timezone=%s AND is_active",
            (ZONE,),
        ).fetchone()
    first = date.fromisoformat(input("Agreed first London date (YYYY-MM-DD): "))
    last = first + timedelta(days=1)
    if last >= datetime.now(ZoneInfo(ZONE)).date():
        raise ValueError
    print(
        f"Europe/London: {first} and {last}. Each day once, then their union. No retries."
    )
    account = getpass("Independently confirmed numeric JEFIT owner ID (hidden): ")
    if not re.fullmatch("[1-9][0-9]{0,18}", account):
        raise ValueError
    print(
        "From existing records, enter exercises/sets per saved workout, separated by spaces."
    )
    controls = tuple(
        _controls(getpass(f"{day} controls (hidden): ")) for day in (first, last)
    )
    print("Confirm these agreed dates, current Elite, exact read-only PAT issuance,")
    print("exclusive account access and verified allowance of at least three reads")
    print("this minute. Stop other clients. Keep the restricted trial ledger private.")
    pat = getpass("Read-only PAT (hidden, memory only): ")
    if not re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", pat):
        raise ValueError
    if (
        input("Confirm the supplied PAT is read-only and type APPROVE THREE GETS: ")
        != "APPROVE THREE GETS"
    ):
        raise PermissionError
    principal = local_principal(f"j06l-{os.geteuid()}")
    grant = TrialGrant(
        uuid4(),
        uuid4(),
        profile,
        ZONE,
        first,
        datetime.now(timezone.utc) + timedelta(seconds=60),
        3,
        uuid4(),
    )
    grant.parameters()
    approval = TrialApproval(
        grant,
        principal.actor_id,
        account,
        operator_authorized=True,
        elite=True,
        trial_only=True,
        revoked=False,
    )
    session = OperatorSession(pool, approval, pat, controls, _revoked)
    del pat
    previous = signal.signal(signal.SIGALRM, signal.SIG_DFL)
    try:
        # The dedicated process has no other duties. A hard deadline also
        # terminates a blocked resolver. Open reservations stay charged.
        signal.setitimer(signal.ITIMER_REAL, 60)
        if _revoked():
            raise PermissionError
        (ROOT / "consumed").touch(exist_ok=False)
        registry = PostgresConnectionRepository(pool)
        registry.register(
            ProviderConnection(
                grant.connection_id, profile, "jefit", account, ZONE, connected=False
            )
        )
        return TrialCommand(
            registry,
            session,
            verify=session.verify,
            attest=session.attest,
            compare=session.compare,
            transport=session.send,
        ).run(principal, grant)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("prepare", "status", "run", "revoke", "stop")
    )
    action = parser.parse_args().action
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    warnings.simplefilter("error", GetPassWarning)
    logging.disable(logging.CRITICAL)
    try:
        if action == "prepare":
            _prepare()
            print("Isolated trial database ready. No JEFIT request made.")
            return 0
        _private(ROOT, True)
        if action in {"revoke", "stop"}:
            (ROOT / "revoked").touch()
            if action == "stop":
                _database()
                _docker("stop", _private(ROOT / "container"))
            print("Further admission closed. Preserve the ledger.")
            return 0
        _private(ROOT / "ready")
        dsn = _database()
        if not inspect_database(dsn).compatible:
            raise ValueError
        with ConnectionPool(dsn, min_size=1, max_size=5, timeout=5) as pool:
            if action == "status":
                with pool.connection() as conn:
                    row = conn.execute(
                        "SELECT outcome FROM jefit_trial_receipts"
                    ).fetchone()
                    reserved, unresolved = conn.execute(
                        """SELECT count(*),count(*) FILTER (WHERE r.target_id IS NULL)
                           FROM jefit_trial_attempts a LEFT JOIN jefit_trial_results r
                           USING(target_id,ordinal)"""
                    ).fetchone()
                print("Outcome:", row[0] if row else "no receipt")
                print("Reservations:", reserved, "Unresolved:", unresolved)
                print(
                    "Admission:",
                    "closed"
                    if reserved or row or _revoked() or (ROOT / "consumed").exists()
                    else "unused",
                )
                return 0
            if not all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr)):
                raise PermissionError
            result = _run(pool)
            print("Trial outcome:", result)
            return 0 if result == "agreed" else 1
    except (Exception, KeyboardInterrupt):
        print(
            "Stopped. Check trial status privately. Do not reset or retry an uncertain send.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
