from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from app.brain.events import EventType, StreamEvent
from app.config import AppConfig

if TYPE_CHECKING:
    from app.api.ws_hub import ConnectionHub
from app.danmaku.base import (
    BilibiliOpenLiveConfig,
    BilibiliWebConfig,
    DanmakuAdapter,
    DanmakuConnectionState,
    DanmakuMode,
    DanmakuProtocol,
    DanmakuStatus,
    EventCallback,
    LogCallback,
    SENSITIVE_DANMAKU_KEYS,
    StatusCallback,
    VALID_DANMAKU_MODES,
    VALID_DANMAKU_PROTOCOLS,
    default_danmaku_status,
    sanitize_danmaku_status,
)
from app.danmaku.bilibili_openlive import BilibiliOpenLiveAdapter
from app.stage.state import now_ms

_EVENT_FLAG_MAP: dict[EventType, str] = {
    EventType.DANMAKU: "handle_danmaku",
    EventType.GIFT: "handle_gift",
    EventType.SUPERCHAT: "handle_superchat",
    EventType.GUARD: "handle_guard",
    EventType.FOLLOW: "handle_follow",
    EventType.ENTER: "handle_enter",
}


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


def _parse_events_config(raw: Any) -> dict[str, Any]:
    cfg = raw if isinstance(raw, dict) else {}
    return {
        "handle_danmaku": bool(cfg.get("handle_danmaku", True)),
        "handle_gift": bool(cfg.get("handle_gift", True)),
        "handle_superchat": bool(cfg.get("handle_superchat", True)),
        "handle_guard": bool(cfg.get("handle_guard", True)),
        "handle_follow": bool(cfg.get("handle_follow", True)),
        "handle_enter": bool(cfg.get("handle_enter", True)),
        "enter_welcome_cooldown_sec": max(
            0.0,
            _safe_float(cfg.get("enter_welcome_cooldown_sec", 15.0), 15.0),
        ),
    }


class DanmakuManager:
    """Unified runtime manager coordinating sandbox mode, Bilibili Web, and OpenLive adapters."""

    def __init__(
        self,
        config: AppConfig,
        hub: ConnectionHub,
        *,
        on_event: EventCallback | None = None,
        web_adapter_factory: Callable[..., DanmakuAdapter] | None = None,
        openlive_adapter_factory: Callable[..., DanmakuAdapter] | None = None,
    ) -> None:
        self.config = config
        self.hub = hub
        self._on_event: EventCallback | None = on_event
        self._web_adapter_factory: Callable[..., DanmakuAdapter] = (
            web_adapter_factory or self._default_web_adapter_factory
        )
        self._openlive_adapter_factory: Callable[..., DanmakuAdapter] = (
            openlive_adapter_factory or self._default_openlive_adapter_factory
        )

        self._lock = asyncio.Lock()

        danmaku_cfg = config.danmaku if isinstance(config.danmaku, dict) else {}
        bili_cfg = danmaku_cfg.get("bilibili") if isinstance(danmaku_cfg.get("bilibili"), dict) else {}

        self._web_config: BilibiliWebConfig = BilibiliWebConfig.from_danmaku_config(danmaku_cfg)
        self._openlive_config: BilibiliOpenLiveConfig = BilibiliOpenLiveConfig.from_danmaku_config(
            danmaku_cfg
        )
        self._events_config: dict[str, Any] = _parse_events_config(danmaku_cfg.get("events"))

        raw_mode = str(danmaku_cfg.get("mode", DanmakuMode.SANDBOX.value) or DanmakuMode.SANDBOX.value).strip().lower()
        self._mode: str = raw_mode if raw_mode in VALID_DANMAKU_MODES else DanmakuMode.SANDBOX.value

        raw_proto = str(bili_cfg.get("connection", DanmakuProtocol.WEB.value) or DanmakuProtocol.WEB.value).strip().lower()
        self._bilibili_protocol: str = (
            raw_proto
            if raw_proto in (DanmakuProtocol.WEB.value, DanmakuProtocol.OPENLIVE.value)
            else DanmakuProtocol.WEB.value
        )

        self._adapter: DanmakuAdapter | None = None
        self._sandbox_received_count: int = 0
        self._sandbox_last_event_at: int | None = None
        self._sandbox_connected_at: int | None = (
            now_ms() if self._mode == DanmakuMode.SANDBOX.value else None
        )

        self._status: dict[str, Any] = sanitize_danmaku_status(default_danmaku_status(danmaku_cfg))

    @staticmethod
    def _default_web_adapter_factory(
        config: BilibiliWebConfig,
        *,
        on_event: EventCallback | None = None,
        on_status_change: StatusCallback | None = None,
        on_log: LogCallback | None = None,
    ) -> DanmakuAdapter:
        from app.danmaku.bilibili_web import BilibiliWebAdapter

        return BilibiliWebAdapter(
            config,
            on_event=on_event,
            on_status_change=on_status_change,
            on_log=on_log,
        )

    @staticmethod
    def _default_openlive_adapter_factory(
        config: BilibiliOpenLiveConfig,
        *,
        on_event: EventCallback | None = None,
        on_status_change: StatusCallback | None = None,
        on_log: LogCallback | None = None,
    ) -> DanmakuAdapter:
        return BilibiliOpenLiveAdapter(
            config,
            on_event=on_event,
            on_status_change=on_status_change,
            on_log=on_log,
        )

    def _redact_text(self, text: str | None) -> str | None:
        if text is None:
            return None
        redacted = str(text)
        for secret in (
            self._web_config.sessdata,
            self._openlive_config.access_key_secret,
            self._openlive_config.id_code,
            self._openlive_config.access_key_id,
        ):
            if secret:
                redacted = redacted.replace(secret, "***")
        return redacted

    def _sanitize_meta(self, meta: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(meta, dict) or not meta:
            return None
        cleaned: dict[str, Any] = {}
        for key, value in meta.items():
            if str(key).lower() in SENSITIVE_DANMAKU_KEYS:
                continue
            if isinstance(value, str):
                cleaned[key] = self._redact_text(value)
            elif isinstance(value, dict):
                cleaned[key] = self._sanitize_meta(value) or {}
            else:
                cleaned[key] = value
        return cleaned or None

    def _normalize_status(self, raw: dict[str, Any] | DanmakuStatus) -> dict[str, Any]:
        payload = raw.to_dict() if isinstance(raw, DanmakuStatus) else dict(raw)
        payload["has_sessdata"] = bool(self._web_config.sessdata)
        payload["has_openlive_credentials"] = self._openlive_config.has_credentials()
        if payload.get("last_error") is not None:
            payload["last_error"] = self._redact_text(str(payload["last_error"]))
        return sanitize_danmaku_status(payload)

    def _is_event_enabled(self, event_type: EventType) -> bool:
        flag = _EVENT_FLAG_MAP.get(event_type)
        if flag is None:
            return True
        return bool(self._events_config.get(flag, True))

    def set_event_callback(self, callback: EventCallback | None) -> None:
        self._on_event = callback

    def bind_hub_hooks(self) -> None:
        self.hub.set_danmaku_hooks(
            status_provider=self.get_status,
            on_connect=self._handle_ws_connect,
            on_disconnect=self._handle_ws_disconnect,
            on_mode=self._handle_ws_mode,
        )
        self.hub.set_danmaku_status(self.get_status())

    def get_status(self) -> dict[str, Any]:
        if self._adapter is not None and self._mode == DanmakuMode.BILIBILI.value:
            return self._normalize_status(self._adapter.get_status_dict())
        return self._normalize_status(self._status)

    def get_status_with_events(self) -> dict[str, Any]:
        status = self.get_status()
        status["events_config"] = dict(self._events_config)
        return status

    async def initialize(self) -> None:
        self.bind_hub_hooks()
        if self._mode == DanmakuMode.BILIBILI.value:
            should_auto_connect = (
                self._bilibili_protocol == DanmakuProtocol.WEB.value
                and self._web_config.room_id > 0
            ) or (
                self._bilibili_protocol == DanmakuProtocol.OPENLIVE.value
                and self._openlive_config.has_credentials()
            )
            if should_auto_connect:
                try:
                    await self.connect(
                        mode=DanmakuMode.BILIBILI.value,
                        protocol=self._bilibili_protocol,
                    )
                    return
                except Exception as exc:
                    safe_err = self._redact_text(str(exc)) or type(exc).__name__
                    self._status = self._normalize_status(
                        {
                            "mode": DanmakuMode.BILIBILI.value,
                            "protocol": self._bilibili_protocol,
                            "status": DanmakuConnectionState.DISCONNECTED.value,
                            "room_id": (
                                self._web_config.room_id
                                if self._bilibili_protocol == DanmakuProtocol.WEB.value
                                else 0
                            ),
                            "last_error": safe_err,
                        }
                    )
            else:
                self._status = self._normalize_status(
                    {
                        "mode": DanmakuMode.BILIBILI.value,
                        "protocol": self._bilibili_protocol,
                        "status": DanmakuConnectionState.DISCONNECTED.value,
                        "room_id": (
                            self._web_config.room_id
                            if self._bilibili_protocol == DanmakuProtocol.WEB.value
                            else 0
                        ),
                        "last_error": None,
                    }
                )
        self.hub.set_danmaku_status(self.get_status())
        await self.hub.broadcast_telemetry()

    async def _stop_active_adapter(self) -> None:
        adapter = self._adapter
        self._adapter = None
        if adapter is None:
            return
        try:
            await adapter.stop()
        except Exception:
            pass

    async def _handle_adapter_event(self, adapter: DanmakuAdapter, event: StreamEvent) -> Any:
        if adapter is not self._adapter:
            return None
        result: Any = None
        if self._is_event_enabled(event.event_type) and self._on_event is not None:
            res = self._on_event(event)
            result = await res if inspect.isawaitable(res) else res

        self._status = self._normalize_status(adapter.get_status_dict())
        self.hub.set_danmaku_status(self._status)
        preview = event.content[:80] if event.content else ""
        await self.hub.broadcast_log(
            "danmaku",
            f"[{event.event_type.value}] {event.username}: {preview}",
            meta={
                "event_id": event.event_id,
                "event_type": event.event_type.value,
                "platform": event.platform,
            },
        )
        await self.hub.broadcast_telemetry()
        return result

    async def _handle_adapter_status(
        self,
        adapter: DanmakuAdapter,
        status: DanmakuStatus,
    ) -> None:
        if adapter is not self._adapter:
            return
        self._status = self._normalize_status(status)
        self.hub.set_danmaku_status(self._status)
        await self.hub.broadcast_telemetry()

    async def _handle_adapter_log(
        self,
        adapter: DanmakuAdapter,
        level: str,
        message: str,
        meta: dict[str, Any] | None,
    ) -> None:
        if adapter is not self._adapter:
            return
        safe_message = self._redact_text(message) or ""
        safe_meta = self._sanitize_meta(meta)
        await self.hub.broadcast_log("danmaku", safe_message, level=level, meta=safe_meta)

    async def _handle_ws_connect(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self.connect(
            mode=payload.get("mode"),
            protocol=payload.get("protocol"),
            room_id=payload.get("room_id"),
            sessdata=payload.get("sessdata"),
            access_key_id=payload.get("access_key_id"),
            access_key_secret=payload.get("access_key_secret"),
            app_id=payload.get("app_id"),
            id_code=payload.get("id_code"),
        )

    async def _handle_ws_disconnect(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self.disconnect(
            switch_to_sandbox=bool(payload.get("switch_to_sandbox", False)),
            reason=str(payload.get("reason") or "ws_disconnect"),
        )

    async def _handle_ws_mode(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_mode = payload.get("mode")
        if raw_mode is not None and str(raw_mode).strip().lower() == DanmakuMode.SANDBOX.value:
            return await self.connect(mode=DanmakuMode.SANDBOX.value)
        return await self.connect(
            mode=raw_mode,
            protocol=payload.get("protocol"),
            room_id=payload.get("room_id"),
            sessdata=payload.get("sessdata"),
            access_key_id=payload.get("access_key_id"),
            access_key_secret=payload.get("access_key_secret"),
            app_id=payload.get("app_id"),
            id_code=payload.get("id_code"),
        )

    async def connect(
        self,
        *,
        mode: str | None = None,
        protocol: str | None = None,
        room_id: int | str | None = None,
        sessdata: str | None = None,
        access_key_id: str | None = None,
        access_key_secret: str | None = None,
        app_id: int | str | None = None,
        id_code: str | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            raw_mode = str(mode).strip().lower() if mode is not None and str(mode).strip() else None
            raw_proto = (
                str(protocol).strip().lower()
                if protocol is not None and str(protocol).strip()
                else None
            )

            if raw_mode is not None and raw_mode not in VALID_DANMAKU_MODES:
                return {
                    "ok": False,
                    "message": f"不支持的弹幕模式：{mode}",
                    "status": self.get_status(),
                }
            if raw_proto is not None and raw_proto not in VALID_DANMAKU_PROTOCOLS:
                return {
                    "ok": False,
                    "message": f"不支持的弹幕协议：{protocol}",
                    "status": self.get_status(),
                }

            # Resolve target mode & protocol
            if raw_mode is None:
                if raw_proto == DanmakuProtocol.SANDBOX.value:
                    target_mode = DanmakuMode.SANDBOX.value
                elif raw_proto in (DanmakuProtocol.WEB.value, DanmakuProtocol.OPENLIVE.value):
                    target_mode = DanmakuMode.BILIBILI.value
                elif any(
                    val is not None and str(val).strip() != ""
                    for val in (room_id, access_key_id, access_key_secret, app_id, id_code)
                ):
                    target_mode = DanmakuMode.BILIBILI.value
                else:
                    target_mode = self._mode
            else:
                target_mode = raw_mode

            if target_mode == DanmakuMode.SANDBOX.value:
                target_protocol = DanmakuProtocol.SANDBOX.value
            else:
                if raw_proto in (DanmakuProtocol.WEB.value, DanmakuProtocol.OPENLIVE.value):
                    target_protocol = raw_proto
                else:
                    target_protocol = self._bilibili_protocol

            # Apply in-memory runtime overrides without mutating config.yaml or config.danmaku
            if room_id is not None:
                parsed_room = max(0, _safe_int(room_id, 0))
                if target_protocol == DanmakuProtocol.WEB.value or parsed_room > 0:
                    self._web_config.room_id = parsed_room
            if sessdata is not None and str(sessdata).strip():
                self._web_config.sessdata = str(sessdata).strip()
            if access_key_id is not None and str(access_key_id).strip():
                self._openlive_config.access_key_id = str(access_key_id).strip()
            if access_key_secret is not None and str(access_key_secret).strip():
                self._openlive_config.access_key_secret = str(access_key_secret).strip()
            if app_id is not None:
                parsed_app_id = max(0, _safe_int(app_id, 0))
                if target_protocol == DanmakuProtocol.OPENLIVE.value or parsed_app_id > 0:
                    self._openlive_config.app_id = parsed_app_id
            if id_code is not None and str(id_code).strip():
                self._openlive_config.id_code = str(id_code).strip()

            await self._stop_active_adapter()

            if target_mode == DanmakuMode.SANDBOX.value:
                self._mode = DanmakuMode.SANDBOX.value
                self._sandbox_connected_at = now_ms()
                self._status = self._normalize_status(
                    {
                        "mode": DanmakuMode.SANDBOX.value,
                        "protocol": DanmakuProtocol.SANDBOX.value,
                        "status": DanmakuConnectionState.CONNECTED.value,
                        "room_id": self._web_config.room_id,
                        "real_room_id": None,
                        "received_count": self._sandbox_received_count,
                        "last_event_at": self._sandbox_last_event_at,
                        "last_error": None,
                        "connected_at": self._sandbox_connected_at,
                        "reconnect_attempts": 0,
                        "anchor_name": None,
                        "room_title": None,
                    }
                )
                self.hub.set_danmaku_status(self._status)
                await self.hub.broadcast_log("danmaku", "已切换至本地沙盒弹幕模式。")
                await self.hub.broadcast_telemetry()
                return {
                    "ok": True,
                    "message": "已切换至本地沙盒模式。",
                    "status": self.get_status(),
                }

            self._mode = DanmakuMode.BILIBILI.value
            self._bilibili_protocol = target_protocol

            if target_protocol == DanmakuProtocol.WEB.value:
                if self._web_config.room_id <= 0:
                    err_msg = "请先填写有效的 B站直播间号 (room_id)。"
                    self._status = self._normalize_status(
                        {
                            "mode": DanmakuMode.BILIBILI.value,
                            "protocol": DanmakuProtocol.WEB.value,
                            "status": DanmakuConnectionState.ERROR.value,
                            "room_id": 0,
                            "last_error": err_msg,
                        }
                    )
                    self.hub.set_danmaku_status(self._status)
                    await self.hub.broadcast_log("danmaku", err_msg, level="error")
                    await self.hub.broadcast_telemetry()
                    return {
                        "ok": False,
                        "message": err_msg,
                        "status": self.get_status(),
                    }

                web_cfg = replace(self._web_config)
                adapter_holder: list[DanmakuAdapter] = []

                async def _on_web_event(evt: StreamEvent) -> Any:
                    if adapter_holder:
                        return await self._handle_adapter_event(adapter_holder[0], evt)
                    return None

                async def _on_web_status(st: DanmakuStatus) -> None:
                    if adapter_holder:
                        await self._handle_adapter_status(adapter_holder[0], st)

                async def _on_web_log(lvl: str, msg: str, meta: dict[str, Any] | None) -> None:
                    if adapter_holder:
                        await self._handle_adapter_log(adapter_holder[0], lvl, msg, meta)

                try:
                    adapter = self._web_adapter_factory(
                        web_cfg,
                        on_event=_on_web_event,
                        on_status_change=_on_web_status,
                        on_log=_on_web_log,
                    )
                    adapter_holder.append(adapter)
                    self._adapter = adapter
                    await adapter.start()
                except Exception as exc:
                    self._adapter = None
                    safe_err = self._redact_text(str(exc)) or type(exc).__name__
                    self._status = self._normalize_status(
                        {
                            "mode": DanmakuMode.BILIBILI.value,
                            "protocol": DanmakuProtocol.WEB.value,
                            "status": DanmakuConnectionState.ERROR.value,
                            "room_id": web_cfg.room_id,
                            "last_error": safe_err,
                        }
                    )
                    self.hub.set_danmaku_status(self._status)
                    await self.hub.broadcast_log(
                        "danmaku",
                        f"B站 Web 弹幕启动失败：{safe_err}",
                        level="error",
                    )
                    await self.hub.broadcast_telemetry()
                    return {
                        "ok": False,
                        "message": safe_err,
                        "status": self.get_status(),
                    }

                self._status = self._normalize_status(adapter.get_status_dict())
                self.hub.set_danmaku_status(self._status)
                is_err = self._status["status"] == DanmakuConnectionState.ERROR.value
                msg = (
                    self._status.get("last_error") or "B站 Web 弹幕连接失败。"
                    if is_err
                    else f"已启动 B站 Web 弹幕连接（房间 {web_cfg.room_id}）。"
                )
                await self.hub.broadcast_log(
                    "danmaku",
                    msg,
                    level="error" if is_err else "info",
                    meta={"protocol": DanmakuProtocol.WEB.value, "room_id": web_cfg.room_id},
                )
                await self.hub.broadcast_telemetry()
                return {
                    "ok": not is_err,
                    "message": msg,
                    "status": self.get_status(),
                }

            # target_protocol == DanmakuProtocol.OPENLIVE.value
            ol_cfg = replace(self._openlive_config)
            missing = ol_cfg.missing_fields()
            if missing:
                err_msg = f"OpenLive 凭证不完整，缺少：{', '.join(missing)}"
                self._status = self._normalize_status(
                    {
                        "mode": DanmakuMode.BILIBILI.value,
                        "protocol": DanmakuProtocol.OPENLIVE.value,
                        "status": DanmakuConnectionState.ERROR.value,
                        "room_id": 0,
                        "last_error": err_msg,
                    }
                )
                self.hub.set_danmaku_status(self._status)
                await self.hub.broadcast_log(
                    "danmaku",
                    err_msg,
                    level="error",
                    meta={"missing_fields": missing},
                )
                await self.hub.broadcast_telemetry()
                return {
                    "ok": False,
                    "message": err_msg,
                    "status": self.get_status(),
                }

            adapter_holder = []

            async def _on_ol_event(evt: StreamEvent) -> Any:
                if adapter_holder:
                    return await self._handle_adapter_event(adapter_holder[0], evt)
                return None

            async def _on_ol_status(st: DanmakuStatus) -> None:
                if adapter_holder:
                    await self._handle_adapter_status(adapter_holder[0], st)

            async def _on_ol_log(lvl: str, msg: str, meta: dict[str, Any] | None) -> None:
                if adapter_holder:
                    await self._handle_adapter_log(adapter_holder[0], lvl, msg, meta)

            try:
                adapter = self._openlive_adapter_factory(
                    ol_cfg,
                    on_event=_on_ol_event,
                    on_status_change=_on_ol_status,
                    on_log=_on_ol_log,
                )
                adapter_holder.append(adapter)
                self._adapter = adapter
                await adapter.start()
            except Exception as exc:
                self._adapter = None
                safe_err = self._redact_text(str(exc)) or type(exc).__name__
                self._status = self._normalize_status(
                    {
                        "mode": DanmakuMode.BILIBILI.value,
                        "protocol": DanmakuProtocol.OPENLIVE.value,
                        "status": DanmakuConnectionState.ERROR.value,
                        "room_id": 0,
                        "last_error": safe_err,
                    }
                )
                self.hub.set_danmaku_status(self._status)
                await self.hub.broadcast_log(
                    "danmaku",
                    f"B站 OpenLive 启动失败：{safe_err}",
                    level="error",
                )
                await self.hub.broadcast_telemetry()
                return {
                    "ok": False,
                    "message": safe_err,
                    "status": self.get_status(),
                }

            self._status = self._normalize_status(adapter.get_status_dict())
            self.hub.set_danmaku_status(self._status)
            is_err = self._status["status"] == DanmakuConnectionState.ERROR.value
            msg = (
                self._status.get("last_error") or "B站 OpenLive 连接失败。"
                if is_err
                else "已启动 B站 OpenLive 弹幕连接。"
            )
            await self.hub.broadcast_log(
                "danmaku",
                msg,
                level="error" if is_err else "info",
                meta={"protocol": DanmakuProtocol.OPENLIVE.value},
            )
            await self.hub.broadcast_telemetry()
            return {
                "ok": not is_err,
                "message": msg,
                "status": self.get_status(),
            }

    async def disconnect(
        self,
        *,
        switch_to_sandbox: bool = False,
        reason: str = "manual",
    ) -> dict[str, Any]:
        async with self._lock:
            await self._stop_active_adapter()

            if switch_to_sandbox:
                self._mode = DanmakuMode.SANDBOX.value
                self._sandbox_connected_at = now_ms()
                self._status = self._normalize_status(
                    {
                        "mode": DanmakuMode.SANDBOX.value,
                        "protocol": DanmakuProtocol.SANDBOX.value,
                        "status": DanmakuConnectionState.CONNECTED.value,
                        "room_id": self._web_config.room_id,
                        "real_room_id": None,
                        "received_count": self._sandbox_received_count,
                        "last_event_at": self._sandbox_last_event_at,
                        "last_error": None,
                        "connected_at": self._sandbox_connected_at,
                        "reconnect_attempts": 0,
                        "anchor_name": None,
                        "room_title": None,
                    }
                )
                msg = f"已断开实时弹幕并切换回本地沙盒模式（原因：{reason}）。"
            else:
                protocol = (
                    DanmakuProtocol.SANDBOX.value
                    if self._mode == DanmakuMode.SANDBOX.value
                    else self._bilibili_protocol
                )
                self._status = self._normalize_status(
                    {
                        "mode": self._mode,
                        "protocol": protocol,
                        "status": DanmakuConnectionState.DISCONNECTED.value,
                        "room_id": (
                            self._web_config.room_id
                            if protocol in (DanmakuProtocol.WEB.value, DanmakuProtocol.SANDBOX.value)
                            else self._status.get("room_id", 0)
                        ),
                        "real_room_id": None,
                        "received_count": self._status.get("received_count", 0),
                        "last_event_at": self._status.get("last_event_at"),
                        "last_error": None,
                        "connected_at": None,
                        "reconnect_attempts": 0,
                        "anchor_name": None,
                        "room_title": None,
                    }
                )
                msg = f"已断开弹幕连接（原因：{reason}）。"

            self.hub.set_danmaku_status(self._status)
            await self.hub.broadcast_log("danmaku", msg, meta={"reason": reason})
            await self.hub.broadcast_telemetry()
            return {
                "ok": True,
                "message": msg,
                "status": self.get_status(),
            }

    async def record_sandbox_event(self, event: StreamEvent) -> None:
        del event
        if self._mode != DanmakuMode.SANDBOX.value:
            return
        self._sandbox_received_count += 1
        self._sandbox_last_event_at = now_ms()
        self._status = self._normalize_status(
            {
                **self._status,
                "mode": DanmakuMode.SANDBOX.value,
                "protocol": DanmakuProtocol.SANDBOX.value,
                "received_count": self._sandbox_received_count,
                "last_event_at": self._sandbox_last_event_at,
            }
        )
        self.hub.set_danmaku_status(self._status)
        await self.hub.broadcast_telemetry()

    async def close(self) -> None:
        async with self._lock:
            await self._stop_active_adapter()
            if self._mode == DanmakuMode.BILIBILI.value:
                self._status = self._normalize_status(
                    {
                        **self._status,
                        "status": DanmakuConnectionState.DISCONNECTED.value,
                        "connected_at": None,
                        "reconnect_attempts": 0,
                    }
                )
                self.hub.set_danmaku_status(self._status)
