"""Unit tests for the diagnostic CLI helpers (probe & capture)."""

from __future__ import annotations

import json
import unittest

from sjtu_tennis_toolkit.api.capture import compare_payloads, confirm_order_route_pattern, sanitize_headers
from sjtu_tennis_toolkit.api.probe import _sanitize_user
from sjtu_tennis_toolkit.runtime import load_booking_rules


class ApiToolsTest(unittest.TestCase):
    def test_sanitize_headers_redacts_cookie_values(self) -> None:
        raw = {
            "Cookie": "JSESSIONID=secret123; JATrustCookie=trust456; bare",
            "X-Device-Id": "d-123",
            "sid": "rsa-b64",
        }
        cleaned = sanitize_headers(raw)
        self.assertEqual(cleaned["Cookie"], "JSESSIONID=<redacted>; JATrustCookie=<redacted>; <redacted>")
        self.assertEqual(cleaned["X-Device-Id"], "d-123")
        self.assertEqual(cleaned["sid"], "rsa-b64")

    def test_compare_payloads_detects_identical_and_diffs(self) -> None:
        sample = {
            "venTypeId": "vt-1",
            "venueId": "v-1",
            "spaces": [{"scheduleTime": "20:00-21:00", "venuePrice": "7"}],
        }
        plain = json.dumps(sample, ensure_ascii=False)
        identical = compare_payloads(plain, plain)
        self.assertTrue(identical["plaintext_identical"])
        self.assertEqual(identical["top_value_diffs"], {})
        self.assertEqual(identical["space0_value_diffs"], {})

        other = json.dumps(
            {
                "venTypeId": "vt-1",
                "venueId": "v-2",
                "spaces": [{"scheduleTime": "21:00-22:00", "venuePrice": "7"}],
            },
            ensure_ascii=False,
        )
        diff = compare_payloads(plain, other)
        self.assertFalse(diff["plaintext_identical"])
        self.assertIn("venueId", diff["top_value_diffs"])
        self.assertIn("scheduleTime", diff["space0_value_diffs"])

    def test_sanitize_user_strips_personal_values(self) -> None:
        self.assertEqual(_sanitize_user(None), {"present": False})
        self.assertEqual(
            _sanitize_user({"userId": "secret", "name": "Alice", "userType": "01"}),
            {"present": True, "keys": ["name", "userId", "userType"], "userType": "01"},
        )

    def test_confirm_order_route_pattern_reads_shared_rules(self) -> None:
        rules = load_booking_rules()
        self.assertEqual(confirm_order_route_pattern(rules), "**/venue/personal/ConfirmOrder*")
        self.assertEqual(
            confirm_order_route_pattern({"api": {"endpoints": {"confirmOrder": "custom/v2/Order"}}}),
            "**/custom/v2/Order*",
        )
        with self.assertRaises(ValueError):
            confirm_order_route_pattern({"api": {"endpoints": {}}})


if __name__ == "__main__":
    unittest.main()
