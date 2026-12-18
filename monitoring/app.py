"""Standalone full-screen live DBMS operations dashboard server (Windows 2 — JC).

Zero Node/npm required: serves the offline `kro.`-themed HTML/CSS/SVG/JS UI and
read-only `/api/monitor/snapshot` JSON endpoint using Python 3.11+ stdlib `http.server`.

Usage (from repo root):
    python monitoring/app.py
"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import sys
from typing import Any

# Allow running both `python monitoring/app.py` and `python -m monitoring.app`
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from monitoring.collector import LiveMonitorCollector, MonitorConfig


STATIC_DIR = Path(__file__).resolve().parent / "static"
EXPLICIT_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".ico": "image/x-icon",
}


def create_dashboard_server(
    config: MonitorConfig, start_polling: bool = True
) -> tuple[ThreadingHTTPServer, LiveMonitorCollector]:
    collector = LiveMonitorCollector(config)
    if start_polling:
        collector.start()

    class DashboardHandler(BaseHTTPRequestHandler):
        def _send_bytes(
            self, status: int, content_type: str, body: bytes, no_store: bool = True
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            if no_store:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            self._send_bytes(
                status,
                "application/json; charset=utf-8",
                json.dumps(payload).encode("utf-8"),
            )

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {"status": "ok"})
                return
            if path == "/api/monitor/snapshot":
                self._send_json(200, collector.latest_snapshot())
                return
            if path == "/api/monitor/benchmarks":
                self._send_json(200, collector.load_saved_benchmarks())
                return
            if path == "/" or path == "/index.html":
                target = STATIC_DIR / "index.html"
                if not target.is_file():
                    self._send_json(500, {"error": "Dashboard index.html missing"})
                    return
                self._send_bytes(
                    200, "text/html; charset=utf-8", target.read_bytes(), no_store=False
                )
                return
            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                candidate = (STATIC_DIR / rel).resolve()
                try:
                    candidate.relative_to(STATIC_DIR.resolve())
                except ValueError:
                    self._send_json(403, {"error": "Forbidden"})
                    return
                if not candidate.is_file():
                    self._send_json(404, {"error": "Asset not found"})
                    return
                mime = EXPLICIT_MIME_TYPES.get(candidate.suffix.lower())
                if not mime:
                    guessed, _ = mimetypes.guess_type(str(candidate))
                    mime = f"{guessed or 'application/octet-stream'}; charset=utf-8"
                self._send_bytes(
                    200,
                    mime,
                    candidate.read_bytes(),
                    no_store=False,
                )
                return

            self._send_json(404, {"error": "Not found"})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer((config.host, config.port), DashboardHandler)
    return server, collector


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Standalone kro. Live DBMS Operations Dashboard (Windows 2 — JC)."
    )
    parser.add_argument(
        "--env-file",
        default=str(Path(__file__).resolve().parent / ".env"),
        help="Path to local .env file (default: monitoring/.env).",
    )
    parser.add_argument("--host", default=None, help="Override MONITOR_HOST.")
    parser.add_argument("--port", type=int, default=None, help="Override MONITOR_PORT.")
    args = parser.parse_args()

    config = MonitorConfig.from_env(Path(args.env_file))
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port

    server, collector = create_dashboard_server(config, start_polling=True)
    print(
        f"kro. Live DBMS Operations Dashboard running at "
        f"http://{config.host}:{config.port}/ (Ctrl+C to stop)"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        collector.stop()
        server.server_close()


if __name__ == "__main__":
    main()
