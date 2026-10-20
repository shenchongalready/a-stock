#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
queues=(interactive alert ingest llm backfill default)
pids=()
shutdown_started=0

supervisor_is_alive() {
  local pid="$1"
  kill -0 "$pid" 2>/dev/null || return 1
  local state
  state="$(ps -o stat= -p "$pid" 2>/dev/null | tr -d '[:space:]')"
  [[ -n "$state" && "$state" != Z* ]]
}

worker_group_is_alive() {
  local pgid="$1"
  ps -axo pgid=,stat= | awk -v pgid="$pgid" '
    $1 == pgid && $2 !~ /^Z/ { found = 1 }
    END { exit(found ? 0 : 1) }
  '
}

worker_group_exists() {
  local pgid="$1"
  ps -axo pgid= | awk -v pgid="$pgid" '
    $1 == pgid { found = 1 }
    END { exit(found ? 0 : 1) }
  '
}

wait_for_worker_group() {
  local pid="$1"
  local observed_pgid=""
  local attempt
  for attempt in {1..100}; do
    observed_pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d '[:space:]')"
    [[ "$observed_pgid" == "$pid" ]] && return 0
    kill -0 "$pid" 2>/dev/null || return 1
    sleep 0.01
  done
  return 1
}

drain_workers() {
  ((shutdown_started == 0)) || return 0
  shutdown_started=1
  ((${#pids[@]})) || return 0

  # Ask only each Dramatiq supervisor to drain.  It owns stop-consume and
  # in-flight worker coordination; broadcasting TERM to the PGID would kill
  # the worker children before they can finish.  The private PGID is reserved
  # for timeout escalation and the final zero-orphan check below.
  kill -TERM "${pids[@]}" 2>/dev/null || true
  local timeout_seconds="${ASTOCK_WORKER_DRAIN_TIMEOUT_SECONDS:-30}"
  local drain_checks=$((timeout_seconds * 5))
  local check
  local alive=()
  for ((check = 0; check < drain_checks; check++)); do
    alive=()
    for pid in "${pids[@]}"; do
      worker_group_is_alive "$pid" && alive+=("$pid")
    done
    ((${#alive[@]} == 0)) && break
    sleep 0.2
  done

  alive=()
  for pid in "${pids[@]}"; do
    worker_group_is_alive "$pid" && alive+=("$pid")
  done
  if ((${#alive[@]})); then
    local pgid
    for pgid in "${alive[@]}"; do
      kill -KILL -- "-$pgid" 2>/dev/null || true
    done
  fi
  wait "${pids[@]}" 2>/dev/null || true

  # Group leaders have now been reaped.  Confirm every descendant from these
  # launcher-owned sessions is also gone; never report a clean drain while an
  # orphan worker is still executing with an expired supervisor.
  local confirm_seconds="${ASTOCK_WORKER_KILL_CONFIRM_SECONDS:-5}"
  local confirm_checks=$((confirm_seconds * 20))
  for ((check = 0; check < confirm_checks; check++)); do
    alive=()
    for pgid in "${pids[@]}"; do
      worker_group_exists "$pgid" && alive+=("$pgid")
    done
    ((${#alive[@]} == 0)) && return 0
    sleep 0.05
  done
  for pgid in "${alive[@]}"; do
    kill -KILL -- "-$pgid" 2>/dev/null || true
  done
  echo "worker process groups failed to exit: ${alive[*]}" >&2
  return 1
}

on_signal() {
  local status="$1"
  trap - EXIT
  trap '' INT TERM
  drain_workers
  exit "$status"
}

on_exit() {
  local status=$?
  trap - EXIT
  trap '' INT TERM
  drain_workers
  exit "$status"
}

trap 'on_signal 130' INT
trap 'on_signal 143' TERM
trap on_exit EXIT

for queue_name in "${queues[@]}"; do
  # A private session makes the supervisor and all Dramatiq descendants one
  # exact process group.  Signals never escape to unrelated host processes.
  ASTOCK_WORKER_QUEUE="$queue_name" "${PYTHON:-python3}" -c \
    'import os, sys; os.setsid(); os.execv(sys.argv[1], sys.argv[1:])' \
    "$script_dir/run_dramatiq_worker.sh" &
  pids+=("$!")
  if ! wait_for_worker_group "$!"; then
    echo "worker failed to establish private process group: $queue_name ($!)" >&2
    kill -KILL "$!" 2>/dev/null || true
    exit 1
  fi
done

while true; do
  for pid in "${pids[@]}"; do
    if ! supervisor_is_alive "$pid"; then
      set +e
      wait "$pid"
      status=$?
      set -e
      if ((status == 0)); then
        status=1
      fi
      exit "$status"
    fi
  done
  sleep 1
done
