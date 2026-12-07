"""HTTP API client reusing Playwright's authenticated request context."""

from __future__ import annotations

import datetime as dt
import email.utils
import json
import time
from dataclasses import dataclass
from typing import Any

from sjtu_tennis_toolkit.api.crypto import (
    aes_gcm_encrypt,
    generate_session_key,
    js_json,
    rsa_encrypt_b64,
)
from sjtu_tennis_toolkit.api.payload import classify_confirm_response
from sjtu_tennis_toolkit.constants import BOOKING_RULES
from sjtu_tennis_toolkit.exceptions import (
    RequestRateLimited,
    RequestTooFrequent,
    SessionExpired,
)

SCHOOL_ORIGIN = BOOKING_RULES["schoolOrigin"]
DEFAULT_REFERER = f"{SCHOOL_ORIGIN}/pc/"
_API_RULES = BOOKING_RULES["api"]
DEFAULT_TIMEOUT_MS = int(_API_RULES["requestTimeoutMs"])
_ENDPOINTS = _API_RULES["endpoints"]
_DAILY_KEYWORDS = tuple(_API_RULES["rateLimitKeywords"]["daily"])
_FREQUENT_KEYWORDS = tuple(_API_RULES["rateLimitKeywords"]["frequent"])

_PAGE_FETCH_JS = """async ({ url, headers, body, timeoutMs }) => {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, {
      method: "POST",
      credentials: "include",
      headers,
      body,
      signal: controller.signal,
    });
    const text = await resp.text();
    const dateHeader = resp.headers.get("date") || "";
    return {
      status: resp.status,
      url: resp.url,
      text,
      headers: dateHeader ? { date: dateHeader } : {},
    };
  } finally {
    clearTimeout(timer);
  }
}"""


class _FetchResponse:
    """Adapter exposing ``APIResponse``-like attributes for ``page.evaluate`` fetch results."""

    def __init__(
        self,
        *,
        status: int,
        url: str,
        text_body: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.url = url
        self._text = text_body
        self.headers = headers or {}

    def text(self) -> str:
        return self._text


@dataclass(frozen=True)
class OrderResult:
    """Structured result from ``POST /venue/personal/ConfirmOrder``."""

    code: int | str | None
    msg: str
    data: Any
    kind: str
    raw: dict[str, Any]


class SportsApiClient:
    """Thin wrapper over ``https://sports.sjtu.edu.cn`` API endpoints."""

    def __init__(
        self,
        request_context: Any,
        device_id: str,
        *,
        page: Any = None,
        base_url: str = SCHOOL_ORIGIN,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> None:
        self._request = request_context
        self._page = page
        self.device_id = device_id
        self.base_url = base_url.rstrip("/")
        self.timeout_ms = timeout_ms
        self.last_server_date: dt.datetime | None = None
        self.last_clock_offset_seconds: float | None = None

    def _base_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "X-Device-Id": self.device_id,
            "Referer": DEFAULT_REFERER,
        }
        if extra:
            headers.update(extra)
        return headers

    def _record_server_clock(self, response: Any) -> None:
        headers = getattr(response, "headers", None) or {}
        raw_date = headers.get("date") or headers.get("Date")
        if not raw_date:
            return
        try:
            server_dt = email.utils.parsedate_to_datetime(raw_date)
        except (TypeError, ValueError):
            return
        if server_dt.tzinfo is None:
            server_dt = server_dt.replace(tzinfo=dt.timezone.utc)
        now_utc = dt.datetime.now(dt.timezone.utc)
        self.last_server_date = server_dt
        self.last_clock_offset_seconds = (server_dt - now_utc).total_seconds()

    def _parse_json_response(
        self,
        response: Any,
        *,
        raise_on_frequent: bool = True,
        raise_runtime_on_non_json: bool = False,
    ) -> dict[str, Any]:
        self._record_server_clock(response)
        final_url = str(getattr(response, "url", "") or "").lower()
        if "/login" in final_url or "jaccount.sjtu.edu.cn" in final_url:
            raise SessionExpired("会话已过期，请求被重定向到登录页。")

        status = getattr(response, "status", 0)
        if status in (401, 403):
            raise SessionExpired(f"会话未授权（HTTP {status}）。")

        text = response.text()
        try:
            payload = json.loads(text)
        except ValueError as exc:
            if raise_runtime_on_non_json or status >= 500 or status == 0:
                raise RuntimeError(f"接口返回非 JSON 响应（HTTP {status}），服务端异常。") from exc
            raise SessionExpired(f"接口返回非 JSON 响应（HTTP {status}），可能登录态已失效。") from exc

        if not isinstance(payload, dict):
            raise RuntimeError(f"接口返回格式异常：{type(payload).__name__}")

        msg = str(payload.get("msg") or "")
        if any(keyword in msg for keyword in _DAILY_KEYWORDS):
            raise RequestRateLimited(f"学校系统提示：{msg}")
        if raise_on_frequent and any(keyword in msg for keyword in _FREQUENT_KEYWORDS):
            raise RequestTooFrequent(f"学校系统提示：{msg}")
        return payload

    def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        response = self._request.get(
            f"{self.base_url}{path}",
            params=params,
            headers=self._base_headers(),
            timeout=self.timeout_ms if timeout_ms is None else timeout_ms,
        )
        return self._parse_json_response(response)

    def _post_json(
        self,
        path: str,
        body: Any,
        *,
        headers: dict[str, str] | None = None,
        raise_on_frequent: bool = True,
        raise_runtime_on_non_json: bool = False,
    ) -> dict[str, Any]:
        req_headers = self._base_headers({"Content-Type": "application/json;charset=utf-8"})
        if headers:
            req_headers.update(headers)
        raw_str = body if isinstance(body, str) else js_json(body)
        # Send bytes so Playwright does not JSON-quote raw string payloads.
        data = raw_str.encode("utf-8")
        response = self._request.post(
            f"{self.base_url}{path}",
            headers=req_headers,
            data=data,
            timeout=self.timeout_ms,
        )
        return self._parse_json_response(
            response,
            raise_on_frequent=raise_on_frequent,
            raise_runtime_on_non_json=raise_runtime_on_non_json,
        )

    def _post_form(self, path: str, form_data: dict[str, Any]) -> dict[str, Any]:
        response = self._request.post(
            f"{self.base_url}{path}",
            headers=self._base_headers(),
            form=form_data,
            timeout=self.timeout_ms,
        )
        return self._parse_json_response(response)

    def current_user(self) -> dict[str, Any]:
        return self._get_json(_ENDPOINTS["currentUser"])

    def venue_info(self, url_id: str) -> dict[str, Any]:
        return self._post_form(_ENDPOINTS["venueInfo"], {"id": url_id})

    def date_list(
        self,
        url_id: str,
        motion_type_id: str,
        today: dt.date | None = None,
    ) -> dict[str, Any]:
        day = today or dt.date.today()
        return self._post_json(
            _ENDPOINTS["dateList"],
            {
                "id": url_id,
                "feildType": motion_type_id,
                "date": day.isoformat(),
            },
        )

    def field_situation(
        self,
        *,
        motion_type_id: str,
        target_date: dt.date,
        venue_id: str,
        date_id: str,
    ) -> dict[str, Any]:
        return self._post_json(
            _ENDPOINTS["fieldSituation"],
            {
                "fieldType": motion_type_id,
                "date": target_date.isoformat(),
                "venueId": venue_id,
                "dateId": date_id,
            },
        )

    def confirm_order(self, payload_dict: dict[str, Any]) -> OrderResult:
        session_key = generate_session_key()
        timestamp_ms = str(int(time.time() * 1000))
        encrypted_body = aes_gcm_encrypt(js_json(payload_dict), session_key)
        sid = rsa_encrypt_b64(session_key)
        tim = rsa_encrypt_b64(timestamp_ms)

        if self._page is not None:
            fetch_result = self._page.evaluate(
                _PAGE_FETCH_JS,
                {
                    "url": f"{self.base_url}{_ENDPOINTS['confirmOrder']}",
                    "headers": {
                        "Content-Type": "application/json;charset=UTF-8",
                        "Accept": "application/json, text/plain, */*",
                        "X-Device-Id": self.device_id,
                        "sid": sid,
                        "tim": tim,
                    },
                    "body": encrypted_body,
                    "timeoutMs": self.timeout_ms,
                },
            )
            response = _FetchResponse(
                status=int(fetch_result.get("status") or 0),
                url=str(fetch_result.get("url") or ""),
                text_body=str(fetch_result.get("text") or ""),
                headers=dict(fetch_result.get("headers") or {}),
            )
            raw = self._parse_json_response(
                response,
                raise_on_frequent=False,
                raise_runtime_on_non_json=True,
            )
        else:
            raw = self._post_json(
                _ENDPOINTS["confirmOrder"],
                encrypted_body,
                headers={"sid": sid, "tim": tim},
                raise_on_frequent=False,
                raise_runtime_on_non_json=True,
            )

        return OrderResult(
            code=raw.get("code"),
            msg=str(raw.get("msg") or ""),
            data=raw.get("data"),
            kind=classify_confirm_response(raw),
            raw=raw,
        )

    def order_detail(self, order_id: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        verify_timeout = int(_API_RULES["orderVerify"]["requestTimeoutMs"])
        return self._get_json(
            _ENDPOINTS["orderDetail"],
            params={"orderId": order_id},
            timeout_ms=verify_timeout if timeout_ms is None else timeout_ms,
        )
