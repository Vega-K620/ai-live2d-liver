from __future__ import annotations

import inspect
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket

from app.stage.state import StageState, now_ms

SpeechCallback = Callable[[str], Awaitable[None] | None]
TtsStatusProvider = Callable[[], dict[str, Any]]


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

    def build_telemetry(self) -> dict[str, Any]:
        tts_info = self._resolve_tts_telemetry()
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
            "phase": "phase2_tts_and_stage",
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
        self.state.set_speaking(False, None)
        await self.broadcast_stage("speech.interrupt", {"reason": reason})
        await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
        await self.broadcast_telemetry()
        await self.broadcast_log("speech", f"Interrupted / muted stage audio ({reason}).")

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
            await self.broadcast_telemetry()
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("speech", f"Playback started ({utterance_id or 'test'})")
            return

        if msg_type == "speech.finished":
            utterance_id = str(payload.get("utterance_id") or "")
            self.state.set_speaking(False, None)
            await _invoke_callback(self._on_speech_finished, utterance_id)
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

        if sender is not None:
            await self._safe_send(
                sender,
                make_envelope("control.error", {"message": f"Unknown message type: {msg_type}"}),
            )
