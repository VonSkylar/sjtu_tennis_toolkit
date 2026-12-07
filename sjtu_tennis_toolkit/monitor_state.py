"""Last-used settings persistence for the monitor GUI.

Every value is validated on load and silently falls back to the shipped default
when missing, corrupt, or out of range. When ``use_default_dates`` is True, the
rolling date range is always recomputed from the current date/time on load.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path

from sjtu_tennis_toolkit.constants import (
    CLOSE_HOUR,
    DEFAULT_CHECK_INTERVAL_SECONDS,
    DEFAULT_MONITOR_START_HOUR,
    MIN_CHECK_INTERVAL_SECONDS,
    OPEN_HOUR,
)
from sjtu_tennis_toolkit.config import (
    HUXIAOMING_COURT_SCOPE_ALL,
    HUXIAOMING_COURT_SCOPE_LABELS,
    default_date_range_text,
    parse_dates,
    parse_hour,
    parse_huxiaoming_court_scope,
    parse_interval_seconds,
)
from sjtu_tennis_toolkit.models import VENUES, VENUES_BY_KEY


MONITOR_STATE_FILE = Path("monitor_state.json")
MONITOR_STATE_VERSION = 1

DEFAULT_MONITOR_VENUE_KEYS = tuple(venue.key for venue in VENUES)
DEFAULT_MONITOR_START_TIME_TEXT = f"{DEFAULT_MONITOR_START_HOUR:02d}:00"
DEFAULT_MONITOR_END_TIME_TEXT = f"{CLOSE_HOUR:02d}:00"


def monitor_start_time_options() -> tuple[str, ...]:
    return tuple(f"{hour:02d}:00" for hour in range(OPEN_HOUR, CLOSE_HOUR))


def monitor_end_time_options() -> tuple[str, ...]:
    return tuple(f"{hour:02d}:00" for hour in range(OPEN_HOUR + 1, CLOSE_HOUR + 1))


@dataclass(frozen=True)
class MonitorUiState:
    """Remembered monitor UI configuration."""

    venue_keys: tuple[str, ...]
    huxiaoming_court_scope: str
    date_text: str
    use_default_dates: bool
    start_time_text: str
    end_time_text: str
    interval_seconds: int
    auto_order_enabled: bool


def normalize_monitor_ui_state(
    venue_keys: object = None,
    huxiaoming_court_scope: object = None,
    date_text: object = None,
    use_default_dates: object = None,
    start_time_text: object = None,
    end_time_text: object = None,
    interval_seconds: object = None,
    auto_order_enabled: object = None,
    *,
    now: dt.datetime | None = None,
) -> MonitorUiState:
    """Coerce arbitrary input into a valid monitor UI state."""
    normalized_venues = _normalize_venue_keys(venue_keys)
    scope = _normalize_scope(huxiaoming_court_scope)
    normalized_use_default = use_default_dates if isinstance(use_default_dates, bool) else True
    normalized_date_text, normalized_use_default = _normalize_date_text(
        date_text, normalized_use_default, now=now
    )
    start_text, end_text = _normalize_hours(start_time_text, end_time_text)
    interval = _normalize_interval(interval_seconds)
    auto_order = auto_order_enabled if isinstance(auto_order_enabled, bool) else True

    return MonitorUiState(
        venue_keys=normalized_venues,
        huxiaoming_court_scope=scope,
        date_text=normalized_date_text,
        use_default_dates=normalized_use_default,
        start_time_text=start_text,
        end_time_text=end_text,
        interval_seconds=interval,
        auto_order_enabled=auto_order,
    )


def _normalize_venue_keys(value: object) -> tuple[str, ...]:
    selected: list[str] = []
    if isinstance(value, (list, tuple)):
        for item in value:
            if not isinstance(item, str):
                continue
            key = item.strip()
            if key in VENUES_BY_KEY and key not in selected:
                selected.append(key)
    if not selected:
        return DEFAULT_MONITOR_VENUE_KEYS
    return tuple(selected)


def _normalize_scope(value: object) -> str:
    if isinstance(value, str):
        try:
            return parse_huxiaoming_court_scope(value)
        except ValueError:
            pass
    return HUXIAOMING_COURT_SCOPE_ALL


def _normalize_date_text(
    value: object,
    use_default_dates: bool,
    *,
    now: dt.datetime | None = None,
) -> tuple[str, bool]:
    if use_default_dates:
        return default_date_range_text(now), True
    if isinstance(value, str):
        trimmed = value.strip()
        try:
            parse_dates(trimmed)
            return trimmed, False
        except ValueError:
            pass
    return default_date_range_text(now), True


def _normalize_hours(start_value: object, end_value: object) -> tuple[str, str]:
    start_hour = DEFAULT_MONITOR_START_HOUR
    if isinstance(start_value, str):
        try:
            parsed = parse_hour(start_value, "开始时间")
            if OPEN_HOUR <= parsed < CLOSE_HOUR:
                start_hour = parsed
        except ValueError:
            pass

    end_hour = CLOSE_HOUR
    if isinstance(end_value, str):
        try:
            parsed = parse_hour(end_value, "结束时间")
            if OPEN_HOUR + 1 <= parsed <= CLOSE_HOUR:
                end_hour = parsed
        except ValueError:
            pass

    if end_hour <= start_hour:
        start_hour = DEFAULT_MONITOR_START_HOUR
        end_hour = CLOSE_HOUR

    return f"{start_hour:02d}:00", f"{end_hour:02d}:00"


def _normalize_interval(value: object) -> int:
    if isinstance(value, bool):
        return DEFAULT_CHECK_INTERVAL_SECONDS
    if isinstance(value, int):
        if value >= MIN_CHECK_INTERVAL_SECONDS:
            return value
        return DEFAULT_CHECK_INTERVAL_SECONDS
    if isinstance(value, str):
        try:
            return parse_interval_seconds(value)
        except ValueError:
            pass
    return DEFAULT_CHECK_INTERVAL_SECONDS


def describe_monitor_ui_state(state: MonitorUiState) -> str:
    """Human-readable summary for the log panel."""
    venues = "、".join(VENUES_BY_KEY[key].name for key in state.venue_keys)
    scope = ""
    if "huxiaoming" in state.venue_keys:
        scope = f"（胡晓明：{HUXIAOMING_COURT_SCOPE_LABELS[state.huxiaoming_court_scope]}）"
    auto = "，唯一空场自动下单" if state.auto_order_enabled else "，仅报警"
    return (
        f"{venues}{scope} {state.date_text} "
        f"{state.start_time_text}-{state.end_time_text}，"
        f"每 {state.interval_seconds} 秒检查{auto}"
    )


def load_monitor_ui_state(
    path: str | Path | None = None,
    *,
    now: dt.datetime | None = None,
) -> MonitorUiState:
    """Load last-used monitor settings; missing or corrupt files yield defaults."""
    target = Path(path) if path is not None else MONITOR_STATE_FILE
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return normalize_monitor_ui_state(now=now)
    if not isinstance(raw, dict):
        return normalize_monitor_ui_state(now=now)
    return normalize_monitor_ui_state(
        raw.get("venue_keys"),
        raw.get("huxiaoming_court_scope"),
        raw.get("date_text"),
        raw.get("use_default_dates"),
        raw.get("start_time"),
        raw.get("end_time"),
        raw.get("interval_seconds"),
        raw.get("auto_order_enabled"),
        now=now,
    )


def save_monitor_ui_state(
    venue_keys: object = None,
    huxiaoming_court_scope: object = None,
    date_text: object = None,
    use_default_dates: object = None,
    start_time_text: object = None,
    end_time_text: object = None,
    interval_seconds: object = None,
    auto_order_enabled: object = None,
    path: str | Path | None = None,
    *,
    now: dt.datetime | None = None,
) -> MonitorUiState:
    """Persist current monitor settings after normalization."""
    state = normalize_monitor_ui_state(
        venue_keys,
        huxiaoming_court_scope,
        date_text,
        use_default_dates,
        start_time_text,
        end_time_text,
        interval_seconds,
        auto_order_enabled,
        now=now,
    )
    payload = {
        "version": MONITOR_STATE_VERSION,
        "venue_keys": list(state.venue_keys),
        "huxiaoming_court_scope": state.huxiaoming_court_scope,
        "date_text": "" if state.use_default_dates else state.date_text,
        "use_default_dates": state.use_default_dates,
        "start_time": state.start_time_text,
        "end_time": state.end_time_text,
        "interval_seconds": state.interval_seconds,
        "auto_order_enabled": state.auto_order_enabled,
    }
    target = Path(path) if path is not None else MONITOR_STATE_FILE
    try:
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass
    return state
