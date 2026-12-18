"""Unit and live HTTP integration tests for monitoring/ (Windows 2 — JC)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from monitoring.app import STATIC_DIR, create_dashboard_server
from monitoring.collector import (
    LiveMonitorCollector,
    MonitorConfig,
    compute_buffer_hit_ratio,
    compute_percentiles,
    compute_tps,
    compute_wire_events,
    is_haproxy_server_down,
    mask_sql_query,
    normalize_readonly_dsn,
    parse_haproxy_csv,
)
from monitoring.node_agent import create_node_agent_server


SAMPLE_HAPROXY_CSV = """# pxname,svname,qcur,qmax,scur,smax,slim,stot,bin,bout,dreq,dresp,ereq,econ,eresp,wretr,wredis,status,weight,act,bck,chkfail,chkdown,lastchg,downtime,qlimit,pid,iid,sid,throttle,lbtot,tracked,type,rate,rate_lim,rate_max,check_status,check_code,check_duration,hrsp_1xx,hrsp_2xx,hrsp_3xx,hrsp_4xx,hrsp_5xx,hrsp_other,hanafail,req_rate,req_rate_max,req_tot,cli_abrt,srv_abrt,
pg_write_5433,FRONTEND,,,2,5,100,42,0,0,0,0,0,,,,,OPEN,,,,,,,,,1,2,0,,,,0,0,0,0,,,,,,,,,,,0,0,0,,,
pg_write_5433,primary_michell,0,0,2,5,100,42,0,0,,0,,0,0,0,0,UP,1,1,0,0,0,100,0,,1,2,1,,42,,2,0,,1,L4OK,,1,,,,,,,0,,,,0,0,
pg_write_5433,BACKEND,0,0,2,5,100,42,0,0,0,0,,0,0,0,0,UP,1,1,0,0,0,100,0,,1,2,0,,42,,1,0,,1,,,,,,,,,,,,,,0,0,
pg_read_5434,FRONTEND,,,5,10,100,100,0,0,0,0,0,,,,,OPEN,,,,,,,,,1,3,0,,,,0,0,0,0,,,,,,,,,,,0,0,0,,,
pg_read_5434,replica_a_diane,0,0,3,6,100,60,0,0,,0,,0,0,0,0,UP,1,1,0,0,0,100,0,,1,3,1,,60,,2,0,,1,L4OK,,1,,,,,,,0,,,,0,0,
pg_read_5434,replica_b_rei,0,0,2,5,100,40,0,0,,0,,0,0,0,0,DOWN,1,1,0,3,1,10,20,,1,3,2,,40,,2,0,,1,L4CON,,1,,,,,,,0,,,,0,0,
pg_read_5434,BACKEND,0,0,5,10,100,100,0,0,0,0,,0,0,0,0,UP,1,1,0,0,0,100,0,,1,3,0,,100,,1,0,,1,,,,,,,,,,,,,,0,0,
"""


class CollectorUnitTests(unittest.TestCase):
    def test_normalize_readonly_dsn_uri_and_kv(self) -> None:
        from psycopg import conninfo

        self.assertEqual(normalize_readonly_dsn(""), "")
        uri = normalize_readonly_dsn("postgresql+psycopg://jc_monitor:pw@127.0.0.1:5432/coffee_db")
        self.assertTrue(uri.startswith("postgresql://"))
        self.assertNotIn("+", uri)
        parsed = conninfo.conninfo_to_dict(uri)
        self.assertEqual(parsed["application_name"], "jc_live_monitor")
        self.assertIn("-c default_transaction_read_only=on", parsed["options"])
        self.assertIn("-c statement_timeout=5s", parsed["options"])

        # Idempotent if already present
        again = normalize_readonly_dsn(uri)
        self.assertEqual(conninfo.conninfo_to_dict(again)["options"].count("default_transaction_read_only"), 1)

        kv = normalize_readonly_dsn("host=127.0.0.1 port=5432 dbname=coffee_db user=jc_monitor")
        parsed_kv = conninfo.conninfo_to_dict(kv)
        self.assertIn("-c default_transaction_read_only=on", parsed_kv["options"])
        self.assertEqual(parsed_kv["application_name"], "jc_live_monitor")
        self.assertEqual(parsed_kv["connect_timeout"], "3")

        # Hostile DSN overrides (read_only=off, statement_timeout=0, connect_timeout=99) are neutralized
        hostile_uri = normalize_readonly_dsn(
            "postgresql://jc_monitor@127.0.0.1:5432/coffee_db"
            "?connect_timeout=99&options=-c%20default_transaction_read_only%3Doff%20-c%20statement_timeout%3D0"
        )
        parsed_h = conninfo.conninfo_to_dict(hostile_uri)
        self.assertIn("-c default_transaction_read_only=on", parsed_h["options"])
        self.assertNotIn("read_only=off", parsed_h["options"])
        self.assertIn("-c statement_timeout=5s", parsed_h["options"])
        self.assertNotIn("statement_timeout=0", parsed_h["options"])
        self.assertEqual(parsed_h["connect_timeout"], "3")
        self.assertEqual(parsed_h["keepalives"], "1")
        self.assertEqual(parsed_h["keepalives_idle"], "5")
        self.assertEqual(parsed_h["keepalives_interval"], "2")
        self.assertEqual(parsed_h["keepalives_count"], "2")
        self.assertEqual(parsed_h["tcp_user_timeout"], "5000")

    def test_mask_sql_query_covers_dollar_e_plain_and_comments(self) -> None:
        raw = (
            "SELECT * FROM users WHERE email = 'ana@example.com' "
            "AND note = E'it\\'s secret@mail.com' "
            "AND body = $$dollar_secret$$ "
            "AND tok = $tag$tagged_hash$tag$ /* block secret */ -- line secret\n"
            "LIMIT 5"
        )
        masked = mask_sql_query(raw, max_len=200)
        for leaked in ("ana@example.com", "secret@mail.com", "dollar_secret", "tagged_hash", "block secret", "line secret"):
            self.assertNotIn(leaked, masked)
        self.assertIn("SELECT * FROM users WHERE email = '?'", masked)
        self.assertIn("LIMIT 5", masked)

    def test_parse_haproxy_csv_and_invalid_html_rejection(self) -> None:
        parsed = parse_haproxy_csv(SAMPLE_HAPROXY_CSV)
        self.assertEqual(parsed["status"], "online")
        self.assertEqual(parsed["write"]["status"], "UP")
        self.assertFalse(parsed["write"]["is_down"])
        self.assertEqual(parsed["write"]["total_conn"], 42)
        self.assertEqual(parsed["read"]["total_conn"], 100)
        servers = {s["name"]: s for s in parsed["read"]["servers"]}
        self.assertEqual(servers["replica_a_diane"]["share_pct"], 60.0)
        self.assertEqual(servers["replica_a_diane"]["status"], "UP")
        self.assertFalse(servers["replica_a_diane"]["is_down"])
        self.assertEqual(servers["replica_b_rei"]["share_pct"], 40.0)
        self.assertEqual(servers["replica_b_rei"]["status"], "DOWN")
        self.assertTrue(servers["replica_b_rei"]["is_down"])
        self.assertEqual(servers["replica_b_rei"]["chkfail"], 3)

        # Reject non-CSV HTML pages
        bad_html = parse_haproxy_csv("<!DOCTYPE html><html><body>HAProxy Stats</body></html>")
        self.assertEqual(bad_html["status"], "error")

        # DOWN*, MAINT*, DRAIN, NOLB all count as down
        for st in ("DOWN", "DOWN 1/2", "MAINT", "MAINT (via)", "DRAIN", "NOLB"):
            self.assertTrue(is_haproxy_server_down(st), f"Expected down for {st}")
        for st in ("UP", "OPEN", "UP 2/3"):
            self.assertFalse(is_haproxy_server_down(st), f"Expected up for {st}")

    def test_haproxy_delta_read_shares_failover_hits_100_pct(self) -> None:
        collector = LiveMonitorCollector(MonitorConfig(poll_interval_seconds=2.0))

        def make_csv(a_tot: int, b_tot: int, b_status: str = "UP") -> str:
            return (
                "# pxname,svname,scur,stot,status,chkfail\n"
                "pg_write_5433,primary_michell,1,10,UP,0\n"
                f"pg_read_5434,replica_a_diane,2,{a_tot},UP,0\n"
                f"pg_read_5434,replica_b_rei,0,{b_tot},{b_status},0\n"
            )

        csv_seq = iter(
            [
                make_csv(100, 100, "UP"),
                make_csv(150, 150, "UP"),
                make_csv(550, 150, "DOWN 1/2"),
                make_csv(550, 150, "DOWN 1/2"),  # Quiet poll after failover
            ]
        )

        with patch.object(collector, "_poll_haproxy", side_effect=lambda: parse_haproxy_csv(next(csv_seq))):
            # Poll 1: baseline only (0 new reads -> None)
            s1 = collector.poll_once()
            r1 = {s["name"]: s for s in s1["haproxy"]["read"]["servers"]}
            self.assertIsNone(r1["replica_a_diane"]["window_share_pct"])

            # Poll 2: +50 A, +50 B -> 50/50
            s2 = collector.poll_once()
            r2 = {s["name"]: s for s in s2["haproxy"]["read"]["servers"]}
            self.assertEqual(r2["replica_a_diane"]["window_share_pct"], 50.0)
            self.assertEqual(r2["replica_b_rei"]["window_share_pct"], 50.0)

            # Poll 3: B flips to DOWN 1/2 (clears window), +400 A / +0 B -> 100.0% A / 0.0% B
            s3 = collector.poll_once()
            r3 = {s["name"]: s for s in s3["haproxy"]["read"]["servers"]}
            self.assertEqual(r3["replica_a_diane"]["window_share_pct"], 100.0)
            self.assertEqual(r3["replica_b_rei"]["window_share_pct"], 0.0)
            self.assertTrue(r3["replica_b_rei"]["is_down"])

            # Poll 4: Quiet poll while B stays DOWN -> stays 100.0% A / 0.0% B (no 90/10 bleed!)
            s4 = collector.poll_once()
            r4 = {s["name"]: s for s in s4["haproxy"]["read"]["servers"]}
            self.assertEqual(r4["replica_a_diane"]["window_share_pct"], 100.0)
            self.assertEqual(r4["replica_b_rei"]["window_share_pct"], 0.0)
        collector.stop()

    def test_stuck_node_times_out_without_freezing_collector_or_stop(self) -> None:
        gate = threading.Event()
        collector = LiveMonitorCollector(MonitorConfig(poll_interval_seconds=2.0))

        def slow_pg(role: str, raw_dsn: str):
            if role == "replica_b":
                gate.wait(timeout=5.0)
            return collector._unconfigured_db(role)

        try:
            with patch.object(collector, "_poll_postgres_node", side_effect=slow_pg):
                t0 = time.monotonic()
                snap = collector.poll_once(poll_timeout_seconds=0.15)
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 1.5)
                self.assertEqual(snap["databases"]["replica_b"]["status"], "timeout")
                self.assertEqual(snap["databases"]["primary"]["status"], "not_configured")
        finally:
            gate.set()
            collector.stop()

    def test_collector_loop_resilience_and_null_replay_lsn_and_superuser_guard(self) -> None:
        # 1. Background loop survives an exception in poll_once() and recovers on next tick
        collector = LiveMonitorCollector(MonitorConfig(poll_interval_seconds=0.05))
        calls = {"n": 0}
        real_poll = collector.poll_once

        def flaky_poll():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("injected transient boom")
            return real_poll()

        with patch.object(collector, "poll_once", side_effect=flaky_poll):
            collector.start()
            try:
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and calls["n"] < 2:
                    time.sleep(0.03)
                self.assertGreaterEqual(calls["n"], 2)
                self.assertTrue(collector._thread is not None and collector._thread.is_alive())
            finally:
                collector.stop()

        # 2. Superuser DSN is rejected as unsafe_config
        class FakeCursor:
            def __init__(self, responses):
                self._responses = list(responses)
                self._cur = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=None):
                if "SAVEPOINT" in sql:
                    self._cur = None
                    return
                self._cur = self._responses.pop(0) if self._responses else []

            def fetchone(self):
                return self._cur

            def fetchall(self):
                return self._cur

        class FakeConn:
            def __init__(self, responses):
                self._responses = responses

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return FakeCursor(self._responses)

            def rollback(self):
                return None

        su_collector = LiveMonitorCollector(MonitorConfig())
        with patch("monitoring.collector.psycopg.connect", return_value=FakeConn([{"ro": True, "nosu": False}])):
            res = su_collector._poll_postgres_node("primary", "postgresql://postgres@127.0.0.1:5432/coffee_db")
            self.assertEqual(res["status"], "unsafe_config")

        # 3. NULL replay_lsn / replay_lag_bytes stays None (never coerced to 0)
        ok_responses = [
            {"ro": True, "nosu": True},  # guard
            {"version": "PostgreSQL 18.7", "in_recovery": False, "database": "coffee_db", "server_addr": "127.0.0.1", "max_connections": 100},
            {"numbackends": 2, "xact_commit": 10, "xact_rollback": 0, "deadlocks": 0, "total_xacts": 10, "blks_hit": 100, "blks_read": 0},
            [],  # waiting_locks
            [],  # tables
            {"lsn": "0/16B3748"},  # current_wal_lsn
            [{"application_name": "sub_replica_a", "client_addr": "10.0.0.2", "state": "startup", "replay_lsn": None, "replay_lag_bytes": None, "replay_lag_ms": None}],
            [{"slot_name": "sub_replica_a", "slot_type": "logical", "active": False, "restart_lsn": "0/16B0000", "confirmed_flush_lsn": "0/16B3748", "retained_wal_bytes": 267000, "wal_status": "reserved", "safe_wal_size": None, "inactive_since": None, "invalidation_reason": None}],
            [],  # pg_stat_statements
        ]
        with patch("monitoring.collector.psycopg.connect", return_value=FakeConn(ok_responses)):
            res_ok = su_collector._poll_postgres_node("primary", "postgresql://jc_monitor@127.0.0.1:5432/coffee_db")
            self.assertEqual(res_ok["status"], "online")
            self.assertIsNone(res_ok["replication"][0]["replay_lag_bytes"])
            self.assertEqual(res_ok["replication_slots"][0]["retained_wal_bytes"], 267000)
            self.assertEqual(res_ok["replication_slots"][0]["wal_status"], "reserved")
        su_collector.stop()

    def test_math_helpers(self) -> None:
        self.assertIsNone(compute_buffer_hit_ratio(0, 0))
        self.assertEqual(compute_buffer_hit_ratio(995, 5), 99.5)

        self.assertIsNone(compute_tps(None, 100, 1.0))
        self.assertIsNone(compute_tps(100, 120, 0.0))
        self.assertEqual(compute_tps(100, 125, 2.0), 12.5)
        self.assertEqual(compute_tps(200, 150, 1.0), 0.0)

        empty_p = compute_percentiles([])
        self.assertEqual(empty_p["count"], 0)
        self.assertIsNone(empty_p["p95_ms"])

        pct = compute_percentiles([float(i) for i in range(1, 101)])
        self.assertEqual(pct["p50_ms"], 50.0)
        self.assertEqual(pct["p95_ms"], 95.0)
        self.assertEqual(pct["p99_ms"], 99.0)
        self.assertEqual(pct["count"], 100)

    def test_compute_wire_events_zero_fake_pulses_and_real_deltas(self) -> None:
        seen: set[str] = set()
        base = {
            "telemetry": {"status": "online", "recent": []},
            "haproxy": {
                "status": "online",
                "write": {"total_conn": 10},
                "read": {
                    "servers": [
                        {"name": "replica_a", "total_conn": 20},
                        {"name": "replica_b", "total_conn": 20},
                    ]
                },
            },
            "databases": {
                "primary": {
                    "current_wal_lsn": "0/16B3748",
                    "replication": [
                        {"application_name": "sub_replica_a", "state": "streaming"},
                        {"application_name": "sub_replica_b", "state": "catchup"},
                    ],
                }
            },
        }
        # Unchanged snapshots -> strictly 0 wire events (no fake pulses)
        self.assertEqual(compute_wire_events(base, base, seen), [])

        # FastAPI telemetry events fire once and deduplicate on repeat
        with_tel = {
            **base,
            "telemetry": {
                "status": "online",
                "recent": [
                    {
                        "id": "evt-1",
                        "path": "/api/v1/orders",
                        "pool": "write",
                        "served_by": "primary",
                        "db_ms": 4.2,
                        "order_id": "ord-123",
                    },
                    {
                        "id": "evt-2",
                        "path": "/api/v1/products",
                        "pool": "read",
                        "served_by": "replica_b",
                        "db_ms": 1.8,
                    },
                ],
            },
        }
        evs = compute_wire_events(base, with_tel, seen)
        self.assertEqual(len(evs), 2)
        self.assertEqual(evs[0]["kind"], "write")
        self.assertEqual(evs[0]["target"], "primary")
        self.assertEqual(evs[1]["kind"], "read")
        self.assertEqual(evs[1]["target"], "replica_b")
        # Repeating same snapshot must not re-fire
        self.assertEqual(compute_wire_events(with_tel, with_tel, seen), [])

        # HAProxy fallback + WAL LSN movement -> only streaming subscriber pulses on WAL
        next_ha_wal = {
            "telemetry": {"status": "not_configured", "recent": []},
            "haproxy": {
                "status": "online",
                "write": {"total_conn": 12},
                "read": {
                    "servers": [
                        {"name": "replica_a", "total_conn": 23},
                        {"name": "replica_b", "total_conn": 20},
                    ]
                },
            },
            "databases": {
                "primary": {
                    "current_wal_lsn": "0/16B4900",
                    "replication": [
                        {"application_name": "sub_replica_a", "state": "streaming"},
                        {"application_name": "sub_replica_b", "state": "catchup"},
                    ],
                }
            },
        }
        evs2 = compute_wire_events(base, next_ha_wal, seen)
        kinds_targets = {(e["kind"], e["target"]) for e in evs2}
        self.assertEqual(
            kinds_targets,
            {("write", "primary"), ("read", "replica_a"), ("wal", "replica_a")},
        )


class LiveServerIntegrationTests(unittest.TestCase):
    def test_offline_static_assets_have_zero_external_cdns(self) -> None:
        url_pattern = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
        allowed_xml_ns = {"http://www.w3.org/2000/svg"}
        for name in ("index.html", "styles.css", "dashboard.js"):
            content = (STATIC_DIR / name).read_text(encoding="utf-8")
            found = [m.group(0) for m in url_pattern.finditer(content)]
            disallowed = [u for u in found if u not in allowed_xml_ns]
            self.assertEqual(
                disallowed,
                [],
                f"External URL(s) found in {name}: {disallowed}",
            )

    def test_live_node_agent_and_dashboard_http_endpoints(self) -> None:
        # 1. Start real psutil node_agent on an ephemeral port
        node_server = create_node_agent_server("127.0.0.1", 0, "primary")
        node_port = node_server.server_address[1]
        node_thread = threading.Thread(target=node_server.serve_forever, daemon=True)
        node_thread.start()

        # 2. Start local mock telemetry & HAProxy stats HTTP endpoints on ephemeral port
        class StubHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/stats;csv":
                    body = SAMPLE_HAPROXY_CSV.encode("utf-8")
                    ctype = "text/plain; charset=utf-8"
                elif self.path == "/api/v1/telemetry/recent":
                    body = json.dumps(
                        [
                            {
                                "id": "t-101",
                                "path": "/api/v1/products",
                                "pool": "read",
                                "served_by": "replica_a",
                                "db_ms": 2.4,
                            }
                        ]
                    ).encode("utf-8")
                    ctype = "application/json"
                elif self.path == "/bad-node":
                    body = b"[1, 2, 3]"
                    ctype = "application/json"
                elif self.path == "/bad-telemetry":
                    body = b'"unexpected string"'
                    ctype = "application/json"
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        stub_server = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
        stub_port = stub_server.server_address[1]
        stub_thread = threading.Thread(target=stub_server.serve_forever, daemon=True)
        stub_thread.start()

        with tempfile.TemporaryDirectory() as tmpdir:
            results_dir = Path(tmpdir) / "results"
            config = MonitorConfig(
                host="127.0.0.1",
                port=0,
                poll_interval_seconds=60.0,
                haproxy_stats_url=f"http://127.0.0.1:{stub_port}/stats;csv",
                fastapi_telemetry_url=f"http://127.0.0.1:{stub_port}/api/v1/telemetry/recent",
                node_agent_urls={"primary": f"http://127.0.0.1:{node_port}/metrics"},
                benchmark_results_dir=results_dir,
            )
            dash_server, collector = create_dashboard_server(config, start_polling=False)
            dash_port = dash_server.server_address[1]
            dash_thread = threading.Thread(target=dash_server.serve_forever, daemon=True)
            dash_thread.start()

            try:
                # Direct probe of node_agent /health and /metrics
                with urlopen(f"http://127.0.0.1:{node_port}/health", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual(json.loads(r.read())["node"], "primary")
                with urlopen(f"http://127.0.0.1:{node_port}/metrics", timeout=3) as r:
                    m = json.loads(r.read())
                    self.assertGreater(m["ram_total_mb"], 0)
                    self.assertGreaterEqual(m["cpu_pct"], 0.0)

                # Trigger one synchronous poll on the collector
                collector.poll_once()

                # Probe dashboard static assets, MIME headers, and security headers
                with urlopen(f"http://127.0.0.1:{dash_port}/", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn("text/html", r.headers.get("Content-Type", ""))
                    self.assertIn("default-src 'self'", r.headers.get("Content-Security-Policy", ""))
                    self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
                    html = r.read().decode("utf-8")
                    self.assertIn("kro.", html)
                    self.assertIn("wire-write-primary", html)

                with urlopen(f"http://127.0.0.1:{dash_port}/static/styles.css", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn("text/css", r.headers.get("Content-Type", ""))

                with urlopen(f"http://127.0.0.1:{dash_port}/static/dashboard.js", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn("javascript", r.headers.get("Content-Type", ""))

                # Probe live snapshot endpoint
                with urlopen(f"http://127.0.0.1:{dash_port}/api/monitor/snapshot", timeout=3) as r:
                    snap = json.loads(r.read())
                    self.assertEqual(snap["snapshot_seq"], 1)
                    self.assertEqual(snap["hosts"]["primary"]["status"], "online")
                    self.assertEqual(snap["haproxy"]["status"], "online")
                    self.assertEqual(snap["telemetry"]["status"], "online")
                    self.assertEqual(len(snap["wire_events"]), 1)
                    self.assertEqual(snap["wire_events"][0]["target"], "replica_a")

                # Benchmarks endpoint: empty first, then loads real run_sql_benchmarks.py JSONs + auto-compares
                with urlopen(f"http://127.0.0.1:{dash_port}/api/monitor/benchmarks", timeout=3) as r:
                    bench_empty = json.loads(r.read())
                    self.assertEqual(bench_empty["status"], "empty")
                    self.assertIsNone(bench_empty["comparison"])

                results_dir.mkdir(parents=True, exist_ok=True)
                sample_meta = {
                    "server_addr": "192.168.1.38",
                    "table_row_counts": {"pickup_orders": 100000, "order_items": 200000, "users": 5000},
                    "planner_settings": {"work_mem": "4MB"},
                    "prepare_threshold": None,
                }
                (results_dir / "baseline.json").write_text(
                    json.dumps(
                        {
                            "run_id": "20261219_baseline",
                            "phase": "baseline",
                            "cache_state": "warm",
                            "parameters": {"as_of": "2026-11-30T23:59:59+08:00", "target_branch": "sta-mesa"},
                            "metadata": {**sample_meta, "alembic_revision": "20261207_0001", "indexes": []},
                            "scenarios": [
                                {
                                    "key": "branch_recent_orders",
                                    "title": "Scenario 2: Branch 30-Day Recent Orders",
                                    "rows_returned": 50,
                                    "timings": {"iterations": 20, "warm_median_ms": 120.0, "warm_p95_ms": 140.0},
                                    "explain": {
                                        "scan_nodes": ["Parallel Seq Scan"],
                                        "indexes_used": [],
                                        "execution_time_ms": 118.4,
                                        "shared_hit_blocks": 1000,
                                        "shared_read_blocks": 4000,
                                    },
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                (results_dir / "indexed.json").write_text(
                    json.dumps(
                        {
                            "run_id": "20261219_indexed",
                            "phase": "indexed",
                            "cache_state": "warm",
                            "parameters": {"as_of": "2026-11-30T23:59:59+08:00", "target_branch": "sta-mesa"},
                            "metadata": {
                                **sample_meta,
                                "alembic_revision": "20261218_0002",
                                "indexes": [{"tablename": "pickup_orders", "indexname": "idx_pickup_orders_branch_created"}],
                            },
                            "scenarios": [
                                {
                                    "key": "branch_recent_orders",
                                    "title": "Scenario 2: Branch 30-Day Recent Orders",
                                    "rows_returned": 50,
                                    "timings": {"iterations": 20, "warm_median_ms": 0.6, "warm_p95_ms": 0.9},
                                    "explain": {
                                        "scan_nodes": ["Index Scan"],
                                        "indexes_used": ["idx_pickup_orders_branch_created"],
                                        "execution_time_ms": 0.4,
                                        "shared_hit_blocks": 18,
                                        "shared_read_blocks": 0,
                                    },
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                with urlopen(f"http://127.0.0.1:{dash_port}/api/monitor/benchmarks", timeout=3) as r:
                    bench_loaded = json.loads(r.read())
                    self.assertEqual(bench_loaded["status"], "loaded")
                    self.assertEqual(len(bench_loaded["runs"]), 2)
                    self.assertIsNotNone(bench_loaded["comparison"])
                    self.assertEqual(bench_loaded["comparison"]["warnings"], [])
                    sc = bench_loaded["comparison"]["comparisons"][0]
                    self.assertEqual(sc["key"], "branch_recent_orders")
                    self.assertEqual(sc["speedup_x"], 200.0)

                # Malformed JSON payloads (list from node agent, string from telemetry) don't crash collector
                bad_collector = LiveMonitorCollector(
                    MonitorConfig(
                        fastapi_telemetry_url=f"http://127.0.0.1:{stub_port}/bad-telemetry",
                        node_agent_urls={"primary": f"http://127.0.0.1:{stub_port}/bad-node"},
                    )
                )
                bad_snap = bad_collector.poll_once()
                self.assertEqual(bad_snap["telemetry"]["status"], "error")
                self.assertEqual(bad_snap["hosts"]["primary"]["status"], "error")
                bad_collector.stop()

                # Path traversal must be rejected
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(f"http://127.0.0.1:{dash_port}/static/../app.py", timeout=3)
                self.assertIn(ctx.exception.code, (403, 404))
            finally:
                collector.stop()
                dash_server.shutdown()
                dash_server.server_close()
                stub_server.shutdown()
                stub_server.server_close()
                node_server.shutdown()
                node_server.server_close()


if __name__ == "__main__":
    unittest.main()
