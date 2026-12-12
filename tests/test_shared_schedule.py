from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from app import Dashboard
from antigravity_monitor import collect_scheduled, MonitorError
from refresh_schedule import schedule
from providers import SourceError


class SharedScheduleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)

    def test_dashboard_restart_and_two_minute_requests_reuse_six_hour_result(self):
        with (patch("app.codex_snapshot", return_value=None) as codex,
              patch("app.antigravity_snapshot", return_value=None) as agy,
              patch("app.claude_snapshot", return_value=None) as claude,
              patch("time.time", return_value=1796389200) as clock):
            first = Dashboard(self.data, None).scheduled_refresh()
            for seconds in (120, 240, 21599):
                clock.return_value = 1796389200 + seconds
                self.assertEqual(Dashboard(self.data, None).scheduled_refresh(), first)
            self.assertEqual((codex.call_count, agy.call_count, claude.call_count), (1, 1, 1))
            clock.return_value += 1
            Dashboard(self.data, None).scheduled_refresh()
            self.assertEqual((codex.call_count, agy.call_count, claude.call_count), (2, 2, 2))

    def test_failed_claude_checks_are_also_throttled(self):
        with (patch("app.codex_snapshot", return_value=None),
              patch("app.antigravity_snapshot", return_value=None),
              patch("app.claude_snapshot", side_effect=SourceError("offline")) as live):
            first = Dashboard(self.data, None).scheduled_refresh()
            second = Dashboard(self.data, None).scheduled_refresh()
            self.assertEqual(first, second)
            live.assert_called_once()

    def test_off_blocks_automatic_checks_but_manual_still_works(self):
        with schedule(self.data) as state:
            state.configure(0)
        with (patch("app.codex_snapshot", return_value=None),
              patch("app.antigravity_snapshot", return_value=None) as agy,
              patch("app.claude_snapshot", return_value=None) as claude,
              patch("antigravity_monitor.collect_once") as antigravity):
            self.assertIsNone(Dashboard(self.data, None).scheduled_refresh()["checked_at"])
            collect_scheduled(self.data)
            agy.assert_not_called()
            claude.assert_not_called()
            antigravity.assert_not_called()
            Dashboard(self.data, None).scheduled_refresh(manual=True)
            agy.assert_called_once()
            claude.assert_called_once()

    def test_antigravity_turn_hooks_and_failures_share_persistent_throttle(self):
        with patch("antigravity_monitor.collect_once", side_effect=MonitorError("offline")) as collect:
            with self.assertRaises(MonitorError):
                collect_scheduled(self.data)
            collect_scheduled(self.data)
            collect.assert_called_once()

    def test_shorter_setting_expires_to_six_hours(self):
        with patch("time.time", return_value=1796389200) as clock:
            with schedule(self.data) as state:
                state.configure(120)
                state.put("antigravity-attempt", clock.return_value)
            clock.return_value += 120
            with schedule(self.data) as state:
                self.assertTrue(state.due("antigravity-attempt"))
                state.put("antigravity-attempt", clock.return_value)
            clock.return_value = 1796389200 + 21600
            with schedule(self.data) as state:
                self.assertEqual(state.preference(), {"seconds": 21600})
                self.assertFalse(state.due("antigravity-attempt"))

    def test_concurrent_dashboard_instances_share_one_check(self):
        with (patch("app.codex_snapshot", return_value=None) as codex,
              patch("app.antigravity_snapshot", return_value=None) as agy,
              patch("app.claude_snapshot", return_value=None) as claude,
              ThreadPoolExecutor(max_workers=2) as pool):
            results = list(pool.map(lambda _: Dashboard(self.data, None).scheduled_refresh(), range(2)))
            self.assertEqual(results[0], results[1])
            codex.assert_called_once()
            agy.assert_called_once()
            claude.assert_called_once()
