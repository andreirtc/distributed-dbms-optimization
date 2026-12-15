"""Read-only Gate 3 SQL benchmark runner & EXPLAIN (ANALYZE, BUFFERS) comparator.

Owner: JC (@johncarloesquillo13-hash) — Windows 2 (JC)
Rules enforced (`AGENTS.md` Rules 7, 9, 11):
  - Strictly read-only PostgreSQL sessions (`default_transaction_read_only=on`).
  - Zero fabricated metrics, zero `sleep()` delays, honest cold/warm cache labels.
  - Lightweight JSON summaries only (~5 KB); bulk datasets stay on Windows 3 (Michell).

Usage:
  python benchmarks/run_sql_benchmarks.py run --dry-run
  python benchmarks/run_sql_benchmarks.py run --phase baseline --iterations 20
  python benchmarks/run_sql_benchmarks.py compare benchmarks/results/baseline.json benchmarks/results/indexed.json
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - verified by unit tests / dry-run
    psycopg = None
    dict_row = None


DEFAULT_AS_OF = "2026-11-30T23:59:59+08:00"
DEFAULT_BRANCH = "sta-mesa"
DEFAULT_USER_ID = "11111111-1111-4111-8111-000000000001"
DEFAULT_PRODUCT = "croissant"
DEFAULT_CATEGORY = "coffee"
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


@dataclass(frozen=True)
class BenchmarkScenario:
    key: str
    title: str
    expected_baseline: str
    expected_index: str
    sql: str


# Kept 1:1 with benchmarks/sql/workloads.sql (using psycopg named parameters)
SCENARIOS: tuple[BenchmarkScenario, ...] = (
    BenchmarkScenario(
        key="order_history_user",
        title="Scenario 1: Customer Order History (GET /api/v1/me/orders keyset)",
        expected_baseline="Seq Scan / Parallel Seq Scan on pickup_orders + Sort",
        expected_index="idx_pickup_orders_user_created_id (user_id, created_at DESC, order_id DESC WHERE user_id IS NOT NULL)",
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
        key="branch_recent_orders",
        title="Scenario 2: Branch 30-Day Recent Orders (Issue #22 Acts 2-3 Hero Query)",
        expected_baseline="Parallel Seq Scan on pickup_orders + Sort",
        expected_index="idx_pickup_orders_branch_created (branch_code, created_at DESC)",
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
        title="Scenario 3: Fixed-Window Branch Sales & Revenue Aggregation",
        expected_baseline="Parallel Seq Scan + Hash Join / Hash Aggregate",
        expected_index="idx_pickup_orders_branch_created + order_items PK (order_id, line_number)",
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
        title="Scenario 4: Product-Level Sales Analytics Across Branches",
        expected_baseline="Parallel Seq Scan / Seq Scan on order_items",
        expected_index="idx_order_items_product_slug (product_slug)",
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


def normalize_readonly_dsn(dsn: str | None) -> str:
    """Normalize SQLAlchemy/libpq DSN and force a read-only PostgreSQL session."""
    cleaned = (dsn or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("postgresql+psycopg://"):
        cleaned = "postgresql://" + cleaned[len("postgresql+psycopg://") :]
    elif cleaned.startswith("postgres+psycopg://"):
        cleaned = "postgres://" + cleaned[len("postgres+psycopg://") :]

    ro_option = "-c default_transaction_read_only=on"
    if "://" in cleaned:
        parts = urlsplit(cleaned)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        existing_opts = query.get("options", "").strip()
        if "default_transaction_read_only=on" not in existing_opts:
            query["options"] = f"{existing_opts} {ro_option}".strip()
        query.setdefault("connect_timeout", "5")
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
        )

    if "default_transaction_read_only=on" not in cleaned:
        cleaned = f"{cleaned} options='{ro_option}'"
    if "connect_timeout=" not in cleaned:
        cleaned = f"{cleaned} connect_timeout=5"
    return cleaned


def redact_dsn(dsn: str) -> str:
    """Strip any password before storing metadata or printing errors."""
    if not dsn or "://" not in dsn:
        return "(libpq key=value DSN)"
    parts = urlsplit(dsn)
    if parts.password is None:
        return dsn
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
    """Extract scan nodes, indexes used, timings, and root buffer metrics from EXPLAIN JSON."""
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
        rel = nd.get("Relation Name")
        idx = nd.get("Index Name")
        if idx and idx not in indexes_used:
            indexes_used.append(str(idx))
        if "Scan" in ntype:
            desc = f"{ntype} on {rel}" if rel else ntype
            if idx:
                desc = f"{desc} ({idx})"
            scan_nodes.append(desc)
        rows_removed += int(nd.get("Rows Removed by Filter") or 0) + int(
            nd.get("Rows Removed by Index Recheck") or 0
        )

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
        "buffer_hit_ratio_pct": hit_ratio,
        "temp_read_blocks": int(root.get("Temp Read Blocks") or 0),
        "temp_written_blocks": int(root.get("Temp Written Blocks") or 0),
        "rows_removed_by_filter": rows_removed,
    }


def summarize_timings(timings_ms: list[float]) -> dict[str, Any]:
    """Compute cold first-run and warm-run distribution stats from real repeated timings."""
    if not timings_ms:
        raise ValueError("timings_ms must contain at least one timing.")
    all_vals = [round(float(v), 3) for v in timings_ms]
    cold_first = all_vals[0]
    warm_sample = sorted(all_vals[1:] if len(all_vals) > 1 else all_vals)
    n = len(warm_sample)

    def pct(p: float) -> float:
        idx = max(0, min(n - 1, math.ceil((p / 100.0) * n) - 1))
        return round(warm_sample[idx], 3)

    mid = n // 2
    median_ms = (
        warm_sample[mid]
        if n % 2 == 1
        else round((warm_sample[mid - 1] + warm_sample[mid]) / 2.0, 3)
    )

    return {
        "iterations": len(all_vals),
        "cold_first_ms": cold_first,
        "warm_count": n,
        "warm_min_ms": warm_sample[0],
        "warm_median_ms": median_ms,
        "warm_mean_ms": round(sum(warm_sample) / n, 3),
        "warm_p95_ms": pct(95),
        "warm_p99_ms": pct(99),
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


def collect_db_metadata(cur: Any) -> dict[str, Any]:
    """Collect read-only PostgreSQL metadata, planner settings, row counts, and indexes."""
    cur.execute(
        """
        SELECT
            version() AS version,
            current_database() AS database,
            current_user AS db_user,
            inet_server_addr()::text AS server_addr,
            pg_is_in_recovery() AS in_recovery,
            current_setting('transaction_read_only') AS transaction_read_only,
            current_setting('max_parallel_workers_per_gather') AS max_parallel_workers_per_gather,
            current_setting('work_mem') AS work_mem,
            current_setting('shared_buffers') AS shared_buffers,
            current_setting('track_io_timing') AS track_io_timing
        """
    )
    info = dict(cur.fetchone() or {})

    alembic_rev = None
    try:
        cur.execute("SELECT version_num FROM alembic_version LIMIT 1")
        row = cur.fetchone()
        if row:
            alembic_rev = row["version_num"]
    except Exception:
        cur.connection.rollback()

    counts: dict[str, int] = {}
    for tbl in OPTION_B_COUNT_TABLES:
        cur.execute(f"SELECT count(*) AS c FROM {tbl}")  # noqa: S608 - fixed allowlist
        counts[tbl] = int((cur.fetchone() or {}).get("c") or 0)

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
        "alembic_revision": alembic_rev,
        "planner_settings": {
            "max_parallel_workers_per_gather": info.get("max_parallel_workers_per_gather"),
            "work_mem": info.get("work_mem"),
            "shared_buffers": info.get("shared_buffers"),
            "track_io_timing": info.get("track_io_timing"),
        },
        "table_row_counts": counts,
        "indexes": indexes,
    }


def capture_pg_stat_statements(cur: Any) -> tuple[str, list[dict[str, Any]]]:
    try:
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
                LEFT(regexp_replace(query, '\\s+', ' ', 'g'), 110) AS query_snippet
            FROM pg_stat_statements
            WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
            ORDER BY total_exec_time DESC
            LIMIT 12
            """
        )
        rows = [
            {
                "queryid": r["queryid"],
                "calls": int(r["calls"] or 0),
                "mean_ms": float(r["mean_ms"] or 0.0),
                "total_ms": float(r["total_ms"] or 0.0),
                "rows": int(r["rows"] or 0),
                "shared_blks_hit": int(r["shared_blks_hit"] or 0),
                "shared_blks_read": int(r["shared_blks_read"] or 0),
                "query_snippet": r["query_snippet"],
            }
            for r in cur.fetchall()
        ]
        return "enabled", rows
    except Exception:
        cur.connection.rollback()
        return "not_enabled_or_unavailable", []


def execute_benchmarks(
    dsn: str,
    phase: str,
    cache_state: str,
    iterations: int,
    params: dict[str, str],
    scenario_keys: list[str],
    capture_pgss: bool = True,
) -> dict[str, Any]:
    if psycopg is None:
        raise RuntimeError(
            "psycopg is not installed in this Python environment. "
            "Activate .venv or run: .\\.venv\\Scripts\\python.exe -m pip install psycopg[binary]"
        )
    if iterations < 1:
        raise ValueError("iterations must be >= 1.")

    ro_dsn = normalize_readonly_dsn(dsn)
    repo_root = Path(__file__).resolve().parents[1]
    started_utc = datetime.now(timezone.utc).isoformat()
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{phase}"

    scenario_results: list[dict[str, Any]] = []
    with psycopg.connect(ro_dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            meta = collect_db_metadata(cur)

            for key in scenario_keys:
                sc = SCENARIO_MAP[key]
                cur.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sc.sql}", params)
                plan_row = cur.fetchone() or {}
                raw_plan = plan_row.get("QUERY PLAN")
                explain_summary = parse_explain_json(raw_plan)

                timings_ms: list[float] = []
                row_counts: list[int] = []
                for _ in range(iterations):
                    t0 = time.perf_counter()
                    cur.execute(sc.sql, params)
                    fetched = cur.fetchall()
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    timings_ms.append(elapsed_ms)
                    row_counts.append(len(fetched))

                scenario_results.append(
                    {
                        "key": sc.key,
                        "title": sc.title,
                        "expected_baseline": sc.expected_baseline,
                        "expected_index": sc.expected_index,
                        "rows_returned": row_counts[0] if row_counts else 0,
                        "explain": explain_summary,
                        "timings": summarize_timings(timings_ms),
                    }
                )

            pgss_status = "skipped"
            pgss_rows: list[dict[str, Any]] = []
            if capture_pgss:
                pgss_status, pgss_rows = capture_pg_stat_statements(cur)

    return {
        "run_id": run_id,
        "phase": phase,
        "cache_state": cache_state,
        "timestamp_utc": started_utc,
        "git_sha": get_git_sha(repo_root),
        "target_dsn_redacted": redact_dsn(ro_dsn),
        "parameters": params,
        "metadata": meta,
        "scenarios": scenario_results,
        "pg_stat_statements": {
            "status": pgss_status,
            "top_queries": pgss_rows,
        },
    }


def compare_benchmark_runs(
    baseline: dict[str, Any], optimized: dict[str, Any]
) -> dict[str, Any]:
    """Build an honest Before vs. After comparison report from two saved JSON runs."""
    warnings: list[str] = []
    b_rows = (baseline.get("metadata") or {}).get("table_row_counts") or {}
    o_rows = (optimized.get("metadata") or {}).get("table_row_counts") or {}
    if b_rows.get("pickup_orders") != o_rows.get("pickup_orders"):
        warnings.append(
            f"Dataset size mismatch: baseline pickup_orders={b_rows.get('pickup_orders')} "
            f"vs optimized pickup_orders={o_rows.get('pickup_orders')}."
        )
    if baseline.get("parameters") != optimized.get("parameters"):
        warnings.append("Query parameters differ between baseline and optimized runs.")

    opt_by_key = {s["key"]: s for s in optimized.get("scenarios") or []}
    rows: list[dict[str, Any]] = []
    for b_sc in baseline.get("scenarios") or []:
        key = b_sc["key"]
        o_sc = opt_by_key.get(key)
        if not o_sc:
            continue
        b_med = float(b_sc["timings"]["warm_median_ms"])
        o_med = float(o_sc["timings"]["warm_median_ms"])
        b_p95 = float(b_sc["timings"]["warm_p95_ms"])
        o_p95 = float(o_sc["timings"]["warm_p95_ms"])
        speedup = round(b_med / o_med, 2) if o_med > 0 else None

        rows.append(
            {
                "key": key,
                "title": b_sc["title"],
                "plan_before": ", ".join(b_sc["explain"].get("scan_nodes") or [])
                or str(b_sc["explain"].get("root_node_type")),
                "plan_after": ", ".join(o_sc["explain"].get("scan_nodes") or [])
                or str(o_sc["explain"].get("root_node_type")),
                "explain_exec_before_ms": b_sc["explain"].get("execution_time_ms"),
                "explain_exec_after_ms": o_sc["explain"].get("execution_time_ms"),
                "warm_median_before_ms": b_med,
                "warm_median_after_ms": o_med,
                "warm_p95_before_ms": b_p95,
                "warm_p95_after_ms": o_p95,
                "speedup_x": speedup,
                "shared_read_before": b_sc["explain"].get("shared_read_blocks"),
                "shared_read_after": o_sc["explain"].get("shared_read_blocks"),
                "buffer_hit_before_pct": b_sc["explain"].get("buffer_hit_ratio_pct"),
                "buffer_hit_after_pct": o_sc["explain"].get("buffer_hit_ratio_pct"),
            }
        )

    return {
        "baseline_run_id": baseline.get("run_id"),
        "optimized_run_id": optimized.get("run_id"),
        "baseline_revision": (baseline.get("metadata") or {}).get("alembic_revision"),
        "optimized_revision": (optimized.get("metadata") or {}).get("alembic_revision"),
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
        f"- **Row counts:** `{report.get('table_row_counts')}`",
        "",
    ]
    if report.get("warnings"):
        lines.append("> **Warnings:** " + " | ".join(report["warnings"]))
        lines.append("")

    lines.extend(
        [
            "| Scenario | Plan Before | Plan After | Warm Median Before | Warm Median After | Speedup | Shared Reads (Before -> After) |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report.get("comparisons") or []:
        sp = f"{row['speedup_x']}x" if row["speedup_x"] is not None else "--"
        lines.append(
            f"| {row['title']} | `{row['plan_before']}` | `{row['plan_after']}` | "
            f"{row['warm_median_before_ms']} ms | {row['warm_median_after_ms']} ms | "
            f"**{sp}** | {row['shared_read_before']} -> {row['shared_read_after']} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only Gate 3 SQL benchmark runner & Before/After comparator (Windows 2 — JC)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run EXPLAIN (ANALYZE, BUFFERS) + repeated SQL timings.")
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
        help="Repeated SQL executions per scenario after EXPLAIN plan capture (recommend 20-30 for final Gate 3).",
    )
    run_p.add_argument("--as-of", default=None, help="Fixed ISO timestamp for 30-day window.")
    run_p.add_argument("--branch", default=None, help="Target branch_code (default: sta-mesa).")
    run_p.add_argument("--user-id", default=None, help="Target customer UUID.")
    run_p.add_argument("--product", default=None, help="Target product_slug (default: croissant).")
    run_p.add_argument("--category", default=None, help="Target category (default: coffee).")
    run_p.add_argument(
        "--scenarios",
        nargs="+",
        choices=list(SCENARIO_MAP.keys()),
        default=list(SCENARIO_MAP.keys()),
        help="Subset of scenarios to run (default: all 5).",
    )
    run_p.add_argument(
        "--out",
        default=None,
        help="Output JSON path (default: benchmarks/results/<run_id>.json).",
    )
    run_p.add_argument(
        "--no-pgss",
        action="store_true",
        help="Skip polling pg_stat_statements.",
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
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "compare":
        base = json.loads(Path(args.baseline_json).read_text(encoding="utf-8"))
        opt = json.loads(Path(args.optimized_json).read_text(encoding="utf-8"))
        report = compare_benchmark_runs(base, opt)
        md = format_comparison_markdown(report)
        print(md)
        if args.markdown_out:
            out_md = Path(args.markdown_out)
            out_md.parent.mkdir(parents=True, exist_ok=True)
            out_md.write_text(md, encoding="utf-8")
            print(f"Saved Markdown report to {out_md}")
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
    params = {
        "as_of": args.as_of or get_cfg("BENCHMARK_AS_OF", DEFAULT_AS_OF),
        "target_branch": args.branch or get_cfg("BENCHMARK_BRANCH", DEFAULT_BRANCH),
        "target_user_id": args.user_id or get_cfg("BENCHMARK_USER_ID", DEFAULT_USER_ID),
        "target_product": args.product or get_cfg("BENCHMARK_PRODUCT", DEFAULT_PRODUCT),
        "target_category": args.category or get_cfg("BENCHMARK_CATEGORY", DEFAULT_CATEGORY),
    }

    if args.dry_run:
        ro_dsn = normalize_readonly_dsn(raw_dsn)
        print(
            json.dumps(
                {
                    "mode": "dry_run",
                    "phase": args.phase,
                    "cache_state": args.cache_state,
                    "iterations": args.iterations,
                    "dsn_redacted": redact_dsn(ro_dsn) if ro_dsn else "(not set)",
                    "read_only_enforced": "default_transaction_read_only=on",
                    "parameters": params,
                    "scenarios": [
                        {
                            "key": k,
                            "title": SCENARIO_MAP[k].title,
                            "expected_baseline": SCENARIO_MAP[k].expected_baseline,
                            "expected_index": SCENARIO_MAP[k].expected_index,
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
    )

    out_path = Path(args.out) if args.out else (DEFAULT_RESULTS_DIR / f"{result['run_id']}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(f"Saved Gate 3 benchmark artifact: {out_path}")
    for sc in result["scenarios"]:
        ex = sc["explain"]
        tm = sc["timings"]
        print(
            f"- {sc['key']}: plan={ex.get('scan_nodes')} | "
            f"explain_exec={ex.get('execution_time_ms')} ms | "
            f"cold={tm['cold_first_ms']} ms | warm_median={tm['warm_median_ms']} ms | "
            f"warm_p95={tm['warm_p95_ms']} ms | shared_read={ex.get('shared_read_blocks')}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
