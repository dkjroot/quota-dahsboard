"""Local Python server for the quota dashboard."""

import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock
import time

from providers import SourceError, claude_snapshot, codex_snapshot, read_source
from refresh_schedule import schedule


CLAUDE_CACHE_SECONDS = 60
MAX_AUTO_REFRESH_SECONDS = 6 * 60 * 60
ROOT = Path(__file__).resolve().parent
SERVICES = {"codex": "Codex", "antigravity": "Antigravity", "claude-code": "Claude Code"}
ASSETS = {
    "/": ("index.html", "text/html"),
    "/dashboard.js": ("dashboard.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
}


class Dashboard:
    def __init__(self, data_dir, codex, claude=None):
        self.data_dir = data_dir
        self.codex = codex
        self.claude = claude
        self.claude_cache = None
        self.previous = {}
        self.result = None
        self.lock = Lock()

    def scheduled_refresh(self, manual=False):
        # The server owns the interval, including for older tabs and restarts.
        with schedule(self.data_dir) as state:
            cached = state.get("dashboard-result")
            if not manual and not state.due("dashboard-attempt"):
                return (cached or {"checked_at": None, "services": []}) | {"preference": state.preference()}
            if cached and self.result is None:
                self.previous = {s["id"]: s["snapshot"] for s in cached["services"]}
            result = self.refresh()
            state.put("dashboard-attempt", result["checked_at"])
            state.put("dashboard-result", result)
            return result | {"preference": state.preference()}

    def read_claude(self):
        """Ask the Claude Code CLI at most once a minute.

        If the CLI is missing, use the plugin's file. If it fails, report the
        failure and show the plugin's file only as a stale reading.
        """
        if self.claude_cache and time.monotonic() - self.claude_cache[0] < CLAUDE_CACHE_SECONDS:
            return self.claude_cache[1]
        try:
            snapshot = claude_snapshot(self.claude)
        except SourceError:
            try:
                saved = read_source(self.data_dir, "claude-code")
            except SourceError:
                saved = None
            known = self.previous.get("claude-code")
            if saved and (not known or saved["observed_at"] > known["observed_at"]):
                self.previous["claude-code"] = saved
            raise
        if snapshot is None:
            return read_source(self.data_dir, "claude-code")
        self.claude_cache = (time.monotonic(), snapshot)
        return snapshot

    def refresh(self, max_age=0):
        previous_result = self.result
        with self.lock:
            if self.result is not previous_result:
                return self.result
            if max_age and self.result is not None:
                age = time.time() - self.result["checked_at"]
                if 0 <= age < max_age:
                    return self.result
            services = []
            for key, name in SERVICES.items():
                fallback = partial(codex_snapshot, self.codex) if key == "codex" else None
                try:
                    if key == "claude-code":
                        snapshot = self.read_claude()
                    else:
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
        elif self.path == "/api/settings":
            with schedule(self.server.dashboard.data_dir) as state:
                preference = state.preference()
            self.respond(json.dumps(preference).encode(), "application/json")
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
        elif self.path == "/api/settings":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 256:
                    raise ValueError()
                seconds = json.loads(self.rfile.read(length))["seconds"]
                with schedule(self.server.dashboard.data_dir) as state:
                    preference = state.configure(seconds)
            except (ValueError, KeyError, TypeError):
                self.respond(b"Invalid refresh interval", "text/plain", 400)
                return
            self.respond(json.dumps(preference).encode(), "application/json")
        elif self.path != "/api/refresh":
            self.respond(b"Page not found", "text/plain", 404)
        else:
            max_age = self.headers.get("X-Quota-Max-Age", "0")
            if not max_age.isascii() or not max_age.isdecimal() or len(max_age) > 5:
                self.respond(b"Invalid refresh interval", "text/plain", 400)
                return
            seconds = int(max_age)
            if seconds != 0 and not 30 <= seconds <= MAX_AUTO_REFRESH_SECONDS:
                self.respond(b"Invalid refresh interval", "text/plain", 400)
                return
            manual = self.headers.get("X-Quota-Manual") == "1"
            self.respond(json.dumps(self.server.dashboard.scheduled_refresh(manual)).encode("utf-8"), "application/json")


def create_server(port, data_dir, codex=None, claude=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.local_hosts = {f"{host}:{server.server_port}" for host in ("127.0.0.1", "localhost")}
    if server.server_port == 80:
        server.local_hosts.update(("127.0.0.1", "localhost"))
    server.dashboard = Dashboard(data_dir, codex, claude)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8866)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "quota-data")
    parser.add_argument("--codex", help="path to the Codex executable")
    parser.add_argument("--claude", help="path to the Claude Code executable")
    args = parser.parse_args()

    with create_server(args.port, args.data_dir, args.codex, args.claude) as server:
        print(f"Quota Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
