#!/usr/bin/env bash
# =============================================================================
# Unpooled HAProxy Read-Split Verifier (Gate 4 — Diane / MacBook M2)
#
# Opens N separate short-lived TCP connections to HAProxy's Read port (:5434)
# and prints which PostgreSQL replica IP (`inet_server_addr()`) answered each
# connection, plus the total split count across Replica A and Replica B.
#
# Usage:
#   bash infra/haproxy/verify_read_split.sh --host <DIANE_LAN_IP> [--port 5434] [--count 12]
# =============================================================================
set -euo pipefail

HAPROXY_HOST=""
HAPROXY_PORT="5434"
COUNT="12"
DB_USER="coffee_readonly"
DB_NAME="coffee_db"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host)  HAPROXY_HOST="${2:-}"; shift 2 ;;
    --port)  HAPROXY_PORT="${2:-}"; shift 2 ;;
    --count) COUNT="${2:-}"; shift 2 ;;
    --user)  DB_USER="${2:-}"; shift 2 ;;
    --db)    DB_NAME="${2:-}"; shift 2 ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

if [[ -z "$HAPROXY_HOST" ]]; then
  echo "ERROR: --host <DIANE_LAN_IP> is required." >&2
  exit 1
fi

if [[ -x "/opt/homebrew/opt/postgresql@18/bin/psql" ]]; then
  PSQL="/opt/homebrew/opt/postgresql@18/bin/psql"
elif command -v psql >/dev/null 2>&1; then
  PSQL="$(command -v psql)"
else
  echo "ERROR: psql not found." >&2
  exit 1
fi

if [[ -z "${PGPASSWORD:-}" ]]; then
  read -r -s -p "Enter '${DB_USER}' password (hidden): " PGPASSWORD
  echo ""
  export PGPASSWORD
fi

echo "== Testing ${COUNT} new TCP connections to ${HAPROXY_HOST}:${HAPROXY_PORT} as ${DB_USER} =="
RESULTS=""
for i in $(seq 1 "$COUNT"); do
  ADDR="$("$PSQL" -tAc "SELECT COALESCE(host(inet_server_addr()), 'local');" \
    -h "$HAPROXY_HOST" -p "$HAPROXY_PORT" -U "$DB_USER" -d "$DB_NAME")"
  echo "  conn ${i}/${COUNT} -> ${ADDR}"
  RESULTS="${RESULTS}${ADDR}"$'\n'
done

echo ""
echo "== Distribution summary =="
printf "%s" "$RESULTS" | sed '/^$/d' | sort | uniq -c | sort -nr
unset PGPASSWORD
