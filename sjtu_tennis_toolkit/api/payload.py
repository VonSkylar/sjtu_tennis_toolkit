"""Pure request/response payload helpers for the SJTU sports API."""

from __future__ import annotations

import copy
import datetime as dt
import json
from typing import Any

from sjtu_tennis_toolkit.constants import BOOKING_RULES, CLOSE_HOUR, OPEN_HOUR

_API_RULES = BOOKING_RULES["api"]
TENSION_LABELS: dict[int, str] = {
    int(k): v for k, v in _API_RULES["tensionLabels"].items()
}
_RESPONSE_CODES = _API_RULES["responseCodes"]
_SUCCESS_CODES = tuple(_RESPONSE_CODES["success"]) + tuple(str(c) for c in _RESPONSE_CODES["success"])
_CAPTCHA_CODES = tuple(_RESPONSE_CODES["captcha"]) + tuple(str(c) for c in _RESPONSE_CODES["captcha"])
_PROFILE_CODES = tuple(_RESPONSE_CODES["profile"]) + tuple(str(c) for c in _RESPONSE_CODES["profile"])
_SERVER_ERROR_CODES = tuple(_RESPONSE_CODES["serverError"]) + tuple(str(c) for c in _RESPONSE_CODES["serverError"])
_SERVER_ERROR_KEYWORDS = tuple(_API_RULES["serverErrorKeywords"])
_ORDER_VERIFY = _API_RULES["orderVerify"]
_CONFIRMED_ORDER_STATES = frozenset(str(s) for s in _ORDER_VERIFY["confirmedStates"])
_UNPAID_ORDER_STATES = frozenset(str(s) for s in _ORDER_VERIFY["unpaidStates"])
_CANCELLED_ORDER_STATES = frozenset(str(s) for s in _ORDER_VERIFY["cancelledStates"])
_RATE_KEYWORDS = tuple(
    _API_RULES["rateLimitKeywords"]["frequent"] + _API_RULES["rateLimitKeywords"]["daily"]
)


def js_json(obj: Any) -> str:
    """Serialize *obj* identically to ``JSON.stringify`` without whitespace."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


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
        "returnUrl": f"{BOOKING_RULES['schoolOrigin']}{_API_RULES['endpoints']['returnUrlPath']}",
        "scheduleDate": target_date.isoformat(),
        "week": str(target_date.isoweekday() % 7),
        "spaces": spaces,
        "tenSity": tension_label(motion_type.get("tension")),
    }


def _has_result_code(code: Any) -> bool:
    if code is None or isinstance(code, bool):
        return False
    if isinstance(code, int):
        return True
    if isinstance(code, str):
        return bool(code.strip())
    return False


def classify_confirm_response(payload: dict[str, Any]) -> str:
    """Classify a ``ConfirmOrder`` response into a handling category.

    Returns one of: ``"success"``, ``"captcha"``, ``"profile"``,
    ``"rate"``, ``"unknown"``, or ``"taken_or_other"``.
    """
    if not isinstance(payload, dict) or not _has_result_code(payload.get("code")):
        return "unknown"

    code = payload.get("code")
    msg = str(payload.get("msg") or "")

    if code in _SUCCESS_CODES:
        return "success"
    if code in _CAPTCHA_CODES:
        return "captcha"
    if code in _PROFILE_CODES:
        return "profile"
    if any(keyword in msg for keyword in _RATE_KEYWORDS):
        return "rate"
    return "taken_or_other"


def is_server_error(payload: Any) -> bool:
    """Return True if a ``ConfirmOrder`` response represents a server error."""
    if not isinstance(payload, dict):
        return False
    code = payload.get("code")
    if code in _SERVER_ERROR_CODES:
        return True
    msg = str(payload.get("msg") or "")
    return any(keyword in msg for keyword in _SERVER_ERROR_KEYWORDS)


def normalize_order_id(raw_order_id: Any) -> str:
    """Return a trimmed order ID string, or ``""`` when invalid/missing."""
    if isinstance(raw_order_id, bool) or not isinstance(raw_order_id, (str, int)):
        return ""
    return str(raw_order_id).strip()


def evaluate_order_detail(
    detail_resp: Any,
    *,
    venue_id: str = "",
    target_date: dt.date | str = "",
    schedule_time: str = "",
    field_name: str = "",
    field_id: str | None = None,
) -> dict[str, Any]:
    """Validate ``personalOrderDetail`` payload against the target slot and state."""
    if not isinstance(detail_resp, dict):
        return {
            "status": "unverified",
            "verified": False,
            "orderState": "",
            "reason": "订单详情返回格式异常",
        }
    if "code" in detail_resp and detail_resp.get("code") is not None and detail_resp.get("code") not in (0, "0"):
        return {
            "status": "unverified",
            "verified": False,
            "orderState": "",
            "reason": "订单详情返回格式异常",
        }
    detail = detail_resp.get("data")
    if not isinstance(detail, dict):
        return {
            "status": "unverified",
            "verified": False,
            "orderState": "",
            "reason": "订单详情返回格式异常",
        }

    raw_state = detail.get("orderstateid")
    order_state = "" if raw_state is None else str(raw_state).strip()

    expected_venue_id = str(venue_id or "").strip()
    actual_venue_id = str(detail.get("venueid") if detail.get("venueid") is not None else "").strip()
    if expected_venue_id and actual_venue_id != expected_venue_id:
        return {
            "status": "mismatch",
            "verified": False,
            "orderState": order_state,
            "reason": "场馆不一致",
        }

    target_date_str = target_date.isoformat() if isinstance(target_date, dt.date) else str(target_date or "").strip()
    expected_time = "".join(str(schedule_time or "").split())
    expected_field_name = str(field_name or "").strip()
    expected_field_id = str(field_id).strip() if field_id is not None else ""

    spaces = detail.get("space")
    if not isinstance(spaces, list) or not spaces:
        return {
            "status": "mismatch",
            "verified": False,
            "orderState": order_state,
            "reason": "日期、时段或场地不一致",
        }

    matched = False
    for space in spaces:
        if not isinstance(space, dict):
            continue
        space_date = str(space.get("scheduleDate") or "")[:10]
        if target_date_str and space_date != target_date_str:
            continue
        space_time = "".join(str(space.get("scheduleTime") or "").split())
        if expected_time and space_time != expected_time:
            continue
        space_name = str(space.get("subSitename") or "").strip()
        if expected_field_name and space_name != expected_field_name:
            continue
        raw_sub_site_id = space.get("subSiteId")
        space_field_id = "" if raw_sub_site_id is None else str(raw_sub_site_id).strip()
        if expected_field_id and space_field_id and space_field_id != expected_field_id:
            continue
        matched = True
        break

    if not matched:
        return {
            "status": "mismatch",
            "verified": False,
            "orderState": order_state,
            "reason": "日期、时段或场地不一致",
        }

    if order_state in _CONFIRMED_ORDER_STATES:
        return {"status": "confirmed", "verified": True, "orderState": order_state, "reason": ""}
    if order_state in _UNPAID_ORDER_STATES:
        return {"status": "unpaid", "verified": True, "orderState": order_state, "reason": ""}
    if order_state in _CANCELLED_ORDER_STATES:
        return {
            "status": "cancelled",
            "verified": False,
            "orderState": order_state,
            "reason": "订单已取消或支付超时",
        }
    return {
        "status": "unknown_state",
        "verified": False,
        "orderState": order_state,
        "reason": f"未知订单状态码：{order_state or '空'}",
    }
