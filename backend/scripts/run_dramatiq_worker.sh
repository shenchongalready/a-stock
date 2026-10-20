#!/usr/bin/env bash
set -euo pipefail

queue_name="${ASTOCK_WORKER_QUEUE:-${1:-default}}"
case "$queue_name" in
  interactive) default_threads=2 ;;
  alert) default_threads=2 ;;
  ingest) default_threads=3 ;;
  llm) default_threads=2 ;;
  backfill) default_threads=1 ;;
  default) default_threads=2 ;;
  *)
    echo "unknown worker queue: $queue_name" >&2
    exit 2
    ;;
esac

export ASTOCK_WORKER_HEARTBEAT="${ASTOCK_WORKER_HEARTBEAT:-1}"
export ASTOCK_WORKER_QUEUE="$queue_name"
export ASTOCK_WORKER_TOPOLOGY="${ASTOCK_WORKER_TOPOLOGY:-split}"
export ASTOCK_WORKER_EXPECTED_QUEUES="${ASTOCK_WORKER_EXPECTED_QUEUES:-interactive,alert,ingest,llm,backfill,default}"
export DB_POOL_SIZE="${WORKER_DB_POOL_SIZE:-2}"
export DB_MAX_OVERFLOW="${WORKER_DB_MAX_OVERFLOW:-0}"
# Full-history jobs need these connection defaults; supervised restarts always re-enter here.
base_pgoptions="${PGOPTIONS:--c work_mem=16MB -c max_parallel_workers_per_gather=0 -c jit=off}"
export PGOPTIONS="$base_pgoptions -c application_name=worker-$queue_name"

exec "${PYTHON:-python3}" -m dramatiq \
  src.workers.tasks \
  --processes "${DRAMATIQ_PROCESSES:-1}" \
  --threads "${DRAMATIQ_THREADS:-$default_threads}" \
  --queues "$queue_name"
