"""Read-only live collector for JC's standalone DBMS operations dashboard.

Polls strictly read-only metrics from:
  1. Primary PostgreSQL 18 + optional Replicas A & B (via `jc_monitor` role,
     enforcing `default_transaction_read_only=on` on every session)
  2. Optional HAProxy `;csv` stats endpoint (Diane — Gate 4)
  3. Optional FastAPI read-only telemetry ring buffer (`GET /api/v1/telemetry/recent`)
  4. Optional lightweight `psutil` node agents (`monitoring/node_agent.py`)
  5. Optional saved Gate 3 EXPLAIN (ANALYZE, BUFFERS) JSON benchmark artifacts

Zero fabricated numbers and zero fake animation pulses: every wire event is derived
strictly from observed deltas between consecutive real snapshots.
"""

from __future__ import annotations

import base64
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, wait
import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
import io
import json
import math
import os
from pathlib import Path
import re
import ssl
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - handled gracefully when psycopg is not installed yet
    psycopg = None
    dict_row = None


OPTION_B_TABLES = (
    "pickup_orders",
    "order_items",
    "users",
    "products",
    "branch_stock",
    "branches",
    "user_sessions",
)


def load_dotenv_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file without overriding existing OS env vars."""
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            loaded[key] = value
    return loaded


def normalize_readonly_dsn(dsn: str | None) -> str:
    """Normalize SQLAlchemy/libpq DSN and force a read-only PostgreSQL session.

    Uses RFC-3986 percent-encoding (`quote_via=quote`, so spaces become `%20`, never `+`)
    because libpq rejects `+` inside `options`.
    """
    cleaned = (dsn or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("postgresql+psycopg://"):
        cleaned = "postgresql://" + cleaned[len("postgresql+psycopg://") :]
    elif cleaned.startswith("postgres+psycopg://"):
        cleaned = "postgres://" + cleaned[len("postgres+psycopg://") :]

    def _merge_ro(existing_opts: str) -> str:
        opts = existing_opts.strip()
        for param, val in (("default_transaction_read_only", "on"), ("statement_timeout", "5s")):
            opts = re.sub(
                rf"(?:^|\s)(?:-c\s*|--){re.escape(param)}=(?:\\.|[^\s])+",
                "",
                opts,
                flags=re.IGNORECASE,
            ).strip()
            opts = f"{opts} -c {param}={val}".strip()
        return opts

    def _clamp_timeout(raw: Any) -> str:
        try:
            val = int(str(raw).strip())
            if val <= 0 or val > 3:
                return "3"
            return str(val)
        except (TypeError, ValueError):
            return "3"

    if "://" in cleaned:
        parts = urlsplit(cleaned)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["options"] = _merge_ro(query.get("options", ""))
        query.setdefault("application_name", "jc_live_monitor")
        query["connect_timeout"] = _clamp_timeout(query.get("connect_timeout"))
        query.setdefault("keepalives", "1")
        query.setdefault("keepalives_idle", "5")
        query.setdefault("keepalives_interval", "2")
        query.setdefault("keepalives_count", "2")
        query.setdefault("tcp_user_timeout", "5000")
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query, quote_via=quote), parts.fragment)
        )

    # Key=value libpq string
    if psycopg is not None:
        from psycopg import conninfo

        parsed = conninfo.conninfo_to_dict(cleaned)
        parsed["options"] = _merge_ro(str(parsed.get("options") or ""))
        parsed.setdefault("application_name", "jc_live_monitor")
        parsed["connect_timeout"] = _clamp_timeout(parsed.get("connect_timeout"))
        parsed.setdefault("keepalives", "1")
        parsed.setdefault("keepalives_idle", "5")
        parsed.setdefault("keepalives_interval", "2")
        parsed.setdefault("keepalives_count", "2")
        parsed.setdefault("tcp_user_timeout", "5000")
        return conninfo.make_conninfo(**parsed)

    ro_opts = _merge_ro("")
    if "default_transaction_read_only=on" not in cleaned:
        cleaned = f"{cleaned} options='{ro_opts}'"
    if "application_name=" not in cleaned:
        cleaned = f"{cleaned} application_name=jc_live_monitor"
    cleaned = re.sub(r"\bconnect_timeout=\S+", "", cleaned).strip()
    cleaned = (
        f"{cleaned} connect_timeout=3 keepalives=1 keepalives_idle=5 "
        "keepalives_interval=2 keepalives_count=2 tcp_user_timeout=5000"
    )
    return cleaned


def mask_sql_query(query: str | None, max_len: int = 100) -> str:
    """Mask SQL literals and comments in Python so emails/hashes/tokens never leak.

    Order: dollar quotes -> E-strings -> plain strings -> block/line comments.
    """
    text = str(query or "")
    if not text:
        return ""
    text = re.sub(r"\$((?:[A-Za-z_][A-Za-z0-9_]*)?)\$.*?\$\1\$", "'?'", text, flags=re.DOTALL)
    text = re.sub(r"[eE]'(?:\\.|''|[^'\\])*'", "'?'", text, flags=re.DOTALL)
    text = re.sub(r"'(?:''|[^'])*'", "'?'", text, flags=re.DOTALL)
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.DOTALL)
    text = re.sub(r"--[^\r\n]*", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def parse_node_agent_urls(raw: str) -> dict[str, str]:
    """Parse `primary=http://...,replica_a=http://...` into a dict."""
    result: dict[str, str] = {}
    for entry in (raw or "").split(","):
        item = entry.strip()
        if not item or "=" not in item:
            continue
        name, url = item.split("=", 1)
        name = name.strip().lower()
        url = url.strip()
        if name and url:
            result[name] = url
    return result


def compute_buffer_hit_ratio(blks_hit: int, blks_read: int) -> float | None:
    """Return PostgreSQL buffer cache hit percentage, or None when no block I/O exists."""
    total = max(0, int(blks_hit)) + max(0, int(blks_read))
    if total == 0:
        return None
    return round((max(0, int(blks_hit)) / total) * 100.0, 2)


def compute_tps(
    prev_xacts: int | None, curr_xacts: int | None, elapsed_seconds: float
) -> float | None:
    """Compute real transactions/sec from monotonic xact_commit + xact_rollback counts."""
    if prev_xacts is None or curr_xacts is None or elapsed_seconds <= 0:
        return None
    delta = curr_xacts - prev_xacts
    if delta < 0:
        return 0.0
    return round(delta / elapsed_seconds, 2)


def compute_percentiles(values: list[float]) -> dict[str, float | None]:
    """Compute exact p50, p95, and p99 from real latency observations."""
    clean = sorted(float(v) for v in values if v is not None and not math.isnan(float(v)))
    if not clean:
        return {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0}

    def pick(pct: float) -> float:
        idx = max(0, min(len(clean) - 1, math.ceil((pct / 100.0) * len(clean)) - 1))
        return round(clean[idx], 2)

    return {
        "p50_ms": pick(50),
        "p95_ms": pick(95),
        "p99_ms": pick(99),
        "count": len(clean),
    }


def is_haproxy_server_down(status: str | None) -> bool:
    """Return True if HAProxy status represents a down/draining/maintenance backend."""
    st = (status or "").strip().upper()
    return st.startswith(("DOWN", "MAINT", "DRAIN", "NOLB"))


def parse_haproxy_csv(csv_text: str) -> dict[str, Any]:
    """Parse HAProxy `;csv` output into write/read connection metrics and backend health."""
    lines = [ln for ln in (csv_text or "").splitlines() if ln.strip()]
    if not lines:
        return {"status": "empty", "write": {}, "read": {"servers": []}}

    first = lines[0].lstrip("\ufeff").strip()
    header = first.lstrip("# ").strip()
    header_cols = {c.strip().lower() for c in header.split(",")}
    if first.startswith("<") or "pxname" not in header_cols or "svname" not in header_cols:
        return {
            "status": "error",
            "error": "Invalid HAProxy ;csv response (expected CSV header with pxname,svname)",
            "write": {},
            "read": {"servers": []},
        }

    reader = csv.DictReader(io.StringIO("\n".join([header] + lines[1:])))

    write_total = 0
    write_current = 0
    write_status = "UNKNOWN"
    read_total = 0
    read_current = 0
    read_servers: list[dict[str, Any]] = []

    def as_int(val: Any) -> int:
        try:
            return int(val or 0)
        except (TypeError, ValueError):
            return 0

    for row in reader:
        px = (row.get("pxname") or "").strip().lower()
        sv = (row.get("svname") or "").strip()
        sv_low = sv.lower()
        st = (row.get("status") or "UNKNOWN").strip()
        scur = as_int(row.get("scur"))
        stot = as_int(row.get("stot"))

        if "write" in px or "5433" in px:
            if sv_low == "backend" or sv_low == "frontend":
                write_total = max(write_total, stot)
                write_current = max(write_current, scur)
                if sv_low == "backend":
                    write_status = st
            else:
                write_status = st
                write_total = max(write_total, stot)
                write_current = max(write_current, scur)
        elif "read" in px or "5434" in px:
            if sv_low in ("frontend", "backend"):
                read_total = max(read_total, stot)
                read_current = max(read_current, scur)
            else:
                read_servers.append(
                    {
                        "name": sv,
                        "status": st,
                        "is_down": is_haproxy_server_down(st),
                        "current_conn": scur,
                        "total_conn": stot,
                        "delta_conn": 0,
                        "window_share_pct": None,
                        "chkfail": as_int(row.get("chkfail")),
                    }
                )

    server_sum = sum(s["total_conn"] for s in read_servers)
    for srv in read_servers:
        srv["share_pct"] = (
            round((srv["total_conn"] / server_sum) * 100.0, 1) if server_sum > 0 else 0.0
        )

    return {
        "status": "online",
        "write": {
            "status": write_status,
            "is_down": is_haproxy_server_down(write_status),
            "current_conn": write_current,
            "total_conn": write_total,
        },
        "read": {
            "current_conn": read_current,
            "total_conn": max(read_total, server_sum),
            "window_total_delta_conn": 0,
            "servers": read_servers,
        },
    }


def _classify_replica_target(name: str) -> str:
    """Map a HAProxy server or PostgreSQL subscription name to `replica_a` or `replica_b`."""
    low = (name or "").strip().lower()
    if (
        "replica_b" in low
        or "replica-b" in low
        or "replicab" in low
        or "rei" in low
        or re.search(r"(?:^|[_\-\s])b$", low) is not None
    ):
        return "replica_b"
    return "replica_a"


def compute_wire_events(
    prev_snapshot: dict[str, Any] | None,
    curr_snapshot: dict[str, Any],
    seen_telemetry_ids: set[str],
) -> list[dict[str, Any]]:
    """Generate real topology wire pulses strictly from observed deltas (zero fake pulses)."""
    events: list[dict[str, Any]] = []

    # 1. Real FastAPI telemetry events (highest fidelity: path + pool + served_by + order_id)
    telemetry = curr_snapshot.get("telemetry") or {}
    for item in telemetry.get("recent") or []:
        if not isinstance(item, dict):
            continue
        ev_id = str(item.get("id") or "")
        if not ev_id or ev_id in seen_telemetry_ids:
            continue
        seen_telemetry_ids.add(ev_id)
        pool = str(item.get("pool") or "write").lower()
        served_by = str(item.get("served_by") or ("primary" if pool == "write" else "replica_a")).lower()
        if "replica_b" in served_by or "rei" in served_by:
            target = "replica_b"
        elif "replica_a" in served_by or "diane" in served_by:
            target = "replica_a"
        elif pool == "read":
            target = _classify_replica_target(served_by)
        else:
            target = "primary"
        events.append(
            {
                "source": "fastapi_telemetry",
                "kind": "write" if pool == "write" else "read",
                "target": target,
                "label": f"{item.get('path', '/api/v1')} ({item.get('db_ms', '?')} ms)",
                "order_id": item.get("order_id"),
            }
        )

    if prev_snapshot is None:
        return events

    # 2. Fallback: real HAProxy connection count deltas when FastAPI telemetry isn't emitting
    prev_ha = prev_snapshot.get("haproxy") or {}
    curr_ha = curr_snapshot.get("haproxy") or {}
    if not events and curr_ha.get("status") == "online" and prev_ha.get("status") == "online":
        w_delta = (curr_ha.get("write", {}).get("total_conn", 0) or 0) - (
            prev_ha.get("write", {}).get("total_conn", 0) or 0
        )
        if w_delta > 0:
            events.append(
                {
                    "source": "haproxy_delta",
                    "kind": "write",
                    "target": "primary",
                    "label": f"HAProxy :5433 +{w_delta} write conn",
                }
            )
        prev_srvs = {
            s["name"]: s.get("total_conn", 0)
            for s in prev_ha.get("read", {}).get("servers", [])
        }
        for srv in curr_ha.get("read", {}).get("servers", []):
            r_delta = srv.get("total_conn", 0) - prev_srvs.get(srv["name"], 0)
            if r_delta > 0:
                tgt = _classify_replica_target(srv["name"])
                events.append(
                    {
                        "source": "haproxy_delta",
                        "kind": "read",
                        "target": tgt,
                        "label": f"HAProxy :5434 +{r_delta} conn -> {srv['name']}",
                    }
                )

    # 3. Real Primary WAL progress -> WAL replication bus pulses for streaming subscribers
    prev_prim = (prev_snapshot.get("databases") or {}).get("primary") or {}
    curr_prim = (curr_snapshot.get("databases") or {}).get("primary") or {}
    prev_lsn = prev_prim.get("current_wal_lsn")
    curr_lsn = curr_prim.get("current_wal_lsn")
    if prev_lsn and curr_lsn and curr_lsn != prev_lsn:
        for sub in curr_prim.get("replication") or []:
            if (sub.get("state") or "").lower() == "streaming":
                tgt = _classify_replica_target(str(sub.get("application_name") or ""))
                events.append(
                    {
                        "source": "pg_wal",
                        "kind": "wal",
                        "target": tgt,
                        "label": f"WAL LSN {curr_lsn} -> {sub.get('application_name')}",
                    }
                )

    return events


@dataclass
class MonitorConfig:
    host: str = "127.0.0.1"
    port: int = 8050
    poll_interval_seconds: float = 2.0
    primary_dsn: str = ""
    replica_a_dsn: str = ""
    replica_b_dsn: str = ""
    haproxy_stats_url: str = ""
    haproxy_stats_user: str = ""
    haproxy_stats_password: str = ""
    fastapi_telemetry_url: str = ""
    verify_tls: bool = True
    node_agent_urls: dict[str, str] = field(default_factory=dict)
    benchmark_results_dir: Path = Path("benchmarks/results")

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> MonitorConfig:
        file_vars = load_dotenv_file(env_file) if env_file else {}

        def get(key: str, default: str = "") -> str:
            return os.environ.get(key, file_vars.get(key, default)).strip()

        verify_raw = get("MONITOR_VERIFY_TLS", "1").lower()
        return cls(
            host=get("MONITOR_HOST", "127.0.0.1") or "127.0.0.1",
            port=int(get("MONITOR_PORT", "8050") or "8050"),
            poll_interval_seconds=max(
                0.5, float(get("MONITOR_POLL_INTERVAL_SECONDS", "2.0") or "2.0")
            ),
            primary_dsn=get("PRIMARY_DSN", ""),
            replica_a_dsn=get("REPLICA_A_DSN", ""),
            replica_b_dsn=get("REPLICA_B_DSN", ""),
            haproxy_stats_url=get("HAPROXY_STATS_URL", ""),
            haproxy_stats_user=get("HAPROXY_STATS_USER", ""),
            haproxy_stats_password=get("HAPROXY_STATS_PASSWORD", ""),
            fastapi_telemetry_url=get("FASTAPI_TELEMETRY_URL", ""),
            verify_tls=verify_raw not in {"0", "false", "no", "off"},
            node_agent_urls=parse_node_agent_urls(get("NODE_AGENT_URLS", "")),
            benchmark_results_dir=Path(
                get("BENCHMARK_RESULTS_DIR", "benchmarks/results") or "benchmarks/results"
            ),
        )


def _fetch_url_text(
    url: str,
    timeout: float = 2.0,
    basic_auth: tuple[str, str] | None = None,
    verify_tls: bool = True,
) -> tuple[str | None, str | None]:
    headers = {"Accept": "application/json, text/plain, */*"}
    target_url = url
    auth_pair = basic_auth

    if "://" in url:
        parts = urlsplit(url)
        if parts.username is not None:
            auth_pair = (parts.username, parts.password or "")
            hostport = parts.hostname or ""
            if parts.port is not None:
                hostport = f"{hostport}:{parts.port}"
            target_url = urlunsplit((parts.scheme, hostport, parts.path, parts.query, parts.fragment))

    if auth_pair and (auth_pair[0] or auth_pair[1]):
        token = base64.b64encode(f"{auth_pair[0]}:{auth_pair[1]}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"

    ctx = None
    if not verify_tls and target_url.lower().startswith("https://"):
        ctx = ssl._create_unverified_context()  # noqa: S323 - opt-in for local LAN self-signed cert

    req = Request(target_url, headers=headers)
    try:
        with urlopen(req, timeout=timeout, context=ctx) as resp:  # noqa: S310 - local LAN / loopback URLs
            return resp.read().decode("utf-8", errors="replace"), None
    except HTTPError as exc:
        return None, f"HTTP {exc.code}: {exc.reason}"
    except (URLError, OSError, TimeoutError) as exc:
        return None, str(exc)


class LiveMonitorCollector:
    """Periodically polls configured nodes and stores a compact rolling snapshot in RAM."""

    def __init__(self, config: MonitorConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._seq = 0
        self._history: deque[dict[str, Any]] = deque(maxlen=120)
        self._recent_wire_events: deque[dict[str, Any]] = deque(maxlen=30)
        self._prev_snapshot: dict[str, Any] | None = None
        self._prev_xacts: dict[str, tuple[int, float]] = {}
        self._haproxy_read_window: deque[tuple[float, dict[str, int]]] = deque(maxlen=15)
        self._prev_haproxy_down: dict[str, bool] = {}
        self._seen_telemetry_ids: deque[str] = deque(maxlen=500)
        self._seen_telemetry_set: set[str] = set()
        self._latest: dict[str, Any] = self._build_initial_snapshot()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="monitor-poll")
        self._inflight: dict[str, Future[Any]] = {}
        self._local_sampler: Any = None
        try:
            from monitoring.node_agent import HostMetricsSampler

            self._local_sampler = HostMetricsSampler("monitor")
        except Exception:
            self._local_sampler = None

    def _build_initial_snapshot(self) -> dict[str, Any]:
        return {
            "snapshot_seq": 0,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "topology_mode": "waiting_for_nodes",
            "poll_interval_seconds": self.config.poll_interval_seconds,
            "collector_error": None,
            "psycopg_installed": psycopg is not None,
            "databases": {
                "primary": self._unconfigured_db("primary"),
                "replica_a": self._unconfigured_db("replica_a"),
                "replica_b": self._unconfigured_db("replica_b"),
            },
            "haproxy": {"status": "not_configured", "write": {}, "read": {"servers": []}},
            "telemetry": {
                "status": "not_configured",
                "recent": [],
                "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
            },
            "hosts": {},
            "wire_events": [],
            "recent_wire_events": [],
            "history": [],
        }

    @staticmethod
    def _unconfigured_db(role: str) -> dict[str, Any]:
        return {
            "role": role,
            "status": "not_configured",
            "error": None,
            "version": None,
            "database": None,
            "in_recovery": None,
            "server_addr": None,
            "current_wal_lsn": None,
            "active_connections": 0,
            "max_connections": None,
            "waiting_locks": [],
            "buffer_hit_ratio_pct": None,
            "tps": None,
            "xact_commit": 0,
            "xact_rollback": 0,
            "deadlocks": 0,
            "replication": [],
            "replication_slots": [],
            "subscriptions": [],
            "top_queries": [],
            "pg_stat_statements_status": "not_configured",
            "tables": [],
        }

    def _poll_postgres_node(self, role: str, raw_dsn: str) -> dict[str, Any]:
        if not raw_dsn:
            return self._unconfigured_db(role)
        if psycopg is None:
            out = self._unconfigured_db(role)
            out["status"] = "driver_missing"
            out["error"] = (
                "psycopg is not installed in this Python environment. "
                "Install with: pip install -r monitoring/requirements.txt"
            )
            return out

        dsn = normalize_readonly_dsn(raw_dsn)
        out = self._unconfigured_db(role)
        now_mono = time.monotonic()

        try:
            # Batch all read-only queries into a single read-only transaction (no autocommit TPS inflation)
            with psycopg.connect(dsn, row_factory=dict_row, autocommit=False) as conn:
                with conn.cursor() as cur:
                    # Post-connect guard: verify read-only session & non-superuser role
                    cur.execute(
                        """
                        SELECT
                            current_setting('transaction_read_only') = 'on' AS ro,
                            NOT r.rolsuper AS nosu
                        FROM pg_roles r
                        WHERE r.rolname = current_user
                        """
                    )
                    guard = cur.fetchone() or {}
                    if not (guard.get("ro") and guard.get("nosu")):
                        out["status"] = "unsafe_config"
                        out["error"] = (
                            "Refusing connection: session must have transaction_read_only=on "
                            "and a non-superuser role (use jc_monitor, not postgres)."
                        )
                        return out

                    cur.execute(
                        """
                        SELECT
                            version() AS version,
                            pg_is_in_recovery() AS in_recovery,
                            current_database() AS database,
                            inet_server_addr()::text AS server_addr,
                            current_setting('max_connections')::int AS max_connections
                        """
                    )
                    meta = cur.fetchone() or {}
                    out["status"] = "online"
                    out["version"] = meta.get("version")
                    out["in_recovery"] = meta.get("in_recovery")
                    out["database"] = meta.get("database")
                    out["server_addr"] = meta.get("server_addr")
                    out["max_connections"] = meta.get("max_connections")

                    # Database cache hit ratio, commits, rollbacks, deadlocks & TPS
                    cur.execute(
                        """
                        SELECT
                            numbackends,
                            xact_commit,
                            xact_rollback,
                            deadlocks,
                            xact_commit + xact_rollback AS total_xacts,
                            blks_hit,
                            blks_read
                        FROM pg_stat_database
                        WHERE datname = current_database()
                        """
                    )
                    db_stat = cur.fetchone() or {}
                    out["active_connections"] = int(db_stat.get("numbackends") or 0)
                    out["xact_commit"] = int(db_stat.get("xact_commit") or 0)
                    out["xact_rollback"] = int(db_stat.get("xact_rollback") or 0)
                    out["deadlocks"] = int(db_stat.get("deadlocks") or 0)
                    out["buffer_hit_ratio_pct"] = compute_buffer_hit_ratio(
                        db_stat.get("blks_hit") or 0,
                        db_stat.get("blks_read") or 0,
                    )
                    total_xacts = int(db_stat.get("total_xacts") or 0)
                    prev_x = self._prev_xacts.get(role)
                    if prev_x is not None:
                        # Subtract 2 commits per poll (fresh backend startup + read-only poll tx)
                        adjusted_xacts = max(prev_x[0], total_xacts - 2)
                        out["tps"] = compute_tps(prev_x[0], adjusted_xacts, now_mono - prev_x[1])
                    self._prev_xacts[role] = (total_xacts, now_mono)

                    # Active/waiting client queries & row locks (literals/comments masked in Python)
                    cur.execute(
                        """
                        SELECT
                            pid,
                            usename,
                            state,
                            wait_event_type,
                            wait_event,
                            ROUND(EXTRACT(EPOCH FROM (now() - query_start))::numeric * 1000, 1) AS duration_ms,
                            LEFT(query, 500) AS query_snippet
                        FROM pg_stat_activity
                        WHERE datname = current_database()
                          AND backend_type = 'client backend'
                          AND pid <> pg_backend_pid()
                          AND (wait_event_type = 'Lock' OR state = 'active')
                        ORDER BY (wait_event_type = 'Lock') DESC, query_start ASC
                        LIMIT 10
                        """
                    )
                    out["waiting_locks"] = [
                        {
                            "pid": r["pid"],
                            "user": r["usename"],
                            "state": r["state"],
                            "wait_event_type": r["wait_event_type"],
                            "wait_event": r["wait_event"],
                            "duration_ms": float(r["duration_ms"])
                            if r["duration_ms"] is not None
                            else 0.0,
                            "query": mask_sql_query(r["query_snippet"], 100),
                        }
                        for r in cur.fetchall()
                    ]

                    # Live Table Growth, Size, and Seq Scan vs Index Scan counts
                    cur.execute(
                        """
                        SELECT
                            relname AS table_name,
                            n_live_tup AS live_rows,
                            seq_scan,
                            idx_scan,
                            pg_total_relation_size(relid) AS total_bytes,
                            pg_relation_size(relid) AS table_bytes,
                            pg_indexes_size(relid) AS index_bytes
                        FROM pg_stat_user_tables
                        WHERE schemaname = 'public'
                        ORDER BY pg_total_relation_size(relid) DESC, relname ASC
                        """
                    )
                    out["tables"] = [
                        {
                            "table_name": r["table_name"],
                            "live_rows": int(r["live_rows"] or 0),
                            "seq_scan": int(r["seq_scan"] or 0),
                            "idx_scan": int(r["idx_scan"] or 0),
                            "total_mb": round((r["total_bytes"] or 0) / (1024 * 1024), 3),
                            "index_mb": round((r["index_bytes"] or 0) / (1024 * 1024), 3),
                        }
                        for r in cur.fetchall()
                    ]

                    # Primary-only WAL, replication lag, and slot retention
                    if role == "primary":
                        cur.execute("SELECT pg_current_wal_lsn()::text AS lsn")
                        lsn_row = cur.fetchone()
                        out["current_wal_lsn"] = lsn_row["lsn"] if lsn_row else None

                        cur.execute(
                            """
                            SELECT
                                application_name,
                                client_addr::text AS client_addr,
                                state,
                                replay_lsn::text AS replay_lsn,
                                pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn)::bigint AS replay_lag_bytes,
                                EXTRACT(EPOCH FROM replay_lag)::float * 1000.0 AS replay_lag_ms
                            FROM pg_stat_replication
                            ORDER BY application_name
                            """
                        )
                        out["replication"] = [
                            {
                                "application_name": r["application_name"],
                                "client_addr": r["client_addr"],
                                "state": r["state"],
                                "replay_lsn": r["replay_lsn"],
                                "replay_lag_bytes": int(r["replay_lag_bytes"])
                                if r["replay_lag_bytes"] is not None
                                else None,
                                "replay_lag_ms": round(float(r["replay_lag_ms"]), 2)
                                if r["replay_lag_ms"] is not None
                                else None,
                            }
                            for r in cur.fetchall()
                        ]

                        cur.execute(
                            """
                            SELECT
                                slot_name,
                                slot_type,
                                active,
                                restart_lsn::text AS restart_lsn,
                                confirmed_flush_lsn::text AS confirmed_flush_lsn,
                                pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)::bigint AS retained_wal_bytes,
                                wal_status,
                                safe_wal_size,
                                inactive_since::text AS inactive_since,
                                invalidation_reason
                            FROM pg_replication_slots
                            ORDER BY slot_name
                            """
                        )
                        out["replication_slots"] = [
                            {
                                "slot_name": r["slot_name"],
                                "slot_type": r["slot_type"],
                                "active": bool(r["active"]),
                                "restart_lsn": r["restart_lsn"],
                                "confirmed_flush_lsn": r["confirmed_flush_lsn"],
                                "retained_wal_bytes": int(r["retained_wal_bytes"])
                                if r["retained_wal_bytes"] is not None
                                else None,
                                "wal_status": r["wal_status"],
                                "safe_wal_size": int(r["safe_wal_size"])
                                if r["safe_wal_size"] is not None
                                else None,
                                "inactive_since": r["inactive_since"],
                                "invalidation_reason": r["invalidation_reason"],
                            }
                            for r in cur.fetchall()
                        ]

                        # Optional pg_stat_statements (SAVEPOINT keeps transaction clean if missing)
                        try:
                            cur.execute("SAVEPOINT opt_pgss")
                            cur.execute(
                                """
                                SELECT
                                    queryid::text AS queryid,
                                    calls,
                                    ROUND(mean_exec_time::numeric, 3) AS mean_ms,
                                    ROUND(total_exec_time::numeric, 2) AS total_ms,
                                    rows,
                                    shared_blks_hit,
                                    shared_blks_read,
                                    LEFT(query, 500) AS query_snippet
                                FROM pg_stat_statements
                                WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
                                  AND calls > 0
                                  AND query NOT ILIKE '%pg_stat_%'
                                  AND query NOT ILIKE '%pg_replication_slots%'
                                ORDER BY mean_exec_time DESC
                                LIMIT 8
                                """
                            )
                            out["top_queries"] = [
                                {
                                    "queryid": r["queryid"],
                                    "calls": int(r["calls"] or 0),
                                    "mean_ms": float(r["mean_ms"] or 0.0),
                                    "total_ms": float(r["total_ms"] or 0.0),
                                    "rows": int(r["rows"] or 0),
                                    "shared_blks_hit": int(r["shared_blks_hit"] or 0),
                                    "shared_blks_read": int(r["shared_blks_read"] or 0),
                                    "query": mask_sql_query(r["query_snippet"], 95),
                                }
                                for r in cur.fetchall()
                            ]
                            cur.execute("RELEASE SAVEPOINT opt_pgss")
                            out["pg_stat_statements_status"] = "enabled"
                        except Exception:
                            cur.execute("ROLLBACK TO SAVEPOINT opt_pgss")
                            out["pg_stat_statements_status"] = "not_enabled"
                    else:
                        # Replica subscriber status
                        try:
                            cur.execute("SAVEPOINT opt_sub")
                            cur.execute(
                                """
                                SELECT
                                    subname,
                                    pid,
                                    received_lsn::text AS received_lsn,
                                    latest_end_lsn::text AS latest_end_lsn,
                                    last_msg_receipt_time::text AS last_msg_receipt_time,
                                    latest_end_time::text AS latest_end_time
                                FROM pg_stat_subscription
                                ORDER BY subname
                                """
                            )
                            out["subscriptions"] = [dict(r) for r in cur.fetchall()]
                            cur.execute("RELEASE SAVEPOINT opt_sub")
                        except Exception:
                            cur.execute("ROLLBACK TO SAVEPOINT opt_sub")
                            out["subscriptions"] = []
                conn.rollback()
        except Exception as exc:
            out["status"] = "offline"
            out["error"] = str(exc)

        return out

    def _poll_haproxy(self) -> dict[str, Any]:
        if not self.config.haproxy_stats_url:
            return {"status": "not_configured", "write": {}, "read": {"servers": []}}
        auth = None
        if self.config.haproxy_stats_user or self.config.haproxy_stats_password:
            auth = (self.config.haproxy_stats_user, self.config.haproxy_stats_password)
        text, err = _fetch_url_text(self.config.haproxy_stats_url, timeout=2.0, basic_auth=auth)
        if err or text is None:
            return {
                "status": "offline",
                "error": err,
                "write": {},
                "read": {"servers": []},
            }
        return parse_haproxy_csv(text)

    def _poll_telemetry(self) -> dict[str, Any]:
        if not self.config.fastapi_telemetry_url:
            return {
                "status": "not_configured",
                "recent": [],
                "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
            }
        url = self.config.fastapi_telemetry_url
        t0 = time.monotonic()
        text, err = _fetch_url_text(url, timeout=2.0, verify_tls=self.config.verify_tls)
        probe_ms = round((time.monotonic() - t0) * 1000.0, 1)

        # If optional /api/v1/telemetry/recent is 404, honestly fall back to /api/v1/health
        if err and err.startswith("HTTP 404") and "/telemetry/" in url:
            parts = urlsplit(url)
            health_url = urlunsplit((parts.scheme, parts.netloc, "/api/v1/health", "", ""))
            t0 = time.monotonic()
            h_text, h_err = _fetch_url_text(health_url, timeout=2.0, verify_tls=self.config.verify_tls)
            probe_ms = round((time.monotonic() - t0) * 1000.0, 1)
            if not h_err and h_text is not None:
                try:
                    h_payload = json.loads(h_text)
                    if isinstance(h_payload, dict) and h_payload.get("status") == "ok":
                        return {
                            "status": "online",
                            "mode": "health_only",
                            "health_rtt_ms": probe_ms,
                            "recent": [],
                            "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
                        }
                except (ValueError, TypeError):
                    pass

        if err or text is None:
            return {
                "status": "offline",
                "error": err,
                "recent": [],
                "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
            }
        try:
            payload = json.loads(text)
            if isinstance(payload, dict) and payload.get("status") == "ok" and "events" not in payload:
                return {
                    "status": "online",
                    "mode": "health_only",
                    "health_rtt_ms": probe_ms,
                    "recent": [],
                    "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
                }
            if isinstance(payload, list):
                raw_items = payload
            elif isinstance(payload, dict) and isinstance(payload.get("events", []), list):
                raw_items = payload.get("events", [])
            else:
                raise TypeError(f"Expected JSON list or object with events list, got {type(payload).__name__}")
            items = [x for x in raw_items if isinstance(x, dict)]
            latencies = []
            for x in items:
                if x.get("db_ms") is not None:
                    try:
                        latencies.append(float(x["db_ms"]))
                    except (TypeError, ValueError):
                        pass
            return {
                "status": "online",
                "mode": "telemetry",
                "recent": items[-30:],
                "http_latency": compute_percentiles(latencies),
            }
        except (ValueError, TypeError) as exc:
            return {
                "status": "error",
                "error": str(exc),
                "recent": [],
                "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
            }

    def _poll_single_host(self, node_name: str, url: str) -> dict[str, Any]:
        text, err = _fetch_url_text(url, timeout=1.5)
        if err or text is None:
            return {"node": node_name, "status": "offline", "error": err}
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                return {
                    "node": node_name,
                    "status": "error",
                    "error": f"Expected JSON object, got {type(data).__name__}",
                }
            data["status"] = "online"
            return data
        except (ValueError, TypeError) as exc:
            return {"node": node_name, "status": "error", "error": str(exc)}

    def _finalize_hosts(self, hosts: dict[str, Any]) -> dict[str, Any]:
        # Always include real local psutil telemetry for Windows 2 (JC) if available
        if "monitor" not in hosts and self._local_sampler is not None:
            try:
                local_data = self._local_sampler.sample()
                if isinstance(local_data, dict):
                    local_data["status"] = "online"
                    hosts["monitor"] = local_data
            except Exception as exc:
                hosts["monitor"] = {"node": "monitor", "status": "error", "error": str(exc)}

        for expected in ("primary", "replica_a", "replica_b", "api"):
            hosts.setdefault(expected, {"node": expected, "status": "not_configured"})
        return hosts

    def _apply_haproxy_read_deltas(self, haproxy: dict[str, Any]) -> None:
        """Compute rolling 15s window delta read shares and clear window on server is_down change."""
        if haproxy.get("status") != "online":
            return
        servers = (haproxy.get("read") or {}).get("servers") or []
        prev_servers = (
            ((self._prev_snapshot or {}).get("haproxy") or {}).get("read") or {}
        ).get("servers") or []
        prev_by_name = {
            str(s.get("name")): int(s.get("total_conn") or 0)
            for s in prev_servers
            if isinstance(s, dict)
        }

        curr_down = {str(s.get("name")): bool(s.get("is_down")) for s in servers}
        if self._prev_haproxy_down and curr_down != self._prev_haproxy_down:
            self._haproxy_read_window.clear()
        self._prev_haproxy_down = curr_down

        poll_deltas: dict[str, int] = {}
        for s in servers:
            name = str(s.get("name"))
            curr_tot = int(s.get("total_conn") or 0)
            prev_tot = prev_by_name.get(name, curr_tot)
            delta = max(0, curr_tot - prev_tot)
            s["delta_conn"] = delta
            poll_deltas[name] = delta

        now_mono = time.monotonic()
        self._haproxy_read_window.append((now_mono, poll_deltas))

        # Prune entries older than 15 seconds and always compute shares from the rolling window
        cutoff = now_mono - 15.0
        while self._haproxy_read_window and self._haproxy_read_window[0][0] < cutoff:
            self._haproxy_read_window.popleft()

        agg: dict[str, int] = {}
        for _, dmap in self._haproxy_read_window:
            for k, v in dmap.items():
                agg[k] = agg.get(k, 0) + v
        win_tot = sum(agg.values())
        haproxy["read"]["window_total_delta_conn"] = win_tot
        for s in servers:
            name = str(s.get("name"))
            s["window_share_pct"] = (
                round(100.0 * agg.get(name, 0) / win_tot, 1) if win_tot > 0 else None
            )

    def _submit_or_reuse(self, key: str, fn: Any, *args: Any) -> Future[Any]:
        """Submit poll task to long-lived executor without stacking duplicates on a hung node."""
        existing = self._inflight.get(key)
        if existing is not None and not existing.done():
            return existing
        fut = self._executor.submit(fn, *args)
        self._inflight[key] = fut
        return fut

    def poll_once(self, poll_timeout_seconds: float = 4.0) -> dict[str, Any]:
        # Poll all DBs, HAProxy, FastAPI telemetry, and host agents in parallel with hard wait bound
        futs: dict[str, Future[Any]] = {
            "db:primary": self._submit_or_reuse(
                "db:primary", self._poll_postgres_node, "primary", self.config.primary_dsn
            ),
            "db:replica_a": self._submit_or_reuse(
                "db:replica_a", self._poll_postgres_node, "replica_a", self.config.replica_a_dsn
            ),
            "db:replica_b": self._submit_or_reuse(
                "db:replica_b", self._poll_postgres_node, "replica_b", self.config.replica_b_dsn
            ),
            "haproxy": self._submit_or_reuse("haproxy", self._poll_haproxy),
            "telemetry": self._submit_or_reuse("telemetry", self._poll_telemetry),
        }
        for name, url in self.config.node_agent_urls.items():
            futs[f"host:{name}"] = self._submit_or_reuse(
                f"host:{name}", self._poll_single_host, name, url
            )

        done, _ = wait(futs.values(), timeout=poll_timeout_seconds)

        def _resolve_db(role: str) -> dict[str, Any]:
            fut = futs[f"db:{role}"]
            if fut not in done:
                out = self._unconfigured_db(role)
                out["status"] = "timeout"
                out["error"] = f"Poll timed out after {poll_timeout_seconds:.1f}s (half-open connection or hung node)"
                return out
            self._inflight.pop(f"db:{role}", None)
            try:
                return fut.result()
            except Exception as exc:
                out = self._unconfigured_db(role)
                out["status"] = "offline"
                out["error"] = str(exc)
                return out

        databases = {
            "primary": _resolve_db("primary"),
            "replica_a": _resolve_db("replica_a"),
            "replica_b": _resolve_db("replica_b"),
        }

        if futs["haproxy"] not in done:
            haproxy: dict[str, Any] = {
                "status": "timeout",
                "error": f"HAProxy stats timed out after {poll_timeout_seconds:.1f}s",
                "write": {},
                "read": {"servers": []},
            }
        else:
            self._inflight.pop("haproxy", None)
            try:
                haproxy = futs["haproxy"].result()
            except Exception as exc:
                haproxy = {"status": "error", "error": str(exc), "write": {}, "read": {"servers": []}}

        if futs["telemetry"] not in done:
            telemetry: dict[str, Any] = {
                "status": "timeout",
                "error": f"Telemetry timed out after {poll_timeout_seconds:.1f}s",
                "recent": [],
                "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
            }
        else:
            self._inflight.pop("telemetry", None)
            try:
                telemetry = futs["telemetry"].result()
            except Exception as exc:
                telemetry = {
                    "status": "error",
                    "error": str(exc),
                    "recent": [],
                    "http_latency": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "count": 0},
                }

        polled_hosts: dict[str, Any] = {}
        for name in self.config.node_agent_urls:
            key = f"host:{name}"
            fut = futs[key]
            if fut not in done:
                polled_hosts[name] = {
                    "node": name,
                    "status": "timeout",
                    "error": f"Host agent timed out after {poll_timeout_seconds:.1f}s",
                }
            else:
                self._inflight.pop(key, None)
                try:
                    polled_hosts[name] = fut.result()
                except Exception as exc:
                    polled_hosts[name] = {"node": name, "status": "error", "error": str(exc)}
        hosts = self._finalize_hosts(polled_hosts)

        online_replicas = sum(
            1 for r in ("replica_a", "replica_b") if databases[r]["status"] == "online"
        )
        if databases["primary"]["status"] == "online" and online_replicas > 0:
            topology_mode = f"distributed_primary_plus_{online_replicas}_replicas"
        elif databases["primary"]["status"] == "online":
            topology_mode = "single_primary"
        else:
            topology_mode = "waiting_for_nodes"

        snapshot: dict[str, Any] = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "topology_mode": topology_mode,
            "poll_interval_seconds": self.config.poll_interval_seconds,
            "collector_error": None,
            "psycopg_installed": psycopg is not None,
            "databases": databases,
            "haproxy": haproxy,
            "telemetry": telemetry,
            "hosts": hosts,
        }

        with self._lock:
            self._apply_haproxy_read_deltas(haproxy)
            self._seq += 1
            snapshot["snapshot_seq"] = self._seq
            raw_wire_events = compute_wire_events(
                self._prev_snapshot, snapshot, self._seen_telemetry_set
            )
            stamped_events: list[dict[str, Any]] = []
            for idx, ev in enumerate(raw_wire_events):
                stamped = {
                    **ev,
                    "event_id": f"{self._seq}-{idx}",
                    "ts": snapshot["timestamp_utc"],
                }
                stamped_events.append(stamped)
                self._recent_wire_events.append(stamped)

            # Keep seen_telemetry_set bounded
            for ev in telemetry.get("recent") or []:
                if not isinstance(ev, dict):
                    continue
                ev_id = str(ev.get("id") or "")
                if ev_id:
                    self._seen_telemetry_ids.append(ev_id)
            if len(self._seen_telemetry_set) > 600:
                self._seen_telemetry_set = set(self._seen_telemetry_ids)

            primary = databases["primary"]
            primary_host = hosts.get("primary") or {}
            orders_row = next(
                (t for t in primary.get("tables", []) if t["table_name"] == "pickup_orders"),
                None,
            )
            retained_wal = sum(
                int(s.get("retained_wal_bytes") or 0) for s in primary.get("replication_slots", [])
            )
            hosts_cpu = {
                name: info.get("cpu_pct")
                for name, info in hosts.items()
                if info.get("status") == "online" and info.get("cpu_pct") is not None
            }
            top_q_mean = (
                primary["top_queries"][0]["mean_ms"]
                if primary.get("top_queries")
                else None
            )
            http_p95 = (telemetry.get("http_latency") or {}).get("p95_ms")
            point = {
                "t": snapshot["timestamp_utc"],
                "primary_cpu_pct": primary_host.get("cpu_pct"),
                "replica_a_cpu_pct": (hosts.get("replica_a") or {}).get("cpu_pct"),
                "replica_b_cpu_pct": (hosts.get("replica_b") or {}).get("cpu_pct"),
                "hosts_cpu": hosts_cpu,
                "primary_tps": primary.get("tps"),
                "primary_hit_pct": primary.get("buffer_hit_ratio_pct"),
                "latency_ms": http_p95 if http_p95 is not None else top_q_mean,
                "locks_count": sum(
                    1 for lk in primary.get("waiting_locks", []) if lk.get("wait_event_type") == "Lock"
                ),
                "retained_wal_kb": round(retained_wal / 1024.0, 1),
                "pickup_orders_rows": orders_row["live_rows"] if orders_row else None,
            }
            self._history.append(point)
            snapshot["wire_events"] = stamped_events
            snapshot["recent_wire_events"] = list(self._recent_wire_events)
            snapshot["history"] = list(self._history)
            self._prev_snapshot = snapshot
            self._latest = snapshot
            return snapshot

    def latest_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._latest

    def load_saved_benchmarks(self) -> dict[str, Any]:
        """Load real exported Gate 3 JSON benchmark summaries (and auto-compare baseline vs indexed)."""
        results_dir = self.config.benchmark_results_dir
        if not results_dir.is_absolute():
            repo_root = Path(__file__).resolve().parents[1]
            results_dir = repo_root / results_dir
        if not results_dir.is_dir():
            return {"status": "empty", "runs": [], "comparison": None, "directory": str(results_dir)}
        runs: list[dict[str, Any]] = []
        baseline_data: dict[str, Any] | None = None
        indexed_data: dict[str, Any] | None = None
        for fp in sorted(results_dir.glob("*.json")):
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                runs.append({"file": fp.name, "data": data})
                if isinstance(data, dict) and data.get("scenarios"):
                    phase = str(data.get("phase") or "").lower()
                    if phase == "baseline":
                        baseline_data = data
                    elif phase == "indexed":
                        indexed_data = data
            except (OSError, ValueError) as exc:
                runs.append({"file": fp.name, "error": str(exc)})

        comparison = None
        if baseline_data is not None and indexed_data is not None:
            try:
                from benchmarks.run_sql_benchmarks import compare_benchmark_runs

                comparison = compare_benchmark_runs(baseline_data, indexed_data)
            except Exception:
                comparison = None

        return {
            "status": "loaded" if runs else "empty",
            "runs": runs,
            "comparison": comparison,
            "directory": str(results_dir),
        }

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.poll_once()
                except Exception as exc:  # pragma: no cover - verified via fault-injection test
                    with self._lock:
                        self._latest = {**self._latest, "collector_error": repr(exc)}
                self._stop_event.wait(self.config.poll_interval_seconds)

        self._thread = threading.Thread(target=_loop, name="monitor-collector", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._executor.shutdown(wait=False, cancel_futures=True)
