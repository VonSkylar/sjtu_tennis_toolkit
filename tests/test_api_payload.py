import datetime as dt
import unittest

from sjtu_tennis_toolkit.api.crypto import js_json
from sjtu_tennis_toolkit.api.payload import (
    build_order_payload,
    build_spaces,
    classify_confirm_response,
    evaluate_order_detail,
    hour_to_slot_index,
    is_server_error,
    normalize_order_id,
    pick_motion_type,
    slot_available,
    tension_label,
)


def _sample_field() -> dict:
    price_list = [{"id": f"slot-{idx}", "price": 40 + idx, "status": -1} for idx in range(15)]
    price_list[13] = {"id": "slot-13", "price": 50, "status": 0}  # 20:00
    return {
        "fieldId": "field-uuid-4",
        "fieldName": "场地4",
        "fieldDetailStatus": 1,
        "priceList": price_list,
    }


class ApiPayloadTest(unittest.TestCase):
    def test_hour_to_slot_index_maps_open_hours(self) -> None:
        self.assertEqual(hour_to_slot_index(7), 0)
        self.assertEqual(hour_to_slot_index(20), 13)
        self.assertEqual(hour_to_slot_index(21), 14)
        with self.assertRaises(ValueError):
            hour_to_slot_index(6)
        with self.assertRaises(ValueError):
            hour_to_slot_index(22)

    def test_slot_available_checks_status_zero(self) -> None:
        field = _sample_field()
        self.assertTrue(slot_available(field, 20))
        self.assertFalse(slot_available(field, 19))

    def test_build_spaces_replaces_price_and_sets_fields(self) -> None:
        field = _sample_field()
        spaces = build_spaces(field, 20)
        self.assertEqual(len(spaces), 1)
        item = spaces[0]
        self.assertNotIn("price", item)
        self.assertEqual(item["venuePrice"], 50)
        self.assertEqual(item["scheduleTime"], "20:00-21:00")
        self.assertEqual(item["subSitename"], "场地4")
        self.assertEqual(item["subSiteId"], "field-uuid-4")
        self.assertEqual(item["tensity"], 1)
        self.assertEqual(item["venueNum"], 1)
        self.assertEqual(item["status"], 1)

    def test_build_order_payload_week_and_no_date_id(self) -> None:
        motion = {"id": "mt-1", "name": "网球", "tension": 2}
        spaces = build_spaces(_sample_field(), 20)
        sunday = dt.date(2026, 12, 6)
        payload = build_order_payload("venue-uuid", motion, sunday, spaces)
        self.assertEqual(payload["venTypeId"], "mt-1")
        self.assertEqual(payload["venueId"], "venue-uuid")
        self.assertEqual(payload["fieldType"], "网球")
        self.assertEqual(payload["returnUrl"], "https://sports.sjtu.edu.cn/#/paymentResult/1")
        self.assertEqual(payload["scheduleDate"], "2026-12-06")
        self.assertEqual(payload["week"], "0")
        self.assertEqual(payload["tenSity"], "很紧张")
        self.assertNotIn("dateId", payload)

        monday = dt.date(2026, 12, 7)
        self.assertEqual(
            build_order_payload("venue-uuid", motion, monday, spaces)["week"],
            "1",
        )

    def test_tension_label_mapping(self) -> None:
        self.assertEqual(tension_label(0), "正常")
        self.assertEqual(tension_label(1), "紧张")
        self.assertEqual(tension_label(2), "很紧张")
        self.assertEqual(tension_label(3), "非常紧张")
        self.assertEqual(tension_label(4), "很紧张(签退)")

    def test_pick_motion_type_prefers_tennis(self) -> None:
        picked = pick_motion_type(
            {
                "motionTypes": [
                    {"id": "1", "name": "羽毛球"},
                    {"id": "2", "name": "网球（室外）"},
                ]
            }
        )
        self.assertEqual(picked["id"], "2")

        fallback = pick_motion_type({"motionTypes": [{"id": "9", "name": "综合"}]})
        self.assertEqual(fallback["id"], "9")

        with self.assertRaises(ValueError):
            pick_motion_type({"motionTypes": []})

    def test_classify_confirm_response(self) -> None:
        self.assertEqual(classify_confirm_response({"code": 0, "data": "ord-1"}), "success")
        self.assertEqual(classify_confirm_response({"code": 1002, "msg": "captcha"}), "captcha")
        self.assertEqual(classify_confirm_response({"code": 1003, "msg": "clickWord"}), "captcha")
        self.assertEqual(classify_confirm_response({"code": 10001, "msg": "完善信息"}), "profile")
        self.assertEqual(
            classify_confirm_response({"code": 500, "msg": "请求过于频繁，请稍后再试"}),
            "rate",
        )
        self.assertEqual(
            classify_confirm_response({"code": 500, "msg": "每日请求超过限制"}),
            "rate",
        )
        self.assertEqual(
            classify_confirm_response({"code": 500, "msg": "该场地已被预订"}),
            "taken_or_other",
        )
        for missing_code_payload in (
            {"msg": "gateway response"},
            {"code": None, "msg": "null code"},
            {"code": "", "msg": "empty code"},
            {"code": "   ", "msg": "blank code"},
            {"code": False, "msg": "bool false"},
            {"code": True, "msg": "bool true"},
        ):
            with self.subTest(payload=missing_code_payload):
                self.assertEqual(classify_confirm_response(missing_code_payload), "unknown")

    def test_captured_real_pricelist_matches_browser_plaintext_format(self) -> None:
        field = {
            "fieldId": "ff686d7c-c846-4400-84ea-bae06ca9c5f4",
            "fieldName": "场地6",
            "fieldDetailStatus": "3",
            "priceList": [
                {
                    "count": 1,
                    "sign": "SIGN_PLACEHOLDER",
                    "price": "7",
                    "status": 0,
                }
            ]
            + [{"count": 1, "sign": "SIGN_PLACEHOLDER", "price": "7", "status": -1}] * 14,
        }
        motion = {
            "id": "19f69e5c-872f-4fbb-b9fe-70d6337c2d93",
            "name": "网球",
            "tension": "3",
        }
        spaces = build_spaces(field, 7)
        payload = build_order_payload(
            "0c6edc93-87ac-41b0-9895-6b66fda93fe5",
            motion,
            dt.date(2026, 12, 10),
            spaces,
        )
        expected = (
            '{"venTypeId":"19f69e5c-872f-4fbb-b9fe-70d6337c2d93",'
            '"venueId":"0c6edc93-87ac-41b0-9895-6b66fda93fe5",'
            '"fieldType":"网球",'
            '"returnUrl":"https://sports.sjtu.edu.cn/#/paymentResult/1",'
            '"scheduleDate":"2026-12-10",'
            '"week":"4",'
            '"spaces":[{"count":1,"sign":"SIGN_PLACEHOLDER","venuePrice":"7","status":1,'
            '"scheduleTime":"07:00-08:00","subSitename":"场地6",'
            '"subSiteId":"ff686d7c-c846-4400-84ea-bae06ca9c5f4","tensity":"3","venueNum":1}],'
            '"tenSity":"非常紧张"}'
        )
        self.assertEqual(js_json(payload), expected)

    def test_is_server_error_and_normalize_order_id(self) -> None:
        self.assertTrue(is_server_error({"code": 500, "msg": "err"}))
        self.assertTrue(is_server_error({"code": "500", "msg": "err"}))
        self.assertTrue(is_server_error({"code": 1, "msg": "服务器错误，请联系管理员"}))
        self.assertFalse(is_server_error({"code": 1, "msg": "该场地已被预订"}))
        self.assertFalse(is_server_error(None))

        self.assertEqual(normalize_order_id(" ord-1 "), "ord-1")
        self.assertEqual(normalize_order_id(12345), "12345")
        for invalid in (None, "", "   ", True, False, [], {}):
            with self.subTest(invalid=invalid):
                self.assertEqual(normalize_order_id(invalid), "")

    def test_evaluate_order_detail_covers_states_and_mismatches(self) -> None:
        base_resp = {
            "code": 0,
            "data": {
                "venueid": "venue-east",
                "orderstateid": "1",
                "space": [
                    {
                        "scheduleDate": "2026-12-10 00:00:00",
                        "scheduleTime": "20:00-21:00",
                        "subSitename": "场地4",
                        "subSiteId": "field-4",
                    }
                ],
            },
        }
        expected = dict(
            venue_id="venue-east",
            target_date="2026-12-10",
            schedule_time="20:00-21:00",
            field_name="场地4",
            field_id="field-4",
        )
        res = evaluate_order_detail(base_resp, **expected)
        self.assertEqual(res["status"], "confirmed")
        self.assertTrue(res["verified"])

        unpaid_resp = {
            "code": 0,
            "data": {**base_resp["data"], "orderstateid": "0"},
        }
        self.assertEqual(evaluate_order_detail(unpaid_resp, **expected)["status"], "unpaid")
        self.assertTrue(evaluate_order_detail(unpaid_resp, **expected)["verified"])

        for cancelled_state in ("2", "8", "23"):
            with self.subTest(cancelled_state=cancelled_state):
                cancelled_resp = {
                    "code": 0,
                    "data": {**base_resp["data"], "orderstateid": cancelled_state},
                }
                res_cancel = evaluate_order_detail(cancelled_resp, **expected)
                self.assertEqual(res_cancel["status"], "cancelled")
                self.assertFalse(res_cancel["verified"])

        spaced_time_resp = {
            "code": 0,
            "data": {
                **base_resp["data"],
                "space": [{**base_resp["data"]["space"][0], "scheduleTime": "20:00 - 21:00"}],
            },
        }
        self.assertEqual(evaluate_order_detail(spaced_time_resp, **expected)["status"], "confirmed")

        unknown_resp = {
            "code": 0,
            "data": {**base_resp["data"], "orderstateid": "99"},
        }
        self.assertEqual(evaluate_order_detail(unknown_resp, **expected)["status"], "unknown_state")

        bad_venue = {
            "code": 0,
            "data": {**base_resp["data"], "venueid": "other-venue"},
        }
        self.assertEqual(evaluate_order_detail(bad_venue, **expected)["status"], "mismatch")

        for field_override in (
            {"scheduleDate": "2026-12-11"},
            {"scheduleTime": "19:00-20:00"},
            {"subSitename": "场地5"},
            {"subSiteId": "field-5"},
        ):
            with self.subTest(override=field_override):
                mismatched = {
                    "code": 0,
                    "data": {
                        **base_resp["data"],
                        "space": [{**base_resp["data"]["space"][0], **field_override}],
                    },
                }
                self.assertEqual(evaluate_order_detail(mismatched, **expected)["status"], "mismatch")

        for bad_resp in (None, [], {"code": 500, "data": base_resp["data"]}, {"code": 0, "data": None}):
            with self.subTest(bad_resp=bad_resp):
                self.assertEqual(evaluate_order_detail(bad_resp, **expected)["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
