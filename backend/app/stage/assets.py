from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import AppConfig
from app.stage.state import CAMERA_PRESETS, EXPRESSION_CATALOG, VALID_MOTIONS

ASSET_CATEGORIES: tuple[str, ...] = ("backgrounds", "bgm", "sfx", "voices")

ALLOWED_EXTS_BY_CATEGORY: dict[str, set[str]] = {
    "backgrounds": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm"},
    "bgm": {".mp3", ".wav", ".ogg", ".flac", ".m4a"},
    "sfx": {".mp3", ".wav", ".ogg", ".flac", ".m4a"},
    "voices": {".wav", ".mp3", ".flac", ".ogg"},
}


def scan_assets(project_root: Path) -> dict[str, Any]:
    """Scan local assets/* directories and return URL manifests for stage/control."""
    assets_root = project_root / "assets"
    manifest: dict[str, list[dict[str, Any]]] = {}

    for category in ASSET_CATEGORIES:
        folder = assets_root / category
        items: list[dict[str, Any]] = []
        allowed_exts = ALLOWED_EXTS_BY_CATEGORY[category]
        if folder.is_dir():
            for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_file() or entry.name.startswith("."):
                    continue
                ext = entry.suffix.lower()
                if ext not in allowed_exts:
                    continue
                stat = entry.stat()
                items.append(
                    {
                        "name": entry.name,
                        "stem": entry.stem,
                        "ext": ext,
                        "size_bytes": stat.st_size,
                        "url": f"/static/assets/{category}/{entry.name}",
                    }
                )
        manifest[category] = items

    return {
        "base_url": "/static/assets",
        "categories": manifest,
        "counts": {k: len(v) for k, v in manifest.items()},
    }


def _to_static_url(raw_path: str, prefix_dir: str, static_mount: str) -> str:
    normalized = raw_path.replace("\\", "/").lstrip("/")
    prefix = f"{prefix_dir.strip('/')}/"
    if normalized.startswith(prefix):
        rel = normalized[len(prefix) :]
        return f"{static_mount.rstrip('/')}/{rel}"
    return f"{static_mount.rstrip('/')}/{Path(normalized).name}"


def inspect_live2d_model(project_root: Path, config: AppConfig) -> dict[str, Any]:
    """Inspect model_gemini/gemini.model3.json and related files for frontend metadata."""
    cubism_file = (project_root / config.live2d.cubism_core_path).resolve()
    model_json_file = (project_root / config.live2d.model_json_path).resolve()
    model_dir = model_json_file.parent

    model_info: dict[str, Any] = {
        "cubism_core_url": _to_static_url(
            config.live2d.cubism_core_path, "cubism", "/static/cubism"
        ),
        "cubism_core_exists": cubism_file.is_file(),
        "model_json_url": _to_static_url(
            config.live2d.model_json_path, "model_gemini", "/static/models/gemini"
        ),
        "model_json_exists": model_json_file.is_file(),
        "lip_sync_mode": config.live2d.lip_sync_mode,
        "default_transparent": config.live2d.default_transparent,
        "expressions": EXPRESSION_CATALOG,
        "motions": list(VALID_MOTIONS),
        "cameras": [
            {"preset": name, **vals} for name, vals in CAMERA_PRESETS.items()
        ],
        "has_physics": False,
        "has_motions": False,
        "texture_count": 0,
        "vowel_params": [],
        "parameter_count": 0,
    }

    if model_json_file.is_file():
        raw_model = json.loads(model_json_file.read_text(encoding="utf-8"))
        refs = raw_model.get("FileReferences", {})
        model_info["version"] = raw_model.get("Version")
        model_info["texture_count"] = len(refs.get("Textures", []))
        physics_rel = refs.get("Physics")
        model_info["has_physics"] = bool(physics_rel and (model_dir / physics_rel).is_file())
        model_info["has_motions"] = bool(refs.get("Motions"))
        model_info["model_expressions"] = refs.get("Expressions", [])

        display_info_rel = refs.get("DisplayInfo")
        if display_info_rel and (model_dir / display_info_rel).is_file():
            cdi = json.loads((model_dir / display_info_rel).read_text(encoding="utf-8"))
            params = cdi.get("Parameters", [])
            param_ids = {p.get("Id") for p in params if isinstance(p, dict)}
            model_info["parameter_count"] = len(params)
            expected_vowels = [
                "ParamMouthOpenY",
                "ParamA",
                "ParamI",
                "ParamU",
                "ParamE",
                "ParamO",
                "ParamSilence",
            ]
            model_info["vowel_params"] = [p for p in expected_vowels if p in param_ids]

    return model_info
