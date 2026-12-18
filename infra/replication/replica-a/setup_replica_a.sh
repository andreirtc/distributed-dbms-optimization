#!/usr/bin/env bash
# =============================================================================
# Replica A (macOS Apple Silicon) Gate 4 Setup Script
# Owner: Diane (MacBook M2) — Replica A, Local Networking & HAProxy
#
# Prepares a local PostgreSQL 18 Replica A database (`coffee_db`), applies the
# exact Option B Alembic schema + Gate 3 indexes FIRST (DDL is not replicated),
# applies `setup_roles.sql -v node=replica` + `verify_roles.sql`, tests the
# Primary `replicator` connection & `coffee_pub`, creates `SUBSCRIPTION
# sub_replica_a`, waits for all 6 domain tables to sync, and runs read-only
# checks (`verify_replica_a.sql`).
#
# Usage (from repository root):
#   bash infra/replication/replica-a/setup_replica_a.sh --primary-host <MICHELL_LAN_IP>
#   bash infra/replication/replica-a/setup_replica_a.sh --primary-host <MICHELL_LAN_IP> --dry-run
#
# Security: Never commit passwords or put them in CLI arguments. Passwords are
# prompted silently (or read from REPL_PASSWORD env var in your current shell).
# =============================================================================
set -euo pipefail

PRIMARY_HOST=""
PRIMARY_PORT="5432"
PRIMARY_DB="coffee_db"
REPL_USER="replicator"
PUBLICATION="coffee_pub"
SUB_NAME="sub_replica_a"
LOCAL_HOST="localhost"
LOCAL_PORT="5432"
LOCAL_DB="coffee_db"
LOCAL_USER="${USER:-}"
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --primary-host) PRIMARY_HOST="${2:-}"; shift 2 ;;
    --primary-port) PRIMARY_PORT="${2:-}"; shift 2 ;;
    --primary-db)   PRIMARY_DB="${2:-}"; shift 2 ;;
    --repl-user)    REPL_USER="${2:-}"; shift 2 ;;
    --publication)  PUBLICATION="${2:-}"; shift 2 ;;
    --sub-name)     SUB_NAME="${2:-}"; shift 2 ;;
    --local-host)   LOCAL_HOST="${2:-}"; shift 2 ;;
    --local-port)   LOCAL_PORT="${2:-}"; shift 2 ;;
    --local-db)     LOCAL_DB="${2:-}"; shift 2 ;;
    --local-user)   LOCAL_USER="${2:-}"; shift 2 ;;
    --dry-run)      DRY_RUN=1; shift ;;
    -h|--help)
      sed -n '2,18p' "$0"
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

if [[ -z "$PRIMARY_HOST" ]]; then
  echo "ERROR: --primary-host <MICHELL_LAN_IP> is required." >&2
  exit 1
fi

if [[ -z "$LOCAL_USER" ]]; then
  echo "ERROR: Could not determine local PostgreSQL superuser; pass --local-user <role>." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
VERIFY_SQL="$SCRIPT_DIR/verify_replica_a.sql"
SETUP_ROLES_SQL="$REPO_ROOT/schema/scripts/setup_roles.sql"
VERIFY_ROLES_SQL="$REPO_ROOT/schema/scripts/verify_roles.sql"
ALEMBIC_INI="$REPO_ROOT/schema/alembic.ini"

# Resolve Homebrew PostgreSQL 18 psql on Apple Silicon (or PATH fallback)
if [[ -x "/opt/homebrew/opt/postgresql@18/bin/psql" ]]; then
  PSQL="/opt/homebrew/opt/postgresql@18/bin/psql"
elif command -v psql >/dev/null 2>&1; then
  PSQL="$(command -v psql)"
else
  echo "ERROR: psql not found. Expected /opt/homebrew/opt/postgresql@18/bin/psql." >&2
  exit 1
fi

# Resolve Alembic binary
if [[ -x "$REPO_ROOT/schema/.venv/bin/alembic" ]]; then
  ALEMBIC="$REPO_ROOT/schema/.venv/bin/alembic"
elif command -v alembic >/dev/null 2>&1; then
  ALEMBIC="$(command -v alembic)"
else
  ALEMBIC=""
fi

echo "== Replica A Gate 4 Setup Plan =="
echo "  Local DB      : ${LOCAL_USER}@${LOCAL_HOST}:${LOCAL_PORT}/${LOCAL_DB}"
echo "  Primary Source: ${REPL_USER}@${PRIMARY_HOST}:${PRIMARY_PORT}/${PRIMARY_DB}"
echo "  Publication   : ${PUBLICATION} -> Subscription: ${SUB_NAME}"
echo "  psql binary   : ${PSQL}"
echo "  alembic binary: ${ALEMBIC:-<not installed yet — run schema/.venv setup>}"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo ""
  echo "[DRY RUN] No database changes made."
  echo "  1. Check local PostgreSQL 18 and ensure ${LOCAL_DB} exists (or create it empty)."
  echo "  2. Clear MIGRATION_DATABASE_URL / DATABASE_URL / PGHOSTADDR / PGSERVICE / PGSERVICEFILE and run:"
  echo "       alembic -c schema/alembic.ini upgrade head"
  echo "  3. Run schema/scripts/setup_roles.sql -v node=replica and verify_roles.sql."
  echo "  4. Prompt silently for ${REPL_USER} password and test ${PUBLICATION} on Primary."
  echo "  5. Create SUBSCRIPTION ${SUB_NAME} (copy_data = true) if not already present."
  echo "  6. Wait for all 6 replicated tables to reach state = 'r' (ready)."
  echo "  7. Run infra/replication/replica-a/verify_replica_a.sql."
  exit 0
fi

if [[ -z "$ALEMBIC" ]]; then
  echo "ERROR: alembic not found. Create schema/.venv and install schema/requirements.txt first." >&2
  exit 1
fi

# Guard against accidentally targeting a different DB via inherited env vars
unset MIGRATION_DATABASE_URL DATABASE_URL PGHOSTADDR PGSERVICE PGSERVICEFILE

echo ""
echo "[1/7] Checking local PostgreSQL 18 readiness..."
"$PSQL" -v ON_ERROR_STOP=1 -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d postgres \
  -c "SELECT current_setting('server_version') AS pg_version, current_user;"

DB_EXISTS="$("$PSQL" -tA -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d postgres -v db="$LOCAL_DB" \
  <<< "SELECT 1 FROM pg_database WHERE datname = :'db';")"
if [[ "$DB_EXISTS" != "1" ]]; then
  echo "Creating local database ${LOCAL_DB}..."
  "$PSQL" -v ON_ERROR_STOP=1 -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d postgres \
    -c "CREATE DATABASE \"${LOCAL_DB}\";"
fi

SUB_EXISTS="$("$PSQL" -tA -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d "$LOCAL_DB" -v sub="$SUB_NAME" \
  <<< "SELECT 1 FROM pg_subscription s JOIN pg_database d ON d.oid = s.subdbid WHERE d.datname = current_database() AND s.subname = :'sub';")"

echo ""
echo "[2/7] Applying Alembic migrations (including Gate 3 indexes) on Replica A..."
PGHOST="$LOCAL_HOST" PGPORT="$LOCAL_PORT" PGUSER="$LOCAL_USER" PGDATABASE="$LOCAL_DB" \
  "$ALEMBIC" -c "$ALEMBIC_INI" upgrade head

echo ""
echo "[3/7] Applying least-privilege replica roles (-v node=replica)..."
"$PSQL" -v ON_ERROR_STOP=1 -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d "$LOCAL_DB" \
  -v node=replica -f "$SETUP_ROLES_SQL"
"$PSQL" -v ON_ERROR_STOP=1 -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d "$LOCAL_DB" \
  -v node=replica -f "$VERIFY_ROLES_SQL"

echo ""
echo "[4/7] Checking Primary replicator login & publication '${PUBLICATION}'..."
if [[ -z "${REPL_PASSWORD:-}" ]]; then
  read -r -s -p "Enter Primary '${REPL_USER}' password (hidden): " REPL_PASSWORD
  echo ""
fi
if [[ -z "$REPL_PASSWORD" ]]; then
  echo "ERROR: Empty replicator password." >&2
  exit 1
fi

PGPASSWORD="$REPL_PASSWORD" "$PSQL" -v ON_ERROR_STOP=1 -h "$PRIMARY_HOST" -p "$PRIMARY_PORT" \
  -U "$REPL_USER" -d "$PRIMARY_DB" \
  -c "SELECT pubname FROM pg_publication WHERE pubname = '${PUBLICATION}';" \
  -c "SELECT tablename FROM pg_publication_tables WHERE pubname = '${PUBLICATION}' ORDER BY tablename;"

if [[ "$SUB_EXISTS" == "1" ]]; then
  echo ""
  echo "[5/7] Subscription '${SUB_NAME}' already exists — skipping CREATE SUBSCRIPTION."
else
  # Refuse to subscribe into a non-empty database across all 6 replicated domain tables
  NON_EMPTY="$("$PSQL" -tA -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d "$LOCAL_DB" <<'SQL'
SELECT
  (SELECT count(*) FROM (SELECT 1 FROM public.users LIMIT 1) t)
  + (SELECT count(*) FROM (SELECT 1 FROM public.branches LIMIT 1) t)
  + (SELECT count(*) FROM (SELECT 1 FROM public.products LIMIT 1) t)
  + (SELECT count(*) FROM (SELECT 1 FROM public.branch_stock LIMIT 1) t)
  + (SELECT count(*) FROM (SELECT 1 FROM public.pickup_orders LIMIT 1) t)
  + (SELECT count(*) FROM (SELECT 1 FROM public.order_items LIMIT 1) t);
SQL
)"
  if [[ "$NON_EMPTY" != "0" ]]; then
    echo "ERROR: One or more of the 6 replicated tables in '${LOCAL_DB}' already contain rows. Drop/recreate an empty DB before initial subscription." >&2
    exit 1
  fi

  echo ""
  echo "[5/7] Creating logical subscription '${SUB_NAME}' (copy_data = true)..."
  # Build SQL via Python -> psql stdin so quotes/backslashes work on macOS Bash 3.2
  # and the password never appears in psql argv / process listings.
  REPL_PASSWORD="$REPL_PASSWORD" PRIMARY_HOST="$PRIMARY_HOST" PRIMARY_PORT="$PRIMARY_PORT" \
    PRIMARY_DB="$PRIMARY_DB" REPL_USER="$REPL_USER" SUB_NAME="$SUB_NAME" PUBLICATION="$PUBLICATION" \
    python3 - <<'PY' | "$PSQL" -v ON_ERROR_STOP=1 -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d "$LOCAL_DB"
import os
pw = os.environ["REPL_PASSWORD"].replace("\\", "\\\\").replace("'", "\\'")
conninfo = (
    f"host={os.environ['PRIMARY_HOST']} "
    f"port={os.environ['PRIMARY_PORT']} "
    f"dbname={os.environ['PRIMARY_DB']} "
    f"user={os.environ['REPL_USER']} "
    f"password='{pw}'"
)
conn_sql = conninfo.replace("'", "''")
print(
    f"CREATE SUBSCRIPTION {os.environ['SUB_NAME']} "
    f"CONNECTION '{conn_sql}' "
    f"PUBLICATION {os.environ['PUBLICATION']} "
    f"WITH (copy_data = true);"
)
PY
fi

unset REPL_PASSWORD

echo ""
echo "[6/7] Waiting for all 6 replicated tables to reach ready state ('r') (up to 15 min)..."
for attempt in $(seq 1 180); do
  READY_COUNT="$("$PSQL" -tA -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d "$LOCAL_DB" -v sub="$SUB_NAME" \
    <<< "SELECT count(*) FROM pg_subscription_rel sr JOIN pg_subscription s ON s.oid = sr.srsubid JOIN pg_database d ON d.oid = s.subdbid WHERE d.datname = current_database() AND s.subname = :'sub' AND sr.srsubstate = 'r';")"
  echo "  attempt ${attempt}/180: ready tables = ${READY_COUNT}/6"
  if [[ "${READY_COUNT:-0}" -ge 6 ]]; then
    break
  fi
  sleep 5
done

echo ""
echo "[7/7] Running read-only Replica A verification checks..."
"$PSQL" -v ON_ERROR_STOP=1 -h "$LOCAL_HOST" -p "$LOCAL_PORT" -U "$LOCAL_USER" -d "$LOCAL_DB" \
  -f "$VERIFY_SQL"

echo ""
echo "DONE: Replica A setup finished. Remember to set SCRAM passwords for coffee_readonly and jc_monitor inside psql using \\password <role>."
