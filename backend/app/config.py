from __future__ import annotations

import copy
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config" / "config.example.yaml"
DEFAULT_PERSONA_PATH = PROJECT_ROOT / "config" / "personas" / "geek_girl.yaml"
DEFAULT_BLOCKLIST_PATH = PROJECT_ROOT / "config" / "safety" / "blocklist.txt"
EXAMPLE_BLOCKLIST_PATH = PROJECT_ROOT / "config" / "safety" / "blocklist.example.txt"

SECRET_MASK_PREFIX = "••••"
VALID_LLM_SLOTS_ORDER: tuple[str, ...] = ("performer", "director", "vision", "safety")
VALID_PROVIDER_TYPES: frozenset[str] = frozenset({"openai_compatible", "gemini"})
VALID_TTS_PRIMARY: frozenset[str] = frozenset({"gpt_sovits", "edge_tts"})
VALID_TTS_FALLBACK: frozenset[str] = frozenset({"edge_tts", "gpt_sovits", "none"})
VALID_SEARCH_PROVIDERS: frozenset[str] = frozenset({"duckduckgo", "tavily", "serper", "searxng"})
VALID_LIP_SYNC_MODES: frozenset[str] = frozenset({"vowel_hybrid", "volume_only"})
VALID_DANMAKU_MODES_CFG: frozenset[str] = frozenset({"sandbox", "bilibili"})
VALID_DANMAKU_CONN_CFG: frozenset[str] = frozenset({"web", "openlive"})
VALID_VISION_TARGET_MODES_CFG: frozenset[str] = frozenset({"window", "monitor"})
VALID_VISION_DISPLAY_MODES_CFG: frozenset[str] = frozenset({"projection", "transparent"})


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )


class Live2DConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    cubism_core_path: str = "cubism/live2dcubismcore.min.js"
    model_json_path: str = "model_gemini/gemini.model3.json"
    lip_sync_mode: str = "vowel_hybrid"
    default_transparent: bool = False


class PersonaRefConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    active_file: str = "config/personas/geek_girl.yaml"


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    server: ServerConfig = Field(default_factory=ServerConfig)
    live2d: Live2DConfig = Field(default_factory=Live2DConfig)
    persona: PersonaRefConfig = Field(default_factory=PersonaRefConfig)
    llm: dict[str, Any] = Field(default_factory=dict)
    autonomy: dict[str, Any] = Field(default_factory=dict)
    tts: dict[str, Any] = Field(default_factory=dict)
    danmaku: dict[str, Any] = Field(default_factory=dict)
    vision: dict[str, Any] = Field(default_factory=dict)
    search: dict[str, Any] = Field(default_factory=dict)
    safety: dict[str, Any] = Field(default_factory=dict)
    memory: dict[str, Any] = Field(default_factory=dict)


class PersonaProfile(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = "geek_girl"
    name: str = "小星"
    english_name: str = "Gemini"
    role_title: str = "全自主极客科普 AI 虚拟主播"
    identity: str = ""
    speaking_style: list[str] = Field(default_factory=list)
    available_expressions: dict[str, str] = Field(default_factory=dict)
    default_topics: list[str] = Field(default_factory=list)
    whiteboard_guidelines: str = ""
    opening_greeting: str = ""
    closing_farewell: str = ""


class LoadedSettings(BaseModel):
    config: AppConfig
    persona: PersonaProfile
    config_source: str
    using_example_fallback: bool
    persona_source: str


def _resolve_project_path(raw_path: str | Path, project_root: Path) -> Path:
    path = Path(raw_path)
    if path.is_absolute():
        return path
    return (project_root / path).resolve()


def _read_yaml_dict(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fp:
        loaded = yaml.safe_load(fp)
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected YAML mapping in {path}, got {type(loaded).__name__}")
    return loaded


def load_app_config(
    config_path: Path | None = None,
    project_root: Path = PROJECT_ROOT,
) -> tuple[AppConfig, Path, bool]:
    """Load config.yaml with automatic fallback to config.example.yaml."""
    primary = config_path if config_path is not None else (project_root / "config" / "config.yaml")
    fallback = project_root / "config" / "config.example.yaml"

    if primary.is_file():
        data = _read_yaml_dict(primary)
        return AppConfig.model_validate(data), primary, False

    if fallback.is_file():
        data = _read_yaml_dict(fallback)
        return AppConfig.model_validate(data), fallback, True

    return AppConfig(), primary, True


def load_persona_profile(
    config: AppConfig,
    project_root: Path = PROJECT_ROOT,
) -> tuple[PersonaProfile, Path]:
    """Load the configured persona YAML profile, falling back to default geek_girl."""
    configured_path = _resolve_project_path(config.persona.active_file, project_root)
    fallback_path = project_root / "config" / "personas" / "geek_girl.yaml"

    target = configured_path if configured_path.is_file() else fallback_path
    if target.is_file():
        data = _read_yaml_dict(target)
        return PersonaProfile.model_validate(data), target

    return PersonaProfile(), configured_path


def load_settings(
    config_path: Path | None = None,
    project_root: Path = PROJECT_ROOT,
) -> LoadedSettings:
    config, resolved_config_path, using_fallback = load_app_config(
        config_path=config_path,
        project_root=project_root,
    )
    persona, resolved_persona_path = load_persona_profile(config, project_root=project_root)

    def _rel_display(path: Path) -> str:
        try:
            return path.resolve().relative_to(project_root.resolve()).as_posix()
        except ValueError:
            return str(path)

    return LoadedSettings(
        config=config,
        persona=persona,
        config_source=_rel_display(resolved_config_path),
        using_example_fallback=using_fallback,
        persona_source=_rel_display(resolved_persona_path),
    )


# ---------------------------------------------------------------------------
# Phase 6: Secret-Safe Editable Config, Persona YAML & Blocklist Helpers
# ---------------------------------------------------------------------------


def mask_secret_value(secret: Any) -> tuple[bool, str]:
    """Return (configured, masked_preview) without ever exposing full secrets."""
    raw = str(secret or "").strip()
    if not raw:
        return False, ""
    if len(raw) <= 4:
        return True, SECRET_MASK_PREFIX
    if len(raw) <= 8:
        return True, f"{SECRET_MASK_PREFIX}{raw[-2:]}"
    return True, f"{SECRET_MASK_PREFIX}{raw[-4:]}"


def is_masked_or_empty_secret(value: Any) -> bool:
    """Return True when an incoming secret field is empty or a masked placeholder."""
    if value is None:
        return True
    raw = str(value).strip()
    if not raw:
        return True
    if raw.startswith(SECRET_MASK_PREFIX) or raw.startswith("****") or raw.startswith("***"):
        return True
    if raw.upper() in {"[REDACTED]", "REDACTED", "MASKED"}:
        return True
    if set(raw) <= {"*", "•"}:
        return True
    return False


def _rel_display_path(path: Path, project_root: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return str(path)


def ensure_within_project_root(raw_path: str | Path, project_root: Path) -> Path:
    """Resolve raw_path and ensure it stays within project_root to prevent traversal."""
    root = project_root.resolve()
    candidate = Path(raw_path)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path '{raw_path}' escapes project root '{root}'.") from exc
    return resolved


def atomic_write_text(
    target_path: Path,
    content: str,
    *,
    create_backup: bool = True,
) -> Path | None:
    """Atomically write UTF-8 text via sibling temp file + os.replace with optional .bak backup."""
    resolved = target_path.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)

    backup_path: Path | None = None
    if create_backup and resolved.is_file():
        backup_path = resolved.with_name(f"{resolved.name}.bak")
        shutil.copy2(resolved, backup_path)

    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f".{resolved.name}.",
        suffix=".tmp",
        dir=str(resolved.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(content)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, resolved)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise

    return backup_path


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _parse_bounded_float(
    value: Any,
    *,
    field_name: str,
    low: float,
    high: float,
) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid float for '{field_name}': {value!r}") from exc
    if num < low or num > high:
        raise ValueError(f"Field '{field_name}' must be between {low} and {high}, got {num}.")
    return num


def _parse_bounded_int(
    value: Any,
    *,
    field_name: str,
    low: int,
    high: int,
) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Invalid integer for '{field_name}': {value!r}")
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer for '{field_name}': {value!r}") from exc
    if num < low or num > high:
        raise ValueError(f"Field '{field_name}' must be between {low} and {high}, got {num}.")
    return num


def export_editable_config(
    config: AppConfig,
    *,
    config_source: str = "config/config.yaml",
    using_example_fallback: bool = False,
    persona_source: str = "config/personas/geek_girl.yaml",
) -> dict[str, Any]:
    """Export frontend-safe editable configuration with all secrets strictly masked."""
    llm_cfg = _as_dict(config.llm)
    raw_providers = _as_dict(llm_cfg.get("providers"))
    raw_slots = _as_dict(llm_cfg.get("slots"))

    providers_out: dict[str, dict[str, Any]] = {}
    for pname, raw_entry in raw_providers.items():
        entry = _as_dict(raw_entry)
        configured, masked = mask_secret_value(entry.get("api_key"))
        providers_out[str(pname)] = {
            "type": str(entry.get("type") or "openai_compatible").strip(),
            "base_url": str(entry.get("base_url") or "").strip(),
            "api_key_configured": configured,
            "api_key_masked": masked,
        }

    slots_out: dict[str, dict[str, Any]] = {}
    for slot_name in VALID_LLM_SLOTS_ORDER:
        entry = _as_dict(raw_slots.get(slot_name))
        slots_out[slot_name] = {
            "provider": str(entry.get("provider") or "").strip(),
            "model": str(entry.get("model") or "").strip(),
            "temperature": float(entry.get("temperature", 0.7 if slot_name != "safety" else 0.0)),
            "max_tokens": int(entry.get("max_tokens", 400)),
        }

    autonomy_cfg = _as_dict(config.autonomy)
    tts_cfg = _as_dict(config.tts)
    sovits_cfg = _as_dict(tts_cfg.get("gpt_sovits"))
    edge_cfg = _as_dict(tts_cfg.get("edge_tts"))

    danmaku_cfg = _as_dict(config.danmaku)
    bili_cfg = _as_dict(danmaku_cfg.get("bilibili"))
    bili_web = _as_dict(bili_cfg.get("web"))
    bili_ol = _as_dict(bili_cfg.get("openlive"))
    danmaku_events = _as_dict(danmaku_cfg.get("events"))

    sess_configured, sess_masked = mask_secret_value(bili_web.get("sessdata"))
    ol_ak_id_cfg, ol_ak_id_mask = mask_secret_value(bili_ol.get("access_key_id"))
    ol_ak_sec_cfg, ol_ak_sec_mask = mask_secret_value(bili_ol.get("access_key_secret"))
    ol_code_cfg, ol_code_mask = mask_secret_value(bili_ol.get("id_code"))

    vision_cfg = _as_dict(config.vision)
    search_cfg = _as_dict(config.search)
    search_key_cfg, search_key_mask = mask_secret_value(search_cfg.get("api_key"))

    safety_cfg = _as_dict(config.safety)
    budget_cfg = _as_dict(safety_cfg.get("budget"))
    raw_fallbacks = safety_cfg.get("fallback_lines")
    fallback_lines = (
        [str(line).strip() for line in raw_fallbacks if str(line or "").strip()]
        if isinstance(raw_fallbacks, list)
        else []
    )

    memory_cfg = _as_dict(config.memory)

    return {
        "config_source": config_source,
        "using_example_fallback": bool(using_example_fallback),
        "persona_source": persona_source,
        "live2d": {
            "lip_sync_mode": str(config.live2d.lip_sync_mode or "vowel_hybrid"),
            "default_transparent": bool(config.live2d.default_transparent),
        },
        "llm": {
            "providers": providers_out,
            "slots": slots_out,
        },
        "autonomy": {
            "auto_start": bool(autonomy_cfg.get("auto_start", False)),
            "director_interval_sec": float(autonomy_cfg.get("director_interval_sec", 30)),
            "dead_air_sec": float(autonomy_cfg.get("dead_air_sec", 18)),
            "max_danmaku_batch": int(autonomy_cfg.get("max_danmaku_batch", 5)),
            "stale_danmaku_sec": float(autonomy_cfg.get("stale_danmaku_sec", 45)),
        },
        "tts": {
            "primary": str(tts_cfg.get("primary") or "gpt_sovits"),
            "fallback": str(tts_cfg.get("fallback") or "edge_tts"),
            "timeout_sec": float(tts_cfg.get("timeout_sec", 12)),
            "gpt_sovits_api_url": str(sovits_cfg.get("api_url") or "http://127.0.0.1:9880/tts"),
            "edge_tts_voice": str(edge_cfg.get("voice") or "zh-CN-XiaoyiNeural"),
            "edge_tts_rate": str(edge_cfg.get("rate") or "+5%"),
            "edge_tts_pitch": str(edge_cfg.get("pitch") or "+2Hz"),
        },
        "danmaku": {
            "mode": str(danmaku_cfg.get("mode") or "sandbox"),
            "bilibili_connection": str(bili_cfg.get("connection") or "web"),
            "room_id": int(bili_web.get("room_id", 0) or 0),
            "sessdata_configured": sess_configured,
            "sessdata_masked": sess_masked,
            "openlive_app_id": int(bili_ol.get("app_id", 0) or 0),
            "openlive_access_key_id_configured": ol_ak_id_cfg,
            "openlive_access_key_id_masked": ol_ak_id_mask,
            "openlive_access_key_secret_configured": ol_ak_sec_cfg,
            "openlive_access_key_secret_masked": ol_ak_sec_mask,
            "openlive_id_code_configured": ol_code_cfg,
            "openlive_id_code_masked": ol_code_mask,
            "enter_welcome_cooldown_sec": float(danmaku_events.get("enter_welcome_cooldown_sec", 15)),
        },
        "vision": {
            "enabled": bool(vision_cfg.get("enabled", False)),
            "target_mode": str(vision_cfg.get("target_mode") or "window"),
            "target_window_keyword": str(vision_cfg.get("target_window_keyword") or ""),
            "target_monitor_index": int(vision_cfg.get("target_monitor_index", 1) or 1),
            "poll_interval_sec": float(vision_cfg.get("poll_interval_sec", 2.0)),
            "diff_threshold": float(vision_cfg.get("diff_threshold", 0.08)),
            "min_llm_interval_sec": float(vision_cfg.get("min_llm_interval_sec", 15)),
            "stage_display_mode": str(
                vision_cfg.get("stage_display_mode", vision_cfg.get("mode", "projection")) or "projection"
            ),
            "preview_fps": float(vision_cfg.get("preview_fps", 2)),
        },
        "search": {
            "enabled": bool(search_cfg.get("enabled", True)),
            "provider": str(search_cfg.get("provider") or "duckduckgo"),
            "base_url": str(search_cfg.get("base_url") or ""),
            "max_results": int(search_cfg.get("max_results", 5) or 5),
            "api_key_configured": search_key_cfg,
            "api_key_masked": search_key_mask,
        },
        "safety": {
            "enabled": bool(safety_cfg.get("enabled", True)),
            "input_anti_injection": bool(safety_cfg.get("input_anti_injection", True)),
            "llm_double_check": bool(safety_cfg.get("llm_double_check", True)),
            "blocklist_file": str(safety_cfg.get("blocklist_file") or "config/safety/blocklist.txt"),
            "fallback_lines": fallback_lines,
            "budget": {
                "max_performer_calls_per_hour": int(budget_cfg.get("max_performer_calls_per_hour", 240)),
                "max_director_calls_per_hour": int(budget_cfg.get("max_director_calls_per_hour", 120)),
                "max_vision_calls_per_hour": int(budget_cfg.get("max_vision_calls_per_hour", 60)),
                "max_safety_calls_per_hour": int(budget_cfg.get("max_safety_calls_per_hour", 300)),
            },
        },
        "memory": {
            "sqlite_path": str(memory_cfg.get("sqlite_path") or "data/memory.db"),
            "short_term_turns": int(memory_cfg.get("short_term_turns", 24)),
            "summarize_every_turns": int(memory_cfg.get("summarize_every_turns", 20)),
        },
    }


def merge_editable_config_update(
    current: AppConfig,
    patch: dict[str, Any],
    *,
    project_root: Path = PROJECT_ROOT,
) -> AppConfig:
    """Validate and merge a partial frontend config update while preserving untouched sections and masked secrets."""
    if not isinstance(patch, dict):
        raise ValueError("Configuration patch must be a JSON object.")

    merged = copy.deepcopy(current.model_dump(mode="python"))

    # 1. live2d
    if isinstance(patch.get("live2d"), dict):
        l2d_patch = patch["live2d"]
        l2d = merged.setdefault("live2d", {})
        if "lip_sync_mode" in l2d_patch and l2d_patch["lip_sync_mode"] is not None:
            mode = str(l2d_patch["lip_sync_mode"]).strip()
            if mode not in VALID_LIP_SYNC_MODES:
                raise ValueError(f"Invalid live2d.lip_sync_mode '{mode}'.")
            l2d["lip_sync_mode"] = mode
        if "default_transparent" in l2d_patch and l2d_patch["default_transparent"] is not None:
            l2d["default_transparent"] = bool(l2d_patch["default_transparent"])

    # 2. llm (providers + slots)
    if isinstance(patch.get("llm"), dict):
        llm_patch = patch["llm"]
        llm = merged.setdefault("llm", {})
        providers = llm.setdefault("providers", {})
        slots = llm.setdefault("slots", {})

        if isinstance(llm_patch.get("providers"), dict):
            for raw_name, p_patch in llm_patch["providers"].items():
                if not isinstance(p_patch, dict):
                    continue
                pname = str(raw_name).strip()
                if not pname:
                    continue
                existing = providers.setdefault(pname, {})
                if not isinstance(existing, dict):
                    existing = {}
                    providers[pname] = existing
                if "type" in p_patch and p_patch["type"] is not None:
                    ptype = str(p_patch["type"]).strip().lower()
                    if ptype not in VALID_PROVIDER_TYPES:
                        raise ValueError(f"Invalid provider type '{ptype}' for '{pname}'.")
                    existing["type"] = ptype
                if "base_url" in p_patch and p_patch["base_url"] is not None:
                    existing["base_url"] = str(p_patch["base_url"]).strip()
                if "api_key" in p_patch and not is_masked_or_empty_secret(p_patch["api_key"]):
                    existing["api_key"] = str(p_patch["api_key"]).strip()
                elif "api_key" not in existing:
                    existing["api_key"] = ""

        if isinstance(llm_patch.get("slots"), dict):
            for slot_name, s_patch in llm_patch["slots"].items():
                if slot_name not in VALID_LLM_SLOTS_ORDER or not isinstance(s_patch, dict):
                    continue
                existing = slots.setdefault(slot_name, {})
                if not isinstance(existing, dict):
                    existing = {}
                    slots[slot_name] = existing
                if "provider" in s_patch and s_patch["provider"] is not None:
                    existing["provider"] = str(s_patch["provider"]).strip()
                if "model" in s_patch and s_patch["model"] is not None:
                    existing["model"] = str(s_patch["model"]).strip()
                if "temperature" in s_patch and s_patch["temperature"] is not None:
                    existing["temperature"] = round(
                        _parse_bounded_float(
                            s_patch["temperature"],
                            field_name=f"llm.slots.{slot_name}.temperature",
                            low=0.0,
                            high=2.0,
                        ),
                        3,
                    )
                if "max_tokens" in s_patch and s_patch["max_tokens"] is not None:
                    existing["max_tokens"] = _parse_bounded_int(
                        s_patch["max_tokens"],
                        field_name=f"llm.slots.{slot_name}.max_tokens",
                        low=16,
                        high=16384,
                    )

    # 3. autonomy
    if isinstance(patch.get("autonomy"), dict):
        auto_patch = patch["autonomy"]
        auto = merged.setdefault("autonomy", {})
        if "auto_start" in auto_patch and auto_patch["auto_start"] is not None:
            auto["auto_start"] = bool(auto_patch["auto_start"])
        if "director_interval_sec" in auto_patch and auto_patch["director_interval_sec"] is not None:
            auto["director_interval_sec"] = _parse_bounded_float(
                auto_patch["director_interval_sec"],
                field_name="autonomy.director_interval_sec",
                low=5.0,
                high=600.0,
            )
        if "dead_air_sec" in auto_patch and auto_patch["dead_air_sec"] is not None:
            auto["dead_air_sec"] = _parse_bounded_float(
                auto_patch["dead_air_sec"],
                field_name="autonomy.dead_air_sec",
                low=5.0,
                high=600.0,
            )
        if "max_danmaku_batch" in auto_patch and auto_patch["max_danmaku_batch"] is not None:
            auto["max_danmaku_batch"] = _parse_bounded_int(
                auto_patch["max_danmaku_batch"],
                field_name="autonomy.max_danmaku_batch",
                low=1,
                high=30,
            )
        if "stale_danmaku_sec" in auto_patch and auto_patch["stale_danmaku_sec"] is not None:
            auto["stale_danmaku_sec"] = _parse_bounded_float(
                auto_patch["stale_danmaku_sec"],
                field_name="autonomy.stale_danmaku_sec",
                low=5.0,
                high=600.0,
            )

    # 4. tts
    if isinstance(patch.get("tts"), dict):
        tts_patch = patch["tts"]
        tts = merged.setdefault("tts", {})
        sovits = tts.setdefault("gpt_sovits", {})
        edge = tts.setdefault("edge_tts", {})
        if "primary" in tts_patch and tts_patch["primary"] is not None:
            val = str(tts_patch["primary"]).strip()
            if val not in VALID_TTS_PRIMARY:
                raise ValueError(f"Invalid tts.primary '{val}'.")
            tts["primary"] = val
        if "fallback" in tts_patch and tts_patch["fallback"] is not None:
            val = str(tts_patch["fallback"]).strip()
            if val not in VALID_TTS_FALLBACK:
                raise ValueError(f"Invalid tts.fallback '{val}'.")
            tts["fallback"] = val
        if "timeout_sec" in tts_patch and tts_patch["timeout_sec"] is not None:
            tts["timeout_sec"] = _parse_bounded_float(
                tts_patch["timeout_sec"], field_name="tts.timeout_sec", low=1.0, high=120.0
            )
        if "gpt_sovits_api_url" in tts_patch and tts_patch["gpt_sovits_api_url"] is not None:
            sovits["api_url"] = str(tts_patch["gpt_sovits_api_url"]).strip()
        if "edge_tts_voice" in tts_patch and tts_patch["edge_tts_voice"] is not None:
            edge["voice"] = str(tts_patch["edge_tts_voice"]).strip()
        if "edge_tts_rate" in tts_patch and tts_patch["edge_tts_rate"] is not None:
            edge["rate"] = str(tts_patch["edge_tts_rate"]).strip()
        if "edge_tts_pitch" in tts_patch and tts_patch["edge_tts_pitch"] is not None:
            edge["pitch"] = str(tts_patch["edge_tts_pitch"]).strip()

    # 5. danmaku (preserving SESSDATA / OpenLive secrets when masked or empty)
    if isinstance(patch.get("danmaku"), dict):
        dm_patch = patch["danmaku"]
        dm = merged.setdefault("danmaku", {})
        bili = dm.setdefault("bilibili", {})
        bweb = bili.setdefault("web", {})
        bol = bili.setdefault("openlive", {})
        events = dm.setdefault("events", {})

        if "mode" in dm_patch and dm_patch["mode"] is not None:
            val = str(dm_patch["mode"]).strip().lower()
            if val not in VALID_DANMAKU_MODES_CFG:
                raise ValueError(f"Invalid danmaku.mode '{val}'.")
            dm["mode"] = val
        if "bilibili_connection" in dm_patch and dm_patch["bilibili_connection"] is not None:
            val = str(dm_patch["bilibili_connection"]).strip().lower()
            if val not in VALID_DANMAKU_CONN_CFG:
                raise ValueError(f"Invalid danmaku.bilibili_connection '{val}'.")
            bili["connection"] = val
        if "room_id" in dm_patch and dm_patch["room_id"] is not None:
            bweb["room_id"] = _parse_bounded_int(
                dm_patch["room_id"], field_name="danmaku.room_id", low=0, high=2_147_483_647
            )
        if "sessdata" in dm_patch and not is_masked_or_empty_secret(dm_patch["sessdata"]):
            bweb["sessdata"] = str(dm_patch["sessdata"]).strip()
        if "openlive_app_id" in dm_patch and dm_patch["openlive_app_id"] is not None:
            bol["app_id"] = _parse_bounded_int(
                dm_patch["openlive_app_id"],
                field_name="danmaku.openlive_app_id",
                low=0,
                high=9_999_999_999_999,
            )
        if "openlive_access_key_id" in dm_patch and not is_masked_or_empty_secret(
            dm_patch["openlive_access_key_id"]
        ):
            bol["access_key_id"] = str(dm_patch["openlive_access_key_id"]).strip()
        if "openlive_access_key_secret" in dm_patch and not is_masked_or_empty_secret(
            dm_patch["openlive_access_key_secret"]
        ):
            bol["access_key_secret"] = str(dm_patch["openlive_access_key_secret"]).strip()
        if "openlive_id_code" in dm_patch and not is_masked_or_empty_secret(
            dm_patch["openlive_id_code"]
        ):
            bol["id_code"] = str(dm_patch["openlive_id_code"]).strip()
        if "enter_welcome_cooldown_sec" in dm_patch and dm_patch["enter_welcome_cooldown_sec"] is not None:
            events["enter_welcome_cooldown_sec"] = _parse_bounded_float(
                dm_patch["enter_welcome_cooldown_sec"],
                field_name="danmaku.enter_welcome_cooldown_sec",
                low=0.0,
                high=300.0,
            )

    # 6. vision
    if isinstance(patch.get("vision"), dict):
        v_patch = patch["vision"]
        vis = merged.setdefault("vision", {})
        if "enabled" in v_patch and v_patch["enabled"] is not None:
            vis["enabled"] = bool(v_patch["enabled"])
        if "target_mode" in v_patch and v_patch["target_mode"] is not None:
            val = str(v_patch["target_mode"]).strip().lower()
            if val not in VALID_VISION_TARGET_MODES_CFG:
                raise ValueError(f"Invalid vision.target_mode '{val}'.")
            vis["target_mode"] = val
        if "target_window_keyword" in v_patch and v_patch["target_window_keyword"] is not None:
            vis["target_window_keyword"] = str(v_patch["target_window_keyword"]).strip()[:200]
        if "target_monitor_index" in v_patch and v_patch["target_monitor_index"] is not None:
            vis["target_monitor_index"] = _parse_bounded_int(
                v_patch["target_monitor_index"],
                field_name="vision.target_monitor_index",
                low=1,
                high=16,
            )
        if "poll_interval_sec" in v_patch and v_patch["poll_interval_sec"] is not None:
            vis["poll_interval_sec"] = _parse_bounded_float(
                v_patch["poll_interval_sec"],
                field_name="vision.poll_interval_sec",
                low=0.2,
                high=60.0,
            )
        if "diff_threshold" in v_patch and v_patch["diff_threshold"] is not None:
            vis["diff_threshold"] = _parse_bounded_float(
                v_patch["diff_threshold"],
                field_name="vision.diff_threshold",
                low=0.001,
                high=1.0,
            )
        if "min_llm_interval_sec" in v_patch and v_patch["min_llm_interval_sec"] is not None:
            vis["min_llm_interval_sec"] = _parse_bounded_float(
                v_patch["min_llm_interval_sec"],
                field_name="vision.min_llm_interval_sec",
                low=1.0,
                high=300.0,
            )
        if "stage_display_mode" in v_patch and v_patch["stage_display_mode"] is not None:
            val = str(v_patch["stage_display_mode"]).strip().lower()
            if val not in VALID_VISION_DISPLAY_MODES_CFG:
                raise ValueError(f"Invalid vision.stage_display_mode '{val}'.")
            vis["stage_display_mode"] = val
        if "preview_fps" in v_patch and v_patch["preview_fps"] is not None:
            vis["preview_fps"] = _parse_bounded_float(
                v_patch["preview_fps"],
                field_name="vision.preview_fps",
                low=0.2,
                high=15.0,
            )

    # 7. search
    if isinstance(patch.get("search"), dict):
        s_patch = patch["search"]
        search = merged.setdefault("search", {})
        if "enabled" in s_patch and s_patch["enabled"] is not None:
            search["enabled"] = bool(s_patch["enabled"])
        if "provider" in s_patch and s_patch["provider"] is not None:
            val = str(s_patch["provider"]).strip().lower()
            if val not in VALID_SEARCH_PROVIDERS:
                raise ValueError(f"Invalid search.provider '{val}'.")
            search["provider"] = val
        if "base_url" in s_patch and s_patch["base_url"] is not None:
            search["base_url"] = str(s_patch["base_url"]).strip()
        if "max_results" in s_patch and s_patch["max_results"] is not None:
            search["max_results"] = _parse_bounded_int(
                s_patch["max_results"], field_name="search.max_results", low=1, high=20
            )
        if "api_key" in s_patch and not is_masked_or_empty_secret(s_patch["api_key"]):
            search["api_key"] = str(s_patch["api_key"]).strip()

    # 8. safety & budget
    if isinstance(patch.get("safety"), dict):
        sf_patch = patch["safety"]
        safety = merged.setdefault("safety", {})
        if "enabled" in sf_patch and sf_patch["enabled"] is not None:
            safety["enabled"] = bool(sf_patch["enabled"])
        if "input_anti_injection" in sf_patch and sf_patch["input_anti_injection"] is not None:
            safety["input_anti_injection"] = bool(sf_patch["input_anti_injection"])
        if "llm_double_check" in sf_patch and sf_patch["llm_double_check"] is not None:
            safety["llm_double_check"] = bool(sf_patch["llm_double_check"])
        if "blocklist_file" in sf_patch and sf_patch["blocklist_file"] is not None:
            raw_bl = str(sf_patch["blocklist_file"]).strip()
            if raw_bl:
                resolved_bl = ensure_within_project_root(raw_bl, project_root)
                safety["blocklist_file"] = _rel_display_path(resolved_bl, project_root)
        if "fallback_lines" in sf_patch and isinstance(sf_patch["fallback_lines"], list):
            cleaned_lines = [
                str(line).strip()
                for line in sf_patch["fallback_lines"]
                if str(line or "").strip()
            ]
            if cleaned_lines:
                safety["fallback_lines"] = cleaned_lines
        if isinstance(sf_patch.get("budget"), dict):
            b_patch = sf_patch["budget"]
            budget = safety.setdefault("budget", {})
            for key in (
                "max_performer_calls_per_hour",
                "max_director_calls_per_hour",
                "max_vision_calls_per_hour",
                "max_safety_calls_per_hour",
            ):
                if key in b_patch and b_patch[key] is not None:
                    budget[key] = _parse_bounded_int(
                        b_patch[key],
                        field_name=f"safety.budget.{key}",
                        low=0,
                        high=100_000,
                    )

    # 9. memory
    if isinstance(patch.get("memory"), dict):
        m_patch = patch["memory"]
        mem = merged.setdefault("memory", {})
        if "short_term_turns" in m_patch and m_patch["short_term_turns"] is not None:
            mem["short_term_turns"] = _parse_bounded_int(
                m_patch["short_term_turns"],
                field_name="memory.short_term_turns",
                low=4,
                high=200,
            )
        if "summarize_every_turns" in m_patch and m_patch["summarize_every_turns"] is not None:
            mem["summarize_every_turns"] = _parse_bounded_int(
                m_patch["summarize_every_turns"],
                field_name="memory.summarize_every_turns",
                low=4,
                high=500,
            )

    return AppConfig.model_validate(merged)


def save_app_config_yaml(
    config: AppConfig,
    target_path: Path | None = None,
    *,
    project_root: Path = PROJECT_ROOT,
    create_backup: bool = True,
) -> tuple[Path, Path | None]:
    """Validate YAML round-trip and atomically persist config.yaml with optional backup."""
    resolved_target = (
        target_path.resolve()
        if target_path is not None
        else (project_root / "config" / "config.yaml").resolve()
    )
    payload = config.model_dump(mode="python")
    yaml_text = yaml.safe_dump(
        payload,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    # Round-trip validation before touching disk
    reparsed = yaml.safe_load(yaml_text)
    if not isinstance(reparsed, dict):
        raise ValueError("Serialized config YAML did not round-trip to a mapping.")
    AppConfig.model_validate(reparsed)

    backup_path = atomic_write_text(resolved_target, yaml_text, create_backup=create_backup)
    return resolved_target, backup_path


def export_editable_persona(
    persona: PersonaProfile,
    *,
    persona_source: str = "config/personas/geek_girl.yaml",
) -> dict[str, Any]:
    """Export active persona fields for frontend editing."""
    return {
        "persona_source": persona_source,
        "id": str(persona.id or "geek_girl"),
        "name": str(persona.name or "小星"),
        "english_name": str(persona.english_name or "Gemini"),
        "role_title": str(persona.role_title or ""),
        "identity": str(persona.identity or ""),
        "speaking_style": [str(item) for item in persona.speaking_style],
        "available_expressions": {str(k): str(v) for k, v in persona.available_expressions.items()},
        "default_topics": [str(item) for item in persona.default_topics],
        "whiteboard_guidelines": str(persona.whiteboard_guidelines or ""),
        "opening_greeting": str(persona.opening_greeting or ""),
        "closing_farewell": str(persona.closing_farewell or ""),
    }


def validate_and_merge_persona(
    current: PersonaProfile,
    patch: dict[str, Any],
) -> PersonaProfile:
    """Validate and merge editable fields into PersonaProfile while preserving extras."""
    if not isinstance(patch, dict):
        raise ValueError("Persona update payload must be a JSON object.")

    merged = copy.deepcopy(current.model_dump(mode="python"))

    for str_field in (
        "name",
        "english_name",
        "role_title",
        "identity",
        "whiteboard_guidelines",
        "opening_greeting",
        "closing_farewell",
    ):
        if str_field in patch and patch[str_field] is not None:
            merged[str_field] = str(patch[str_field]).strip()

    if not str(merged.get("name") or "").strip():
        raise ValueError("Persona 'name' must be non-empty.")
    if len(str(merged.get("name") or "")) > 64:
        raise ValueError("Persona 'name' cannot exceed 64 characters.")

    for list_field in ("speaking_style", "default_topics"):
        if list_field in patch and patch[list_field] is not None:
            raw_list = patch[list_field]
            if not isinstance(raw_list, list):
                raise ValueError(f"Persona '{list_field}' must be a list of strings.")
            merged[list_field] = [
                str(item).strip() for item in raw_list if str(item or "").strip()
            ][:30]

    if "available_expressions" in patch and patch["available_expressions"] is not None:
        raw_expr = patch["available_expressions"]
        if not isinstance(raw_expr, dict):
            raise ValueError("Persona 'available_expressions' must be a mapping.")
        merged["available_expressions"] = {
            str(k).strip(): str(v).strip()
            for k, v in raw_expr.items()
            if str(k).strip()
        }

    return PersonaProfile.model_validate(merged)


def save_persona_yaml(
    persona: PersonaProfile,
    target_path: Path,
    *,
    create_backup: bool = True,
) -> tuple[Path, Path | None]:
    """Round-trip validate and atomically persist persona YAML."""
    resolved = target_path.resolve()
    payload = persona.model_dump(mode="python")
    yaml_text = yaml.safe_dump(
        payload,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    reparsed = yaml.safe_load(yaml_text)
    if not isinstance(reparsed, dict):
        raise ValueError("Serialized persona YAML did not round-trip to a mapping.")
    PersonaProfile.model_validate(reparsed)

    backup_path = atomic_write_text(resolved, yaml_text, create_backup=create_backup)
    return resolved, backup_path


def validate_blocklist_text(content: str) -> tuple[list[str], int, int]:
    """Validate blocklist text rules and return (errors, literal_count, regex_count)."""
    errors: list[str] = []
    literal_count = 0
    regex_count = 0

    for line_no, raw_line in enumerate((content or "").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped[:6].lower() == "regex:":
            expr = stripped[6:].strip()
            if not expr:
                errors.append(f"第 {line_no} 行：regex: 规则不能为空。")
                continue
            try:
                re.compile(expr)
            except re.error as exc:
                errors.append(f"第 {line_no} 行：正则表达式无效 ({expr}) — {exc}")
                continue
            regex_count += 1
        else:
            literal_count += 1

    return errors, literal_count, regex_count


def resolve_blocklist_paths(
    config: AppConfig,
    project_root: Path = PROJECT_ROOT,
) -> tuple[Path, Path, bool]:
    """Return (configured_write_path, active_read_path, using_example_fallback)."""
    safety_cfg = _as_dict(config.safety)
    raw_file = str(safety_cfg.get("blocklist_file") or "config/safety/blocklist.txt").strip()
    configured = ensure_within_project_root(raw_file or "config/safety/blocklist.txt", project_root)
    example = (project_root / "config" / "safety" / "blocklist.example.txt").resolve()

    if configured.is_file():
        return configured, configured, False
    if example.is_file():
        return configured, example, True
    return configured, configured, True


def read_blocklist_payload(
    config: AppConfig,
    project_root: Path = PROJECT_ROOT,
) -> dict[str, Any]:
    """Read active blocklist text and rule counts for frontend editor."""
    configured, active_path, using_fallback = resolve_blocklist_paths(config, project_root)
    content = ""
    if active_path.is_file():
        content = active_path.read_text(encoding="utf-8-sig")
    _, literal_count, regex_count = validate_blocklist_text(content)
    return {
        "file_path": _rel_display_path(configured, project_root),
        "source_path": _rel_display_path(active_path, project_root),
        "using_example_fallback": using_fallback,
        "content": content,
        "rule_count": literal_count + regex_count,
        "literal_count": literal_count,
        "regex_count": regex_count,
    }


def save_blocklist_text(
    content: str,
    target_path: Path,
    *,
    project_root: Path = PROJECT_ROOT,
    create_backup: bool = True,
) -> tuple[Path, Path | None, int, int]:
    """Validate regex syntax and atomically write blocklist file inside project_root."""
    resolved = ensure_within_project_root(target_path, project_root)
    errors, literal_count, regex_count = validate_blocklist_text(content)
    if errors:
        raise ValueError("违禁词表校验失败：" + "；".join(errors[:5]))

    normalized = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    backup_path = atomic_write_text(resolved, normalized, create_backup=create_backup)
    return resolved, backup_path, literal_count, regex_count
