#!/usr/bin/env bash
set -euo pipefail
umask 077

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
python="$project/.venv/bin/python"
state="${XDG_STATE_HOME:-$HOME/.local/state}/kro-storefront"
cluster="$state/postgres"
socket="$state/socket"
port=55437
owner=$(id -un)
pg=$(pg_config --bindir)
preview="${1:-$project/storefront/template.html}"
if [[ "$preview" != /* ]]; then preview="$PWD/$preview"; fi
[[ -x "$python" && -x "$pg/initdb" && -x "$pg/pg_ctl" ]] || {
  echo "Use the existing Python environment and PostgreSQL server tools in the runbook." >&2
  exit 1
}
[[ "$owner" =~ ^[a-zA-Z0-9_.-]+$ ]] || {
  echo "The local Linux account name is incompatible with the PostgreSQL peer map." >&2
  exit 1
}
mkdir -p -- "$state" "$socket"
if [[ -L "$state" || -L "$socket" || -L "$cluster" ]]; then
  echo "Expected dedicated local state directories, rather than symbolic links." >&2
  exit 1
fi
chmod 700 -- "$state" "$socket"
exec 9>"$state/run.lock"
flock -n 9 || { echo "The local storefront is already running or starting."; exit 1; }

cd -- "$project"
"$python" -B prepare_storefront.py "$preview"
if [[ ! -f "$cluster/PG_VERSION" ]]; then
  "$pg/initdb" -D "$cluster" --username=kro_demo_admin --auth-local=peer --auth-host=reject
  printf 'local all all peer map=kro_storefront\n' > "$cluster/pg_hba.conf"
  printf 'kro_storefront %s kro_demo_admin\nkro_storefront %s kro_demo_app\n' "$owner" "$owner" > "$cluster/pg_ident.conf"
fi

# Private socket authentication keeps database credentials out of startup files.
unset PGHOSTADDR PGSERVICE
printf -v postgres_options '%q ' -c 'listen_addresses=' -k "$socket" -p "$port"
api_pid=
cleanup() {
  if [[ -n "$api_pid" ]]; then kill "$api_pid" 2>/dev/null || true; wait "$api_pid" 2>/dev/null || true; fi
  if "$pg/pg_ctl" -D "$cluster" status >/dev/null 2>&1; then
    "$pg/pg_ctl" -D "$cluster" -m fast -w stop 9>&-
  fi
}
"$pg/pg_ctl" -D "$cluster" -l "$state/postgres.log" -o "$postgres_options" -w start 9>&-
trap cleanup EXIT
trap 'exit 0' INT TERM

psql_admin=("$pg/psql" -X -v ON_ERROR_STOP=1 -h "$socket" -p "$port" -U kro_demo_admin)
"${psql_admin[@]}" -d postgres <<'SQL'
SELECT 'CREATE ROLE kro_demo_app LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kro_demo_app') \gexec
SELECT 'CREATE DATABASE kro_local' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'kro_local') \gexec
SQL

make_dsn() {
  "$python" -B -c 'import sys; from psycopg.conninfo import make_conninfo; print(make_conninfo(host=sys.argv[1], port=sys.argv[2], dbname="kro_local", user=sys.argv[3]))' "$socket" "$port" "$1"
}

KRO_LOCAL_DATABASE_URL="$(make_dsn kro_demo_admin)" "$python" -B db.py
"${psql_admin[@]}" -d kro_local <<'SQL'
GRANT SELECT ON ALL TABLES IN SCHEMA public TO kro_demo_app;
GRANT INSERT, UPDATE ON pickup_orders TO kro_demo_app;
GRANT INSERT ON order_items, order_item_options TO kro_demo_app;
GRANT UPDATE ON branch_stock TO kro_demo_app;
SQL

export KRO_LOCAL_DATABASE_URL="$(make_dsn kro_demo_app)"
"$python" -B -m uvicorn main:app --host 127.0.0.1 --port 8000 9>&- &
api_pid=$!
wait "$api_pid"
