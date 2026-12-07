import datetime as dt
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

from sjtu_tennis_toolkit.config import china_epoch_ms
from sjtu_tennis_toolkit.gui import web_app
from sjtu_tennis_toolkit.gui.web_app import (
    DesktopController,
    DesktopHttpServer,
    _TaskEventSink,
    _find_app_browser,
    _resolve_extension_dir,
)
from sjtu_tennis_toolkit.models import Slot
from sjtu_tennis_toolkit.monitor_state import normalize_monitor_ui_state
from sjtu_tennis_toolkit.rush_state import normalize_rush_ui_state


def _patch_web_state():
    stack = ExitStack()
    default_monitor = normalize_monitor_ui_state()
    default_rush = normalize_rush_ui_state()
    stack.enter_context(
        patch("sjtu_tennis_toolkit.gui.web_app.load_monitor_ui_state", return_value=default_monitor)
    )
    mock_save_monitor = stack.enter_context(
        patch(
            "sjtu_tennis_toolkit.gui.web_app.save_monitor_ui_state",
            side_effect=lambda *a, **kw: normalize_monitor_ui_state(*a, **kw),
        )
    )
    stack.enter_context(
        patch("sjtu_tennis_toolkit.gui.web_app.load_rush_ui_state", return_value=default_rush)
    )
    mock_save_rush = stack.enter_context(
        patch(
            "sjtu_tennis_toolkit.gui.web_app.save_rush_ui_state",
            side_effect=lambda *a, **kw: normalize_rush_ui_state(*a, **kw),
        )
    )
    stack.enter_context(
        patch("sjtu_tennis_toolkit.gui.web_app.load_rate_limit_cooldown", return_value=None)
    )
    return stack, mock_save_monitor, mock_save_rush


class DesktopControllerTest(unittest.TestCase):
    def test_get_state_matches_sidepanel_schema(self) -> None:
        stack, _, _ = _patch_web_state()
        with stack:
            alarm = MagicMock()
            ctrl = DesktopController(alarm=alarm)
            try:
                resp = ctrl.handle_message({"type": "GET_STATE"})
                self.assertTrue(resp["ok"])
                data = resp["data"]
                mon = data["settings"]["monitor"]
                rush = data["settings"]["rush"]
                self.assertIsInstance(mon["venues"], list)
                self.assertIsInstance(mon["start"], int)
                self.assertIsInstance(mon["end"], int)
                self.assertIsInstance(mon["interval"], int)
                self.assertIsInstance(mon["autoOrder"], bool)
                self.assertIsInstance(mon["useDefaultDates"], bool)
                self.assertIsInstance(rush["court"], int)
                self.assertIsInstance(rush["times"], list)
                self.assertEqual(data["cooldown"], 0)
                self.assertIsNone(data["task"])
            finally:
                ctrl.shutdown()

    def test_save_settings_and_reset_for_monitor_and_rush(self) -> None:
        stack, mock_save_monitor, mock_save_rush = _patch_web_state()
        with stack:
            alarm = MagicMock()
            ctrl = DesktopController(alarm=alarm)
            try:
                mon_resp = ctrl.handle_message(
                    {
                        "type": "SAVE_SETTINGS",
                        "mode": "monitor",
                        "config": {
                            "venues": ["east"],
                            "scope": "all",
                            "dateText": "2026-12-10",
                            "useDefaultDates": False,
                            "start": 18,
                            "end": 21,
                            "interval": 15,
                            "autoOrder": False,
                        },
                    }
                )
                self.assertTrue(mon_resp["ok"])
                self.assertEqual(mon_resp["data"]["settings"]["monitor"]["venues"], ["east"])
                self.assertEqual(mon_resp["data"]["settings"]["monitor"]["start"], 18)
                self.assertFalse(mon_resp["data"]["settings"]["monitor"]["useDefaultDates"])
                mock_save_monitor.assert_called()

                rush_resp = ctrl.handle_message(
                    {
                        "type": "SAVE_SETTINGS",
                        "mode": "rush",
                        "config": {
                            "venue": "huxiaoming",
                            "scope": "indoor",
                            "court": 6,
                            "submitMode": "click",
                            "releaseTime": "12:00:00",
                            "times": ["20:00-21:00", "21:00-22:00"],
                        },
                    }
                )
                self.assertTrue(rush_resp["ok"])
                self.assertEqual(rush_resp["data"]["settings"]["rush"]["venue"], "huxiaoming")
                self.assertEqual(rush_resp["data"]["settings"]["rush"]["court"], 6)
                mock_save_rush.assert_called()

                # Reject rush settings while rush task is active
                ctrl.task = {
                    "id": "t1",
                    "mode": "rush",
                    "active": True,
                    "status": "waiting",
                    "message": "等待",
                    "logs": [],
                    "slots": [],
                    "lastCheck": None,
                    "alarming": False,
                    "alarmUntil": None,
                }
                locked_resp = ctrl.handle_message(
                    {
                        "type": "SAVE_SETTINGS",
                        "mode": "rush",
                        "config": rush_resp["data"]["settings"]["rush"],
                    }
                )
                self.assertFalse(locked_resp["ok"])
                ctrl.task = None

                reset_mon = ctrl.handle_message({"type": "RESET", "mode": "monitor"})
                self.assertTrue(reset_mon["ok"])
                self.assertTrue(reset_mon["data"]["settings"]["monitor"]["useDefaultDates"])

                reset_rush = ctrl.handle_message({"type": "RESET", "mode": "rush"})
                self.assertTrue(reset_rush["ok"])
                self.assertEqual(reset_rush["data"]["settings"]["rush"]["venue"], "east")
            finally:
                ctrl.shutdown()

    def test_event_pump_available_ordered_failed_stopped_and_stop_alarm(self) -> None:
        stack, _, _ = _patch_web_state()
        with stack:
            alarm = MagicMock()
            ctrl = DesktopController(alarm=alarm)
            try:
                ctrl.task = {
                    "id": "m1",
                    "mode": "monitor",
                    "config": {},
                    "active": True,
                    "status": "running",
                    "message": "监控中",
                    "logs": [],
                    "slots": [],
                    "lastCheck": None,
                    "alarming": False,
                    "alarmUntil": None,
                }
                slot = Slot(
                    venue_key="east",
                    venue="东区网球场",
                    date=dt.date(2026, 12, 14),
                    court="场地4",
                    hour="20:00-21:00",
                )
                ctrl._process_event("available", [slot])
                self.assertTrue(ctrl.task["alarming"])
                alarm.start.assert_called_once()
                self.assertEqual(
                    ctrl.task["slots"],
                    [
                        {
                            "venue": "east",
                            "date": "2026-12-14",
                            "court": "场地4",
                            "hour": "20:00",
                        }
                    ],
                )

                ctrl.handle_message({"type": "STOP_ALARM"})
                self.assertFalse(ctrl.task["alarming"])
                alarm.stop.assert_called()

                ctrl._process_event("ordered", slot)
                self.assertEqual(ctrl.task["status"], "success")

                ctrl._process_event("failed", "未抢到")
                self.assertEqual(ctrl.task["status"], "failed")

                ctrl._process_event("stopped", "已停止")
                self.assertFalse(ctrl.task["active"])
            finally:
                ctrl.shutdown()

    def test_stale_task_events_are_ignored(self) -> None:
        stack, _, _ = _patch_web_state()
        with stack:
            alarm = MagicMock()
            ctrl = DesktopController(alarm=alarm)
            try:
                ctrl.task = {
                    "id": "task-new",
                    "mode": "monitor",
                    "config": {},
                    "active": True,
                    "status": "running",
                    "message": "新任务运行中",
                    "logs": [],
                    "slots": [],
                    "lastCheck": None,
                    "alarming": False,
                    "alarmUntil": None,
                }
                stale_sink = _TaskEventSink("task-old", ctrl.events)
                stale_sink.put(("log", "旧任务日志"))
                stale_sink.put(("stopped", "旧任务停止"))

                # Pump through direct unpack/process to be deterministic
                while not ctrl.events.empty():
                    tid, kind, payload = ctrl._unpack_event(ctrl.events.get_nowait())
                    ctrl._process_event(kind, payload, task_id=tid)

                self.assertTrue(ctrl.task["active"])
                self.assertEqual(ctrl.task["status"], "running")
                self.assertEqual(ctrl.task["logs"], [])
            finally:
                ctrl.shutdown()

    def test_rush_login_check_preserves_waiting_status(self) -> None:
        stack, _, _ = _patch_web_state()
        with stack:
            ctrl = DesktopController(alarm=MagicMock())
            try:
                ctrl.task = {
                    "id": "rush-1",
                    "mode": "rush",
                    "config": {"venue": "east", "targetDate": "2026-12-14"},
                    "active": True,
                    "status": "waiting",
                    "message": "等待 12:00:00",
                    "logs": [],
                    "slots": [],
                    "lastCheck": None,
                    "alarming": False,
                    "alarmUntil": None,
                }
                ctrl._process_event("log", "放场前 30 秒登录态检查正常。", task_id="rush-1")
                self.assertEqual(ctrl.task["status"], "waiting")

                ctrl._process_event(
                    "log",
                    "请在弹出的浏览器里登录交我办账号，登录完成后程序会自动继续。",
                    task_id="rush-1",
                )
                self.assertEqual(ctrl.task["status"], "login")

                ctrl._process_event("log", "登录态已恢复，继续等待放场。", task_id="rush-1")
                self.assertEqual(ctrl.task["status"], "waiting")
            finally:
                ctrl.shutdown()

    def test_consecutive_available_events_preserve_alarm_deadline(self) -> None:
        stack, _, _ = _patch_web_state()
        with stack:
            alarm = MagicMock()
            ctrl = DesktopController(alarm=alarm)
            try:
                ctrl.task = {
                    "id": "mon-1",
                    "mode": "monitor",
                    "config": {},
                    "active": True,
                    "status": "running",
                    "message": "监控中",
                    "logs": [],
                    "slots": [],
                    "lastCheck": None,
                    "alarming": False,
                    "alarmUntil": None,
                }
                slot = Slot(
                    venue_key="east",
                    venue="东区网球场",
                    date=dt.date(2026, 12, 14),
                    court="场地4",
                    hour="20:00-21:00",
                )
                ctrl._process_event("available", [slot], task_id="mon-1")
                first_until = ctrl.task["alarmUntil"]
                first_timer = ctrl._alarm_timer
                self.assertIsNotNone(first_until)
                self.assertEqual(alarm.start.call_count, 1)

                ctrl._process_event("available", [slot], task_id="mon-1")
                self.assertEqual(ctrl.task["alarmUntil"], first_until)
                self.assertIs(ctrl._alarm_timer, first_timer)
                self.assertEqual(alarm.start.call_count, 1)
            finally:
                ctrl.shutdown()

    def test_beijing_time_epoch_ms_used_for_rush_and_cooldown(self) -> None:
        stack, _, _ = _patch_web_state()
        with stack:
            ctrl = DesktopController(alarm=MagicMock())
            try:
                fake_now = dt.datetime(2026, 12, 7, 11, 55, 0)
                fake_cooldown = dt.datetime(2026, 12, 8, 7, 0)
                with (
                    patch("sjtu_tennis_toolkit.gui.web_app.china_now", return_value=fake_now),
                    patch("sjtu_tennis_toolkit.gui.web_app.load_rate_limit_cooldown", return_value=fake_cooldown),
                ):
                    snap = ctrl.snapshot()
                    self.assertEqual(snap["cooldown"], china_epoch_ms(fake_cooldown))
                    self.assertEqual(snap["now"], china_epoch_ms(fake_now))
            finally:
                ctrl.shutdown()

    def test_resolve_extension_dir_falls_back_to_packaged_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_ext = root / "missing_ext"
            packaged = root / "assets"
            packaged.mkdir()
            (packaged / "sidepanel.html").write_text("<html></html>", encoding="utf-8")
            with (
                patch.object(web_app, "EXTENSION_DIR", missing_ext),
                patch.object(web_app, "PACKAGED_ASSETS_DIR", packaged),
            ):
                self.assertEqual(_resolve_extension_dir(), packaged)


class DesktopHttpServerTest(unittest.TestCase):
    def test_http_endpoints_assets_traversal_and_token_auth(self) -> None:
        stack, _, _ = _patch_web_state()
        with stack:
            alarm = MagicMock()
            ctrl = DesktopController(alarm=alarm)
            server = DesktopHttpServer(ctrl, token="secret-test-token")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = server.base_url

                # HTML injects desktop stylesheet + meta token + bridge + icon + frame headers
                with urllib.request.urlopen(f"{base}/sidepanel.html") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
                    self.assertIn("frame-ancestors 'none'", resp.headers.get("Content-Security-Policy", ""))
                    html = resp.read().decode("utf-8")
                    self.assertIn('<meta name="desktop-token" content="secret-test-token">', html)
                    self.assertIn('<link rel="stylesheet" href="/desktop.css">', html)
                    self.assertIn('<script src="/desktop-bridge.js"></script>', html)
                    self.assertIn('href="icons/icon48.png"', html)

                # Bridge JS itself must not contain the secret token
                with urllib.request.urlopen(f"{base}/desktop-bridge.js") as resp:
                    self.assertEqual(resp.status, 200)
                    bridge_js = resp.read().decode("utf-8")
                    self.assertNotIn("secret-test-token", bridge_js)
                    self.assertIn('meta[name="desktop-token"]', bridge_js)

                # Cross-origin / DNS-rebinding attempts rejected with 403
                cross_origin_req = urllib.request.Request(
                    f"{base}/api/message",
                    data=b'{"type":"GET_STATE"}',
                    headers={
                        "Content-Type": "application/json",
                        "X-Desktop-Token": "secret-test-token",
                        "Origin": "https://evil.example",
                    },
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_origin:
                    urllib.request.urlopen(cross_origin_req)
                self.assertEqual(ctx_origin.exception.code, 403)

                cross_site_js_req = urllib.request.Request(
                    f"{base}/desktop-bridge.js",
                    headers={"Sec-Fetch-Site": "cross-site"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_sfs:
                    urllib.request.urlopen(cross_site_js_req)
                self.assertEqual(ctx_sfs.exception.code, 403)

                bad_host_req = urllib.request.Request(
                    f"{base}/sidepanel.html",
                    headers={"Host": "evil.example:9999"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_host:
                    urllib.request.urlopen(bad_host_req)
                self.assertEqual(ctx_host.exception.code, 403)

                # Desktop wide CSS endpoint
                with urllib.request.urlopen(f"{base}/desktop.css") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("text/css", resp.headers.get("Content-Type", ""))
                    desktop_css = resp.read().decode("utf-8")
                    self.assertIn("@media (min-width: 780px)", desktop_css)
                    self.assertIn(".desktop-col-left", desktop_css)

                # CSS & JS assets
                with urllib.request.urlopen(f"{base}/sidepanel.css") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("text/css", resp.headers.get("Content-Type", ""))
                with urllib.request.urlopen(f"{base}/sidepanel.js") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("javascript", resp.headers.get("Content-Type", ""))

                # Path traversal blocked
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/../pyproject.toml")
                self.assertEqual(ctx.exception.code, 404)

                # POST without token rejected (403)
                req_bad = urllib.request.Request(
                    f"{base}/api/message",
                    data=b'{"type":"GET_STATE"}',
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    urllib.request.urlopen(req_bad)
                self.assertEqual(ctx2.exception.code, 403)

                # POST with valid token succeeds
                req_ok = urllib.request.Request(
                    f"{base}/api/message",
                    data=b'{"type":"GET_STATE"}',
                    headers={
                        "Content-Type": "application/json",
                        "X-Desktop-Token": "secret-test-token",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req_ok) as resp:
                    self.assertEqual(resp.status, 200)
                    payload = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(payload["ok"])
                    self.assertIn("settings", payload["data"])

                # SSE without token rejected (403)
                with self.assertRaises(urllib.error.HTTPError) as ctx3:
                    urllib.request.urlopen(f"{base}/api/events?token=wrong")
                self.assertEqual(ctx3.exception.code, 403)
            finally:
                ctrl.shutdown()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2.0)

    def test_find_app_browser_prefers_system_chrome_or_edge(self) -> None:
        fake_chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        fake_edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        with (
            patch.dict(
                "os.environ",
                {
                    "PROGRAMFILES": r"C:\Program Files",
                    "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
                    "LOCALAPPDATA": r"C:\Users\test\AppData\Local",
                },
                clear=False,
            ),
            patch(
                "os.path.isfile",
                side_effect=lambda p: p in {fake_chrome, fake_edge},
            ),
        ):
            self.assertEqual(_find_app_browser(), fake_chrome)

        with (
            patch.dict(
                "os.environ",
                {
                    "PROGRAMFILES": r"C:\Program Files",
                    "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
                    "LOCALAPPDATA": r"C:\Users\test\AppData\Local",
                },
                clear=False,
            ),
            patch("os.path.isfile", side_effect=lambda p: p == fake_edge),
        ):
            self.assertEqual(_find_app_browser(), fake_edge)


if __name__ == "__main__":
    unittest.main()
