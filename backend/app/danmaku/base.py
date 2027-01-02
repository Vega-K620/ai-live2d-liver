from __future__ import annotations

import inspect
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from app.brain.events import StreamEvent
from app.stage.state import now_ms


class DanmakuMode(str, Enum):
    SANDBOX = "sandbox"
    BILIBILI = "bilibili"


VALID_DANMAKU_MODES: tuple[str, ...] = tuple(item.value for item in DanmakuMode)


class DanmakuProtocol(str, Enum):
    SANDBOX = "sandbox"
    WEB = "web"
    OPENLIVE = "openlive"


VALID_DANMAKU_PROTOCOLS: tuple[str, ...] = tuple(item.value for item in DanmakuProtocol)


class DanmakuConnectionState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


VALID_DANMAKU_STATES: tuple[str, ...] = tuple(item.value for item in DanmakuConnectionState)

SENSITIVE_DANMAKU_KEYS: frozenset[str] = frozenset(
    {
        "sessdata",
        "access_key_id",
        "access_key_secret",
        "id_code",
        "cookie",
        "cookies",
        "token",
        "auth_body",
    }
)

EventCallback = Callable[[StreamEvent], Awaitable[Any] | Any]
StatusCallback = Callable[["DanmakuStatus"], Awaitable[Any] | Any]
LogCallback = Callable[[str, str, dict[str, Any] | None], Awaitable[Any] | Any]

_UNSET: Any = object()


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def classify_gift_tier(price_cny: float) -> str:
    """Map gift value in CNY to standard stage gift tier."""
    amount = max(0.0, float(price_cny or 0.0))
    if amount >= 100.0:
        return "large"
    if amount >= 10.0:
        return "medium"
    return "small"


def guard_level_name(level: int) -> str:
    """Map Bilibili guard_level (1=总督, 2=提督, 3=舰长) to Chinese title."""
    mapping = {
        1: "总督",
        2: "提督",
        3: "舰长",
    }
    return mapping.get(int(level or 0), "大航海舰长")


def guard_level_price_cny(level: int) -> float:
    """Estimate standard monthly CNY value for Bilibili guard levels."""
    mapping = {
        1: 19998.0,
        2: 1998.0,
        3: 198.0,
    }
    return mapping.get(int(level or 0), 198.0)


@dataclass
class BilibiliWebConfig:
    """Runtime configuration for BilibiliWebAdapter (room_id + optional SESSDATA)."""

    room_id: int = 0
    sessdata: str = ""
    heartbeat_interval_sec: float = 30.0
    reconnect_base_sec: float = 2.0
    reconnect_max_sec: float = 60.0
    request_timeout_sec: float = 10.0

    def __post_init__(self) -> None:
        self.room_id = max(0, _safe_int(self.room_id, 0))
        self.sessdata = str(self.sessdata or "").strip()
        self.heartbeat_interval_sec = max(1.0, _safe_float(self.heartbeat_interval_sec, 30.0))
        self.reconnect_base_sec = max(0.05, _safe_float(self.reconnect_base_sec, 2.0))
        self.reconnect_max_sec = max(
            self.reconnect_base_sec,
            _safe_float(self.reconnect_max_sec, 60.0),
        )
        self.request_timeout_sec = max(1.0, _safe_float(self.request_timeout_sec, 10.0))

    @classmethod
    def from_danmaku_config(cls, danmaku_cfg: dict[str, Any] | None) -> BilibiliWebConfig:
        cfg = danmaku_cfg if isinstance(danmaku_cfg, dict) else {}
        bili_cfg = cfg.get("bilibili") if isinstance(cfg.get("bilibili"), dict) else {}
        web_cfg = bili_cfg.get("web") if isinstance(bili_cfg.get("web"), dict) else {}
        return cls(
            room_id=_safe_int(web_cfg.get("room_id", 0), 0),
            sessdata=str(web_cfg.get("sessdata", "") or "").strip(),
            heartbeat_interval_sec=_safe_float(web_cfg.get("heartbeat_interval_sec", 30.0), 30.0),
            reconnect_base_sec=_safe_float(web_cfg.get("reconnect_base_sec", 2.0), 2.0),
            reconnect_max_sec=_safe_float(web_cfg.get("reconnect_max_sec", 60.0), 60.0),
            request_timeout_sec=_safe_float(web_cfg.get("request_timeout_sec", 10.0), 10.0),
        )


@dataclass
class BilibiliOpenLiveConfig:
    """Runtime configuration for BilibiliOpenLiveAdapter (official OpenLive credentials)."""

    access_key_id: str = ""
    access_key_secret: str = ""
    app_id: int = 0
    id_code: str = ""
    api_base_url: str = "https://live-open.bapi.bilibili.com"
    app_heartbeat_interval_sec: float = 20.0
    ws_heartbeat_interval_sec: float = 30.0
    reconnect_base_sec: float = 2.0
    reconnect_max_sec: float = 60.0
    request_timeout_sec: float = 10.0

    def __post_init__(self) -> None:
        self.access_key_id = str(self.access_key_id or "").strip()
        self.access_key_secret = str(self.access_key_secret or "").strip()
        self.app_id = max(0, _safe_int(self.app_id, 0))
        self.id_code = str(self.id_code or "").strip()
        self.api_base_url = (
            str(self.api_base_url or "https://live-open.bapi.bilibili.com").strip().rstrip("/")
        )
        self.app_heartbeat_interval_sec = max(1.0, _safe_float(self.app_heartbeat_interval_sec, 20.0))
        self.ws_heartbeat_interval_sec = max(1.0, _safe_float(self.ws_heartbeat_interval_sec, 30.0))
        self.reconnect_base_sec = max(0.05, _safe_float(self.reconnect_base_sec, 2.0))
        self.reconnect_max_sec = max(
            self.reconnect_base_sec,
            _safe_float(self.reconnect_max_sec, 60.0),
        )
        self.request_timeout_sec = max(1.0, _safe_float(self.request_timeout_sec, 10.0))

    def missing_fields(self) -> list[str]:
        missing: list[str] = []
        if not self.access_key_id:
            missing.append("access_key_id")
        if not self.access_key_secret:
            missing.append("access_key_secret")
        if self.app_id <= 0:
            missing.append("app_id")
        if not self.id_code:
            missing.append("id_code")
        return missing

    def has_credentials(self) -> bool:
        return len(self.missing_fields()) == 0

    @classmethod
    def from_danmaku_config(cls, danmaku_cfg: dict[str, Any] | None) -> BilibiliOpenLiveConfig:
        cfg = danmaku_cfg if isinstance(danmaku_cfg, dict) else {}
        bili_cfg = cfg.get("bilibili") if isinstance(cfg.get("bilibili"), dict) else {}
        ol_cfg = bili_cfg.get("openlive") if isinstance(bili_cfg.get("openlive"), dict) else {}
        return cls(
            access_key_id=str(ol_cfg.get("access_key_id", "") or "").strip(),
            access_key_secret=str(ol_cfg.get("access_key_secret", "") or "").strip(),
            app_id=_safe_int(ol_cfg.get("app_id", 0), 0),
            id_code=str(ol_cfg.get("id_code", "") or "").strip(),
            api_base_url=str(
                ol_cfg.get("api_base_url", "https://live-open.bapi.bilibili.com")
                or "https://live-open.bapi.bilibili.com"
            ),
            app_heartbeat_interval_sec=_safe_float(ol_cfg.get("app_heartbeat_interval_sec", 20.0), 20.0),
            ws_heartbeat_interval_sec=_safe_float(ol_cfg.get("ws_heartbeat_interval_sec", 30.0), 30.0),
            reconnect_base_sec=_safe_float(ol_cfg.get("reconnect_base_sec", 2.0), 2.0),
            reconnect_max_sec=_safe_float(ol_cfg.get("reconnect_max_sec", 60.0), 60.0),
            request_timeout_sec=_safe_float(ol_cfg.get("request_timeout_sec", 10.0), 10.0),
        )


@dataclass
class DanmakuStatus:
    """Public telemetry snapshot for the active danmaku source (never contains credentials)."""

    mode: str = DanmakuMode.SANDBOX.value
    protocol: str = DanmakuProtocol.SANDBOX.value
    status: str = DanmakuConnectionState.DISCONNECTED.value
    room_id: int = 0
    real_room_id: int | None = None
    received_count: int = 0
    last_event_at: int | None = None
    last_error: str | None = None
    connected_at: int | None = None
    reconnect_attempts: int = 0
    has_sessdata: bool = False
    has_openlive_credentials: bool = False
    anchor_name: str | None = None
    room_title: str | None = None

    def __post_init__(self) -> None:
        raw_mode = str(self.mode or DanmakuMode.SANDBOX.value).strip().lower()
        self.mode = raw_mode if raw_mode in VALID_DANMAKU_MODES else DanmakuMode.SANDBOX.value

        raw_proto = str(self.protocol or DanmakuProtocol.SANDBOX.value).strip().lower()
        self.protocol = (
            raw_proto if raw_proto in VALID_DANMAKU_PROTOCOLS else DanmakuProtocol.SANDBOX.value
        )

        raw_state = str(self.status or DanmakuConnectionState.DISCONNECTED.value).strip().lower()
        self.status = (
            raw_state
            if raw_state in VALID_DANMAKU_STATES
            else DanmakuConnectionState.DISCONNECTED.value
        )

        self.room_id = max(0, _safe_int(self.room_id, 0))
        self.real_room_id = (
            max(0, _safe_int(self.real_room_id, 0))
            if self.real_room_id is not None and _safe_int(self.real_room_id, 0) > 0
            else None
        )
        self.received_count = max(0, _safe_int(self.received_count, 0))
        self.last_event_at = (
            _safe_int(self.last_event_at, 0) if self.last_event_at is not None else None
        )
        self.connected_at = (
            _safe_int(self.connected_at, 0) if self.connected_at is not None else None
        )
        self.reconnect_attempts = max(0, _safe_int(self.reconnect_attempts, 0))
        self.has_sessdata = bool(self.has_sessdata)
        self.has_openlive_credentials = bool(self.has_openlive_credentials)
        self.last_error = str(self.last_error).strip() or None if self.last_error is not None else None
        self.anchor_name = (
            str(self.anchor_name).strip() or None if self.anchor_name is not None else None
        )
        self.room_title = (
            str(self.room_title).strip() or None if self.room_title is not None else None
        )

    def copy(self) -> DanmakuStatus:
        return DanmakuStatus(
            mode=self.mode,
            protocol=self.protocol,
            status=self.status,
            room_id=self.room_id,
            real_room_id=self.real_room_id,
            received_count=self.received_count,
            last_event_at=self.last_event_at,
            last_error=self.last_error,
            connected_at=self.connected_at,
            reconnect_attempts=self.reconnect_attempts,
            has_sessdata=self.has_sessdata,
            has_openlive_credentials=self.has_openlive_credentials,
            anchor_name=self.anchor_name,
            room_title=self.room_title,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "protocol": self.protocol,
            "status": self.status,
            "room_id": self.room_id,
            "real_room_id": self.real_room_id,
            "received_count": self.received_count,
            "last_event_at": self.last_event_at,
            "last_error": self.last_error,
            "connected_at": self.connected_at,
            "reconnect_attempts": self.reconnect_attempts,
            "has_sessdata": self.has_sessdata,
            "has_openlive_credentials": self.has_openlive_credentials,
            "anchor_name": self.anchor_name,
            "room_title": self.room_title,
        }


def default_danmaku_status(danmaku_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a normalized default DanmakuStatus dictionary for control.telemetry."""
    cfg = danmaku_cfg if isinstance(danmaku_cfg, dict) else {}
    raw_mode = str(cfg.get("mode", DanmakuMode.SANDBOX.value) or DanmakuMode.SANDBOX.value).strip().lower()
    mode = raw_mode if raw_mode in VALID_DANMAKU_MODES else DanmakuMode.SANDBOX.value

    bili_cfg = cfg.get("bilibili") if isinstance(cfg.get("bilibili"), dict) else {}
    raw_conn = str(bili_cfg.get("connection", DanmakuProtocol.WEB.value) or DanmakuProtocol.WEB.value).strip().lower()
    if mode == DanmakuMode.SANDBOX.value:
        protocol = DanmakuProtocol.SANDBOX.value
        status = DanmakuConnectionState.CONNECTED.value
    else:
        protocol = (
            raw_conn
            if raw_conn in (DanmakuProtocol.WEB.value, DanmakuProtocol.OPENLIVE.value)
            else DanmakuProtocol.WEB.value
        )
        status = DanmakuConnectionState.DISCONNECTED.value

    web_cfg = BilibiliWebConfig.from_danmaku_config(cfg)
    ol_cfg = BilibiliOpenLiveConfig.from_danmaku_config(cfg)

    return DanmakuStatus(
        mode=mode,
        protocol=protocol,
        status=status,
        room_id=web_cfg.room_id,
        received_count=0,
        last_event_at=None,
        last_error=None,
        connected_at=now_ms() if status == DanmakuConnectionState.CONNECTED.value else None,
        reconnect_attempts=0,
        has_sessdata=bool(web_cfg.sessdata),
        has_openlive_credentials=ol_cfg.has_credentials(),
    ).to_dict()


def sanitize_danmaku_status(
    raw: dict[str, Any] | DanmakuStatus | None,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize and strip any sensitive credentials before sending DanmakuStatus to clients."""
    if isinstance(raw, DanmakuStatus):
        return raw.to_dict()
    base = dict(fallback) if isinstance(fallback, dict) else default_danmaku_status()
    if not isinstance(raw, dict):
        return DanmakuStatus(
            mode=base.get("mode", DanmakuMode.SANDBOX.value),
            protocol=base.get("protocol", DanmakuProtocol.SANDBOX.value),
            status=base.get("status", DanmakuConnectionState.DISCONNECTED.value),
            room_id=base.get("room_id", 0),
            real_room_id=base.get("real_room_id"),
            received_count=base.get("received_count", 0),
            last_event_at=base.get("last_event_at"),
            last_error=base.get("last_error"),
            connected_at=base.get("connected_at"),
            reconnect_attempts=base.get("reconnect_attempts", 0),
            has_sessdata=base.get("has_sessdata", False),
            has_openlive_credentials=base.get("has_openlive_credentials", False),
            anchor_name=base.get("anchor_name"),
            room_title=base.get("room_title"),
        ).to_dict()

    filtered = {k: v for k, v in raw.items() if str(k).lower() not in SENSITIVE_DANMAKU_KEYS}
    merged = {**base, **filtered}
    return DanmakuStatus(
        mode=merged.get("mode", DanmakuMode.SANDBOX.value),
        protocol=merged.get("protocol", DanmakuProtocol.SANDBOX.value),
        status=merged.get("status", DanmakuConnectionState.DISCONNECTED.value),
        room_id=merged.get("room_id", 0),
        real_room_id=merged.get("real_room_id"),
        received_count=merged.get("received_count", 0),
        last_event_at=merged.get("last_event_at"),
        last_error=merged.get("last_error"),
        connected_at=merged.get("connected_at"),
        reconnect_attempts=merged.get("reconnect_attempts", 0),
        has_sessdata=merged.get("has_sessdata", False),
        has_openlive_credentials=merged.get("has_openlive_credentials", False),
        anchor_name=merged.get("anchor_name"),
        room_title=merged.get("room_title"),
    ).to_dict()


class DanmakuAdapter(ABC):
    """Abstract base class for live danmaku protocol adapters (Bilibili Web, OpenLive, etc.)."""

    mode: str = DanmakuMode.BILIBILI.value
    protocol: str = DanmakuProtocol.WEB.value

    def __init__(
        self,
        *,
        room_id: int = 0,
        on_event: EventCallback | None = None,
        on_status_change: StatusCallback | None = None,
        on_log: LogCallback | None = None,
        has_sessdata: bool = False,
        has_openlive_credentials: bool = False,
    ) -> None:
        self._on_event: EventCallback | None = on_event
        self._on_status_change: StatusCallback | None = on_status_change
        self._on_log: LogCallback | None = on_log
        self._status = DanmakuStatus(
            mode=self.mode,
            protocol=self.protocol,
            status=DanmakuConnectionState.DISCONNECTED.value,
            room_id=room_id,
            has_sessdata=has_sessdata,
            has_openlive_credentials=has_openlive_credentials,
        )

    def set_callbacks(
        self,
        *,
        on_event: EventCallback | None = _UNSET,
        on_status_change: StatusCallback | None = _UNSET,
        on_log: LogCallback | None = _UNSET,
    ) -> None:
        if on_event is not _UNSET:
            self._on_event = on_event
        if on_status_change is not _UNSET:
            self._on_status_change = on_status_change
        if on_log is not _UNSET:
            self._on_log = on_log

    @property
    def is_running(self) -> bool:
        return self._status.status in (
            DanmakuConnectionState.CONNECTING.value,
            DanmakuConnectionState.CONNECTED.value,
            DanmakuConnectionState.RECONNECTING.value,
        )

    def get_status(self) -> DanmakuStatus:
        return self._status.copy()

    def get_status_dict(self) -> dict[str, Any]:
        return self._status.to_dict()

    async def _notify_status(self) -> None:
        cb = self._on_status_change
        if cb is None:
            return
        res = cb(self._status.copy())
        if inspect.isawaitable(res):
            await res

    async def _set_status(
        self,
        state: DanmakuConnectionState | str,
        *,
        last_error: str | None = _UNSET,
        room_id: int | None = None,
        real_room_id: int | None = None,
        reconnect_attempts: int | None = None,
        anchor_name: str | None = None,
        room_title: str | None = None,
    ) -> DanmakuStatus:
        normalized = (
            state.value
            if isinstance(state, DanmakuConnectionState)
            else DanmakuConnectionState(str(state).strip().lower()).value
        )
        self._status.status = normalized
        if room_id is not None:
            self._status.room_id = max(0, _safe_int(room_id, 0))
        if real_room_id is not None:
            self._status.real_room_id = (
                max(0, _safe_int(real_room_id, 0)) if _safe_int(real_room_id, 0) > 0 else None
            )
        if reconnect_attempts is not None:
            self._status.reconnect_attempts = max(0, _safe_int(reconnect_attempts, 0))
        if anchor_name is not None:
            self._status.anchor_name = str(anchor_name).strip() or None
        if room_title is not None:
            self._status.room_title = str(room_title).strip() or None

        if normalized == DanmakuConnectionState.CONNECTED.value:
            self._status.connected_at = now_ms()
            self._status.reconnect_attempts = 0
            if last_error is _UNSET:
                self._status.last_error = None
        elif normalized == DanmakuConnectionState.DISCONNECTED.value:
            self._status.connected_at = None

        if last_error is not _UNSET:
            self._status.last_error = str(last_error).strip() or None if last_error is not None else None

        await self._notify_status()
        return self._status.copy()

    async def _emit_event(self, event: StreamEvent) -> Any:
        self._status.received_count += 1
        self._status.last_event_at = now_ms()
        result: Any = None
        cb = self._on_event
        if cb is not None:
            res = cb(event)
            result = await res if inspect.isawaitable(res) else res
        await self._notify_status()
        return result

    async def _emit_log(
        self,
        message: str,
        *,
        level: str = "info",
        meta: dict[str, Any] | None = None,
    ) -> None:
        cb = self._on_log
        if cb is None:
            return
        res = cb(level, message, meta)
        if inspect.isawaitable(res):
            await res

    @abstractmethod
    async def start(self) -> None:
        """Start receiving live events in the background."""

    @abstractmethod
    async def stop(self) -> None:
        """Gracefully stop connections, heartbeats, and background tasks."""

    async def close(self) -> None:
        await self.stop()
