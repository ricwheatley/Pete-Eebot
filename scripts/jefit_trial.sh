#!/usr/bin/env bash
# Run only from the isolated J06L checkout. Never source the Pete service environment.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
[[ $# == 1 ]] || { echo "Supply one action only." >&2; exit 2; }
case "${1:-}" in
prepare|update)
    if [[ "$1" == update ]]; then
        [[ -x "$PWD/.j06l-venv/bin/python" && -f "$HOME/.pete-j06l/ready" ]] || {
            echo "Expected an existing prepared trial. Stopping." >&2
            exit 1
        }
        # Reinstall the package only. Never initialize or invoke a trial.
        set -- status
    fi
    uv_bin=/opt/myapp/shared/uv-tool/bin/uv
    if [[ ! -x "$uv_bin" ]]; then uv_bin=$(command -v uv); fi
    UV_PROJECT_ENVIRONMENT="$PWD/.j06l-venv" "$uv_bin" sync --locked --no-dev --no-editable --reinstall-package pete-e
    ;;
status|run|revoke|stop) ;;
*) echo 'Usage: bash scripts/jefit_trial.sh prepare|update|status|run|revoke|stop' >&2; exit 2 ;;
esac
exec env -i PATH=/usr/local/bin:/usr/bin:/bin HOME="$HOME" TERM="${TERM:-dumb}" \
    "$PWD/.j06l-venv/bin/python" -I -m pete_e.cli.jefit_trial "$1"
