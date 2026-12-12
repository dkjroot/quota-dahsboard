from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import ROOT, Dashboard, create_server, main
from providers import SourceError, codex_snapshot, find_windows_codex_desktop, normalize_codex, request_limits


OBSERVED = 1796389200
REPORT = {"observed_at": OBSERVED, "windows": {
    "five_hour": {"used_percent": 0, "resets_at": None},
    "weekly": {"used_percent": 23.5, "resets_at": 1796994000},
}}


class CodexTests(unittest.TestCase):
    def test_windows_uses_registered_desktop_when_codex_is_missing_from_path(self):
        desktop = r"C:\Program Files\WindowsApps\OpenAI.Codex\app\resources\codex.exe"
        with (
            patch("providers.os", SimpleNamespace(name="nt")),
            patch("providers.shutil.which", return_value=None) as find_on_path,
            patch("providers.find_windows_codex_desktop", return_value=desktop),
            patch("providers.request_limits", return_value={}) as request,
        ):
            codex_snapshot(None)
        find_on_path.assert_called_once_with("codex.exe")
        request.assert_called_once_with([desktop, "app-server"])

    def test_windows_path_and_explicit_executables_take_precedence(self):
        on_path = r"C:\Tools\codex.exe"
        explicit = r"C:\Other\codex.exe"
        with (
            patch("providers.os", SimpleNamespace(name="nt")),
            patch("providers.shutil.which", return_value=on_path),
            patch("providers.find_windows_codex_desktop") as desktop,
            patch("providers.request_limits", return_value={}) as request,
        ):
            codex_snapshot(None)
            request.assert_called_once_with([on_path, "app-server"])
            request.reset_mock()
            codex_snapshot(explicit)
            request.assert_called_once_with([explicit, "app-server"])
        desktop.assert_not_called()

    def test_windows_desktop_lookup_handles_a_failed_package_query(self):
        with (
            patch("providers.os", SimpleNamespace(environ={"SystemRoot": "C:/Windows"})),
            patch("providers.subprocess.CREATE_NO_WINDOW", 0, create=True),
            patch("providers.subprocess.run", side_effect=subprocess.TimeoutExpired("powershell", 5)),
        ):
            self.assertIsNone(find_windows_codex_desktop())

    def test_matches_windows_by_duration_in_main_bucket(self):
        weekly = {"windowDurationMins": 10080, "usedPercent": 40, "resetsAt": 1796994000}
        five_hours = {"windowDurationMins": 300, "usedPercent": 10}
        result = normalize_codex({
            "rateLimitsByLimitId": {
                "codex": {"primary": weekly, "secondary": five_hours},
                "other": {"primary": {"windowDurationMins": 300, "usedPercent": 100}},
            },
            "rateLimits": {"primary": {"windowDurationMins": 10080, "usedPercent": 99}},
        })
        self.assertEqual(result["windows"], {
            "five_hour": {"used_percent": 10, "resets_at": None},
            "weekly": {"used_percent": 40, "resets_at": 1796994000},
        })

    def test_legacy_weekly_only_and_unrelated_window(self):
        result = normalize_codex({"rateLimits": {
            "primary": {"windowDurationMins": 10080, "usedPercent": 0},
            "secondary": {"windowDurationMins": 1440, "usedPercent": 55},
        }})
        self.assertIsNone(result["windows"]["five_hour"])
        self.assertEqual(result["windows"]["weekly"]["used_percent"], 0)
        self.assertEqual(normalize_codex({"rateLimits": {
            "limitId": "other", "primary": {"windowDurationMins": 10080, "usedPercent": 55},
        }})["windows"], {"five_hour": None, "weekly": None})

    def test_stdio_handshake_sends_only_quota_request(self):
        fixture = textwrap.dedent("""
            import json
            initialize = json.loads(input())
            assert initialize['method'] == 'initialize'
            print(json.dumps({'id': initialize['id'], 'result': {}}), flush=True)
            assert json.loads(input()) == {'method': 'initialized'}
            request = json.loads(input())
            assert request['method'] == 'account/rateLimits/read'
            print(json.dumps({'method': 'irrelevant/notification', 'params': {}}), flush=True)
            print(json.dumps({'id': request['id'], 'result': {'rateLimits': {}}}), flush=True)
        """)
        self.assertEqual(request_limits([sys.executable, "-c", fixture]), {"rateLimits": {}})

    def test_stdio_timeout_is_bounded(self):
        with self.assertRaisesRegex(SourceError, "timed out"):
            request_limits([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.2)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        for target in ("app.claude_snapshot", "app.antigravity_snapshot"):
            patcher = patch(target, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, name, report=REPORT):
        (self.data / f"{name}.json").write_text(json.dumps(report), encoding="utf-8")

    def test_launch_uses_default_or_explicit_port(self):
        for args, port in (([], 8866), (["--port", "9000"], 9000)):
            with self.subTest(args=args):
                with (
                    patch.object(sys, "argv", ["app.py", *args]),
                    patch("app.create_server") as serve,
                    patch("builtins.print"),
                ):
                    main()
                serve.assert_called_once_with(port, ROOT / "quota-data", None, None, None)

    def test_prefers_local_codex_and_strips_extra_data(self):
        self.write("codex", dict(REPORT, unrelated="private"))
        with patch("app.codex_snapshot") as live:
            service = Dashboard(self.data, None).refresh()["services"][0]
            live.assert_not_called()
        self.assertEqual(service["snapshot"], REPORT)

    def test_automatic_refresh_reuses_recent_result_and_manual_bypasses_it(self):
        dashboard = Dashboard(self.data, None)
        with (
            patch("app.codex_snapshot", return_value=REPORT) as live,
            patch("app.time.time", return_value=OBSERVED) as clock,
        ):
            first = dashboard.refresh(max_age=21600)
            clock.return_value += 21599
            self.assertIs(dashboard.refresh(max_age=21600), first)
            live.assert_called_once()
            clock.return_value += 1
            second = dashboard.refresh(max_age=21600)
            self.assertEqual(second["checked_at"], OBSERVED + 21600)
            self.assertEqual(live.call_count, 2)
            self.assertIsNot(dashboard.refresh(), second)
            self.assertEqual(live.call_count, 3)

    def test_partial_updates_and_errors_are_isolated(self):
        self.write("antigravity")
        dashboard = Dashboard(self.data, None)
        with patch("app.codex_snapshot", side_effect=SourceError("Codex unavailable")) as live:
            first = dashboard.refresh()["services"]
            self.assertEqual([service["status"] for service in first], ["unavailable", "available", "waiting"])
            self.write("antigravity", {"observed_at": OBSERVED, "windows": {
                "five_hour": {"used_percent": True},
            }})
            self.write("claude-code", {"observed_at": OBSERVED, "windows": {"weekly": None}})
            second = dashboard.refresh()["services"]
        self.assertEqual(live.call_count, 2)
        self.assertEqual(second[1]["status"], "stale")
        self.assertEqual(second[1]["snapshot"], REPORT)
        self.assertEqual(second[2]["snapshot"]["windows"], {"five_hour": None, "weekly": None})

    def test_http_refresh_reads_latest_file_and_rejects_other_origins(self):
        self.write("codex")
        with create_server(0, self.data) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                def request(method, path, headers=None, body=None):
                    client.request(method, path, body=body, headers=headers or {})
                    response = client.getresponse()
                    return response.status, response.read()

                self.assertEqual(request("GET", "/")[0], 200)
                self.assertEqual(request("GET", "/quota-data/codex.json")[0], 404)
                self.assertEqual(request("POST", "/api/refresh")[0], 403)
                headers = {"X-Quota-Refresh": "1", "X-Quota-Manual": "1"}
                self.assertEqual(request("POST", "/api/refresh", headers | {"Host": "other.test"})[0], 403)
                self.assertEqual(request("POST", "/api/refresh", headers | {"Origin": "https://other.test"})[0], 403)
                auto_headers = {"X-Quota-Refresh": "1", "X-Quota-Max-Age": "21600"}
                self.assertEqual(request("POST", "/api/refresh", headers | {"X-Quota-Max-Age": "21601"})[0], 400)
                self.assertEqual(json.loads(request("POST", "/api/refresh", headers)[1])["services"][2]["status"], "waiting")
                self.write("claude-code")
                automatic = request("POST", "/api/refresh", auto_headers)
                self.assertEqual(automatic[0], 200)
                self.assertEqual(json.loads(automatic[1])["services"][2]["status"], "waiting")
                # Older tabs may ask every two minutes or omit the interval.
                for legacy in ({"X-Quota-Max-Age": "120"}, {}):
                    cached = request("POST", "/api/refresh", {"X-Quota-Refresh": "1"} | legacy)
                    self.assertEqual(json.loads(cached[1])["services"][2]["status"], "waiting")
                status, payload = request("POST", "/api/refresh", headers)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(payload)["services"][2]["snapshot"], REPORT)
                self.assertEqual(json.loads(request("GET", "/api/settings")[1]), {"seconds": 21600})
                settings_headers = {"X-Quota-Refresh": "1", "Content-Type": "application/json"}
                self.assertEqual(request("POST", "/api/settings", settings_headers, '{"seconds":17}')[0], 400)
                self.assertEqual(request("POST", "/api/settings", settings_headers | {"Origin": "https://other.test"}, '{"seconds":0}')[0], 403)
                changed = request("POST", "/api/settings", settings_headers, '{"seconds":0}')
                self.assertEqual(json.loads(changed[1]), {"seconds": 0})
                self.assertEqual(json.loads(request("POST", "/api/refresh", auto_headers)[1])["preference"], {"seconds": 0})
            finally:
                client.close()
                server.shutdown()
