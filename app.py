"""Local Python server for the quota dashboard."""

import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock
import time

from providers import SourceError, codex_snapshot, read_source


ROOT = Path(__file__).resolve().parent
SERVICES = {"codex": "Codex", "antigravity": "Antigravity", "claude-code": "Claude Code"}
ASSETS = {
    "/": ("index.html", "text/html"),
    "/dashboard.js": ("dashboard.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
}


class Dashboard:
    def __init__(self, data_dir, codex):
        self.data_dir = data_dir
        self.codex = codex
        self.previous = {}
        self.result = None
        self.lock = Lock()

    def refresh(self):
        previous_result = self.result
        with self.lock:
            if self.result is not previous_result:
                return self.result
            services = []
            for key, name in SERVICES.items():
                fallback = partial(codex_snapshot, self.codex) if key == "codex" else None
                try:
                    snapshot = read_source(self.data_dir, key, fallback)
                    message = None
                    status = "available" if snapshot else "waiting"
                    self.previous[key] = snapshot
                except SourceError as error:
                    snapshot = self.previous.get(key)
                    message = str(error)
                    status = "stale" if snapshot else "unavailable"
                services.append({
                    "id": key, "name": name, "status": status,
                    "snapshot": snapshot, "message": message,
                })
            self.result = {"checked_at": int(time.time()), "services": services}
            return self.result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, content, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def local_host(self):
        return self.headers.get("Host") in self.server.local_hosts

    def do_GET(self):
        if not self.local_host():
            self.respond(b"Invalid host", "text/plain", 403)
        elif self.path in ASSETS:
            filename, content_type = ASSETS[self.path]
            self.respond((ROOT / "web" / filename).read_bytes(), content_type)
        else:
            self.respond(b"Page not found", "text/plain", 404)

    def do_POST(self):
        host = self.headers.get("Host")
        if (
            not self.local_host()
            or self.headers.get("Origin") not in (None, f"http://{host}")
            or self.headers.get("X-Quota-Refresh") != "1"
        ):
            self.respond(b"Forbidden", "text/plain", 403)
        elif self.path != "/api/refresh":
            self.respond(b"Page not found", "text/plain", 404)
        else:
            self.respond(json.dumps(self.server.dashboard.refresh()).encode("utf-8"), "application/json")


def create_server(port, data_dir, codex=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.local_hosts = {f"{host}:{server.server_port}" for host in ("127.0.0.1", "localhost")}
    if server.server_port == 80:
        server.local_hosts.update(("127.0.0.1", "localhost"))
    server.dashboard = Dashboard(data_dir, codex)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "quota-data")
    parser.add_argument("--codex", help="path to the Codex executable")
    args = parser.parse_args()

    with create_server(args.port, args.data_dir, args.codex) as server:
        print(f"Quota Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
