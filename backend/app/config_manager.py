from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.brain.events import DEFAULT_SLOT_BUDGET_LIMITS, VALID_LLM_SLOTS, default_budget_snapshot
from app.config import (
    AppConfig,
    LoadedSettings,
    PROJECT_ROOT,
    ensure_within_project_root,
    export_editable_config,
    export_editable_persona,
    merge_editable_config_update,
    read_blocklist_payload,
    resolve_blocklist_paths,
    save_app_config_yaml,
    save_blocklist_text,
    save_persona_yaml,
    validate_and_merge_persona,
)
from app.danmaku.base import DanmakuProtocol, default_danmaku_status
from app.safety.guard import DEFAULT_FALLBACK_LINES
from app.stage.assets import inspect_live2d_model, scan_assets
from app.stage.state import VALID_VISION_MODES, default_vision_state, now_ms

if TYPE_CHECKING:
    from app.api.ws_hub import ConnectionHub
    from app.brain.orchestrator import BrainOrchestrator
    from app.danmaku.manager import DanmakuManager
    from app.stage.debug_audio import DebugAudioStore
    from app.tts.manager import TtsPipelineManager
    from app.vision.manager import VisionManager

_BUDGET_SLOT_CFG_KEYS: dict[str, str] = {
    "performer": "max_performer_calls_per_hour",
    "director": "max_director_calls_per_hour",
    "vision": "max_vision_calls_per_hour",
    "safety": "max_safety_calls_per_hour",
}

_DANMAKU_EVENT_FLAGS: tuple[str, ...] = (
    "handle_danmaku",
    "handle_gift",
    "handle_superchat",
    "handle_guard",
    "handle_follow",
    "handle_enter",
)

_VALID_DANMAKU_STATES: frozenset[str] = frozenset(
    {"disconnected", "connecting", "connected", "reconnecting", "error"}
)


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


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


class ConfigHotReloadManager:
    """Phase 6 manager for secret-safe hot-reload config, persona, blocklist, and diagnostics."""

    def __init__(
        self,
        *,
        settings: LoadedSettings,
        project_root: Path = PROJECT_ROOT,
        config_path: Path | None = None,
        hub: ConnectionHub | None = None,
        tts_manager: TtsPipelineManager | None = None,
        brain: BrainOrchestrator | None = None,
        danmaku_manager: DanmakuManager | None = None,
        vision_manager: VisionManager | None = None,
        audio_store: DebugAudioStore | None = None,
        app_version: str = "1.0.0",
        started_at: float | None = None,
    ) -> None:
        self.settings = settings
        self.project_root = Path(project_root).resolve()
        self.hub = hub
        self.tts_manager = tts_manager
        self.brain = brain
        self.danmaku_manager = danmaku_manager
        self.vision_manager = vision_manager
        self.audio_store = audio_store
        self.app_version = str(app_version or "1.0.0")

        self._lock = asyncio.Lock()

        # Resolve target write path; NEVER overwrite config/config.example.yaml.
        example_cfg = (self.project_root / "config" / "config.example.yaml").resolve()
        default_cfg = (self.project_root / "config" / "config.yaml").resolve()
        if config_path is not None:
            raw_path = Path(config_path)
            resolved_cfg = (
                raw_path.resolve()
                if raw_path.is_absolute()
                else (self.project_root / raw_path).resolve()
            )
            if resolved_cfg == example_cfg or resolved_cfg.name == "config.example.yaml":
                resolved_cfg = default_cfg
            self.config_path: Path = resolved_cfg
        else:
            self.config_path = default_cfg

        if started_at is None:
            self._started_at = time.monotonic()
            self._started_uses_wall_clock = False
        else:
            self._started_at = float(started_at)
            # Detect epoch timestamps (time.time()) vs monotonic clock values
            self._started_uses_wall_clock = self._started_at > 1_000_000_000.0

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _rel_display(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.project_root).as_posix()
        except ValueError:
            return str(path)

    def _uptime_sec(self) -> float:
        now = time.time() if self._started_uses_wall_clock else time.monotonic()
        return round(max(0.0, now - self._started_at), 2)

    def _collect_secret_values(self) -> list[str]:
        secrets: list[str] = []
        cfg = self.settings.config

        llm_cfg = _as_dict(cfg.llm)
        for entry in _as_dict(llm_cfg.get("providers")).values():
            key = str(_as_dict(entry).get("api_key") or "").strip()
            if len(key) >= 4:
                secrets.append(key)

        dm_cfg = _as_dict(cfg.danmaku)
        bili = _as_dict(dm_cfg.get("bilibili"))
        web = _as_dict(bili.get("web"))
        ol = _as_dict(bili.get("openlive"))
        for raw in (
            web.get("sessdata"),
            ol.get("access_key_id"),
            ol.get("access_key_secret"),
            ol.get("id_code"),
        ):
            val = str(raw or "").strip()
            if len(val) >= 4:
                secrets.append(val)

        search_key = str(_as_dict(cfg.search).get("api_key") or "").strip()
        if len(search_key) >= 4:
            secrets.append(search_key)

        return secrets

    def _redact_text(self, text: str | None) -> str:
        if not text:
            return ""
        cleaned = str(text)
        for secret in self._collect_secret_values():
            if secret in cleaned:
                cleaned = cleaned.replace(secret, "***")
        return cleaned

    def _resolve_persona_write_path(self) -> Path:
        raw_active = str(
            self.settings.config.persona.active_file or "config/personas/geek_girl.yaml"
        ).strip()
        return ensure_within_project_root(
            raw_active or "config/personas/geek_girl.yaml",
            self.project_root,
        )

    def _resolve_blocklist_write_path(self) -> Path:
        configured, _, _ = resolve_blocklist_paths(self.settings.config, self.project_root)
        example_bl = (
            self.project_root / "config" / "safety" / "blocklist.example.txt"
        ).resolve()
        if configured == example_bl or configured.name == "blocklist.example.txt":
            return (self.project_root / "config" / "safety" / "blocklist.txt").resolve()
        return configured

    def _update_budget_limiter(self, limiter: Any, budget_cfg: dict[str, Any]) -> None:
        lock = getattr(limiter, "_lock", None)
        limits = getattr(limiter, "_limits", None)
        if not isinstance(limits, dict):
            return

        def _apply() -> None:
            for slot in VALID_LLM_SLOTS:
                default_limit = DEFAULT_SLOT_BUDGET_LIMITS[slot]
                cfg_key = _BUDGET_SLOT_CFG_KEYS[slot]
                raw_val = budget_cfg.get(cfg_key, limits.get(slot, default_limit))
                limits[slot] = max(0, _safe_int(raw_val, default_limit))

        if lock is not None:
            with lock:
                _apply()
        else:
            _apply()

    # ------------------------------------------------------------------
    # Editable Config & Hot-Reload
    # ------------------------------------------------------------------

    def get_editable_config(self) -> dict[str, Any]:
        """Return frontend-safe editable config with all secrets strictly masked."""
        return export_editable_config(
            self.settings.config,
            config_source=self.settings.config_source,
            using_example_fallback=self.settings.using_example_fallback,
            persona_source=self.settings.persona_source,
        )

    async def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Validate, atomically save config.yaml (.bak backup), and hot-reload all subsystems."""
        async with self._lock:
            old_config = self.settings.config
            new_config: AppConfig = merge_editable_config_update(
                old_config,
                patch,
                project_root=self.project_root,
            )

            saved_path, backup_path = await asyncio.to_thread(
                save_app_config_yaml,
                new_config,
                self.config_path,
                project_root=self.project_root,
                create_backup=True,
            )

            saved_display = self._rel_display(saved_path)
            backup_display = self._rel_display(backup_path) if backup_path is not None else None

            # Update LoadedSettings in place so all holders see updated config immediately.
            self.settings.config = new_config
            self.settings.using_example_fallback = False
            self.settings.config_source = saved_display

            reloaded_subsystems: list[str] = []
            warnings: list[str] = []

            # 1. stage_state (lip_sync_mode)
            if self.hub is not None:
                new_lip_sync = str(new_config.live2d.lip_sync_mode or "vowel_hybrid")
                if self.hub.state.lip_sync_mode != new_lip_sync:
                    self.hub.state.set_lip_sync_mode(new_lip_sync)
                    await self.hub.broadcast_stage("live2d.lip_sync_mode", {"mode": new_lip_sync})
                    await self.hub.broadcast_snapshot_to_all()
                    reloaded_subsystems.append("stage_state")

            # 2. llm_client (refreshes all 4 slots: performer, director, vision, safety)
            if self.brain is not None and self.brain.llm_client is not None:
                self.brain.llm_client.config = new_config
                reloaded_subsystems.append("llm_client")
            if (
                self.vision_manager is not None
                and self.vision_manager.llm_client is not None
                and (
                    self.brain is None
                    or self.vision_manager.llm_client is not self.brain.llm_client
                )
            ):
                self.vision_manager.llm_client.config = new_config
                if "llm_client" not in reloaded_subsystems:
                    reloaded_subsystems.append("llm_client")

            # 3. budget_limiter (update limits under _lock while preserving rolling usage records)
            safety_cfg = _as_dict(new_config.safety)
            budget_cfg = _as_dict(safety_cfg.get("budget"))
            if self.brain is not None and self.brain.budget_limiter is not None:
                self._update_budget_limiter(self.brain.budget_limiter, budget_cfg)
                reloaded_subsystems.append("budget_limiter")
            if (
                self.vision_manager is not None
                and self.vision_manager.budget_limiter is not None
                and (
                    self.brain is None
                    or self.vision_manager.budget_limiter is not self.brain.budget_limiter
                )
            ):
                self._update_budget_limiter(self.vision_manager.budget_limiter, budget_cfg)
                if "budget_limiter" not in reloaded_subsystems:
                    reloaded_subsystems.append("budget_limiter")

            # 4. safety_guard
            if self.brain is not None and self.brain.safety_guard is not None:
                guard = self.brain.safety_guard
                guard.config = new_config
                guard._enabled = bool(safety_cfg.get("enabled", True))
                guard._input_anti_injection = bool(safety_cfg.get("input_anti_injection", True))
                guard._llm_double_check = bool(safety_cfg.get("llm_double_check", True))

                raw_fallbacks = safety_cfg.get("fallback_lines")
                if isinstance(raw_fallbacks, list):
                    cleaned_lines = [
                        str(line).strip() for line in raw_fallbacks if str(line or "").strip()
                    ]
                    guard._fallback_lines = (
                        cleaned_lines if cleaned_lines else list(DEFAULT_FALLBACK_LINES)
                    )

                blocklist = getattr(guard, "_blocklist", None) or getattr(guard, "blocklist", None)
                if blocklist is not None:
                    bl_raw = str(
                        safety_cfg.get("blocklist_file") or "config/safety/blocklist.txt"
                    ).strip()
                    resolved_bl = ensure_within_project_root(
                        bl_raw or "config/safety/blocklist.txt",
                        self.project_root,
                    )
                    if getattr(blocklist, "_configured_path", None) != resolved_bl:
                        blocklist._configured_path = resolved_bl
                    blocklist.reload()

                reloaded_subsystems.append("safety_guard")

            # 5. autonomy (+ event_queue + memory_store.short_term_turns)
            if self.brain is not None:
                autonomy_cfg = _as_dict(new_config.autonomy)
                dm_events_cfg = _as_dict(_as_dict(new_config.danmaku).get("events"))
                mem_cfg = _as_dict(new_config.memory)

                self.brain.config = new_config
                self.brain.director_interval_sec = max(
                    0.05,
                    _safe_float(
                        autonomy_cfg.get("director_interval_sec", self.brain.director_interval_sec),
                        30.0,
                    ),
                )
                self.brain.dead_air_sec = max(
                    0.05,
                    _safe_float(
                        autonomy_cfg.get("dead_air_sec", self.brain.dead_air_sec),
                        18.0,
                    ),
                )

                eq = getattr(self.brain, "event_queue", None)
                if eq is not None:
                    eq.stale_danmaku_sec = max(
                        0.0,
                        _safe_float(
                            autonomy_cfg.get("stale_danmaku_sec", eq.stale_danmaku_sec),
                            45.0,
                        ),
                    )
                    eq.max_danmaku_batch = max(
                        1,
                        _safe_int(
                            autonomy_cfg.get("max_danmaku_batch", eq.max_danmaku_batch),
                            5,
                        ),
                    )
                    eq.enter_welcome_cooldown_sec = max(
                        0.0,
                        _safe_float(
                            dm_events_cfg.get(
                                "enter_welcome_cooldown_sec",
                                eq.enter_welcome_cooldown_sec,
                            ),
                            15.0,
                        ),
                    )

                if self.brain.memory_store is not None:
                    self.brain.memory_store.short_term_turns = max(
                        1,
                        _safe_int(
                            mem_cfg.get(
                                "short_term_turns",
                                getattr(self.brain.memory_store, "short_term_turns", 24),
                            ),
                            24,
                        ),
                    )

                reloaded_subsystems.append("autonomy")

            # 6. tts
            if self.tts_manager is not None:
                tts_cfg = _as_dict(new_config.tts)
                sovits_cfg = _as_dict(tts_cfg.get("gpt_sovits"))
                edge_cfg = _as_dict(tts_cfg.get("edge_tts"))
                timeout_sec = max(0.01, _safe_float(tts_cfg.get("timeout_sec", 12.0), 12.0))

                self.tts_manager.config = new_config
                synth = getattr(self.tts_manager, "synthesizer", None)
                if synth is not None:
                    synth.config = new_config
                    new_primary = str(tts_cfg.get("primary") or "gpt_sovits").strip()
                    new_fallback = str(tts_cfg.get("fallback") or "edge_tts").strip()
                    primary_changed = synth.primary_engine != new_primary
                    synth.primary_engine = new_primary
                    synth.fallback_engine = new_fallback
                    if primary_changed:
                        synth.active_engine = new_primary
                        synth.fallback_active = False

                    gpt_sovits = getattr(synth, "gpt_sovits", None)
                    if gpt_sovits is not None:
                        gpt_sovits.config = new_config
                        gpt_sovits.api_url = str(
                            sovits_cfg.get("api_url") or "http://127.0.0.1:9880/tts"
                        ).strip()
                        gpt_sovits.timeout_sec = timeout_sec

                    edge_tts = getattr(synth, "edge_tts", None)
                    if edge_tts is not None:
                        edge_tts.config = new_config
                        edge_tts.voice = str(
                            edge_cfg.get("voice") or "zh-CN-XiaoyiNeural"
                        ).strip()
                        edge_tts.rate = str(edge_cfg.get("rate") or "+5%").strip()
                        edge_tts.pitch = str(edge_cfg.get("pitch") or "+2Hz").strip()
                        edge_tts.timeout_sec = timeout_sec

                reloaded_subsystems.append("tts")

            # 7. search
            if self.brain is not None and self.brain.search_tool is not None:
                search_cfg = _as_dict(new_config.search)
                search_tool = self.brain.search_tool
                search_tool.enabled = bool(search_cfg.get("enabled", True))
                search_tool.provider = (
                    str(search_cfg.get("provider") or "duckduckgo").strip().lower() or "duckduckgo"
                )
                search_tool.api_key = str(search_cfg.get("api_key") or "").strip()
                search_tool.base_url = str(search_cfg.get("base_url") or "").strip().rstrip("/")
                search_tool.max_results = max(
                    1,
                    min(20, _safe_int(search_cfg.get("max_results", 5), 5)),
                )
                reloaded_subsystems.append("search")

            # 8. danmaku
            if self.danmaku_manager is not None:
                dm = self.danmaku_manager
                dm_cfg = _as_dict(new_config.danmaku)
                bili_cfg = _as_dict(dm_cfg.get("bilibili"))
                web_cfg = _as_dict(bili_cfg.get("web"))
                ol_cfg = _as_dict(bili_cfg.get("openlive"))
                ev_cfg = _as_dict(dm_cfg.get("events"))

                dm.config = new_config

                # Sync events config cleanly
                events_dict = getattr(dm, "_events_config", None)
                if isinstance(events_dict, dict):
                    for flag in _DANMAKU_EVENT_FLAGS:
                        if flag in ev_cfg:
                            events_dict[flag] = bool(ev_cfg[flag])
                    events_dict["enter_welcome_cooldown_sec"] = max(
                        0.0,
                        _safe_float(
                            ev_cfg.get(
                                "enter_welcome_cooldown_sec",
                                events_dict.get("enter_welcome_cooldown_sec", 15.0),
                            ),
                            15.0,
                        ),
                    )

                # Sync in-memory Bilibili Web config fields
                web_obj = getattr(dm, "_web_config", None)
                if web_obj is not None:
                    web_obj.room_id = max(0, _safe_int(web_cfg.get("room_id", 0), 0))
                    web_obj.sessdata = str(web_cfg.get("sessdata") or "").strip()

                # Sync in-memory Bilibili OpenLive config fields
                ol_obj = getattr(dm, "_openlive_config", None)
                if ol_obj is not None:
                    ol_obj.app_id = max(0, _safe_int(ol_cfg.get("app_id", 0), 0))
                    ol_obj.access_key_id = str(ol_cfg.get("access_key_id") or "").strip()
                    ol_obj.access_key_secret = str(ol_cfg.get("access_key_secret") or "").strip()
                    ol_obj.id_code = str(ol_cfg.get("id_code") or "").strip()

                raw_proto = str(bili_cfg.get("connection") or "").strip().lower()
                if raw_proto in (DanmakuProtocol.WEB.value, DanmakuProtocol.OPENLIVE.value):
                    dm._bilibili_protocol = raw_proto

                if isinstance(patch.get("danmaku"), dict) and getattr(dm, "_adapter", None) is not None:
                    warnings.append(
                        "弹幕接入配置已热更新；当前已处于 B站在线连接状态，如需应用新房间号或凭据请手动重连。"
                    )

                if self.hub is not None:
                    self.hub.set_danmaku_status(dm.get_status())

                reloaded_subsystems.append("danmaku")

            # 9. vision
            if self.vision_manager is not None:
                vm = self.vision_manager
                vcfg = _as_dict(new_config.vision)
                vm.config = new_config

                new_enabled = bool(vcfg.get("enabled", vm.enabled))
                raw_mode = str(
                    vcfg.get("stage_display_mode", vcfg.get("mode", vm.mode)) or vm.mode
                ).strip().lower()
                new_mode = raw_mode if raw_mode in VALID_VISION_MODES else vm.mode
                new_target_mode = str(vcfg.get("target_mode") or vm.target_mode).strip().lower()
                new_keyword = str(vcfg.get("target_window_keyword") or "").strip()[:200]
                new_monitor = max(
                    1, min(16, _safe_int(vcfg.get("target_monitor_index", 1), 1))
                )
                new_poll = round(
                    max(0.2, min(60.0, _safe_float(vcfg.get("poll_interval_sec", 2.0), 2.0))),
                    3,
                )
                new_diff = round(
                    max(0.001, min(1.0, _safe_float(vcfg.get("diff_threshold", 0.08), 0.08))),
                    4,
                )
                new_min_llm = round(
                    max(1.0, min(300.0, _safe_float(vcfg.get("min_llm_interval_sec", 15.0), 15.0))),
                    2,
                )
                new_preview_fps = round(
                    max(0.2, min(15.0, _safe_float(vcfg.get("preview_fps", 2.0), 2.0))),
                    2,
                )

                vision_patch = patch.get("vision") if isinstance(patch.get("vision"), dict) else None
                enabled_toggled = (
                    vision_patch is not None
                    and "enabled" in vision_patch
                    and bool(new_enabled) != bool(vm.enabled)
                )
                active_mode_changed = (
                    vision_patch is not None
                    and (bool(vm.enabled) or bool(new_enabled))
                    and ("stage_display_mode" in vision_patch or "mode" in vision_patch)
                    and new_mode != vm.mode
                )

                if enabled_toggled or active_mode_changed:
                    await vm.configure(
                        {
                            "enabled": new_enabled,
                            "mode": new_mode,
                            "target_mode": new_target_mode,
                            "target_window_keyword": new_keyword,
                            "target_monitor_index": new_monitor,
                            "poll_interval_sec": new_poll,
                            "diff_threshold": new_diff,
                            "min_llm_interval_sec": new_min_llm,
                            "preview_fps": new_preview_fps,
                        }
                    )
                else:
                    prev_target_key = (
                        vm.target_mode,
                        vm.target_window_keyword,
                        vm.target_monitor_index,
                    )
                    vm.target_mode = new_target_mode
                    vm.target_window_keyword = new_keyword
                    vm.target_monitor_index = new_monitor
                    vm.poll_interval_sec = new_poll
                    vm.diff_threshold = new_diff
                    vm.min_llm_interval_sec = new_min_llm
                    vm.preview_fps = new_preview_fps
                    vm.mode = new_mode
                    if (
                        vm.target_mode,
                        vm.target_window_keyword,
                        vm.target_monitor_index,
                    ) != prev_target_key:
                        vm._prev_thumb = None
                        vm._last_preview_push_at = None
                    vm._sync_hub_state()

                reloaded_subsystems.append("vision")

            if self.hub is not None:
                await self.hub.broadcast_telemetry()
                await self.hub.broadcast_log(
                    "config",
                    f"配置已保存至 {saved_display} 并热更新子系统："
                    + (", ".join(reloaded_subsystems) if reloaded_subsystems else "config"),
                    meta={
                        "saved_path": saved_display,
                        "backup_path": backup_display,
                        "reloaded_subsystems": reloaded_subsystems,
                    },
                )

            return {
                "ok": True,
                "message": "配置已保存并热更新生效。",
                "saved_path": saved_display,
                "backup_path": backup_display,
                "reloaded_subsystems": reloaded_subsystems,
                "warnings": warnings,
                "config": self.get_editable_config(),
            }

    # ------------------------------------------------------------------
    # Persona YAML Hot-Reload
    # ------------------------------------------------------------------

    def get_editable_persona(self) -> dict[str, Any]:
        """Export active persona fields for frontend editing."""
        return export_editable_persona(
            self.settings.persona,
            persona_source=self.settings.persona_source,
        )

    async def update_persona(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Validate, atomically save active persona YAML (.bak backup), and hot-reload brain."""
        async with self._lock:
            new_persona = validate_and_merge_persona(self.settings.persona, patch)
            target_path = self._resolve_persona_write_path()

            saved_path, backup_path = await asyncio.to_thread(
                save_persona_yaml,
                new_persona,
                target_path,
                create_backup=True,
            )

            saved_display = self._rel_display(saved_path)
            backup_display = self._rel_display(backup_path) if backup_path is not None else None

            self.settings.persona = new_persona
            self.settings.persona_source = saved_display

            if self.brain is not None:
                self.brain.persona = new_persona
                if getattr(self.brain, "performer", None) is not None:
                    self.brain.performer.persona = new_persona
                if getattr(self.brain, "director", None) is not None:
                    self.brain.director.persona = new_persona

            if self.hub is not None:
                await self.hub.broadcast_log(
                    "config",
                    f"人设档案「{new_persona.name}」已保存并热更新生效。",
                    meta={
                        "saved_path": saved_display,
                        "backup_path": backup_display,
                        "persona_id": new_persona.id,
                    },
                )

            return {
                "ok": True,
                "message": f"人设档案「{new_persona.name}」已保存并热更新生效。",
                "saved_path": saved_display,
                "backup_path": backup_display,
                "persona": self.get_editable_persona(),
            }

    # ------------------------------------------------------------------
    # Blocklist 0ms Hot-Reload
    # ------------------------------------------------------------------

    def get_blocklist(self) -> dict[str, Any]:
        """Read active blocklist payload and rule counts."""
        return read_blocklist_payload(self.settings.config, self.project_root)

    async def update_blocklist(self, content: str) -> dict[str, Any]:
        """Validate regex rules, atomically save blocklist.txt, and hot-reload SafetyGuard immediately."""
        async with self._lock:
            target_path = self._resolve_blocklist_write_path()

            saved_path, backup_path, literal_count, regex_count = await asyncio.to_thread(
                save_blocklist_text,
                content,
                target_path,
                project_root=self.project_root,
                create_backup=True,
            )

            saved_display = self._rel_display(saved_path)
            backup_display = self._rel_display(backup_path) if backup_path is not None else None

            if (
                self.brain is not None
                and self.brain.safety_guard is not None
                and getattr(self.brain.safety_guard, "blocklist", None) is not None
            ):
                bl = self.brain.safety_guard.blocklist
                if getattr(bl, "_configured_path", None) != saved_path:
                    bl._configured_path = saved_path
                bl.reload()

            if self.hub is not None:
                await self.hub.broadcast_telemetry()
                await self.hub.broadcast_log(
                    "safety",
                    f"违禁词表已保存并即时生效（字面 {literal_count} 条，正则 {regex_count} 条）。",
                    meta={
                        "saved_path": saved_display,
                        "backup_path": backup_display,
                        "literal_count": literal_count,
                        "regex_count": regex_count,
                    },
                )

            return {
                "ok": True,
                "message": (
                    f"违禁词表已保存并即时生效（共 {literal_count + regex_count} 条规则）。"
                ),
                "saved_path": saved_display,
                "backup_path": backup_display,
                "blocklist": self.get_blocklist(),
            }

    # ------------------------------------------------------------------
    # System Diagnostics & Health Report
    # ------------------------------------------------------------------

    @staticmethod
    def _inspect_sqlite_sync(memory_store: Any) -> dict[str, Any]:
        lock = getattr(memory_store, "_lock", None)
        is_memory = bool(getattr(memory_store, "_is_memory", False))
        db_path = getattr(memory_store, "db_path", None)

        def _probe() -> dict[str, Any]:
            conn: sqlite3.Connection = memory_store._ensure_conn_locked()
            rows = conn.execute("PRAGMA integrity_check;").fetchall()
            integrity_results = [str(row[0]) for row in rows] if rows else []

            jm_row = conn.execute("PRAGMA journal_mode;").fetchone()
            journal_mode = str(jm_row[0]) if jm_row is not None else "unknown"

            v_row = conn.execute("SELECT COUNT(*) FROM viewers;").fetchone()
            viewer_count = int(v_row[0]) if v_row is not None else 0

            i_row = conn.execute("SELECT COUNT(*) FROM interaction_logs;").fetchone()
            interaction_count = int(i_row[0]) if i_row is not None else 0

            s_row = conn.execute("SELECT COUNT(*) FROM stream_sessions;").fetchone()
            session_count = int(s_row[0]) if s_row is not None else 0

            db_size = 0
            if not is_memory and isinstance(db_path, Path) and db_path.is_file():
                try:
                    db_size = int(db_path.stat().st_size)
                except OSError:
                    db_size = 0

            return {
                "ok": integrity_results == ["ok"],
                "integrity": integrity_results[0] if integrity_results else "unknown",
                "integrity_results": integrity_results,
                "journal_mode": journal_mode,
                "viewer_count": viewer_count,
                "interaction_count": interaction_count,
                "session_count": session_count,
                "db_size_bytes": db_size,
                "db_path": ":memory:" if is_memory else str(db_path),
            }

        if lock is not None:
            with lock:
                return _probe()
        return _probe()

    async def run_diagnostics(self) -> dict[str, Any]:
        """Run comprehensive offline-safe health diagnostics matching SystemHealthReport."""
        checks: list[dict[str, Any]] = []
        recent_errors: list[dict[str, str]] = []

        # 1. assets_and_model
        try:
            model_info = await asyncio.to_thread(
                inspect_live2d_model, self.project_root, self.settings.config
            )
            assets_info = await asyncio.to_thread(scan_assets, self.project_root)
            cubism_ok = bool(model_info.get("cubism_core_exists"))
            model_ok = bool(model_info.get("model_json_exists"))
            texture_count = _safe_int(model_info.get("texture_count", 0), 0)
            has_physics = bool(model_info.get("has_physics", False))
            vowel_params = model_info.get("vowel_params", [])
            asset_counts = _as_dict(assets_info.get("counts"))

            if not cubism_ok or not model_ok:
                missing: list[str] = []
                if not cubism_ok:
                    missing.append("Cubism Core")
                if not model_ok:
                    missing.append("Live2D model3.json")
                checks.append(
                    {
                        "id": "assets_and_model",
                        "name": "Live2D 模型与静态资源",
                        "status": "error",
                        "summary": f"缺少必要模型文件：{', '.join(missing)}",
                        "details": {
                            "cubism_core_exists": cubism_ok,
                            "model_json_exists": model_ok,
                            "texture_count": texture_count,
                            "has_physics": has_physics,
                            "asset_counts": asset_counts,
                        },
                    }
                )
                recent_errors.append(
                    {
                        "subsystem": "assets_and_model",
                        "message": f"缺少必要模型文件：{', '.join(missing)}",
                    }
                )
            elif texture_count == 0 or not has_physics:
                checks.append(
                    {
                        "id": "assets_and_model",
                        "name": "Live2D 模型与静态资源",
                        "status": "warn",
                        "summary": (
                            f"模型主文件就绪，但纹理 ({texture_count}) 或物理文件 (physics={has_physics}) 不完整"
                        ),
                        "details": {
                            "cubism_core_exists": cubism_ok,
                            "model_json_exists": model_ok,
                            "texture_count": texture_count,
                            "has_physics": has_physics,
                            "vowel_param_count": len(vowel_params),
                            "asset_counts": asset_counts,
                        },
                    }
                )
            else:
                checks.append(
                    {
                        "id": "assets_and_model",
                        "name": "Live2D 模型与静态资源",
                        "status": "ok",
                        "summary": (
                            f"Cubism Core 与模型就绪（{texture_count} 张纹理，{len(vowel_params)} 项元音口型参数）"
                        ),
                        "details": {
                            "cubism_core_exists": cubism_ok,
                            "model_json_exists": model_ok,
                            "texture_count": texture_count,
                            "has_physics": has_physics,
                            "vowel_param_count": len(vowel_params),
                            "asset_counts": asset_counts,
                        },
                    }
                )
        except Exception as exc:
            err_msg = self._redact_text(f"检查模型与静态资源失败：{exc}")
            checks.append(
                {
                    "id": "assets_and_model",
                    "name": "Live2D 模型与静态资源",
                    "status": "error",
                    "summary": err_msg,
                    "details": {"error": err_msg},
                }
            )
            recent_errors.append({"subsystem": "assets_and_model", "message": err_msg})

        # 2. config_and_secrets
        slots_summary: dict[str, dict[str, Any]] = {}
        if self.brain is not None:
            try:
                slots_summary = self.brain.get_llm_slots_summary()
            except Exception:
                slots_summary = {}
        configured_slots = [
            slot
            for slot in VALID_LLM_SLOTS
            if isinstance(slots_summary.get(slot), dict) and slots_summary[slot].get("configured")
        ]
        unconfigured_slots = [slot for slot in VALID_LLM_SLOTS if slot not in configured_slots]
        using_fallback = bool(self.settings.using_example_fallback)

        if using_fallback:
            cfg_status = "warn"
            cfg_summary = (
                f"当前使用示例配置回退（{self.settings.config_source}），"
                f"已就绪 LLM 槽位 {len(configured_slots)}/{len(VALID_LLM_SLOTS)}"
            )
        elif unconfigured_slots:
            cfg_status = "warn"
            cfg_summary = (
                f"配置已持久化，以下 LLM 槽位未配置凭据（将走离线 Mock）："
                f"{', '.join(unconfigured_slots)}"
            )
        else:
            cfg_status = "ok"
            cfg_summary = (
                f"配置已加载（{self.settings.config_source}），全部 {len(VALID_LLM_SLOTS)} 个 LLM 槽位就绪"
            )

        checks.append(
            {
                "id": "config_and_secrets",
                "name": "配置持久化与模型槽位",
                "status": cfg_status,
                "summary": cfg_summary,
                "details": {
                    "config_source": self.settings.config_source,
                    "using_example_fallback": using_fallback,
                    "persona_source": self.settings.persona_source,
                    "configured_slots": configured_slots,
                    "unconfigured_slots": unconfigured_slots,
                },
            }
        )

        # 3. sqlite_memory (PRAGMA integrity_check via asyncio.to_thread)
        memory_store = self.brain.memory_store if self.brain is not None else None
        memory_viewer_count = 0
        memory_db_size_bytes = 0
        if memory_store is None:
            checks.append(
                {
                    "id": "sqlite_memory",
                    "name": "SQLite 持久化记忆库",
                    "status": "warn",
                    "summary": "未挂载 SQLite 记忆库实例（长期记忆功能停用）",
                    "details": {"mounted": False},
                }
            )
        else:
            try:
                db_probe = await asyncio.to_thread(self._inspect_sqlite_sync, memory_store)
                memory_viewer_count = _safe_int(db_probe.get("viewer_count", 0), 0)
                memory_db_size_bytes = _safe_int(db_probe.get("db_size_bytes", 0), 0)
                if db_probe.get("ok"):
                    checks.append(
                        {
                            "id": "sqlite_memory",
                            "name": "SQLite 持久化记忆库",
                            "status": "ok",
                            "summary": (
                                f"PRAGMA integrity_check=ok（观众 {memory_viewer_count} 人，"
                                f"交互 {db_probe.get('interaction_count', 0)} 条，{memory_db_size_bytes} B）"
                            ),
                            "details": db_probe,
                        }
                    )
                else:
                    msg = f"SQLite 完整性校验异常：{db_probe.get('integrity')}"
                    checks.append(
                        {
                            "id": "sqlite_memory",
                            "name": "SQLite 持久化记忆库",
                            "status": "error",
                            "summary": msg,
                            "details": db_probe,
                        }
                    )
                    recent_errors.append({"subsystem": "memory", "message": msg})
            except Exception as exc:
                err_msg = self._redact_text(f"SQLite 检查失败：{exc}")
                checks.append(
                    {
                        "id": "sqlite_memory",
                        "name": "SQLite 持久化记忆库",
                        "status": "error",
                        "summary": err_msg,
                        "details": {"error": err_msg},
                    }
                )
                recent_errors.append({"subsystem": "memory", "message": err_msg})

        # 4. tts_and_audio_cache
        tts_cache_count = 0
        tts_cache_max_items = 64
        tts_queue_size = 0
        tts_in_flight_count = 0
        debug_audio_count = (
            len(getattr(self.audio_store, "_items", {})) if self.audio_store is not None else 0
        )

        if self.tts_manager is None:
            checks.append(
                {
                    "id": "tts_and_audio_cache",
                    "name": "TTS 语音管线与音频缓存",
                    "status": "warn",
                    "summary": "TTS 管线未挂载",
                    "details": {"mounted": False, "debug_audio_count": debug_audio_count},
                }
            )
        else:
            tts_status = self.tts_manager.get_status()
            tts_cache_count = max(0, _safe_int(tts_status.get("cached_audio_count", 0), 0))
            tts_cache_max_items = max(
                1, _safe_int(getattr(self.tts_manager.audio_cache, "_max_items", 64), 64)
            )
            tts_queue_size = max(0, _safe_int(tts_status.get("queue_size", 0), 0))
            tts_in_flight_count = max(0, _safe_int(tts_status.get("in_flight_count", 0), 0))
            tts_last_error = self._redact_text(tts_status.get("last_error"))
            fallback_active = bool(tts_status.get("fallback_active", False))
            active_engine = str(tts_status.get("active_engine") or "none")

            if tts_last_error:
                recent_errors.append({"subsystem": "tts", "message": tts_last_error})

            if tts_cache_count > tts_cache_max_items:
                tts_check_status = "error"
                tts_summary = f"TTS 音频缓存越界 ({tts_cache_count}/{tts_cache_max_items})"
            elif tts_last_error and not fallback_active and active_engine == "none":
                tts_check_status = "error"
                tts_summary = f"TTS 主备引擎均不可用：{tts_last_error[:120]}"
            elif fallback_active:
                tts_check_status = "warn"
                tts_summary = (
                    f"TTS 当前处于兜底引擎（{active_engine}），"
                    f"缓存 {tts_cache_count}/{tts_cache_max_items}"
                )
            elif tts_last_error:
                tts_check_status = "warn"
                tts_summary = (
                    f"TTS 引擎 {active_engine} 运行中，最近错误：{tts_last_error[:100]}"
                )
            elif tts_cache_count >= max(1, int(tts_cache_max_items * 0.9)):
                tts_check_status = "warn"
                tts_summary = (
                    f"TTS 音频缓存接近上限（{tts_cache_count}/{tts_cache_max_items}）"
                )
            else:
                tts_check_status = "ok"
                tts_summary = (
                    f"TTS 引擎 {active_engine} 正常，队列 {tts_queue_size}，"
                    f"缓存 {tts_cache_count}/{tts_cache_max_items}"
                )

            checks.append(
                {
                    "id": "tts_and_audio_cache",
                    "name": "TTS 语音管线与音频缓存",
                    "status": tts_check_status,
                    "summary": tts_summary,
                    "details": {
                        "primary_engine": tts_status.get("primary_engine"),
                        "fallback_engine": tts_status.get("fallback_engine"),
                        "active_engine": active_engine,
                        "fallback_active": fallback_active,
                        "queue_size": tts_queue_size,
                        "in_flight_count": tts_in_flight_count,
                        "cache_count": tts_cache_count,
                        "cache_max_items": tts_cache_max_items,
                        "debug_audio_count": debug_audio_count,
                        "last_error": tts_last_error or None,
                    },
                }
            )

        # 5. websocket_hub
        stage_clients = len(self.hub.stage_clients) if self.hub is not None else 0
        control_clients = len(self.hub.control_clients) if self.hub is not None else 0
        if self.hub is None:
            checks.append(
                {
                    "id": "websocket_hub",
                    "name": "WebSocket 舞台与控制台通道",
                    "status": "error",
                    "summary": "ConnectionHub 未初始化",
                    "details": {"mounted": False},
                }
            )
            recent_errors.append({"subsystem": "websocket_hub", "message": "ConnectionHub 未初始化"})
        else:
            checks.append(
                {
                    "id": "websocket_hub",
                    "name": "WebSocket 舞台与控制台通道",
                    "status": "ok",
                    "summary": (
                        f"舞台连接 {stage_clients}，控制台连接 {control_clients}，"
                        f"口型模式 {self.hub.state.lip_sync_mode}"
                    ),
                    "details": {
                        "stage_clients": stage_clients,
                        "control_clients": control_clients,
                        "speaking": bool(self.hub.state.speaking),
                        "lip_sync_mode": self.hub.state.lip_sync_mode,
                        "transparent": bool(self.hub.state.transparent),
                    },
                }
            )

        # 6. safety_and_budget
        event_queue_size = 0
        safety_blocked_count = 0
        blocklist_rule_count = 0
        if self.brain is None:
            budget_snap = default_budget_snapshot()
            checks.append(
                {
                    "id": "safety_and_budget",
                    "name": "安全合规护栏与调用预算",
                    "status": "warn",
                    "summary": "BrainOrchestrator 未挂载，无法读取实时合规与配额状态",
                    "details": {"mounted": False, "budget": budget_snap},
                }
            )
        else:
            event_queue_size = max(0, _safe_int(self.brain.event_queue.size, 0))
            safety_guard = self.brain.safety_guard
            safety_blocked_count = self.brain.safety_blocked_count
            if safety_guard is not None and getattr(safety_guard, "blocklist", None) is not None:
                blocklist_rule_count = max(0, _safe_int(safety_guard.blocklist.rule_count, 0))
            else:
                try:
                    bl_payload = self.get_blocklist()
                    blocklist_rule_count = max(0, _safe_int(bl_payload.get("rule_count", 0), 0))
                except Exception:
                    blocklist_rule_count = 0

            budget_snap = self.brain.get_budget_snapshot()
            exhausted_slots = [
                slot
                for slot, slot_info in _as_dict(budget_snap.get("slots")).items()
                if isinstance(slot_info, dict) and bool(slot_info.get("exhausted"))
            ]
            brain_last_error = self._redact_text(self.brain.last_error)
            if brain_last_error:
                recent_errors.append({"subsystem": "brain", "message": brain_last_error})

            guard_enabled = bool(safety_guard.enabled) if safety_guard is not None else False
            if safety_guard is None:
                sb_status = "warn"
                sb_summary = "SafetyGuard 未挂载"
            elif not guard_enabled:
                sb_status = "warn"
                sb_summary = "安全合规护栏当前处于关闭状态"
            elif exhausted_slots:
                sb_status = "warn"
                sb_summary = (
                    f"以下模型槽位小时预算已耗尽：{', '.join(exhausted_slots)}；"
                    f"已拦截 {safety_blocked_count} 次"
                )
            elif blocklist_rule_count == 0:
                sb_status = "warn"
                sb_summary = "本地违禁词表规则数为 0，建议补充直播规范词条"
            elif brain_last_error:
                sb_status = "warn"
                sb_summary = f"护栏正常（{blocklist_rule_count} 条规则），大脑近期异常：{brain_last_error[:90]}"
            else:
                sb_status = "ok"
                sb_summary = (
                    f"护栏已开启（{blocklist_rule_count} 条本地规则，累计拦截 {safety_blocked_count} 次），"
                    "各槽位预算充足"
                )

            checks.append(
                {
                    "id": "safety_and_budget",
                    "name": "安全合规护栏与调用预算",
                    "status": sb_status,
                    "summary": sb_summary,
                    "details": {
                        "safety_enabled": guard_enabled,
                        "safety_blocked_count": safety_blocked_count,
                        "blocklist_rule_count": blocklist_rule_count,
                        "event_queue_size": event_queue_size,
                        "exhausted_slots": exhausted_slots,
                        "budget": budget_snap,
                    },
                }
            )

        # 7. danmaku_and_vision
        dm_status = (
            self.danmaku_manager.get_status()
            if self.danmaku_manager is not None
            else default_danmaku_status()
        )
        raw_dm_state = str(dm_status.get("status") or "disconnected").strip().lower()
        danmaku_state = (
            raw_dm_state if raw_dm_state in _VALID_DANMAKU_STATES else "disconnected"
        )
        danmaku_reconnect_attempts = max(
            0, _safe_int(dm_status.get("reconnect_attempts", 0), 0)
        )
        danmaku_last_error = self._redact_text(dm_status.get("last_error"))
        if danmaku_last_error:
            recent_errors.append({"subsystem": "danmaku", "message": danmaku_last_error})

        vis_status = (
            self.vision_manager.get_status()
            if self.vision_manager is not None
            else default_vision_state()
        )
        vision_enabled = bool(vis_status.get("enabled", False))
        raw_vis_mode = str(vis_status.get("mode") or "projection").strip().lower()
        vision_mode = raw_vis_mode if raw_vis_mode in VALID_VISION_MODES else "projection"
        vision_last_error = self._redact_text(vis_status.get("last_error"))
        if vision_last_error:
            recent_errors.append({"subsystem": "vision", "message": vision_last_error})

        if danmaku_state == "error":
            dv_status = "error"
            dv_summary = f"弹幕接入处于异常状态：{danmaku_last_error or 'connection error'}"
        elif danmaku_state == "reconnecting" or danmaku_last_error or vision_last_error:
            dv_status = "warn"
            parts: list[str] = [f"弹幕模式 {dm_status.get('mode', 'sandbox')} ({danmaku_state})"]
            if danmaku_last_error:
                parts.append(f"弹幕告警：{danmaku_last_error[:80]}")
            if vision_last_error:
                parts.append(f"视觉告警：{vision_last_error[:80]}")
            dv_summary = "；".join(parts)
        else:
            dv_status = "ok"
            dv_summary = (
                f"弹幕 {dm_status.get('mode', 'sandbox')}/{dm_status.get('protocol', 'sandbox')} ({danmaku_state})，"
                f"视觉 {'已开启/' + vision_mode if vision_enabled else '待机'}"
            )

        checks.append(
            {
                "id": "danmaku_and_vision",
                "name": "弹幕接入与屏幕视觉引擎",
                "status": dv_status,
                "summary": dv_summary,
                "details": {
                    "danmaku_mode": dm_status.get("mode"),
                    "danmaku_protocol": dm_status.get("protocol"),
                    "danmaku_status": danmaku_state,
                    "danmaku_reconnect_attempts": danmaku_reconnect_attempts,
                    "danmaku_last_error": danmaku_last_error or None,
                    "vision_enabled": vision_enabled,
                    "vision_mode": vision_mode,
                    "vision_mock_mode": bool(vis_status.get("mock_mode", False)),
                    "vision_last_error": vision_last_error or None,
                },
            }
        )

        # Aggregate summary & top-level status
        ok_count = sum(1 for item in checks if item["status"] == "ok")
        warn_count = sum(1 for item in checks if item["status"] == "warn")
        error_count = sum(1 for item in checks if item["status"] == "error")

        if error_count > 0:
            overall_status = "error"
        elif warn_count > 0:
            overall_status = "warn"
        else:
            overall_status = "ok"

        return {
            "status": overall_status,
            "version": self.app_version,
            "generated_at_ms": now_ms(),
            "uptime_sec": self._uptime_sec(),
            "checks": checks,
            "summary": {
                "ok_count": ok_count,
                "warn_count": warn_count,
                "error_count": error_count,
            },
            "metrics": {
                "stage_clients": stage_clients,
                "control_clients": control_clients,
                "tts_cache_count": tts_cache_count,
                "tts_cache_max_items": tts_cache_max_items,
                "tts_queue_size": tts_queue_size,
                "tts_in_flight_count": tts_in_flight_count,
                "debug_audio_count": debug_audio_count,
                "event_queue_size": event_queue_size,
                "memory_viewer_count": memory_viewer_count,
                "memory_db_size_bytes": memory_db_size_bytes,
                "safety_blocked_count": safety_blocked_count,
                "blocklist_rule_count": blocklist_rule_count,
                "danmaku_status": danmaku_state,
                "danmaku_reconnect_attempts": danmaku_reconnect_attempts,
                "vision_enabled": vision_enabled,
                "vision_mode": vision_mode,
            },
            "recent_errors": recent_errors,
        }
