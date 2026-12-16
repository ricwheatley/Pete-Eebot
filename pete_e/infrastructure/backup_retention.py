"""Owner-approved rotation of Pete's timestamped Dropbox files only."""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

from pete_e.infrastructure.backup_destination import (
    Rejected,
    Verified as client,
    destination,
    failure,
    fingerprint,
    folder,
    private,
    locked as locked,
)
from dropbox.exceptions import DropboxException
from dropbox.files import FileMetadata, FolderMetadata

from pete_e.infrastructure.backup_report import backup_root
from pete_e.infrastructure.retention_authority import State

DEFAULT = {"deployments": 5, "days": 7, "weeks": 4, "months": 3}
LIMITS = {"deployments": 50, "days": 90, "weeks": 52, "months": 24}
STAMP = "%Y%m%dT%H%M%SZ"
NAME = re.compile(r"(postgres|env|withings_tokens|secret)_([0-9]{8}T[0-9]{6}Z)\.enc")
CONFIRM = {
    "approve": "PRUNE AND ENABLE",
    "pause": "PAUSE PRUNING",
    "backup": "BACK UP NOW",
}


def now():
    return datetime.now(timezone.utc)


def read_state():
    try:
        identity = destination()
    except Rejected:
        identity = None
    try:
        state = State(identity)
        current = state.load()
    except (Rejected, OSError, TypeError, ValueError):
        # Preserve the original for recovery. Never follow links or replace it.
        return dict(
            version=3,
            destination=None,
            policy=DEFAULT.copy(),
            enabled=False,
            managed={},
            events=[],
            reconciliation=True,
            unreadable=True,
        )
    if (
        current
        and identity
        and state.get("version") == 3
        and state.get("destination") == identity
    ):
        try:
            _, policy = validate({**state["policy"], "action": "preview"})
            if (
                policy == state["policy"]
                and isinstance(state["managed"], dict)
                and type(state["enabled"]) is bool
                and isinstance(state["events"], list)
                and (
                    not state["enabled"]
                    or (
                        state.get("approved_by")
                        and state.get("root") == identity["folder"]
                    )
                )
            ):
                return state
        except (TypeError, KeyError, Rejected):
            pass
    # Never adopt legacy fingerprints, observations, tokens or approval.
    policy = DEFAULT.copy()
    if not state.get("destination") or state.get("destination") == identity:
        try:
            plan = (state.get("preview") or {}).get("plan", {})
            proposal = plan.get("policy", state.get("policy"))
            _, policy = validate({**proposal, "action": "preview"})
        except (KeyError, TypeError, AttributeError, Rejected):
            pass
    prior = bool(state.source or state.head)
    state.clear()
    state.update(
        version=3,
        destination=identity,
        policy=policy,
        enabled=False,
        managed={},
        events=[],
        reconciliation=prior,
    )
    return state


def save(state):
    if (
        not isinstance(state, State)
        or not state["destination"]
        or state["destination"] != destination()
    ):
        raise Rejected("Dropbox destination or retention authority changed.")
    state.commit()


def content_hash(path):
    """Dropbox hashes the sequence of SHA-256 digests of 4 MiB blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(4 * 1024 * 1024):
            digest.update(hashlib.sha256(block).digest())
    return digest.hexdigest()


def inventory(dbx):
    root = folder()
    base = dbx.files_get_metadata(root)
    if (
        not isinstance(base, FolderMetadata)
        or not private(base)
        or base.id != dbx.identity["folder"]
    ):
        raise Rejected("A private Dropbox backup folder is required.")
    groups = defaultdict(list)
    parents = {}
    ignored = set()
    size = 0
    count = 0
    page = dbx.files_list_folder(
        root,
        recursive=True,
        include_mounted_folders=False,
        include_has_explicit_shared_members=True,
    )
    while True:
        for entry in page.entries:
            count += 1
            if count > 30000:
                raise Rejected("Too many entries for safe rotation. No files removed.")
            # A recursive listing can include the requested directory itself.
            # Only its verified private folder ID can be skipped.
            display = entry.path_display
            path = entry.path_lower or (display or "").lower()
            if display and display.lower() != path:
                raise Rejected("Dropbox path mismatch. No files removed.")
            if isinstance(entry, FolderMetadata) and entry.id == base.id and base.id:
                if not private(entry) or (path and path != root.lower()):
                    raise Rejected("Dropbox backup folder changed. No files removed.")
                continue
            if not path:
                raise Rejected("Missing Dropbox entry path. No files removed.")
            prefix = root.lower() + "/"
            if not path.startswith(prefix):
                raise Rejected(
                    "Entry outside the Dropbox backup folder. No files removed."
                )
            parts = path[len(prefix) :].split("/")
            if (
                any(part in ("", ".", "..") for part in parts)
                or parts[-1] != entry.name.lower()
            ):
                raise Rejected("Invalid Dropbox entry path. No files removed.")
            # Dropbox's canonical paths lowercase the UTC T/Z. Use the real
            # filename for strict artifact matching and revision checks.
            parts[-1] = entry.name
            stamp = parts[0].upper()
            if isinstance(entry, FileMetadata):
                size += entry.size
            if stamp.lower() == "latest":
                continue
            if isinstance(entry, FolderMetadata) and len(parts) == 1 and private(entry):
                if not entry.id or stamp in parents:
                    raise Rejected("Ambiguous Dropbox backup folder.")
                parents[stamp] = entry.id
                continue
            match = NAME.fullmatch(parts[-1])
            if (
                len(parts) != 2
                or not match
                or match[2] != stamp
                or not isinstance(entry, FileMetadata)
                or not private(entry)
                or not entry.id
                or not entry.rev
                or not entry.content_hash
                or not entry.size
            ):
                ignored.add(stamp)
                continue
            try:
                instant = datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc)
            except ValueError:
                ignored.add(stamp)
                continue
            if instant > now():
                ignored.add(stamp)
                continue
            groups[stamp].append(
                dict(
                    name=parts[-1],
                    rev=entry.rev,
                    size=entry.size,
                    hash=entry.content_hash,
                    id=entry.id,
                )
            )
        if not page.has_more:
            break
        page = dbx.files_list_folder_continue(page.cursor)
    sets = {}
    for stamp, files in groups.items():
        kinds = {NAME.fullmatch(f["name"])[1] for f in files}
        if (
            stamp in ignored
            or stamp not in parents
            or not {"postgres", "env"} <= kinds
            or len(kinds) != len(files)
        ):
            ignored.add(stamp)
            continue
        for item in files:
            item["parent"] = parents[stamp]
        sets[stamp] = sorted(files, key=lambda f: f["name"])
    return base.id, sets, size, len(ignored)


def select(sets, policy, deployments, today):
    """Choose the newest complete set in each UTC calendar bucket."""
    keep = {}
    seen = set()
    remaining = policy["deployments"]
    for stamp in sorted(sets, reverse=True):
        date = datetime.strptime(stamp, STAMP).date()
        delta = (today - date).days
        buckets = {
            "days": delta,
            "weeks": (delta + 6 - today.weekday()) // 7,
            "months": (today.year - date.year) * 12 + today.month - date.month,
        }
        reasons = []
        if not keep:
            reasons.append("newest")
        if remaining and stamp in deployments:
            remaining -= 1
            reasons.append("deployment or legacy")
        for key, age in buckets.items():
            if 0 <= age < policy[key] and (key, age) not in seen:
                seen.add((key, age))
                reasons.append(
                    {"days": "daily", "weeks": "weekly", "months": "monthly"}[key]
                )
        if reasons:
            keep[stamp] = ", ".join(reasons)
    return keep


def quota(dbx):
    try:
        usage = dbx.users_get_space_usage()
        alloc = usage.allocation
        total = (
            alloc.get_individual().allocated
            if alloc.is_individual()
            else alloc.get_team().allocated
        )
        return {"used": usage.used, "total": total} if total else None
    except Exception as exc:
        raise failure(exc) from None


def review(dbx, state, policy, *, incoming=None):
    if state["destination"] != dbx.identity:
        raise Rejected("Dropbox retention destination mismatch.")
    root, sets, size, ignored = inventory(dbx)
    if incoming:
        if any(
            stamp not in sets or fingerprint(sets[stamp]) != expected
            for stamp, expected in state["managed"].items()
        ):
            raise Rejected("A managed backup changed. Review a fresh preview.")
        sets = {k: v for k, v in sets.items() if k == incoming or k in state["managed"]}
    deployments = {k for k in sets if state.get("kinds", {}).get(k) != "scheduled"}
    keep = select(sets, policy, deployments, now().date())
    candidates = sorted(sets.keys() - keep.keys())
    return dict(
        destination=dbx.identity,
        root=root,
        sets=sets,
        keep=keep,
        remove=candidates,
        policy=policy,
        size=size,
        ignored=ignored,
        quota=quota(dbx),
        reclaim=sum(f["size"] for stamp in candidates for f in sets[stamp]),
    )


def check_remote(dbx, stamp, item):
    path = f'{folder()}/{stamp}/{item["name"]}'
    parent = f"{folder()}/{stamp}"
    directory = dbx.files_get_metadata(parent, include_has_explicit_shared_members=True)
    if (
        not isinstance(directory, FolderMetadata)
        or directory.id != item["parent"]
        or directory.path_lower != parent.lower()
        or not private(directory)
    ):
        raise Rejected("Dropbox backup subfolder changed.")
    current = dbx.files_get_metadata(path, include_has_explicit_shared_members=True)
    if (
        not isinstance(current, FileMetadata)
        or (current.path_lower or (current.path_display or "").lower()) != path.lower()
        or current.size != item["size"]
        or current.id != item["id"]
        or current.rev != item["rev"]
        or current.content_hash != item["hash"]
        or not private(current)
    ):
        raise Rejected("Dropbox changed. Preview again before continuing.")
    return path


def verify_anchor(dbx, plan):
    """Verify a retained complete remote set even when quota prevents a new upload."""
    if not plan["keep"]:
        raise Rejected("No complete timestamped backup to protect. Cleanup blocked.")
    stamp = max(plan["keep"])
    staging = Path(os.getenv("CLOUD_STAGING_DIR") or backup_root() / "cloud-staging")
    key = os.getenv("BACKUP_ENCRYPTION_KEY_FILE")
    password = "file:" + key if key else "env:BACKUP_ENCRYPTION_PASSPHRASE"
    with tempfile.TemporaryDirectory(dir=backup_root()) as temp:
        for item in plan["sets"][stamp]:
            remote = check_remote(dbx, stamp, item)
            source = staging / item["name"]
            if source.is_symlink() or (
                source.exists() and content_hash(source) != item["hash"]
            ):
                raise Rejected("Local and Dropbox backup checksums differ.")
            if not source.is_file():
                source = Path(temp) / item["name"]
                dbx.files_download_to_file(
                    str(source), remote, rev=item["rev"], parent_id=item["parent"]
                )
                if content_hash(source) != item["hash"]:
                    raise Rejected("Retained backup checksum failed.")
            with tempfile.TemporaryFile(dir=temp) as clear:
                subprocess.run(
                    [
                        "openssl",
                        "enc",
                        "-d",
                        "-aes-256-cbc",
                        "-pbkdf2",
                        "-in",
                        str(source),
                        "-pass",
                        password,
                    ],
                    stdout=clear,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=120,
                )
                if clear.tell() == 0:
                    raise Rejected("Empty retained backup.")
                if item["name"].startswith("postgres_"):
                    clear.seek(0)
                    subprocess.run(
                        ["pg_restore", "--list"],
                        stdin=clear,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=True,
                        timeout=120,
                    )
    return stamp


def prune(dbx, plan, state, *, expires=None):
    if plan["destination"] != dbx.identity or state["destination"] != dbx.identity:
        raise Rejected("Dropbox pruning destination mismatch.")

    state.consume_cleanup()

    def check_authority():
        state.check_current()
        if expires is not None and time.time() >= expires:
            raise Rejected("Preview expired during cleanup. Review again.")

    check_authority()
    anchor = max(plan["keep"])
    # Catch changes anywhere in the batch before issuing the first delete.
    for stamp in [anchor, *plan["remove"]]:
        for item in plan["sets"][stamp]:
            check_remote(dbx, stamp, item)
    removed = 0
    for stamp in plan["remove"]:
        files = plan["sets"][stamp]
        if stamp in plan["keep"] or state["managed"].get(stamp) != fingerprint(files):
            continue
        for item in files:
            for retained in plan["sets"][anchor]:
                check_remote(dbx, anchor, retained)
            path = check_remote(dbx, stamp, item)
            dbx.files_delete_v2(
                path,
                parent_rev=item["rev"],
                parent_id=item["parent"],
                authority=check_authority,
            )
            removed += 1
        state["managed"].pop(stamp)
        state.get("kinds", {}).pop(stamp, None)
    return removed


def event(state, message):
    state["events"] = [
        now().strftime("%Y-%m-%d %H:%M UTC · ") + message,
        *state["events"],
    ][:12]
    save(state)
    return message


def run(action, user, data):
    if action == "backup":
        result = subprocess.run(
            [
                str(
                    Path(os.environ.get("APP_ROOT") or "/opt/myapp/current")
                    / "scripts/backup_db.sh"
                )
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=1200,
        )
        if result.returncode == 23:
            raise Rejected(
                "Dropbox upload verified. Retention incomplete. Review Maintenance."
            )
        if result.returncode:
            raise Rejected("Backup failed. Check Backup and storage.")
        return "Backup completed. Check Dropbox upload status."
    with locked():
        state = read_state()
        if action == "pause":
            state.update(enabled=False, preview=None)
            return event(state, "Automatic pruning paused.")
        dbx = client()
        if action == "preview":
            plan = review(dbx, state, data)
            state["preview"] = dict(
                plan=plan,
                owner=user,
                token=secrets.token_hex(20),
                expires=time.time() + 1800,
            )
            save(state)
            return (
                f'Preview ready. {len(plan["remove"])} sets proposed. Nothing deleted.'
            )
        pending = state.get("preview")
        if (
            action != "approve"
            or not pending
            or pending["owner"] != user
            or pending["expires"] < time.time()
            or pending["token"] != data
        ):
            raise Rejected("Preview expired or replaced. Run a new preview.")
        state.suspend_for_cleanup(preview=pending)
        old = pending["plan"]
        plan = review(dbx, state, old["policy"])
        if any(
            old[k] != plan[k] for k in ("destination", "root", "sets", "keep", "remove")
        ):
            raise Rejected(
                "Dropbox inventory or retention dates changed. Preview again."
            )
        anchor = verify_anchor(dbx, plan)
        state.update(
            enabled=False, managed={k: fingerprint(v) for k, v in plan["sets"].items()}
        )
        save(state)
        count = prune(dbx, plan, state, expires=pending["expires"])
        state.update(
            enabled=True,
            root=plan["root"],
            policy=plan["policy"],
            approved_by=user,
            usage=quota(dbx),
        )
        return event(
            state,
            f"Verified {anchor}. Removed {count} Dropbox files. Automatic pruning enabled.",
        )


def execute(action, user, data):
    try:
        return run(action, user, data)
    except Rejected:
        raise
    except Exception as exc:
        if isinstance(exc, DropboxException):
            raise failure(exc) from None
        raise Rejected(
            "Backup operation stopped. Check Dropbox permissions, backup key and storage. Preview again before retrying."
        ) from None


def notify(message):
    script = (
        Path(os.environ.get("APP_ROOT") or "/opt/myapp/current")
        / "scripts/send_telegram_message.py"
    )
    try:
        subprocess.run(
            [sys.executable, str(script), message],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        print("WARNING: Backup notification unavailable.", file=sys.stderr)


def after_upload(dbx, stamp, uploaded, kind, *, parent_id):
    """Called under backup_db.sh's exclusive lock after verifying both uploads."""
    state = read_state()
    if state["destination"] != dbx.identity:
        raise Rejected("Dropbox upload destination mismatch.")
    dbx.verify()
    parent_path = f"{folder()}/{stamp}"
    parent = dbx.files_get_metadata(
        parent_path, include_has_explicit_shared_members=True
    )
    if (
        not isinstance(parent, FolderMetadata)
        or not parent_id
        or parent.id != parent_id
        or parent.path_lower != parent_path.lower()
        or not private(parent)
    ):
        raise Rejected("Uploaded Dropbox folder changed.")
    state.setdefault("kinds", {})[stamp] = kind
    # Persist a suspension before any automatic cleanup. A crash or partial
    # batch requires renewed review instead of resuming the old approval.
    state.update(verified=stamp, retention_incomplete=True)
    automatic = state.suspend_for_cleanup()
    usage = quota(dbx)
    if (
        usage
        and usage["used"] >= 0.85 * usage["total"]
        and state.get("alert_day") != now().date().isoformat()
    ):
        notify(
            "Pete backup warning · Dropbox storage at or above 85%. Review Maintenance → Dropbox retention."
        )
        state["alert_day"] = now().date().isoformat()
    state["usage"] = usage
    if not automatic:
        state["retention_incomplete"] = False
        save(state)
        return
    plan = review(dbx, state, state["policy"], incoming=stamp)
    files = plan["sets"].get(stamp, [])
    if (
        plan["root"] != state["root"]
        or not files
        or any(item["parent"] != parent_id for item in files)
        or max(plan["keep"]) != stamp
        or {item["name"]: item["rev"] for item in files} != uploaded
    ):
        raise Rejected("New backup or folder identity changed.")
    verify_anchor(dbx, plan)
    state["managed"][stamp] = fingerprint(files)
    save(state)
    count = prune(dbx, plan, state)
    if count:
        state["usage"] = quota(dbx)
    state.update(retention_incomplete=False, enabled=True)
    event(state, f"Verified {stamp}. Removed {count} expired Dropbox files.")


def validate(data):
    action = data.get("action")
    if action == "preview" and set(data) == {"action", *LIMITS}:
        policy = {}
        for key, limit in LIMITS.items():
            value = str(data[key])
            if not re.fullmatch(r"[0-9]{1,2}", value) or not 1 <= int(value) <= limit:
                raise Rejected(f"Choose 1 to {limit} for {key}.")
            policy[key] = int(value)
        return action, policy
    if (
        isinstance(action, str)
        and action in CONFIRM
        and data.get("confirmation") == CONFIRM[action]
    ):
        if (
            action == "approve"
            and set(data) == {"action", "confirmation", "token"}
            and isinstance(data["token"], str)
        ):
            return action, data["token"]
        if action != "approve" and set(data) == {"action", "confirmation"}:
            return action, None
    raise Rejected("Check action and confirmation.")
