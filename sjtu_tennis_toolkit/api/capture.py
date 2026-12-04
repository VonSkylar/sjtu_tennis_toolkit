"""Capture and compare a real browser ConfirmOrder request without submitting it."""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from sjtu_tennis_toolkit.api.client import DEFAULT_REFERER, SportsApiClient
from sjtu_tennis_toolkit.api.crypto import js_json
from sjtu_tennis_toolkit.api.payload import (
    build_order_payload,
    build_spaces,
    pick_motion_type,
)
from sjtu_tennis_toolkit.constants import BOOKING_RULES, USER_DATA_DIR
from sjtu_tennis_toolkit.models import VENUES_BY_KEY

_RSA_HOOK_INIT_SCRIPT = """(() => {
  window.__agyRsaInputs = [];
  let _jsEncrypt = window.JSEncrypt;
  const wrap = function(cls) {
    try {
      if (cls && cls.prototype && cls.prototype.encryptLong && !cls.prototype.__agyWrapped) {
        const orig = cls.prototype.encryptLong;
        cls.prototype.encryptLong = function(input) {
          try {
            window.__agyRsaInputs.push(String(input));
          } catch (_) {}
          return orig.apply(this, arguments);
        };
        cls.prototype.__agyWrapped = true;
      }
    } catch (_) {}
    return cls;
  };
  if (_jsEncrypt) {
    _jsEncrypt = wrap(_jsEncrypt);
  }
  try {
    Object.defineProperty(window, "JSEncrypt", {
      configurable: true,
      get() {
        return _jsEncrypt;
      },
      set(val) {
        _jsEncrypt = wrap(val);
      },
    });
  } catch (_) {}
})();"""

_DEVICE_ID_JS = """() => {
  let id = localStorage.getItem("venue-device-id");
  if (!id) {
    id = "d-" + Date.now().toString(36) + "-" + Math.random().toString(36).substr(2, 9);
    localStorage.setItem("venue-device-id", id);
  }
  return id;
}"""

_SESSION_KEY_RE = re.compile(r"^[0-9A-Z]{16}$")
_TIMESTAMP_MS_RE = re.compile(r"^\d{13}$")


def sanitize_headers(headers: dict[str, str]) -> dict[str, str]:
    """Redact cookie values (keeping cookie names) and sensitive auth values."""
    sanitized: dict[str, str] = {}
    for key, value in headers.items():
        lower = key.lower()
        if lower == "cookie":
            parts = []
            for item in value.split(";"):
                item = item.strip()
                if not item:
                    continue
                if "=" in item:
                    name, _ = item.split("=", 1)
                    parts.append(f"{name.strip()}=<redacted>")
                else:
                    parts.append("<redacted>")
            sanitized[key] = "; ".join(parts)
        else:
            sanitized[key] = value
    return sanitized


def decrypt_aes_gcm_body(body: str, key: str) -> str:
    """Decrypt ``b64(iv).b64(ct+tag)`` using *key*."""
    parts = body.split(".")
    if len(parts) != 2:
        raise ValueError(f"请求体格式异常，期望 2 段 Base64，实际 {len(parts)} 段")
    iv = base64.b64decode(parts[0])
    ct_and_tag = base64.b64decode(parts[1])
    plaintext = AESGCM(key.encode("utf-8")).decrypt(iv, ct_and_tag, None)
    return plaintext.decode("utf-8")


def _typed_repr(value: Any) -> str:
    return f"{type(value).__name__}({value!r})"


def compare_payloads(browser_plain: str, our_plain: str) -> dict[str, Any]:
    """Compare browser plaintext JSON and our generated plaintext JSON."""
    identical = browser_plain == our_plain
    browser_obj = json.loads(browser_plain)
    our_obj = json.loads(our_plain)

    browser_top_keys = list(browser_obj.keys())
    our_top_keys = list(our_obj.keys())
    top_key_set_diff = {
        "only_in_browser": [k for k in browser_top_keys if k not in our_obj],
        "only_in_ours": [k for k in our_top_keys if k not in browser_obj],
    }

    top_value_diffs: dict[str, dict[str, Any]] = {}
    for key in dict.fromkeys([*browser_top_keys, *our_top_keys]):
        if key == "spaces":
            continue
        if key not in browser_obj or key not in our_obj:
            continue
        b_val = browser_obj[key]
        o_val = our_obj[key]
        if b_val != o_val or type(b_val) is not type(o_val):
            top_value_diffs[key] = {
                "browser": _typed_repr(b_val),
                "ours": _typed_repr(o_val),
            }

    b_spaces = browser_obj.get("spaces") or []
    o_spaces = our_obj.get("spaces") or []
    b_item = b_spaces[0] if b_spaces and isinstance(b_spaces[0], dict) else {}
    o_item = o_spaces[0] if o_spaces and isinstance(o_spaces[0], dict) else {}
    b_item_keys = list(b_item.keys())
    o_item_keys = list(o_item.keys())

    space0_value_diffs: dict[str, dict[str, Any]] = {}
    for key in dict.fromkeys([*b_item_keys, *o_item_keys]):
        if key not in b_item or key not in o_item:
            continue
        b_val = b_item[key]
        o_val = o_item[key]
        if b_val != o_val or type(b_val) is not type(o_val):
            space0_value_diffs[key] = {
                "browser": _typed_repr(b_val),
                "ours": _typed_repr(o_val),
            }

    return {
        "plaintext_identical": identical,
        "top_keys_browser_order": browser_top_keys,
        "top_keys_our_order": our_top_keys,
        "top_keys_same_order": browser_top_keys == our_top_keys,
        "top_key_set_diff": top_key_set_diff,
        "top_value_diffs": top_value_diffs,
        "spaces_len_browser": len(b_spaces),
        "spaces_len_ours": len(o_spaces),
        "space0_keys_browser_order": b_item_keys,
        "space0_keys_our_order": o_item_keys,
        "space0_keys_same_order": b_item_keys == o_item_keys,
        "space0_key_set_diff": {
            "only_in_browser": [k for k in b_item_keys if k not in o_item],
            "only_in_ours": [k for k in o_item_keys if k not in b_item],
        },
        "space0_value_diffs": space0_value_diffs,
    }


def _our_confirm_headers(device_id: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
        "X-Device-Id": device_id,
        "sid": "<rsa_b64>",
        "tim": "<rsa_b64>",
    }


def run_capture_order(venue_key: str = "east", wait_seconds: int = 600) -> int:
    """Launch browser, intercept ConfirmOrder, decrypt, and compare with our payload."""
    from playwright.sync_api import sync_playwright

    venue = VENUES_BY_KEY.get(venue_key)
    if not venue:
        raise ValueError(f"未知场馆：{venue_key}")
    url_id = str(BOOKING_RULES["venues"][venue_key]["id"])

    print(f"[capture-order] 启动抓包对比工具：{venue.name} ({venue_key})", flush=True)
    print("[capture-order] 本工具会拦截并中止 ConfirmOrder 请求，不会真正下单。", flush=True)

    captured: dict[str, Any] = {}

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            USER_DATA_DIR,
            headless=False,
            viewport={"width": 1400, "height": 950},
        )
        try:
            context.add_init_script(_RSA_HOOK_INIT_SCRIPT)

            def _handle_confirm_order(route) -> None:
                request = route.request
                try:
                    headers = request.all_headers()
                    captured["method"] = request.method
                    captured["url"] = request.url
                    captured["headers"] = headers
                    captured["post_data"] = request.post_data or ""
                finally:
                    route.abort()

            context.route("**/venue/personal/ConfirmOrder*", _handle_confirm_order)

            page = context.pages[0] if context.pages else context.new_page()
            page.goto(venue.url, wait_until="domcontentloaded", timeout=25000)

            print(
                "[capture-order] 请在弹出的窗口里随便选一个可选空场（任意日期，如明天），"
                "点立即下单 → 勾选同意 → 提交订单。程序会拦截这次请求，不会真正下单。",
                flush=True,
            )

            deadline = time.monotonic() + wait_seconds
            while time.monotonic() < deadline and not captured:
                if page.is_closed():
                    print("[capture-order] 浏览器页面已关闭。", flush=True)
                    return 1
                page.wait_for_timeout(500)

            if not captured:
                print("[capture-order] 等待提交订单超时（10 分钟）。", flush=True)
                return 2

            rsa_inputs = page.evaluate("() => window.__agyRsaInputs || []")
            if not isinstance(rsa_inputs, list):
                rsa_inputs = []

            session_keys = [x for x in rsa_inputs if isinstance(x, str) and _SESSION_KEY_RE.match(x)]
            timestamps = [x for x in rsa_inputs if isinstance(x, str) and _TIMESTAMP_MS_RE.match(x)]
            if not session_keys:
                print(
                    f"[capture-order] 未截获 16 位 AES 会话密钥，__agyRsaInputs 数量={len(rsa_inputs)}",
                    flush=True,
                )
                return 3

            aes_key = session_keys[-1]
            captured_tim = timestamps[-1] if timestamps else ""
            raw_body = str(captured.get("post_data") or "")
            browser_plain = decrypt_aes_gcm_body(raw_body, aes_key)
            browser_obj = json.loads(browser_plain)

            device_id = str(page.evaluate(_DEVICE_ID_JS))
            client = SportsApiClient(context.request, device_id)

            schedule_date_str = str(browser_obj.get("scheduleDate") or "")
            target_date = dt.date.fromisoformat(schedule_date_str)
            b_spaces = browser_obj.get("spaces") or []
            if not b_spaces or not isinstance(b_spaces[0], dict):
                raise RuntimeError("浏览器载荷缺少 spaces[0]")
            sub_site_id = str(b_spaces[0].get("subSiteId") or "")
            schedule_time = str(b_spaces[0].get("scheduleTime") or "")
            hour = int(schedule_time.split(":", 1)[0])

            venue_resp = client.venue_info(url_id)
            venue_data = venue_resp.get("data") or {}
            venue_id = str(venue_data["venueId"])
            motion_type = pick_motion_type(venue_data)

            dates_resp = client.date_list(url_id, str(motion_type["id"]), dt.date.today())
            date_entries = dates_resp.get("data") or []
            matched_date = next(
                (
                    entry
                    for entry in date_entries
                    if isinstance(entry, dict) and entry.get("date") == schedule_date_str
                ),
                None,
            )
            if not isinstance(matched_date, dict):
                raise RuntimeError(f"date_list 中未找到日期 {schedule_date_str}")
            date_id = str(matched_date["dateId"])

            situation_resp = client.field_situation(
                motion_type_id=str(motion_type["id"]),
                target_date=target_date,
                venue_id=venue_id,
                date_id=date_id,
            )
            fields = situation_resp.get("data") or []
            matched_field = next(
                (
                    f
                    for f in fields
                    if isinstance(f, dict) and str(f.get("fieldId") or "") == sub_site_id
                ),
                None,
            )
            if not isinstance(matched_field, dict):
                raise RuntimeError(f"field_situation 中未找到 fieldId={sub_site_id}")

            our_spaces = build_spaces(matched_field, hour)
            our_obj = build_order_payload(venue_id, motion_type, target_date, our_spaces)
            our_plain = js_json(our_obj)

            diff = compare_payloads(browser_plain, our_plain)
            if diff["plaintext_identical"]:
                print("\nPLAINTEXT IDENTICAL", flush=True)
            else:
                print("\n[capture-order] 明文存在差异：", flush=True)
                print(json.dumps(diff, ensure_ascii=False, indent=2), flush=True)

            browser_headers_raw = dict(captured.get("headers") or {})
            browser_headers_sanitized = sanitize_headers(browser_headers_raw)
            browser_headers_lower = {k.lower(): v for k, v in browser_headers_sanitized.items()}

            our_explicit_headers = _our_confirm_headers(device_id)
            our_lower_keys = {k.lower() for k in our_explicit_headers}
            browser_only_headers = {
                k: v for k, v in browser_headers_sanitized.items() if k.lower() not in our_lower_keys
            }

            print("\n[capture-order] 浏览器请求头（Cookie 值已脱敏）：", flush=True)
            print(json.dumps(browser_headers_sanitized, ensure_ascii=False, indent=2), flush=True)

            print("\n[capture-order] 我方 confirm_order（ApiRushBooker 页面内 fetch）显式发送请求头：", flush=True)
            print(json.dumps(our_explicit_headers, ensure_ascii=False, indent=2), flush=True)
            print(
                f"[capture-order] ApiRushBooker 通过页面内 fetch(..., credentials: 'include') 提交，"
                f"由 Chromium 自动附加 Cookie、Origin、Referer、User-Agent、Sec-Fetch-* 等浏览器头；"
                f"仅在无 page 的 APIRequestContext 回退路径才会使用 Referer: {DEFAULT_REFERER} 与 Content-Type: application/json;charset=utf-8。",
                flush=True,
            )

            print("\n[capture-order] 浏览器有而我方显式头没有的字段：", flush=True)
            print(json.dumps(browser_only_headers, ensure_ascii=False, indent=2), flush=True)

            sid_header = browser_headers_lower.get("sid", "")
            tim_header = browser_headers_lower.get("tim", "")
            tid_header = browser_headers_lower.get("tid")

            out_dir = Path("build")
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = out_dir / f"order_capture_{stamp}.json"
            report = {
                "captured_at": dt.datetime.now().isoformat(timespec="seconds"),
                "method": captured.get("method"),
                "url": captured.get("url"),
                "rsa_input_count": len(rsa_inputs),
                "captured_tim": captured_tim,
                "browser_has_tid": tid_header is not None,
                "sid_len": len(sid_header),
                "tim_len": len(tim_header),
                "browser_plain": browser_plain,
                "our_plain": our_plain,
                "diff": diff,
                "browser_headers_sanitized": browser_headers_sanitized,
                "our_explicit_headers": our_explicit_headers,
                "browser_only_headers": browser_only_headers,
            }
            out_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"\n[capture-order] 对比结果已保存：{out_path}", flush=True)
            return 0
        finally:
            context.close()
