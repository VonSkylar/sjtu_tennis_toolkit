"""Tests for the unified Python runtime, desktop launcher, and legacy state migration."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from sjtu_tennis_toolkit import desktop, runtime

ROOT = Path(__file__).resolve().parents[1]


class RuntimeTest(unittest.TestCase):
    def test_resolve_extension_dir_prefers_repo_and_falls_back_to_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_ext = root / "repo_ext"
            bundle_ext = root / "bundle_ext"
            bundle_ext.mkdir()
            (bundle_ext / "manifest.json").write_text("{}", encoding="utf-8")

            with (
                patch.object(runtime, "REPO_EXTENSION_DIR", repo_ext),
                patch.object(runtime, "BUNDLED_EXTENSION_DIR", bundle_ext),
            ):
                self.assertEqual(runtime.resolve_extension_dir(), bundle_ext)

            repo_ext.mkdir()
            (repo_ext / "manifest.json").write_text("{}", encoding="utf-8")
            with (
                patch.object(runtime, "REPO_EXTENSION_DIR", repo_ext),
                patch.object(runtime, "BUNDLED_EXTENSION_DIR", bundle_ext),
            ):
                self.assertEqual(runtime.resolve_extension_dir(), repo_ext)

    def test_load_booking_rules_and_venue_url(self) -> None:
        rules = runtime.load_booking_rules()
        self.assertEqual(rules["schoolOrigin"], "https://sports.sjtu.edu.cn")
        self.assertIn("east", rules["venues"])
        self.assertIn("huxiaoming", rules["venues"])

        east_url = runtime.venue_url(rules, "east")
        self.assertTrue(east_url.startswith("https://sports.sjtu.edu.cn/pc/?locale=zh#/apointmentDetails/1/"))
        self.assertIn(rules["venues"]["east"]["id"], east_url)
        with self.assertRaises(ValueError):
            runtime.venue_url(rules, "nonexistent")

    def test_runtime_file_lists_match_across_packaging_files(self) -> None:
        from extension.tools import package as ext_package

        expected = list(runtime.EXTENSION_RUNTIME_FILES)
        self.assertEqual(ext_package.FILES, expected)

        setup_text = (ROOT / "setup.py").read_text(encoding="utf-8")
        manifest_in_lines = [
            line.removeprefix("include extension/").strip()
            for line in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
            if line.strip().startswith("include extension/")
        ]
        self.assertEqual(manifest_in_lines, expected)
        for rel in expected:
            self.assertIn(f'"{rel}"', setup_text)
            self.assertTrue((ROOT / "extension" / rel).is_file(), rel)

    def test_read_legacy_desktop_state_parses_valid_and_ignores_corrupt_or_expired(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            self.assertEqual(runtime.read_legacy_desktop_state(work, now_ms=1_000_000), {})

            (work / "monitor_state.json").write_text(
                json.dumps(
                    {
                        "venue_keys": ["east"],
                        "huxiaoming_court_scope": "indoor",
                        "date_text": "2026-12-10",
                        "use_default_dates": False,
                        "start_time": "18:00",
                        "end_time": "21:00",
                        "interval_seconds": 15,
                        "auto_order_enabled": False,
                    }
                ),
                encoding="utf-8",
            )
            (work / "rush_state.json").write_text(
                json.dumps(
                    {
                        "venue_key": "huxiaoming",
                        "huxiaoming_court_scope": "indoor",
                        "court": 6,
                        "release_time": "12:00:00",
                        "time_ranges": ["20:00-21:00"],
                        "submit_mode": "click",
                    }
                ),
                encoding="utf-8",
            )
            # Active cooldown in Beijing time (2026-12-08 00:10+08:00)
            (work / "rate_limit_until.txt").write_text("2026-12-08T00:10", encoding="utf-8")

            now_before = 1_796_600_000_000  # 2026-12-07T07:33:20Z (~15:33 CST)
            migrated = runtime.read_legacy_desktop_state(work, now_ms=now_before)
            self.assertEqual(
                migrated["settings"]["monitor"],
                {
                    "venues": ["east"],
                    "scope": "indoor",
                    "dateText": "2026-12-10",
                    "useDefaultDates": False,
                    "start": 18,
                    "end": 21,
                    "interval": 15,
                    "autoOrder": False,
                },
            )
            self.assertEqual(
                migrated["settings"]["rush"],
                {
                    "venue": "huxiaoming",
                    "scope": "indoor",
                    "court": 6,
                    "releaseTime": "12:00:00",
                    "times": ["20:00-21:00"],
                    "submitMode": "click",
                },
            )
            self.assertGreater(migrated["cooldown"], now_before)

            # Corrupt files & expired cooldown are ignored gracefully
            (work / "monitor_state.json").write_text("{corrupt", encoding="utf-8")
            (work / "rush_state.json").write_text("[]", encoding="utf-8")
            (work / "rate_limit_until.txt").write_text("2020-01-01T00:10", encoding="utf-8")
            self.assertEqual(runtime.read_legacy_desktop_state(work, now_ms=now_before), {})

    def test_read_legacy_rolling_dates_fills_date_text_and_preserves_auto_order_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "monitor_state.json").write_text(
                json.dumps(
                    {
                        "venue_keys": ["east"],
                        "huxiaoming_court_scope": "all",
                        "date_text": "",
                        "use_default_dates": True,
                        "start_time": "17:00",
                        "end_time": "22:00",
                        "interval_seconds": 25,
                        "auto_order_enabled": False,
                    }
                ),
                encoding="utf-8",
            )
            # 2026-12-07 15:00:00+08:00 (after 12:00 releaseHour, before 21:00 closeHour-1) -> 8 days
            now_ms = 1_796_626_800_000
            migrated = runtime.read_legacy_desktop_state(work, now_ms=now_ms)
            mon = migrated["settings"]["monitor"]
            self.assertEqual(mon["useDefaultDates"], True)
            self.assertEqual(mon["autoOrder"], False)
            self.assertEqual(mon["interval"], 25)
            self.assertEqual(mon["dateText"], "2026-12-07~2026-12-14")

    def test_setup_clean_helper_only_cleans_inside_build_base(self) -> None:
        import setup as root_setup

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_pkg = root / "sjtu_tennis_toolkit"
            source_pkg.mkdir()
            (source_pkg / "sentinel.py").write_text("# keep\n", encoding="utf-8")

            outside_dir = root / "outside"
            (outside_dir / "sjtu_tennis_toolkit").mkdir(parents=True)
            (outside_dir / "sjtu_tennis_toolkit" / "keep.py").write_text("# keep\n", encoding="utf-8")

            build_base = root / "build"
            build_lib = build_base / "lib"
            (build_lib / "sjtu_tennis_toolkit").mkdir(parents=True)
            (build_lib / "sjtu_tennis_toolkit" / "stale.py").write_text("# stale\n", encoding="utf-8")

            # Must refuse to delete source tree or directories outside build_base
            self.assertFalse(root_setup._safe_clean_build_pkg_dir(root, build_base, repo_root=root))
            self.assertTrue((source_pkg / "sentinel.py").is_file())
            self.assertFalse(root_setup._safe_clean_build_pkg_dir(outside_dir, build_base, repo_root=root))
            self.assertTrue((outside_dir / "sjtu_tennis_toolkit" / "keep.py").is_file())

            # Must clean stale package dir when build_lib is inside build_base
            self.assertTrue(root_setup._safe_clean_build_pkg_dir(build_lib, build_base, repo_root=root))
            self.assertFalse((build_lib / "sjtu_tennis_toolkit").exists())


class DesktopLauncherTest(unittest.TestCase):
    def test_build_chromium_launch_args_and_desktop_url(self) -> None:
        ext_dir = ROOT / "extension"
        args = desktop.build_chromium_launch_args(ext_dir)
        resolved = str(ext_dir.resolve())
        self.assertIn(f"--disable-extensions-except={resolved}", args)
        self.assertIn(f"--load-extension={resolved}", args)
        self.assertIn("--autoplay-policy=no-user-gesture-required", args)
        self.assertEqual(
            desktop.desktop_panel_url("abcdefghijklmnop"),
            "chrome-extension://abcdefghijklmnop/sidepanel.html?desktop=1",
        )

    def test_run_desktop_missing_extension_returns_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_ext = Path(tmp) / "missing"
            with patch.object(desktop, "_show_error") as show_err:
                code = desktop.run_desktop(profile_dir=Path(tmp) / "profile", extension_dir=missing_ext)
            self.assertEqual(code, 1)
            show_err.assert_called_once()

    def test_real_chromium_desktop_mode_and_legacy_migration(self) -> None:
        ext_dir = ROOT / "extension"
        errors: list[str] = []
        with tempfile.TemporaryDirectory(prefix="sjtu-desktop-work-") as work_dir, tempfile.TemporaryDirectory(
            prefix="sjtu-desktop-test-"
        ) as profile, sync_playwright() as p:
            work = Path(work_dir)
            (work / "monitor_state.json").write_text(
                json.dumps(
                    {
                        "venue_keys": ["east"],
                        "huxiaoming_court_scope": "all",
                        "date_text": "",
                        "use_default_dates": True,
                        "start_time": "18:00",
                        "end_time": "21:00",
                        "interval_seconds": 33,
                        "auto_order_enabled": False,
                    }
                ),
                encoding="utf-8",
            )
            (work / "rush_state.json").write_text(
                json.dumps(
                    {
                        "venue_key": "huxiaoming",
                        "huxiaoming_court_scope": "indoor",
                        "court": 7,
                        "release_time": "12:00:00",
                        "time_ranges": ["20:00-21:00", "21:00-22:00"],
                        "submit_mode": "api",
                    }
                ),
                encoding="utf-8",
            )
            legacy = runtime.read_legacy_desktop_state(work)
            context = p.chromium.launch_persistent_context(
                profile,
                channel="chromium",
                headless=True,
                no_viewport=True,
                ignore_default_args=["--enable-automation"],
                args=desktop.build_chromium_launch_args(ext_dir),
            )
            try:
                worker = (
                    context.service_workers[0]
                    if context.service_workers
                    else context.wait_for_event("serviceworker", timeout=15000)
                )
                ext_id = worker.url.split("/")[2]

                migrated = desktop._seed_legacy_state(worker, legacy)
                self.assertTrue(migrated)

                page = desktop.open_desktop_popup(context, worker, ext_id)
                page.on("pageerror", lambda err: errors.append(str(err)))
                self.assertEqual(len(context.pages), 1)

                desktop._restart_service_worker_and_reload(context, page)
                page.wait_for_function(
                    "() => document.querySelector('[name=dateText]').value.length > 0",
                    timeout=10000,
                )

                has_desktop_class = page.evaluate("() => document.body.classList.contains('desktop-mode')")
                has_columns = page.evaluate(
                    "() => Boolean(document.querySelector('.desktop-col-left') && document.querySelector('.desktop-col-right'))"
                )
                status_detail = page.locator("#status-detail").text_content()
                state_resp = page.evaluate("() => chrome.runtime.sendMessage({ type: 'GET_STATE' })")

                self.assertTrue(has_desktop_class)
                self.assertTrue(has_columns)
                self.assertIsNone(page.viewport_size)
                self.assertEqual(status_detail, "桌面版 · 关全部窗口退出，仅关此窗可从学校页扩展图标重开")
                self.assertTrue(state_resp["ok"])
                self.assertEqual(state_resp["data"]["settings"]["monitor"]["interval"], 33)
                self.assertTrue(state_resp["data"]["settings"]["monitor"]["useDefaultDates"])
                self.assertFalse(state_resp["data"]["settings"]["monitor"]["autoOrder"])
                self.assertEqual(state_resp["data"]["settings"]["rush"]["court"], 7)
                self.assertEqual(errors, [])

                # Edit monitor, switch to rush within 500ms debounce, edit rush, and verify both persist
                page.fill("#monitor-form [name=interval]", "45")
                page.click("#mode-rush")
                page.wait_for_function("() => !document.getElementById('rush-form').hidden")
                page.select_option("#rush-form [name=court]", "6")
                page.wait_for_timeout(800)
                both_resp = page.evaluate("() => chrome.runtime.sendMessage({ type: 'GET_STATE' })")
                self.assertEqual(both_resp["data"]["settings"]["monitor"]["interval"], 45)
                self.assertEqual(both_resp["data"]["settings"]["rush"]["court"], 6)

                # Switch to rush mode (5 time rows) and verify it fits cleanly without clipping
                rush_layout = page.evaluate("""() => {
                  const startBox = document.getElementById('start').getBoundingClientRect();
                  const openBox = document.getElementById('open-venue').getBoundingClientRect();
                  return {
                    innerHeight: window.innerHeight,
                    scrollHeight: document.documentElement.scrollHeight,
                    mainBottom: Math.round(document.querySelector('main').getBoundingClientRect().bottom),
                    startHeight: startBox.height,
                    openHeight: openBox.height,
                  };
                }""")
                self.assertLessEqual(rush_layout["mainBottom"], 820)
                self.assertLessEqual(rush_layout["scrollHeight"], rush_layout["innerHeight"])
                self.assertGreater(rush_layout["startHeight"], 0)
                self.assertGreater(rush_layout["openHeight"], 0)

                # Edit monitor, switch to rush within 500ms debounce, reset rush, and verify monitor stays intact
                page.click("#mode-monitor")
                page.fill("#monitor-form [name=interval]", "55")
                page.click("#mode-rush")
                page.wait_for_function("() => !document.getElementById('rush-form').hidden")
                page.click("#reset")
                page.wait_for_function("() => document.querySelector('#rush-form [name=court]').value === '4'")
                self.assertEqual(page.input_value("#monitor-form [name=interval]"), "55")
                page.wait_for_timeout(700)
                after_reset_resp = page.evaluate("() => chrome.runtime.sendMessage({ type: 'GET_STATE' })")
                self.assertEqual(after_reset_resp["data"]["settings"]["monitor"]["interval"], 55)
                self.assertEqual(after_reset_resp["data"]["settings"]["rush"]["venue"], "east")
                self.assertEqual(after_reset_resp["data"]["settings"]["rush"]["court"], 4)

                # Verify that migrating a second time is a no-op
                state_before = re.sub(r"\s+", "", json.dumps(after_reset_resp["data"]["settings"]))
                active_worker = context.service_workers[0]
                self.assertFalse(
                    desktop._seed_legacy_state(
                        active_worker,
                        {"settings": {"monitor": {"interval": 99}}},
                    )
                )
                state_after_resp = page.evaluate("() => chrome.runtime.sendMessage({ type: 'GET_STATE' })")
                state_after = re.sub(r"\s+", "", json.dumps(state_after_resp["data"]["settings"]))
                self.assertEqual(state_before, state_after)

                # Verify chrome.tabs.create opens a separate normal browser window while controller stays a popup
                with context.expect_page(timeout=10000):
                    windows = active_worker.evaluate(
                        """async () => {
                          await chrome.tabs.create({ url: "about:blank", active: true });
                          const allWins = await chrome.windows.getAll();
                          return allWins.map(w => ({ id: w.id, type: w.type }));
                        }"""
                    )
                self.assertEqual(len(windows), 2)
                self.assertEqual(sorted(w["type"] for w in windows), ["normal", "popup"])
                self.assertEqual(len(context.pages), 2)
            finally:
                context.close()


if __name__ == "__main__":
    unittest.main()
