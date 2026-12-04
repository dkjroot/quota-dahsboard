from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
from threading import Thread
import tempfile
import unittest
from unittest.mock import patch

import antigravity_monitor as monitor
from providers import read_snapshot


OBSERVED = int(datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc).timestamp())


def make_payload(models):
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
    def test_converts_remaining_fraction_and_classifies_five_hour_window(self):
        payload = make_payload([
            {
                "label": "Gemini 4 Neon (High)",
                "quotaInfo": {
                    "remainingFraction": 0.58,
                    "resetTime": "2026-12-04T15:00:00Z",
                },
            },
        ])
        snapshot = monitor.normalize_antigravity(payload, observed_at=OBSERVED)
        self.assertEqual(snapshot, {
            "observed_at": OBSERVED,
            "windows": {
                "five_hour": {"used_percent": 42, "resets_at": OBSERVED + 3 * 3600},
                "weekly": None,
            },
        })

    def test_classifies_weekly_window_and_handles_zero_and_hundred_percent(self):
        payload = make_payload([
            {
                "label": "Gemini 4 Carbon (Low)",
                "quotaInfo": {
                    "remainingFraction": 1.0,
                    "resetTime": "2026-12-04T14:00:00Z",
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
        snapshot = monitor.normalize_antigravity(payload, observed_at=OBSERVED)
        self.assertEqual(snapshot["windows"]["five_hour"], {
            "used_percent": 0,
            "resets_at": OBSERVED + 2 * 3600,
        })
        self.assertEqual(snapshot["windows"]["weekly"], {
            "used_percent": 100,
            "resets_at": OBSERVED + 6 * 86400,
        })

    def test_picks_highest_usage_pool_and_supports_model_filter(self):
        payload = make_payload([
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
        ])
        all_pools = monitor.normalize_antigravity(payload, observed_at=OBSERVED)
        self.assertEqual(all_pools["windows"]["five_hour"], {
            "used_percent": 65,
            "resets_at": OBSERVED + 4 * 3600 + 1800,
        })

        gemini_only = monitor.normalize_antigravity(
            payload, observed_at=OBSERVED, model_filter="gemini"
        )
        self.assertEqual(gemini_only["windows"]["five_hour"], {
            "used_percent": 18.5,
            "resets_at": OBSERVED + 3 * 3600,
        })

    def test_skips_missing_or_invalid_readings_without_fabricating_zero(self):
        payload = make_payload([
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

    def test_collects_from_local_rpc_writes_dashboard_compatible_snapshot_without_pii(self):
        payload = make_payload([
            {
                "label": "Gemini 4 Neon (Medium)",
                "quotaInfo": {
                    "remainingFraction": 0.72,
                    "resetTime": "2026-12-04T15:30:00Z",
                },
            }
        ])
        seen_headers = {}

        class FakeLS(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                seen_headers["path"] = self.path
                seen_headers["csrf"] = self.headers.get("x-codeium-csrf-token")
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

        self.assertEqual(seen_headers["path"], monitor.RPC_PATH)
        self.assertEqual(seen_headers["csrf"], "test-csrf-token")
        snapshot_path = self.data / "antigravity.json"
        raw = snapshot_path.read_text(encoding="utf-8")
        self.assertNotIn("private@example.test", raw)
        self.assertNotIn("Private User", raw)
        self.assertNotIn("test-csrf-token", raw)
        self.assertEqual(read_snapshot(snapshot_path), result)

    def test_failed_collection_leaves_previous_snapshot_intact(self):
        previous = {
            "observed_at": OBSERVED,
            "windows": {
                "five_hour": {"used_percent": 30, "resets_at": OBSERVED + 3600},
                "weekly": None,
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
