import datetime as dt
import queue
import unittest

from sjtu_tennis_toolkit.browser.monitor import VenueMonitor
from sjtu_tennis_toolkit.models import Slot


class FakeNoticePage:
    """Minimal page stub: every probe returns the same body text."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.scripts: list[str] = []

    def evaluate(self, script: str, arg=None):
        self.scripts.append(script)
        return self.text


class NoticeReadingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.monitor = VenueMonitor(lambda: None, queue.Queue())

    def test_success_toast_is_recognised(self) -> None:
        self.assertEqual(
            self.monitor._success_notice_text(FakeNoticePage("订单提交成功")),
            "订单提交成功",
        )

    def test_failure_toast_is_recognised(self) -> None:
        self.assertEqual(
            self.monitor._failure_notice_text(FakeNoticePage("该场地已被预约，请重新选择时段")),
            "该场地已被预约，请重新选择时段",
        )

    def test_neutral_toast_matches_neither(self) -> None:
        page = FakeNoticePage("正在提交，请稍候")
        self.assertEqual(self.monitor._success_notice_text(page), "")
        self.assertEqual(self.monitor._failure_notice_text(page), "")

    def test_empty_toast_is_not_mistaken_for_failure(self) -> None:
        page = FakeNoticePage("")
        self.assertEqual(self.monitor._failure_notice_text(page), "")
        self.assertEqual(self.monitor._success_notice_text(page), "")

    def test_slot_cell_state_checks_unavailable_before_available(self) -> None:
        page = FakeNoticePage({"state": "unavailable", "reason": "格子标记为不可选"})
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "20:00")
        self.monitor._slot_cell_state(page, slot)
        self.assertEqual(len(page.scripts), 1)
        script = page.scripts[0]
        unavail_idx = script.find("unavailable|booked|sold|reserved")
        avail_idx = script.find("available|selectable|free")
        blue_idx = script.find("isSelectableBlue(")
        self.assertGreater(unavail_idx, -1)
        self.assertGreater(avail_idx, unavail_idx)
        self.assertGreater(blue_idx, unavail_idx)


if __name__ == "__main__":
    unittest.main()
