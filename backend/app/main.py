from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.api.ws_hub import ConnectionHub
from app.brain import BrainOrchestrator
from app.config import PROJECT_ROOT, load_settings
from app.config_manager import ConfigHotReloadManager
from app.danmaku import DanmakuManager
from app.memory import MemoryStore
from app.stage.debug_audio import DebugAudioStore
from app.stage.state import StageState
from app.tts import TtsPipelineManager
from app.vision import VisionManager


def create_app(
    config_path: Path | None = None,
    project_root: Path = PROJECT_ROOT,
    memory_db_path: Path | None = None,
) -> FastAPI:
    settings = load_settings(config_path=config_path, project_root=project_root)

    stage_state = StageState(
        transparent=settings.config.live2d.default_transparent,
        lip_sync_mode=settings.config.live2d.lip_sync_mode,
    )
    hub = ConnectionHub(stage_state=stage_state)
    audio_store = DebugAudioStore()
    tts_manager = TtsPipelineManager(
        config=settings.config,
        project_root=project_root,
        hub=hub,
    )
    tts_manager.bind_hub_hooks()

    memory_store: MemoryStore | None = None
    if memory_db_path is not None:
        mem_cfg = settings.config.memory if isinstance(settings.config.memory, dict) else {}
        memory_store = MemoryStore(
            memory_db_path,
            short_term_turns=int(mem_cfg.get("short_term_turns", 24)),
        )

    brain = BrainOrchestrator(
        config=settings.config,
        persona=settings.persona,
        project_root=project_root,
        hub=hub,
        tts_manager=tts_manager,
        memory_store=memory_store,
    )
    brain.bind_hub_hooks()

    danmaku_manager = DanmakuManager(
        config=settings.config,
        hub=hub,
        on_event=brain.ingest_event,
    )
    danmaku_manager.bind_hub_hooks()

    vision_manager = VisionManager(
        config=settings.config,
        hub=hub,
        llm_client=brain.llm_client,
        budget_limiter=brain.budget_limiter,
        on_event=brain.ingest_event,
    )
    vision_manager.bind_hub_hooks()
    if brain.tool_executor is not None and hasattr(brain.tool_executor, "set_vision_mode_callback"):
        brain.tool_executor.set_vision_mode_callback(vision_manager.configure)

    config_manager = ConfigHotReloadManager(
        settings=settings,
        project_root=project_root,
        config_path=config_path,
        hub=hub,
        tts_manager=tts_manager,
        brain=brain,
        danmaku_manager=danmaku_manager,
        vision_manager=vision_manager,
        audio_store=audio_store,
        app_version="1.0.0",
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await brain.initialize()
        await danmaku_manager.initialize()
        await vision_manager.initialize()
        autonomy_cfg = settings.config.autonomy if isinstance(settings.config.autonomy, dict) else {}
        if bool(autonomy_cfg.get("auto_start", False)):
            await brain.start()
        try:
            yield
        finally:
            await vision_manager.close()
            await danmaku_manager.close()
            await brain.close()
            await tts_manager.close()

    app = FastAPI(
        title="AI Live2D Liver Backend",
        version="1.0.0",
        description=(
            "v1.0.0 full-release backend: live hot-reload config/persona/blocklist management, "
            "system diagnostics & unattended resilience, Windows capture & throttled multimodal vision, "
            "built-in stage projection & transparent dual mode, full /control console, "
            "Bilibili Web & OpenLive adapters, dual-loop autonomous brain, safety guard, and SQLite memory."
        ),
        lifespan=lifespan,
    )

    cors_origins = list(settings.config.server.cors_origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins if cors_origins else ["*"],
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.settings = settings
    app.state.project_root = project_root
    app.state.hub = hub
    app.state.audio_store = audio_store
    app.state.tts_manager = tts_manager
    app.state.brain = brain
    app.state.danmaku_manager = danmaku_manager
    app.state.vision_manager = vision_manager
    app.state.config_manager = config_manager

    # Mount read-only workspace assets without relocating original files
    static_mounts = [
        ("/static/cubism", project_root / "cubism", "static_cubism"),
        ("/static/models/gemini", project_root / "model_gemini", "static_model_gemini"),
        ("/static/assets", project_root / "assets", "static_assets"),
    ]
    for mount_path, target_dir, mount_name in static_mounts:
        if target_dir.is_dir():
            app.mount(mount_path, StaticFiles(directory=str(target_dir)), name=mount_name)

    app.include_router(api_router)

    # Serve lightweight favicon on both /favicon.svg and /favicon.ico to avoid browser 404s
    favicon_candidates = [
        project_root / "frontend" / "dist" / "favicon.svg",
        project_root / "frontend" / "public" / "favicon.svg",
    ]

    def _resolve_favicon() -> Path | None:
        for candidate in favicon_candidates:
            if candidate.is_file():
                return candidate
        return None

    @app.get("/favicon.svg", include_in_schema=False)
    @app.get("/favicon.ico", include_in_schema=False)
    async def serve_favicon() -> FileResponse:
        icon_path = _resolve_favicon()
        if icon_path is None:
            raise HTTPException(status_code=404, detail="Favicon not found.")
        return FileResponse(
            str(icon_path),
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # Optional production SPA serving when frontend/dist exists
    frontend_dist = project_root / "frontend" / "dist"
    if frontend_dist.is_dir():
        assets_dir = frontend_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend_assets")

        index_html = frontend_dist / "index.html"

        @app.get("/", include_in_schema=False)
        @app.get("/stage", include_in_schema=False)
        @app.get("/control", include_in_schema=False)
        async def serve_spa_routes() -> FileResponse:
            if not index_html.is_file():
                raise HTTPException(status_code=404, detail="Frontend build index.html not found.")
            return FileResponse(str(index_html))

    return app


app = create_app()
