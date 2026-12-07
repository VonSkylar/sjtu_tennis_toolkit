"""Local HTTP + Chromium App host reusing extension/sidepanel.* UI."""

from __future__ import annotations

import datetime as dt
import glob
import json
import mimetypes
import os
import queue
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from sjtu_tennis_toolkit.alarm import Alarm
from sjtu_tennis_toolkit.browser.api_rusher import ApiRushBooker
from sjtu_tennis_toolkit.browser.monitor import VenueMonitor
from sjtu_tennis_toolkit.browser.rusher import RushBooker
from sjtu_tennis_toolkit.config import (
    RUSH_SUBMIT_MODE_API,
    china_epoch_ms,
    china_now,
    default_date_range_text,
    is_rush_start_allowed,
    load_rate_limit_cooldown,
    parse_config,
    parse_rush_config,
    rush_deadline_datetime,
    rush_release_datetime,
)
from sjtu_tennis_toolkit.models import MonitorConfig, RushConfig, Slot, VENUES_BY_KEY
from sjtu_tennis_toolkit.monitor_state import (
    MonitorUiState,
    load_monitor_ui_state,
    normalize_monitor_ui_state,
    save_monitor_ui_state,
)
from sjtu_tennis_toolkit.rush_state import (
    RushUiState,
    load_rush_ui_state,
    normalize_rush_ui_state,
    save_rush_ui_state,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
EXTENSION_DIR = ROOT_DIR / "extension"
PACKAGED_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _resolve_extension_dir() -> Path:
    if (EXTENSION_DIR / "sidepanel.html").is_file():
        return EXTENSION_DIR
    if (PACKAGED_ASSETS_DIR / "sidepanel.html").is_file():
        return PACKAGED_ASSETS_DIR
    return EXTENSION_DIR

ALLOWED_EXTENSION_ASSETS = frozenset(
    {
        "sidepanel.css",
        "sidepanel.js",
        "rules.js",
        "booking-rules.js",
        "route.js",
        "icons/icon16.png",
        "icons/icon48.png",
        "icons/icon128.png",
    }
)

ALARM_AUTO_STOP_SECONDS = 20.0
SSE_KEEPALIVE_SECONDS = 15.0

DESKTOP_CSS = """/* Desktop wide two-column adaptation injected over extension/sidepanel.css */
::-webkit-scrollbar {
  width: 7px;
  height: 7px;
}
::-webkit-scrollbar-thumb {
  background: #cbd7d0;
  border-radius: 999px;
}
::-webkit-scrollbar-thumb:hover {
  background: #a8bbb0;
}
::-webkit-scrollbar-track {
  background: transparent;
}

@media (min-width: 780px) {
  .brand {
    padding: 13px 26px;
  }
  main {
    max-width: 1100px;
    padding: 14px 26px 12px;
    display: grid;
    grid-template-columns: minmax(430px, 1.05fr) minmax(380px, 1fr);
    column-gap: 20px;
    row-gap: 8px;
    align-items: start;
  }
  .desktop-col-left,
  .desktop-col-right {
    min-width: 0;
    display: flex;
    flex-direction: column;
  }
  .desktop-col-left .mode-tabs {
    margin-bottom: 10px;
  }
  .desktop-col-left .card {
    padding: 14px 16px;
    margin-bottom: 10px;
  }
  .desktop-col-left .section-title {
    margin-bottom: 10px;
  }
  .desktop-col-left .field {
    margin-top: 8px;
  }
  .desktop-col-left .field select,
  .desktop-col-left .field input {
    min-height: 34px;
    padding: 6px 10px;
  }
  .desktop-col-left .time-title {
    margin: 11px 0 4px;
  }
  .desktop-col-left .time-row {
    margin-top: 5px;
  }
  .desktop-col-left .time-row select {
    min-height: 32px;
    padding: 5px 8px;
  }
  .desktop-col-left .time-actions button {
    height: 30px;
  }
  .desktop-col-left .add-time {
    margin-top: 8px;
    padding: 6px;
  }
  .desktop-col-left .auto-box {
    margin-top: 12px;
    padding: 10px 12px;
  }
  .desktop-col-right .status-card {
    margin-bottom: 12px;
  }
  .desktop-col-left #monitor-form textarea[name="dateText"] {
    min-height: 38px;
    height: 40px;
  }
  .desktop-col-left .utility {
    margin: 8px 0 0;
  }
  .desktop-col-right .log-card {
    margin-bottom: 0;
  }
  .desktop-col-right .log-card .logs {
    min-height: 240px;
    max-height: 390px;
  }
  main > footer {
    grid-column: 1 / -1;
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    align-items: center;
    gap: 6px 18px;
    padding: 2px 0 0;
  }
  main > footer p {
    margin: 0;
  }
}

@media (max-width: 779px) {
  main {
    display: block;
    max-width: 640px;
  }
  .desktop-col-left,
  .desktop-col-right {
    display: block;
  }
}
"""

DESKTOP_BRIDGE_JS = """(() => {
  const metaToken = document.querySelector('meta[name="desktop-token"]');
  const TOKEN = metaToken ? metaToken.getAttribute("content") || "" : "";
  if (metaToken) metaToken.remove();

  const STORAGE_PREFIX = "sjtu_tennis_desktop:";
  const listeners = new Set();
  let dirtyMode = null;
  let useDefaultMonitorDates = true;

  async function postMessage(msg) {
    const resp = await fetch("/api/message", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Desktop-Token": TOKEN,
      },
      body: JSON.stringify(msg || {}),
    });
    const text = await resp.text();
    let payload = null;
    try {
      payload = JSON.parse(text);
    } catch {
      throw new Error("桌面后台返回格式无效");
    }
    if (!resp.ok && (!payload || payload.ok !== false)) {
      throw new Error("桌面后台请求失败 (" + resp.status + ")");
    }
    if (payload?.ok) {
      if (msg?.type === "GET_STATE" || msg?.type === "RESET") {
        if (typeof payload.data?.settings?.monitor?.useDefaultDates === "boolean") {
          useDefaultMonitorDates = payload.data.settings.monitor.useDefaultDates;
        }
      }
      if (
        (msg?.type === "SAVE_SETTINGS" || msg?.type === "START" || msg?.type === "RESET") &&
        (!msg?.mode || dirtyMode === msg.mode)
      ) {
        dirtyMode = null;
      }
    }
    return payload;
  }

  const sse = new EventSource("/api/events?token=" + encodeURIComponent(TOKEN));
  sse.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      for (const fn of listeners) {
        try {
          fn(msg, {}, () => {});
        } catch (err) {
          console.error(err);
        }
      }
    } catch (err) {
      console.error(err);
    }
  };

  function readStorage(keys) {
    if (keys == null) {
      const out = {};
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (k && k.startsWith(STORAGE_PREFIX)) {
          try {
            out[k.slice(STORAGE_PREFIX.length)] = JSON.parse(localStorage.getItem(k));
          } catch {}
        }
      }
      return out;
    }
    const list = Array.isArray(keys) ? keys : typeof keys === "string" ? [keys] : Object.keys(keys);
    const out = {};
    for (const k of list) {
      const raw = localStorage.getItem(STORAGE_PREFIX + k);
      if (raw !== null) {
        try {
          out[k] = JSON.parse(raw);
        } catch {}
      } else if (keys && typeof keys === "object" && !Array.isArray(keys) && Object.hasOwn(keys, k)) {
        out[k] = keys[k];
      }
    }
    return out;
  }

  globalThis.chrome = {
    runtime: {
      sendMessage(message) {
        return postMessage(message);
      },
      onMessage: {
        addListener(fn) {
          if (typeof fn === "function") listeners.add(fn);
        },
        removeListener(fn) {
          listeners.delete(fn);
        },
      },
    },
    storage: {
      local: {
        async get(keys) {
          return readStorage(keys);
        },
        async set(items) {
          if (items && typeof items === "object") {
            for (const [k, v] of Object.entries(items)) {
              localStorage.setItem(STORAGE_PREFIX + k, JSON.stringify(v));
            }
          }
        },
      },
    },
  };

  function readCurrentConfig(mode) {
    if (mode === "monitor") {
      const form = document.getElementById("monitor-form");
      if (!form) return null;
      const el = (name) => form.elements.namedItem(name);
      return {
        venues: [...form.querySelectorAll('[name="venue"]:checked')].map((node) => node.value),
        scope: el("scope")?.value || "all",
        dateText: el("dateText")?.value || "",
        useDefaultDates: useDefaultMonitorDates,
        start: Number(el("start")?.value),
        end: Number(el("end")?.value),
        interval: Number(el("interval")?.value),
        autoOrder: Boolean(el("autoOrder")?.checked),
      };
    }
    const form = document.getElementById("rush-form");
    if (!form) return null;
    const el = (name) => form.elements.namedItem(name);
    const release = el("releaseTime")?.value || "";
    return {
      venue: el("venue")?.value || "",
      scope: el("scope")?.value || "all",
      court: Number(el("court")?.value),
      submitMode: el("submitMode")?.value || "api",
      releaseTime: release.length === 5 ? release + ":00" : release,
      times: [...document.querySelectorAll("#time-rows select")].map((node) => node.value),
    };
  }

  function flushPendingSave() {
    if (!dirtyMode || !TOKEN) return;
    const modeToSave = dirtyMode;
    dirtyMode = null;
    const config = readCurrentConfig(modeToSave);
    if (!config) return;
    try {
      fetch("/api/message", {
        method: "POST",
        keepalive: true,
        headers: {
          "Content-Type": "application/json",
          "X-Desktop-Token": TOKEN,
        },
        body: JSON.stringify({
          type: "SAVE_SETTINGS",
          mode: modeToSave,
          config,
        }),
      }).catch(() => {});
    } catch {}
  }

  function polishDesktopText() {
    const detail = document.getElementById("status-detail");
    if (detail) {
      if (detail.textContent === "关闭侧边栏不会停止任务") {
        detail.textContent = "本地桌面版 · 关闭窗口将停止任务";
      } else if (detail.textContent.includes("侧边栏可关闭")) {
        detail.textContent = detail.textContent.replace("侧边栏可关闭", "请保持窗口打开");
      }
    }
    const footer = document.querySelector("footer");
    if (footer) {
      for (const p of footer.querySelectorAll("p")) {
        if (p.textContent.includes("预约页保持打开")) {
          p.textContent = "运行期间将自动弹出浏览器窗口 · 请保持设备联网与唤醒";
        }
      }
    }
  }

  function layoutDesktopColumns() {
    const main = document.querySelector("main");
    if (!main || main.querySelector(".desktop-col-left")) return;
    const left = document.createElement("div");
    left.className = "desktop-col-left";
    const right = document.createElement("div");
    right.className = "desktop-col-right";

    const leftSelectors = [".mode-tabs", "#error", "#monitor-form", "#rush-form", ".actions", ".utility"];
    const rightSelectors = [".status-card", "#alarm-banner", ".results", ".log-card"];

    for (const sel of leftSelectors) {
      const el = main.querySelector(sel);
      if (el) left.appendChild(el);
    }
    for (const sel of rightSelectors) {
      const el = main.querySelector(sel);
      if (el) right.appendChild(el);
    }

    const footer = main.querySelector("footer");
    if (footer) {
      main.insertBefore(left, footer);
      main.insertBefore(right, footer);
    } else {
      main.appendChild(left);
      main.appendChild(right);
    }
  }

  window.addEventListener("DOMContentLoaded", () => {
    layoutDesktopColumns();
    polishDesktopText();
    const observer = new MutationObserver(polishDesktopText);
    const detail = document.getElementById("status-detail");
    if (detail) {
      observer.observe(detail, { childList: true, characterData: true, subtree: true });
    }

    const monitorForm = document.getElementById("monitor-form");
    if (monitorForm) {
      const markMonitorDirty = (event) => {
        if (event?.target?.name === "dateText") {
          useDefaultMonitorDates = false;
        }
        dirtyMode = "monitor";
      };
      monitorForm.addEventListener("input", markMonitorDirty);
      monitorForm.addEventListener("change", markMonitorDirty);
    }

    const rushForm = document.getElementById("rush-form");
    if (rushForm) {
      const markRushDirty = () => {
        dirtyMode = "rush";
      };
      rushForm.addEventListener("input", markRushDirty);
      rushForm.addEventListener("change", markRushDirty);
      rushForm.addEventListener("click", (event) => {
        if (event.target?.closest?.(".move-time, .remove-time, #add-time")) {
          dirtyMode = "rush";
        }
      });
    }

    window.addEventListener("pagehide", flushPendingSave);
    window.addEventListener("beforeunload", flushPendingSave);
  });
})();
"""


def _now_ms() -> int:
    return china_epoch_ms(china_now())


class _TaskEventSink:
    """Binds worker queue messages to the originating task_id."""

    def __init__(self, task_id: str, target: queue.Queue) -> None:
        self.task_id = task_id
        self.target = target

    def put(self, item: tuple[str, Any]) -> None:
        kind, payload = item
        self.target.put((self.task_id, kind, payload))


def _format_monitor_settings(state: MonitorUiState) -> dict[str, Any]:
    return {
        "venues": list(state.venue_keys),
        "scope": state.huxiaoming_court_scope,
        "dateText": state.date_text,
        "useDefaultDates": state.use_default_dates,
        "start": int(state.start_time_text.split(":")[0]),
        "end": int(state.end_time_text.split(":")[0]),
        "interval": int(state.interval_seconds),
        "autoOrder": bool(state.auto_order_enabled),
    }


def _format_rush_settings(state: RushUiState) -> dict[str, Any]:
    return {
        "venue": state.venue_key,
        "scope": state.huxiaoming_court_scope,
        "court": int(state.court),
        "submitMode": state.submit_mode,
        "releaseTime": state.release_time_text,
        "times": list(state.time_range_texts),
    }


def _slot_to_ui_dict(slot: Slot) -> dict[str, str]:
    hour_start = slot.hour.split("-")[0].strip()
    return {
        "venue": slot.venue_key,
        "date": slot.date.isoformat(),
        "court": slot.court,
        "hour": hour_start,
    }


class DesktopController:
    """Backend controller adapting sidepanel.js messages to Python monitor/rusher."""

    def __init__(self, *, alarm: Alarm | None = None) -> None:
        self._lock = threading.RLock()
        self._stop_pump = threading.Event()
        self.events: queue.Queue = queue.Queue()
        self._subscribers: set[queue.Queue] = set()

        self.monitor_state: MonitorUiState = load_monitor_ui_state()
        self.rush_state: RushUiState = load_rush_ui_state()
        self.task: dict[str, Any] | None = None
        self.last_rush: dict[str, Any] | None = None

        self.alarm = alarm if alarm is not None else Alarm()
        self._alarm_timer: threading.Timer | None = None

        self.monitor: VenueMonitor | None = None
        self.booker: RushBooker | None = None
        self.worker_thread: threading.Thread | None = None

        self._pump_thread = threading.Thread(target=self._run_event_pump, daemon=True)
        self._pump_thread.start()

    # ------------------------------------------------------------------
    # SSE pub-sub
    # ------------------------------------------------------------------
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def broadcast(self) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            q.put({"type": "STATE_CHANGED"})

    # ------------------------------------------------------------------
    # Snapshot & logging
    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = china_now()
            if self.monitor_state.use_default_dates:
                refreshed = default_date_range_text(now)
                if refreshed != self.monitor_state.date_text:
                    self.monitor_state = normalize_monitor_ui_state(
                        self.monitor_state.venue_keys,
                        self.monitor_state.huxiaoming_court_scope,
                        refreshed,
                        True,
                        self.monitor_state.start_time_text,
                        self.monitor_state.end_time_text,
                        self.monitor_state.interval_seconds,
                        self.monitor_state.auto_order_enabled,
                        now=now,
                    )
            cooldown_dt = load_rate_limit_cooldown()
            cooldown_ms = china_epoch_ms(cooldown_dt) if cooldown_dt else 0
            return {
                "settings": {
                    "monitor": _format_monitor_settings(self.monitor_state),
                    "rush": _format_rush_settings(self.rush_state),
                },
                "task": json.loads(json.dumps(self.task)) if self.task else None,
                "lastRush": json.loads(json.dumps(self.last_rush)) if self.last_rush else None,
                "cooldown": cooldown_ms,
                "now": china_epoch_ms(now),
            }

    def _append_task_log(self, text: str) -> None:
        if not self.task:
            return
        now = china_now()
        logs = self.task["logs"]
        now_ms = china_epoch_ms(now)
        if logs and logs[-1]["text"] == text and (now_ms - logs[-1]["at"]) < 3000:
            return
        logs.append(
            {
                "at": now_ms,
                "time": now.strftime("%H:%M:%S"),
                "text": text,
            }
        )
        if len(logs) > 180:
            del logs[:-180]
        if self.task["mode"] == "rush":
            self._archive_rush_task()

    def _archive_rush_task(self) -> None:
        if not self.task or self.task["mode"] != "rush":
            return
        cfg = self.task.get("config") or {}
        venue_key = cfg.get("venue", "")
        self.last_rush = {
            "id": self.task["id"],
            "mode": "rush",
            "date": china_now().strftime("%Y-%m-%d"),
            "targetDate": cfg.get("targetDate", ""),
            "venue": venue_key,
            "venueName": VENUES_BY_KEY[venue_key].name if venue_key in VENUES_BY_KEY else "",
            "status": self.task["status"],
            "message": self.task["message"],
            "logs": list(self.task["logs"]),
        }

    # ------------------------------------------------------------------
    # Message handler (mirrors extension/controller.js actions)
    # ------------------------------------------------------------------
    def handle_message(self, message: dict[str, Any]) -> dict[str, Any]:
        msg_type = message.get("type")
        try:
            if msg_type == "GET_STATE":
                return {"ok": True, "data": self.snapshot()}
            if msg_type == "SAVE_SETTINGS":
                self._save_settings(message.get("mode"), message.get("config"))
                return {"ok": True, "data": self.snapshot()}
            if msg_type == "START":
                self._start_task(message.get("mode"), message.get("config"))
                return {"ok": True, "data": self.snapshot()}
            if msg_type == "STOP":
                self._stop_task()
                return {"ok": True, "data": self.snapshot()}
            if msg_type == "STOP_ALARM":
                self.stop_alarm()
                return {"ok": True, "data": self.snapshot()}
            if msg_type == "RESET":
                self._reset_settings(message.get("mode"))
                return {"ok": True, "data": self.snapshot()}
            if msg_type == "OPEN_VENUE":
                venue_key = str(message.get("venue") or "huxiaoming")
                venue = VENUES_BY_KEY.get(venue_key) or VENUES_BY_KEY["huxiaoming"]
                webbrowser.open(venue.url)
                return {"ok": True, "data": self.snapshot()}
            if msg_type == "RESUME":
                with self._lock:
                    if self.monitor is not None and self.task and self.task["active"]:
                        self.monitor.wake()
                return {"ok": True, "data": self.snapshot()}
            return {"ok": False, "error": f"未知操作：{msg_type}"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _validate_monitor_raw(self, raw: Any) -> tuple[MonitorConfig, MonitorUiState]:
        if not isinstance(raw, dict):
            raise ValueError("监控配置格式不正确")
        venues = tuple(str(v) for v in (raw.get("venues") or ()))
        use_default = bool(raw.get("useDefaultDates", False))
        date_text = default_date_range_text() if use_default else str(raw.get("dateText") or "")
        start_val = raw.get("start")
        end_val = raw.get("end")
        start_text = f"{int(start_val):02d}:00" if isinstance(start_val, int) or str(start_val).isdigit() else str(start_val or "")
        end_text = f"{int(end_val):02d}:00" if isinstance(end_val, int) or str(end_val).isdigit() else str(end_val or "")
        interval_val = str(raw.get("interval") if raw.get("interval") is not None else "")
        scope_raw = str(raw.get("scope") or "all")
        auto_order = bool(raw.get("autoOrder", True))

        config = parse_config(
            date_text,
            start_text,
            end_text,
            venues,
            interval_val,
            auto_order,
            scope_raw,
        )
        ui_state = save_monitor_ui_state(
            tuple(v.key for v in config.venues),
            config.huxiaoming_court_scope,
            date_text,
            use_default,
            f"{config.start_hour:02d}:00",
            f"{config.end_hour:02d}:00",
            config.check_interval_seconds,
            config.auto_order_enabled,
        )
        return config, ui_state

    def _validate_rush_raw(
        self,
        raw: Any,
        *,
        now: dt.datetime | None = None,
    ) -> tuple[RushConfig, RushUiState]:
        if not isinstance(raw, dict):
            raise ValueError("抢场配置格式不正确")
        times = tuple(str(t) for t in (raw.get("times") or ()))
        if not times:
            raise ValueError("请至少设置一个抢场时段")
        venue_key = str(raw.get("venue") or "")
        scope_raw = str(raw.get("scope") or "all")
        court_raw = str(raw.get("court") if raw.get("court") is not None else "")
        release_raw = str(raw.get("releaseTime") or "")
        submit_raw = str(raw.get("submitMode") or RUSH_SUBMIT_MODE_API)

        config = parse_rush_config(
            times[0],
            venue_key,
            court_raw,
            now=now or china_now(),
            release_time_text=release_raw,
            huxiaoming_court_scope=scope_raw,
            time_range_texts=times,
            submit_mode=submit_raw,
        )
        normalized_times = tuple(f"{s.start_hour:02d}:00-{s.end_hour:02d}:00" for s in config.time_slots)
        ui_state = save_rush_ui_state(
            config.venue.key,
            config.huxiaoming_court_scope,
            config.preferred_court,
            config.release_time.strftime("%H:%M:%S"),
            normalized_times,
            submit_mode=config.submit_mode,
        )
        return config, ui_state

    def _save_settings(self, mode: Any, raw: Any) -> None:
        with self._lock:
            if self.task and self.task["active"] and self.task["mode"] == mode and mode == "rush":
                raise ValueError("抢场运行中不能修改配置，请先停止")
            if mode == "monitor":
                _, ui_state = self._validate_monitor_raw(raw)
                self.monitor_state = ui_state
                if self.task and self.task["active"] and self.task["mode"] == "monitor" and self.monitor:
                    self.stop_alarm()
                    self._append_task_log("监控条件已更新，立即重新检查")
                    self.monitor.wake()
            elif mode == "rush":
                _, ui_state = self._validate_rush_raw(raw)
                self.rush_state = ui_state
            else:
                raise ValueError("模式无效")
        self.broadcast()

    def _reset_settings(self, mode: Any) -> None:
        with self._lock:
            if mode == "rush":
                if self.task and self.task["active"] and self.task["mode"] == "rush":
                    raise ValueError("抢场运行中不能恢复默认，请先停止")
                default_rush = normalize_rush_ui_state()
                self.rush_state = save_rush_ui_state(
                    default_rush.venue_key,
                    default_rush.huxiaoming_court_scope,
                    default_rush.court,
                    default_rush.release_time_text,
                    default_rush.time_range_texts,
                    submit_mode=default_rush.submit_mode,
                )
            elif mode == "monitor":
                default_mon = normalize_monitor_ui_state()
                self.monitor_state = save_monitor_ui_state(
                    default_mon.venue_keys,
                    default_mon.huxiaoming_court_scope,
                    default_mon.date_text,
                    default_mon.use_default_dates,
                    default_mon.start_time_text,
                    default_mon.end_time_text,
                    default_mon.interval_seconds,
                    default_mon.auto_order_enabled,
                )
                if self.task and self.task["active"] and self.task["mode"] == "monitor" and self.monitor:
                    self.stop_alarm()
                    self._append_task_log("已恢复监控默认设置，立即重新检查")
                    self.monitor.wake()
            else:
                raise ValueError("模式无效")
        self.broadcast()

    def _current_monitor_config_for_worker(self) -> MonitorConfig:
        with self._lock:
            st = self.monitor_state
            date_text = default_date_range_text() if st.use_default_dates else st.date_text
            return parse_config(
                date_text,
                st.start_time_text,
                st.end_time_text,
                st.venue_keys,
                str(st.interval_seconds),
                st.auto_order_enabled,
                st.huxiaoming_court_scope,
            )

    def _current_rush_config_for_worker(self) -> RushConfig:
        with self._lock:
            st = self.rush_state
            return parse_rush_config(
                st.time_range_texts[0],
                st.venue_key,
                str(st.court),
                release_time_text=st.release_time_text,
                huxiaoming_court_scope=st.huxiaoming_court_scope,
                time_range_texts=st.time_range_texts,
                submit_mode=st.submit_mode,
            )

    def _start_task(self, mode: Any, raw: Any) -> None:
        with self._lock:
            if (self.task and self.task["active"]) or (self.worker_thread and self.worker_thread.is_alive()):
                raise ValueError("已有任务正在运行，请先停止")
            cooldown_until = load_rate_limit_cooldown()
            if cooldown_until:
                raise ValueError(
                    f"今日请求已达上限，请在 {cooldown_until.strftime('%Y-%m-%d %H:%M')} 后再试"
                )

            self.stop_alarm()

            if mode == "monitor":
                config, ui_state = self._validate_monitor_raw(raw)
                self.monitor_state = ui_state
                task_id = str(uuid.uuid4())
                self.task = {
                    "id": task_id,
                    "mode": "monitor",
                    "config": {
                        "venues": [v.key for v in config.venues],
                        "scope": config.huxiaoming_court_scope,
                        "dateText": ui_state.date_text,
                        "start": config.start_hour,
                        "end": config.end_hour,
                        "interval": config.check_interval_seconds,
                        "autoOrder": config.auto_order_enabled,
                    },
                    "active": True,
                    "status": "preparing",
                    "message": "正在启动浏览器检查空场…",
                    "logs": [],
                    "slots": [],
                    "lastCheck": None,
                    "alarming": False,
                    "alarmUntil": None,
                }
                self._append_task_log("开始空场监控，所有日期和时间均为北京时间")
                sink = _TaskEventSink(task_id, self.events)
                self.monitor = VenueMonitor(self._current_monitor_config_for_worker, sink)
                self.booker = None
                self.worker_thread = threading.Thread(target=self.monitor.run, daemon=True)
                self.worker_thread.start()
            elif mode == "rush":
                now = china_now()
                config, ui_state = self._validate_rush_raw(raw, now=now)
                if not is_rush_start_allowed(now, config.release_time):
                    deadline = rush_deadline_datetime(now, config.release_time)
                    raise ValueError(f"今天的抢场窗口已结束（截止 {deadline.strftime('%H:%M:%S')}），请修改开始时间或明天再试")
                self.rush_state = ui_state
                release_at = rush_release_datetime(now, config.release_time)
                deadline = rush_deadline_datetime(now, config.release_time)
                task_id = str(uuid.uuid4())
                self.task = {
                    "id": task_id,
                    "mode": "rush",
                    "config": {
                        "venue": config.venue.key,
                        "scope": config.huxiaoming_court_scope,
                        "court": config.preferred_court,
                        "submitMode": config.submit_mode,
                        "releaseTime": config.release_time.strftime("%H:%M:%S"),
                        "targetDate": config.target_date.isoformat(),
                        "releaseAt": china_epoch_ms(release_at),
                        "deadline": china_epoch_ms(deadline),
                    },
                    "active": True,
                    "status": "preparing",
                    "message": "正在准备预约页面…",
                    "logs": [],
                    "slots": [],
                    "lastCheck": None,
                    "alarming": False,
                    "alarmUntil": None,
                }
                self._append_task_log("开始定时抢场，所有日期和时间均为北京时间")
                booker_cls = ApiRushBooker if config.submit_mode == RUSH_SUBMIT_MODE_API else RushBooker
                sink = _TaskEventSink(task_id, self.events)
                self.booker = booker_cls(self._current_rush_config_for_worker, sink)
                self.monitor = None
                self.worker_thread = threading.Thread(target=self.booker.run, daemon=True)
                self.worker_thread.start()
            else:
                raise ValueError("模式无效")
        self.broadcast()

    def _stop_task(self) -> None:
        with self._lock:
            if self.monitor:
                self.monitor.stop()
            if self.booker:
                self.booker.stop()
            if self.task and self.task["active"]:
                self.task["message"] = "正在停止任务…"
                self._append_task_log("正在停止任务…")
        self.stop_alarm()
        self.broadcast()

    def stop_alarm(self) -> None:
        with self._lock:
            if self._alarm_timer is not None:
                self._alarm_timer.cancel()
                self._alarm_timer = None
            self.alarm.stop()
            if self.task:
                self.task["alarming"] = False
                self.task["alarmUntil"] = None
        self.broadcast()

    def _start_alarm_with_auto_stop(self) -> None:
        now_ms = _now_ms()
        if (
            self.task
            and self.task.get("alarming")
            and self._alarm_timer is not None
            and (self.task.get("alarmUntil") or 0) > now_ms
        ):
            return
        if self._alarm_timer is not None:
            self._alarm_timer.cancel()
            self._alarm_timer = None
        try:
            self.alarm.start()
        except Exception as exc:
            self._append_task_log(f"报警声音启动失败：{exc}")
        if self.task:
            self.task["alarming"] = True
            self.task["alarmUntil"] = now_ms + int(ALARM_AUTO_STOP_SECONDS * 1000)
        timer = threading.Timer(ALARM_AUTO_STOP_SECONDS, self.stop_alarm)
        timer.daemon = True
        timer.start()
        self._alarm_timer = timer

    # ------------------------------------------------------------------
    # Event pump from worker threads
    # ------------------------------------------------------------------
    def _unpack_event(self, item: tuple[Any, ...]) -> tuple[str | None, str, Any]:
        if len(item) == 3:
            task_id, kind, payload = item
            return str(task_id), str(kind), payload
        kind, payload = item
        return None, str(kind), payload

    def _run_event_pump(self) -> None:
        while not self._stop_pump.is_set():
            try:
                raw_item = self.events.get(timeout=0.2)
            except queue.Empty:
                continue
            task_id, kind, payload = self._unpack_event(raw_item)
            self._process_event(kind, payload, task_id=task_id)
            while True:
                try:
                    raw_item = self.events.get_nowait()
                except queue.Empty:
                    break
                task_id, kind, payload = self._unpack_event(raw_item)
                self._process_event(kind, payload, task_id=task_id)
            self.broadcast()

    def _process_event(self, kind: str, payload: Any, *, task_id: str | None = None) -> None:
        with self._lock:
            if not self.task:
                return
            if task_id is not None and self.task["id"] != task_id:
                return
            if kind == "log":
                text = str(payload)
                self._append_task_log(text)
                if self.task["mode"] == "monitor":
                    if "未发现目标时段空场" in text:
                        self.task["status"] = "running"
                        self.task["message"] = "监控中，暂无符合条件的空场"
                        self.task["slots"] = []
                        self.task["lastCheck"] = _now_ms()
                    elif "尚未登录" in text or "完成交我办登录" in text:
                        self.task["status"] = "login"
                        self.task["message"] = "请在弹出的浏览器里完成登录"
                    elif "监控条件已生效" in text:
                        self.task["status"] = "running"
                        self.task["message"] = "正在巡检空场…"
                else:
                    if (
                        "等待放场" in text
                        or "登录态检查正常" in text
                        or "登录态已恢复" in text
                        or "静默续登成功" in text
                        or ("等待" in text and "抢场" in text and "尚未登录" not in text)
                    ):
                        self.task["status"] = "waiting"
                        self.task["message"] = text
                    elif any(
                        token in text
                        for token in (
                            "若尚未登录",
                            "请先完成交我办登录",
                            "请在弹出的浏览器里登录",
                            "登录态失效",
                            "登录态已失效",
                            "重新登录",
                            "等待接口登录态就绪",
                        )
                    ):
                        self.task["status"] = "login"
                        self.task["message"] = text
            elif kind == "status":
                status_text = str(payload)
                self.task["message"] = status_text
                if status_text.startswith("等待"):
                    self.task["status"] = "waiting"
                elif "抢场中" in status_text:
                    self.task["status"] = "running"
            elif kind == "available":
                slots = list(payload or [])
                self.task["status"] = "running"
                self.task["slots"] = [_slot_to_ui_dict(s) for s in slots]
                self.task["lastCheck"] = _now_ms()
                self.task["message"] = f"发现 {len(slots)} 个符合条件空场"
                lines = [f"{s.venue} {s.date.isoformat()} {s.hour} {s.court}" for s in slots]
                self._append_task_log("发现可预约网球场：" + "；".join(lines))
                self._start_alarm_with_auto_stop()
            elif kind == "ordered":
                slot: Slot = payload
                msg = f"已提交订单：{slot.venue} {slot.date.isoformat()} {slot.hour} {slot.court}"
                self.task["status"] = "success"
                self.task["message"] = msg
                self.task["slots"] = [_slot_to_ui_dict(slot)]
                self._append_task_log(msg)
            elif kind == "failed":
                msg = str(payload)
                self.task["status"] = "failed"
                self.task["message"] = msg
                self._append_task_log(msg)
            elif kind == "error":
                msg = str(payload)
                self.task["active"] = False
                self.task["status"] = "limited" if "上限" in msg else "failed"
                self.task["message"] = msg
                self._append_task_log(msg)
                if self.task["mode"] == "rush":
                    self._archive_rush_task()
                self.monitor = None
                self.booker = None
            elif kind == "stopped":
                msg = str(payload)
                self.task["active"] = False
                if self.task["status"] not in {"success", "failed", "limited"}:
                    self.task["status"] = "stopped"
                    self.task["message"] = msg
                self._append_task_log(msg)
                if self.task["mode"] == "rush":
                    self._archive_rush_task()
                self.monitor = None
                self.booker = None

    def shutdown(self) -> None:
        self._stop_pump.set()
        with self._lock:
            if self._alarm_timer is not None:
                self._alarm_timer.cancel()
                self._alarm_timer = None
            self.alarm.stop()
            if self.monitor:
                self.monitor.stop()
            if self.booker:
                self.booker.stop()
            thread = self.worker_thread
            subscribers = list(self._subscribers)
        for q in subscribers:
            q.put(None)
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        if self._pump_thread.is_alive() and self._pump_thread is not threading.current_thread():
            self._pump_thread.join(timeout=1.5)


class DesktopHttpServer(ThreadingHTTPServer):
    """Localhost-only HTTP server exposing extension UI and /api/* bridge."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        controller: DesktopController,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str | None = None,
        extension_dir: Path | None = None,
    ) -> None:
        self.controller = controller
        self.token = token or secrets.token_urlsafe(24)
        self.extension_dir = extension_dir if extension_dir is not None else _resolve_extension_dir()
        super().__init__((host, port), _DesktopRequestHandler)

    @property
    def base_url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


class _DesktopRequestHandler(BaseHTTPRequestHandler):
    server: DesktopHttpServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _expected_host(self) -> str:
        host, port = self.server.server_address[:2]
        return f"{host}:{port}"

    def _expected_origin(self) -> str:
        return f"http://{self._expected_host()}"

    def _is_valid_host(self) -> bool:
        host_header = (self.headers.get("Host") or "").strip().lower()
        if not host_header:
            return True
        return host_header == self._expected_host().lower()

    def _is_same_origin_request(self, *, allow_navigation: bool = False) -> bool:
        if not self._is_valid_host():
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin.strip().rstrip("/").lower() != self._expected_origin().lower():
            return False
        sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site:
            allowed = {"same-origin", "none"} if allow_navigation else {"same-origin"}
            if sec_fetch_site not in allowed:
                return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in {"/", "/sidepanel.html"}:
            if not self._is_same_origin_request(allow_navigation=True):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self._serve_sidepanel_html()
            return
        if not self._is_same_origin_request(allow_navigation=False):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if path == "/desktop.css":
            self._serve_desktop_css()
            return
        if path == "/desktop-bridge.js":
            self._serve_bridge_js()
            return
        if path == "/api/events":
            self._serve_sse(parsed.query)
            return

        rel = path.lstrip("/")
        if rel in ALLOWED_EXTENSION_ASSETS:
            self._serve_extension_asset(rel)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/message":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if not self._is_same_origin_request(allow_navigation=False):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "禁止跨站访问"})
            return

        if not secrets.compare_digest(self.headers.get("X-Desktop-Token", ""), self.server.token):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "无效令牌"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "请求头无效"})
            return

        raw = self.rfile.read(max(0, min(length, 1024 * 1024)))
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "JSON 格式无效"})
            return
        if not isinstance(body, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "请求体必须为 JSON 对象"})
            return

        result = self.server.controller.handle_message(body)
        self._send_json(HTTPStatus.OK, result)

    def _serve_sidepanel_html(self) -> None:
        html_path = self.server.extension_dir / "sidepanel.html"
        html = html_path.read_text(encoding="utf-8")
        html = html.replace(
            '<link rel="stylesheet" href="sidepanel.css">',
            '<link rel="stylesheet" href="sidepanel.css"><link rel="stylesheet" href="/desktop.css">',
            1,
        )
        html = html.replace(
            "</head>",
            f'<meta name="desktop-token" content="{self.server.token}"><link rel="icon" type="image/png" href="icons/icon48.png"></head>',
            1,
        )
        html = html.replace(
            '<script type="module" src="sidepanel.js"></script>',
            '<script src="/desktop-bridge.js"></script><script type="module" src="sidepanel.js"></script>',
            1,
        )
        self._send_bytes(
            HTTPStatus.OK,
            html.encode("utf-8"),
            "text/html; charset=utf-8",
            is_html=True,
        )

    def _serve_desktop_css(self) -> None:
        self._send_bytes(
            HTTPStatus.OK,
            DESKTOP_CSS.encode("utf-8"),
            "text/css; charset=utf-8",
        )

    def _serve_bridge_js(self) -> None:
        self._send_bytes(
            HTTPStatus.OK,
            DESKTOP_BRIDGE_JS.encode("utf-8"),
            "application/javascript; charset=utf-8",
        )

    def _serve_extension_asset(self, rel_path: str) -> None:
        target = self.server.extension_dir / rel_path
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(target.name)
        if target.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            mime = "text/css; charset=utf-8"
        elif not mime:
            mime = "application/octet-stream"
        self._send_bytes(HTTPStatus.OK, target.read_bytes(), mime)

    def _serve_sse(self, query: str) -> None:
        params = urllib.parse.parse_qs(query)
        token = (params.get("token") or [""])[0]
        if not secrets.compare_digest(token, self.server.token):
            self.send_error(HTTPStatus.FORBIDDEN)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        sub = self.server.controller.subscribe()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    item = sub.get(timeout=SSE_KEEPALIVE_SECONDS)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                if item is None:
                    break
                chunk = f"data: {json.dumps(item, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.server.controller.unsubscribe(sub)

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        self._send_bytes(
            status,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _send_bytes(
        self,
        status: HTTPStatus,
        data: bytes,
        content_type: str,
        *,
        is_html: bool = False,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if is_html:
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)


def _find_app_browser() -> str | None:
    """Locate system Chrome/Edge first (clean UI without testing banner), falling back to Playwright Chromium."""
    candidates: list[str] = []
    for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env_key)
        if base:
            candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    for env_key in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env_key)
        if base:
            candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        pattern = os.path.join(local_app_data, "ms-playwright", "chromium-*", "chrome-win*", "chrome.exe")
        candidates.extend(sorted(glob.glob(pattern), reverse=True))

    for path in candidates:
        if path and os.path.isfile(path):
            return path

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = p.chromium.executable_path
            if exe and os.path.isfile(exe):
                return exe
    except Exception:
        pass

    return None


def main() -> None:
    extension_dir = _resolve_extension_dir()
    if not (extension_dir / "sidepanel.html").is_file():
        raise FileNotFoundError(f"未找到前端页面：{extension_dir / 'sidepanel.html'}")

    controller = DesktopController()
    server = DesktopHttpServer(controller, extension_dir=extension_dir)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    url = f"{server.base_url}/sidepanel.html"
    browser_exe = _find_app_browser()
    ui_profile_dir = tempfile.mkdtemp(prefix="sjtu-tennis-ui-")
    proc: subprocess.Popen | None = None

    try:
        if browser_exe:
            proc = subprocess.Popen(
                [
                    browser_exe,
                    f"--app={url}",
                    f"--user-data-dir={ui_profile_dir}",
                    "--window-size=1040,860",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                ]
            )
            proc.wait()
        else:
            webbrowser.open(url)
            print(f"已启动网球预约助手：{url}（按 Ctrl+C 退出）")
            while True:
                time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        time.sleep(0.05)
        controller.shutdown()
        server.shutdown()
        server.server_close()
        shutil.rmtree(ui_profile_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
