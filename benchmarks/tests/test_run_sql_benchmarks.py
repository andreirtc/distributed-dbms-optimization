"""Unit tests for benchmarks/run_sql_benchmarks.py and benchmarks/sql/workloads.sql."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from benchmarks.run_sql_benchmarks import (
    SCENARIOS,
    compare_benchmark_runs,
    format_comparison_markdown,
    main,
    normalize_readonly_dsn,
    parse_explain_json,
    redact_dsn,
    summarize_timings,
)


BASELINE_EXPLAIN_SAMPLE = [
    {
        "Plan": {
            "Node Type": "Limit",
            "Actual Rows": 50,
            "Shared Hit Blocks": 120,
            "Shared Read Blocks": 9800,
            "Temp Read Blocks": 0,
            "Temp Written Blocks": 0,
            "Plans": [
                {
                    "Node Type": "Gather Merge",
                    "Plans": [
                        {
                            "Node Type": "Sort",
                            "Plans": [
                                {
                                    "Node Type": "Seq Scan",
                                    "Relation Name": "pickup_orders",
                                    "Rows Removed by Filter": 910420,
                                }
                            ],
                        }
                    ],
                }
            ],
        },
        "Planning Time": 0.412,
        "Execution Time": 1482.45,
    }
]

INDEXED_EXPLAIN_SAMPLE = [
    {
        "Plan": {
            "Node Type": "Limit",
            "Actual Rows": 50,
            "Shared Hit Blocks": 64,
            "Shared Read Blocks": 2,
            "Temp Read Blocks": 0,
            "Temp Written Blocks": 0,
            "Plans": [
                {
                    "Node Type": "Index Scan",
                    "Relation Name": "pickup_orders",
                    "Index Name": "idx_pickup_orders_branch_created",
                    "Rows Removed by Filter": 0,
                }
            ],
        },
        "Planning Time": 0.198,
        "Execution Time": 2.31,
    }
]


class RunSqlBenchmarksTests(unittest.TestCase):
    def test_normalize_readonly_dsn_and_redact_password(self) -> None:
        self.assertEqual(normalize_readonly_dsn(""), "")
        uri = normalize_readonly_dsn("postgresql+psycopg://jc_monitor:supersecret@192.168.1.50:5432/coffee_db")
        self.assertTrue(uri.startswith("postgresql://"))
        self.assertIn("default_transaction_read_only%3Don", uri)
        self.assertIn("connect_timeout=5", uri)

        # Idempotent
        self.assertEqual(normalize_readonly_dsn(uri).count("default_transaction_read_only"), 1)

        redacted = redact_dsn(uri)
        self.assertNotIn("supersecret", redacted)
        self.assertIn("jc_monitor:***@", redacted)

    def test_parse_explain_json_extracts_scans_buffers_and_hit_ratio(self) -> None:
        base = parse_explain_json(BASELINE_EXPLAIN_SAMPLE)
        self.assertEqual(base["scan_nodes"], ["Seq Scan on pickup_orders"])
        self.assertEqual(base["indexes_used"], [])
        self.assertEqual(base["execution_time_ms"], 1482.45)
        self.assertEqual(base["shared_read_blocks"], 9800)
        self.assertEqual(base["rows_removed_by_filter"], 910420)
        self.assertLess(base["buffer_hit_ratio_pct"], 5.0)

        opt = parse_explain_json(INDEXED_EXPLAIN_SAMPLE)
        self.assertEqual(
            opt["scan_nodes"],
            ["Index Scan on pickup_orders (idx_pickup_orders_branch_created)"],
        )
        self.assertEqual(opt["indexes_used"], ["idx_pickup_orders_branch_created"])
        self.assertEqual(opt["execution_time_ms"], 2.31)
        self.assertEqual(opt["shared_read_blocks"], 2)
        self.assertGreater(opt["buffer_hit_ratio_pct"], 95.0)

    def test_summarize_timings_separates_cold_first_and_warm_stats(self) -> None:
        stats = summarize_timings([50.0, 10.0, 12.0, 14.0, 16.0, 20.0])
        self.assertEqual(stats["iterations"], 6)
        self.assertEqual(stats["cold_first_ms"], 50.0)
        self.assertEqual(stats["warm_count"], 5)
        self.assertEqual(stats["warm_min_ms"], 10.0)
        self.assertEqual(stats["warm_median_ms"], 14.0)
        self.assertEqual(stats["warm_p95_ms"], 20.0)
        self.assertEqual(stats["warm_max_ms"], 20.0)

    def test_compare_runs_and_dataset_mismatch_warning(self) -> None:
        params = {"target_branch": "sta-mesa", "as_of": "2026-11-30T23:59:59+08:00"}
        baseline = {
            "run_id": "20261215_baseline",
            "parameters": params,
            "metadata": {
                "alembic_revision": "20261207_0001",
                "table_row_counts": {"pickup_orders": 500000},
            },
            "scenarios": [
                {
                    "key": "branch_recent_orders",
                    "title": "Scenario 2: Branch 30-Day Recent Orders",
                    "explain": parse_explain_json(BASELINE_EXPLAIN_SAMPLE),
                    "timings": summarize_timings([1550.0, 1400.0, 1450.0, 1500.0]),
                }
            ],
        }
        optimized = {
            "run_id": "20261215_indexed",
            "parameters": params,
            "metadata": {
                "alembic_revision": "20261215_0002",
                "table_row_counts": {"pickup_orders": 500000},
            },
            "scenarios": [
                {
                    "key": "branch_recent_orders",
                    "title": "Scenario 2: Branch 30-Day Recent Orders",
                    "explain": parse_explain_json(INDEXED_EXPLAIN_SAMPLE),
                    "timings": summarize_timings([4.0, 2.0, 2.5, 3.0]),
                }
            ],
        }

        report = compare_benchmark_runs(baseline, optimized)
        self.assertEqual(report["warnings"], [])
        row = report["comparisons"][0]
        self.assertEqual(row["speedup_x"], 580.0)
        self.assertIn("idx_pickup_orders_branch_created", row["plan_after"])

        md = format_comparison_markdown(report)
        self.assertIn("580.0x", md)
        self.assertIn("9800 -> 2", md)

        # Mismatched row count must trigger explicit warning
        mismatched = {
            **optimized,
            "metadata": {"alembic_revision": "0002", "table_row_counts": {"pickup_orders": 100000}},
        }
        warn_report = compare_benchmark_runs(baseline, mismatched)
        self.assertTrue(any("Dataset size mismatch" in w for w in warn_report["warnings"]))

    def test_workloads_sql_aligns_with_python_scenarios_and_issue22_indexes(self) -> None:
        workloads_path = Path(__file__).resolve().parents[1] / "sql" / "workloads.sql"
        sql_text = workloads_path.read_text(encoding="utf-8")
        self.assertEqual(len(SCENARIOS), 5)
        self.assertIn("idx_pickup_orders_user_created_id", sql_text)
        self.assertIn("idx_pickup_orders_branch_created", sql_text)
        self.assertIn("idx_order_items_product_slug", sql_text)
        self.assertIn("ORDER BY po.created_at DESC, po.order_id DESC", sql_text)
        self.assertEqual(sql_text.count("EXPLAIN (ANALYZE, BUFFERS)"), 5)

    def test_cli_dry_run_and_compare_subcommand(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["run", "--dry-run", "--dsn", "postgresql+psycopg://jc_monitor:pw@127.0.0.1:5432/coffee_db"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["mode"], "dry_run")
        self.assertEqual(len(parsed["scenarios"]), 5)
        self.assertNotIn(":pw@", parsed["dsn_redacted"])

        with tempfile.TemporaryDirectory() as tmp:
            b_path = Path(tmp) / "b.json"
            o_path = Path(tmp) / "o.json"
            md_path = Path(tmp) / "report.md"
            sample_b = {
                "run_id": "b1",
                "parameters": {"target_branch": "sta-mesa"},
                "metadata": {"alembic_revision": "0001", "table_row_counts": {"pickup_orders": 100}},
                "scenarios": [
                    {
                        "key": "order_history_user",
                        "title": "Scenario 1",
                        "explain": parse_explain_json(BASELINE_EXPLAIN_SAMPLE),
                        "timings": summarize_timings([20.0, 10.0, 10.0]),
                    }
                ],
            }
            sample_o = {
                "run_id": "o1",
                "parameters": {"target_branch": "sta-mesa"},
                "metadata": {"alembic_revision": "0002", "table_row_counts": {"pickup_orders": 100}},
                "scenarios": [
                    {
                        "key": "order_history_user",
                        "title": "Scenario 1",
                        "explain": parse_explain_json(INDEXED_EXPLAIN_SAMPLE),
                        "timings": summarize_timings([4.0, 2.0, 2.0]),
                    }
                ],
            }
            b_path.write_text(json.dumps(sample_b), encoding="utf-8")
            o_path.write_text(json.dumps(sample_o), encoding="utf-8")

            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                rc2 = main(["compare", str(b_path), str(o_path), "--markdown-out", str(md_path)])
            self.assertEqual(rc2, 0)
            self.assertTrue(md_path.is_file())
            self.assertIn("5.0x", md_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
