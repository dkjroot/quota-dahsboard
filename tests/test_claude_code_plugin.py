import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app import ROOT, Dashboard
from providers import read_snapshot

PLUGIN = ROOT / "claude-code-plugin"
SCRIPT = PLUGIN / "scripts" / "quota_statusline.py"
sys.path.insert(0, str(SCRIPT.parent))
import quota_statusline  # noqa: E402

REPORT = {
    "model": {"id": "private"},
    "rate_limits": {
        "five_hour": {"used_percentage": 23.5, "resets_at": 1796407200},
        "seven_day": {"used_percentage": 41, "resets_at": 1796994000.0},
    },
}


class StatusLineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)

    def run_script(self, payload, *extra):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--data-dir", str(self.data), *extra],
            input=payload.encode("utf-8"), capture_output=True, timeout=10,
        )

    def test_snapshot_keeps_only_quota_and_dashboard_accepts_it(self):
        result = self.run_script(json.dumps(REPORT))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.decode().strip(), "5h 24% | wk 41%")
        text = (self.data / "claude-code.json").read_text(encoding="utf-8")
        self.assertNotIn("private", text)
        snapshot = read_snapshot(self.data / "claude-code.json")
        self.assertEqual(snapshot["windows"], {
            "five_hour": {"used_percent": 23.5, "resets_at": 1796407200},
            "weekly": {"used_percent": 41, "resets_at": 1796994000},
        })
        with patch("app.claude_snapshot", return_value=None), patch("app.codex_snapshot", return_value=None):
            service = Dashboard(self.data, None).refresh()["services"][2]
        self.assertEqual(service["status"], "available")
        self.assertEqual(list(self.data.glob(".claude-code-*")), [])

    def test_missing_or_bad_quota_leaves_existing_snapshot_alone(self):
        self.run_script(json.dumps(REPORT))
        before = (self.data / "claude-code.json").read_bytes()
        for payload in ("{}", "not json", json.dumps({"rate_limits": {"five_hour": {"used_percentage": 400}}})):
            with self.subTest(payload=payload):
                result = self.run_script(payload)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout.decode().strip(), "quota: waiting")
                self.assertEqual((self.data / "claude-code.json").read_bytes(), before)

    def test_single_window_and_quiet_mode(self):
        payload = json.dumps({"rate_limits": {"five_hour": {"used_percentage": 0}}})
        result = self.run_script(payload, "--quiet")
        self.assertEqual(result.stdout, b"")
        snapshot = read_snapshot(self.data / "claude-code.json")
        self.assertEqual(snapshot["windows"], {"five_hour": {"used_percent": 0, "resets_at": None}, "weekly": None})
        self.assertEqual(quota_statusline.format_line(snapshot), "5h 0% | wk --")

    def test_unwritable_directory_does_not_fail_the_status_line(self):
        blocker = self.data / "file"
        blocker.write_text("x")
        out = io.StringIO()
        code = quota_statusline.main(
            ["--data-dir", str(blocker / "sub")], stdin=io.BytesIO(json.dumps(REPORT).encode()), stdout=out,
        )
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().strip(), "5h 24% | wk 41%")


class ManifestTests(unittest.TestCase):
    def test_manifests_are_valid_and_linked(self):
        plugin = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        entry = market["plugins"][0]
        self.assertEqual(entry["name"], plugin["name"])
        self.assertTrue((ROOT / entry["source"] / ".claude-plugin" / "plugin.json").is_file())
        self.assertTrue((PLUGIN / "commands" / "setup.md").is_file())
