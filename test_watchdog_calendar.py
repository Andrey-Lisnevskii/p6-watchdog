"""Регрессия календарного фильтра Watchdog; без сети и реальных уведомлений."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

with patch.dict(os.environ, {"GH_READ_TOKEN": "unit-test"}):
    import watchdog as w


def msk(month, day, hour=12, minute=0):
    return datetime(2027, month, day, hour, minute, tzinfo=w.MSK)


class CalendarTests(unittest.TestCase):
    def test_known_calendar(self):
        cases = [(1, 1, False), (1, 8, False), (1, 9, False), (1, 10, False),
                 (1, 11, True), (1, 16, False), (1, 17, False),
                 (2, 20, True), (2, 22, False), (2, 23, False),
                 (3, 8, False), (4, 30, True), (5, 3, False), (5, 10, False),
                 (6, 14, False), (11, 4, False), (11, 5, False), (12, 31, False)]
        with patch.object(w, "http", side_effect=AssertionError("Network forbidden")) as net:
            for month, day, expected in cases:
                with self.subTest(month=month, day=day):
                    self.assertEqual(w.is_workday(msk(month, day)), expected)
            net.assert_not_called()

    def test_all_365_days_monthly_counts(self):
        # КонсультантПлюс: 247 рабочих и 118 нерабочих дней.
        dates = [msk(1, 1) + timedelta(days=n) for n in range(365)]
        counts = [sum(w.is_workday(d) for d in dates if d.month == m) for m in range(1, 13)]
        self.assertEqual(counts, [15, 19, 22, 22, 19, 21, 22, 22, 22, 21, 20, 22])
        self.assertEqual(sum(counts), 247)

    def test_moscow_midnight(self):
        self.assertFalse(w.is_workday(datetime(2026, 12, 31, 21, tzinfo=timezone.utc)))
        self.assertTrue(w.is_workday(datetime(2027, 1, 10, 21, tzinfo=timezone.utc)))
        self.assertFalse(w.is_workday(datetime(2027, 1, 15, 21, tzinfo=timezone.utc)))

    def test_work_hours(self):
        for hour, minute, expected in [(9, 29, False), (9, 30, True), (17, 30, True), (17, 31, False)]:
            self.assertEqual(w.is_working_time(msk(1, 11, hour, minute)), expected)
        self.assertTrue(w.is_working_time(msk(2, 20)))
        self.assertFalse(w.is_working_time(msk(2, 22)))

    def test_other_year_confirmed_and_unknown(self):
        d = datetime(2028, 1, 15, 12, tzinfo=w.MSK)
        for code, expected in [(b"0", True), (b"1", False), (b"2", True),
                               (b"100", False), (b"101", False), (b"199", False),
                               (b"", False), (b"unexpected", False)]:
            with self.subTest(code=code), patch.object(w, "http", return_value=code):
                self.assertEqual(w.is_workday(d), expected)
        with patch.object(w, "http", side_effect=TimeoutError):
            self.assertFalse(w.is_workday(d))


class MainTests(unittest.TestCase):
    def test_nonworking_days_no_state_or_network_or_notification(self):
        for day in (msk(1, 1, 17, 1), msk(1, 16), msk(2, 22)):
            with self.subTest(day=day), patch.object(w, "datetime") as clock, \
                    patch.object(w, "http") as http, patch.object(w, "check_runs") as runs, \
                    patch.object(w, "check_bot") as bot, patch.object(w, "check_minutes") as minutes, \
                    patch.object(w, "notify") as notify, patch("builtins.open") as opened, \
                    patch.dict(os.environ, {"TEST_ALERT": "1"}):
                clock.now.return_value = day.astimezone(timezone.utc)
                w.main()
                for mock in (http, runs, bot, minutes, notify, opened):
                    mock.assert_not_called()

    def test_working_days_existing_checks_and_state(self):
        for day in (msk(1, 11), msk(2, 20)):
            with self.subTest(day=day), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(w, "STATE_FILE", str(Path(tmp) / "state.json")), \
                    patch.object(w, "datetime") as clock, \
                    patch.object(w, "check_runs", return_value=({}, None)) as runs, \
                    patch.object(w, "check_telegram_in_log", return_value={}) as logs, \
                    patch.object(w, "check_bot", return_value={}) as bot, \
                    patch.object(w, "check_minutes", return_value={}) as minutes, \
                    patch.object(w, "scan_agent_logs", return_value=[]) as scan, \
                    patch.object(w, "minutes_line", return_value="") as line, \
                    patch.object(w, "notify") as notify, patch.dict(os.environ, {"TEST_ALERT": ""}):
                clock.now.return_value = day.astimezone(timezone.utc)
                w.main()
                runs.assert_called_once_with(day.astimezone(timezone.utc), True)
                logs.assert_called_once_with(None)
                for mock in (bot, minutes, scan, line):
                    mock.assert_called_once()
                notify.assert_not_called()
                self.assertTrue(Path(w.STATE_FILE).exists())


if __name__ == "__main__":
    unittest.main()
