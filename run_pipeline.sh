#!/usr/bin/env bash
# Bash orchestrator: dependency check -> venv -> download -> Python -> cleanup.
set -Eeuo pipefail
export PATH="/usr/local/bin:/usr/bin:/bin:${PATH:-}"   # cron has a minimal PATH

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${PROJECT_DIR}/config/pipeline.conf"

LOG_DIR="${PROJECT_DIR}/logs"
RAW_DIR="${PROJECT_DIR}/data/raw"
OUT_BASE="${PROJECT_DIR}/data/output"
VENV_DIR="${PROJECT_DIR}/venv"
LOG_FILE="${LOG_DIR}/pipeline.log"
LOCK_FILE="/tmp/data-pipeline-${USER:-user}.lock"
RUN_ID="$(date +%Y%m%d_%H%M%S)"

mkdir -p "$LOG_DIR" "$RAW_DIR" "$OUT_BASE"

log() {  # usage: log LEVEL message...
    local level="$1"; shift
    printf '%s [%s] bash: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$level" "$*" | tee -a "$LOG_FILE" >&2
}

die() { log ERROR "$*"; exit 1; }

on_error() { log ERROR "Pipeline aborted at line $1 (exit code $2)"; }
trap 'on_error "$LINENO" "$?"' ERR

# --- Prevent overlapping runs (cron safety) ---
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    log WARN "Another pipeline run is in progress; exiting"
    exit 0
fi

log INFO "=== Pipeline run ${RUN_ID} started ==="

# --- 1. Dependency check ---
for cmd in curl python3 flock; do
    command -v "$cmd" >/dev/null 2>&1 || die "Missing dependency: $cmd"
done
python3 -c 'import venv' 2>/dev/null || die "python3 venv module is not available"
log INFO "Dependencies OK"

# --- 2. Virtual environment ---
if [[ ! -d "$VENV_DIR" ]]; then
    log INFO "Creating virtualenv"
    python3 -m venv "$VENV_DIR" || { rm -rf "$VENV_DIR"; die "Failed to create virtualenv"; }
fi
source "${VENV_DIR}/bin/activate"
if [[ ! -f "${VENV_DIR}/.deps_installed" || "${PROJECT_DIR}/requirements.txt" -nt "${VENV_DIR}/.deps_installed" ]]; then
    log INFO "Installing Python requirements"
    if pip install --quiet -r "${PROJECT_DIR}/requirements.txt" >>"$LOG_FILE" 2>&1; then
        touch "${VENV_DIR}/.deps_installed"
    else
        log WARN "pip install failed (continuing: processor uses only the standard library)"
    fi
fi

# --- 3. Download ---
RAW_FILE="${RAW_DIR}/dataset_${RUN_ID}.csv"
TMP_FILE="$(mktemp "${RAW_DIR}/.download.XXXXXX")"
trap 'rm -f "$TMP_FILE"' EXIT

log INFO "Downloading ${DATA_URL}"
if ! curl --fail --silent --show-error --location \
        --retry "$DOWNLOAD_RETRIES" --retry-delay 5 \
        --max-time "$DOWNLOAD_TIMEOUT" \
        --output "$TMP_FILE" "$DATA_URL" 2>>"$LOG_FILE"; then
    die "Download failed after ${DOWNLOAD_RETRIES} retries"
fi
[[ -s "$TMP_FILE" ]] || die "Downloaded file is empty"
if head -c 500 "$TMP_FILE" | grep -qi '<html'; then
    die "Downloaded an HTML page, not a CSV"
fi
mv "$TMP_FILE" "$RAW_FILE"
log INFO "Saved $(wc -l < "$RAW_FILE") lines to ${RAW_FILE}"

# --- 4. Process ---
OUT_DIR="${OUT_BASE}/${RUN_ID}"
log INFO "Running Python processor"
if python "${PROJECT_DIR}/src/processor.py" \
        --input "$RAW_FILE" --output-dir "$OUT_DIR" \
        --min-tip-pct "$MIN_TIP_PCT" --log-file "$LOG_FILE" >/dev/null; then
    ln -sfn "$OUT_DIR" "${OUT_BASE}/latest"
    log INFO "Outputs written to ${OUT_DIR}"
else
    die "Python processor failed (see log above)"
fi

# --- 5. Housekeeping: keep only the newest raw files ---
ls -1t "${RAW_DIR}"/dataset_*.csv 2>/dev/null | tail -n +"$((KEEP_RAW_FILES + 1))" | xargs -r rm -f
log INFO "=== Pipeline run ${RUN_ID} finished successfully ==="
