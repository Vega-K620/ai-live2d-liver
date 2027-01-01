from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

from app.api.ws_hub import ConnectionHub
from app.config import LoadedSettings
from app.stage.assets import inspect_live2d_model, scan_assets
from app.stage.debug_audio import ALLOWED_AUDIO_EXTS, DebugAudioStore, build_vowel_demo_wav

router = APIRouter()


def _get_runtime(request: Request) -> tuple[LoadedSettings, Path, ConnectionHub, DebugAudioStore]:
    state = request.app.state
    return state.settings, state.project_root, state.hub, state.audio_store


@router.get("/api/health")
async def get_health(request: Request) -> dict[str, Any]:
    settings, _, hub, _ = _get_runtime(request)
    return {
        "status": "ok",
        "service": "ai-live2d-liver",
        "version": "0.1.0",
        "phase": "Phase 1 — Stage MVP",
        "config_source": settings.config_source,
        "using_example_fallback": settings.using_example_fallback,
        "persona_id": settings.persona.id,
        "persona_name": settings.persona.name,
        "stage_clients": len(hub.stage_clients),
        "control_clients": len(hub.control_clients),
    }


@router.get("/api/config/summary")
async def get_config_summary(request: Request) -> dict[str, Any]:
    settings, _, _, _ = _get_runtime(request)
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
    settings, project_root, _, _ = _get_runtime(request)
    return inspect_live2d_model(project_root, settings.config)


@router.get("/api/assets")
async def get_assets_manifest(request: Request) -> dict[str, Any]:
    _, project_root, _, _ = _get_runtime(request)
    return scan_assets(project_root)


@router.get("/api/stage/state")
async def get_stage_state(request: Request) -> dict[str, Any]:
    _, _, hub, _ = _get_runtime(request)
    return hub.state.to_snapshot()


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
    _, _, _, audio_store = _get_runtime(request)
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
    _, _, _, audio_store = _get_runtime(request)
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
