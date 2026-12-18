"""Unit and regression tests for benchmarks/run_sql_benchmarks.py and benchmarks/sql/workloads.sql."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from psycopg import conninfo

from benchmarks import run_sql_benchmarks as bench
from benchmarks.run_sql_benchmarks import (
    SCENARIOS,
    compare_benchmark_runs,
    diff_pg_stat_statements,
    execute_benchmarks,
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
            "Actual Loops": 1,
            "Shared Hit Blocks": 120,
            "Shared Read Blocks": 9800,
            "Temp Read Blocks": 0,
            "Temp Written Blocks": 0,
            "Plans": [
                {
                    "Node Type": "Gather Merge",
                    "Actual Loops": 1,
                    "Plans": [
                        {
                            "Node Type": "Sort",
                            "Actual Loops": 3,
                            "Plans": [
                                {
                                    "Node Type": "Seq Scan",
                                    "Parallel Aware": True,
                                    "Relation Name": "pickup_orders",
                                    "Actual Loops": 3,
                                    "Rows Removed by Filter": 300000,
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
            "Actual Loops": 1,
            "Shared Hit Blocks": 64,
            "Shared Read Blocks": 2,
            "Temp Read Blocks": 0,
            "Temp Written Blocks": 0,
            "Plans": [
                {
                    "Node Type": "Index Scan",
                    "Relation Name": "pickup_orders",
                    "Index Name": "idx_pickup_orders_branch_created",
                    "Actual Loops": 1,
                    "Rows Removed by Filter": 0,
                }
            ],
        },
        "Planning Time": 0.198,
        "Execution Time": 2.31,
    }
]


def _make_sample_run(
    run_id: str,
    alembic_rev: str,
    explain_sample: list[dict],
    timings: list[float],
    *,
    rows_returned: int = 50,
    pickup_orders_count: int = 500000,
    cache_state: str = "warm",
    server_addr: str = "192.168.1.50/32",
    plan_cache_mode: str = "auto",
    prepare_threshold: int | None = None,
    extra_scenario: bool = False,
) -> dict:
    scenarios = [
        {
            "key": "branch_recent_orders",
            "title": "Scenario 2: Branch 30-Day Recent Orders",
            "expected_index_names": ["idx_pickup_orders_branch_created"],
            "rows_returned": rows_returned,
            "explain": parse_explain_json(explain_sample),
            "timings": summarize_timings(timings),
        }
    ]
    if extra_scenario:
        scenarios.append(
            {
                "key": "branch_stock_category",
                "title": "Scenario 5: Branch Stock",
                "expected_index_names": [],
                "rows_returned": 25,
                "explain": parse_explain_json(INDEXED_EXPLAIN_SAMPLE),
                "timings": summarize_timings(timings),
            }
        )
    return {
        "run_id": run_id,
        "phase": "baseline" if alembic_rev.endswith("0001") else "indexed",
        "cache_state": cache_state,
        "parameters": {"target_branch": "sta-mesa", "as_of": "2026-11-30T23:59:59+08:00"},
        "metadata": {
            "alembic_revision": alembic_rev,
            "server_addr": server_addr,
            "prepare_threshold": prepare_threshold,
            "planner_settings": {
                "plan_cache_mode": plan_cache_mode,
                "max_parallel_workers_per_gather": "2",
                "work_mem": "4MB",
                "shared_buffers": "128MB",
                "track_io_timing": "off",
            },
            "table_row_counts": {"pickup_orders": pickup_orders_count},
        },
        "scenarios": scenarios,
    }


class RunSqlBenchmarksTests(unittest.TestCase):
    def test_normalize_readonly_dsn_parses_cleanly_with_libpq_conninfo(self) -> None:
        self.assertEqual(normalize_readonly_dsn(""), "")

        uri = normalize_readonly_dsn(
            "postgresql+psycopg://jc_monitor:supersecret@192.168.1.50:5432/coffee_db",
            statement_timeout="45s",
            plan_cache_mode="force_custom_plan",
        )
        self.assertTrue(uri.startswith("postgresql://"))
        # Must percent-encode spaces as %20, never '+' (which libpq rejects in options)
        self.assertNotIn("+", uri)
        parsed_uri = conninfo.conninfo_to_dict(uri)
        self.assertEqual(parsed_uri["user"], "jc_monitor")
        self.assertEqual(parsed_uri["host"], "192.168.1.50")
        self.assertEqual(parsed_uri["dbname"], "coffee_db")
        self.assertEqual(parsed_uri["application_name"], "jc_gate3_bench")
        self.assertEqual(parsed_uri["connect_timeout"], "5")
        self.assertEqual(
            parsed_uri["options"],
            "-c default_transaction_read_only=on -c statement_timeout=45s -c plan_cache_mode=force_custom_plan",
        )
        self.assertNotIn("+", parsed_uri["options"])

        # Idempotent re-normalization
        again = normalize_readonly_dsn(uri, statement_timeout="45s", plan_cache_mode="force_custom_plan")
        parsed_again = conninfo.conninfo_to_dict(again)
        self.assertEqual(parsed_again["options"].count("default_transaction_read_only"), 1)

        # Key=value libpq DSN
        kv = normalize_readonly_dsn("host=127.0.0.1 port=5432 dbname=coffee_db user=jc_monitor")
        parsed_kv = conninfo.conninfo_to_dict(kv)
        self.assertIn("-c default_transaction_read_only=on", parsed_kv["options"])
        self.assertIn("-c statement_timeout=60s", parsed_kv["options"])
        self.assertEqual(parsed_kv["application_name"], "jc_gate3_bench")

        # Must override malicious/accidental =off or statement_timeout=0 (including escaped spaces) and warn on stderr
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            bypass_uri = normalize_readonly_dsn(
                "postgresql://coffee_app:pw@127.0.0.1:5432/coffee_db"
                "?options=-c%20default_transaction_read_only%3Doff%20-c%20statement_timeout%3D1%5C%20min%20-c%20work_mem%3D16MB"
            )
        parsed_bypass = conninfo.conninfo_to_dict(bypass_uri)
        self.assertNotIn("default_transaction_read_only=off", parsed_bypass["options"])
        self.assertNotIn("min", parsed_bypass["options"])
        self.assertIn("-c work_mem=16MB", parsed_bypass["options"])
        self.assertTrue(
            parsed_bypass["options"].endswith("-c default_transaction_read_only=on -c statement_timeout=60s")
        )
        self.assertIn("Overriding DSN option 'default_transaction_read_only=off'", stderr_buf.getvalue())
        self.assertIn("Overriding DSN option 'statement_timeout=1\\ min'", stderr_buf.getvalue())

        # Re-normalizing already-enforced options must not emit spurious override warnings
        quiet_err = io.StringIO()
        with contextlib.redirect_stderr(quiet_err):
            normalize_readonly_dsn(bypass_uri)
        self.assertEqual(quiet_err.getvalue(), "")

        # Password redaction
        redacted = redact_dsn(uri)
        self.assertNotIn("supersecret", redacted)
        self.assertIn("jc_monitor:***@", redacted)

    def test_parse_explain_json_handles_parallel_aware_loops_and_total_blocks(self) -> None:
        base = parse_explain_json(BASELINE_EXPLAIN_SAMPLE)
        self.assertEqual(base["scan_nodes"], ["Parallel Seq Scan on pickup_orders"])
        self.assertEqual(base["indexes_used"], [])
        self.assertEqual(base["execution_time_ms"], 1482.45)
        self.assertEqual(base["shared_read_blocks"], 9800)
        self.assertEqual(base["total_shared_blocks"], 9920)
        # 300000 * 3 loops = 900000
        self.assertEqual(base["rows_removed_by_filter"], 900000)
        self.assertLess(base["buffer_hit_ratio_pct"], 5.0)

        opt = parse_explain_json(INDEXED_EXPLAIN_SAMPLE)
        self.assertEqual(
            opt["scan_nodes"],
            ["Index Scan on pickup_orders (idx_pickup_orders_branch_created)"],
        )
        self.assertEqual(opt["indexes_used"], ["idx_pickup_orders_branch_created"])
        self.assertEqual(opt["total_shared_blocks"], 66)
        self.assertGreater(opt["buffer_hit_ratio_pct"], 95.0)

    def test_summarize_timings_reports_client_rtt_iqr_and_first_run(self) -> None:
        stats = summarize_timings([50.0, 10.0, 12.0, 14.0, 16.0, 20.0])
        self.assertEqual(stats["timing_kind"], "client_round_trip_ms")
        self.assertEqual(stats["iterations"], 6)
        self.assertEqual(stats["first_run_ms"], 50.0)
        self.assertNotIn("cold_first_ms", stats)
        self.assertEqual(stats["warm_count"], 5)
        self.assertEqual(stats["warm_q1_ms"], 12.0)
        self.assertEqual(stats["warm_median_ms"], 14.0)
        self.assertEqual(stats["warm_q3_ms"], 16.0)
        self.assertEqual(stats["warm_iqr_ms"], 4.0)
        self.assertEqual(stats["warm_p95_ms"], 20.0)

    def test_diff_pg_stat_statements_filters_full_query_text_and_unchanged_queries(self) -> None:
        long_pgss_query = (
            "SELECT queryid::text AS queryid, calls, total_exec_time::float8 AS total_ms, "
            "rows, shared_blks_hit, shared_blks_read, query AS full_query "
            "FROM pg_stat_statements WHERE dbid = 12345"
        )
        before = {
            "1": {"calls": 100, "total_ms": 5000.0, "rows": 100000, "shared_blks_hit": 500, "shared_blks_read": 500, "full_query": "COPY pickup_orders FROM STDIN", "query_snippet": "COPY pickup_orders FROM STDIN"},
            "2": {"calls": 10, "total_ms": 100.0, "rows": 200, "shared_blks_hit": 50, "shared_blks_read": 10, "full_query": "SELECT * FROM pickup_orders WHERE branch_code = $1", "query_snippet": "SELECT * FROM pickup_orders WHERE branch_code = $1"},
            "3": {"calls": 5, "total_ms": 2.0, "rows": 5, "shared_blks_hit": 10, "shared_blks_read": 0, "full_query": long_pgss_query, "query_snippet": long_pgss_query[:120]},
        }
        after = {
            "1": before["1"],  # unchanged cumulative noise from synthetic generator
            "2": {"calls": 30, "total_ms": 140.0, "rows": 1200, "shared_blks_hit": 150, "shared_blks_read": 12, "full_query": "SELECT * FROM pickup_orders WHERE branch_code = $1", "query_snippet": "SELECT * FROM pickup_orders WHERE branch_code = $1"},
            "3": {"calls": 7, "total_ms": 3.0, "rows": 7, "shared_blks_hit": 14, "shared_blks_read": 0, "full_query": long_pgss_query, "query_snippet": long_pgss_query[:120]},
        }
        # Confirm pg_stat_statements wasn't in the 120-char snippet, so full_query filtering is truly exercised
        self.assertNotIn("pg_stat_statements", long_pgss_query[:120])
        diff = diff_pg_stat_statements(before, after)
        self.assertEqual(len(diff), 1)
        self.assertEqual(diff[0]["queryid"], "2")
        self.assertEqual(diff[0]["delta_calls"], 20)
        self.assertEqual(diff[0]["delta_total_ms"], 40.0)
        self.assertEqual(diff[0]["delta_mean_ms"], 2.0)

    def test_execute_benchmarks_orders_timings_before_explain_and_counts_last(self) -> None:
        executed_log: list[str] = []
        connect_kwargs: dict = {}

        class FakeCursor:
            def __init__(self) -> None:
                self._last_sql = ""
                self._pgss_call = 0

            def __enter__(self) -> "FakeCursor":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def execute(self, sql: str, params: object = None) -> None:
                self._last_sql = sql.strip()
                executed_log.append(self._last_sql)

            def fetchone(self) -> dict:
                if "inet_server_addr()" in self._last_sql:
                    return {
                        "version": "PostgreSQL 18.7",
                        "database": "coffee_db",
                        "db_user": "jc_monitor",
                        "server_addr": "127.0.0.1/32",
                        "in_recovery": False,
                        "transaction_read_only": "on",
                        "application_name": "jc_gate3_bench",
                        "statement_timeout": "60s",
                        "plan_cache_mode": "auto",
                        "max_parallel_workers_per_gather": "2",
                        "work_mem": "4MB",
                        "shared_buffers": "128MB",
                        "track_io_timing": "off",
                    }
                if "FROM alembic_version" in self._last_sql:
                    return {"version_num": "20261207_0001"}
                if self._last_sql.startswith("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)"):
                    return {"QUERY PLAN": BASELINE_EXPLAIN_SAMPLE}
                if self._last_sql.startswith("SELECT count(*) AS c FROM"):
                    return {"c": 100}
                return {}

            def fetchall(self) -> list[dict]:
                if "FROM pg_class AS c" in self._last_sql:
                    return [{"table_name": "pickup_orders", "reltuples_est": 100, "n_live_tup_est": 100}]
                if "FROM pg_indexes" in self._last_sql:
                    return []
                if "FROM pg_stat_statements" in self._last_sql:
                    self._pgss_call += 1
                    calls = 0 if self._pgss_call == 1 else 3
                    return [
                        {
                            "queryid": "99",
                            "calls": calls,
                            "total_ms": calls * 5.0,
                            "rows": calls * 2,
                            "shared_blks_hit": 10 * calls,
                            "shared_blks_read": 0,
                            "query_snippet": "SELECT po.order_id FROM pickup_orders",
                        }
                    ]
                if "(po.created_at, po.order_id) <" in self._last_sql:
                    return []  # Simulate empty page 2 to verify warning generation
                if "WHERE po.user_id =" in self._last_sql:
                    return [
                        {"order_id": "11111111-1111-4111-8111-111111111111", "created_at": "2026-11-29T10:00:00+08:00"},
                        {"order_id": "22222222-2222-4222-8222-222222222222", "created_at": "2026-11-28T09:00:00+08:00"},
                    ]
                return []

        class FakeConn:
            def __init__(self, prepare_threshold: object = None) -> None:
                self.prepare_threshold = prepare_threshold

            def __enter__(self) -> "FakeConn":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def cursor(self) -> FakeCursor:
                return FakeCursor()

        def fake_connect(dsn: str, **kwargs: object) -> FakeConn:
            connect_kwargs.update(kwargs)
            return FakeConn(prepare_threshold=kwargs.get("prepare_threshold"))

        params = {
            "as_of": bench.DEFAULT_AS_OF,
            "target_branch": bench.DEFAULT_BRANCH,
            "target_user_id": bench.DEFAULT_USER_ID,
            "cursor_created_at": bench.DEFAULT_CURSOR_CREATED_AT,
            "cursor_order_id": bench.DEFAULT_CURSOR_ORDER_ID,
            "cursor_source": "auto_from_page1",
            "target_product": bench.DEFAULT_PRODUCT,
            "target_category": bench.DEFAULT_CATEGORY,
        }

        with mock.patch.object(bench.psycopg, "connect", side_effect=fake_connect):
            res = execute_benchmarks(
                dsn="postgresql://jc_monitor:pw@127.0.0.1:5432/coffee_db",
                phase="baseline",
                cache_state="warm",
                iterations=2,
                params=params,
                scenario_keys=["order_history_user", "order_history_user_page2"],
            )

        # Verify autocommit=True and explicit prepare_threshold=None kwarg
        self.assertIs(connect_kwargs.get("autocommit"), True)
        self.assertIn("prepare_threshold", connect_kwargs)
        self.assertIsNone(connect_kwargs["prepare_threshold"])
        self.assertIsNone(res["metadata"]["prepare_threshold"])

        # Verify timed SELECT runs BEFORE EXPLAIN, and exact count(*) runs LAST
        first_select_idx = next(i for i, s in enumerate(executed_log) if s.startswith("SELECT\n    po.order_id"))
        first_explain_idx = next(i for i, s in enumerate(executed_log) if s.startswith("EXPLAIN"))
        first_count_idx = next(i for i, s in enumerate(executed_log) if s.startswith("SELECT count(*) AS c FROM"))
        self.assertLess(first_select_idx, first_explain_idx)
        self.assertLess(first_explain_idx, first_count_idx)

        # Page 1's last row populated cursor for Page 2 and recorded exact cursor_source
        self.assertEqual(res["parameters"]["cursor_order_id"], "22222222-2222-4222-8222-222222222222")
        self.assertEqual(res["parameters"]["cursor_created_at"], "2026-11-28T09:00:00+08:00")
        self.assertEqual(res["parameters"]["cursor_source"], "derived_from_page1")
        # Empty Page 2 emitted an explicit warning
        self.assertTrue(any("order_history_user_page2" in w and "0 rows" in w for w in res["warnings"]))
        # pg_stat_statements diff recorded delta_calls == 3
        self.assertEqual(res["pg_stat_statements"]["top_queries"][0]["delta_calls"], 3)

        # Running 1b alone (without 1a) must honestly report default_fallback cursor_source
        with mock.patch.object(bench.psycopg, "connect", side_effect=fake_connect):
            res_p2_only = execute_benchmarks(
                dsn="postgresql://jc_monitor:pw@127.0.0.1:5432/coffee_db",
                phase="baseline",
                cache_state="warm",
                iterations=2,
                params=params,
                scenario_keys=["order_history_user_page2"],
            )
        self.assertEqual(res_p2_only["parameters"]["cursor_source"], "default_fallback")

        # Running without 1b at all must honestly report cursor_source == 'not_used'
        with mock.patch.object(bench.psycopg, "connect", side_effect=fake_connect):
            res_no_p2 = execute_benchmarks(
                dsn="postgresql://jc_monitor:pw@127.0.0.1:5432/coffee_db",
                phase="baseline",
                cache_state="warm",
                iterations=2,
                params=params,
                scenario_keys=["order_history_user"],
            )
        self.assertEqual(res_no_p2["parameters"]["cursor_source"], "not_used")

    def test_collect_pre_run_metadata_fails_closed_when_server_is_writable(self) -> None:
        class WritableCursor:
            def execute(self, sql: str, params: object = None) -> None:
                return None

            def fetchone(self) -> dict:
                return {"transaction_read_only": "off"}

        with self.assertRaises(RuntimeError) as ctx:
            bench.collect_pre_run_metadata(WritableCursor())
        self.assertIn("transaction_read_only='off'", str(ctx.exception))

    def test_compare_strict_catches_all_invalid_pairs(self) -> None:
        base = _make_sample_run("b1", "20261207_0001", BASELINE_EXPLAIN_SAMPLE, [1550.0, 1400.0, 1450.0, 1500.0])
        opt = _make_sample_run("o1", "20261215_0002", INDEXED_EXPLAIN_SAMPLE, [4.0, 2.0, 2.5, 3.0])

        clean = compare_benchmark_runs(base, opt)
        self.assertEqual(clean["warnings"], [])
        self.assertEqual(clean["comparisons"][0]["speedup_x"], 580.0)
        self.assertEqual(clean["comparisons"][0]["expected_index_used"], True)
        md = format_comparison_markdown(clean)
        self.assertIn("580.0x", md)
        self.assertIn("IQR", md)
        self.assertIn("9920 -> 66", md)

        # Trigger EVERY validation warning at once
        bad_opt = _make_sample_run(
            "o_bad",
            "20261215_0002",
            BASELINE_EXPLAIN_SAMPLE,  # missing expected index!
            [4.0, 2.0, 3.0],  # iteration count mismatch (3 vs 4)!
            rows_returned=0,  # zero rows!
            pickup_orders_count=100000,  # row-count mismatch!
            cache_state="service_restarted",  # cache_state mismatch!
            server_addr="192.168.1.99/32",  # server_addr mismatch!
            plan_cache_mode="force_generic_plan",  # planner_settings mismatch!
            prepare_threshold=5,  # prepare_threshold mismatch!
            extra_scenario=True,  # missing scenario in baseline!
        )
        bad_report = compare_benchmark_runs(base, bad_opt)
        joined = "\n".join(bad_report["warnings"])
        for expected_phrase in (
            "Dataset row-count mismatch",
            "Cache state mismatch",
            "Target server_addr mismatch",
            "planner_settings mismatch",
            "prepare_threshold mismatch",
            "Scenarios missing in baseline",
            "iteration count mismatch",
            "returned 0 rows",
            "did not use any expected index ['idx_pickup_orders_branch_created']",
        ):
            self.assertIn(expected_phrase, joined)

        # C6: Baseline must not already have Gate 3 indexes, and Alembic revision must change
        leaked_base = _make_sample_run("b_leaked", "20261215_0002", BASELINE_EXPLAIN_SAMPLE, [1550.0, 1400.0, 1450.0, 1500.0])
        leaked_base["metadata"]["indexes"] = [
            {"tablename": "pickup_orders", "indexname": "idx_pickup_orders_branch_created"}
        ]
        c6_report = compare_benchmark_runs(leaked_base, opt)
        c6_joined = "\n".join(c6_report["warnings"])
        self.assertIn("Baseline already has Gate 3 indexes ['idx_pickup_orders_branch_created']", c6_joined)
        self.assertIn("Alembic revision unchanged (20261215_0002)", c6_joined)

        # Scenario 4 accepts either idx_order_items_product_slug OR idx_order_items_product_covering
        s4_base = _make_sample_run("s4b", "20261207_0001", BASELINE_EXPLAIN_SAMPLE, [90.0, 88.0, 88.0])
        s4_opt = _make_sample_run("s4o", "20261215_0002", INDEXED_EXPLAIN_SAMPLE, [12.0, 10.0, 10.0])
        s4_base["scenarios"][0]["key"] = "product_sales_analytics"
        s4_opt["scenarios"][0]["key"] = "product_sales_analytics"
        s4_opt["scenarios"][0]["expected_index_names"] = [
            "idx_order_items_product_slug",
            "idx_order_items_product_covering",
        ]
        s4_opt["scenarios"][0]["explain"]["indexes_used"] = ["idx_order_items_product_covering"]
        s4_report = compare_benchmark_runs(s4_base, s4_opt)
        self.assertEqual(s4_report["warnings"], [])
        self.assertTrue(s4_report["comparisons"][0]["expected_index_used"])

        with tempfile.TemporaryDirectory() as tmp:
            b_path = Path(tmp) / "b.json"
            o_path = Path(tmp) / "o.json"
            b_path.write_text(json.dumps(base), encoding="utf-8")
            o_path.write_text(json.dumps(bad_opt), encoding="utf-8")

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_strict = main(["compare", str(b_path), str(o_path), "--strict"])
            self.assertEqual(rc_strict, 1)

            o_clean_path = Path(tmp) / "o_clean.json"
            o_clean_path.write_text(json.dumps(opt), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_ok = main(["compare", str(b_path), str(o_clean_path), "--strict"])
            self.assertEqual(rc_ok, 0)

    def test_workloads_sql_aligns_with_python_scenarios_and_page2_cursor(self) -> None:
        workloads_path = Path(__file__).resolve().parents[1] / "sql" / "workloads.sql"
        sql_text = workloads_path.read_text(encoding="utf-8")
        self.assertEqual(len(SCENARIOS), 6)
        self.assertIn("idx_pickup_orders_user_created_id", sql_text)
        self.assertIn("idx_pickup_orders_branch_created", sql_text)
        self.assertIn("idx_order_items_product_slug", sql_text)
        self.assertIn("sample_pickup_seed.sql", sql_text)
        self.assertIn("(po.created_at, po.order_id) <", sql_text)
        self.assertEqual(sql_text.count("EXPLAIN (ANALYZE, BUFFERS)"), 6)

    def test_cli_dry_run_redacts_password_and_reports_read_only_options(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(
                [
                    "run",
                    "--dry-run",
                    "--dsn",
                    "postgresql+psycopg://jc_monitor:pw@127.0.0.1:5432/coffee_db",
                ]
            )
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["mode"], "dry_run")
        self.assertIs(parsed["autocommit"], True)
        self.assertIsNone(parsed["prepare_threshold"])
        self.assertEqual(len(parsed["scenarios"]), 6)
        self.assertNotIn(":pw@", parsed["dsn_redacted"])


if __name__ == "__main__":
    unittest.main()
