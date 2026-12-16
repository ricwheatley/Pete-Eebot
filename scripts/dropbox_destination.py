"""Owner-only local enrollment and credential management, never run at startup."""

import argparse
import json
from pathlib import Path
import sys

from pete_e.infrastructure import backup_destination as d


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check")
    for action in ("discover", "enroll", "rotate"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--candidate", type=Path, required=True)
        if action != "rotate":
            cmd.add_argument("--local-id", required=True)
            cmd.add_argument("--access-mode", choices=d.MODES, required=True)
        if action == "enroll":
            cmd.add_argument("--approve", required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "check":
            with d.locked():
                identity = d.Verified().identity
        elif args.action == "rotate":
            identity = d.install(args.candidate, rotate=True)
        else:
            identity = d.install(
                args.candidate,
                local_id=args.local_id,
                mode=args.access_mode,
                approval=getattr(args, "approve", None),
            )
        print("Account identity verified", json.dumps(identity, sort_keys=True))
        print("DROPBOX_BACKUP_PIN=" + d.fingerprint(identity))
    except Exception as exc:
        print(d.failure(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
