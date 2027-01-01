from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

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

CAMERA_PRESETS: dict[str, dict[str, float]] = {
    "closeup": {"scale": 1.48, "x": 0.0, "y": 0.24},
    "bust": {"scale": 1.0, "x": 0.0, "y": 0.06},
    "full": {"scale": 0.68, "x": 0.0, "y": -0.02},
    "corner_right": {"scale": 0.72, "x": 0.31, "y": 0.06},
    "corner_left": {"scale": 0.72, "x": -0.31, "y": 0.06},
}


def now_ms() -> int:
    return int(time.time() * 1000)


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
    scene: dict[str, Any] = field(default_factory=lambda: {"theme_id": "cyber_lab", "asset_name": None})
    lighting: dict[str, Any] = field(
        default_factory=lambda: {"tint_hex": "#1e293b", "intensity": 0.35, "mood": "calm"}
    )
    particles: dict[str, Any] = field(default_factory=lambda: {"preset": "none", "density": 0.0})
    whiteboard: dict[str, Any] = field(
        default_factory=lambda: {"visible": False, "title": "", "bullets": [], "footer": ""}
    )
    bgm: dict[str, Any] = field(default_factory=lambda: {"track_name": "none", "volume": 0.35})
    vision: dict[str, Any] = field(default_factory=lambda: {"visible": False, "mode": "projection"})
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
            "whiteboard": dict(self.whiteboard),
            "bgm": dict(self.bgm),
            "vision": dict(self.vision),
            "updated_at_ms": self.updated_at_ms,
        }
