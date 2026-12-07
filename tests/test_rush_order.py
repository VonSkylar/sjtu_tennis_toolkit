import datetime as dt
import queue
import unittest
from unittest.mock import Mock

from sjtu_tennis_toolkit.browser.rusher import RushBooker
from sjtu_tennis_toolkit.config import parse_rush_config
from sjtu_tennis_toolkit.models import RushTimeSlot


class RusherSubmitResultGuardTest(unittest.TestCase):
    def test_exception_after_submit_click_stops_without_retrying_next_court(self) -> None:
        now = dt.datetime.now()
        config = parse_rush_config(
            "20:00-21:00",
            "east",
            "1",
            now=now,
            release_time_text=now.strftime("%H:%M:%S"),
        )
        events: queue.Queue = queue.Queue()
        booker = RushBooker(lambda: config, events)
        booker._clear_transient_notices = Mock()
        booker._slot_cell_state = Mock(return_value={"state": "selected", "reason": "ok"})
        booker._selected_order_matches_slot = Mock(return_value=True)
        booker._failure_notice_text = Mock(return_value="")
        booker._click_visible_text_button = Mock()
        booker._accept_booking_notice_fast = Mock(return_value=True)
        booker._wait_for_order_result = Mock(side_effect=RuntimeError("Execution context was destroyed"))

        page = Mock()
        result = booker._try_order_current_grid(
            page,
            config,
            RushTimeSlot(20, 21),
            now + dt.timedelta(seconds=60),
        )

        self.assertIsNone(result)
        self.assertTrue(booker.stop_event.is_set())
        self.assertEqual(booker._slot_cell_state.call_count, 1)
        submit_calls = [c for c in booker._click_visible_text_button.call_args_list if c.args[1] == "提交订单"]
        self.assertEqual(len(submit_calls), 1)

    def test_exception_before_submit_click_continues_to_next_court(self) -> None:
        now = dt.datetime.now()
        config = parse_rush_config(
            "20:00-21:00",
            "east",
            "1",
            now=now,
            release_time_text=now.strftime("%H:%M:%S"),
        )
        events: queue.Queue = queue.Queue()
        booker = RushBooker(lambda: config, events)
        booker._clear_transient_notices = Mock()
        booker._slot_cell_state = Mock(return_value={"state": "selected", "reason": "ok"})
        booker._selected_order_matches_slot = Mock(return_value=True)
        booker._failure_notice_text = Mock(return_value="")
        booker._accept_booking_notice_fast = Mock(return_value=True)
        booker._wait_for_order_result = Mock(return_value=("success", "预约成功"))

        attempt_num = {"n": 0}

        def click_button(page, text, timeout=1500):
            if text == "立即下单":
                attempt_num["n"] += 1
                if attempt_num["n"] == 1:
                    raise RuntimeError("transient click error")

        booker._click_visible_text_button = Mock(side_effect=click_button)

        result = booker._try_order_current_grid(
            Mock(),
            config,
            RushTimeSlot(20, 21),
            now + dt.timedelta(seconds=60),
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.court, "场地2")
        self.assertFalse(booker.stop_event.is_set())

    def test_failure_after_submit_clears_selection_before_trying_next_court(self) -> None:
        now = dt.datetime.now()
        config = parse_rush_config(
            "20:00-21:00",
            "east",
            "1",
            now=now,
            release_time_text=now.strftime("%H:%M:%S"),
        )
        events: queue.Queue = queue.Queue()
        booker = RushBooker(lambda: config, events)
        booker._clear_transient_notices = Mock()
        booker._slot_cell_state = Mock(return_value={"state": "available", "reason": "ok", "x": 10.0, "y": 20.0})
        booker._selected_order_matches_slot = Mock(return_value=False)
        booker._try_select_slot_cell = Mock()
        booker._wait_for_slot_selected = Mock(return_value=True)
        booker._failure_notice_text = Mock(return_value="")
        booker._click_visible_text_button = Mock()
        booker._accept_booking_notice_fast = Mock(return_value=True)
        booker._wait_for_order_result = Mock(
            side_effect=[("failure", "已被预定"), ("success", "预约成功")]
        )
        booker._clear_selected_slot = Mock(return_value=True)

        result = booker._try_order_current_grid(
            Mock(),
            config,
            RushTimeSlot(20, 21),
            now + dt.timedelta(seconds=60),
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.court, "场地2")
        booker._clear_selected_slot.assert_called_once()
        cleared_slot = booker._clear_selected_slot.call_args.args[1]
        self.assertEqual(cleared_slot.court, "场地1")


if __name__ == "__main__":
    unittest.main()
