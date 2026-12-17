#!/usr/bin/env bash
set -Eeuo pipefail

# Pete-Eebot deployment script.
#
# Expected production layout:
#   /opt/myapp/current          # active git checkout or release symlink
#   /opt/myapp/shared/.env
#   /opt/myapp/shared/venv/
#   /opt/myapp/scripts/deploy.sh
#   /var/log/pete_eebot/

PROJECT_ROOT="${PROJECT_ROOT:-/opt/myapp}"
APP_ROOT="${APP_ROOT:-${PROJECT_ROOT}/current}"
SHARED_ROOT="${SHARED_ROOT:-${PROJECT_ROOT}/shared}"
VENV_ROOT="${VENV_ROOT:-${SHARED_ROOT}/venv}"
ENV_FILE="${ENV_FILE:-${SHARED_ROOT}/.env}"
PYTHON_BIN="${PYTHON_BIN:-${VENV_ROOT}/bin/python3}"
UV_BIN="${UV_BIN:-${SHARED_ROOT}/uv-tool/bin/uv}"
EXPECTED_UV_VERSION="${EXPECTED_UV_VERSION:-0.13.4}"
SERVICE_NAME="${SERVICE_NAME:-peteeebot.service}"
LOGFILE="${LOGFILE:-/var/log/pete_eebot/deploy.log}"
LOCKFILE="${LOCKFILE:-/var/lock/pete_eebot-deploy.lock}"
SKIP_GIT_UPDATE="${SKIP_GIT_UPDATE:-0}"
DEPLOY_GIT_REMOTE="${PETEEEBOT_DEPLOY_GIT_REMOTE:-origin}"
EXPECTED_REMOTE_URL="${PETEEEBOT_DEPLOY_GIT_REMOTE_URL:-}"
DEPLOY_REF="${PETEEEBOT_GITHUB_DEPLOY_REF:-refs/heads/main}"
export ENV_FILE PETEEEBOT_ENV_FILE="${PETEEEBOT_ENV_FILE:-${ENV_FILE}}"

mkdir -p "$(dirname "${LOGFILE}")"
if [[ "${DEPLOY_LOG_ATTACHED:-0}" != "1" ]]; then
    exec > >(tee -a "${LOGFILE}") 2>&1
fi

log() {
    printf '%s\n' "$*"
}

fail() {
    log "ERROR: $*"
    exit 1
}

notify_telegram() {
    local message="$1"
    local sender="${APP_ROOT}/scripts/send_telegram_message.py"

    if [[ -x "${PYTHON_BIN}" && -f "${sender}" ]]; then
        "${PYTHON_BIN}" "${sender}" "${message}" || log "WARNING: Telegram notification failed."
    else
        log "WARNING: Telegram notification skipped; sender or Python venv is unavailable."
    fi
}

restart_service() {
    local timeout_seconds="${SYSTEMCTL_RESTART_TIMEOUT_SECONDS:-60}"

    if command -v timeout >/dev/null 2>&1; then
        timeout "${timeout_seconds}s" sudo -n /bin/systemctl restart "${SERVICE_NAME}"
    else
        sudo -n /bin/systemctl restart "${SERVICE_NAME}"
    fi
}

DEPLOY_STAGE="checkout"
REPORT_TOOL="${APP_ROOT}/pete_e/infrastructure/backup_report.py"

# Use only the reviewed classifier's output, never raw command or log text.
deployment_report() {
    "${PYTHON_BIN}" -I "${REPORT_TOOL}" 2>/dev/null || printf 'Storage report unavailable'
}

on_error() {
    local exit_code=$?
    local line_no=${BASH_LINENO[0]:-unknown}

    log "ERROR: Deploy failed at line ${line_no} with exit code ${exit_code}."
    notify_telegram "Deploy failed on $(hostname) · ${GITHUB_COMMIT_SHA:0:8} · ${DEPLOY_STAGE} · line ${line_no}, exit ${exit_code}."
    exit "${exit_code}"
}

trap on_error ERR

DEPLOY_PID="$$"
DEPLOY_START_AT="$(date -Is)"
log "---- Deploy run at ${DEPLOY_START_AT} ----"
log "Deploy metadata: pid=${DEPLOY_PID} delivery=${WEBHOOK_DELIVERY_ID:-unknown} sha=${GITHUB_COMMIT_SHA:-unknown} event=${GITHUB_EVENT_NAME:-unknown} ref=${GITHUB_REF:-unknown}"
mkdir -p "$(dirname "${LOCKFILE}")"
exec 9>"${LOCKFILE}"
if ! flock -n 9; then
    log "Deploy already in progress; ignoring duplicate trigger. lock=${LOCKFILE} pid=${DEPLOY_PID} delivery=${WEBHOOK_DELIVERY_ID:-unknown} sha=${GITHUB_COMMIT_SHA:-unknown}"
    exit 0
fi
log "Deploy lock acquired. lock=${LOCKFILE} pid=${DEPLOY_PID}"

[[ -d "${APP_ROOT}/.git" ]] || fail "Git repository not found at ${APP_ROOT}"
[[ -x "${PYTHON_BIN}" ]] || fail "Python venv not found at ${PYTHON_BIN}"
[[ -x "${UV_BIN}" ]] || fail "Pinned uv executable not found at ${UV_BIN}"
[[ -f "${VENV_ROOT}/bin/activate" ]] || fail "Virtual environment activation script not found at ${VENV_ROOT}/bin/activate"
[[ -f "${ENV_FILE}" ]] || fail ".env not found at ${ENV_FILE}"

set -a
# shellcheck source=/dev/null
source "${ENV_FILE}"
set +a

# Direct/manual invocations may receive these values from ENV_FILE rather than
# the parent process, so resolve them again after sourcing it.
DEPLOY_GIT_REMOTE="${PETEEEBOT_DEPLOY_GIT_REMOTE:-origin}"
EXPECTED_REMOTE_URL="${PETEEEBOT_DEPLOY_GIT_REMOTE_URL:-}"
DEPLOY_REF="${PETEEEBOT_GITHUB_DEPLOY_REF:-refs/heads/main}"

cd "${APP_ROOT}"
[[ "${DEPLOY_GIT_REMOTE}" =~ ^[A-Za-z0-9._-]+$ ]] || fail "PETEEEBOT_DEPLOY_GIT_REMOTE is invalid."
[[ -n "${EXPECTED_REMOTE_URL}" ]] || fail "PETEEEBOT_DEPLOY_GIT_REMOTE_URL is not configured."
[[ "${GITHUB_EVENT_NAME:-}" == "push" ]] || fail "GITHUB_EVENT_NAME must be push."
[[ "${GITHUB_REF:-}" == "${DEPLOY_REF}" && "${DEPLOY_REF}" == "refs/heads/main" ]] || fail "GITHUB_REF is not the configured main ref."
[[ "${GITHUB_COMMIT_SHA:-}" =~ ^[0-9a-f]{40}$ && "${GITHUB_COMMIT_SHA}" != "0000000000000000000000000000000000000000" ]] || fail "GITHUB_COMMIT_SHA is invalid."
ACTUAL_REMOTE_URL="$(git remote get-url "${DEPLOY_GIT_REMOTE}")"
[[ "${ACTUAL_REMOTE_URL}" == "${EXPECTED_REMOTE_URL}" ]] || fail "Configured Git remote URL does not match ${DEPLOY_GIT_REMOTE}."

if [[ "${SKIP_GIT_UPDATE}" == "1" ]]; then
    CURRENT_HEAD="$(git rev-parse HEAD)"
    [[ "${CURRENT_HEAD}" == "${GITHUB_COMMIT_SHA}" ]] || fail "Checkout HEAD does not match the validated signed SHA."
    log "Git update already selected the validated signed SHA."
else
    REMOTE_TRACKING_REF="refs/remotes/${DEPLOY_GIT_REMOTE}/main"
    log "Fetching the configured main ref from ${DEPLOY_GIT_REMOTE}..."
    git fetch --prune "${DEPLOY_GIT_REMOTE}" "+${DEPLOY_REF}:${REMOTE_TRACKING_REF}"
    git cat-file -e "${GITHUB_COMMIT_SHA}^{commit}" || fail "Signed commit does not exist in the expected repository."
    git merge-base --is-ancestor "${GITHUB_COMMIT_SHA}" "${REMOTE_TRACKING_REF}" || fail "Signed commit is not an ancestor of fetched main."
    git reset --hard "${GITHUB_COMMIT_SHA}"
    git clean -fdx
fi

COMMIT_INFO="$(git log -1 --pretty=format:'%s (%an)')"
[[ -f "${APP_ROOT}/pyproject.toml" ]] || fail "Dependency input not found at ${APP_ROOT}/pyproject.toml"
[[ -f "${APP_ROOT}/uv.lock" ]] || fail "Dependency lock not found at ${APP_ROOT}/uv.lock"

ACTUAL_UV_VERSION="$("${UV_BIN}" --version | awk '{print $2}')"
[[ "${ACTUAL_UV_VERSION}" == "${EXPECTED_UV_VERSION}" ]] || fail "uv ${EXPECTED_UV_VERSION} required; found ${ACTUAL_UV_VERSION}"

log "Activating virtual environment..."
# shellcheck source=/dev/null
source "${VENV_ROOT}/bin/activate"

# Stamp the selected source and its non-editable wheel before either can
# serve traffic. A running API keeps the value it imported at startup.
DEPLOY_STAGE="build identity"
printf '%s %s\n' "${GITHUB_COMMIT_SHA}" "$(date +%s)" > "${APP_ROOT}/pete_e/resources/build.txt"

DEPLOY_STAGE="package install"
log "Installing the frozen runtime graph and non-editable application from ${APP_ROOT}..."
"${UV_BIN}" lock --project "${APP_ROOT}" --check
UV_PROJECT_ENVIRONMENT="${VENV_ROOT}" "${UV_BIN}" sync \
    --project "${APP_ROOT}" \
    --frozen \
    --no-dev \
    --no-editable \
    --reinstall-package pete-e

log "Checking installed dependency consistency..."
"${UV_BIN}" pip check --python "${PYTHON_BIN}"

DEPLOY_STAGE="schema preflight"
log "Running read-only schema upgrade preflight..."
"${PYTHON_BIN}" -m pete_e.cli.schema preflight

DEPLOY_STAGE="local backup"
BACKUP_SCRIPT="${APP_ROOT}/scripts/backup_db.sh"
log "Backing up PostgreSQL before schema upgrade..."
# pipefail preserves a failing backup. Stream its original output to
# the local deploy log while collecting only a fixed error category.
if BACKUP_RESULT="$(
    PROJECT_ROOT="${PROJECT_ROOT}" APP_ROOT="${APP_ROOT}" ENV_FILE="${ENV_FILE}" \
        "${BACKUP_SCRIPT}" --deploy 2>&1 | "${PYTHON_BIN}" -I "${REPORT_TOOL}" --backup
)"; then
    BACKUP_STATE="Local backup completed · ${BACKUP_RESULT}"
    if [[ "${BACKUP_RESULT}" == WARNING* ]]; then
        notify_telegram "Deploy warning on $(hostname) · ${GITHUB_COMMIT_SHA:0:8}
${BACKUP_STATE}
Continuing with local backup only."
    fi
else
    rc=$?
    log "ERROR: Deploy failed during backup (exit ${rc})."
    notify_telegram "Deploy failed on $(hostname) · ${GITHUB_COMMIT_SHA:0:8} · backup · exit ${rc}
${BACKUP_RESULT:-Backup diagnostics unavailable}
No migration or restart attempted.
$(deployment_report)"
    exit "${rc}"
fi

DEPLOY_STAGE="schema upgrade"
log "Applying authoritative database migrations..."
"${PYTHON_BIN}" -m pete_e.cli.schema upgrade

DEPLOY_STAGE="schema verification"
log "Verifying the application role can read the required schema revision..."
"${PYTHON_BIN}" -m pete_e.cli.schema verify

DEPLOY_STAGE="cron installation"
log "Writing and activating cron jobs..."
"${PYTHON_BIN}" -m pete_e.infrastructure.cron_manager --write --activate --summary

# Read back as the installing user. Diagnostics cannot bypass any gate
# or prevent restart if read-back is unavailable.
if ! "${PYTHON_BIN}" -I -m pete_e.cli.release_check "${GITHUB_COMMIT_SHA}"; then
    log "WARNING: Installed schedule comparison unconfirmed. Check owner release diagnostics."
fi

DEPLOY_STAGE="service restart"
log "Restarting ${SERVICE_NAME}..."
restart_service

DEPLOY_STAGE="readiness"
if "${PYTHON_BIN}" -I "${REPORT_TOOL}" --ready; then
    READINESS="Restart complete · local readiness passed"
else
    READINESS="Restart returned · local readiness unconfirmed"
fi
notify_telegram "Deploy installed on $(hostname) · ${GITHUB_COMMIT_SHA:0:8}
${COMMIT_INFO}
${BACKUP_STATE} · schema verified · cron installed
${READINESS}
$(deployment_report)"

DEPLOY_END_AT="$(date -Is)"
log "Deploy completed successfully at ${DEPLOY_END_AT} (pid=${DEPLOY_PID}, delivery=${WEBHOOK_DELIVERY_ID:-unknown}, sha=${GITHUB_COMMIT_SHA:-unknown})"
