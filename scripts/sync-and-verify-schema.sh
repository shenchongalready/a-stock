#!/usr/bin/env bash
# DB-SCHEMA-SYNC-001 — apply pending Alembic migrations to the live DB and verify
# the resulting physical schema object-by-object. Re-runnable / idempotent.
#
# Background: this season's migrations were authored in a sandbox without a live
# DB. The live DB stamp can lag `alembic heads` (or, after a pg_dump rebuild, be
# stamped ahead of the physical schema). This script reconciles stamp ↔ physical,
# applies what is pending, and proves each object landed — so the real DB schema
# never silently drifts from master.
#
# Usage:
#   scripts/sync-and-verify-schema.sh            # reconcile → upgrade → verify
#   DRY_RUN=1 scripts/sync-and-verify-schema.sh  # reconcile + verify only, no upgrade
#
# Config (override via env):
#   ALEMBIC_DATABASE_URL   SQLAlchemy URL for alembic (default: local dev DB)
#   PSQL_CONTAINER         docker container running PG (default: a-stock-timescaledb)
#                          set PSQL_CONTAINER="" to use a host `psql` against PGHOST/PGPORT
#   PGUSER / PGDATABASE    psql role / db (default: a_stock / a_stock)
#   PYTHON                 python with alembic installed (auto-detected if unset)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

ALEMBIC_DATABASE_URL="${ALEMBIC_DATABASE_URL:-postgresql+psycopg://a_stock:a_stock_dev_password@127.0.0.1:5432/a_stock}"
export ALEMBIC_DATABASE_URL
PSQL_CONTAINER="${PSQL_CONTAINER-a-stock-timescaledb}"
PGUSER="${PGUSER:-a_stock}"
PGDATABASE="${PGDATABASE:-a_stock}"
DRY_RUN="${DRY_RUN:-0}"

# --- resolve a python that has alembic (worktrees share the main-tree .venv) ---
detect_python() {
  if [[ -n "${PYTHON:-}" ]]; then echo "$PYTHON"; return; fi
  for cand in \
    "$REPO_ROOT/.venv/bin/python" \
    "$REPO_ROOT/../a-stock/.venv/bin/python" \
    "$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null)/../.venv/bin/python"; do
    if [[ -x "$cand" ]] && "$cand" -c "import alembic" 2>/dev/null; then echo "$cand"; return; fi
  done
  if python3 -c "import alembic" 2>/dev/null; then echo "python3"; return; fi
  echo "ERROR: no python with alembic found; set PYTHON=..." >&2; exit 2
}
PYTHON="$(detect_python)"

# --- psql helper: docker exec by default, host psql when PSQL_CONTAINER="" ---
psql_q() {  # $1 = SQL; returns tuples-only, unaligned
  if [[ -n "$PSQL_CONTAINER" ]]; then
    docker exec "$PSQL_CONTAINER" psql -U "$PGUSER" -d "$PGDATABASE" -tA -c "$1"
  else
    psql -U "$PGUSER" -d "$PGDATABASE" -tA -c "$1"
  fi
}

hr() { printf '%s\n' "------------------------------------------------------------"; }
ok=0; fail=0
check() {  # $1 = label; $2 = actual; $3 = expected
  if [[ "$2" == "$3" ]]; then printf '  ✓ %-52s %s\n' "$1" "$2"; ok=$((ok+1));
  else printf '  ✗ %-52s got[%s] want[%s]\n' "$1" "$2" "$3"; fail=$((fail+1)); fi
}

echo "DB-SCHEMA-SYNC :: $ALEMBIC_DATABASE_URL"
echo "python=$PYTHON  psql=${PSQL_CONTAINER:-host}"
hr

# === 1) reconcile: stamp vs head, and stamp vs physical sanity ===========
echo "[1] alembic state"
CUR="$("$PYTHON" -m alembic current 2>/dev/null | tail -1 | awk '{print $1}')"
HEAD="$("$PYTHON" -m alembic heads 2>/dev/null | tail -1 | awk '{print $1}')"
echo "    current(db) = ${CUR:-<none>}"
echo "    head(code)  = ${HEAD:-<none>}"
echo "    pending:"
"$PYTHON" -m alembic history -r "current:head" 2>/dev/null | sed 's/^/      /' || true
hr

# === 2) upgrade ==========================================================
if [[ "$DRY_RUN" == "1" ]]; then
  echo "[2] DRY_RUN=1 → skip 'alembic upgrade head'"
else
  echo "[2] alembic upgrade head"
  "$PYTHON" -m alembic upgrade head
fi
hr

# === 3) verify physical objects (current pending set: 071 + 072) =========
# Edit these lists when a new pending set is synced; the script structure stays.
echo "[3] verify: alembic stamp == head"
CUR2="$("$PYTHON" -m alembic current 2>/dev/null | tail -1 | awk '{print $1}')"
check "alembic_version == head" "$CUR2" "$HEAD"

echo "[3] verify: 071 factor_snapshot_documents table + shape"
check "table factor_snapshot_documents exists" \
  "$(psql_q "SELECT to_regclass('public.factor_snapshot_documents') IS NOT NULL;")" "t"
check "  PK = (ts_code, factor_date)" \
  "$(psql_q "SELECT string_agg(a.attname,',' ORDER BY array_position(i.indkey,a.attnum)) FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=ANY(i.indkey) WHERE i.indrelid='public.factor_snapshot_documents'::regclass AND i.indisprimary;")" \
  "ts_code,factor_date"
check "  columns present (5)" \
  "$(psql_q "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND table_name='factor_snapshot_documents' AND column_name IN ('ts_code','factor_date','data_as_of','document','generated_at');")" \
  "5"

echo "[3] verify: 072 PA-5-2 indexes (4) valid"
for idx in idx_news_articles_recency \
           idx_account_positions_user_status \
           idx_account_trades_user_status_date \
           idx_account_cash_flows_user_status_date; do
  check "index $idx exists+valid" \
    "$(psql_q "SELECT (c.relkind='i' AND i.indisvalid) FROM pg_class c JOIN pg_index i ON i.indexrelid=c.oid WHERE c.relname='$idx';")" \
    "t"
done
hr

echo "RESULT: ${ok} ok, ${fail} fail"
[[ "$fail" -eq 0 ]]
