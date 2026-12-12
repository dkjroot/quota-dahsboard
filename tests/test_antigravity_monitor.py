from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import subprocess
from threading import Thread
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import antigravity_monitor as monitor
from app import Dashboard
from providers import SourceError, read_snapshot


OBSERVED = int(datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc).timestamp())


def make_summary_payload(groups):
    return {"response": {"groups": groups}}


def make_user_status_payload(models):
    return {
        "userStatus": {
            "email": "private@example.test",
            "name": "Private User",
            "cascadeModelConfigData": {
                "clientModelConfigs": models,
            },
        }
    }


class AntigravityNormalizeTests(unittest.TestCase):
    def test_normalizes_both_five_hour_and_weekly_from_quota_summary(self):
        payload = make_summary_payload([
            {
                "displayName": "Gemini Models",
                "buckets": [
                    {
                        "bucketId": "gemini-weekly",
                        "displayName": "Weekly Limit Remaining",
                        "window": "weekly",
                        "remainingFraction": 0.815,
                        "resetTime": "2026-12-10T12:00:00Z",
                    },
                    {
                        "bucketId": "gemini-5h",
                        "displayName": "Five Hour Limit Remaining",
                        "window": "5h",
                        "remainingFraction": 0.58,
                        "resetTime": "2026-12-04T15:00:00Z",
                    },
                ],
            },
            {
                "displayName": "Claude and GPT models",
                "buckets": [
                    {
                        "bucketId": "3p-weekly",
                        "displayName": "Weekly Limit Remaining",
                        "window": "weekly",
                        "remainingFraction": 0.65,
                        "resetTime": "2026-12-09T12:00:00Z",
                    },
                    {
                        "bucketId": "3p-5h",
                        "displayName": "Five Hour Limit Remaining",
                        "window": "5h",
                        "remainingFraction": 1,
                    },
                ],
            },
        ])
        snapshot = monitor.normalize_antigravity(payload, observed_at=OBSERVED)
        self.assertEqual(snapshot, {
            "observed_at": OBSERVED,
            "windows": {
                "five_hour": {"used_percent": 42, "resets_at": OBSERVED + 3 * 3600},
                "weekly": {"used_percent": 35, "resets_at": OBSERVED + 5 * 86400},
            },
        })

        gemini_only = monitor.normalize_antigravity(
            payload, observed_at=OBSERVED, model_filter="gemini"
        )
        self.assertEqual(gemini_only["windows"], {
            "five_hour": {"used_percent": 42, "resets_at": OBSERVED + 3 * 3600},
            "weekly": {"used_percent": 18.5, "resets_at": OBSERVED + 6 * 86400},
        })

        claude_only = monitor.normalize_antigravity(
            payload, observed_at=OBSERVED, model_filter="claude"
        )
        self.assertEqual(claude_only["windows"], {
            "five_hour": {"used_percent": 0, "resets_at": None},
            "weekly": {"used_percent": 35, "resets_at": OBSERVED + 5 * 86400},
        })

    def test_summary_handles_zero_hundred_and_ignores_unknown_windows(self):
        payload = make_summary_payload([
            {
                "displayName": "Gemini Models",
                "buckets": [
                    {"bucketId": "g-5h", "window": "5h", "remainingFraction": 1.0},
                    {"bucketId": "g-weekly", "window": "weekly", "remainingFraction": 0.0, "resetTime": "2026-12-10T12:00:00Z"},
                    {"bucketId": "g-monthly", "window": "monthly", "remainingFraction": 0.1},
                    {"bucketId": "g-bad", "window": "5h", "remainingFraction": True},
                ],
            }
        ])
        snapshot = monitor.normalize_antigravity(payload, observed_at=OBSERVED)
        self.assertEqual(snapshot["windows"], {
            "five_hour": {"used_percent": 0, "resets_at": None},
            "weekly": {"used_percent": 100, "resets_at": OBSERVED + 6 * 86400},
        })

    def test_legacy_user_status_fallback_classifies_windows_and_filters(self):
        payload = make_user_status_payload([
            {
                "label": "Gemini 4 Neon (Medium)",
                "quotaInfo": {
                    "remainingFraction": 0.815,
                    "resetTime": "2026-12-04T15:00:00Z",
                },
            },
            {
                "label": "Claude Sonnet 5.5 (Medium)",
                "quotaInfo": {
                    "remainingFraction": 0.35,
                    "resetTime": "2026-12-04T16:30:00Z",
                },
            },
            {
                "label": "Weekly Pool",
                "quotaInfo": {
                    "remainingFraction": 0.0,
                    "resetTime": "2026-12-10T12:00:00Z",
                },
            },
        ])
        all_pools = monitor.normalize_antigravity(payload, observed_at=OBSERVED)
        self.assertEqual(all_pools["windows"], {
            "five_hour": {"used_percent": 65, "resets_at": OBSERVED + 4 * 3600 + 1800},
            "weekly": {"used_percent": 100, "resets_at": OBSERVED + 6 * 86400},
        })

        gemini_only = monitor.normalize_antigravity(
            payload, observed_at=OBSERVED, model_filter="gemini"
        )
        self.assertEqual(gemini_only["windows"], {
            "five_hour": {"used_percent": 18.5, "resets_at": OBSERVED + 3 * 3600},
            "weekly": None,
        })

    def test_skips_missing_or_invalid_readings_without_fabricating_zero(self):
        payload = make_user_status_payload([
            {"label": "No Quota"},
            {"label": "Missing Remaining", "quotaInfo": {"resetTime": "2026-12-04T15:00:00Z"}},
            {"label": "Bool Remaining", "quotaInfo": {"remainingFraction": True, "resetTime": "2026-12-04T15:00:00Z"}},
            {"label": "Out Of Range", "quotaInfo": {"remainingFraction": 1.5, "resetTime": "2026-12-04T15:00:00Z"}},
            {"label": "Too Far Reset", "quotaInfo": {"remainingFraction": 0.5, "resetTime": "2027-01-01T00:00:00Z"}},
        ])
        snapshot = monitor.normalize_antigravity(payload, observed_at=OBSERVED)
        self.assertEqual(snapshot["windows"], {"five_hour": None, "weekly": None})

    def test_rejects_non_loopback_addresses(self):
        for bad in ("", "example.com:5387", "https://localhost:5387", "localhost"):
            with self.subTest(bad=bad):
                with self.assertRaises(monitor.MonitorError):
                    monitor.parse_ls_address(bad)


class AntigravityPublishTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)

    def test_collects_both_windows_from_quota_summary_rpc(self):
        payload = make_summary_payload([
            {
                "displayName": "Gemini Models",
                "buckets": [
                    {
                        "bucketId": "gemini-5h",
                        "window": "5h",
                        "remainingFraction": 0.72,
                        "resetTime": "2026-12-04T15:30:00Z",
                    },
                    {
                        "bucketId": "gemini-weekly",
                        "window": "weekly",
                        "remainingFraction": 0.45,
                        "resetTime": "2026-12-10T12:00:00Z",
                    },
                ],
            }
        ])
        seen = {}

        class FakeLS(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                seen["path"] = self.path
                seen["csrf"] = self.headers.get("x-codeium-csrf-token")
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with HTTPServer(("127.0.0.1", 0), FakeLS) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch("antigravity_monitor.time.time", return_value=OBSERVED):
                    result = monitor.collect_once(
                        self.data,
                        ls_address=f"127.0.0.1:{server.server_port}",
                        csrf_token="test-csrf-token",
                    )
            finally:
                server.shutdown()
                thread.join(timeout=2)

        self.assertEqual(seen["path"], monitor.QUOTA_SUMMARY_RPC_PATH)
        self.assertEqual(seen["csrf"], "test-csrf-token")
        snapshot_path = self.data / "antigravity.json"
        raw = snapshot_path.read_text(encoding="utf-8")
        self.assertNotIn("test-csrf-token", raw)
        self.assertEqual(read_snapshot(snapshot_path), result)
        self.assertEqual(result["windows"], {
            "five_hour": {"used_percent": 28, "resets_at": OBSERVED + 3 * 3600 + 1800},
            "weekly": {"used_percent": 55, "resets_at": OBSERVED + 6 * 86400},
        })

    def test_falls_back_to_user_status_when_quota_summary_returns_404(self):
        legacy = make_user_status_payload([
            {
                "label": "Gemini 4 Neon (Medium)",
                "quotaInfo": {
                    "remainingFraction": 0.72,
                    "resetTime": "2026-12-04T15:30:00Z",
                },
            }
        ])
        paths = []

        class FakeLegacyLS(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                paths.append(self.path)
                if self.path == monitor.QUOTA_SUMMARY_RPC_PATH:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps(legacy).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with HTTPServer(("127.0.0.1", 0), FakeLegacyLS) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch("antigravity_monitor.time.time", return_value=OBSERVED):
                    result = monitor.collect_once(
                        self.data,
                        ls_address=f"127.0.0.1:{server.server_port}",
                        csrf_token="test-csrf-token",
                    )
            finally:
                server.shutdown()
                thread.join(timeout=2)

        self.assertEqual(paths, [monitor.QUOTA_SUMMARY_RPC_PATH, monitor.USER_STATUS_RPC_PATH])
        raw = (self.data / "antigravity.json").read_text(encoding="utf-8")
        self.assertNotIn("private@example.test", raw)
        self.assertNotIn("Private User", raw)
        self.assertEqual(result["windows"]["five_hour"]["used_percent"], 28)
        self.assertIsNone(result["windows"]["weekly"])

    def test_failed_collection_leaves_previous_snapshot_intact(self):
        previous = {
            "observed_at": OBSERVED,
            "windows": {
                "five_hour": {"used_percent": 30, "resets_at": OBSERVED + 3600},
                "weekly": {"used_percent": 15, "resets_at": OBSERVED + 6 * 86400},
            },
        }
        monitor.write_snapshot(self.data, previous)
        before_bytes = (self.data / "antigravity.json").read_bytes()

        stderr = io.StringIO()
        with patch.object(monitor.sys, "stderr", stderr):
            exit_code = monitor.main([
                "--data-dir", str(self.data),
                "--ls-address", "127.0.0.1:1",
                "--csrf-token", "test-csrf-token",
                "--timeout", "0.2",
            ])
        self.assertEqual(exit_code, 1)
        self.assertIn("Antigravity quota collection failed:", stderr.getvalue())
        self.assertEqual((self.data / "antigravity.json").read_bytes(), before_bytes)

    def test_hook_mode_outputs_empty_json_and_exits_zero_on_failure(self):
        stdout = io.StringIO()
        with (
            patch.object(monitor.sys, "stdin", io.StringIO('{"hookEventName":"Stop"}')),
            patch.object(monitor.sys, "stdout", stdout),
        ):
            code = monitor.main([
                "--hook",
                "--data-dir", str(self.data),
                "--ls-address", "127.0.0.1:1",
                "--csrf-token", "test-csrf-token",
                "--timeout", "0.2",
            ])
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue().strip(), "{}")

    def test_default_data_dir_respects_environment_variable(self):
        with patch.dict("antigravity_monitor.os.environ", {"QUOTA_DASHBOARD_DATA_DIR": str(self.data)}):
            self.assertEqual(monitor.default_data_dir(), self.data)


class AntigravityCliPluginTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        self.cli_payload = {
            "status": "completed",
            "command": {
                "data": {
                    "groups": [
                        {
                            "description": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "window": "weekly",
                                    "remaining_fraction": 0.75,
                                    "reset_time": "2026-12-10T12:00:00Z",
                                },
                                {
                                    "id": "gemini-5h",
                                    "window": "5h",
                                    "remaining_fraction": 0.6,
                                    "reset_time": "2026-12-04T15:00:00Z",
                                },
                            ],
                        },
                        {
                            "description": "Claude and GPT models",
                            "buckets": [
                                {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1},
                                {"id": "3p-5h", "window": "5h", "remaining_fraction": 1},
                            ],
                        },
                    ]
                }
            },
        }

    def test_normalizes_agy_usage_json_payload(self):
        snapshot = monitor.normalize_antigravity(self.cli_payload, observed_at=OBSERVED)
        self.assertEqual(snapshot, {
            "observed_at": OBSERVED,
            "windows": {
                "five_hour": {"used_percent": 40, "resets_at": OBSERVED + 3 * 3600},
                "weekly": {"used_percent": 25, "resets_at": OBSERVED + 6 * 86400},
            },
        })

    def test_find_agy_checks_windows_localappdata_fallback(self):
        agy_exe = self.data / "agy" / "bin" / "agy.exe"
        agy_exe.parent.mkdir(parents=True)
        agy_exe.write_bytes(b"")
        with (
            patch("antigravity_monitor.os", SimpleNamespace(name="nt", environ={"LOCALAPPDATA": str(self.data)})),
            patch("antigravity_monitor.shutil.which", return_value=None),
        ):
            self.assertEqual(monitor.find_agy(), str(agy_exe))

    def test_antigravity_snapshot_returns_none_when_cli_is_missing(self):
        with patch("antigravity_monitor.find_agy", return_value=None):
            self.assertIsNone(monitor.antigravity_snapshot())

    def test_antigravity_snapshot_runs_agy_usage_json_in_throwaway_dir(self):
        done = subprocess.CompletedProcess([], 0, json.dumps(self.cli_payload).encode("utf-8"))
        with (
            patch("antigravity_monitor.find_agy", return_value="agy.exe"),
            patch("antigravity_monitor.subprocess.run", return_value=done) as run,
            patch("antigravity_monitor.time.time", return_value=OBSERVED),
        ):
            snapshot = monitor.antigravity_snapshot()
        self.assertEqual(run.call_args.args[0], ["agy.exe", "usage", "--json"])
        self.assertNotEqual(Path(run.call_args.kwargs["cwd"]), Path.cwd())
        self.assertEqual(snapshot["windows"]["five_hour"]["used_percent"], 40)
        self.assertEqual(snapshot["windows"]["weekly"]["used_percent"], 25)

    def test_antigravity_snapshot_timeout_and_failure_raise_source_error(self):
        with (
            patch("antigravity_monitor.find_agy", return_value="agy.exe"),
            patch("antigravity_monitor.subprocess.run", side_effect=subprocess.TimeoutExpired("agy.exe", 5)),
        ):
            with self.assertRaisesRegex(SourceError, "timed out"):
                monitor.antigravity_snapshot()
        failed = subprocess.CompletedProcess([], 1, b"")
        with (
            patch("antigravity_monitor.find_agy", return_value="agy.exe"),
            patch("antigravity_monitor.subprocess.run", return_value=failed),
        ):
            with self.assertRaisesRegex(SourceError, "did not report quota"):
                monitor.antigravity_snapshot()

    def test_dashboard_polls_antigravity_on_six_hour_schedule_and_manual_refresh(self):
        live_one = {"observed_at": OBSERVED, "windows": {
            "five_hour": {"used_percent": 15, "resets_at": OBSERVED + 3600},
            "weekly": {"used_percent": 20, "resets_at": OBSERVED + 6 * 86400},
        }}
        live_two = {"observed_at": OBSERVED + 100, "windows": {
            "five_hour": {"used_percent": 30, "resets_at": OBSERVED + 3600},
            "weekly": {"used_percent": 25, "resets_at": OBSERVED + 6 * 86400},
        }}
        with (
            patch("app.codex_snapshot", return_value=None),
            patch("app.claude_snapshot", return_value=None),
            patch("app.antigravity_snapshot", side_effect=[live_one, live_two]) as agy,
            patch("time.time", return_value=OBSERVED) as clock,
        ):
            dashboard = Dashboard(self.data, None)
            first = dashboard.scheduled_refresh()["services"][1]
            self.assertEqual((first["status"], first["snapshot"]), ("available", live_one))
            clock.return_value = OBSERVED + 21599
            cached = dashboard.scheduled_refresh()["services"][1]
            self.assertEqual(cached["snapshot"], live_one)
            self.assertEqual(agy.call_count, 1)
            manual = dashboard.scheduled_refresh(manual=True)["services"][1]
            self.assertEqual(manual["snapshot"], live_two)
            self.assertEqual(agy.call_count, 2)

    def test_dashboard_antigravity_falls_back_to_file_and_reports_cli_failure_as_stale(self):
        saved = {"observed_at": OBSERVED, "windows": {
            "five_hour": {"used_percent": 12, "resets_at": None},
            "weekly": {"used_percent": 8, "resets_at": None},
        }}
        (self.data / "antigravity.json").write_text(json.dumps(saved), encoding="utf-8")
        with (
            patch("app.codex_snapshot", return_value=None),
            patch("app.claude_snapshot", return_value=None),
            patch("app.antigravity_snapshot", return_value=None),
        ):
            service = Dashboard(self.data, None).refresh()["services"][1]
            self.assertEqual((service["status"], service["snapshot"]), ("available", saved))
        with (
            patch("app.codex_snapshot", return_value=None),
            patch("app.claude_snapshot", return_value=None),
            patch("app.antigravity_snapshot", side_effect=SourceError("agy offline")),
        ):
            service = Dashboard(self.data, None).refresh()["services"][1]
            self.assertEqual((service["status"], service["message"], service["snapshot"]), ("stale", "agy offline", saved))
