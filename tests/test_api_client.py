import base64
import json
import unittest
from unittest.mock import Mock

from sjtu_tennis_toolkit.api.client import SportsApiClient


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


if __name__ == "__main__":
    unittest.main()
