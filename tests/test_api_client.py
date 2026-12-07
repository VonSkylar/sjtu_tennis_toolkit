import base64
import json
import unittest
from unittest.mock import Mock

from sjtu_tennis_toolkit.api.client import SportsApiClient
from sjtu_tennis_toolkit.exceptions import SessionExpired


class ApiClientTest(unittest.TestCase):
    def test_post_json_sends_raw_bytes_without_extra_quotes(self) -> None:
        mock_response = Mock()
        mock_response.status = 200
        mock_response.url = "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder"
        mock_response.headers = {}
        mock_response.text.return_value = json.dumps({"code": 0, "msg": "操作成功", "data": "ord-1"})

        mock_request = Mock()
        mock_request.post.return_value = mock_response

        client = SportsApiClient(mock_request, "d-test-device")
        result = client.confirm_order({"venTypeId": "vt-1", "spaces": []})

        self.assertEqual(result.kind, "success")
        self.assertEqual(result.data, "ord-1")
        call_kwargs = mock_request.post.call_args.kwargs
        sent_data = call_kwargs["data"]
        self.assertIsInstance(sent_data, bytes)
        self.assertFalse(sent_data.startswith(b'"'))
        self.assertFalse(sent_data.endswith(b'"'))
        parts = sent_data.decode("ascii").split(".")
        self.assertEqual(len(parts), 2)
        self.assertEqual(len(base64.b64decode(parts[0])), 12)

    def test_confirm_order_uses_page_evaluate_fetch_when_page_provided(self) -> None:
        mock_request = Mock()
        mock_page = Mock()
        mock_page.evaluate.return_value = {
            "status": 200,
            "url": "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder",
            "text": json.dumps({"code": 0, "msg": "操作成功", "data": "ord-2"}),
            "headers": {},
        }

        client = SportsApiClient(mock_request, "d-browser-dev", page=mock_page)
        result = client.confirm_order({"venTypeId": "vt-1", "spaces": []})

        self.assertEqual(result.kind, "success")
        self.assertEqual(result.data, "ord-2")
        mock_request.post.assert_not_called()
        mock_page.evaluate.assert_called_once()

        _, arg = mock_page.evaluate.call_args.args
        self.assertEqual(arg["url"], "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder")
        self.assertEqual(arg["headers"]["X-Device-Id"], "d-browser-dev")
        self.assertEqual(len(base64.b64decode(arg["headers"]["sid"])), 256)
        self.assertEqual(len(base64.b64decode(arg["headers"]["tim"])), 256)
        body = arg["body"]
        self.assertIsInstance(body, str)
        self.assertFalse(body.startswith('"'))
        self.assertEqual(len(body.split(".")), 2)

    def test_5xx_non_json_raises_runtime_error_not_session_expired(self) -> None:
        for status in (502, 504):
            with self.subTest(status=status):
                mock_response = Mock()
                mock_response.status = status
                mock_response.url = "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder"
                mock_response.headers = {}
                mock_response.text.return_value = "<html>502 Bad Gateway</html>"

                mock_request = Mock()
                mock_request.post.return_value = mock_response
                client = SportsApiClient(mock_request, "d-test-device")

                with self.assertRaises(RuntimeError) as ctx:
                    client.confirm_order({"venTypeId": "vt-1", "spaces": []})
                self.assertNotIsInstance(ctx.exception, SessionExpired)

    def test_200_html_login_page_raises_session_expired(self) -> None:
        mock_response = Mock()
        mock_response.status = 200
        mock_response.url = "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder"
        mock_response.headers = {}
        mock_response.text.return_value = "<html>login</html>"

        mock_request = Mock()
        mock_request.get.return_value = mock_response
        client = SportsApiClient(mock_request, "d-test-device")

        with self.assertRaises(SessionExpired):
            client.current_user()

    def test_confirm_order_200_non_json_raises_runtime_error_not_session_expired(self) -> None:
        for body in ("", "<html>gateway</html>"):
            with self.subTest(body=body):
                mock_response = Mock()
                mock_response.status = 200
                mock_response.url = "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder"
                mock_response.headers = {}
                mock_response.text.return_value = body

                mock_request = Mock()
                mock_request.post.return_value = mock_response
                client = SportsApiClient(mock_request, "d-test-device")

                with self.assertRaises(RuntimeError) as ctx:
                    client.confirm_order({"venTypeId": "vt-1", "spaces": []})
                self.assertNotIsInstance(ctx.exception, SessionExpired)


if __name__ == "__main__":
    unittest.main()
