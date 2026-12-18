"""Unit and live HTTP integration tests for monitoring/ (Windows 2 — JC)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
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

    def test_parse_haproxy_csv(self) -> None:
        parsed = parse_haproxy_csv(SAMPLE_HAPROXY_CSV)
        self.assertEqual(parsed["status"], "online")
        self.assertEqual(parsed["write"]["status"], "UP")
        self.assertEqual(parsed["write"]["total_conn"], 42)
        self.assertEqual(parsed["read"]["total_conn"], 100)
        servers = {s["name"]: s for s in parsed["read"]["servers"]}
        self.assertEqual(servers["replica_a_diane"]["share_pct"], 60.0)
        self.assertEqual(servers["replica_a_diane"]["status"], "UP")
        self.assertEqual(servers["replica_b_rei"]["share_pct"], 40.0)
        self.assertEqual(servers["replica_b_rei"]["status"], "DOWN")
        self.assertEqual(servers["replica_b_rei"]["chkfail"], 3)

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

                # Probe dashboard static assets & MIME headers
                with urlopen(f"http://127.0.0.1:{dash_port}/", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn("text/html", r.headers.get("Content-Type", ""))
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
