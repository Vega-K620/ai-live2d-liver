from __future__ import annotations

import copy
import inspect
import json
import math
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.api.ws_hub import ConnectionHub
from app.brain.events import DirectorNote, ToolExecutionResult, normalize_note_priority
from app.stage.state import (
    BUILTIN_BGM_TRACKS,
    BUILTIN_SFX_SOUNDS,
    VALID_CAMERAS,
    VALID_LIGHTING_MOODS,
    VALID_PARTICLE_PRESETS,
    VALID_SCENE_THEMES,
    VALID_VISION_MODES,
)
from app.tools.web_search import WebSearchTool

NoteCallback = Callable[[DirectorNote], Awaitable[None] | None]
VisionModeCallback = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]

DIRECTOR_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "set_scene",
            "description": "切换直播间舞台内置主题或本地背景图（assets/backgrounds/）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "theme_id": {
                        "type": "string",
                        "enum": list(VALID_SCENE_THEMES),
                        "description": "内置动态舞台主题 ID。",
                    },
                    "asset_name": {
                        "type": "string",
                        "description": "本地背景文件名（位于 assets/backgrounds/），传 'none' 清空自定义背景。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_lighting",
            "description": "调节舞台氛围灯光颜色、强度与情绪预设。",
            "parameters": {
                "type": "object",
                "properties": {
                    "tint_hex": {
                        "type": "string",
                        "description": "十六进制色值，如 '#38bdf8' 或 '#f59e0b'。",
                    },
                    "intensity": {
                        "type": "number",
                        "description": "灯光强度，范围 0.0 ~ 1.0。",
                    },
                    "mood": {
                        "type": "string",
                        "enum": list(VALID_LIGHTING_MOODS),
                        "description": "氛围情绪预设。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_particles",
            "description": "开启或关闭舞台粒子特效并控制粒子密度。",
            "parameters": {
                "type": "object",
                "properties": {
                    "preset": {
                        "type": "string",
                        "enum": list(VALID_PARTICLE_PRESETS),
                        "description": "粒子预设类型（none 表示关闭）。",
                    },
                    "density": {
                        "type": "number",
                        "description": "粒子密度，范围 0.0 ~ 1.0。",
                    },
                },
                "required": ["preset"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_camera",
            "description": "切换 Live2D 主播镜头机位或自定义缩放与偏移。",
            "parameters": {
                "type": "object",
                "properties": {
                    "preset": {
                        "type": "string",
                        "enum": list(VALID_CAMERAS),
                        "description": "预设机位：closeup/bust/full/corner_right/corner_left。",
                    },
                    "scale": {
                        "type": "number",
                        "description": "缩放比例，范围 0.35 ~ 2.5。",
                    },
                    "x": {
                        "type": "number",
                        "description": "水平归一化偏移，范围 -0.6 ~ 0.6。",
                    },
                    "y": {
                        "type": "number",
                        "description": "垂直归一化偏移，范围 -0.6 ~ 0.6。",
                    },
                    "duration_ms": {
                        "type": "integer",
                        "description": "运镜过渡时长（毫秒，0 ~ 5000）。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_whiteboard",
            "description": "显示、更新或隐藏舞台右侧的极客科普白板与要点列表。",
            "parameters": {
                "type": "object",
                "properties": {
                    "visible": {
                        "type": "boolean",
                        "description": "是否显示科普白板。",
                    },
                    "title": {
                        "type": "string",
                        "description": "白板主标题（最多 120 字）。",
                    },
                    "bullets": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "科普要点列表（最多 6 条，每条简明扼要）。",
                    },
                    "footer": {
                        "type": "string",
                        "description": "底部脚注或提示语。",
                    },
                    "clear": {
                        "type": "boolean",
                        "description": "设为 true 时清空内容并隐藏白板。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_bgm",
            "description": "切换或关闭舞台背景音乐，并可调节音量。",
            "parameters": {
                "type": "object",
                "properties": {
                    "track_name": {
                        "type": "string",
                        "description": (
                            f"曲目名：'none' 关闭，内置曲目 {', '.join(BUILTIN_BGM_TRACKS)}，"
                            "或 assets/bgm/ 中的本地音频文件名。"
                        ),
                    },
                    "volume": {
                        "type": "number",
                        "description": "背景音乐音量，范围 0.0 ~ 1.0。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_sfx",
            "description": "触发一次性舞台提示音效或庆祝音效。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sfx_name": {
                        "type": "string",
                        "description": (
                            f"音效名：内置音效 {', '.join(BUILTIN_SFX_SOUNDS)}，"
                            "或 assets/sfx/ 中的本地音频文件名。"
                        ),
                    },
                    "volume": {
                        "type": "number",
                        "description": "音效音量，范围 0.0 ~ 1.0，默认 0.8。",
                    },
                },
                "required": ["sfx_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "实时联网检索最新科技资讯、论文或概念，并可选将摘要同步到科普白板。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "要搜索的关键词或问题。",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "返回结果条数（1 ~ 10）。",
                    },
                    "sync_to_whiteboard": {
                        "type": "boolean",
                        "description": "是否自动把检索要点同步显示到科普白板。",
                    },
                    "whiteboard_title": {
                        "type": "string",
                        "description": "同步到白板时的自定义标题（可选）。",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_vision_mode",
            "description": "开启或关闭屏幕视觉感知，并切换舞台内置投影大屏（projection）或纯透明叠 OBS（transparent）模式。",
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {
                        "type": "boolean",
                        "description": "是否开启屏幕视觉感知。",
                    },
                    "display_mode": {
                        "type": "string",
                        "enum": list(VALID_VISION_MODES),
                        "description": "舞台展示模式：projection（内置投影大屏并自动缩移 Live2D 至角落）或 transparent（隐藏大屏并开启纯透明背景叠 OBS）。",
                    },
                },
                "required": ["enabled"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inject_director_note",
            "description": "向前台表演环递送导播小纸条，引导主播下一段暖场、科普或互动话术。",
            "parameters": {
                "type": "object",
                "properties": {
                    "instruction": {
                        "type": "string",
                        "description": "给主播的具体口播引导指令。",
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["low", "normal", "high", "urgent"],
                        "description": "小纸条优先级（low/normal/high/urgent）。",
                    },
                    "topic": {
                        "type": "string",
                        "description": "可选话题标签。",
                    },
                    "ttl_sec": {
                        "type": "number",
                        "description": "可选有效期（秒），过期后自动忽略。",
                    },
                },
                "required": ["instruction"],
            },
        },
    },
]


def _parse_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"Field '{field_name}' must be a number, not boolean.")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Field '{field_name}' must be a valid number.") from exc
    if math.isnan(parsed) or math.isinf(parsed):
        raise ValueError(f"Field '{field_name}' must be a finite number.")
    return parsed


def _parse_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Field '{field_name}' must be an integer, not boolean.")
    try:
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            raise ValueError(f"Field '{field_name}' must be a finite integer.")
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Field '{field_name}' must be a valid integer.") from exc


def _parse_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError(f"Field '{field_name}' must be a boolean.")


class DirectorToolExecutor:
    """Validates and executes structured Director Loop tool calls against Stage/Hub/Search/Notes."""

    def __init__(
        self,
        hub: ConnectionHub,
        *,
        search_tool: WebSearchTool | None = None,
        on_inject_note: NoteCallback | None = None,
        on_vision_mode: VisionModeCallback | None = None,
    ) -> None:
        self.hub = hub
        self.search_tool = search_tool
        self._on_inject_note: NoteCallback | None = on_inject_note
        self._on_vision_mode: VisionModeCallback | None = on_vision_mode

    def set_note_callback(self, callback: NoteCallback | None) -> None:
        self._on_inject_note = callback

    def set_vision_mode_callback(self, callback: VisionModeCallback | None) -> None:
        self._on_vision_mode = callback

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        return copy.deepcopy(DIRECTOR_TOOL_SCHEMAS)

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        trigger: str = "director",
    ) -> ToolExecutionResult:
        clean_tool = str(tool_name or "").strip()
        clean_trigger = str(trigger or "director").strip() or "director"

        if not clean_tool:
            return await self._fail(clean_tool, clean_trigger, "Tool name must be non-empty.")

        # Normalize arguments safely
        args: dict[str, Any]
        if arguments is None:
            args = {}
        elif isinstance(arguments, str):
            try:
                decoded = json.loads(arguments)
            except ValueError as exc:
                return await self._fail(
                    clean_tool,
                    clean_trigger,
                    f"Invalid JSON arguments for '{clean_tool}': {exc}",
                )
            if not isinstance(decoded, dict):
                return await self._fail(
                    clean_tool,
                    clean_trigger,
                    f"Arguments for '{clean_tool}' must decode to a JSON object.",
                )
            args = decoded
        elif isinstance(arguments, dict):
            args = dict(arguments)
        else:
            return await self._fail(
                clean_tool,
                clean_trigger,
                f"Arguments for '{clean_tool}' must be a dict, got {type(arguments).__name__}.",
            )

        handlers = {
            "set_scene": self._exec_set_scene,
            "set_lighting": self._exec_set_lighting,
            "set_particles": self._exec_set_particles,
            "set_camera": self._exec_set_camera,
            "update_whiteboard": self._exec_update_whiteboard,
            "set_bgm": self._exec_set_bgm,
            "play_sfx": self._exec_play_sfx,
            "web_search": self._exec_web_search,
            "set_vision_mode": self._exec_set_vision_mode,
            "inject_director_note": self._exec_inject_director_note,
        }

        handler = handlers.get(clean_tool)
        if handler is None:
            return await self._fail(
                clean_tool,
                clean_trigger,
                f"Unknown director tool '{clean_tool}'.",
            )

        try:
            result = await handler(args, clean_trigger)
        except Exception as exc:
            return await self._fail(clean_tool, clean_trigger, str(exc))

        log_level = "info" if result.ok else "warning"
        await self.hub.broadcast_log(
            "director",
            f"[{clean_trigger}] {clean_tool}: {result.summary}",
            level=log_level,
            meta={"tool": clean_tool, "trigger": clean_trigger, "ok": result.ok},
        )
        return result

    async def _fail(self, tool_name: str, trigger: str, error_msg: str) -> ToolExecutionResult:
        display_tool = tool_name or "unknown"
        summary = f"导播工具 {display_tool} 执行失败：{error_msg}"
        await self.hub.broadcast_log(
            "director",
            f"[{trigger}] {display_tool} failed: {error_msg}",
            level="warning",
            meta={"tool": display_tool, "trigger": trigger, "ok": False},
        )
        return ToolExecutionResult(
            tool=display_tool,
            ok=False,
            summary=summary,
            data={},
            error=error_msg,
        )

    # ------------------------------------------------------------------
    # Tool Handlers
    # ------------------------------------------------------------------

    async def _exec_set_scene(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        payload: dict[str, Any] = {}
        if args.get("theme_id") is not None:
            payload["theme_id"] = str(args["theme_id"]).strip()
        if "asset_name" in args:
            payload["asset_name"] = args["asset_name"]
        if not payload:
            raise ValueError("set_scene requires at least 'theme_id' or 'asset_name'.")

        await self.hub.apply_stage_command("stage.scene", payload)
        scene = dict(self.hub.state.scene)
        label = scene.get("asset_name") or scene.get("theme_id")
        return ToolExecutionResult(
            tool="set_scene",
            ok=True,
            summary=f"已切换舞台场景为 {label}",
            data=scene,
        )

    async def _exec_set_lighting(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        payload: dict[str, Any] = {}
        if args.get("tint_hex") is not None:
            payload["tint_hex"] = str(args["tint_hex"]).strip()
        if args.get("intensity") is not None:
            payload["intensity"] = _parse_float(args["intensity"], "intensity")
        if args.get("mood") is not None:
            payload["mood"] = str(args["mood"]).strip()
        if not payload:
            raise ValueError("set_lighting requires at least one of 'tint_hex', 'intensity', or 'mood'.")

        await self.hub.apply_stage_command("stage.lighting", payload)
        lighting = dict(self.hub.state.lighting)
        return ToolExecutionResult(
            tool="set_lighting",
            ok=True,
            summary=f"已调整舞台灯光为 {lighting['mood']} ({lighting['tint_hex']} @ {lighting['intensity']:.2f})",
            data=lighting,
        )

    async def _exec_set_particles(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        payload: dict[str, Any] = {}
        if args.get("preset") is not None:
            payload["preset"] = str(args["preset"]).strip()
        if args.get("density") is not None:
            payload["density"] = _parse_float(args["density"], "density")
        if not payload:
            raise ValueError("set_particles requires 'preset' or 'density'.")

        await self.hub.apply_stage_command("stage.particles", payload)
        particles = dict(self.hub.state.particles)
        return ToolExecutionResult(
            tool="set_particles",
            ok=True,
            summary=f"已设置舞台粒子效果为 {particles['preset']} (密度 {particles['density']:.2f})",
            data=particles,
        )

    async def _exec_set_camera(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        payload: dict[str, Any] = {}
        if args.get("preset") is not None:
            payload["preset"] = str(args["preset"]).strip()
        if args.get("scale") is not None:
            payload["scale"] = _parse_float(args["scale"], "scale")
        if args.get("x") is not None:
            payload["x"] = _parse_float(args["x"], "x")
        if args.get("y") is not None:
            payload["y"] = _parse_float(args["y"], "y")
        if args.get("duration_ms") is not None:
            payload["duration_ms"] = _parse_int(args["duration_ms"], "duration_ms")
        if not payload:
            raise ValueError("set_camera requires at least one of 'preset', 'scale', 'x', 'y', or 'duration_ms'.")

        await self.hub.apply_stage_command("live2d.camera", payload)
        camera = dict(self.hub.state.camera)
        return ToolExecutionResult(
            tool="set_camera",
            ok=True,
            summary=f"已切换镜头机位为 {camera.get('preset', 'custom')} (scale={camera['scale']:.2f})",
            data=camera,
        )

    async def _exec_update_whiteboard(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        payload: dict[str, Any] = {}
        clear_flag = _parse_bool(args["clear"], "clear") if args.get("clear") is not None else False
        if clear_flag:
            payload["clear"] = True
        else:
            if "visible" in args and args["visible"] is not None:
                payload["visible"] = _parse_bool(args["visible"], "visible")
            if args.get("title") is not None:
                payload["title"] = str(args["title"])
            if "bullets" in args and args["bullets"] is not None:
                raw_bullets = args["bullets"]
                if not isinstance(raw_bullets, (list, tuple)):
                    raise ValueError("update_whiteboard 'bullets' must be a list of strings.")
                payload["bullets"] = [str(item) for item in raw_bullets]
            if args.get("footer") is not None:
                payload["footer"] = str(args["footer"])

            if not payload:
                raise ValueError("update_whiteboard requires at least one field or clear=True.")

            # Default visible=True when populating content without specifying visibility
            if "visible" not in payload and (payload.get("title") or payload.get("bullets")):
                payload["visible"] = True

        await self.hub.apply_stage_command("stage.whiteboard", payload)
        wb = {
            "visible": bool(self.hub.state.whiteboard["visible"]),
            "title": str(self.hub.state.whiteboard["title"]),
            "bullets": list(self.hub.state.whiteboard["bullets"]),
            "footer": str(self.hub.state.whiteboard["footer"]),
        }
        status_label = "显示" if wb["visible"] else "隐藏"
        return ToolExecutionResult(
            tool="update_whiteboard",
            ok=True,
            summary=f"已更新科普白板（{status_label}）：{wb['title'] or '空白'}",
            data=wb,
        )

    async def _exec_set_bgm(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        payload: dict[str, Any] = {}
        if args.get("track_name") is not None:
            payload["track_name"] = str(args["track_name"]).strip()
        if args.get("volume") is not None:
            payload["volume"] = _parse_float(args["volume"], "volume")
        if not payload:
            raise ValueError("set_bgm requires 'track_name' or 'volume'.")

        await self.hub.apply_stage_command("stage.bgm", payload)
        bgm = dict(self.hub.state.bgm)
        return ToolExecutionResult(
            tool="set_bgm",
            ok=True,
            summary=f"已设置背景音乐为 {bgm['track_name']} (音量 {bgm['volume']:.2f})",
            data=bgm,
        )

    async def _exec_play_sfx(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        raw_sfx = args.get("sfx_name")
        if raw_sfx is None or not str(raw_sfx).strip():
            raise ValueError("play_sfx requires non-empty 'sfx_name'.")
        payload: dict[str, Any] = {"sfx_name": str(raw_sfx).strip()}
        if args.get("volume") is not None:
            payload["volume"] = _parse_float(args["volume"], "volume")

        await self.hub.apply_stage_command("stage.sfx", payload)
        sfx = dict(self.hub.state.last_sfx or {})
        return ToolExecutionResult(
            tool="play_sfx",
            ok=True,
            summary=f"已播放舞台音效：{sfx.get('sfx_name', payload['sfx_name'])}",
            data=sfx,
        )

    async def _exec_web_search(self, args: dict[str, Any], _trigger: str) -> ToolExecutionResult:
        raw_query = args.get("query")
        if raw_query is None or not str(raw_query).strip():
            raise ValueError("web_search requires non-empty 'query'.")
        query = str(raw_query).strip()

        max_results: int | None = None
        if args.get("max_results") is not None:
            max_results = _parse_int(args["max_results"], "max_results")
            if max_results <= 0:
                raise ValueError("web_search 'max_results' must be >= 1.")

        sync_wb = (
            _parse_bool(args["sync_to_whiteboard"], "sync_to_whiteboard")
            if args.get("sync_to_whiteboard") is not None
            else False
        )
        wb_title = str(args.get("whiteboard_title") or "").strip()

        if self.search_tool is None:
            return ToolExecutionResult(
                tool="web_search",
                ok=False,
                summary="联网检索工具未初始化",
                data={"query": query, "results": []},
                error="WebSearchTool is not configured.",
            )

        res = await self.search_tool.search(query, max_results=max_results)
        if not res.get("ok"):
            err = str(res.get("error") or "Web search failed.")
            return ToolExecutionResult(
                tool="web_search",
                ok=False,
                summary=f"联网检索「{query}」失败：{err}",
                data=res,
                error=err,
            )

        results = res.get("results") or []
        if sync_wb and results:
            bullets: list[str] = []
            for item in results[:4]:
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("snippet") or "").strip()
                line = f"{title}：{snippet}" if title and snippet else (title or snippet)
                if line:
                    bullets.append(line[:180])
            if bullets:
                await self.hub.apply_stage_command(
                    "stage.whiteboard",
                    {
                        "visible": True,
                        "title": wb_title or f"实时检索：{query[:40]}",
                        "bullets": bullets,
                        "footer": f"来源：{res.get('provider', 'search')}",
                    },
                )

        summary = str(res.get("summary") or f"已检索「{query}」，共 {len(results)} 条结果")
        return ToolExecutionResult(
            tool="web_search",
            ok=True,
            summary=summary,
            data=res,
        )

    async def _exec_set_vision_mode(
        self,
        args: dict[str, Any],
        _trigger: str,
    ) -> ToolExecutionResult:
        payload: dict[str, Any] = {}
        if "enabled" in args and args["enabled"] is not None:
            payload["enabled"] = _parse_bool(args["enabled"], "enabled")

        raw_mode = args.get("display_mode")
        if raw_mode is None:
            raw_mode = args.get("mode")
        if raw_mode is not None:
            norm_mode = str(raw_mode).strip().lower()
            if norm_mode not in VALID_VISION_MODES:
                raise ValueError(
                    f"Invalid vision display_mode '{raw_mode}'. Expected one of {VALID_VISION_MODES}."
                )
            payload["mode"] = norm_mode

        if not payload:
            raise ValueError("set_vision_mode requires 'enabled' or 'display_mode'.")

        if self._on_vision_mode is not None:
            cb_res = self._on_vision_mode(payload)
            if inspect.isawaitable(cb_res):
                cb_res = await cb_res
            if isinstance(cb_res, dict) and isinstance(cb_res.get("status"), dict):
                vision_data = dict(cb_res["status"])
            else:
                vision_data = dict(self.hub.state.vision)
        else:
            await self.hub.apply_stage_command("control.vision", payload)
            vision_data = dict(self.hub.state.vision)

        enabled_flag = bool(vision_data.get("enabled", payload.get("enabled", False)))
        mode_str = str(vision_data.get("mode", payload.get("mode", "projection")))
        mode_label = "舞台投影大屏" if mode_str == "projection" else "纯透明叠 OBS"
        state_label = f"已开启看屏（{mode_label}）" if enabled_flag else f"已关闭看屏（当前模式：{mode_label}）"
        return ToolExecutionResult(
            tool="set_vision_mode",
            ok=True,
            summary=state_label,
            data=vision_data,
        )

    async def _exec_inject_director_note(
        self,
        args: dict[str, Any],
        trigger: str,
    ) -> ToolExecutionResult:
        raw_instruction = args.get("instruction")
        if raw_instruction is None or not str(raw_instruction).strip():
            raise ValueError("inject_director_note requires non-empty 'instruction'.")

        priority = normalize_note_priority(args.get("priority", "normal"))
        topic = str(args["topic"]).strip() if args.get("topic") is not None else None
        expires_at: float | None = None
        if args.get("ttl_sec") is not None:
            ttl_sec = _parse_float(args["ttl_sec"], "ttl_sec")
            if ttl_sec <= 0:
                raise ValueError("inject_director_note 'ttl_sec' must be > 0.")
            expires_at = time.time() + ttl_sec

        note = DirectorNote(
            instruction=str(raw_instruction).strip(),
            priority=priority,
            source=trigger or "director",
            topic=topic or None,
            expires_at=expires_at,
        )

        if self._on_inject_note is not None:
            cb_res = self._on_inject_note(note)
            if inspect.isawaitable(cb_res):
                await cb_res

        return ToolExecutionResult(
            tool="inject_director_note",
            ok=True,
            summary=f"已递送导播小纸条（优先级 {note.priority}）：{note.instruction[:60]}",
            data=note.to_dict(),
        )
