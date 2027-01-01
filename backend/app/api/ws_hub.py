from __future__ import annotations

import uuid
from typing import Any

from fastapi import WebSocket

from app.stage.state import StageState, now_ms


def make_envelope(msg_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": msg_type,
        "ts": now_ms(),
        "payload": payload if payload is not None else {},
    }


class ConnectionHub:
    """In-memory WebSocket hub coordinating /ws/stage and /ws/control clients."""

    def __init__(self, stage_state: StageState) -> None:
        self.state = stage_state
        self.stage_clients: set[WebSocket] = set()
        self.control_clients: set[WebSocket] = set()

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

    def build_telemetry(self) -> dict[str, Any]:
        return {
            "stage_clients": len(self.stage_clients),
            "control_clients": len(self.control_clients),
            "expression": self.state.expression,
            "camera": dict(self.state.camera),
            "transparent": self.state.transparent,
            "lip_sync_mode": self.state.lip_sync_mode,
            "speaking": self.state.speaking,
            "active_utterance_id": self.state.active_utterance_id,
            "phase": "phase1_stage_mvp",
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
            await self.broadcast_telemetry()
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("speech", f"Playback started ({utterance_id or 'test'})")
            return

        if msg_type == "speech.finished":
            utterance_id = str(payload.get("utterance_id") or "")
            self.state.set_speaking(False, None)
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

        if msg_type == "speech.enqueue":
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
            if speech_payload["expression"]:
                self.state.set_expression(str(speech_payload["expression"]))
            await self.broadcast_stage("speech.enqueue", speech_payload)
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_log("speech", f"Enqueued audio -> {audio_url}")
            return

        if msg_type in ("speech.interrupt", "control.emergency_mute"):
            self.state.set_speaking(False, None)
            await self.broadcast_stage("speech.interrupt", {"reason": msg_type})
            await self.broadcast_control("stage.snapshot", self.state.to_snapshot())
            await self.broadcast_telemetry()
            await self.broadcast_log("speech", "Interrupted / muted stage audio.")
            return

        if sender is not None:
            await self._safe_send(
                sender,
                make_envelope("control.error", {"message": f"Unknown message type: {msg_type}"}),
            )
