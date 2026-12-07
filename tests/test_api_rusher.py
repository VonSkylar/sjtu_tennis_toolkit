import datetime as dt
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sjtu_tennis_toolkit.api.client import OrderResult
from sjtu_tennis_toolkit.browser.api_rusher import ApiRushBooker
from sjtu_tennis_toolkit.browser.rusher import RushBooker
from sjtu_tennis_toolkit.config import parse_rush_config
from sjtu_tennis_toolkit.exceptions import SessionExpired
from sjtu_tennis_toolkit.models import Slot


def _build_fields() -> list[dict]:
    fields = []
    for court in range(1, 9):
        price_list = [{"count": 1, "sign": "s", "price": "7", "status": 0} for _ in range(15)]
        fields.append(
            {
                "fieldId": f"field-{court}",
                "fieldName": f"场地{court}",
                "fieldDetailStatus": "3",
                "priceList": price_list,
            }
        )
    return fields


class ApiRusherTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self._tmp.name) / "rush_log.txt"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_consecutive_three_500_errors_fall_back_to_click_mode(self) -> None:
        config = parse_rush_config(
            "20:00-21:00",
            "east",
            "1",
            now=dt.datetime.now(),
            release_time_text=dt.datetime.now().strftime("%H:%M:%S"),
        )
        events: queue.Queue = queue.Queue()
        booker = ApiRushBooker(lambda: config, events, log_path=self.log_path)

        mock_client = Mock()
        mock_client.date_list.return_value = {
            "code": 0,
            "data": [{"date": config.target_date.isoformat(), "dateId": "d-1"}],
        }
        mock_client.field_situation.return_value = {"code": 0, "data": _build_fields()}
        mock_client.confirm_order.return_value = OrderResult(
            code=500,
            msg="服务器错误，请联系管理员",
            data=None,
            kind="taken_or_other",
            raw={"code": 500, "msg": "服务器错误，请联系管理员"},
        )

        booker._api_client = mock_client
        booker._venue_id = "venue-east"
        booker._motion_type = {"id": "mt-1", "name": "网球", "tension": "3"}

        mock_page = Mock()
        expected_slot = Slot("east", "东区网球场", config.target_date, "场地1", "20:00")

        with patch.object(
            RushBooker,
            "_rush_until_deadline",
            return_value=expected_slot,
        ) as fallback_mock:
            result = booker._rush_until_deadline(mock_page, TimeoutError, config)

        self.assertEqual(result, expected_slot)
        self.assertEqual(mock_client.confirm_order.call_count, 3)
        fallback_mock.assert_called_once_with(mock_page, TimeoutError, config)
        mock_page.bring_to_front.assert_called_once()

        logs = []
        while not events.empty():
            kind, msg = events.get_nowait()
            if kind == "log":
                logs.append(msg)
        self.assertTrue(any("自动切换到页面点击模式" in msg for msg in logs))

    def test_non_500_business_failure_resets_server_error_counter(self) -> None:
        config = parse_rush_config(
            "20:00-21:00",
            "east",
            "1",
            now=dt.datetime.now(),
            release_time_text=dt.datetime.now().strftime("%H:%M:%S"),
        )
        events: queue.Queue = queue.Queue()
        booker = ApiRushBooker(lambda: config, events, log_path=self.log_path)

        server_err = OrderResult(
            code=500,
            msg="服务器错误，请联系管理员",
            data=None,
            kind="taken_or_other",
            raw={"code": 500, "msg": "服务器错误，请联系管理员"},
        )
        taken_err = OrderResult(
            code=1,
            msg="该场地已被预订",
            data=None,
            kind="taken_or_other",
            raw={"code": 1, "msg": "该场地已被预订"},
        )
        success_res = OrderResult(
            code=0,
            msg="操作成功",
            data="ord-ok",
            kind="success",
            raw={"code": 0, "msg": "操作成功", "data": "ord-ok"},
        )

        mock_client = Mock()
        mock_client.date_list.return_value = {
            "code": 0,
            "data": [{"date": config.target_date.isoformat(), "dateId": "d-1"}],
        }
        mock_client.field_situation.return_value = {"code": 0, "data": _build_fields()}
        mock_client.confirm_order.side_effect = [
            server_err,
            server_err,
            taken_err,
            server_err,
            server_err,
            success_res,
        ]
        mock_client.order_detail.return_value = {
            "code": 0,
            "data": {
                "venueid": "venue-east",
                "orderstateid": "0",
                "space": [
                    {
                        "scheduleDate": config.target_date.isoformat(),
                        "scheduleTime": "20:00-21:00",
                        "subSitename": "场地6",
                        "subSiteId": "field-6",
                    }
                ],
            },
        }

        booker._api_client = mock_client
        booker._venue_id = "venue-east"
        booker._motion_type = {"id": "mt-1", "name": "网球", "tension": "3"}

        mock_page = Mock()
        with patch.object(RushBooker, "_rush_until_deadline") as fallback_mock:
            result = booker._rush_until_deadline(mock_page, TimeoutError, config)

        self.assertIsNotNone(result)
        self.assertEqual(mock_client.confirm_order.call_count, 6)
        fallback_mock.assert_not_called()

    def test_pre_release_session_loss_brings_to_front_and_recovers(self) -> None:
        config = parse_rush_config(
            "20:00-21:00",
            "east",
            "1",
            now=dt.datetime.now(),
            release_time_text="12:00:00",
        )
        events: queue.Queue = queue.Queue()
        booker = ApiRushBooker(lambda: config, events, log_path=self.log_path)
        mock_client = Mock()
        mock_client.current_user.side_effect = [
            SessionExpired("expired"),
            {"code": 0, "data": None},
            {"code": 0, "data": {"userId": "u-1"}},
        ]
        mock_page = Mock()
        booker._api_client = mock_client
        booker._api_page = mock_page
        booker._wait_interruptibly = Mock()

        release_at = dt.datetime.now() + dt.timedelta(seconds=25)
        booker._refresh_session_before_release(release_at)

        mock_page.reload.assert_called_once()
        mock_page.bring_to_front.assert_called_once()
        logs = []
        while not events.empty():
            kind, msg = events.get_nowait()
            if kind == "log":
                logs.append(msg)
        self.assertTrue(any("静默续登未恢复" in msg for msg in logs))
        self.assertTrue(any("登录态已恢复" in msg for msg in logs))

    def _make_booker_for_order_tests(self, mock_client: Mock):
        config = parse_rush_config(
            "20:00-21:00",
            "east",
            "1",
            now=dt.datetime.now(),
            release_time_text=dt.datetime.now().strftime("%H:%M:%S"),
        )
        events: queue.Queue = queue.Queue()
        booker = ApiRushBooker(lambda: config, events, log_path=self.log_path)
        booker._api_client = mock_client
        booker._venue_id = "venue-east"
        booker._motion_type = {"id": "mt-1", "name": "网球", "tension": "3"}
        booker._wait_interruptibly = Mock()
        mock_client.date_list.return_value = {
            "code": 0,
            "data": [{"date": config.target_date.isoformat(), "dateId": "d-1"}],
        }
        mock_client.field_situation.return_value = {"code": 0, "data": _build_fields()}
        return config, events, booker

    def _drain_logs(self, events: queue.Queue) -> list[str]:
        logs = []
        while not events.empty():
            kind, msg = events.get_nowait()
            if kind == "log":
                logs.append(msg)
        return logs

    def test_confirm_order_timeout_and_network_error_stop_without_retry(self) -> None:
        for exc in (TimeoutError("confirm timeout"), RuntimeError("HTTP 502 non-JSON")):
            with self.subTest(exc=type(exc).__name__):
                mock_client = Mock()
                mock_client.confirm_order.side_effect = exc
                config, events, booker = self._make_booker_for_order_tests(mock_client)
                mock_page = Mock()

                with patch.object(RushBooker, "_rush_until_deadline") as fallback_mock:
                    result = booker._rush_until_deadline(mock_page, TimeoutError, config)

                self.assertIsNone(result)
                self.assertTrue(booker.stop_event.is_set())
                self.assertEqual(mock_client.confirm_order.call_count, 1)
                fallback_mock.assert_not_called()
                logs = self._drain_logs(events)
                self.assertTrue(any("结果不明确" in msg and "避免重复下单" in msg for msg in logs))
                self.assertIn(type(exc).__name__, self.log_path.read_text(encoding="utf-8"))

    def test_order_detail_retries_up_to_three_times_and_recovers(self) -> None:
        mock_client = Mock()
        config, events, booker = self._make_booker_for_order_tests(mock_client)
        mock_client.confirm_order.return_value = OrderResult(
            code=0,
            msg="操作成功",
            data="ord-retry-ok",
            kind="success",
            raw={"code": 0, "data": "ord-retry-ok"},
        )
        mock_client.order_detail.side_effect = [
            RuntimeError("temporary error"),
            {"code": 500, "data": None},
            {
                "code": 0,
                "data": {
                    "venueid": "venue-east",
                    "orderstateid": "1",
                    "space": [
                        {
                            "scheduleDate": config.target_date.isoformat(),
                            "scheduleTime": "20:00-21:00",
                            "subSitename": "场地1",
                            "subSiteId": "field-1",
                        }
                    ],
                },
            },
        ]
        mock_page = Mock()
        result = booker._rush_until_deadline(mock_page, TimeoutError, config)
        self.assertIsNotNone(result)
        self.assertEqual(mock_client.confirm_order.call_count, 1)
        self.assertEqual(mock_client.order_detail.call_count, 3)
        logs = self._drain_logs(events)
        self.assertTrue(any("已核实抢场成功（已确认" in msg for msg in logs))

    def test_order_detail_failures_invalid_id_mismatch_and_cancelled_stop_without_resubmit(self) -> None:
        cases = [
            ("invalid_order_id", True, None, "缺少有效订单号"),
            ("empty_order_id", "", None, "缺少有效订单号"),
            ("verify_3_failures", "ord-fail", [RuntimeError("err1"), RuntimeError("err2"), RuntimeError("err3")], "复核失败"),
            (
                "mismatch",
                "ord-mismatch",
                [
                    {
                        "code": 0,
                        "data": {
                            "venueid": "venue-east",
                            "orderstateid": "1",
                            "space": [
                                {
                                    "scheduleDate": "2099-01-01",
                                    "scheduleTime": "20:00-21:00",
                                    "subSitename": "场地1",
                                    "subSiteId": "field-1",
                                }
                            ],
                        },
                    }
                ],
                "不符",
            ),
            (
                "cancelled",
                "ord-cancel",
                [
                    {
                        "code": 0,
                        "data": {
                            "venueid": "venue-east",
                            "orderstateid": "2",
                            "space": [
                                {
                                    "scheduleDate": "TODAY",
                                    "scheduleTime": "20:00-21:00",
                                    "subSitename": "场地1",
                                    "subSiteId": "field-1",
                                }
                            ],
                        },
                    }
                ],
                "已取消",
            ),
        ]
        for label, raw_order_id, detail_side_effect, expected_log in cases:
            with self.subTest(case=label):
                mock_client = Mock()
                config, events, booker = self._make_booker_for_order_tests(mock_client)
                mock_client.confirm_order.return_value = OrderResult(
                    code=0,
                    msg="操作成功",
                    data=raw_order_id,
                    kind="success",
                    raw={"code": 0, "data": raw_order_id},
                )
                if detail_side_effect is not None:
                    resolved = []
                    for item in detail_side_effect:
                        if isinstance(item, dict) and isinstance(item.get("data"), dict):
                            item = {
                                **item,
                                "data": {
                                    **item["data"],
                                    "space": [
                                        {
                                            **s,
                                            "scheduleDate": config.target_date.isoformat()
                                            if s.get("scheduleDate") == "TODAY"
                                            else s.get("scheduleDate"),
                                        }
                                        for s in item["data"]["space"]
                                    ],
                                },
                            }
                        resolved.append(item)
                    mock_client.order_detail.side_effect = resolved

                result = booker._rush_until_deadline(Mock(), TimeoutError, config)
                self.assertIsNone(result)
                self.assertTrue(booker.stop_event.is_set())
                self.assertEqual(mock_client.confirm_order.call_count, 1)
                logs = self._drain_logs(events)
                self.assertTrue(any(expected_log in msg for msg in logs), logs)
                self.assertFalse(any("已核实抢场成功" in msg for msg in logs), logs)

    def test_missing_result_code_stops_without_retrying_other_courts(self) -> None:
        mock_client = Mock()
        config, events, booker = self._make_booker_for_order_tests(mock_client)
        mock_client.confirm_order.return_value = OrderResult(
            code=None,
            msg="上游返回异常",
            data=None,
            kind="unknown",
            raw={"msg": "上游返回异常"},
        )

        with patch.object(RushBooker, "_rush_until_deadline") as fallback_mock:
            result = booker._rush_until_deadline(Mock(), TimeoutError, config)

        self.assertIsNone(result)
        self.assertTrue(booker.stop_event.is_set())
        self.assertEqual(mock_client.confirm_order.call_count, 1)
        fallback_mock.assert_not_called()
        logs = self._drain_logs(events)
        self.assertTrue(any("缺少有效结果码" in msg and "避免重复下单" in msg for msg in logs), logs)

    def test_confirm_order_200_non_json_stops_without_retry(self) -> None:
        mock_client = Mock()
        config, events, booker = self._make_booker_for_order_tests(mock_client)
        mock_client.confirm_order.side_effect = RuntimeError("接口返回非 JSON 响应（HTTP 200），服务端异常。")

        with patch.object(RushBooker, "_rush_until_deadline") as fallback_mock:
            result = booker._rush_until_deadline(Mock(), TimeoutError, config)

        self.assertIsNone(result)
        self.assertTrue(booker.stop_event.is_set())
        self.assertEqual(mock_client.confirm_order.call_count, 1)
        fallback_mock.assert_not_called()
        logs = self._drain_logs(events)
        self.assertTrue(any("结果不明确" in msg and "避免重复下单" in msg for msg in logs), logs)


if __name__ == "__main__":
    unittest.main()
