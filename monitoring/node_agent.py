"""Lightweight read-only OS metrics agent (similar to Prometheus node_exporter).

Run on any participating laptop (Primary, Replica A, Replica B, or API host) during
Gate 3-5 demos so Windows 2 (JC)'s monitoring dashboard can display real CPU %, RAM %,
Disk Read/Write MB/s, and Network KB/s alongside PostgreSQL internals.

Usage (Windows PowerShell / Anaconda Prompt):
    python monitoring/node_agent.py --node-name primary --host 127.0.0.1 --port 9100
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import platform
import socket
import threading
import time
from typing import Any

try:
    import psutil
except ImportError as exc:  # pragma: no cover - verified by unit tests
    psutil = None
    _PSUTIL_IMPORT_ERROR = str(exc)
else:
    _PSUTIL_IMPORT_ERROR = None


class HostMetricsSampler:
    """Thread-safe delta sampler for real CPU, RAM, Disk I/O, and Network I/O."""

    def __init__(self, node_name: str) -> None:
        if psutil is None:
            raise RuntimeError(
                f"psutil is required for node_agent.py ({_PSUTIL_IMPORT_ERROR}). "
                "Install with: pip install psutil"
            )
        self.node_name = node_name
        self._lock = threading.Lock()
        # Prime CPU & I/O counters so the first HTTP sample has a real baseline
        psutil.cpu_percent(interval=None)
        self._last_ts = time.monotonic()
        self._last_disk = psutil.disk_io_counters()
        self._last_net = psutil.net_io_counters()

    def sample(self) -> dict[str, Any]:
        with self._lock:
            now_mono = time.monotonic()
            dt = max(now_mono - self._last_ts, 0.05)

            cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
            mem = psutil.virtual_memory()
            ram_pct = round(float(mem.percent), 1)
            ram_used_mb = round(mem.used / (1024 * 1024), 1)
            ram_total_mb = round(mem.total / (1024 * 1024), 1)

            disk = psutil.disk_io_counters()
            disk_read_mb_s = 0.0
            disk_write_mb_s = 0.0
            if disk is not None and self._last_disk is not None:
                d_read = max(0, disk.read_bytes - self._last_disk.read_bytes)
                d_write = max(0, disk.write_bytes - self._last_disk.write_bytes)
                disk_read_mb_s = round((d_read / (1024 * 1024)) / dt, 3)
                disk_write_mb_s = round((d_write / (1024 * 1024)) / dt, 3)
            self._last_disk = disk

            net = psutil.net_io_counters()
            net_rx_kb_s = 0.0
            net_tx_kb_s = 0.0
            if net is not None and self._last_net is not None:
                d_rx = max(0, net.bytes_recv - self._last_net.bytes_recv)
                d_tx = max(0, net.bytes_sent - self._last_net.bytes_sent)
                net_rx_kb_s = round((d_rx / 1024) / dt, 2)
                net_tx_kb_s = round((d_tx / 1024) / dt, 2)
            self._last_net = net
            self._last_ts = now_mono

            return {
                "node": self.node_name,
                "hostname": socket.gethostname(),
                "os": f"{platform.system()} {platform.release()}",
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "cpu_pct": cpu_pct,
                "ram_pct": ram_pct,
                "ram_used_mb": ram_used_mb,
                "ram_total_mb": ram_total_mb,
                "disk_read_mb_s": disk_read_mb_s,
                "disk_write_mb_s": disk_write_mb_s,
                "net_rx_kb_s": net_rx_kb_s,
                "net_tx_kb_s": net_tx_kb_s,
            }


def create_node_agent_server(
    host: str, port: int, node_name: str
) -> ThreadingHTTPServer:
    sampler = HostMetricsSampler(node_name=node_name)

    class NodeAgentHandler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {"status": "ok", "node": node_name})
            elif path == "/metrics":
                self._send_json(200, sampler.sample())
            else:
                self._send_json(404, {"error": "Not found"})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # Keep console clean during 1s polling

    return ThreadingHTTPServer((host, port), NodeAgentHandler)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read-only psutil host metrics exporter for kro. DBMS monitoring."
    )
    parser.add_argument(
        "--node-name",
        default="primary",
        help="Logical node label (api, primary, replica_a, replica_b).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host (keep 127.0.0.1 until Gate 4 private LAN).",
    )
    parser.add_argument("--port", type=int, default=9100, help="Bind port (default 9100).")
    args = parser.parse_args()

    server = create_node_agent_server(args.host, args.port, args.node_name)
    print(
        f"Node metrics agent ({args.node_name}) listening on "
        f"http://{args.host}:{args.port}/metrics (Ctrl+C to stop)"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
