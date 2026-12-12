import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app import Dashboard
from providers import SourceError, claude_snapshot, normalize_claude


def stream(windows=None, extra=()):
    info = {"status": "allowed", "unifiedWindows": windows} if windows is not None else {"status": "allowed"}
    lines = [{"type": "system", "subtype": "init"}, {"type": "rate_limit_event", "rate_limit_info": info}, *extra]
    return "\n".join(json.dumps(line) for line in lines) + "\n"


WINDOWS = {
    "five_hour": {"utilization": 0.2, "resetsAt": 1796403600, "status": "allowed"},
    "seven_day": {"utilization": 0.29, "resetsAt": 1796731200, "status": "allowed"},
}


class NormalizeTests(unittest.TestCase):
    def test_converts_fractions_to_percentages(self):
        result = normalize_claude(stream(WINDOWS))
        self.assertEqual(result["windows"], {
            "five_hour": {"used_percent": 20, "resets_at": 1796403600},
            "weekly": {"used_percent": 29, "resets_at": 1796731200},
        })

    def test_missing_window_is_blank_and_missing_event_is_an_error(self):
        result = normalize_claude(stream({"seven_day": WINDOWS["seven_day"]}))
        self.assertIsNone(result["windows"]["five_hour"])
        for output in (stream(), "not json\n", ""):
            with self.subTest(output=output), self.assertRaisesRegex(SourceError, "did not report quota"):
                normalize_claude(output)

    def test_expired_login_gets_a_specific_message(self):
        output = json.dumps({
            "type": "result", "is_error": True,
            "result": "Failed to authenticate: OAuth session expired and could not be refreshed",
        })
        with self.assertRaisesRegex(SourceError, "sign in again") as caught:
            normalize_claude(output)
        self.assertNotIn("OAuth", str(caught.exception))

    def test_out_of_range_utilization_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_claude(stream({"five_hour": {"utilization": 1.5, "resetsAt": 1796403600}}))


class RunTests(unittest.TestCase):
    def test_missing_cli_is_not_an_error(self):
        with patch("providers.shutil.which", return_value=None):
            self.assertIsNone(claude_snapshot(None))

    def test_runs_in_a_throwaway_directory_and_parses_output(self):
        done = subprocess.CompletedProcess([], 0, stream(WINDOWS).encode())
        with patch("providers.subprocess.run", return_value=done) as run:
            result = claude_snapshot("claude")
        command = run.call_args.args[0]
        self.assertEqual(command[0], "claude")
        self.assertIn("--no-session-persistence", command)
        self.assertNotEqual(Path(run.call_args.kwargs["cwd"]), Path.cwd())
        self.assertEqual(result["windows"]["five_hour"]["used_percent"], 20)

    def test_timeout_and_bad_output_become_source_errors(self):
        with patch("providers.subprocess.run", side_effect=subprocess.TimeoutExpired("claude", 1)):
            with self.assertRaisesRegex(SourceError, "timed out"):
                claude_snapshot("claude")
        done = subprocess.CompletedProcess([], 1, b"")
        with patch("providers.subprocess.run", return_value=done):
            with self.assertRaisesRegex(SourceError, "did not report quota"):
                claude_snapshot("claude")
        with patch("providers.subprocess.run", side_effect=OSError):
            with self.assertRaisesRegex(SourceError, "Could not read"):
                claude_snapshot("claude")


class DashboardClaudeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        for target in ("app.codex_snapshot", "app.antigravity_snapshot"):
            patcher = patch(target, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.live = {"observed_at": 1796400000, "windows": {"five_hour": None, "weekly": None}}
        self.file = {"observed_at": 1796389200, "windows": {
            "five_hour": {"used_percent": 5, "resets_at": None}, "weekly": None}}

    def claude_service(self, dashboard):
        return dashboard.refresh()["services"][2]

    def test_live_reading_wins_over_the_plugin_file_and_is_cached_for_a_minute(self):
        (self.data / "claude-code.json").write_text(json.dumps(self.file), encoding="utf-8")
        with patch("app.claude_snapshot", return_value=self.live) as live:
            dashboard = Dashboard(self.data, None)
            self.assertEqual(self.claude_service(dashboard)["snapshot"], self.live)
            dashboard.result = None
            self.claude_service(dashboard)
            self.assertEqual(live.call_count, 1)
            dashboard.claude_cache = (dashboard.claude_cache[0] - 61, self.live)
            dashboard.result = None
            self.claude_service(dashboard)
            self.assertEqual(live.call_count, 2)

    def test_uses_the_file_when_the_cli_is_missing(self):
        (self.data / "claude-code.json").write_text(json.dumps(self.file), encoding="utf-8")
        with patch("app.claude_snapshot", return_value=None):
            service = self.claude_service(Dashboard(self.data, None))
        self.assertEqual(service["status"], "available")
        self.assertEqual(service["snapshot"]["windows"]["five_hour"]["used_percent"], 5)

    def test_cli_failure_is_reported_and_the_file_is_only_a_stale_reading(self):
        (self.data / "claude-code.json").write_text(json.dumps(self.file), encoding="utf-8")
        with patch("app.claude_snapshot", side_effect=SourceError("sign in again")):
            service = self.claude_service(Dashboard(self.data, None))
        self.assertEqual((service["status"], service["message"]), ("stale", "sign in again"))
        self.assertEqual(service["snapshot"], self.file)

    def test_cli_failure_keeps_a_newer_live_reading_over_the_older_file(self):
        (self.data / "claude-code.json").write_text(json.dumps(self.file), encoding="utf-8")
        dashboard = Dashboard(self.data, None)
        with patch("app.claude_snapshot", return_value=self.live):
            self.claude_service(dashboard)
        dashboard.claude_cache = None
        dashboard.result = None
        with patch("app.claude_snapshot", side_effect=SourceError("down")):
            service = self.claude_service(dashboard)
        self.assertEqual((service["status"], service["snapshot"]), ("stale", self.live))

    def test_cli_failure_without_a_file_is_reported(self):
        with patch("app.claude_snapshot", side_effect=SourceError("down")):
            service = self.claude_service(Dashboard(self.data, None))
        self.assertEqual((service["status"], service["message"]), ("unavailable", "down"))
        with patch("app.claude_snapshot", return_value=None):
            self.assertEqual(self.claude_service(Dashboard(self.data, None))["status"], "waiting")
