"""Read-only API probe command using the shared extension/api.js (never submits ConfirmOrder)."""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

from sjtu_tennis_toolkit.runtime import (
    USER_DATA_DIR,
    load_booking_rules,
    resolve_extension_dir,
    venue_url,
)


def _sanitize_user(user_data: Any) -> dict[str, Any]:
    if not isinstance(user_data, dict):
        return {"present": bool(user_data)}
    return {
        "present": True,
        "keys": sorted(user_data.keys()),
        "userType": user_data.get("userType"),
    }


def _ensure_api_loaded(page: Any, ext_dir: Path) -> None:
    loaded = page.evaluate("() => Boolean(globalThis.SJTU_API && globalThis.SJTU_BOOKING_RULES)")
    if loaded:
        return
    page.add_script_tag(content=(ext_dir / "booking-rules.js").read_text(encoding="utf-8"))
    page.add_script_tag(content=(ext_dir / "api.js").read_text(encoding="utf-8"))


def run_api_probe(venue_key: str = "east", wait_login_seconds: int = 180) -> int:
    """Open the persistent browser profile, query read-only APIs via SJTU_API, and dump summary."""
    from playwright.sync_api import sync_playwright

    ext_dir = resolve_extension_dir()
    rules = load_booking_rules(ext_dir)
    venues = rules.get("venues") or {}
    if venue_key not in venues:
        raise ValueError(f"未知场馆：{venue_key}")

    url_id = str(venues[venue_key]["id"])
    venue_name = str(venues[venue_key]["name"])
    target_url = venue_url(rules, venue_key)

    print(f"[api-probe] 启动只读探测：{venue_name} ({venue_key})", flush=True)
    print("[api-probe] 本命令不会提交任何预约或 ConfirmOrder 请求。", flush=True)

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            USER_DATA_DIR,
            headless=False,
            viewport={"width": 1400, "height": 950},
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=20000)

            deadline = time.monotonic() + wait_login_seconds
            prompted = False
            clicked_campus_login = False
            user_data: Any = None

            while time.monotonic() < deadline:
                current_url = (page.url or "").lower()
                if "sports.sjtu.edu.cn" in current_url and "/login" not in current_url:
                    try:
                        _ensure_api_loaded(page, ext_dir)
                        check = page.evaluate(
                            """async () => {
                              const ep = globalThis.SJTU_BOOKING_RULES.api.endpoints.currentUser;
                              const resp = await fetch(ep, {
                                credentials: "include",
                                headers: { "X-Device-Id": globalThis.SJTU_API.getOrCreateDeviceId() },
                              });
                              const text = await resp.text();
                              try {
                                return JSON.parse(text);
                              } catch {
                                return null;
                              }
                            }"""
                        )
                        if isinstance(check, dict) and check.get("data"):
                            user_data = check.get("data")
                            break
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

            print("[api-probe] 已检测到登录会话。")
            _ensure_api_loaded(page, ext_dir)

            today = dt.date.today()
            tomorrow = today + dt.timedelta(days=1)

            probe_data = page.evaluate(
                """async ({ urlId, todayStr, preferredDateStr }) => {
                  const API = globalThis.SJTU_API;
                  const RULES = globalThis.SJTU_BOOKING_RULES;
                  const warm = await API.warmup(urlId);
                  if (warm.kind !== "ready") {
                    return { ok: false, kind: warm.kind, message: warm.message || "warmup 未就绪" };
                  }

                  const dateResp = await fetch(RULES.api.endpoints.dateList, {
                    method: "POST",
                    credentials: "include",
                    headers: {
                      "Content-Type": "application/json;charset=utf-8",
                      "X-Device-Id": API.getOrCreateDeviceId(),
                    },
                    body: JSON.stringify({ id: urlId, feildType: warm.motionType.id, date: todayStr }),
                  });
                  const dateJson = await dateResp.json();
                  const entries = Array.isArray(dateJson?.data) ? dateJson.data : [];
                  const dateListItems = entries
                    .filter(item => item && typeof item === "object")
                    .map(item => {
                      const redacted = {};
                      for (const [k, v] of Object.entries(item)) {
                        redacted[k] = k === "dateId" ? "<redacted>" : v;
                      }
                      return redacted;
                    });
                  const chosen = entries.find(e => e && typeof e === "object" && e.date === preferredDateStr) || entries[0];
                  if (!chosen || typeof chosen !== "object") {
                    return { ok: false, kind: "empty_dates", raw: dateJson };
                  }

                  const probedDate = String(chosen.date);
                  const dateId = String(chosen.dateId);
                  const gridRes = await API.queryCandidates(
                    warm.motionType.id,
                    probedDate,
                    warm.venueId,
                    dateId,
                    [],
                    [],
                  );
                  if (gridRes.kind !== "ready") {
                    return { ok: false, kind: gridRes.kind, message: gridRes.message || "queryCandidates 失败" };
                  }

                  const fields = gridRes.fields || [];
                  let firstFieldKeys = [];
                  let firstPriceKeys = [];
                  const availableSlots = [];
                  const fieldSummaries = [];
                  let samplePayload = null;
                  let sampleHeaderLengths = null;

                  for (const field of fields) {
                    if (!field || typeof field !== "object") continue;
                    if (!firstFieldKeys.length) firstFieldKeys = Object.keys(field).sort();
                    const priceList = Array.isArray(field.priceList) ? field.priceList : [];
                    if (!firstPriceKeys.length && priceList[0] && typeof priceList[0] === "object") {
                      firstPriceKeys = Object.keys(priceList[0]).sort();
                    }
                    const openHours = [];
                    for (let hour = RULES.openHour; hour < RULES.closeHour; hour++) {
                      if (API.slotAvailable(field, hour)) {
                        const hh = `${String(hour).padStart(2, "0")}:00`;
                        openHours.push(hh);
                        availableSlots.push({ fieldName: field.fieldName, hour: hh });
                        if (!samplePayload) {
                          const spaces = API.buildSpaces(field, hour);
                          samplePayload = API.buildOrderPayload(warm.venueId, warm.motionType, probedDate, spaces);
                          const key = API.generateSessionKey();
                          const tim = String(Date.now());
                          const plainBytes = new TextEncoder().encode(JSON.stringify(samplePayload));
                          sampleHeaderLengths = {
                            sid_b64_len: API.rsaEncryptB64(key).length,
                            tim_b64_len: API.rsaEncryptB64(tim).length,
                            plaintext_len: plainBytes.length,
                          };
                        }
                      }
                    }
                    fieldSummaries.push({ fieldName: field.fieldName, openHours });
                  }

                  return {
                    ok: true,
                    venueId: warm.venueId,
                    motionType: warm.motionType,
                    clockOffsetSeconds: warm.clockOffsetSeconds,
                    dateIdLen: dateId.length,
                    dateListCount: entries.length,
                    dateListItems,
                    probedDate,
                    fieldCount: fields.length,
                    fieldKeys: firstFieldKeys,
                    priceListItemKeys: firstPriceKeys,
                    fieldSummaries,
                    availableSlots,
                    samplePayload,
                    sampleHeaderLengths,
                  };
                }""",
                {
                    "urlId": url_id,
                    "todayStr": today.isoformat(),
                    "preferredDateStr": tomorrow.isoformat(),
                },
            )

            if not probe_data.get("ok"):
                kind = probe_data.get("kind")
                msg = probe_data.get("message") or probe_data.get("raw") or kind
                if kind == "daily_limit":
                    print(f"[api-probe] 触发学校限流：{msg}")
                    return 3
                print(f"[api-probe] 探测未成功：{msg}")
                return 1

            motion_type = probe_data["motionType"]
            print(
                f"[api-probe] venueId={probe_data['venueId']}, motionType={motion_type.get('name')} "
                f"(id={motion_type.get('id')}, tension={motion_type.get('tension')})"
            )
            print("[api-probe] date_list 全部条目（dateId 已脱敏）：", flush=True)
            print(json.dumps(probe_data["dateListItems"], ensure_ascii=False, indent=2), flush=True)
            print(
                f"[api-probe] 查询日期={probe_data['probedDate']} (dateId 已获取，长度={probe_data['dateIdLen']})"
            )

            for item in probe_data["fieldSummaries"]:
                summary = ", ".join(item["openHours"]) if item["openHours"] else "无空位"
                print(f"  - {item['fieldName']}: {summary}")

            sample_payload = probe_data["samplePayload"]
            sample_header_lengths = probe_data["sampleHeaderLengths"]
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
                "venue_name": venue_name,
                "user": _sanitize_user(user_data),
                "clock_offset_seconds": probe_data["clockOffsetSeconds"],
                "venue_id": probe_data["venueId"],
                "motion_type": {
                    "id": motion_type.get("id"),
                    "name": motion_type.get("name"),
                    "tension": motion_type.get("tension"),
                },
                "date_list_count": probe_data["dateListCount"],
                "date_list_items": probe_data["dateListItems"],
                "probed_date": probe_data["probedDate"],
                "date_id": "<redacted>",
                "field_count": probe_data["fieldCount"],
                "field_keys": probe_data["fieldKeys"],
                "price_list_item_keys": probe_data["priceListItemKeys"],
                "available_count": len(probe_data["availableSlots"]),
                "available_slots": probe_data["availableSlots"],
                "sample_order_payload": sample_payload,
                "sample_header_lengths": sample_header_lengths,
            }
            out_path.write_text(
                json.dumps(sanitized, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"[api-probe] 脱敏结果已保存至：{out_path}")
            return 0
        finally:
            context.close()
