from __future__ import annotations

import inspect
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket

from app.brain.events import (
    RuntimeState,
    StreamEvent,
    VALID_POWER_ACTIONS,
    default_budget_snapshot,
)
from app.danmaku.base import default_danmaku_status, sanitize_danmaku_status
from app.stage.state import StageState, VALID_VISION_MODES, default_vision_state, now_ms

SpeechCallback = Callable[[str], Awaitable[None] | None]
TtsStatusProvider = Callable[[], dict[str, Any]]
BrainStatusProvider = Callable[[], dict[str, Any]]
DanmakuStatusProvider = Callable[[], dict[str, Any]]
DanmakuControlCallback = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]
VisionStatusProvider = Callable[[], dict[str, Any]]
VisionControlCallback = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]
PowerCallback = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]
DirectorCommandCallback = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]
SandboxEmitCallback = Callable[[StreamEvent], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]


def make_envelope(msg_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": msg_type,
        "ts": now_ms(),
        "payload": payload if payload is not None else {},
    }


async def _invoke_callback(cb: SpeechCallback | None, arg: str) -> None:
    if cb is None:
        return
    res = cb(arg)
    if inspect.isawaitable(res):
        await res


async def _invoke_async_hook(cb: Callable[..., Any] | None, *args: Any) -> Any:
    if cb is None:
        return None
    res = cb(*args)
    if inspect.isawaitable(res):
        return await res
    return res


class ConnectionHub:
    """In-memory WebSocket hub coordinating /ws/stage and /ws/control clients."""

    def __init__(self, stage_state: StageState) -> None:
        self.state = stage_state
        self.stage_clients: set[WebSocket] = set()
        self.control_clients: set[WebSocket] = set()

        # Phase 2 TTS telemetry defaults (can be overridden dynamically via set_tts_hooks/set_tts_status)
        self.tts_engine: str = "gpt_sovits"
        self.tts_fallback_active: bool = False
        self.tts_queue_size: int = 0
        self.tts_last_error: str | None = None

        self._tts_status_provider: TtsStatusProvider | None = None
        self._on_speech_started: SpeechCallback | None = None
        self._on_speech_finished: SpeechCallback | None = None
        self._on_speech_interrupt: SpeechCallback | None = None

        # Additional non-exclusive speech listeners (e.g., BrainOrchestrator dead-air tracker)
        self._speech_started_listeners: list[SpeechCallback] = []
        self._speech_finished_listeners: list[SpeechCallback] = []
        self._speech_interrupt_listeners: list[SpeechCallback] = []

        # Phase 3 autonomous brain telemetry defaults & hooks
        self.runtime_state: str = RuntimeState.STOPPED.value
        self.budget_snapshot: dict[str, Any] = default_budget_snapshot()
        self.safety_blocked_count: int = 0
        self.memory_viewer_count: int = 0
        self.last_director_action: dict[str, Any] | None = None
        self.event_queue_size: int = 0
        self.brain_mock_mode: bool = False
        self.brain_last_error: str | None = None

        self._brain_status_provider: BrainStatusProvider | None = None
        self._on_power: PowerCallback | None = None
        self._on_director_command: DirectorCommandCallback | None = None
        self._on_sandbox_emit: SandboxEmitCallback | None = None

        # Phase 4 danmaku telemetry defaults & hooks
        self.danmaku_status: dict[str, Any] = default_danmaku_status()
        self._danmaku_status_provider: DanmakuStatusProvider | None = None
        self._on_danmaku_connect: DanmakuControlCallback | None = None
        self._on_danmaku_disconnect: DanmakuControlCallback | None = None
        self._on_danmaku_mode: DanmakuControlCallback | None = None

        # Phase 5 vision telemetry defaults & hooks
        self.vision_status: dict[str, Any] = default_vision_state()
        self._vision_status_provider: VisionStatusProvider | None = None
        self._on_vision_configure: VisionControlCallback | None = None
        self._on_vision_snapshot: VisionControlCallback | None = None

    def set_tts_status(
        self,
        *,
        engine: str | None = None,
        fallback_active: bool | None = None,
        queue_size: int | None = None,
        last_error: str | None = None,
    ) -> None:
        if engine is not None:
            self.tts_engine = engine
        if fallback_active is not None:
            self.tts_fallback_active = bool(fallback_active)
        if queue_size is not None:
            self.tts_queue_size = max(0, int(queue_size))
        self.tts_last_error = last_error

    def set_tts_hooks(
        self,
        *,
        status_provider: TtsStatusProvider | None = None,
        on_speech_started: SpeechCallback | None = None,
        on_speech_finished: SpeechCallback | None = None,
        on_speech_interrupt: SpeechCallback | None = None,
    ) -> None:
        self._tts_status_provider = status_provider
        self._on_speech_started = on_speech_started
        self._on_speech_finished = on_speech_finished
        self._on_speech_interrupt = on_speech_interrupt

    def add_speech_listeners(
        self,
        *,
        on_speech_started: SpeechCallback | None = None,
        on_speech_finished: SpeechCallback | None = None,
        on_speech_interrupt: SpeechCallback | None = None,
    ) -> None:
        """Register additional speech lifecycle listeners without replacing TTS hooks."""
        if on_speech_started is not None and on_speech_started not in self._speech_started_listeners:
            self._speech_started_listeners.append(on_speech_started)
        if on_speech_finished is not None and on_speech_finished not in self._speech_finished_listeners:
            self._speech_finished_listeners.append(on_speech_finished)
        if on_speech_interrupt is not None and on_speech_interrupt not in self._speech_interrupt_listeners:
            self._speech_interrupt_listeners.append(on_speech_interrupt)

    def set_brain_status(
        self,
        *,
        runtime_state: str | None = None,
        budget: dict[str, Any] | None = None,
        safety_blocked_count: int | None = None,
        memory_viewer_count: int | None = None,
        last_director_action: dict[str, Any] | None = None,
        event_queue_size: int | None = None,
        brain_mock_mode: bool | None = None,
        brain_last_error: str | None = None,
    ) -> None:
        if runtime_state is not None:
            self.runtime_state = RuntimeState(str(runtime_state)).value
        if budget is not None:
            self.budget_snapshot = budget
        if safety_blocked_count is not None:
            self.safety_blocked_count = max(0, int(safety_blocked_count))
        if memory_viewer_count is not None:
            self.memory_viewer_count = max(0, int(memory_viewer_count))
        if last_director_action is not None:
            self.last_director_action = dict(last_director_action)
        if event_queue_size is not None:
            self.event_queue_size = max(0, int(event_queue_size))
        if brain_mock_mode is not None:
            self.brain_mock_mode = bool(brain_mock_mode)
        self.brain_last_error = brain_last_error

    def set_brain_hooks(
        self,
        *,
        status_provider: BrainStatusProvider | None = None,
        on_power: PowerCallback | None = None,
        on_director_command: DirectorCommandCallback | None = None,
        on_sandbox_emit: SandboxEmitCallback | None = None,
    ) -> None:
        self._brain_status_provider = status_provider
        self._on_power = on_power
        self._on_director_command = on_director_command
        self._on_sandbox_emit = on_sandbox_emit

    def set_danmaku_status(self, status: dict[str, Any]) -> None:
        self.danmaku_status = sanitize_danmaku_status(status, fallback=self.danmaku_status)

    def set_danmaku_hooks(
        self,
        *,
        status_provider: DanmakuStatusProvider | None = None,
        on_connect: DanmakuControlCallback | None = None,
        on_disconnect: DanmakuControlCallback | None = None,
        on_mode: DanmakuControlCallback | None = None,
    ) -> None:
        self._danmaku_status_provider = status_provider
        self._on_danmaku_connect = on_connect
        self._on_danmaku_disconnect = on_disconnect
        self._on_danmaku_mode = on_mode

    def set_vision_status(self, status: dict[str, Any]) -> None:
        merged = default_vision_state()
        merged.update(self.vision_status)
        if isinstance(status, dict):
            for key in merged:
                if key in status:
                    merged[key] = status[key]
        self.vision_status = merged

    def set_vision_hooks(
        self,
        *,
        status_provider: VisionStatusProvider | None = None,
        on_configure: VisionControlCallback | None = None,
        on_snapshot: VisionControlCallback | None = None,
    ) -> None:
        self._vision_status_provider = status_provider
        self._on_vision_configure = on_configure
        self._on_vision_snapshot = on_snapshot

    async def connect_stage(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.stage_clients.add(websocket)
        await self._safe_send(websocket, make_envelope("stage.snapshot", self.state.to_snapshot()))
        await self.broadcast_telemetry()
        await self.broadcast_log("stage", "Stage client connected.")

    async def disconnect_stage(self, websocket: WebSocket) -> None:
        self.stage_clients.discard(websocket)
        await self.broadcast_telemetry()
        await self.broadcast_log("stage", "Stage client disconnected.")

    async def connect_control(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.control_clients.add(websocket)
        await self._safe_send(websocket, make_envelope("stage.snapshot", self.state.to_snapshot()))
        await self._safe_send(websocket, make_envelope("control.telemetry", self.build_telemetry()))

    async def disconnect_control(self, websocket: WebSocket) -> None:
        self.control_clients.discard(websocket)

    def _resolve_tts_telemetry(self) -> dict[str, Any]:
        if self._tts_status_provider is not None:
            try:
                raw = self._tts_status_provider()
                if isinstance(raw, dict):
                    return {
                        "tts_engine": str(raw.get("active_engine", raw.get("tts_engine", self.tts_engine))),
                        "tts_fallback_active": bool(
                            raw.get("fallback_active", raw.get("tts_fallback_active", self.tts_fallback_active))
                        ),
                        "tts_queue_size": max(
                            0, int(raw.get("queue_size", raw.get("tts_queue_size", self.tts_queue_size)))
                        ),
                        "tts_last_error": raw.get("last_error", raw.get("tts_last_error", self.tts_last_error)),
                    }
            except Exception:
                pass
        return {
            "tts_engine": self.tts_engine,
            "tts_fallback_active": self.tts_fallback_active,
            "tts_queue_size": self.tts_queue_size,
            "tts_last_error": self.tts_last_error,
        }

    def _resolve_brain_telemetry(self) -> dict[str, Any]:
        if self._brain_status_provider is not None:
            try:
                raw = self._brain_status_provider()
                if isinstance(raw, dict):
                    return {
                        "runtime_state": str(raw.get("runtime_state", self.runtime_state)),
                        "budget": raw.get("budget") if isinstance(raw.get("budget"), dict) else self.budget_snapshot,
                        "safety_blocked_count": max(
                            0, int(raw.get("safety_blocked_count", self.safety_blocked_count))
                        ),
                        "memory_viewer_count": max(
                            0, int(raw.get("memory_viewer_count", self.memory_viewer_count))
                        ),
                        "last_director_action": raw.get("last_director_action", self.last_director_action),
                        "event_queue_size": max(
                            0, int(raw.get("event_queue_size", self.event_queue_size))
                        ),
                        "brain_mock_mode": bool(
                            raw.get("mock_mode", raw.get("brain_mock_mode", self.brain_mock_mode))
                        ),
                        "brain_last_error": raw.get(
                            "last_error", raw.get("brain_last_error", self.brain_last_error)
                        ),
                    }
            except Exception:
                pass
        return {
            "runtime_state": self.runtime_state,
            "budget": self.budget_snapshot,
            "safety_blocked_count": self.safety_blocked_count,
            "memory_viewer_count": self.memory_viewer_count,
            "last_director_action": self.last_director_action,
            "event_queue_size": self.event_queue_size,
            "brain_mock_mode": self.brain_mock_mode,
            "brain_last_error": self.brain_last_error,
        }

    def _resolve_danmaku_telemetry(self) -> dict[str, Any]:
        if self._danmaku_status_provider is not None:
            try:
                raw = self._danmaku_status_provider()
                if isinstance(raw, dict):
                    return sanitize_danmaku_status(raw, fallback=self.danmaku_status)
            except Exception:
                pass
        return sanitize_danmaku_status(self.danmaku_status)

    def _resolve_vision_telemetry(self) -> dict[str, Any]:
        merged = default_vision_state()
        merged.update(self.vision_status)
        if isinstance(self.state.vision, dict):
            for key in merged:
                if key in self.state.vision:
                    merged[key] = self.state.vision[key]
        if self._vision_status_provider is not None:
            try:
                raw = self._vision_status_provider()
                if isinstance(raw, dict):
                    for key in merged:
                        if key in raw:
                            merged[key] = raw[key]
            except Exception:
                pass
        return merged

    def build_telemetry(self) -> dict[str, Any]:
        tts_info = self._resolve_tts_telemetry()
        brain_info = self._resolve_brain_telemetry()
        danmaku_info = self._resolve_danmaku_telemetry()
        vision_info = self._resolve_vision_telemetry()
        return {
            "stage_clients": len(self.stage_clients),
            "control_clients": len(self.control_clients),
            "expression": self.state.expression,
            "camera": dict(self.state.camera),
            "transparent": self.state.transparent,
            "lip_sync_mode": self.state.lip_sync_mode,
            "speaking": self.state.speaking,
            "active_utterance_id": self.state.active_utterance_id,
            "tts_engine": tts_info["tts_engine"],
            "tts_fallback_active": tts_info["tts_fallback_active"],
            "tts_queue_size": tts_info["tts_queue_size"],
            "tts_last_error": tts_info["tts_last_error"],
            "runtime_state": brain_info["runtime_state"],
            "budget": brain_info["budget"],
            "safety_blocked_count": brain_info["safety_blocked_count"],
            "memory_viewer_count": brain_info["memory_viewer_count"],
            "last_director_action": brain_info["last_director_action"],
            "event_queue_size": brain_info["event_queue_size"],
            "brain_mock_mode": brain_info["brain_mock_mode"],
            "brain_last_error": brain_info["brain_last_error"],
            "danmaku": danmaku_info,
            "vision": vision_info,
            "phase": "phase5_vision_projection",
        }

    async def _safe_send(self, websocket: WebSocket, message: dict[str, Any]) -> bool:
        try:
            await websocket.send_json(message)
            return True
        except Exception:
            return False

    async def _broadcast(self, targets: set[WebSocket], message: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for ws in list(targets):
            ok = await self._safe_send(ws, message)
            if not ok:
                stale.append(ws)
        for ws in stale:
            targets.discard(ws)

    async def broadcast_stage(self, msg_type: str, payload: dict[str, Any]) -> None:
        await self._broadcast(self.stage_clients, make_envelope(msg_type, payload))

    async def broadcast_control(self, msg_type: str, payload: dict[str, Any]) -> None:
        await self._broadcast(self.control_clients, make_envelope(msg_type, payload))

    async def broadcast_snapshot_to_all(self) -> None:
        snapshot = self.state.to_snapshot()
        await self.broadcast_stage("stage.snapshot", snapshot)
        await self.broadcast_control("stage.snapshot", snapshot)

    async def broadcast_telemetry(self) -> None:
        await self.broadcast_control("control.telemetry", self.build_telemetry())

    async def broadcast_log(
        self,
        source: str,
        message: str,
        *,
        level: str = "info",
        meta: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "source": source,
            "level": level,
            "message": message,
        }
        if meta:
            payload["meta"] = meta
        await self.broadcast_control("control.log", payload)

    async def enqueue_speech(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate and dispatch a speech.enqueue utterance to all connected stage clients."""
        audio_url = str(payload.get("audio_url", "")).strip()
        if not audio_url:
            raise ValueError("speech.enqueue requires non-empty 'audio_url'.")
        utterance_id = str(payload.get("utterance_id") or f"utt_{uuid.uuid4().hex[:8]}")
        speech_payload: dict[str, Any] = {
            "utterance_id": utterance_id,
            "text": str(payload.get("text", "")),
            "expression": payload.get("expression"),
            "motion": payload.get("motion"),
            "audio_url": audio_url,
        }
        if payload.get("duration_ms") is not None:
            speech_payload["duration_ms"] = int(payload["duration_ms"])
        if isinstance(payload.get("reply_to"), dict):
            speech_payload["reply_to"] = {
                "user": str(payload["reply_to"].get("user", "")),
                "text": str(payload["reply_to"].get("text", "")),
            }
        if payload.get("engine") is not None:
            speech_payload["engine"] = str(payload["engine"])
        if payload.get("fallback_active") is not None:
            speech_payload["fallback_active"] = bool(payload["fallback_active"])

        if speech_payload["expression"]:
            self.state.set_expression(str(speech_payload["expression"]))

        await self.broadcast_stage("speech.enqueue", speech_payload)
        await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
        await self.broadcast_telemetry()
        await self.broadcast_log("speech", f"Enqueued audio -> {audio_url}", meta={"utterance_id": utterance_id})
        return speech_payload

    async def interrupt_speech(self, reason: str = "speech.interrupt") -> None:
        """Notify TTS queue hooks and immediately stop stage speech playback."""
        await _invoke_callback(self._on_speech_interrupt, reason)
        for listener in list(self._speech_interrupt_listeners):
            await _invoke_callback(listener, reason)
        self.state.set_speaking(False, None)
        await self.broadcast_stage("speech.interrupt", {"reason": reason})
        await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
        await self.broadcast_telemetry()
        await self.broadcast_log("speech", f"Interrupted / muted stage audio ({reason}).")

    async def broadcast_vision_frame(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate, sync lightweight metadata to StageState, and push a stage.vision_frame to /ws/stage."""
        raw_mode = str(payload.get("mode", self.state.vision.get("mode", "projection"))).strip().lower()
        if raw_mode not in VALID_VISION_MODES:
            raise ValueError(
                f"Invalid vision frame mode '{raw_mode}'. Expected one of {VALID_VISION_MODES}."
            )
        visible = False if raw_mode == "transparent" else bool(payload.get("visible", False))
        image_b64 = str(payload.get("image_b64", "") or "")
        mime_type = str(payload.get("mime_type", "image/jpeg") or "image/jpeg")
        width = max(0, int(payload.get("width", 0) or 0))
        height = max(0, int(payload.get("height", 0) or 0))
        target_label = str(
            payload.get("target_label", self.state.vision.get("target_label", "")) or ""
        )[:200]
        last_diff = round(
            max(0.0, min(1.0, float(payload.get("last_diff", self.state.vision.get("last_diff", 0.0)) or 0.0))),
            4,
        )
        last_observation = str(
            payload.get("last_observation", self.state.vision.get("last_observation", "")) or ""
        )[:1000]
        frame_at = int(payload.get("frame_at") or now_ms())

        self.state.set_vision(
            visible=visible,
            mode=raw_mode,
            target_label=target_label,
            last_diff=last_diff,
            last_observation=last_observation,
            last_frame_at=frame_at if (visible and image_b64) else self.state.vision.get("last_frame_at"),
            frame_width=width,
            frame_height=height,
        )

        frame_payload: dict[str, Any] = {
            "visible": visible,
            "mode": raw_mode,
            "image_b64": image_b64 if visible else "",
            "mime_type": mime_type,
            "width": width,
            "height": height,
            "target_label": target_label,
            "last_diff": last_diff,
            "last_observation": last_observation,
            "frame_at": frame_at,
        }
        await self.broadcast_stage("stage.vision_frame", frame_payload)
        return frame_payload

    async def apply_stage_command(self, msg_type: str, payload: dict[str, Any]) -> None:
        """Public entry point for internal tools (e.g., DirectorToolExecutor) to mutate and broadcast stage state."""
        await self._dispatch_stage_command(msg_type, payload, sender=None)

    async def handle_stage_message(self, websocket: WebSocket, data: dict[str, Any]) -> None:
        msg_type = str(data.get("type", ""))
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

        if msg_type == "ping":
            await self._safe_send(websocket, make_envelope("pong", {"ts": now_ms()}))
            return

        if msg_type == "stage.request_snapshot":
            await self._safe_send(websocket, make_envelope("stage.snapshot", self.state.to_snapshot()))
            return

        if msg_type == "stage.ready":
            await self.broadcast_log("stage", "Live2D model loaded and ready.", meta=payload)
            await self.broadcast_telemetry()
            return

        if msg_type == "speech.started":
            utterance_id = str(payload.get("utterance_id") or "")
            self.state.set_speaking(True, utterance_id or None)
            await _invoke_callback(self._on_speech_started, utterance_id)
            for listener in list(self._speech_started_listeners):
                await _invoke_callback(listener, utterance_id)
            await self.broadcast_telemetry()
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("speech", f"Playback started ({utterance_id or 'test'})")
            return

        if msg_type == "speech.finished":
            utterance_id = str(payload.get("utterance_id") or "")
            self.state.set_speaking(False, None)
            await _invoke_callback(self._on_speech_finished, utterance_id)
            for listener in list(self._speech_finished_listeners):
                await _invoke_callback(listener, utterance_id)
            await self.broadcast_telemetry()
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("speech", f"Playback finished ({utterance_id or 'test'})")
            return

    async def handle_control_message(self, websocket: WebSocket, data: dict[str, Any]) -> None:
        msg_type = str(data.get("type", ""))
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

        if msg_type == "ping":
            await self._safe_send(websocket, make_envelope("pong", {"ts": now_ms()}))
            return

        if msg_type == "stage.request_snapshot":
            await self._safe_send(websocket, make_envelope("stage.snapshot", self.state.to_snapshot()))
            await self._safe_send(websocket, make_envelope("control.telemetry", self.build_telemetry()))
            return

        # Allow control.manual_stage envelope wrapper as specified in ARCHITECTURE.md §3.2
        if msg_type == "control.manual_stage":
            action = str(payload.get("action", ""))
            action_map = {
                "expression": "live2d.expression",
                "motion": "live2d.motion",
                "camera": "live2d.camera",
                "gaze": "live2d.gaze",
                "transparent": "stage.transparent",
                "lip_sync_mode": "live2d.lip_sync_mode",
                "speech_enqueue": "speech.enqueue",
                "speech_interrupt": "speech.interrupt",
                "scene": "stage.scene",
                "lighting": "stage.lighting",
                "particles": "stage.particles",
                "whiteboard": "stage.whiteboard",
                "bgm": "stage.bgm",
                "sfx": "stage.sfx",
                "gift_fx": "stage.gift_fx",
                "vision": "stage.vision",
                "vision_frame": "stage.vision_frame",
            }
            mapped = action_map.get(action)
            if not mapped:
                await self._safe_send(
                    websocket,
                    make_envelope("control.error", {"message": f"Unsupported manual_stage action: {action}"}),
                )
                return
            msg_type = mapped

        try:
            await self._dispatch_stage_command(msg_type, payload, websocket)
        except ValueError as exc:
            await self._safe_send(
                websocket,
                make_envelope("control.error", {"message": str(exc), "source_type": msg_type}),
            )

    async def _dispatch_stage_command(
        self,
        msg_type: str,
        payload: dict[str, Any],
        sender: WebSocket | None = None,
    ) -> None:
        if msg_type == "live2d.expression":
            expr = str(payload.get("expression", ""))
            result = self.state.set_expression(expr)
            await self.broadcast_stage("live2d.expression", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_telemetry()
            await self.broadcast_log("live2d", f"Expression -> {expr}")
            return

        if msg_type == "live2d.motion":
            motion = str(payload.get("motion", ""))
            result = self.state.record_motion(
                motion,
                intensity=float(payload.get("intensity", 1.0)),
                duration_ms=int(payload["duration_ms"]) if payload.get("duration_ms") is not None else None,
            )
            await self.broadcast_stage("live2d.motion", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("live2d", f"Motion triggered -> {motion}")
            return

        if msg_type == "live2d.camera":
            result = self.state.set_camera(
                preset=str(payload["preset"]) if payload.get("preset") is not None else None,
                scale=float(payload["scale"]) if payload.get("scale") is not None else None,
                x=float(payload["x"]) if payload.get("x") is not None else None,
                y=float(payload["y"]) if payload.get("y") is not None else None,
                duration_ms=int(payload["duration_ms"]) if payload.get("duration_ms") is not None else None,
            )
            await self.broadcast_stage("live2d.camera", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_telemetry()
            await self.broadcast_log("live2d", f"Camera -> {result.get('preset', 'custom')}")
            return

        if msg_type == "live2d.gaze":
            result = self.state.set_gaze(
                target=str(payload.get("target", "auto")),
                x=float(payload["x"]) if payload.get("x") is not None else None,
                y=float(payload["y"]) if payload.get("y") is not None else None,
            )
            await self.broadcast_stage("live2d.gaze", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("live2d", f"Gaze -> {result['target']}")
            return

        if msg_type == "stage.transparent":
            raw_flag = payload.get("transparent", payload.get("enabled"))
            if raw_flag is None:
                raise ValueError("Missing boolean field 'transparent' in stage.transparent payload.")
            result = self.state.set_transparent(bool(raw_flag))
            await self.broadcast_stage("stage.transparent", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_telemetry()
            await self.broadcast_log("stage", f"Transparent mode -> {result['transparent']}")
            return

        if msg_type == "live2d.lip_sync_mode":
            mode = str(payload.get("mode", ""))
            result = self.state.set_lip_sync_mode(mode)
            await self.broadcast_stage("live2d.lip_sync_mode", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_telemetry()
            await self.broadcast_log("live2d", f"Lip-sync mode -> {mode}")
            return

        if msg_type == "stage.scene":
            theme_id = str(payload["theme_id"]) if payload.get("theme_id") is not None else None
            if "asset_name" in payload:
                result = self.state.set_scene(theme_id=theme_id, asset_name=payload.get("asset_name"))
            else:
                result = self.state.set_scene(theme_id=theme_id)
            await self.broadcast_stage("stage.scene", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log(
                "stage",
                f"Scene -> {result['asset_name'] or result['theme_id']}",
                meta=result,
            )
            return

        if msg_type == "stage.lighting":
            result = self.state.set_lighting(
                tint_hex=str(payload["tint_hex"]) if payload.get("tint_hex") is not None else None,
                intensity=float(payload["intensity"]) if payload.get("intensity") is not None else None,
                mood=str(payload["mood"]) if payload.get("mood") is not None else None,
            )
            await self.broadcast_stage("stage.lighting", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log(
                "stage",
                f"Lighting -> {result['mood']} ({result['tint_hex']} @ {result['intensity']:.2f})",
            )
            return

        if msg_type == "stage.particles":
            result = self.state.set_particles(
                preset=str(payload["preset"]) if payload.get("preset") is not None else None,
                density=float(payload["density"]) if payload.get("density") is not None else None,
            )
            await self.broadcast_stage("stage.particles", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log(
                "stage",
                f"Particles -> {result['preset']} (density={result['density']:.2f})",
            )
            return

        if msg_type == "stage.whiteboard":
            result = self.state.set_whiteboard(
                visible=bool(payload["visible"]) if "visible" in payload and payload["visible"] is not None else None,
                title=str(payload["title"]) if payload.get("title") is not None else None,
                bullets=payload["bullets"] if "bullets" in payload and payload["bullets"] is not None else None,
                footer=str(payload["footer"]) if payload.get("footer") is not None else None,
                clear=bool(payload.get("clear", False)),
            )
            await self.broadcast_stage("stage.whiteboard", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log(
                "stage",
                f"Whiteboard -> {'visible' if result['visible'] else 'hidden'} ({result['title'] or 'empty'})",
            )
            return

        if msg_type == "stage.bgm":
            result = self.state.set_bgm(
                track_name=str(payload["track_name"]) if payload.get("track_name") is not None else None,
                volume=float(payload["volume"]) if payload.get("volume") is not None else None,
            )
            await self.broadcast_stage("stage.bgm", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log(
                "audio",
                f"BGM -> {result['track_name']} (vol={result['volume']:.2f})",
            )
            return

        if msg_type == "stage.sfx":
            sfx_name = str(payload.get("sfx_name", ""))
            result = self.state.record_sfx(
                sfx_name,
                volume=float(payload.get("volume", 0.8)),
            )
            await self.broadcast_stage("stage.sfx", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("audio", f"SFX triggered -> {result['sfx_name']}")
            return

        if msg_type == "stage.gift_fx":
            result = self.state.record_gift_fx(
                user=str(payload.get("user", "")),
                gift_name=str(payload.get("gift_name", "")),
                count=int(payload.get("count", 1)),
                tier=str(payload.get("tier", "small")),
                message=str(payload.get("message", "")),
            )
            await self.broadcast_stage("stage.gift_fx", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log(
                "stage",
                f"Gift FX -> {result['user']} x{result['count']} {result['gift_name']} ({result['tier']})",
            )
            return

        if msg_type == "speech.enqueue":
            await self.enqueue_speech(payload)
            return

        if msg_type in ("speech.interrupt", "control.emergency_mute"):
            await self.interrupt_speech(reason=msg_type)
            return

        if msg_type == "control.power":
            action = str(payload.get("action", "")).strip().lower()
            if action not in VALID_POWER_ACTIONS:
                raise ValueError(
                    f"Invalid control.power action '{action}'. Expected one of {VALID_POWER_ACTIONS}."
                )
            if self._on_power is not None:
                await _invoke_async_hook(self._on_power, action, payload)
            else:
                fallback_state_map = {
                    "start": RuntimeState.RUNNING.value,
                    "resume": RuntimeState.RUNNING.value,
                    "pause": RuntimeState.PAUSED.value,
                    "stop": RuntimeState.STOPPED.value,
                }
                self.runtime_state = fallback_state_map[action]
            await self.broadcast_telemetry()
            await self.broadcast_log("brain", f"Power command -> {action}")
            return

        if msg_type == "control.director_command":
            command = str(
                payload.get("command", payload.get("instruction", payload.get("text", "")))
            ).strip()
            if not command:
                raise ValueError("control.director_command requires non-empty 'command' or 'instruction'.")
            if self._on_director_command is not None:
                await _invoke_async_hook(self._on_director_command, command, payload)
            await self.broadcast_telemetry()
            await self.broadcast_log("director", f"Director command -> {command[:120]}")
            return

        if msg_type == "sandbox.emit":
            event = StreamEvent.from_dict(payload)
            if self._on_sandbox_emit is not None:
                await _invoke_async_hook(self._on_sandbox_emit, event)
            await self.broadcast_telemetry()
            await self.broadcast_log(
                "sandbox",
                f"Sandbox emit [{event.event_type.value}] {event.username}: {event.content[:80]}",
                meta={"event_id": event.event_id, "event_type": event.event_type.value},
            )
            return

        if msg_type == "stage.vision":
            kwargs: dict[str, Any] = {}
            for key in (
                "enabled",
                "visible",
                "mode",
                "target_mode",
                "target_window_keyword",
                "target_monitor_index",
                "target_label",
                "poll_interval_sec",
                "diff_threshold",
                "min_llm_interval_sec",
                "preview_fps",
                "last_diff",
                "last_observation",
                "last_observation_at",
                "last_frame_at",
                "last_error",
                "frame_width",
                "frame_height",
                "mock_mode",
            ):
                if key in payload:
                    kwargs[key] = payload[key]
            if not kwargs:
                raise ValueError("stage.vision requires at least one vision state field.")
            result = self.state.set_vision(**kwargs)
            self.set_vision_status(result)
            await self.broadcast_stage("stage.vision", result)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_telemetry()
            await self.broadcast_log(
                "vision",
                f"Vision stage state -> enabled={result['enabled']}, visible={result['visible']}, mode={result['mode']}",
            )
            return

        if msg_type == "stage.vision_frame":
            await self.broadcast_vision_frame(payload)
            return

        if msg_type in ("control.vision", "vision.configure", "vision.snapshot"):
            action = str(payload.get("action", "")).strip().lower()
            if msg_type == "vision.snapshot" or action == "snapshot":
                if self._on_vision_snapshot is not None:
                    await _invoke_async_hook(self._on_vision_snapshot, payload)
                await self.broadcast_telemetry()
                return
            if self._on_vision_configure is not None:
                await _invoke_async_hook(self._on_vision_configure, payload)
                await self.broadcast_telemetry()
                return
            # Fallback when VisionManager is not yet mounted
            fallback_kwargs: dict[str, Any] = {}
            for key in (
                "enabled",
                "visible",
                "mode",
                "target_mode",
                "target_window_keyword",
                "target_monitor_index",
                "target_label",
                "poll_interval_sec",
                "diff_threshold",
                "min_llm_interval_sec",
                "preview_fps",
            ):
                if key in payload and payload[key] is not None:
                    fallback_kwargs[key] = payload[key]
            if "display_mode" in payload and "mode" not in fallback_kwargs and payload["display_mode"] is not None:
                fallback_kwargs["mode"] = payload["display_mode"]
            if fallback_kwargs:
                result = self.state.set_vision(**fallback_kwargs)
                self.set_vision_status(result)
                await self.broadcast_stage("stage.vision", result)
                await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_telemetry()
            return

        if msg_type == "danmaku.connect":
            if self._on_danmaku_connect is not None:
                await _invoke_async_hook(self._on_danmaku_connect, payload)
            await self.broadcast_telemetry()
            return

        if msg_type == "danmaku.disconnect":
            if self._on_danmaku_disconnect is not None:
                await _invoke_async_hook(self._on_danmaku_disconnect, payload)
            await self.broadcast_telemetry()
            return

        if msg_type == "danmaku.mode":
            if self._on_danmaku_mode is not None:
                await _invoke_async_hook(self._on_danmaku_mode, payload)
            await self.broadcast_telemetry()
            return

        if sender is not None:
            await self._safe_send(
                sender,
                make_envelope("control.error", {"message": f"Unknown message type: {msg_type}"}),
            )
