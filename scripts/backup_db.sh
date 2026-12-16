#!/usr/bin/env bash
# Weekly backup script for Pete-Eebot Postgres data and local secret files.
set -Eeuo pipefail

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="${APP_ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"

if [[ -z "${PROJECT_ROOT:-}" ]]; then
    if [[ "$(basename "${APP_ROOT}")" == "app" || "$(basename "${APP_ROOT}")" == "current" ]]; then
        PROJECT_ROOT="$(cd "${APP_ROOT}/.." && pwd)"
    else
        PROJECT_ROOT="${APP_ROOT}"
    fi
fi

if [[ -z "${ENV_FILE:-}" ]]; then
    if [[ -f "${PROJECT_ROOT}/shared/.env" ]]; then
        ENV_FILE="${PROJECT_ROOT}/shared/.env"
    else
        ENV_FILE="${PROJECT_ROOT}/.env"
    fi
fi

if [[ ! -f "${ENV_FILE}" ]]; then
    printf 'ERROR: Environment file not found at %s.\n' "${ENV_FILE}" >&2
    exit 1
fi

# Preserve explicit command-line environment overrides when loading .env.
declare -A ENV_OVERRIDES=()
ENV_OVERRIDE_NAMES=(
    VENV_ROOT
    PYTHON_BIN
    BACKUP_ROOT
    DB_BACKUP_DIR
    SECRETS_BACKUP_DIR
    CLOUD_STAGING_DIR
    LOG_DIR
    LOG_FILE
    TOKENS_FILE
    WITHINGS_TOKEN_FILE
    BACKUP_CLOUD_UPLOAD
    DROPBOX_BACKUP_DIR
    DROPBOX_BACKUP_PIN
    DROPBOX_RETENTION_AUTHORITY_DIR
    DROPBOX_BACKUP_TIMEOUT
    BACKUP_ENCRYPTION_KEY_FILE
    BACKUP_ENCRYPTION_PASSPHRASE
)

for name in "${ENV_OVERRIDE_NAMES[@]}"; do
    if [[ -v "${name}" ]]; then
        ENV_OVERRIDES["${name}"]="${!name}"
    fi
done

set -a
# shellcheck disable=SC1090
source "${ENV_FILE}"
set +a

for name in "${!ENV_OVERRIDES[@]}"; do
    printf -v "${name}" '%s' "${ENV_OVERRIDES[${name}]}"
    export "${name}"
done

if [[ -z "${VENV_ROOT:-}" ]]; then
    if [[ -d "${PROJECT_ROOT}/shared/venv" ]]; then
        VENV_ROOT="${PROJECT_ROOT}/shared/venv"
    else
        VENV_ROOT="${PROJECT_ROOT}/venv"
    fi
fi
PYTHON_BIN="${PYTHON_BIN:-${VENV_ROOT}/bin/python3}"

BACKUP_ROOT="${BACKUP_ROOT:-${PROJECT_ROOT}/backups}"
DB_BACKUP_DIR="${DB_BACKUP_DIR:-${BACKUP_ROOT}/postgres}"
SECRETS_BACKUP_DIR="${SECRETS_BACKUP_DIR:-${BACKUP_ROOT}/secrets}"
CLOUD_STAGING_DIR="${CLOUD_STAGING_DIR:-${BACKUP_ROOT}/cloud-staging}"
LOG_DIR="${LOG_DIR:-${PROJECT_ROOT}/logs}"
LOG_FILE="${LOG_FILE:-${LOG_DIR}/backup_db.log}"

TOKENS_FILE="${TOKENS_FILE:-${WITHINGS_TOKEN_FILE:-${HOME}/.config/pete_eebot/.withings_tokens.json}}"

BACKUP_CLOUD_UPLOAD="${BACKUP_CLOUD_UPLOAD:-0}"
DROPBOX_BACKUP_DIR="${DROPBOX_BACKUP_DIR:-/Pete-Eebot Backups}"
DROPBOX_BACKUP_DIR="${DROPBOX_BACKUP_DIR%/}"

export BACKUP_ROOT CLOUD_STAGING_DIR DROPBOX_BACKUP_DIR APP_ROOT
export PETE_BACKUP_KIND=scheduled
if [[ "${1:-}" == "--deploy" ]]; then
    export PETE_BACKUP_KIND=deployment
fi

mkdir -p "${DB_BACKUP_DIR}" "${SECRETS_BACKUP_DIR}" "${LOG_DIR}"
chmod 700 "${BACKUP_ROOT}" "${DB_BACKUP_DIR}" "${SECRETS_BACKUP_DIR}"
touch "${LOG_FILE}"
chmod 600 "${LOG_FILE}"

log() {
    local timestamp
    timestamp="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
    printf '%s %s\n' "${timestamp}" "$*" | tee -a "${LOG_FILE}"
}

on_error() {
    local exit_code=$1
    local line_no=$2
    log "ERROR: Backup failed at line ${line_no} (exit code ${exit_code})."
}

trap 'on_error $? $LINENO' ERR

notify_failure() {
    local rc=$?
    if [[ "${rc}" -ne 0 && "${PETE_BACKUP_KIND}" != deployment && -x "${PYTHON_BIN}" ]]; then
        "${PYTHON_BIN}" "${APP_ROOT}/scripts/send_telegram_message.py" \
            "Pete backup failed. Check Maintenance → Backup and storage." >/dev/null 2>&1 || true
    fi
}
trap notify_failure EXIT

log "Starting backup routine using BACKUP_ROOT=${BACKUP_ROOT}."

if ! command -v pg_dump >/dev/null 2>&1; then
    log "ERROR: pg_dump is not available on PATH."
    exit 1
fi

DATABASE_URL="${DATABASE_URL:-}"
POSTGRES_USER="${POSTGRES_USER:-}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-}"
POSTGRES_HOST="${POSTGRES_HOST:-}"
POSTGRES_PORT_CONFIGURED="${POSTGRES_PORT:-}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
POSTGRES_DB="${POSTGRES_DB:-}"
DB_HOST_OVERRIDE="${DB_HOST_OVERRIDE:-}"

if [[ -z "${DATABASE_URL}" && ( -z "${POSTGRES_USER}" || -z "${POSTGRES_PASSWORD}" || -z "${POSTGRES_HOST}" || -z "${POSTGRES_DB}" ) ]]; then
    log "ERROR: Database connection details are incomplete. Set DATABASE_URL or the POSTGRES_* variables in ${ENV_FILE}."
    exit 1
fi

# Serialize weekly and deployment backups, including updates to latest links.
if [[ -L "${BACKUP_ROOT}/.backup.lock" ]]; then
    log "ERROR: Unsafe backup lock."
    exit 1
fi
exec 8>>"${BACKUP_ROOT}/.backup.lock"
flock -n 8 || { log "ERROR: Another backup is running."; exit 1; }
# Keep the existing weekly backup even before the owner enables daily rotation.
if [[ "${1:-}" == "--daily" ]]; then
    "${PYTHON_BIN}" -c 'from pete_e.infrastructure.backup_retention import read_state; print(int(read_state()["enabled"]))' | grep -qx 1 || {
        if [[ "${PIPESTATUS[0]}" != 0 ]]; then exit 1; fi
        exit 0
    }
fi
TIMESTAMP="$(date -u +"%Y%m%dT%H%M%SZ")"
DB_BACKUP_FILE="${DB_BACKUP_DIR}/pete_eebot_${TIMESTAMP}.dump"
if [[ -e "${DB_BACKUP_FILE}" || -L "${DB_BACKUP_FILE}" ]]; then
    log "ERROR: Backup timestamp collision."
    exit 1
fi
SECRET_BACKUP_FILES=()

if [[ -n "${DATABASE_URL}" ]]; then
    if [[ -n "${POSTGRES_USER}" || -n "${POSTGRES_PASSWORD}" || -n "${POSTGRES_HOST}" || -n "${POSTGRES_PORT_CONFIGURED}" || -n "${POSTGRES_DB}" || -n "${DB_HOST_OVERRIDE}" ]]; then
        log "WARNING: DATABASE_URL is set and is authoritative for this backup; POSTGRES_* and DB_HOST_OVERRIDE are ignored. Application startup rejects conflicting values."
    fi
    pg_dump --format=custom --file "${DB_BACKUP_FILE}" "${DATABASE_URL}"
else
    export PGPASSWORD="${POSTGRES_PASSWORD}"
    pg_dump --host "${DB_HOST_OVERRIDE:-${POSTGRES_HOST}}" \
            --port "${POSTGRES_PORT}" \
            --username "${POSTGRES_USER}" \
            --format=custom \
            --file "${DB_BACKUP_FILE}" \
            "${POSTGRES_DB}"
    unset PGPASSWORD
fi

if [[ ! -s "${DB_BACKUP_FILE}" ]]; then
    log "ERROR: Empty PostgreSQL archive."
    exit 1
fi
pg_restore --list "${DB_BACKUP_FILE}" >/dev/null
chmod 600 "${DB_BACKUP_FILE}"
update_latest() {
    if [[ -e "$2" && ! -L "$2" ]]; then
        log "ERROR: Refusing to replace a regular backup with a symlink."
        exit 1
    fi
    ln -sfn "$(basename "$1")" "$2"
}
update_latest "${DB_BACKUP_FILE}" "${DB_BACKUP_DIR}/latest.dump"
log "Database backup created at ${DB_BACKUP_FILE}."

copy_secret() {
    local source_file=$1
    local target_dir=$2
    local label=$3

    if [[ ! -f "${source_file}" ]]; then
        log "WARN: ${label} not found at ${source_file}, skipping."
        return 0
    fi

    local dest_file="${target_dir}/$(basename "${source_file}").${TIMESTAMP}"
    cp "${source_file}" "${dest_file}"
    chmod 600 "${dest_file}"
    update_latest "${dest_file}" "${target_dir}/$(basename "${source_file}").latest"
    SECRET_BACKUP_FILES+=("${dest_file}")
    log "${label} copied to ${dest_file}."
}

copy_secret "${ENV_FILE}" "${SECRETS_BACKUP_DIR}" ".env"
copy_secret "${TOKENS_FILE}" "${SECRETS_BACKUP_DIR}" ".withings_tokens.json"

encrypt_for_cloud() {
    local source_file=$1
    local label=$2
    local output_file="${CLOUD_STAGING_DIR}/${label}_${TIMESTAMP}.enc"

    if [[ -n "${BACKUP_ENCRYPTION_KEY_FILE:-}" ]]; then
        if [[ ! -f "${BACKUP_ENCRYPTION_KEY_FILE}" ]]; then
            log "ERROR: BACKUP_ENCRYPTION_KEY_FILE does not exist: ${BACKUP_ENCRYPTION_KEY_FILE}"
            return 1
        fi
        openssl enc -aes-256-cbc -pbkdf2 -salt \
            -in "${source_file}" \
            -out "${output_file}" \
            -pass "file:${BACKUP_ENCRYPTION_KEY_FILE}"
    elif [[ -n "${BACKUP_ENCRYPTION_PASSPHRASE:-}" ]]; then
        openssl enc -aes-256-cbc -pbkdf2 -salt \
            -in "${source_file}" \
            -out "${output_file}" \
            -pass env:BACKUP_ENCRYPTION_PASSPHRASE
    else
        log "ERROR: BACKUP_CLOUD_UPLOAD=1 requires BACKUP_ENCRYPTION_KEY_FILE or BACKUP_ENCRYPTION_PASSPHRASE."
        return 1
    fi

    chmod 600 "${output_file}"
    CLOUD_UPLOAD_FILES+=("${output_file}")
    log "Encrypted ${source_file} for cloud upload at ${output_file}."
}

# Persist only a fixed state for the owner console. Never store provider output here.
record_upload() {
    printf '%s\n' "$1" >"${BACKUP_ROOT}/.dropbox-status.tmp"
    mv -f "${BACKUP_ROOT}/.dropbox-status.tmp" "${BACKUP_ROOT}/.dropbox-status"
}

if [[ "${BACKUP_CLOUD_UPLOAD}" == "1" ]]; then
    record_upload pending
    if ! command -v openssl >/dev/null 2>&1; then
        log "ERROR: openssl is required for encrypted cloud backups."
        exit 1
    fi
    if [[ ! -x "${PYTHON_BIN}" ]]; then
        log "ERROR: Python venv not found at ${PYTHON_BIN}."
        exit 1
    fi

    mkdir -p "${CLOUD_STAGING_DIR}"
    chmod 700 "${CLOUD_STAGING_DIR}"
    CLOUD_UPLOAD_FILES=()

    encrypt_for_cloud "${DB_BACKUP_FILE}" "postgres"
    for secret_file in "${SECRET_BACKUP_FILES[@]}"; do
        case "$(basename "${secret_file}")" in
            .env.*) encrypt_for_cloud "${secret_file}" "env" ;;
            .withings_tokens.json.*) encrypt_for_cloud "${secret_file}" "withings_tokens" ;;
            *) encrypt_for_cloud "${secret_file}" "secret" ;;
        esac
    done

    log "Uploading encrypted backup artifacts to Dropbox at ${DROPBOX_BACKUP_DIR}."
    if "${PYTHON_BIN}" "${APP_ROOT}/scripts/upload_backup_to_dropbox.py" \
        --target-dir "${DROPBOX_BACKUP_DIR}/${TIMESTAMP}" \
        --latest-dir "${DROPBOX_BACKUP_DIR}/latest" \
        "${CLOUD_UPLOAD_FILES[@]}"; then
        record_upload completed
        log "Dropbox backup upload completed."
    else
        rc=$?
        if [[ "${rc}" == 23 ]]; then
            record_upload retention_failed
            log "WARNING: Verified Dropbox backup, retention incomplete."
            if [[ "${1:-}" != "--deploy" ]]; then exit 23; fi
            exit 0
        fi
        record_upload failed
        log "WARNING: Dropbox backup upload failed. Local backup retained."
        # Only the uploader can degrade a deploy. Standalone backups still signal failure.
        if [[ "${1:-}" != "--deploy" ]]; then
            exit "${rc}"
        fi
        exit 0
    fi
else
    record_upload disabled
    log "Dropbox backup upload disabled."
fi
log "Backup routine completed successfully."
