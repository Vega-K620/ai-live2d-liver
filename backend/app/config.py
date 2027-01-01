from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config" / "config.example.yaml"
DEFAULT_PERSONA_PATH = PROJECT_ROOT / "config" / "personas" / "geek_girl.yaml"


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
