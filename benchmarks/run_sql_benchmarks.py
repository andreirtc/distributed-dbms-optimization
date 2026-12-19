"""Read-only Gate 3 SQL benchmark runner & EXPLAIN (ANALYZE, BUFFERS) comparator.

Owner: JC (@johncarloesquillo13-hash) — Windows 2 (JC)
Rules enforced (`AGENTS.md` Rules 7, 9, 11) and PR #32 review fixes:
  - Strictly read-only PostgreSQL sessions (`default_transaction_read_only=on`,
    `statement_timeout=60s`, `application_name=jc_gate3_bench`) with percent-encoded
    URI options (`quote_via=quote`, never `+`) so libpq parses every URL cleanly.
  - Connects with `autocommit=True` and `prepare_threshold=None` (no silent switch to
    generic server-side prepared plans mid-loop) and records `plan_cache_mode`.
  - Measures client round-trip timings BEFORE running `EXPLAIN (ANALYZE, BUFFERS)` and
    runs exact `SELECT count(*)` AFTER all timings so `first_run_ms` is genuinely the
    first execution of the query.
  - Captures `pg_stat_statements` before/after diffs (excluding cumulative noise) and
    multiplies `rows_removed_by_filter` by `Actual Loops`.
  - Strict Before/After comparator checks row counts, parameters, `cache_state`,
    `server_addr`, planner settings, `prepare_threshold`, baseline unindexed control
    + Alembic revision bump, iteration counts, missing scenarios, zero-row results,
    and expected index usage (`--strict` fails on any warning).

Usage:
  python benchmarks/run_sql_benchmarks.py run --dry-run
  python benchmarks/run_sql_benchmarks.py run --phase baseline --iterations 20
  python benchmarks/run_sql_benchmarks.py compare benchmarks/results/baseline.json benchmarks/results/indexed.json --strict
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - verified by unit tests / dry-run
    psycopg = None
    dict_row = None


DEFAULT_AS_OF = "2026-11-30T23:59:59+08:00"
DEFAULT_BRANCH = "sta-mesa"
DEFAULT_USER_ID = "11111111-1111-4111-8111-000000000001"
DEFAULT_CURSOR_CREATED_AT = "2026-11-15T12:00:00+08:00"
DEFAULT_CURSOR_ORDER_ID = "ffffffff-ffff-4fff-bfff-ffffffffffff"
DEFAULT_PRODUCT = "croissant"
DEFAULT_CATEGORY = "coffee"
DEFAULT_STATEMENT_TIMEOUT = "60s"
DEFAULT_APPLICATION_NAME = "jc_gate3_bench"
DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_ENV_FILE = Path(__file__).resolve().parent / ".env"

OPTION_B_COUNT_TABLES = (
    "users",
    "branches",
    "products",
    "branch_stock",
    "pickup_orders",
    "order_items",
)

CATALOG_QUERY_MARKERS = (
    "pg_stat_statements",
    "pg_stat_user_tables",
    "pg_indexes",
    "pg_class",
    "alembic_version",
    "current_setting(",
    "inet_server_addr()",
    "select count(*) as c from",
)


@dataclass(frozen=True)
class BenchmarkScenario:
    key: str
    title: str
    expected_baseline: str
    expected_index: str
    expected_index_names: tuple[str, ...]
    sql: str


# Kept 1:1 with benchmarks/sql/workloads.sql (using psycopg named parameters)
SCENARIOS: tuple[BenchmarkScenario, ...] = (
    BenchmarkScenario(
        key="order_history_user",
        title="Scenario 1a: Customer Order History Page 1 (GET /api/v1/me/orders)",
        expected_baseline="Seq Scan / Parallel Seq Scan on pickup_orders + Sort",
        expected_index="idx_pickup_orders_user_created_id (user_id, created_at DESC, order_id DESC WHERE user_id IS NOT NULL)",
        expected_index_names=("idx_pickup_orders_user_created_id",),
        sql="""
SELECT
    po.order_id,
    po.branch_code,
    b.name AS branch_name,
    po.pickup_at,
    po.total_cents,
    po.is_synthetic,
    po.created_at
FROM pickup_orders AS po
JOIN branches AS b
    ON b.branch_code = po.branch_code
WHERE po.user_id = %(target_user_id)s::uuid
ORDER BY po.created_at DESC, po.order_id DESC
LIMIT 20
""".strip(),
    ),
    BenchmarkScenario(
        key="order_history_user_page2",
        title="Scenario 1b: Customer Order History Page 2 Keyset Cursor (GET /api/v1/me/orders?cursor=...)",
        expected_baseline="Seq Scan / Parallel Seq Scan on pickup_orders + Sort",
        expected_index="idx_pickup_orders_user_created_id (exercises full (user_id, created_at DESC, order_id DESC) key)",
        expected_index_names=("idx_pickup_orders_user_created_id",),
        sql="""
SELECT
    po.order_id,
    po.branch_code,
    b.name AS branch_name,
    po.pickup_at,
    po.total_cents,
    po.is_synthetic,
    po.created_at
FROM pickup_orders AS po
JOIN branches AS b
    ON b.branch_code = po.branch_code
WHERE po.user_id = %(target_user_id)s::uuid
  AND (po.created_at, po.order_id) < (%(cursor_created_at)s::timestamptz, %(cursor_order_id)s::uuid)
ORDER BY po.created_at DESC, po.order_id DESC
LIMIT 20
""".strip(),
    ),
    BenchmarkScenario(
        key="branch_recent_orders",
        title="Scenario 2: Branch 30-Day Recent Orders (Issue #22 Acts 2-3 Hero Query)",
        expected_baseline="Parallel Seq Scan on pickup_orders + Sort",
        expected_index="idx_pickup_orders_branch_created (branch_code, created_at DESC)",
        expected_index_names=("idx_pickup_orders_branch_created",),
        sql="""
SELECT
    po.order_id,
    po.branch_code,
    b.name AS branch_name,
    po.user_id,
    po.pickup_at,
    po.total_cents,
    po.is_synthetic,
    po.created_at
FROM pickup_orders AS po
JOIN branches AS b
    ON b.branch_code = po.branch_code
WHERE po.branch_code = %(target_branch)s
  AND po.created_at >= (%(as_of)s::timestamptz - INTERVAL '30 days')
  AND po.created_at <= %(as_of)s::timestamptz
ORDER BY po.created_at DESC
LIMIT 50
""".strip(),
    ),
    BenchmarkScenario(
        key="branch_sales_revenue",
        title="Scenario 3: Fixed-Window Branch Sales & Revenue Aggregation (Selectivity Tradeoff)",
        expected_baseline="Parallel Seq Scan + Hash Join / Hash Aggregate",
        expected_index="Honest selectivity case: broad 30-day branch aggregation may still prefer Hash Join / Seq Scan over index",
        expected_index_names=(),
        sql="""
SELECT
    p.category,
    p.product_slug,
    p.name AS product_name,
    SUM(oi.quantity) AS units_sold,
    SUM(oi.quantity::bigint * oi.unit_price_cents::bigint) AS revenue_cents
FROM pickup_orders AS po
JOIN order_items AS oi
    ON oi.order_id = po.order_id
JOIN products AS p
    ON p.product_slug = oi.product_slug
WHERE po.branch_code = %(target_branch)s
  AND po.created_at >= (%(as_of)s::timestamptz - INTERVAL '30 days')
  AND po.created_at <= %(as_of)s::timestamptz
GROUP BY p.category, p.product_slug, p.name
ORDER BY revenue_cents DESC, units_sold DESC
""".strip(),
    ),
    BenchmarkScenario(
        key="product_sales_analytics",
        title="Scenario 4: Product-Level Sales Analytics Across Branches (order_items)",
        expected_baseline="Parallel Seq Scan / Seq Scan on order_items",
        expected_index="idx_order_items_product_slug (or covering idx_order_items_product_covering)",
        expected_index_names=("idx_order_items_product_slug", "idx_order_items_product_covering"),
        sql="""
SELECT
    po.branch_code,
    COUNT(DISTINCT oi.order_id) AS order_count,
    SUM(oi.quantity) AS units_sold,
    SUM(oi.quantity::bigint * oi.unit_price_cents::bigint) AS revenue_cents
FROM order_items AS oi
JOIN pickup_orders AS po
    ON po.order_id = oi.order_id
WHERE oi.product_slug = %(target_product)s
  AND po.created_at >= (%(as_of)s::timestamptz - INTERVAL '30 days')
  AND po.created_at <= %(as_of)s::timestamptz
GROUP BY po.branch_code
ORDER BY revenue_cents DESC, po.branch_code ASC
""".strip(),
    ),
    BenchmarkScenario(
        key="branch_stock_category",
        title="Scenario 5: Branch Stock Availability & Category Filter (Read-Replica Path)",
        expected_baseline="Small-table Join + Shared Buffer Hit Check (120 products / 360 stock)",
        expected_index="Existing PKs (products.product_slug, branch_stock PK); Gate 4 Replica Read Split",
        expected_index_names=(),
        sql="""
SELECT
    p.category,
    p.product_slug,
    p.name AS product_name,
    p.price_cents,
    bs.quantity AS branch_stock_qty,
    p.options_json
FROM products AS p
JOIN branch_stock AS bs
    ON bs.product_slug = p.product_slug
   AND bs.branch_code = %(target_branch)s
WHERE p.category = %(target_category)s
  AND bs.quantity > 0
ORDER BY p.position ASC
""".strip(),
    ),
)

SCENARIO_MAP: dict[str, BenchmarkScenario] = {s.key: s for s in SCENARIOS}

SCENARIO_SHORT_LABELS: dict[str, str] = {
    "order_history_user": "1a. My Orders (Page 1)",
    "order_history_user_page2": "1b. My Orders (Page 2)",
    "branch_recent_orders": "2. Branch Recent 50 Orders",
    "branch_sales_revenue": "3. Branch 30d Revenue",
    "product_sales_analytics": "4. Product Sales by Branch",
    "branch_stock_category": "5. Branch Stock (Small)",
}


def format_run_summary_table(result: dict[str, Any]) -> str:
    """Format a clean, zero-wrap summary table for on-camera benchmark demos."""
    meta = result.get("metadata") or {}
    counts = meta.get("table_row_counts") or meta.get("table_row_estimates") or {}
    phase = str(result.get("phase") or "run").upper()
    rev = meta.get("alembic_revision") or "unknown"
    server = meta.get("server_addr") or "unknown"
    orders = counts.get("pickup_orders")
    items = counts.get("order_items")
    orders_txt = f"{int(orders):,}" if isinstance(orders, int) else "?"
    items_txt = f"{int(items):,}" if isinstance(items, int) else "?"

    rows_data: list[tuple[str, str, str, str, str]] = []
    for sc in result.get("scenarios") or []:
        ex = sc.get("explain") or {}
        tm = sc.get("timings") or {}
        key = str(sc.get("key") or "")
        label = SCENARIO_SHORT_LABELS.get(key, key)
        exec_ms = f"{float(ex.get('execution_time_ms') or 0.0):.2f}"
        rtt_ms = f"{float(tm.get('warm_median_ms') or 0.0):.2f}"
        blocks = f"{int(ex.get('total_shared_blocks') or 0):,}"
        scans = ex.get("scan_nodes") or []
        primary_scan = str(scans[0]) if scans else str(ex.get("root_node_type") or "--")
        rows_data.append((label, exec_ms, rtt_ms, blocks, primary_scan))

    headers = ("Query Scenario", "DB Exec (ms)", "Client RTT (ms)", "8KB Pages", "PostgreSQL Scan Plan")
    widths = [
        max(len(headers[i]), *(len(r[i]) for r in rows_data)) if rows_data else len(headers[i])
        for i in range(5)
    ]

    def _fmt(vals: tuple[str, str, str, str, str]) -> str:
        return (
            f"  {vals[0]:<{widths[0]}}  "
            f"{vals[1]:>{widths[1]}}  "
            f"{vals[2]:>{widths[2]}}  "
            f"{vals[3]:>{widths[3]}}  "
            f"{vals[4]:<{widths[4]}}"
        )

    rule_len = sum(widths) + 8
    header_line = (
        f"  GATE 3 SQL BENCHMARK — {phase} "
        f"(Alembic {rev} | Server {server} | {orders_txt} Orders | {items_txt} Items)"
    )
    lines = [
        "",
        header_line,
        "  " + ("=" * rule_len),
        _fmt(headers),
        "  " + "  ".join("-" * w for w in widths),
    ]
    for r in rows_data:
        lines.append(_fmt(r))
    lines.append("")
    return "\n".join(lines)


def format_comparison_table(report: dict[str, Any]) -> str:
    """Format a clean, zero-wrap Before vs. After table for Clip 3C terminal demos."""
    counts = report.get("table_row_counts") or {}
    orders = counts.get("pickup_orders")
    items = counts.get("order_items")
    orders_txt = f"{int(orders):,}" if isinstance(orders, int) else "?"
    items_txt = f"{int(items):,}" if isinstance(items, int) else "?"
    b_rev = report.get("baseline_revision") or "unknown"
    o_rev = report.get("optimized_revision") or "unknown"
    server = report.get("server_addr") or "unknown"

    rows_data: list[tuple[str, str, str, str, str, str, str]] = []
    for row in report.get("comparisons") or []:
        key = str(row.get("key") or "")
        label = SCENARIO_SHORT_LABELS.get(key, str(row.get("title") or key))
        b_rtt = f"{float(row.get('client_rtt_warm_median_before_ms') or 0.0):.2f}"
        o_rtt = f"{float(row.get('client_rtt_warm_median_after_ms') or 0.0):.2f}"
        speed = f"{row['speedup_x']:.2f}x" if row.get("speedup_x") is not None else "--"
        b_ex = float(row.get("explain_server_exec_before_ms") or 0.0)
        o_ex = float(row.get("explain_server_exec_after_ms") or 0.0)
        exec_delta = f"{b_ex:.2f} -> {o_ex:.2f}"
        b_blk = int(row.get("total_shared_blocks_before") or 0)
        o_blk = int(row.get("total_shared_blocks_after") or 0)
        blk_delta = f"{b_blk:,} -> {o_blk:,}"
        raw_after = str(row.get("plan_after") or "--")
        plan_after = raw_after.split(",")[0].strip()
        rows_data.append((label, b_rtt, o_rtt, speed, exec_delta, blk_delta, plan_after))

    headers = (
        "Query Scenario",
        "Base ms",
        "Opt ms",
        "Speedup",
        "DB Exec (ms)",
        "8KB Pages",
        "Plan After",
    )
    widths = [
        max(len(headers[i]), *(len(r[i]) for r in rows_data)) if rows_data else len(headers[i])
        for i in range(7)
    ]

    def _fmt(vals: tuple[str, str, str, str, str, str, str]) -> str:
        return (
            f"  {vals[0]:<{widths[0]}}  "
            f"{vals[1]:>{widths[1]}}  "
            f"{vals[2]:>{widths[2]}}  "
            f"{vals[3]:>{widths[3]}}  "
            f"{vals[4]:>{widths[4]}}  "
            f"{vals[5]:>{widths[5]}}  "
            f"{vals[6]:<{widths[6]}}"
        )

    rule_len = sum(widths) + 12
    lines = [
        "",
        f"  ACT 3C — BEFORE vs. AFTER (Alembic {b_rev} -> {o_rev} | Server {server} | {orders_txt} Orders | {items_txt} Items)",
        "  " + ("=" * rule_len),
    ]
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("  VALIDATION WARNINGS:")
        for w in warnings:
            lines.append(f"    - {w}")
        lines.append("")
    lines.append(_fmt(headers))
    lines.append("  " + "  ".join("-" * w for w in widths))
    for r in rows_data:
        lines.append(_fmt(r))
    lines.append("")
    lines.append(f"  Status: {len(warnings)} warnings")
    lines.append("")
    return "\n".join(lines)


def load_dotenv_file(path: Path) -> dict[str, str]:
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


GATE3_INDEX_NAMES: frozenset[str] = frozenset(
    {
        "idx_pickup_orders_branch_created",
        "idx_pickup_orders_user_created_id",
        "idx_order_items_product_slug",
        "idx_order_items_product_covering",
    }
)


def _merge_session_options(
    existing_opts: str,
    statement_timeout: str = DEFAULT_STATEMENT_TIMEOUT,
    plan_cache_mode: str | None = None,
) -> str:
    """Enforce read-only & timeout options so caller-provided DSN options can never disable them."""
    opts = existing_opts.strip()
    required = [
        ("default_transaction_read_only", "on"),
    ]
    if statement_timeout:
        required.append(("statement_timeout", statement_timeout))
    if plan_cache_mode:
        required.append(("plan_cache_mode", plan_cache_mode))
    for param, value in required:
        pattern = re.compile(
            rf"(?:^|\s)(?:-c\s*|--){re.escape(param)}=((?:\\.|[^\s])+)",
            flags=re.IGNORECASE,
        )
        for match in pattern.finditer(opts):
            prev_val = match.group(1)
            if prev_val.lower() != value.lower():
                print(
                    f"WARNING: Overriding DSN option '{param}={prev_val}' with '{param}={value}'.",
                    file=sys.stderr,
                )
        # Strip any prior -c/-- setting for this parameter (preserving escaped spaces), then append enforced value last
        opts = pattern.sub("", opts).strip()
        opts = f"{opts} -c {param}={value}".strip()
    return opts


def normalize_readonly_dsn(
    dsn: str | None,
    statement_timeout: str = DEFAULT_STATEMENT_TIMEOUT,
    application_name: str = DEFAULT_APPLICATION_NAME,
    plan_cache_mode: str | None = None,
) -> str:
    """Normalize SQLAlchemy/libpq DSN and force a read-only PostgreSQL session.

    Uses RFC-3986 percent-encoding (`quote_via=quote`, so spaces become `%20`, never `+`)
    for URI DSNs because libpq rejects `+` inside the `options` parameter.
    """
    cleaned = (dsn or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("postgresql+psycopg://"):
        cleaned = "postgresql://" + cleaned[len("postgresql+psycopg://") :]
    elif cleaned.startswith("postgres+psycopg://"):
        cleaned = "postgres://" + cleaned[len("postgres+psycopg://") :]

    if "://" in cleaned:
        parts = urlsplit(cleaned)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["options"] = _merge_session_options(
            query.get("options", ""),
            statement_timeout=statement_timeout,
            plan_cache_mode=plan_cache_mode,
        )
        if application_name:
            query.setdefault("application_name", application_name)
        query.setdefault("connect_timeout", "5")
        encoded_query = urlencode(query, quote_via=quote)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, encoded_query, parts.fragment))

    # Key=value libpq string: prefer psycopg.conninfo.make_conninfo when available
    if psycopg is not None:
        from psycopg import conninfo

        parsed = conninfo.conninfo_to_dict(cleaned)
        parsed["options"] = _merge_session_options(
            str(parsed.get("options") or ""),
            statement_timeout=statement_timeout,
            plan_cache_mode=plan_cache_mode,
        )
        if application_name:
            parsed.setdefault("application_name", application_name)
        parsed.setdefault("connect_timeout", "5")
        return conninfo.make_conninfo(**parsed)

    merged_opts = _merge_session_options(
        "",
        statement_timeout=statement_timeout,
        plan_cache_mode=plan_cache_mode,
    )
    if "default_transaction_read_only=on" not in cleaned:
        cleaned = f"{cleaned} options='{merged_opts}'"
    if application_name and "application_name=" not in cleaned:
        cleaned = f"{cleaned} application_name={application_name}"
    if "connect_timeout=" not in cleaned:
        cleaned = f"{cleaned} connect_timeout=5"
    return cleaned


def redact_dsn(dsn: str) -> str:
    """Strip any password before storing metadata or printing errors."""
    if not dsn:
        return "(not set)"
    if "://" not in dsn:
        return "(libpq key=value DSN)"
    parts = urlsplit(dsn)
    if parts.password is None:
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    user = parts.username or ""
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    auth = f"{user}:***@" if user else "***@"
    return urlunsplit((parts.scheme, f"{auth}{host}{port}", parts.path, "", ""))


def _collect_plan_nodes(node: dict[str, Any], out: list[dict[str, Any]]) -> None:
    out.append(node)
    for child in node.get("Plans") or []:
        if isinstance(child, dict):
            _collect_plan_nodes(child, out)


def parse_explain_json(explain_payload: Any) -> dict[str, Any]:
    """Extract scan nodes, indexes used, server timings, loop-adjusted filter counts, and buffers."""
    if isinstance(explain_payload, str):
        explain_payload = json.loads(explain_payload)
    if not isinstance(explain_payload, list) or not explain_payload:
        raise ValueError("Expected non-empty EXPLAIN (FORMAT JSON) array.")

    top = explain_payload[0]
    root = top.get("Plan") or {}
    nodes: list[dict[str, Any]] = []
    _collect_plan_nodes(root, nodes)

    scan_nodes: list[str] = []
    indexes_used: list[str] = []
    rows_removed = 0
    for nd in nodes:
        ntype = str(nd.get("Node Type") or "")
        if nd.get("Parallel Aware") and not ntype.startswith("Parallel "):
            ntype = f"Parallel {ntype}"
        rel = nd.get("Relation Name")
        idx = nd.get("Index Name")
        if idx and str(idx) not in indexes_used:
            indexes_used.append(str(idx))
        if "Scan" in ntype:
            desc = f"{ntype} on {rel}" if rel else ntype
            if idx:
                desc = f"{desc} ({idx})"
            scan_nodes.append(desc)
        loops = max(1, int(nd.get("Actual Loops") or 1))
        rows_removed += (
            int(nd.get("Rows Removed by Filter") or 0)
            + int(nd.get("Rows Removed by Index Recheck") or 0)
        ) * loops

    shared_hit = int(root.get("Shared Hit Blocks") or 0)
    shared_read = int(root.get("Shared Read Blocks") or 0)
    total_shared = shared_hit + shared_read
    hit_ratio = round((shared_hit / total_shared) * 100.0, 2) if total_shared > 0 else None

    return {
        "root_node_type": root.get("Node Type"),
        "scan_nodes": scan_nodes,
        "indexes_used": indexes_used,
        "planning_time_ms": round(float(top.get("Planning Time") or 0.0), 3),
        "execution_time_ms": round(float(top.get("Execution Time") or 0.0), 3),
        "actual_rows": int(root.get("Actual Rows") or 0),
        "shared_hit_blocks": shared_hit,
        "shared_read_blocks": shared_read,
        "total_shared_blocks": total_shared,
        "buffer_hit_ratio_pct": hit_ratio,
        "temp_read_blocks": int(root.get("Temp Read Blocks") or 0),
        "temp_written_blocks": int(root.get("Temp Written Blocks") or 0),
        "rows_removed_by_filter": rows_removed,
    }


def _linear_percentile(sorted_vals: list[float], pct: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return round(sorted_vals[0], 3)
    pos = (pct / 100.0) * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(sorted_vals[lo], 3)
    frac = pos - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 3)


def summarize_timings(timings_ms: list[float]) -> dict[str, Any]:
    """Compute first-run and warm client round-trip stats including median and IQR."""
    if not timings_ms:
        raise ValueError("timings_ms must contain at least one timing.")
    all_vals = [round(float(v), 3) for v in timings_ms]
    first_run = all_vals[0]
    warm_sample = sorted(all_vals[1:] if len(all_vals) > 1 else all_vals)
    n = len(warm_sample)

    q1 = _linear_percentile(warm_sample, 25.0)
    median_ms = _linear_percentile(warm_sample, 50.0)
    q3 = _linear_percentile(warm_sample, 75.0)
    iqr_ms = round(q3 - q1, 3)

    def nearest_rank(p: float) -> float:
        idx = max(0, min(n - 1, math.ceil((p / 100.0) * n) - 1))
        return round(warm_sample[idx], 3)

    return {
        "timing_kind": "client_round_trip_ms",
        "iterations": len(all_vals),
        "first_run_ms": first_run,
        "warm_count": n,
        "warm_min_ms": warm_sample[0],
        "warm_q1_ms": q1,
        "warm_median_ms": median_ms,
        "warm_q3_ms": q3,
        "warm_iqr_ms": iqr_ms,
        "warm_mean_ms": round(sum(warm_sample) / n, 3),
        "warm_p95_ms": nearest_rank(95.0),
        "warm_p99_ms": nearest_rank(99.0),
        "warm_max_ms": warm_sample[-1],
        "raw_timings_ms": all_vals,
    }


def get_git_sha(repo_root: Path) -> str | None:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except OSError:
        return None
    return None


def collect_pre_run_metadata(cur: Any, prepare_threshold: Any = None) -> dict[str, Any]:
    """Collect lightweight catalog metadata BEFORE timings (zero full-table scans!)."""
    cur.execute(
        """
        SELECT
            version() AS version,
            current_database() AS database,
            current_user AS db_user,
            inet_server_addr()::text AS server_addr,
            pg_is_in_recovery() AS in_recovery,
            current_setting('transaction_read_only') AS transaction_read_only,
            current_setting('application_name') AS application_name,
            current_setting('statement_timeout') AS statement_timeout,
            current_setting('plan_cache_mode') AS plan_cache_mode,
            current_setting('max_parallel_workers_per_gather') AS max_parallel_workers_per_gather,
            current_setting('work_mem') AS work_mem,
            current_setting('shared_buffers') AS shared_buffers,
            current_setting('track_io_timing') AS track_io_timing
        """
    )
    info = dict(cur.fetchone() or {})
    if str(info.get("transaction_read_only") or "").lower() != "on":
        raise RuntimeError(
            "Refusing to run benchmarks: PostgreSQL session reported "
            f"transaction_read_only='{info.get('transaction_read_only')}' (expected 'on')."
        )

    alembic_rev = None
    try:
        cur.execute("SELECT version_num FROM alembic_version LIMIT 1")
        row = cur.fetchone()
        if row:
            alembic_rev = row["version_num"]
    except Exception:
        pass

    cur.execute(
        """
        SELECT
            c.relname AS table_name,
            GREATEST(c.reltuples::bigint, 0) AS reltuples_est,
            COALESCE(s.n_live_tup, 0)::bigint AS n_live_tup_est
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        LEFT JOIN pg_stat_user_tables AS s
            ON s.schemaname = n.nspname AND s.relname = c.relname
        WHERE n.nspname = 'public'
          AND c.relname = ANY(%(tables)s)
        ORDER BY c.relname
        """,
        {"tables": list(OPTION_B_COUNT_TABLES)},
    )
    estimates: dict[str, int] = {}
    for r in cur.fetchall():
        estimates[r["table_name"]] = int(r["n_live_tup_est"] or r["reltuples_est"] or 0)

    cur.execute(
        """
        SELECT tablename, indexname, indexdef
        FROM pg_indexes
        WHERE schemaname = 'public'
          AND tablename IN ('pickup_orders', 'order_items', 'users', 'branch_stock')
        ORDER BY tablename, indexname
        """
    )
    indexes = [dict(r) for r in cur.fetchall()]

    return {
        "postgresql_version": info.get("version"),
        "database": info.get("database"),
        "db_user": info.get("db_user"),
        "server_addr": info.get("server_addr"),
        "in_recovery": bool(info.get("in_recovery")),
        "transaction_read_only": info.get("transaction_read_only"),
        "application_name": info.get("application_name"),
        "statement_timeout": info.get("statement_timeout"),
        "prepare_threshold": prepare_threshold,
        "alembic_revision": alembic_rev,
        "planner_settings": {
            "plan_cache_mode": info.get("plan_cache_mode"),
            "max_parallel_workers_per_gather": info.get("max_parallel_workers_per_gather"),
            "work_mem": info.get("work_mem"),
            "shared_buffers": info.get("shared_buffers"),
            "track_io_timing": info.get("track_io_timing"),
        },
        "table_row_estimates": estimates,
        "table_row_counts": {},
        "indexes": indexes,
    }


def collect_exact_row_counts(cur: Any) -> dict[str, int]:
    """Run exact SELECT count(*) AFTER timings so baseline cold caches are never warmed."""
    counts: dict[str, int] = {}
    for tbl in OPTION_B_COUNT_TABLES:
        cur.execute(f"SELECT count(*) AS c FROM {tbl}")  # noqa: S608 - fixed allowlist
        counts[tbl] = int((cur.fetchone() or {}).get("c") or 0)
    return counts


def capture_pg_stat_statements_map(cur: Any) -> tuple[str, dict[str, dict[str, Any]]]:
    try:
        cur.execute(
            """
            SELECT
                queryid::text AS queryid,
                calls,
                total_exec_time::float8 AS total_ms,
                rows,
                shared_blks_hit,
                shared_blks_read,
                query AS full_query,
                LEFT(regexp_replace(query, '\\s+', ' ', 'g'), 120) AS query_snippet
            FROM pg_stat_statements
            WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
            """
        )
        snap: dict[str, dict[str, Any]] = {}
        for r in cur.fetchall():
            qid = str(r["queryid"])
            snap[qid] = {
                "queryid": qid,
                "calls": int(r["calls"] or 0),
                "total_ms": float(r["total_ms"] or 0.0),
                "rows": int(r["rows"] or 0),
                "shared_blks_hit": int(r["shared_blks_hit"] or 0),
                "shared_blks_read": int(r["shared_blks_read"] or 0),
                "full_query": str(r.get("full_query") or r.get("query_snippet") or ""),
                "query_snippet": str(r["query_snippet"] or ""),
            }
        return "enabled", snap
    except Exception:
        return "not_enabled_or_unavailable", {}


def diff_pg_stat_statements(
    before_map: dict[str, dict[str, Any]],
    after_map: dict[str, dict[str, Any]],
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Diff two pg_stat_statements snapshots so only queries executed during this run appear."""
    deltas: list[dict[str, Any]] = []
    for qid, after in after_map.items():
        snippet = after.get("query_snippet") or ""
        full_text = str(after.get("full_query") or snippet).lower()
        if any(marker in full_text for marker in CATALOG_QUERY_MARKERS):
            continue
        before = before_map.get(qid)
        d_calls = after["calls"] - (before["calls"] if before else 0)
        if d_calls <= 0:
            continue
        d_total = max(0.0, after["total_ms"] - (before["total_ms"] if before else 0.0))
        d_rows = max(0, after["rows"] - (before["rows"] if before else 0))
        d_hit = max(0, after["shared_blks_hit"] - (before["shared_blks_hit"] if before else 0))
        d_read = max(0, after["shared_blks_read"] - (before["shared_blks_read"] if before else 0))
        deltas.append(
            {
                "queryid": qid,
                "delta_calls": d_calls,
                "delta_mean_ms": round(d_total / d_calls, 3),
                "delta_total_ms": round(d_total, 2),
                "delta_rows": d_rows,
                "delta_shared_blks_hit": d_hit,
                "delta_shared_blks_read": d_read,
                "query_snippet": snippet,
            }
        )
    deltas.sort(key=lambda item: item["delta_total_ms"], reverse=True)
    return deltas[:limit]


def execute_benchmarks(
    dsn: str,
    phase: str,
    cache_state: str,
    iterations: int,
    params: dict[str, str],
    scenario_keys: list[str],
    capture_pgss: bool = True,
    statement_timeout: str = DEFAULT_STATEMENT_TIMEOUT,
    application_name: str = DEFAULT_APPLICATION_NAME,
    plan_cache_mode: str | None = None,
    skip_exact_counts: bool = False,
) -> dict[str, Any]:
    if psycopg is None:
        raise RuntimeError(
            "psycopg is not installed in this Python environment. "
            "Activate .venv or run: .\\.venv\\Scripts\\python.exe -m pip install psycopg[binary]"
        )
    if iterations < 1:
        raise ValueError("iterations must be >= 1.")

    ro_dsn = normalize_readonly_dsn(
        dsn,
        statement_timeout=statement_timeout,
        application_name=application_name,
        plan_cache_mode=plan_cache_mode,
    )
    repo_root = Path(__file__).resolve().parents[1]
    started_utc = datetime.now(timezone.utc).isoformat()
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{phase}"
    effective_params = dict(params)
    run_warnings: list[str] = []

    scenario_results: list[dict[str, Any]] = []
    # autocommit=True avoids holding an idle transaction open on Primary;
    # prepare_threshold=None guarantees timed iterations use the exact same non-prepared plan as EXPLAIN.
    with psycopg.connect(
        ro_dsn,
        row_factory=dict_row,
        autocommit=True,
        prepare_threshold=None,
    ) as conn:
        with conn.cursor() as cur:
            meta = collect_pre_run_metadata(
                cur, prepare_threshold=getattr(conn, "prepare_threshold", None)
            )

            pgss_status = "skipped"
            pgss_before: dict[str, dict[str, Any]] = {}
            if capture_pgss:
                pgss_status, pgss_before = capture_pg_stat_statements_map(cur)

            page1_last_cursor: tuple[str, str] | None = None
            requested_cursor_mode = effective_params.get("cursor_source", "auto_from_page1")
            if "order_history_user_page2" not in scenario_keys:
                actual_cursor_source = "not_used"
            else:
                actual_cursor_source = (
                    "explicit" if requested_cursor_mode == "explicit" else "default_fallback"
                )

            for key in scenario_keys:
                sc = SCENARIO_MAP[key]
                if key == "order_history_user_page2":
                    if requested_cursor_mode != "explicit" and page1_last_cursor is not None:
                        effective_params["cursor_created_at"] = page1_last_cursor[0]
                        effective_params["cursor_order_id"] = page1_last_cursor[1]
                        actual_cursor_source = "derived_from_page1"
                    elif requested_cursor_mode != "explicit":
                        actual_cursor_source = "default_fallback"

                # 1. Run timed client-RTT loop FIRST before EXPLAIN
                timings_ms: list[float] = []
                first_rows: list[dict[str, Any]] = []
                for idx in range(iterations):
                    t0 = time.perf_counter()
                    cur.execute(sc.sql, effective_params)
                    fetched = cur.fetchall()
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    timings_ms.append(elapsed_ms)
                    if idx == 0:
                        first_rows = fetched

                rows_returned = len(first_rows)
                if key == "order_history_user" and first_rows:
                    last_row = first_rows[-1]
                    created_val = last_row.get("created_at")
                    order_val = last_row.get("order_id")
                    if created_val is not None and order_val is not None:
                        iso_created = (
                            created_val.isoformat()
                            if hasattr(created_val, "isoformat")
                            else str(created_val)
                        )
                        page1_last_cursor = (iso_created, str(order_val))

                # 2. Capture EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) AFTER timed iterations on the exact same plan path
                cur.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sc.sql}", effective_params)
                plan_row = cur.fetchone() or {}
                raw_plan = plan_row.get("QUERY PLAN")
                explain_summary = parse_explain_json(raw_plan)

                if rows_returned == 0:
                    hint = ""
                    if key.startswith("order_history_user"):
                        hint = (
                            " (Note: generate_synthetic_orders.py only assigns orders to demo user "
                            "11111111-1111-4111-8111-000000000001 if schema/fixtures/sample_pickup_seed.sql "
                            "was loaded BEFORE the generator, or pass an existing --user-id.)"
                        )
                    run_warnings.append(f"Scenario '{key}' returned 0 rows.{hint}")

                scenario_results.append(
                    {
                        "key": sc.key,
                        "title": sc.title,
                        "expected_baseline": sc.expected_baseline,
                        "expected_index": sc.expected_index,
                        "expected_index_names": list(sc.expected_index_names),
                        "rows_returned": rows_returned,
                        "explain": explain_summary,
                        "timings": summarize_timings(timings_ms),
                    }
                )

            effective_params["cursor_source"] = actual_cursor_source

            pgss_diff: list[dict[str, Any]] = []
            if capture_pgss and pgss_status == "enabled":
                _, pgss_after = capture_pg_stat_statements_map(cur)
                pgss_diff = diff_pg_stat_statements(pgss_before, pgss_after)

            # 3. Exact row counts run LAST so full-table count(*) never warms caches before timing
            if not skip_exact_counts:
                meta["table_row_counts"] = collect_exact_row_counts(cur)
            else:
                meta["table_row_counts"] = dict(meta["table_row_estimates"])

    return {
        "run_id": run_id,
        "phase": phase,
        "cache_state": cache_state,
        "timestamp_utc": started_utc,
        "git_sha": get_git_sha(repo_root),
        "target_dsn_redacted": redact_dsn(ro_dsn),
        "parameters": effective_params,
        "metadata": meta,
        "warnings": run_warnings,
        "scenarios": scenario_results,
        "pg_stat_statements": {
            "status": pgss_status,
            "mode": "run_delta_diff",
            "top_queries": pgss_diff,
        },
    }


def compare_benchmark_runs(
    baseline: dict[str, Any], optimized: dict[str, Any]
) -> dict[str, Any]:
    """Build a strict, honest Before vs. After comparison report from two saved JSON runs."""
    warnings: list[str] = []
    b_meta = baseline.get("metadata") or {}
    o_meta = optimized.get("metadata") or {}

    b_rows = b_meta.get("table_row_counts") or {}
    o_rows = o_meta.get("table_row_counts") or {}
    if b_rows != o_rows:
        warnings.append(
            f"Dataset row-count mismatch: baseline={b_rows} vs optimized={o_rows}."
        )
    if baseline.get("parameters") != optimized.get("parameters"):
        warnings.append("Query parameters differ between baseline and optimized runs.")
    if baseline.get("cache_state") != optimized.get("cache_state"):
        warnings.append(
            f"Cache state mismatch: baseline='{baseline.get('cache_state')}' "
            f"vs optimized='{optimized.get('cache_state')}'."
        )
    if b_meta.get("server_addr") != o_meta.get("server_addr"):
        warnings.append(
            f"Target server_addr mismatch: baseline='{b_meta.get('server_addr')}' "
            f"vs optimized='{o_meta.get('server_addr')}' (do not mix Primary vs. Replica runs)."
        )
    if b_meta.get("planner_settings") != o_meta.get("planner_settings"):
        warnings.append(
            f"PostgreSQL planner_settings mismatch: baseline={b_meta.get('planner_settings')} "
            f"vs optimized={o_meta.get('planner_settings')}."
        )
    if b_meta.get("prepare_threshold") != o_meta.get("prepare_threshold"):
        warnings.append(
            f"psycopg prepare_threshold mismatch: baseline={b_meta.get('prepare_threshold')} "
            f"vs optimized={o_meta.get('prepare_threshold')}."
        )

    baseline_index_names = {
        str(idx.get("indexname") or "") for idx in (b_meta.get("indexes") or []) if isinstance(idx, dict)
    }
    leaked_gate3 = sorted(GATE3_INDEX_NAMES & baseline_index_names)
    if leaked_gate3:
        warnings.append(
            f"Baseline already has Gate 3 indexes {leaked_gate3}; not an unindexed control."
        )
    if b_meta.get("alembic_revision") == o_meta.get("alembic_revision"):
        warnings.append(
            f"Alembic revision unchanged ({b_meta.get('alembic_revision')}); "
            "indexes were not applied via Migration #2."
        )

    base_by_key = {s["key"]: s for s in baseline.get("scenarios") or []}
    opt_by_key = {s["key"]: s for s in optimized.get("scenarios") or []}

    missing_in_opt = [k for k in base_by_key if k not in opt_by_key]
    missing_in_base = [k for k in opt_by_key if k not in base_by_key]
    if missing_in_opt:
        warnings.append(f"Scenarios missing in optimized run: {', '.join(missing_in_opt)}.")
    if missing_in_base:
        warnings.append(f"Scenarios missing in baseline run: {', '.join(missing_in_base)}.")

    rows: list[dict[str, Any]] = []
    for key, b_sc in base_by_key.items():
        o_sc = opt_by_key.get(key)
        if not o_sc:
            continue

        b_iters = b_sc.get("timings", {}).get("iterations")
        o_iters = o_sc.get("timings", {}).get("iterations")
        if b_iters != o_iters:
            warnings.append(
                f"Scenario '{key}' iteration count mismatch: baseline={b_iters} vs optimized={o_iters}."
            )

        b_ret = b_sc.get("rows_returned")
        o_ret = o_sc.get("rows_returned")
        if b_ret == 0 or o_ret == 0:
            warnings.append(
                f"Scenario '{key}' returned 0 rows (baseline={b_ret}, optimized={o_ret}); "
                "empty-probe timings are not valid speedup proof."
            )

        expected_names_raw = o_sc.get("expected_index_names")
        if expected_names_raw is not None:
            expected_index_names = [str(x) for x in expected_names_raw if x]
        elif o_sc.get("expected_index_name"):
            expected_index_names = [str(o_sc["expected_index_name"])]
        elif key in SCENARIO_MAP:
            expected_index_names = list(SCENARIO_MAP[key].expected_index_names)
        else:
            expected_index_names = []

        used_after = o_sc.get("explain", {}).get("indexes_used") or []
        matched_expected = any(name in used_after for name in expected_index_names)
        if expected_index_names and not matched_expected:
            warnings.append(
                f"Scenario '{key}' optimized plan did not use any expected index "
                f"{expected_index_names} (used: {used_after or 'none'})."
            )

        b_med = float(b_sc["timings"]["warm_median_ms"])
        o_med = float(o_sc["timings"]["warm_median_ms"])
        b_iqr = b_sc["timings"].get("warm_iqr_ms")
        o_iqr = o_sc["timings"].get("warm_iqr_ms")
        b_p95 = float(b_sc["timings"]["warm_p95_ms"])
        o_p95 = float(o_sc["timings"]["warm_p95_ms"])
        speedup = round(b_med / o_med, 2) if o_med > 0 else None

        b_ex = b_sc.get("explain") or {}
        o_ex = o_sc.get("explain") or {}
        b_tot_blk = b_ex.get(
            "total_shared_blocks",
            int(b_ex.get("shared_hit_blocks") or 0) + int(b_ex.get("shared_read_blocks") or 0),
        )
        o_tot_blk = o_ex.get(
            "total_shared_blocks",
            int(o_ex.get("shared_hit_blocks") or 0) + int(o_ex.get("shared_read_blocks") or 0),
        )

        rows.append(
            {
                "key": key,
                "title": b_sc["title"],
                "rows_returned_before": b_ret,
                "rows_returned_after": o_ret,
                "expected_index_names": expected_index_names,
                "expected_index_used": matched_expected if expected_index_names else None,
                "plan_before": ", ".join(b_ex.get("scan_nodes") or [])
                or str(b_ex.get("root_node_type")),
                "plan_after": ", ".join(o_ex.get("scan_nodes") or [])
                or str(o_ex.get("root_node_type")),
                "explain_server_exec_before_ms": b_ex.get("execution_time_ms"),
                "explain_server_exec_after_ms": o_ex.get("execution_time_ms"),
                "client_rtt_warm_median_before_ms": b_med,
                "client_rtt_warm_median_after_ms": o_med,
                "client_rtt_warm_iqr_before_ms": b_iqr,
                "client_rtt_warm_iqr_after_ms": o_iqr,
                "client_rtt_warm_p95_before_ms": b_p95,
                "client_rtt_warm_p95_after_ms": o_p95,
                "speedup_x": speedup,
                "shared_read_before": b_ex.get("shared_read_blocks"),
                "shared_read_after": o_ex.get("shared_read_blocks"),
                "total_shared_blocks_before": b_tot_blk,
                "total_shared_blocks_after": o_tot_blk,
                "buffer_hit_before_pct": b_ex.get("buffer_hit_ratio_pct"),
                "buffer_hit_after_pct": o_ex.get("buffer_hit_ratio_pct"),
            }
        )

    return {
        "baseline_run_id": baseline.get("run_id"),
        "optimized_run_id": optimized.get("run_id"),
        "baseline_revision": b_meta.get("alembic_revision"),
        "optimized_revision": o_meta.get("alembic_revision"),
        "server_addr": o_meta.get("server_addr") or b_meta.get("server_addr"),
        "cache_state": o_meta.get("cache_state") or optimized.get("cache_state"),
        "table_row_counts": o_rows or b_rows,
        "warnings": warnings,
        "comparisons": rows,
    }


def format_comparison_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Gate 3 Before vs. After SQL Benchmark Report",
        "",
        f"- **Baseline run:** `{report.get('baseline_run_id')}` (Alembic `{report.get('baseline_revision')}`)",
        f"- **Optimized run:** `{report.get('optimized_run_id')}` (Alembic `{report.get('optimized_revision')}`)",
        f"- **Server:** `{report.get('server_addr')}` | **Cache state:** `{report.get('cache_state')}`",
        f"- **Row counts:** `{report.get('table_row_counts')}`",
        "",
    ]
    if report.get("warnings"):
        lines.append("> **Validation Warnings:**")
        for w in report["warnings"]:
            lines.append(f"> - {w}")
        lines.append("")

    lines.extend(
        [
            "| Scenario | Plan Before | Plan After | Client RTT Median (IQR) Before | Client RTT Median (IQR) After | EXPLAIN Server Exec (Before -> After) | Speedup | Total Shared Buffers (Before -> After) |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.get("comparisons") or []:
        sp = f"{row['speedup_x']}x" if row["speedup_x"] is not None else "--"
        iqr_b = f" (IQR {row['client_rtt_warm_iqr_before_ms']})" if row["client_rtt_warm_iqr_before_ms"] is not None else ""
        iqr_a = f" (IQR {row['client_rtt_warm_iqr_after_ms']})" if row["client_rtt_warm_iqr_after_ms"] is not None else ""
        lines.append(
            f"| {row['title']} | `{row['plan_before']}` | `{row['plan_after']}` | "
            f"{row['client_rtt_warm_median_before_ms']} ms{iqr_b} | "
            f"{row['client_rtt_warm_median_after_ms']} ms{iqr_a} | "
            f"{row['explain_server_exec_before_ms']} -> {row['explain_server_exec_after_ms']} ms | "
            f"**{sp}** | {row['total_shared_blocks_before']} -> {row['total_shared_blocks_after']} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only Gate 3 SQL benchmark runner & Before/After comparator (Windows 2 — JC)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run repeated client-RTT timings + EXPLAIN (ANALYZE, BUFFERS).")
    run_p.add_argument(
        "--env-file",
        default=str(DEFAULT_ENV_FILE),
        help="Optional local .env file (default: benchmarks/.env).",
    )
    run_p.add_argument("--dsn", default=None, help="PostgreSQL read-only DSN (overrides BENCHMARK_DSN).")
    run_p.add_argument(
        "--phase",
        default="baseline",
        choices=("baseline", "indexed", "distributed"),
        help="Benchmark phase label stored in JSON metadata.",
    )
    run_p.add_argument(
        "--cache-state",
        default="warm",
        choices=("warm", "service_restarted"),
        help="Honest cache state label (`service_restarted` clears shared_buffers, not Windows OS page cache).",
    )
    run_p.add_argument(
        "--iterations",
        type=int,
        default=10,
        help="Repeated SQL executions per scenario (recommend 20-30 for final Gate 3).",
    )
    run_p.add_argument("--as-of", default=None, help="Fixed ISO timestamp for 30-day window.")
    run_p.add_argument("--branch", default=None, help="Target branch_code (default: sta-mesa).")
    run_p.add_argument("--user-id", default=None, help="Target customer UUID.")
    run_p.add_argument(
        "--cursor-created-at",
        default=None,
        help="Optional fixed created_at cursor for Scenario 1b (defaults to page 1's last row when Scenario 1a runs).",
    )
    run_p.add_argument(
        "--cursor-order-id",
        default=None,
        help="Optional fixed order_id cursor tie-breaker for Scenario 1b.",
    )
    run_p.add_argument("--product", default=None, help="Target product_slug (default: croissant).")
    run_p.add_argument("--category", default=None, help="Target category (default: coffee).")
    run_p.add_argument(
        "--statement-timeout",
        default=DEFAULT_STATEMENT_TIMEOUT,
        help="PostgreSQL statement_timeout session option (default: 60s).",
    )
    run_p.add_argument(
        "--plan-cache-mode",
        default=None,
        choices=("auto", "force_custom_plan", "force_generic_plan"),
        help="Optional explicit PostgreSQL plan_cache_mode.",
    )
    run_p.add_argument(
        "--scenarios",
        nargs="+",
        choices=list(SCENARIO_MAP.keys()),
        default=list(SCENARIO_MAP.keys()),
        help="Subset of scenarios to run (default: all 6).",
    )
    run_p.add_argument(
        "--out",
        default=None,
        help="Output JSON path (default: benchmarks/results/<run_id>.json).",
    )
    run_p.add_argument("--no-pgss", action="store_true", help="Skip pg_stat_statements diff.")
    run_p.add_argument(
        "--skip-exact-counts",
        action="store_true",
        help="Use pg_stat_user_tables / pg_class estimates instead of post-run exact SELECT count(*).",
    )
    run_p.add_argument(
        "--fail-on-empty",
        action="store_true",
        help="Exit with code 1 if any benchmark scenario returns 0 rows.",
    )
    run_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print read-only configuration and SQL scenarios without connecting to PostgreSQL.",
    )

    cmp_p = sub.add_parser("compare", help="Compare a Baseline JSON summary against an Indexed JSON summary.")
    cmp_p.add_argument("baseline_json", help="Path to baseline run JSON.")
    cmp_p.add_argument("optimized_json", help="Path to indexed/optimized run JSON.")
    cmp_p.add_argument("--markdown-out", default=None, help="Optional Markdown file output path.")
    cmp_p.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero (1) if any validation warning is present (mismatched server/settings, 0 rows, missing index).",
    )

    show_p = sub.add_parser("show", help="Print the clean summary table from a saved benchmark JSON file.")
    show_p.add_argument("result_json", help="Path to a saved benchmark run JSON (e.g. benchmarks/results/baseline.json).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "show":
        data = json.loads(Path(args.result_json).read_text(encoding="utf-8"))
        print(format_run_summary_table(data))
        return 0

    if args.command == "compare":
        base = json.loads(Path(args.baseline_json).read_text(encoding="utf-8"))
        opt = json.loads(Path(args.optimized_json).read_text(encoding="utf-8"))
        report = compare_benchmark_runs(base, opt)
        md = format_comparison_markdown(report)
        print(format_comparison_table(report))
        if args.markdown_out:
            out_md = Path(args.markdown_out)
            out_md.parent.mkdir(parents=True, exist_ok=True)
            out_md.write_text(md, encoding="utf-8")
            print(f"Saved Markdown report to {out_md}")
        if args.strict and report["warnings"]:
            print(
                f"STRICT COMPARISON FAILED ({len(report['warnings'])} warning(s)).",
                file=sys.stderr,
            )
            return 1
        return 0

    file_env = load_dotenv_file(Path(args.env_file))

    def get_cfg(key: str, default: str) -> str:
        return os.environ.get(key, file_env.get(key, default)).strip() or default

    raw_dsn = (
        args.dsn
        or os.environ.get("BENCHMARK_DSN")
        or os.environ.get("DATABASE_URL")
        or file_env.get("BENCHMARK_DSN", "")
    )
    explicit_cursor = bool(args.cursor_created_at or args.cursor_order_id)
    params = {
        "as_of": args.as_of or get_cfg("BENCHMARK_AS_OF", DEFAULT_AS_OF),
        "target_branch": args.branch or get_cfg("BENCHMARK_BRANCH", DEFAULT_BRANCH),
        "target_user_id": args.user_id or get_cfg("BENCHMARK_USER_ID", DEFAULT_USER_ID),
        "cursor_created_at": args.cursor_created_at
        or get_cfg("BENCHMARK_CURSOR_CREATED_AT", DEFAULT_CURSOR_CREATED_AT),
        "cursor_order_id": args.cursor_order_id
        or get_cfg("BENCHMARK_CURSOR_ORDER_ID", DEFAULT_CURSOR_ORDER_ID),
        "cursor_source": "explicit" if explicit_cursor else "auto_from_page1",
        "target_product": args.product or get_cfg("BENCHMARK_PRODUCT", DEFAULT_PRODUCT),
        "target_category": args.category or get_cfg("BENCHMARK_CATEGORY", DEFAULT_CATEGORY),
    }

    if args.dry_run:
        ro_dsn = normalize_readonly_dsn(
            raw_dsn,
            statement_timeout=args.statement_timeout,
            plan_cache_mode=args.plan_cache_mode,
        )
        print(
            json.dumps(
                {
                    "mode": "dry_run",
                    "phase": args.phase,
                    "cache_state": args.cache_state,
                    "iterations": args.iterations,
                    "dsn_redacted": redact_dsn(ro_dsn),
                    "autocommit": True,
                    "prepare_threshold": None,
                    "session_options": _merge_session_options(
                        "",
                        statement_timeout=args.statement_timeout,
                        plan_cache_mode=args.plan_cache_mode,
                    ),
                    "application_name": DEFAULT_APPLICATION_NAME,
                    "parameters": params,
                    "scenarios": [
                        {
                            "key": k,
                            "title": SCENARIO_MAP[k].title,
                            "expected_baseline": SCENARIO_MAP[k].expected_baseline,
                            "expected_index": SCENARIO_MAP[k].expected_index,
                            "expected_index_names": list(SCENARIO_MAP[k].expected_index_names),
                        }
                        for k in args.scenarios
                    ],
                },
                indent=2,
            )
        )
        return 0

    if not raw_dsn:
        print(
            "Error: No PostgreSQL DSN configured. Pass --dsn or set BENCHMARK_DSN in benchmarks/.env.",
            file=sys.stderr,
        )
        return 2

    result = execute_benchmarks(
        dsn=raw_dsn,
        phase=args.phase,
        cache_state=args.cache_state,
        iterations=args.iterations,
        params=params,
        scenario_keys=args.scenarios,
        capture_pgss=not args.no_pgss,
        statement_timeout=args.statement_timeout,
        plan_cache_mode=args.plan_cache_mode,
        skip_exact_counts=args.skip_exact_counts,
    )

    out_path = Path(args.out) if args.out else (DEFAULT_RESULTS_DIR / f"{result['run_id']}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(f"Saved Gate 3 benchmark artifact: {out_path}")
    print(format_run_summary_table(result))
    if args.phase == "baseline":
        present_idx = sorted(
            GATE3_INDEX_NAMES
            & {
                str(idx.get("indexname") or "")
                for idx in (result.get("metadata", {}).get("indexes") or [])
                if isinstance(idx, dict)
            }
        )
        if present_idx:
            print(
                f"WARNING: Target DB already has Gate 3 indexes {present_idx}; "
                "this is NOT an unindexed baseline (expected Alembic 20261207_0001).",
                file=sys.stderr,
            )
    if result["warnings"]:
        for warn in result["warnings"]:
            print(f"WARNING: {warn}", file=sys.stderr)
        if args.fail_on_empty:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
