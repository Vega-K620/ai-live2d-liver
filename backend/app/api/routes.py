from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.ws_hub import ConnectionHub
from app.brain import BrainOrchestrator
from app.brain.events import StreamEvent, VALID_POWER_ACTIONS
from app.config import LoadedSettings
from app.stage.assets import inspect_live2d_model, scan_assets
from app.stage.debug_audio import ALLOWED_AUDIO_EXTS, DebugAudioStore, build_vowel_demo_wav
from app.stage.state import VALID_EXPRESSIONS, VALID_MOTIONS
from app.tts import TtsPipelineManager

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


def _get_runtime(
    request: Request,
) -> tuple[LoadedSettings, Path, ConnectionHub, DebugAudioStore, TtsPipelineManager]:
    state = request.app.state
    return state.settings, state.project_root, state.hub, state.audio_store, state.tts_manager


def _get_brain(request: Request) -> BrainOrchestrator:
    return request.app.state.brain


@router.get("/api/health")
async def get_health(request: Request) -> dict[str, Any]:
    settings, _, hub, _, tts_manager = _get_runtime(request)
    brain = _get_brain(request)
    tts_status = tts_manager.get_status()
    brain_status = brain.get_status()
    return {
        "status": "ok",
        "service": "ai-live2d-liver",
        "version": "0.3.0",
        "phase": "Phase 3 — Autonomous Brain & Guardrails",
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


@router.post("/api/sandbox/emit")
async def post_sandbox_emit(request: Request, body: SandboxEmitBody) -> dict[str, Any]:
    brain = _get_brain(request)
    try:
        event = StreamEvent.from_dict(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await brain.ingest_event(event)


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
        }
    viewer_count = await store.get_viewer_count()
    viewers = await store.list_viewers(limit=viewer_limit)
    interactions = await store.get_recent_interactions(
        limit=interaction_limit,
        include_blocked=include_blocked,
    )
    return {
        "viewer_count": viewer_count,
        "viewers": viewers,
        "interactions": interactions,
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
