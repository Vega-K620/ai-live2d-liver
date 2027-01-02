from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

_UNSET: Any = object()
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_BUILTIN_KEY_RE = re.compile(r"^builtin:[a-zA-Z0-9_-]{1,48}$")

VALID_EXPRESSIONS: tuple[str, ...] = (
    "normal",
    "happy",
    "blush",
    "star_eyes",
    "heart_eyes",
    "cry",
    "dark",
    "angry",
    "sweat",
)

VALID_MOTIONS: tuple[str, ...] = (
    "nod",
    "shake",
    "tilt",
    "lean_in",
    "surprised",
    "celebrate",
)

VALID_CAMERAS: tuple[str, ...] = (
    "closeup",
    "bust",
    "full",
    "corner_right",
    "corner_left",
)

VALID_LIP_SYNC_MODES: tuple[str, ...] = ("vowel_hybrid", "volume_only")

VALID_GAZE_TARGETS: tuple[str, ...] = ("auto", "camera", "whiteboard", "thinking", "danmaku")

VALID_SCENE_THEMES: tuple[str, ...] = (
    "cyber_lab",
    "cozy_study",
    "starry_observatory",
    "neon_stage",
)

VALID_LIGHTING_MOODS: tuple[str, ...] = (
    "calm",
    "warm",
    "energetic",
    "dramatic",
    "cozy",
    "neon",
)

VALID_PARTICLE_PRESETS: tuple[str, ...] = (
    "none",
    "starlight",
    "matrix",
    "bokeh",
    "sakura",
    "snow",
    "confetti",
    "hearts",
)

VALID_GIFT_TIERS: tuple[str, ...] = (
    "small",
    "medium",
    "large",
    "superchat",
    "guard",
)

VALID_VISION_MODES: tuple[str, ...] = (
    "projection",
    "transparent",
)

VALID_VISION_TARGET_MODES: tuple[str, ...] = (
    "window",
    "monitor",
)

BUILTIN_BGM_TRACKS: tuple[str, ...] = (
    "builtin:lofi_lab",
    "builtin:starlight_pad",
    "builtin:neon_pulse",
)

BUILTIN_SFX_SOUNDS: tuple[str, ...] = (
    "builtin:chime",
    "builtin:sparkle",
    "builtin:fanfare",
    "builtin:pop",
    "builtin:alert",
)

EXPRESSION_CATALOG: list[dict[str, Any]] = [
    {
        "key": "normal",
        "label": "默认自然",
        "file": None,
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
    {
        "key": "happy",
        "label": "眯眼开心笑",
        "file": "happy.exp3.json",
        "pause_blink": True,
        "mouth_open_add": 0.35,
    },
    {
        "key": "blush",
        "label": "害羞脸红",
        "file": "blush.exp3.json",
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
    {
        "key": "star_eyes",
        "label": "星星眼",
        "file": "star_eyes.exp3.json",
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
    {
        "key": "heart_eyes",
        "label": "爱心眼",
        "file": "heart_eyes.exp3.json",
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
    {
        "key": "cry",
        "label": "委屈泪眼",
        "file": "cry.exp3.json",
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
    {
        "key": "dark",
        "label": "黑脸无语",
        "file": "dark.exp3.json",
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
    {
        "key": "angry",
        "label": "生气鼓嘴",
        "file": "angry.exp3.json",
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
    {
        "key": "sweat",
        "label": "汗颜流汗",
        "file": "sweat.exp3.json",
        "pause_blink": False,
        "mouth_open_add": 0.0,
    },
]

SCENE_THEMES_CATALOG: list[dict[str, str]] = [
    {"theme_id": "cyber_lab", "label": "极客实验室", "subtitle": "全息网格 · 科技蓝"},
    {"theme_id": "cozy_study", "label": "暖光书房", "subtitle": "琥珀台灯 · 静谧木质"},
    {"theme_id": "starry_observatory", "label": "星空观测台", "subtitle": "极光星云 · 穹顶星海"},
    {"theme_id": "neon_stage", "label": "霓虹电音台", "subtitle": "赛博霓虹 · 脉冲光束"},
]

CAMERA_PRESETS: dict[str, dict[str, float]] = {
    "closeup": {"scale": 1.48, "x": 0.0, "y": 0.24},
    "bust": {"scale": 1.0, "x": 0.0, "y": 0.06},
    "full": {"scale": 0.68, "x": 0.0, "y": -0.02},
    "corner_right": {"scale": 0.72, "x": 0.31, "y": 0.06},
    "corner_left": {"scale": 0.72, "x": -0.31, "y": 0.06},
}


def now_ms() -> int:
    return int(time.time() * 1000)


def default_vision_state() -> dict[str, Any]:
    return {
        "enabled": False,
        "visible": False,
        "mode": "projection",
        "target_mode": "window",
        "target_window_keyword": "",
        "target_monitor_index": 1,
        "target_label": "",
        "poll_interval_sec": 2.0,
        "diff_threshold": 0.08,
        "min_llm_interval_sec": 15.0,
        "preview_fps": 2.0,
        "last_diff": 0.0,
        "last_observation": "",
        "last_observation_at": None,
        "last_frame_at": None,
        "last_error": None,
        "frame_width": 0,
        "frame_height": 0,
        "mock_mode": False,
    }


def _normalize_hex_color(raw: str) -> str:
    value = str(raw).strip()
    if not _HEX_COLOR_RE.match(value):
        raise ValueError(f"Invalid hex color '{raw}'. Expected '#RGB' or '#RRGGBB'.")
    if len(value) == 4:
        r, g, b = value[1], value[2], value[3]
        return f"#{r}{r}{g}{g}{b}{b}".lower()
    return value.lower()


def _validate_asset_name(raw: str, *, field_name: str, allow_builtin: bool = False) -> str:
    value = str(raw).strip()
    if not value:
        raise ValueError(f"Field '{field_name}' must be non-empty.")
    if len(value) > 160:
        raise ValueError(f"Field '{field_name}' exceeds maximum length (160).")
    if allow_builtin and value.startswith("builtin:"):
        if not _BUILTIN_KEY_RE.match(value):
            raise ValueError(f"Invalid builtin identifier '{value}' for '{field_name}'.")
        return value
    if "/" in value or "\\" in value or ".." in value or "\x00" in value:
        raise ValueError(f"Unsafe path characters in '{field_name}': '{value}'.")
    return value


@dataclass
class StageState:
    expression: str = "normal"
    transparent: bool = False
    lip_sync_mode: str = "vowel_hybrid"
    camera: dict[str, Any] = field(
        default_factory=lambda: {
            "preset": "bust",
            "scale": CAMERA_PRESETS["bust"]["scale"],
            "x": CAMERA_PRESETS["bust"]["x"],
            "y": CAMERA_PRESETS["bust"]["y"],
            "duration_ms": 600,
        }
    )
    gaze: dict[str, Any] = field(default_factory=lambda: {"target": "auto", "x": 0.0, "y": 0.0})
    last_motion: dict[str, Any] | None = None
    speaking: bool = False
    active_utterance_id: str | None = None
    scene: dict[str, Any] = field(
        default_factory=lambda: {
            "theme_id": "cyber_lab",
            "asset_name": None,
            "asset_url": None,
        }
    )
    lighting: dict[str, Any] = field(
        default_factory=lambda: {"tint_hex": "#1e293b", "intensity": 0.35, "mood": "calm"}
    )
    particles: dict[str, Any] = field(default_factory=lambda: {"preset": "none", "density": 0.0})
    whiteboard: dict[str, Any] = field(
        default_factory=lambda: {"visible": False, "title": "", "bullets": [], "footer": ""}
    )
    bgm: dict[str, Any] = field(
        default_factory=lambda: {"track_name": "none", "track_url": None, "volume": 0.35}
    )
    last_sfx: dict[str, Any] | None = None
    last_gift_fx: dict[str, Any] | None = None
    vision: dict[str, Any] = field(default_factory=default_vision_state)
    updated_at_ms: int = field(default_factory=now_ms)

    def set_expression(self, expression: str) -> dict[str, Any]:
        if expression not in VALID_EXPRESSIONS:
            raise ValueError(
                f"Invalid expression '{expression}'. Expected one of {VALID_EXPRESSIONS}."
            )
        self.expression = expression
        self.updated_at_ms = now_ms()
        return {"expression": self.expression}

    def record_motion(
        self,
        motion: str,
        *,
        intensity: float = 1.0,
        duration_ms: int | None = None,
    ) -> dict[str, Any]:
        if motion not in VALID_MOTIONS:
            raise ValueError(f"Invalid motion '{motion}'. Expected one of {VALID_MOTIONS}.")
        clamped_intensity = max(0.2, min(2.0, float(intensity)))
        payload: dict[str, Any] = {
            "motion": motion,
            "intensity": clamped_intensity,
            "triggered_at_ms": now_ms(),
        }
        if duration_ms is not None:
            payload["duration_ms"] = max(200, min(5000, int(duration_ms)))
        self.last_motion = payload
        self.updated_at_ms = payload["triggered_at_ms"]
        return dict(payload)

    def set_camera(
        self,
        *,
        preset: str | None = None,
        scale: float | None = None,
        x: float | None = None,
        y: float | None = None,
        duration_ms: int | None = None,
    ) -> dict[str, Any]:
        next_camera = dict(self.camera)
        if preset is not None:
            if preset not in VALID_CAMERAS:
                raise ValueError(f"Invalid camera preset '{preset}'. Expected one of {VALID_CAMERAS}.")
            base = CAMERA_PRESETS[preset]
            next_camera["preset"] = preset
            next_camera["scale"] = base["scale"]
            next_camera["x"] = base["x"]
            next_camera["y"] = base["y"]
        if scale is not None:
            next_camera["scale"] = max(0.35, min(2.5, float(scale)))
        if x is not None:
            next_camera["x"] = max(-0.6, min(0.6, float(x)))
        if y is not None:
            next_camera["y"] = max(-0.6, min(0.6, float(y)))
        if duration_ms is not None:
            next_camera["duration_ms"] = max(0, min(5000, int(duration_ms)))

        self.camera = next_camera
        self.updated_at_ms = now_ms()
        return dict(self.camera)

    def set_transparent(self, transparent: bool) -> dict[str, Any]:
        self.transparent = bool(transparent)
        self.updated_at_ms = now_ms()
        return {"transparent": self.transparent}

    def set_lip_sync_mode(self, mode: str) -> dict[str, Any]:
        if mode not in VALID_LIP_SYNC_MODES:
            raise ValueError(f"Invalid lip_sync_mode '{mode}'. Expected one of {VALID_LIP_SYNC_MODES}.")
        self.lip_sync_mode = mode
        self.updated_at_ms = now_ms()
        return {"mode": self.lip_sync_mode}

    def set_gaze(
        self,
        *,
        target: str = "auto",
        x: float | None = None,
        y: float | None = None,
    ) -> dict[str, Any]:
        if target not in VALID_GAZE_TARGETS:
            raise ValueError(f"Invalid gaze target '{target}'. Expected one of {VALID_GAZE_TARGETS}.")
        next_gaze = {
            "target": target,
            "x": max(-1.0, min(1.0, float(x))) if x is not None else 0.0,
            "y": max(-1.0, min(1.0, float(y))) if y is not None else 0.0,
        }
        self.gaze = next_gaze
        self.updated_at_ms = now_ms()
        return dict(self.gaze)

    def set_scene(
        self,
        *,
        theme_id: str | None = None,
        asset_name: Any = _UNSET,
    ) -> dict[str, Any]:
        if theme_id is None and asset_name is _UNSET:
            raise ValueError("stage.scene requires at least 'theme_id' or 'asset_name'.")

        next_scene = dict(self.scene)
        if theme_id is not None:
            if theme_id not in VALID_SCENE_THEMES:
                raise ValueError(
                    f"Invalid scene theme_id '{theme_id}'. Expected one of {VALID_SCENE_THEMES}."
                )
            next_scene["theme_id"] = theme_id
            # Switching theme explicitly clears active local background unless asset_name is also provided.
            if asset_name is _UNSET:
                next_scene["asset_name"] = None
                next_scene["asset_url"] = None

        if asset_name is not _UNSET:
            if asset_name is None or str(asset_name).strip().lower() in ("", "none"):
                next_scene["asset_name"] = None
                next_scene["asset_url"] = None
            else:
                clean_name = _validate_asset_name(str(asset_name), field_name="asset_name")
                next_scene["asset_name"] = clean_name
                next_scene["asset_url"] = f"/static/assets/backgrounds/{clean_name}"

        self.scene = next_scene
        self.updated_at_ms = now_ms()
        return dict(self.scene)

    def set_lighting(
        self,
        *,
        tint_hex: str | None = None,
        intensity: float | None = None,
        mood: str | None = None,
    ) -> dict[str, Any]:
        if tint_hex is None and intensity is None and mood is None:
            raise ValueError("stage.lighting requires at least one of 'tint_hex', 'intensity', or 'mood'.")

        next_lighting = dict(self.lighting)
        if tint_hex is not None:
            next_lighting["tint_hex"] = _normalize_hex_color(tint_hex)
        if intensity is not None:
            next_lighting["intensity"] = round(max(0.0, min(1.0, float(intensity))), 3)
        if mood is not None:
            if mood not in VALID_LIGHTING_MOODS:
                raise ValueError(
                    f"Invalid lighting mood '{mood}'. Expected one of {VALID_LIGHTING_MOODS}."
                )
            next_lighting["mood"] = mood

        self.lighting = next_lighting
        self.updated_at_ms = now_ms()
        return dict(self.lighting)

    def set_particles(
        self,
        *,
        preset: str | None = None,
        density: float | None = None,
    ) -> dict[str, Any]:
        if preset is None and density is None:
            raise ValueError("stage.particles requires 'preset' or 'density'.")

        next_particles = dict(self.particles)
        if preset is not None:
            if preset not in VALID_PARTICLE_PRESETS:
                raise ValueError(
                    f"Invalid particle preset '{preset}'. Expected one of {VALID_PARTICLE_PRESETS}."
                )
            next_particles["preset"] = preset
            if density is None:
                if preset == "none":
                    next_particles["density"] = 0.0
                elif float(next_particles.get("density", 0.0)) <= 0.0:
                    next_particles["density"] = 0.6

        if density is not None:
            next_particles["density"] = round(max(0.0, min(1.0, float(density))), 3)

        self.particles = next_particles
        self.updated_at_ms = now_ms()
        return dict(self.particles)

    def set_whiteboard(
        self,
        *,
        visible: bool | None = None,
        title: str | None = None,
        bullets: list[str] | tuple[str, ...] | None = None,
        footer: str | None = None,
        clear: bool = False,
    ) -> dict[str, Any]:
        if clear:
            self.whiteboard = {
                "visible": False,
                "title": "",
                "bullets": [],
                "footer": "",
            }
            self.updated_at_ms = now_ms()
            return {
                "visible": False,
                "title": "",
                "bullets": [],
                "footer": "",
            }

        if visible is None and title is None and bullets is None and footer is None:
            raise ValueError("stage.whiteboard requires at least one field or clear=True.")

        next_wb = {
            "visible": bool(self.whiteboard["visible"]),
            "title": str(self.whiteboard["title"]),
            "bullets": list(self.whiteboard["bullets"]),
            "footer": str(self.whiteboard["footer"]),
        }
        if visible is not None:
            next_wb["visible"] = bool(visible)
        if title is not None:
            next_wb["title"] = str(title).strip()[:120]
        if bullets is not None:
            if not isinstance(bullets, (list, tuple)):
                raise ValueError("stage.whiteboard 'bullets' must be a list of strings.")
            cleaned: list[str] = []
            for item in bullets:
                text = str(item).strip()
                if text:
                    cleaned.append(text[:200])
                if len(cleaned) >= 6:
                    break
            next_wb["bullets"] = cleaned
        if footer is not None:
            next_wb["footer"] = str(footer).strip()[:120]

        self.whiteboard = next_wb
        self.updated_at_ms = now_ms()
        return {
            "visible": next_wb["visible"],
            "title": next_wb["title"],
            "bullets": list(next_wb["bullets"]),
            "footer": next_wb["footer"],
        }

    def set_bgm(
        self,
        *,
        track_name: str | None = None,
        volume: float | None = None,
    ) -> dict[str, Any]:
        if track_name is None and volume is None:
            raise ValueError("stage.bgm requires 'track_name' or 'volume'.")

        next_bgm = dict(self.bgm)
        if track_name is not None:
            raw = str(track_name).strip()
            if not raw or raw.lower() == "none":
                next_bgm["track_name"] = "none"
                next_bgm["track_url"] = None
            else:
                clean = _validate_asset_name(raw, field_name="track_name", allow_builtin=True)
                next_bgm["track_name"] = clean
                next_bgm["track_url"] = None if clean.startswith("builtin:") else f"/static/assets/bgm/{clean}"

        if volume is not None:
            next_bgm["volume"] = round(max(0.0, min(1.0, float(volume))), 3)

        self.bgm = next_bgm
        self.updated_at_ms = now_ms()
        return dict(self.bgm)

    def record_sfx(
        self,
        sfx_name: str,
        *,
        volume: float = 0.8,
    ) -> dict[str, Any]:
        clean = _validate_asset_name(sfx_name, field_name="sfx_name", allow_builtin=True)
        clamped_volume = round(max(0.0, min(1.0, float(volume))), 3)
        payload: dict[str, Any] = {
            "sfx_name": clean,
            "sfx_url": None if clean.startswith("builtin:") else f"/static/assets/sfx/{clean}",
            "volume": clamped_volume,
            "triggered_at_ms": now_ms(),
        }
        self.last_sfx = payload
        self.updated_at_ms = payload["triggered_at_ms"]
        return dict(payload)

    def record_gift_fx(
        self,
        *,
        user: str,
        gift_name: str,
        count: int = 1,
        tier: str = "small",
        message: str = "",
    ) -> dict[str, Any]:
        clean_user = str(user).strip()[:64]
        clean_gift = str(gift_name).strip()[:64]
        if not clean_user:
            raise ValueError("stage.gift_fx requires non-empty 'user'.")
        if not clean_gift:
            raise ValueError("stage.gift_fx requires non-empty 'gift_name'.")
        if tier not in VALID_GIFT_TIERS:
            raise ValueError(f"Invalid gift_fx tier '{tier}'. Expected one of {VALID_GIFT_TIERS}.")
        clamped_count = max(1, min(99999, int(count)))
        clean_msg = str(message).strip()[:160]
        payload: dict[str, Any] = {
            "fx_id": f"gift_{uuid.uuid4().hex[:8]}",
            "user": clean_user,
            "gift_name": clean_gift,
            "count": clamped_count,
            "tier": tier,
            "message": clean_msg,
            "triggered_at_ms": now_ms(),
        }
        self.last_gift_fx = payload
        self.updated_at_ms = payload["triggered_at_ms"]
        return dict(payload)

    def set_vision(
        self,
        *,
        enabled: bool | None = None,
        visible: bool | None = None,
        mode: str | None = None,
        target_mode: str | None = None,
        target_window_keyword: str | None = None,
        target_monitor_index: int | None = None,
        target_label: str | None = None,
        poll_interval_sec: float | None = None,
        diff_threshold: float | None = None,
        min_llm_interval_sec: float | None = None,
        preview_fps: float | None = None,
        last_diff: float | None = None,
        last_observation: str | None = None,
        last_observation_at: Any = _UNSET,
        last_frame_at: Any = _UNSET,
        last_error: Any = _UNSET,
        frame_width: int | None = None,
        frame_height: int | None = None,
        mock_mode: bool | None = None,
    ) -> dict[str, Any]:
        next_vision = default_vision_state()
        next_vision.update(self.vision)

        if enabled is not None:
            next_vision["enabled"] = bool(enabled)

        if mode is not None:
            norm_mode = str(mode).strip().lower()
            if norm_mode not in VALID_VISION_MODES:
                raise ValueError(
                    f"Invalid vision mode '{mode}'. Expected one of {VALID_VISION_MODES}."
                )
            next_vision["mode"] = norm_mode

        if target_mode is not None:
            norm_target = str(target_mode).strip().lower()
            if norm_target not in VALID_VISION_TARGET_MODES:
                raise ValueError(
                    f"Invalid vision target_mode '{target_mode}'. Expected one of {VALID_VISION_TARGET_MODES}."
                )
            next_vision["target_mode"] = norm_target

        if target_window_keyword is not None:
            next_vision["target_window_keyword"] = str(target_window_keyword).strip()[:200]

        if target_monitor_index is not None:
            next_vision["target_monitor_index"] = max(1, min(16, int(target_monitor_index)))

        if target_label is not None:
            next_vision["target_label"] = str(target_label).strip()[:200]

        if poll_interval_sec is not None:
            next_vision["poll_interval_sec"] = round(max(0.2, min(60.0, float(poll_interval_sec))), 3)

        if diff_threshold is not None:
            next_vision["diff_threshold"] = round(max(0.001, min(1.0, float(diff_threshold))), 4)

        if min_llm_interval_sec is not None:
            next_vision["min_llm_interval_sec"] = round(
                max(1.0, min(300.0, float(min_llm_interval_sec))), 2
            )

        if preview_fps is not None:
            next_vision["preview_fps"] = round(max(0.2, min(15.0, float(preview_fps))), 2)

        if last_diff is not None:
            next_vision["last_diff"] = round(max(0.0, min(1.0, float(last_diff))), 4)

        if last_observation is not None:
            next_vision["last_observation"] = str(last_observation).strip()[:1000]

        if last_observation_at is not _UNSET:
            next_vision["last_observation_at"] = (
                int(last_observation_at) if last_observation_at is not None else None
            )

        if last_frame_at is not _UNSET:
            next_vision["last_frame_at"] = int(last_frame_at) if last_frame_at is not None else None

        if last_error is not _UNSET:
            next_vision["last_error"] = (
                str(last_error).strip()[:300] if last_error is not None and str(last_error).strip() else None
            )

        if frame_width is not None:
            next_vision["frame_width"] = max(0, int(frame_width))

        if frame_height is not None:
            next_vision["frame_height"] = max(0, int(frame_height))

        if mock_mode is not None:
            next_vision["mock_mode"] = bool(mock_mode)

        if next_vision["mode"] == "transparent":
            next_vision["visible"] = False
        elif visible is not None:
            next_vision["visible"] = bool(visible)
        elif enabled is not None or mode is not None:
            next_vision["visible"] = bool(next_vision["enabled"]) and next_vision["mode"] == "projection"

        self.vision = next_vision
        self.updated_at_ms = now_ms()
        return dict(self.vision)

    def set_speaking(self, speaking: bool, utterance_id: str | None = None) -> None:
        self.speaking = bool(speaking)
        self.active_utterance_id = utterance_id if speaking else None
        self.updated_at_ms = now_ms()

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "expression": self.expression,
            "camera": dict(self.camera),
            "transparent": self.transparent,
            "lip_sync_mode": self.lip_sync_mode,
            "gaze": dict(self.gaze),
            "last_motion": dict(self.last_motion) if self.last_motion else None,
            "speaking": self.speaking,
            "active_utterance_id": self.active_utterance_id,
            "scene": dict(self.scene),
            "lighting": dict(self.lighting),
            "particles": dict(self.particles),
            "whiteboard": {
                "visible": bool(self.whiteboard["visible"]),
                "title": str(self.whiteboard["title"]),
                "bullets": list(self.whiteboard["bullets"]),
                "footer": str(self.whiteboard["footer"]),
            },
            "bgm": dict(self.bgm),
            "last_sfx": dict(self.last_sfx) if self.last_sfx else None,
            "last_gift_fx": dict(self.last_gift_fx) if self.last_gift_fx else None,
            "vision": dict(self.vision),
            "updated_at_ms": self.updated_at_ms,
        }
