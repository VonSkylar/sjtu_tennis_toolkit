"""Read-only API probe command (never submits ConfirmOrder)."""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

from sjtu_tennis_toolkit.api.client import SportsApiClient
from sjtu_tennis_toolkit.api.crypto import (
    generate_session_key,
    js_json,
    rsa_encrypt_b64,
)
from sjtu_tennis_toolkit.api.payload import (
    build_order_payload,
    build_spaces,
    pick_motion_type,
    slot_available,
)
from sjtu_tennis_toolkit.constants import BOOKING_RULES, CLOSE_HOUR, OPEN_HOUR, USER_DATA_DIR
from sjtu_tennis_toolkit.exceptions import RequestRateLimited, RequestTooFrequent, SessionExpired
from sjtu_tennis_toolkit.models import VENUES_BY_KEY

_DEVICE_ID_JS = """() => {
  let id = localStorage.getItem("venue-device-id");
  if (!id) {
    id = "d-" + Date.now().toString(36) + "-" + Math.random().toString(36).substr(2, 9);
    localStorage.setItem("venue-device-id", id);
  }
  return id;
}"""


def _sanitize_user(user_data: Any) -> dict[str, Any]:
    if not isinstance(user_data, dict):
        return {"present": bool(user_data)}
    return {
        "present": True,
        "keys": sorted(user_data.keys()),
        "userType": user_data.get("userType"),
    }


def run_api_probe(venue_key: str = "east", wait_login_seconds: int = 180) -> int:
    """Open the persistent browser profile, query read-only APIs, and dump summary."""
    from playwright.sync_api import sync_playwright

    venue = VENUES_BY_KEY.get(venue_key)
    if not venue:
        raise ValueError(f"未知场馆：{venue_key}")
    url_id = str(BOOKING_RULES["venues"][venue_key]["id"])

    print(f"[api-probe] 启动只读探测：{venue.name} ({venue_key})", flush=True)
    print("[api-probe] 本命令不会提交任何预约或 ConfirmOrder 请求。", flush=True)

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            USER_DATA_DIR,
            headless=False,
            viewport={"width": 1400, "height": 950},
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(venue.url, wait_until="domcontentloaded", timeout=20000)

            deadline = time.monotonic() + wait_login_seconds
            prompted = False
            clicked_campus_login = False
            device_id = ""
            client: SportsApiClient | None = None
            user_resp: dict[str, Any] = {}

            while time.monotonic() < deadline:
                current_url = (page.url or "").lower()
                if "sports.sjtu.edu.cn" in current_url and "/login" not in current_url:
                    try:
                        device_id = str(page.evaluate(_DEVICE_ID_JS))
                        client = SportsApiClient(context.request, device_id)
                        user_resp = client.current_user()
                        if user_resp.get("data"):
                            break
                    except (SessionExpired, RequestTooFrequent):
                        pass
                    except Exception:
                        pass

                    if not clicked_campus_login:
                        try:
                            btn = page.get_by_text("校内人员登录", exact=True)
                            if btn.count() > 0 and btn.first.is_visible():
                                btn.first.click(timeout=1500)
                                clicked_campus_login = True
                        except Exception:
                            pass

                if not prompted:
                    print(
                        "[api-probe] 未检测到已登录会话，请在弹出的 Chromium 窗口中完成交我办登录...",
                        flush=True,
                    )
                    try:
                        page.bring_to_front()
                    except Exception:
                        pass
                    prompted = True
                page.wait_for_timeout(2000)
            else:
                print("[api-probe] 等待登录超时，退出。", flush=True)
                return 2

            assert client is not None
            print("[api-probe] 已检测到登录会话。")

            venue_resp = client.venue_info(url_id)
            venue_data = venue_resp.get("data") or {}
            venue_id = str(venue_data.get("venueId") or "")
            motion_type = pick_motion_type(venue_data)
            print(
                f"[api-probe] venueId={venue_id}, motionType={motion_type.get('name')} "
                f"(id={motion_type.get('id')}, tension={motion_type.get('tension')})"
            )

            today = dt.date.today()
            target_date = today + dt.timedelta(days=1)
            dates_resp = client.date_list(url_id, str(motion_type["id"]), today)
            date_entries = dates_resp.get("data") or []
            date_list_items = [
                {k: ("<redacted>" if k == "dateId" else v) for k, v in entry.items()}
                for entry in date_entries
                if isinstance(entry, dict)
            ]
            print("[api-probe] date_list 全部条目（dateId 已脱敏）：", flush=True)
            print(json.dumps(date_list_items, ensure_ascii=False, indent=2), flush=True)
            chosen_entry = next(
                (
                    entry
                    for entry in date_entries
                    if isinstance(entry, dict) and entry.get("date") == target_date.isoformat()
                ),
                date_entries[0] if date_entries else None,
            )
            if not isinstance(chosen_entry, dict):
                print(f"[api-probe] date_list 返回空：{dates_resp}")
                return 1

            probed_date = dt.date.fromisoformat(str(chosen_entry["date"]))
            date_id = str(chosen_entry["dateId"])
            print(f"[api-probe] 查询日期={probed_date.isoformat()} (dateId 已获取，长度={len(date_id)})")

            situation_resp = client.field_situation(
                motion_type_id=str(motion_type["id"]),
                target_date=probed_date,
                venue_id=venue_id,
                date_id=date_id,
            )
            fields = situation_resp.get("data") or []
            if situation_resp.get("code") not in (0, "0") or not isinstance(fields, list):
                print(f"[api-probe] field_situation 返回异常：{situation_resp}")
                return 1

            available_slots: list[dict[str, Any]] = []
            sample_payload: dict[str, Any] | None = None
            sample_header_lengths: dict[str, int] | None = None
            first_field_keys: list[str] = []
            first_price_keys: list[str] = []

            for field in fields:
                if not isinstance(field, dict):
                    continue
                if not first_field_keys:
                    first_field_keys = sorted(field.keys())
                price_list = field.get("priceList") or []
                if not first_price_keys and price_list and isinstance(price_list[0], dict):
                    first_price_keys = sorted(price_list[0].keys())

                open_hours: list[str] = []
                for hour in range(OPEN_HOUR, CLOSE_HOUR):
                    if slot_available(field, hour):
                        open_hours.append(f"{hour:02d}:00")
                        available_slots.append(
                            {
                                "fieldName": field.get("fieldName"),
                                "hour": f"{hour:02d}:00",
                            }
                        )
                        if sample_payload is None:
                            spaces = build_spaces(field, hour)
                            sample_payload = build_order_payload(
                                venue_id,
                                motion_type,
                                probed_date,
                                spaces,
                            )
                            key = generate_session_key()
                            tim = str(int(time.time() * 1000))
                            sample_header_lengths = {
                                "sid_b64_len": len(rsa_encrypt_b64(key)),
                                "tim_b64_len": len(rsa_encrypt_b64(tim)),
                                "plaintext_len": len(js_json(sample_payload).encode("utf-8")),
                            }

                field_name = field.get("fieldName")
                summary = ", ".join(open_hours) if open_hours else "无空位"
                print(f"  - {field_name}: {summary}")

            if sample_payload is not None and sample_header_lengths is not None:
                print("[api-probe] 首个可用格子的 ConfirmOrder 明文载荷（未发送）：")
                print(json.dumps(sample_payload, ensure_ascii=False, indent=2))
                print(f"[api-probe] 加密头长度信息：{sample_header_lengths}")
            else:
                print("[api-probe] 当前探测日期没有可用空场，未生成样例下单载荷。")

            output_dir = Path("build")
            output_dir.mkdir(parents=True, exist_ok=True)
            out_path = output_dir / f"api_probe_{today.isoformat()}.json"
            sanitized = {
                "probed_at": dt.datetime.now().isoformat(timespec="seconds"),
                "venue_key": venue_key,
                "venue_name": venue.name,
                "user": _sanitize_user(user_resp.get("data")),
                "clock_offset_seconds": client.last_clock_offset_seconds,
                "venue_id": venue_id,
                "motion_type": {
                    "id": motion_type.get("id"),
                    "name": motion_type.get("name"),
                    "tension": motion_type.get("tension"),
                    "writeOffType": motion_type.get("writeOffType"),
                },
                "date_list_count": len(date_entries),
                "date_list_items": date_list_items,
                "probed_date": probed_date.isoformat(),
                "date_id": "<redacted>",
                "field_count": len(fields),
                "field_keys": first_field_keys,
                "price_list_item_keys": first_price_keys,
                "available_count": len(available_slots),
                "available_slots": available_slots,
                "sample_order_payload": sample_payload,
                "sample_header_lengths": sample_header_lengths,
            }
            out_path.write_text(
                json.dumps(sanitized, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"[api-probe] 脱敏结果已保存至：{out_path}")
            return 0
        except RequestRateLimited as exc:
            print(f"[api-probe] 触发学校限流：{exc}")
            return 3
        finally:
            context.close()
