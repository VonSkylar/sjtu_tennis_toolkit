"""Pure request/response payload helpers for the SJTU sports API."""

from __future__ import annotations

import copy
import datetime as dt
import json
from typing import Any

from sjtu_tennis_toolkit.api.crypto import js_json
from sjtu_tennis_toolkit.constants import BOOKING_RULES, CLOSE_HOUR, OPEN_HOUR

TENSION_LABELS: dict[int, str] = {
    0: "正常",
    1: "紧张",
    2: "很紧张",
    3: "非常紧张",
    4: "很紧张(签退)",
}


def pick_motion_type(venue_data: dict[str, Any]) -> dict[str, Any]:
    """Select the tennis motion type entry from ``queryVenueById`` data."""
    motion_types = venue_data.get("motionTypes")
    if not isinstance(motion_types, list) or not motion_types:
        raise ValueError("场馆信息缺少 motionTypes")

    for item in motion_types:
        if isinstance(item, dict) and "网球" in str(item.get("name", "")):
            return item
    first = motion_types[0]
    if not isinstance(first, dict):
        raise ValueError("场馆 motionTypes 格式无效")
    return first


def tension_label(tension: int | str | None) -> str:
    """Map numeric ``tension`` to the frontend's ``tenSity`` string."""
    if tension is None or tension == "":
        return ""
    try:
        key = int(tension)
    except (TypeError, ValueError):
        return str(tension)
    return TENSION_LABELS.get(key, "")


def hour_to_slot_index(hour: int) -> int:
    """Convert an hour (7..21) to the ``priceList`` index (0..14)."""
    if not (OPEN_HOUR <= hour < CLOSE_HOUR):
        raise ValueError(f"小时必须在 {OPEN_HOUR} 到 {CLOSE_HOUR - 1} 之间：{hour}")
    return hour - OPEN_HOUR


def period_label(hour: int) -> str:
    """Return ``HH:00-HH+1:00`` matching the frontend ``period(t)`` helper."""
    hour_to_slot_index(hour)
    return f"{hour:02d}:00-{hour + 1:02d}:00"


def slot_available(field: dict[str, Any], hour: int) -> bool:
    """Return True if *field* has an available slot (status == 0) at *hour*."""
    idx = hour_to_slot_index(hour)
    price_list = field.get("priceList")
    if not isinstance(price_list, list) or idx >= len(price_list):
        return False
    cell = price_list[idx]
    if not isinstance(cell, dict):
        return False
    return cell.get("status") in (0, "0")


def build_spaces(field: dict[str, Any], hour: int) -> list[dict[str, Any]]:
    """Build the ``spaces`` list for ``ConfirmOrder`` from one field's ``priceList``."""
    idx = hour_to_slot_index(hour)
    price_list = field.get("priceList")
    if not isinstance(price_list, list) or idx >= len(price_list):
        raise ValueError(f"场地 {field.get('fieldName', '?')} 缺少 {hour:02d}:00 时段数据")
    cell = price_list[idx]
    if not isinstance(cell, dict):
        raise ValueError("priceList 时段项格式无效")

    item = copy.deepcopy(cell)
    item["scheduleTime"] = period_label(hour)
    item["subSitename"] = field["fieldName"]
    item["subSiteId"] = field["fieldId"]
    item["tensity"] = field.get("fieldDetailStatus")
    item["venueNum"] = 1
    item["status"] = 1

    # Mirror ``JSON.parse(JSON.stringify(list).replace(/price/g, "venuePrice"))``.
    replaced = js_json([item]).replace("price", "venuePrice")
    return json.loads(replaced)


def build_order_payload(
    venue_id: str,
    motion_type: dict[str, Any],
    target_date: dt.date,
    spaces: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build the plaintext ``ConfirmOrder`` JSON object matching ``agreeTerms``."""
    return {
        "venTypeId": motion_type["id"],
        "venueId": venue_id,
        "fieldType": motion_type["name"],
        "returnUrl": f"{BOOKING_RULES['schoolOrigin']}/#/paymentResult/1",
        "scheduleDate": target_date.isoformat(),
        "week": str(target_date.isoweekday() % 7),
        "spaces": spaces,
        "tenSity": tension_label(motion_type.get("tension")),
    }


def classify_confirm_response(payload: dict[str, Any]) -> str:
    """Classify a ``ConfirmOrder`` response into a handling category.

    Returns one of: ``"success"``, ``"captcha"``, ``"profile"``,
    ``"rate"``, or ``"taken_or_other"``.
    """
    code = payload.get("code")
    msg = str(payload.get("msg") or "")

    if code in (0, "0"):
        return "success"
    if code in (1002, "1002", 1003, "1003"):
        return "captcha"
    if code in (10001, "10001"):
        return "profile"
    if "频繁" in msg or "超过限制" in msg:
        return "rate"
    return "taken_or_other"
