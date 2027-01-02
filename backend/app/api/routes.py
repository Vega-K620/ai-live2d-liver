from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError

from app.api.ws_hub import ConnectionHub
from app.brain import BrainOrchestrator
from app.brain.events import StreamEvent, VALID_POWER_ACTIONS
from app.config import LoadedSettings
from app.config_manager import ConfigHotReloadManager
from app.danmaku import DanmakuManager
from app.stage.assets import inspect_live2d_model, scan_assets
from app.stage.debug_audio import ALLOWED_AUDIO_EXTS, DebugAudioStore, build_vowel_demo_wav
from app.stage.state import VALID_EXPRESSIONS, VALID_MOTIONS
from app.tts import TtsPipelineManager
from app.vision import VisionManager

router = APIRouter()


class ReplyToBody(BaseModel):
    user: str = ""
    text: str = ""


class TtsSpeakBody(BaseModel):
    text: str
    default_expression: str = "normal"
    default_motion: str | None = None
    interrupt_current: bool = False
    reply_to: ReplyToBody | None = None


class TtsInterruptBody(BaseModel):
    reason: str = "manual"


class BrainPowerBody(BaseModel):
    action: str


class BrainDirectorBody(BaseModel):
    command: str
    priority: int | str = "urgent"
    run_immediately: bool = True


class SandboxEmitBody(BaseModel):
    event_type: str = "danmaku"
    user_id: str = ""
    username: str = "观众"
    content: str = ""
    value_score: float = 0.0
    gift_name: str | None = None
    gift_count: int = 1
    gift_tier: str | None = None
    raw: dict[str, Any] | None = None


class SandboxBatchItemBody(SandboxEmitBody):
    delay_ms: int | None = None


class SandboxBatchBody(BaseModel):
    events: list[SandboxBatchItemBody] = Field(default_factory=list)
    default_delay_ms: int = 0
    stop_on_block: bool = False


class DanmakuConnectBody(BaseModel):
    mode: str | None = None
    protocol: str | None = None
    room_id: int | str | None = None
    sessdata: str | None = None
    access_key_id: str | None = None
    access_key_secret: str | None = None
    app_id: int | str | None = None
    id_code: str | None = None


class DanmakuDisconnectBody(BaseModel):
    switch_to_sandbox: bool = False
    reason: str = "manual"


class VisionConfigureBody(BaseModel):
    enabled: bool | None = None
    mode: str | None = None
    display_mode: str | None = None
    target_mode: str | None = None
    target_window_keyword: str | None = None
    target_monitor_index: int | None = None
    poll_interval_sec: float | None = None
    diff_threshold: float | None = None
    min_llm_interval_sec: float | None = None
    preview_fps: float | None = None


class VisionSnapshotBody(BaseModel):
    force_llm: bool = True
    inject_event: bool = True
    prompt_hint: str = ""


class BlocklistUpdateBody(BaseModel):
    content: str = ""


def _get_runtime(
    request: Request,
) -> tuple[LoadedSettings, Path, ConnectionHub, DebugAudioStore, TtsPipelineManager]:
    state = request.app.state
    return state.settings, state.project_root, state.hub, state.audio_store, state.tts_manager


def _get_brain(request: Request) -> BrainOrchestrator:
    return request.app.state.brain


def _get_danmaku(request: Request) -> DanmakuManager:
    return request.app.state.danmaku_manager


def _get_vision(request: Request) -> VisionManager:
    return request.app.state.vision_manager


def _get_config_manager(request: Request) -> ConfigHotReloadManager:
    return request.app.state.config_manager


@router.get("/api/health")
async def get_health(request: Request) -> dict[str, Any]:
    settings, _, hub, _, tts_manager = _get_runtime(request)
    brain = _get_brain(request)
    danmaku_manager = _get_danmaku(request)
    vision_manager = _get_vision(request)
    tts_status = tts_manager.get_status()
    brain_status = brain.get_status()
    return {
        "status": "ok",
        "service": "ai-live2d-liver",
        "version": "1.0.0",
        "phase": "Phase 6 / v1.0.0 — Hot-Reload Config, Resilience & Full Autonomous Streamer",
        "config_source": settings.config_source,
        "using_example_fallback": settings.using_example_fallback,
        "persona_id": settings.persona.id,
        "persona_name": settings.persona.name,
        "stage_clients": len(hub.stage_clients),
        "control_clients": len(hub.control_clients),
        "tts_engine": tts_status["active_engine"],
        "tts_fallback_active": tts_status["fallback_active"],
        "tts_queue_size": tts_status["queue_size"],
        "runtime_state": brain_status["runtime_state"],
        "brain_mock_mode": brain_status["mock_mode"],
        "safety_blocked_count": brain_status["safety_blocked_count"],
        "memory_viewer_count": brain_status["memory_viewer_count"],
        "event_queue_size": brain_status["event_queue_size"],
        "danmaku": danmaku_manager.get_status(),
        "vision": vision_manager.get_status(),
    }


@router.get("/api/config/summary")
async def get_config_summary(request: Request) -> dict[str, Any]:
    settings, _, _, _, _ = _get_runtime(request)
    return {
        "config_source": settings.config_source,
        "using_example_fallback": settings.using_example_fallback,
        "persona_source": settings.persona_source,
        "server": {
            "host": settings.config.server.host,
            "port": settings.config.server.port,
        },
        "live2d": settings.config.live2d.model_dump(),
        "persona": settings.persona.model_dump(),
    }


@router.get("/api/config/editable")
async def get_config_editable(request: Request) -> dict[str, Any]:
    config_manager = _get_config_manager(request)
    return config_manager.get_editable_config()


@router.put("/api/config/editable")
async def put_config_editable(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    config_manager = _get_config_manager(request)
    try:
        return await config_manager.update_config(payload)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/config/persona")
async def get_config_persona(request: Request) -> dict[str, Any]:
    config_manager = _get_config_manager(request)
    return config_manager.get_editable_persona()


@router.put("/api/config/persona")
async def put_config_persona(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    config_manager = _get_config_manager(request)
    try:
        return await config_manager.update_persona(payload)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/config/blocklist")
async def get_config_blocklist(request: Request) -> dict[str, Any]:
    config_manager = _get_config_manager(request)
    return config_manager.get_blocklist()


@router.put("/api/config/blocklist")
async def put_config_blocklist(
    request: Request,
    body: BlocklistUpdateBody,
) -> dict[str, Any]:
    config_manager = _get_config_manager(request)
    try:
        return await config_manager.update_blocklist(body.content)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/system/diagnostics")
async def get_system_diagnostics(request: Request) -> dict[str, Any]:
    config_manager = _get_config_manager(request)
    return await config_manager.run_diagnostics()


@router.get("/api/model")
async def get_model_manifest(request: Request) -> dict[str, Any]:
    settings, project_root, _, _, _ = _get_runtime(request)
    return inspect_live2d_model(project_root, settings.config)


@router.get("/api/assets")
async def get_assets_manifest(request: Request) -> dict[str, Any]:
    _, project_root, _, _, _ = _get_runtime(request)
    return scan_assets(project_root)


@router.get("/api/stage/state")
async def get_stage_state(request: Request) -> dict[str, Any]:
    _, _, hub, _, _ = _get_runtime(request)
    return hub.state.to_snapshot()


@router.get("/api/brain/status")
async def get_brain_status(request: Request) -> dict[str, Any]:
    brain = _get_brain(request)
    return brain.get_status()


@router.post("/api/brain/power")
async def post_brain_power(request: Request, body: BrainPowerBody) -> dict[str, Any]:
    brain = _get_brain(request)
    action = str(body.action or "").strip().lower()
    if action not in VALID_POWER_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid power action '{body.action}'. Expected one of {VALID_POWER_ACTIONS}.",
        )
    return await brain.handle_power(action)


@router.post("/api/brain/director")
async def post_brain_director(request: Request, body: BrainDirectorBody) -> dict[str, Any]:
    brain = _get_brain(request)
    cleaned = str(body.command or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Director 'command' must be non-empty.")
    try:
        return await brain.submit_director_command(
            cleaned,
            priority=body.priority,
            run_immediately=body.run_immediately,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/danmaku/status")
async def get_danmaku_status(request: Request) -> dict[str, Any]:
    danmaku_manager = _get_danmaku(request)
    return danmaku_manager.get_status_with_events()


@router.post("/api/danmaku/connect")
async def post_danmaku_connect(request: Request, body: DanmakuConnectBody) -> dict[str, Any]:
    danmaku_manager = _get_danmaku(request)
    return await danmaku_manager.connect(
        mode=body.mode,
        protocol=body.protocol,
        room_id=body.room_id,
        sessdata=body.sessdata,
        access_key_id=body.access_key_id,
        access_key_secret=body.access_key_secret,
        app_id=body.app_id,
        id_code=body.id_code,
    )


@router.post("/api/danmaku/disconnect")
async def post_danmaku_disconnect(
    request: Request,
    body: DanmakuDisconnectBody | None = Body(default=None),
) -> dict[str, Any]:
    danmaku_manager = _get_danmaku(request)
    switch_to_sandbox = bool(body.switch_to_sandbox) if body is not None else False
    reason = body.reason if body is not None and body.reason else "manual"
    return await danmaku_manager.disconnect(
        switch_to_sandbox=switch_to_sandbox,
        reason=reason,
    )


@router.get("/api/vision/status")
async def get_vision_status(request: Request) -> dict[str, Any]:
    vision_manager = _get_vision(request)
    return vision_manager.get_status()


@router.get("/api/vision/sources")
async def get_vision_sources(request: Request) -> dict[str, Any]:
    vision_manager = _get_vision(request)
    return await vision_manager.list_sources()


@router.post("/api/vision/configure")
async def post_vision_configure(request: Request, body: VisionConfigureBody) -> dict[str, Any]:
    vision_manager = _get_vision(request)
    try:
        return await vision_manager.configure(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/vision/snapshot")
async def post_vision_snapshot(
    request: Request,
    body: VisionSnapshotBody | None = Body(default=None),
) -> dict[str, Any]:
    vision_manager = _get_vision(request)
    payload = body.model_dump() if body is not None else {}
    return await vision_manager.trigger_snapshot(payload)


@router.post("/api/sandbox/emit")
async def post_sandbox_emit(request: Request, body: SandboxEmitBody) -> dict[str, Any]:
    brain = _get_brain(request)
    danmaku_manager = _get_danmaku(request)
    try:
        event = StreamEvent.from_dict(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await danmaku_manager.record_sandbox_event(event)
    return await brain.ingest_event(event)


@router.post("/api/sandbox/batch")
async def post_sandbox_batch(request: Request, body: SandboxBatchBody) -> dict[str, Any]:
    brain = _get_brain(request)
    danmaku_manager = _get_danmaku(request)
    if not body.events:
        raise HTTPException(status_code=400, detail="Batch 'events' list must be non-empty.")
    if len(body.events) > 50:
        raise HTTPException(status_code=400, detail="Batch 'events' cannot exceed 50 items.")

    default_delay = max(0, min(5000, int(body.default_delay_ms or 0)))
    results: list[dict[str, Any]] = []
    accepted_count = 0
    blocked_count = 0
    throttled_count = 0
    last_queue_size = brain.event_queue.size

    for idx, item in enumerate(body.events):
        if idx > 0:
            raw_delay = item.delay_ms if item.delay_ms is not None else default_delay
            step_delay_ms = max(0, min(5000, int(raw_delay or 0)))
            if step_delay_ms > 0:
                await asyncio.sleep(step_delay_ms / 1000.0)

        try:
            event = StreamEvent.from_dict(
                item.model_dump(exclude={"delay_ms"}, exclude_none=True)
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid event at index {idx}: {exc}",
            ) from exc

        await danmaku_manager.record_sandbox_event(event)
        outcome = await brain.ingest_event(event)

        is_blocked = bool(outcome.get("blocked", False))
        is_accepted = bool(outcome.get("accepted", False)) and not is_blocked
        if is_blocked:
            blocked_count += 1
        elif is_accepted:
            accepted_count += 1
        else:
            throttled_count += 1

        if outcome.get("queue_size") is not None:
            last_queue_size = int(outcome["queue_size"])

        results.append(
            {
                "index": idx,
                "event_type": event.event_type.value,
                "username": event.username,
                "accepted": is_accepted,
                "blocked": is_blocked,
                "reason": outcome.get("reason"),
                "event_id": outcome.get("event_id", event.event_id),
                "queue_size": last_queue_size,
                "message": outcome.get("message"),
            }
        )

        if body.stop_on_block and is_blocked:
            break

    return {
        "ok": True,
        "total": len(results),
        "accepted_count": accepted_count,
        "blocked_count": blocked_count,
        "throttled_count": throttled_count,
        "queue_size": last_queue_size,
        "results": results,
    }


@router.get("/api/memory/recent")
async def get_memory_recent(
    request: Request,
    viewer_limit: int = Query(default=20, ge=1, le=200),
    interaction_limit: int = Query(default=30, ge=1, le=200),
    include_blocked: bool = Query(default=True),
) -> dict[str, Any]:
    brain = _get_brain(request)
    store = brain.memory_store
    if store is None:
        return {
            "viewer_count": 0,
            "viewers": [],
            "interactions": [],
            "sessions": [],
            "blocked_count": brain.safety_blocked_count,
        }
    viewer_count = await store.get_viewer_count()
    viewers = await store.list_viewers(limit=viewer_limit)
    interactions = await store.get_recent_interactions(
        limit=interaction_limit,
        include_blocked=include_blocked,
    )
    sessions = await store.get_recent_sessions(limit=5)
    blocked_in_rows = sum(1 for row in interactions if row.get("blocked"))
    return {
        "viewer_count": viewer_count,
        "viewers": viewers,
        "interactions": interactions,
        "sessions": sessions,
        "blocked_count": max(blocked_in_rows, brain.safety_blocked_count),
    }


@router.get("/api/tts/status")
async def get_tts_status(request: Request) -> dict[str, Any]:
    _, _, _, _, tts_manager = _get_runtime(request)
    return tts_manager.get_status()


@router.post("/api/tts/speak")
async def post_tts_speak(request: Request, body: TtsSpeakBody) -> dict[str, Any]:
    _, _, _, _, tts_manager = _get_runtime(request)
    if not body.text or not body.text.strip():
        raise HTTPException(status_code=400, detail="TTS 'text' must be non-empty.")
    if body.default_expression not in VALID_EXPRESSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid default_expression '{body.default_expression}'. Expected one of {VALID_EXPRESSIONS}.",
        )
    if body.default_motion is not None and body.default_motion not in VALID_MOTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid default_motion '{body.default_motion}'. Expected one of {VALID_MOTIONS}.",
        )
    return await tts_manager.speak_text(
        body.text,
        default_expression=body.default_expression,
        default_motion=body.default_motion,
        interrupt_current=body.interrupt_current,
        reply_to=body.reply_to.model_dump() if body.reply_to is not None else None,
    )


@router.post("/api/tts/interrupt")
async def post_tts_interrupt(
    request: Request,
    body: TtsInterruptBody | None = Body(default=None),
) -> dict[str, Any]:
    _, _, _, _, tts_manager = _get_runtime(request)
    reason = body.reason if body is not None and body.reason else "manual"
    return await tts_manager.interrupt(reason=reason)


@router.get("/api/tts/audio/{audio_id}")
async def get_tts_audio(audio_id: str, request: Request) -> Response:
    _, _, _, _, tts_manager = _get_runtime(request)
    clip = tts_manager.get_audio(audio_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="TTS audio clip not found or expired.")
    return Response(
        content=clip.data,
        media_type=clip.content_type,
        headers={
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/debug/sample-audio")
async def get_sample_audio() -> Response:
    wav_bytes = build_vowel_demo_wav()
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "Content-Disposition": 'inline; filename="vowel_demo_aiueo.wav"',
            "Cache-Control": "public, max-age=3600",
        },
    )


@router.post("/api/debug/audio")
async def upload_debug_audio(
    request: Request,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    _, _, _, audio_store, _ = _get_runtime(request)
    filename = file.filename or "upload.wav"
    ext = Path(filename).suffix.lower()
    content_type = file.content_type or "audio/wav"

    if ext not in ALLOWED_AUDIO_EXTS and not content_type.startswith("audio/"):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format '{ext or content_type}'. Allowed: {sorted(ALLOWED_AUDIO_EXTS)}",
        )

    raw = await file.read()
    try:
        clip = audio_store.put(filename=filename, content_type=content_type, data=raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "audio_id": clip.audio_id,
        "audio_url": f"/api/debug/audio/{clip.audio_id}",
        "filename": clip.filename,
        "content_type": clip.content_type,
        "size_bytes": len(clip.data),
    }


@router.get("/api/debug/audio/{audio_id}")
async def get_uploaded_debug_audio(audio_id: str, request: Request) -> Response:
    _, _, _, audio_store, _ = _get_runtime(request)
    clip = audio_store.get(audio_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Audio clip not found or expired.")
    return Response(
        content=clip.data,
        media_type=clip.content_type,
        headers={
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store",
        },
    )


@router.websocket("/ws/stage")
async def websocket_stage(websocket: WebSocket) -> None:
    hub: ConnectionHub = websocket.app.state.hub
    await hub.connect_stage(websocket)
    try:
        while True:
            data = await websocket.receive_json()
            if isinstance(data, dict):
                await hub.handle_stage_message(websocket, data)
    except WebSocketDisconnect:
        await hub.disconnect_stage(websocket)
    except Exception:
        await hub.disconnect_stage(websocket)


@router.websocket("/ws/control")
async def websocket_control(websocket: WebSocket) -> None:
    hub: ConnectionHub = websocket.app.state.hub
    await hub.connect_control(websocket)
    try:
        while True:
            data = await websocket.receive_json()
            if isinstance(data, dict):
                await hub.handle_control_message(websocket, data)
    except WebSocketDisconnect:
        await hub.disconnect_control(websocket)
    except Exception:
        await hub.disconnect_control(websocket)
