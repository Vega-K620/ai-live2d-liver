from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_WEEKDAY_ZH: tuple[str, ...] = (
    "星期一",
    "星期二",
    "星期三",
    "星期四",
    "星期五",
    "星期六",
    "星期日",
)

# Fixed-offset fallbacks for common non-DST zones when system tzdata is unavailable (e.g., Windows without tzdata).
_FIXED_OFFSET_FALLBACKS: dict[str, int] = {
    "utc": 0,
    "etc/utc": 0,
    "gmt": 0,
    "asia/shanghai": 8,
    "asia/chongqing": 8,
    "asia/harbin": 8,
    "asia/hong_kong": 8,
    "asia/macau": 8,
    "asia/taipei": 8,
    "asia/singapore": 8,
    "asia/tokyo": 9,
    "asia/seoul": 9,
}


def _period_zh_for_hour(hour: int) -> str:
    if 0 <= hour < 5:
        return "凌晨"
    if 5 <= hour < 8:
        return "清晨"
    if 8 <= hour < 11:
        return "上午"
    if 11 <= hour < 13:
        return "中午"
    if 13 <= hour < 18:
        return "下午"
    if 18 <= hour < 23:
        return "晚上"
    return "深夜"


def _resolve_timezone(tz_name: str | None) -> tuple[tzinfo, str]:
    local_now = datetime.now().astimezone()
    local_tz = local_now.tzinfo or timezone.utc
    local_label = local_now.tzname() or local_now.strftime("UTC%z") or "local"

    if not tz_name or not str(tz_name).strip():
        return local_tz, local_label

    cleaned = str(tz_name).strip()
    try:
        return ZoneInfo(cleaned), cleaned
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        fixed_hours = _FIXED_OFFSET_FALLBACKS.get(cleaned.lower())
        if fixed_hours is not None:
            return timezone(timedelta(hours=fixed_hours), name=cleaned), cleaned
        return local_tz, local_label


def get_realtime_clock(tz_name: str | None = None) -> dict[str, Any]:
    """Return structured real-time clock metadata with safe fallback to local timezone."""
    tz, tz_label = _resolve_timezone(tz_name)
    now = datetime.now(tz)
    return {
        "iso": now.isoformat(timespec="seconds"),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "weekday_zh": _WEEKDAY_ZH[now.weekday()],
        "period_zh": _period_zh_for_hour(now.hour),
        "timestamp": int(now.timestamp()),
        "timezone": tz_label,
    }


def format_clock_prompt(clock_info: dict[str, Any] | None = None) -> str:
    """Format real-time clock metadata as a concise Chinese prompt line for LLM context."""
    info = clock_info if isinstance(clock_info, dict) and clock_info else get_realtime_clock()
    date_str = str(info.get("date") or "")
    weekday_zh = str(info.get("weekday_zh") or "")
    period_zh = str(info.get("period_zh") or "")
    time_str = str(info.get("time") or "")
    tz_label = str(info.get("timezone") or "local")

    parts: list[str] = []
    if date_str:
        parts.append(f"{date_str}（{weekday_zh}）" if weekday_zh else date_str)
    elif weekday_zh:
        parts.append(weekday_zh)

    time_chunk = " ".join(p for p in (period_zh, time_str) if p)
    if time_chunk:
        parts.append(time_chunk)

    body = " ".join(parts) if parts else str(info.get("iso") or "")
    return f"当前真实时间：{body} [{tz_label}]"
