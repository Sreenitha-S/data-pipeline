#!/usr/bin/env bash
# Installs (idempotently) an hourly cron entry for the pipeline.
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENTRY="0 * * * * ${PROJECT_DIR}/run_pipeline.sh >> ${PROJECT_DIR}/logs/cron.log 2>&1"
mkdir -p "${PROJECT_DIR}/logs"
( crontab -l 2>/dev/null | grep -vF "${PROJECT_DIR}/run_pipeline.sh" || true; echo "$ENTRY" ) | crontab -
echo "Installed: $ENTRY"
