#!/usr/bin/env bash
set -euo pipefail

export DB_POOL_SIZE="${SCHEDULER_DB_POOL_SIZE:-2}"
export DB_MAX_OVERFLOW="${SCHEDULER_DB_MAX_OVERFLOW:-0}"
base_pgoptions="${PGOPTIONS:-}"
export PGOPTIONS="${base_pgoptions:+$base_pgoptions }-c application_name=scheduler"

exec "${PYTHON:-python3}" -m src.schedulers.runner
