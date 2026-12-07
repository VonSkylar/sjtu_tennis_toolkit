import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from sjtu_tennis_toolkit.config import (
    HUXIAOMING_COURT_SCOPE_ALL,
    HUXIAOMING_COURT_SCOPE_INDOOR,
    HUXIAOMING_COURT_SCOPE_OUTDOOR,
    default_date_range_text,
)
from sjtu_tennis_toolkit.constants import (
    CLOSE_HOUR,
    DEFAULT_CHECK_INTERVAL_SECONDS,
    DEFAULT_MONITOR_START_HOUR,
)
from sjtu_tennis_toolkit.monitor_state import (
    DEFAULT_MONITOR_END_TIME_TEXT,
    DEFAULT_MONITOR_START_TIME_TEXT,
    DEFAULT_MONITOR_VENUE_KEYS,
    describe_monitor_ui_state,
    load_monitor_ui_state,
    monitor_end_time_options,
    monitor_start_time_options,
    normalize_monitor_ui_state,
    save_monitor_ui_state,
)


class NormalizeMonitorUiStateTest(unittest.TestCase):
    def test_dropdown_time_options_cover_open_to_close_hours(self) -> None:
        starts = monitor_start_time_options()
        ends = monitor_end_time_options()
        self.assertEqual(starts[0], "07:00")
        self.assertEqual(starts[-1], "21:00")
        self.assertEqual(ends[0], "08:00")
        self.assertEqual(ends[-1], "22:00")
        self.assertEqual(len(starts), 15)
        self.assertEqual(len(ends), 15)

    def test_empty_input_yields_shipped_defaults(self) -> None:
        now = dt.datetime(2026, 6, 6, 10, 0)
        state = normalize_monitor_ui_state(now=now)
        self.assertEqual(state.venue_keys, DEFAULT_MONITOR_VENUE_KEYS)
        self.assertEqual(state.huxiaoming_court_scope, HUXIAOMING_COURT_SCOPE_ALL)
        self.assertTrue(state.use_default_dates)
        self.assertEqual(state.date_text, default_date_range_text(now))
        self.assertEqual(state.start_time_text, DEFAULT_MONITOR_START_TIME_TEXT)
        self.assertEqual(state.end_time_text, DEFAULT_MONITOR_END_TIME_TEXT)
        self.assertEqual(state.interval_seconds, DEFAULT_CHECK_INTERVAL_SECONDS)
        self.assertTrue(state.auto_order_enabled)

    def test_use_default_dates_recomputes_rolling_range(self) -> None:
        now = dt.datetime(2026, 6, 8, 12, 30)
        state = normalize_monitor_ui_state(
            ("east",),
            "all",
            "2026-01-01",
            True,
            "18:00",
            "22:00",
            15,
            False,
            now=now,
        )
        self.assertTrue(state.use_default_dates)
        self.assertEqual(state.date_text, default_date_range_text(now))

    def test_custom_dates_preserved_when_valid(self) -> None:
        now = dt.datetime(2026, 6, 8, 12, 30)
        state = normalize_monitor_ui_state(
            ("huxiaoming",),
            "只要室内场",
            "2026-06-10~2026-06-12",
            False,
            "17:00",
            "21:00",
            25,
            False,
            now=now,
        )
        self.assertFalse(state.use_default_dates)
        self.assertEqual(state.date_text, "2026-06-10~2026-06-12")
        self.assertEqual(state.venue_keys, ("huxiaoming",))
        self.assertEqual(state.huxiaoming_court_scope, HUXIAOMING_COURT_SCOPE_INDOOR)
        self.assertEqual(state.start_time_text, "17:00")
        self.assertEqual(state.end_time_text, "21:00")
        self.assertEqual(state.interval_seconds, 25)
        self.assertFalse(state.auto_order_enabled)

    def test_invalid_custom_date_falls_back_to_rolling_default(self) -> None:
        now = dt.datetime(2026, 6, 8, 10, 0)
        state = normalize_monitor_ui_state(
            date_text="not-a-date",
            use_default_dates=False,
            now=now,
        )
        self.assertTrue(state.use_default_dates)
        self.assertEqual(state.date_text, default_date_range_text(now))

    def test_invalid_hours_or_order_fall_back_to_defaults(self) -> None:
        state = normalize_monitor_ui_state(
            start_time_text="20:00",
            end_time_text="19:00",
        )
        self.assertEqual(state.start_time_text, f"{DEFAULT_MONITOR_START_HOUR:02d}:00")
        self.assertEqual(state.end_time_text, f"{CLOSE_HOUR:02d}:00")

        state2 = normalize_monitor_ui_state(
            start_time_text="05:00",
            end_time_text="23:00",
        )
        self.assertEqual(state2.start_time_text, f"{DEFAULT_MONITOR_START_HOUR:02d}:00")
        self.assertEqual(state2.end_time_text, f"{CLOSE_HOUR:02d}:00")

    def test_invalid_interval_venue_and_scope_fall_back(self) -> None:
        for bad_interval in (0, 5, -1, True, "abc", None):
            state = normalize_monitor_ui_state(
                venue_keys=("unknown",),
                huxiaoming_court_scope="bad",
                interval_seconds=bad_interval,
            )
            self.assertEqual(state.venue_keys, DEFAULT_MONITOR_VENUE_KEYS)
            self.assertEqual(state.huxiaoming_court_scope, HUXIAOMING_COURT_SCOPE_ALL)
            self.assertEqual(state.interval_seconds, DEFAULT_CHECK_INTERVAL_SECONDS)

    def test_describe_labels_state(self) -> None:
        state = normalize_monitor_ui_state(
            ("huxiaoming",),
            HUXIAOMING_COURT_SCOPE_OUTDOOR,
            "2026-06-10",
            False,
            "18:00",
            "21:00",
            15,
            True,
        )
        self.assertIn("胡晓明网球场（胡晓明：只要室外场）", describe_monitor_ui_state(state))
        self.assertIn("18:00-21:00", describe_monitor_ui_state(state))


class MonitorUiStateFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "monitor_state.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_file_yields_defaults(self) -> None:
        now = dt.datetime(2026, 6, 6, 9, 0)
        state = load_monitor_ui_state(self.path, now=now)
        self.assertEqual(state.venue_keys, DEFAULT_MONITOR_VENUE_KEYS)
        self.assertTrue(state.use_default_dates)
        self.assertEqual(state.date_text, default_date_range_text(now))

    def test_round_trip_preserves_custom_settings(self) -> None:
        save_monitor_ui_state(
            ("east",),
            "all",
            "2026-06-15,2026-06-16",
            False,
            "18:00",
            "21:00",
            30,
            False,
            path=self.path,
        )
        state = load_monitor_ui_state(self.path)
        self.assertEqual(state.venue_keys, ("east",))
        self.assertFalse(state.use_default_dates)
        self.assertEqual(state.date_text, "2026-06-15,2026-06-16")
        self.assertEqual(state.start_time_text, "18:00")
        self.assertEqual(state.end_time_text, "21:00")
        self.assertEqual(state.interval_seconds, 30)
        self.assertFalse(state.auto_order_enabled)

    def test_default_dates_mode_does_not_freeze_old_date_string(self) -> None:
        day1 = dt.datetime(2026, 6, 6, 9, 0)
        day2 = dt.datetime(2026, 6, 7, 9, 0)
        save_monitor_ui_state(
            ("east", "huxiaoming"),
            "all",
            default_date_range_text(day1),
            True,
            "17:00",
            "22:00",
            20,
            True,
            path=self.path,
            now=day1,
        )
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(payload["use_default_dates"])
        self.assertEqual(payload["date_text"], "")

        reloaded = load_monitor_ui_state(self.path, now=day2)
        self.assertEqual(reloaded.date_text, default_date_range_text(day2))

    def test_corrupt_json_and_unwritable_path_are_safe(self) -> None:
        self.path.write_text("{broken", encoding="utf-8")
        state = load_monitor_ui_state(self.path)
        self.assertEqual(state.venue_keys, DEFAULT_MONITOR_VENUE_KEYS)

        directory = Path(self._tmp.name) / "dir"
        directory.mkdir()
        saved = save_monitor_ui_state(("east",), path=directory)
        self.assertEqual(saved.venue_keys, ("east",))


if __name__ == "__main__":
    unittest.main()
