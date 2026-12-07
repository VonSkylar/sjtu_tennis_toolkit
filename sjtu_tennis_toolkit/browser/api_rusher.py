"""ApiRushBooker - direct HTTP API booking at the configured release time."""

from __future__ import annotations

import datetime as dt
import json
import queue
import re
import time
from pathlib import Path
from typing import Any

from sjtu_tennis_toolkit.api.client import OrderResult, SportsApiClient
from sjtu_tennis_toolkit.api.payload import (
    build_order_payload,
    build_spaces,
    evaluate_order_detail,
    is_server_error,
    normalize_order_id,
    pick_motion_type,
    slot_available,
)
from sjtu_tennis_toolkit.browser.rusher import RushBooker
from sjtu_tennis_toolkit.config import (
    is_rush_start_allowed,
    rush_allowed_courts,
    rush_court_attempt_order,
    rush_deadline_datetime,
    rush_release_datetime,
)
from sjtu_tennis_toolkit.constants import BOOKING_RULES
from sjtu_tennis_toolkit.exceptions import (
    RequestRateLimited,
    RequestTooFrequent,
    SessionExpired,
)
from sjtu_tennis_toolkit.models import RushConfig, Slot

RUSH_LOG_FILE = Path("rush_log.txt")
_DEVICE_ID_JS = """() => {
  let id = localStorage.getItem("venue-device-id");
  if (!id) {
    id = "d-" + Date.now().toString(36) + "-" + Math.random().toString(36).substr(2, 9);
    localStorage.setItem("venue-device-id", id);
  }
  return id;
}"""
_API_RULES = BOOKING_RULES["api"]
_POLL_MS = _API_RULES["pollIntervalsMs"]
_PRE_RELEASE_CHECK_SECONDS = float(_POLL_MS["preReleaseCheckSeconds"])
_DATE_POLL_INTERVAL_SECONDS = float(_POLL_MS["date"]) / 1000.0
_GRID_POLL_INTERVAL_SECONDS = float(_POLL_MS["grid"]) / 1000.0
_FREQUENT_WAIT_SECONDS = float(_POLL_MS["frequentWait"]) / 1000.0
_DAILY_KEYWORDS = tuple(_API_RULES["rateLimitKeywords"]["daily"])
_CONSECUTIVE_SERVER_ERROR_LIMIT = int(_API_RULES["consecutiveServerErrorLimit"])
_CONSECUTIVE_GRID_ERROR_LIMIT = int(_API_RULES["consecutiveGridErrorLimit"])
_ORDER_VERIFY = _API_RULES["orderVerify"]
_VERIFY_MAX_ATTEMPTS = int(_ORDER_VERIFY["maxAttempts"])
_VERIFY_RETRY_DELAY_SECONDS = float(_ORDER_VERIFY["retryDelayMs"]) / 1000.0
_ORDER_DETAIL_ROUTE = str(_API_RULES["endpoints"]["orderDetailRoute"])


def _venue_url_id(venue_key: str) -> str:
    return str(BOOKING_RULES["venues"][venue_key]["id"])


def _extract_court_number(field: dict[str, Any]) -> int | None:
    name = str(field.get("fieldName") or "")
    match = re.search(r"(\d+)", name)
    return int(match.group(1)) if match else None


def _fields_by_court(fields: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    mapping: dict[int, dict[str, Any]] = {}
    for field in fields:
        if not isinstance(field, dict):
            continue
        court = _extract_court_number(field)
        if court is not None and court not in mapping:
            mapping[court] = field
    return mapping


class ApiRushBooker(RushBooker):
    """Timed rusher that submits ``ConfirmOrder`` directly via encrypted API."""

    def __init__(
        self,
        config_provider,
        events: queue.Queue,
        *,
        log_path: Path | None = None,
    ) -> None:
        super().__init__(config_provider, events)
        self._api_client: SportsApiClient | None = None
        self._api_page: Any = None
        self._venue_id: str = ""
        self._motion_type: dict[str, Any] = {}
        self._log_path = log_path or RUSH_LOG_FILE
        self._consecutive_server_errors = 0
        self._fallback_reason: str | None = None
        self._last_round_attempted_order = False
        self._last_api_empty_log_at = 0.0

    def _read_or_create_device_id(self, page) -> str:
        return str(page.evaluate(_DEVICE_ID_JS))

    def _prepare_before_release(self, context, page, config: RushConfig) -> None:
        self._api_page = page
        device_id = self._read_or_create_device_id(page)
        client = SportsApiClient(context.request, device_id, page=page)
        self._api_client = client

        while not self.stop_event.is_set() and is_rush_start_allowed(release_time=config.release_time):
            try:
                user_resp = client.current_user()
                if user_resp.get("data"):
                    break
                self._log_ready_wait("请在弹出的浏览器里登录交我办账号，登录完成后程序会自动继续。")
            except RequestRateLimited:
                raise
            except RequestTooFrequent:
                self._log_ready_wait("学校系统提示请求过于频繁，正在等待重试登录状态。")
            except SessionExpired:
                self._log_ready_wait("请在弹出的浏览器里登录交我办账号，登录完成后程序会自动继续。")
            except Exception as exc:
                self._log_ready_wait(f"正在等待接口登录态就绪：{exc}")
            self._wait_interruptibly(2.0)

        if self.stop_event.is_set():
            return

        url_id = _venue_url_id(config.venue.key)
        venue_resp = client.venue_info(url_id)
        venue_data = venue_resp.get("data")
        if not isinstance(venue_data, dict) or not venue_data.get("venueId"):
            raise RuntimeError(f"获取场馆信息失败：{venue_resp.get('msg') or venue_resp}")

        self._venue_id = str(venue_data["venueId"])
        self._motion_type = pick_motion_type(venue_data)

        offset = client.last_clock_offset_seconds
        offset_note = (
            f"，本机与服务器时差约 {offset:+.1f} 秒"
            if offset is not None
            else ""
        )
        self.events.put(
            (
                "log",
                f"接口直连预热完成：{config.venue.name} / {self._motion_type['name']}{offset_note}。",
            )
        )

    def _wait_for_release_time(self, config: RushConfig) -> None:
        release_at = rush_release_datetime(release_time=config.release_time)
        if dt.datetime.now() >= release_at:
            return

        self.events.put(("status", f"等待 {config.release_time.strftime('%H:%M:%S')}"))
        self.events.put(("log", f"接口已就绪，等待 {release_at.strftime('%H:%M:%S')} 开始直连抢场。"))

        pre_check_done = False
        while not self.stop_event.is_set():
            remaining = (release_at - dt.datetime.now()).total_seconds()
            if remaining <= 0:
                break
            if not pre_check_done and remaining <= _PRE_RELEASE_CHECK_SECONDS:
                pre_check_done = True
                self._refresh_session_before_release(release_at)
            self._wait_interruptibly(min(remaining, 0.1))

    def _refresh_session_before_release(self, release_at: dt.datetime | None = None) -> None:
        client = self._api_client
        page = self._api_page
        if client is None or page is None:
            return
        try:
            user_resp = client.current_user()
            if user_resp.get("data"):
                self.events.put(("log", "放场前 30 秒登录态检查正常。"))
                return
        except RequestRateLimited:
            raise
        except (SessionExpired, RequestTooFrequent, Exception):
            pass

        self.events.put(("log", "放场前 30 秒检测到登录态失效，正在刷新页面尝试静默续登。"))
        try:
            page.reload(wait_until="domcontentloaded", timeout=12000)
            self._wait_interruptibly(1.0)
            user_resp = client.current_user()
            if user_resp.get("data"):
                self.events.put(("log", "静默续登成功，继续等待放场。"))
                return
        except RequestRateLimited:
            raise
        except Exception:
            pass

        try:
            page.bring_to_front()
        except Exception:
            pass
        self.events.put(
            (
                "log",
                "放场前 30 秒登录态已失效，静默续登未恢复，请在弹出的浏览器中尽快重新登录，登录完成后会自动继续。",
            )
        )
        while not self.stop_event.is_set():
            if release_at is not None and dt.datetime.now() >= release_at:
                return
            self._wait_interruptibly(1.0)
            if self.stop_event.is_set() or (release_at is not None and dt.datetime.now() >= release_at):
                return
            try:
                user_resp = client.current_user()
                if user_resp.get("data"):
                    self.events.put(("log", "登录态已恢复，继续等待放场。"))
                    return
            except RequestRateLimited:
                raise
            except (SessionExpired, RequestTooFrequent, Exception):
                pass

    def _rush_until_deadline(self, page, timeout_error_type, config: RushConfig) -> Slot | None:
        if not self._api_client or not self._venue_id or not self._motion_type:
            self._prepare_before_release(page.context, page, config)
            if self.stop_event.is_set():
                return None

        client = self._api_client
        assert client is not None
        deadline = rush_deadline_datetime(release_time=config.release_time)
        url_id = _venue_url_id(config.venue.key)
        target_date_str = config.target_date.isoformat()
        date_id: str | None = None
        grid_error_count = 0
        self._consecutive_server_errors = 0
        self._fallback_reason = None

        self.events.put(("log", f"{config.release_time.strftime('%H:%M:%S')} 到，开始接口直连轮询 {target_date_str}。"))

        while not self.stop_event.is_set() and dt.datetime.now() < deadline:
            try:
                if not date_id:
                    date_resp = client.date_list(
                        url_id,
                        str(self._motion_type["id"]),
                        dt.date.today(),
                    )
                    date_entries = date_resp.get("data")
                    if isinstance(date_entries, list):
                        for item in date_entries:
                            if isinstance(item, dict) and item.get("date") == target_date_str:
                                date_id = str(item["dateId"])
                                self.events.put(("log", f"已获取目标日期 {target_date_str} 的 dateId，开始查询空场。"))
                                break
                    if not date_id:
                        self._log_attempt_wait(f"目标日期 {target_date_str} 暂未出现在开放列表中，继续轮询。")
                        self._wait_interruptibly(_DATE_POLL_INTERVAL_SECONDS)
                        continue

                situation_resp = client.field_situation(
                    motion_type_id=str(self._motion_type["id"]),
                    target_date=config.target_date,
                    venue_id=self._venue_id,
                    date_id=date_id,
                )
                if situation_resp.get("code") not in (0, "0"):
                    grid_error_count += 1
                    self._log_attempt_wait(f"查询场地失败：{situation_resp.get('msg') or situation_resp}")
                    if grid_error_count >= _CONSECUTIVE_GRID_ERROR_LIMIT:
                        self.events.put(("log", "查询空场连续异常，重新获取目标日期 dateId。"))
                        date_id = None
                        grid_error_count = 0
                    self._wait_interruptibly(_GRID_POLL_INTERVAL_SECONDS)
                    continue

                grid_error_count = 0
                raw_fields = situation_resp.get("data")
                if not isinstance(raw_fields, list) or not raw_fields:
                    self._log_attempt_wait("场地列表暂为空，继续轮询。")
                    self._wait_interruptibly(_GRID_POLL_INTERVAL_SECONDS)
                    continue

                fields_map = _fields_by_court(raw_fields)
                allowed_courts = rush_allowed_courts(
                    config.venue.key,
                    config.huxiaoming_court_scope,
                )
                court_order = rush_court_attempt_order(config.preferred_court, allowed_courts)

                ordered_slot, should_fallback, should_abort = self._try_api_candidates(
                    client,
                    page,
                    config,
                    fields_map,
                    court_order,
                    deadline,
                )
                if ordered_slot is not None:
                    return ordered_slot
                if should_abort:
                    return None
                if should_fallback:
                    if self._fallback_reason == "server_error":
                        self.events.put(("log", "接口直连连续返回服务器错误，自动切换到页面点击模式"))
                    else:
                        self.events.put(("log", "学校要求人工验证码，程序不会自动处理，正切回页面点击模式由你手动完成。"))
                    try:
                        page.bring_to_front()
                    except Exception:
                        pass
                    return super()._rush_until_deadline(page, timeout_error_type, config)

                if not self._last_round_attempted_order:
                    self._log_empty_grid_wait(f"已查空场（{len(raw_fields)} 片场地），目标时段暂无空位，继续轮询。")

                self._wait_interruptibly(_GRID_POLL_INTERVAL_SECONDS)
            except RequestRateLimited:
                raise
            except RequestTooFrequent as exc:
                self.events.put(("log", f"{exc}，等待 1 秒后继续。"))
                if self.stop_event.wait(_FREQUENT_WAIT_SECONDS):
                    return None
            except SessionExpired as exc:
                self.events.put(("log", f"{exc}，尝试刷新页面恢复会话。"))
                try:
                    page.reload(wait_until="domcontentloaded", timeout=12000)
                except Exception:
                    pass
                self._wait_interruptibly(0.5)
            except Exception as exc:
                if self._is_page_closed_error(exc):
                    self.events.put(("log", "浏览器页面已关闭，抢场停止。"))
                    self._stop_automatically(keep_browser_open=False)
                    return None
                self._log_attempt_wait(f"本轮接口抢场未完成：{exc}")
                self._wait_interruptibly(0.3)

        return None

    def _try_api_candidates(
        self,
        client: SportsApiClient,
        page,
        config: RushConfig,
        fields_map: dict[int, dict[str, Any]],
        court_order: tuple[int, ...],
        deadline: dt.datetime,
    ) -> tuple[Slot | None, bool, bool]:
        """Try available candidate slots in priority order.

        Returns ``(ordered_slot, should_fallback_to_click, should_abort)``.
        """
        self._last_round_attempted_order = False
        for time_slot in config.time_slots:
            for court in court_order:
                if self.stop_event.is_set() or dt.datetime.now() >= deadline:
                    return None, False, True
                field = fields_map.get(court)
                if not field or not slot_available(field, time_slot.start_hour):
                    continue

                spaces = build_spaces(field, time_slot.start_hour)
                payload = build_order_payload(
                    self._venue_id,
                    self._motion_type,
                    config.target_date,
                    spaces,
                )
                hour_text = f"{time_slot.start_hour:02d}:00"
                self.events.put(
                    ("log", f"接口提交下单：{config.venue.name} {config.target_date.isoformat()} {hour_text} 场地{court}")
                )
                self._last_round_attempted_order = True
                try:
                    result = client.confirm_order(payload)
                except (RequestRateLimited, SessionExpired):
                    raise
                except Exception as exc:
                    self._append_rush_error_log(config, court, hour_text, exc)
                    if self._is_page_closed_error(exc):
                        self.events.put(
                            ("log", "提交期间浏览器页面已关闭，结果不明确；已停止自动操作以避免重复下单，请到我的订单核对。")
                        )
                        self._stop_automatically(keep_browser_open=False)
                    elif self._is_timeout_error(exc):
                        self.events.put(
                            ("log", "接口提交超时，结果不明确；已停止自动操作以避免重复下单，请到我的订单核对。")
                        )
                        self._stop_automatically()
                    else:
                        self.events.put(
                            ("log", f"接口提交异常（{exc}），结果不明确；已停止自动操作以避免重复下单，请到我的订单核对。")
                        )
                        self._stop_automatically()
                    return None, False, True
                self._append_rush_log(config, court, hour_text, result)

                if result.kind == "success":
                    self._consecutive_server_errors = 0
                    slot = Slot(
                        venue_key=config.venue.key,
                        venue=config.venue.name,
                        date=config.target_date,
                        court=f"场地{court}",
                        hour=hour_text,
                    )
                    field_id = str(field.get("fieldId") or "").strip() or None
                    verified_ok = self._handle_api_order_success(
                        client,
                        page,
                        config,
                        slot,
                        result,
                        field_id=field_id,
                    )
                    if verified_ok:
                        return slot, False, False
                    return None, False, True

                if result.kind == "unknown":
                    self._consecutive_server_errors = 0
                    detail = f"（{result.msg}）" if result.msg else ""
                    self.events.put(
                        (
                            "log",
                            f"场地{court} {hour_text} 接口返回缺少有效结果码{detail}，结果不明确；"
                            "已停止自动操作以避免重复下单，请到我的订单核对。",
                        )
                    )
                    self._stop_automatically()
                    return None, False, True

                if result.kind == "captcha":
                    self._consecutive_server_errors = 0
                    self._fallback_reason = "captcha"
                    return None, True, False

                if result.kind == "profile":
                    self._consecutive_server_errors = 0
                    self.events.put(("log", f"学校提示需完善个人信息（10001）：{result.msg}，抢场停止。"))
                    self._stop_automatically()
                    return None, False, True

                if result.kind == "rate":
                    self._consecutive_server_errors = 0
                    if any(keyword in result.msg for keyword in _DAILY_KEYWORDS):
                        raise RequestRateLimited(f"学校系统提示：{result.msg}")
                    self.events.put(("log", f"提交触发频控（{result.msg}），等待 1 秒后继续。"))
                    if self.stop_event.wait(_FREQUENT_WAIT_SECONDS):
                        return None, False, True
                    return None, False, False

                if is_server_error(result.raw):
                    self._consecutive_server_errors += 1
                else:
                    self._consecutive_server_errors = 0

                self.events.put(
                    ("log", f"场地{court} {hour_text} 下单未成功（code={result.code}）：{result.msg}，尝试下一个。")
                )
                if self._consecutive_server_errors >= _CONSECUTIVE_SERVER_ERROR_LIMIT:
                    self._fallback_reason = "server_error"
                    return None, True, False

        return None, False, False

    def _is_timeout_error(self, exc: Exception) -> bool:
        if isinstance(exc, TimeoutError):
            return True
        message = str(exc).lower()
        return any(token in message for token in ("timeout", "timed out", "abort", "超时"))

    def _log_empty_grid_wait(self, message: str) -> None:
        now = time.monotonic()
        if self._last_api_empty_log_at == 0.0 or now - self._last_api_empty_log_at >= 5.0:
            self._last_api_empty_log_at = now
            self.events.put(("log", message))

    def _handle_api_order_success(
        self,
        client: SportsApiClient,
        page,
        config: RushConfig,
        slot: Slot,
        result: OrderResult,
        *,
        field_id: str | None = None,
    ) -> bool:
        order_id = normalize_order_id(result.data)
        if not order_id:
            self.events.put(
                ("log", "接口返回成功但缺少有效订单号，结果待核实；已停止自动操作以避免重复下单，请到我的订单核对。")
            )
            self._stop_automatically()
            return False

        start_hour = int(slot.hour.split(":", 1)[0])
        schedule_time = f"{start_hour:02d}:00-{start_hour + 1:02d}:00"
        self.events.put(("log", f"接口已返回订单号 {order_id}，正在核实订单…"))

        evaluation: dict[str, Any] = {
            "status": "unverified",
            "verified": False,
            "orderState": "",
            "reason": "未获取到订单详情",
        }
        for attempt in range(1, _VERIFY_MAX_ATTEMPTS + 1):
            try:
                detail_resp = client.order_detail(order_id)
                evaluation = evaluate_order_detail(
                    detail_resp,
                    venue_id=self._venue_id,
                    target_date=config.target_date,
                    schedule_time=schedule_time,
                    field_name=slot.court,
                    field_id=field_id,
                )
            except Exception as exc:
                evaluation = {
                    "status": "unverified",
                    "verified": False,
                    "orderState": "",
                    "reason": str(exc),
                }
            if evaluation["status"] != "unverified":
                break
            if attempt < _VERIFY_MAX_ATTEMPTS:
                self._wait_interruptibly(_VERIFY_RETRY_DELAY_SECONDS)
                if self.stop_event.is_set():
                    break

        try:
            page.evaluate(
                "(id) => sessionStorage.setItem('newOrderDetailsId', id)",
                order_id,
            )
            page.goto(
                f"{BOOKING_RULES['schoolOrigin']}{_ORDER_DETAIL_ROUTE}",
                wait_until="domcontentloaded",
                timeout=12000,
            )
            page.bring_to_front()
        except Exception:
            pass

        status = evaluation["status"]
        order_state = evaluation.get("orderState") or "未知"
        reason = evaluation.get("reason") or ""

        if status == "confirmed":
            self.events.put(
                (
                    "log",
                    f"已核实抢场成功（已确认，订单号 {order_id}，状态 {order_state}）："
                    f"{slot.venue} {slot.date.isoformat()} {slot.hour} {slot.court}。",
                )
            )
            return True

        if status == "unpaid":
            self.events.put(
                (
                    "log",
                    f"已核实抢场成功（待付款，订单号 {order_id}，状态 {order_state}）："
                    f"{slot.venue} {slot.date.isoformat()} {slot.hour} {slot.court}，请尽快完成付款。",
                )
            )
            return True

        if status == "cancelled":
            self.events.put(
                (
                    "log",
                    f"预约未成功，订单已取消或支付超时（订单号 {order_id}，状态 {order_state}），"
                    "已停止自动操作，请到我的订单核对。",
                )
            )
            self._stop_automatically()
            return False

        if status == "mismatch":
            self.events.put(
                (
                    "log",
                    f"订单号 {order_id} 与目标场次不符（{reason}），结果待核实；"
                    "已停止自动操作以避免重复下单，请到我的订单核对。",
                )
            )
            self._stop_automatically()
            return False

        if status == "unknown_state":
            self.events.put(
                (
                    "log",
                    f"订单号 {order_id} 状态异常（{reason}），结果待核实；"
                    "已停止自动操作以避免重复下单，请到我的订单核对。",
                )
            )
            self._stop_automatically()
            return False

        self.events.put(
            (
                "log",
                f"接口返回成功、订单号 {order_id}，但订单复核失败（{reason}），结果待核实；"
                "已停止自动操作以避免重复下单，请到我的订单核对。",
            )
        )
        self._stop_automatically()
        return False

    def _append_rush_error_log(
        self,
        config: RushConfig,
        court: int,
        hour_text: str,
        exc: Exception,
    ) -> None:
        timestamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        line = (
            f"[{timestamp}] {config.venue.key} {config.target_date.isoformat()} "
            f"{hour_text} court={court} error={type(exc).__name__} "
            f"msg={json.dumps(str(exc), ensure_ascii=False)}\n"
        )
        try:
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            pass

    def _append_rush_log(
        self,
        config: RushConfig,
        court: int,
        hour_text: str,
        result: OrderResult,
    ) -> None:
        timestamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        line = (
            f"[{timestamp}] {config.venue.key} {config.target_date.isoformat()} "
            f"{hour_text} court={court} code={result.code} kind={result.kind} "
            f"msg={json.dumps(result.msg, ensure_ascii=False)}\n"
        )
        try:
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            pass
