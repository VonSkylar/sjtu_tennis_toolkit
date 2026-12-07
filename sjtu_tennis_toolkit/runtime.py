"""Shared runtime helpers bridging Python launchers/tools to the extension core."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

USER_DATA_DIR = "browser_profile"
CHINA_TZ = dt.timezone(dt.timedelta(hours=8))

ROOT_DIR = Path(__file__).resolve().parents[1]
REPO_EXTENSION_DIR = ROOT_DIR / "extension"
BUNDLED_EXTENSION_DIR = Path(__file__).resolve().parent / "extension_bundle"

EXTENSION_RUNTIME_FILES: tuple[str, ...] = (
    "manifest.json",
    "background.js",
    "controller.js",
    "booking-rules.js",
    "rules.js",
    "route.js",
    "probes.js",
    "api.js",
    "content.js",
    "sidepanel.html",
    "sidepanel.css",
    "sidepanel.js",
    "offscreen.html",
    "offscreen.js",
    "icons/icon16.png",
    "icons/icon48.png",
    "icons/icon128.png",
    "sounds/alert.wav",
)


def resolve_extension_dir() -> Path:
    """Locate the extension directory (repo source first, wheel bundle fallback)."""
    if (REPO_EXTENSION_DIR / "manifest.json").is_file():
        return REPO_EXTENSION_DIR
    if (BUNDLED_EXTENSION_DIR / "manifest.json").is_file():
        return BUNDLED_EXTENSION_DIR
    return REPO_EXTENSION_DIR


def load_booking_rules(extension_dir: Path | None = None) -> dict[str, Any]:
    """Parse ``SJTU_BOOKING_RULES`` directly from ``extension/booking-rules.js``."""
    ext_dir = extension_dir if extension_dir is not None else resolve_extension_dir()
    source = (ext_dir / "booking-rules.js").read_text(encoding="utf-8")
    start = source.find("{")
    end = source.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"无法解析规则文件：{ext_dir / 'booking-rules.js'}")
    data = json.loads(source[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("booking-rules.js 内容必须为 JSON 对象")
    return data


def venue_url(rules: dict[str, Any], venue_key: str) -> str:
    """Build the canonical booking-page URL for *venue_key* from shared rules."""
    venues = rules.get("venues") or {}
    if venue_key not in venues:
        raise ValueError(f"未知场馆：{venue_key}")
    venue_id = venues[venue_key]["id"]
    origin = str(rules["schoolOrigin"]).rstrip("/")
    return f"{origin}/pc/?locale=zh#/apointmentDetails/1/{venue_id}/%25E5%2585%25A8%25E9%2583%25A8/0"


def _parse_hour_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        head = value.strip().split(":", 1)[0]
        if head.isdigit():
            return int(head)
    return None


def default_monitor_date_text(
    rules: dict[str, Any],
    *,
    now_ms: int | None = None,
) -> str:
    """Compute the Beijing-time rolling default monitor date range."""
    current_ms = now_ms if now_ms is not None else int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    now_cst = dt.datetime.fromtimestamp(current_ms / 1000.0, tz=CHINA_TZ)
    close_hour = int(rules["closeHour"])
    release_hour = int(rules["releaseHour"])
    days_ahead = int(rules["bookingDaysAhead"])
    max_dates = days_ahead + 1
    if now_cst.hour >= close_hour - 1:
        start = now_cst.date() + dt.timedelta(days=1)
        visible_days = days_ahead
    else:
        start = now_cst.date()
        visible_days = max_dates if now_cst.hour >= release_hour else days_ahead
    end = start + dt.timedelta(days=visible_days - 1)
    return f"{start.isoformat()}~{end.isoformat()}"


def _parse_monitor_legacy(
    path: Path,
    *,
    rules: dict[str, Any] | None = None,
    now_ms: int | None = None,
) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None

    out: dict[str, Any] = {}
    if isinstance(raw.get("venue_keys"), list):
        out["venues"] = [str(v) for v in raw["venue_keys"] if isinstance(v, str)]
    if isinstance(raw.get("huxiaoming_court_scope"), str):
        out["scope"] = raw["huxiaoming_court_scope"]
    if isinstance(raw.get("date_text"), str):
        out["dateText"] = raw["date_text"]
    if isinstance(raw.get("use_default_dates"), bool):
        out["useDefaultDates"] = raw["use_default_dates"]
    start = _parse_hour_int(raw.get("start_time"))
    if start is not None:
        out["start"] = start
    end = _parse_hour_int(raw.get("end_time"))
    if end is not None:
        out["end"] = end
    if isinstance(raw.get("interval_seconds"), int) and not isinstance(raw.get("interval_seconds"), bool):
        out["interval"] = raw["interval_seconds"]
    if isinstance(raw.get("auto_order_enabled"), bool):
        out["autoOrder"] = raw["auto_order_enabled"]
    if out.get("useDefaultDates") is True and not str(out.get("dateText") or "").strip():
        try:
            active_rules = rules if rules is not None else load_booking_rules()
            out["dateText"] = default_monitor_date_text(active_rules, now_ms=now_ms)
        except (OSError, KeyError, TypeError, ValueError):
            pass
    return out or None


def _parse_rush_legacy(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None

    out: dict[str, Any] = {}
    if isinstance(raw.get("venue_key"), str):
        out["venue"] = raw["venue_key"]
    if isinstance(raw.get("huxiaoming_court_scope"), str):
        out["scope"] = raw["huxiaoming_court_scope"]
    if isinstance(raw.get("court"), int) and not isinstance(raw.get("court"), bool):
        out["court"] = raw["court"]
    if isinstance(raw.get("release_time"), str):
        out["releaseTime"] = raw["release_time"]
    if isinstance(raw.get("time_ranges"), list):
        out["times"] = [str(t) for t in raw["time_ranges"] if isinstance(t, str)]
    if isinstance(raw.get("submit_mode"), str):
        out["submitMode"] = raw["submit_mode"]
    return out or None


def _parse_cooldown_legacy(path: Path, now_ms: int) -> int | None:
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            return None
        parsed = dt.datetime.fromisoformat(text)
    except (OSError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CHINA_TZ)
    cooldown_ms = int(parsed.timestamp() * 1000)
    return cooldown_ms if cooldown_ms > now_ms else None


def read_legacy_desktop_state(
    work_dir: Path | None = None,
    *,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Read optional legacy JSON/text state files for one-time migration."""
    base = Path(work_dir) if work_dir is not None else Path.cwd()
    current_ms = now_ms if now_ms is not None else int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    try:
        rules: dict[str, Any] | None = load_booking_rules()
    except (OSError, ValueError):
        rules = None

    settings: dict[str, Any] = {}
    monitor = _parse_monitor_legacy(base / "monitor_state.json", rules=rules, now_ms=current_ms)
    if monitor:
        settings["monitor"] = monitor
    rush = _parse_rush_legacy(base / "rush_state.json")
    if rush:
        settings["rush"] = rush

    cooldown = _parse_cooldown_legacy(base / "rate_limit_until.txt", current_ms)

    result: dict[str, Any] = {}
    if settings:
        result["settings"] = settings
    if cooldown is not None:
        result["cooldown"] = cooldown
    return result
