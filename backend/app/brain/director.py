from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from app.brain.events import (
    DirectorActionSummary,
    EventType,
    LlmResponse,
    StreamEvent,
    ToolExecutionResult,
    normalize_note_priority,
)
from app.config import PersonaProfile

if TYPE_CHECKING:
    from app.api.ws_hub import ConnectionHub
    from app.brain.llm_client import MultiSlotLlmClient
    from app.memory import MemoryStore
    from app.tools import DirectorToolExecutor


def _fallback_clock_prompt() -> str:
    now = _dt.datetime.now().astimezone()
    weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
    return f"当前本地时间：{now.strftime('%Y-%m-%d %H:%M')}（{weekdays[now.weekday()]}）"


def _get_clock_prompt() -> str:
    try:
        from app.tools import format_clock_prompt

        return str(format_clock_prompt())
    except ModuleNotFoundError as exc:
        if exc.name and not exc.name.startswith("app.tools"):
            raise
        return _fallback_clock_prompt()
    except Exception:
        return _fallback_clock_prompt()


def _is_llm_error_type(exc: BaseException, class_name: str) -> bool:
    for cls in type(exc).__mro__:
        if cls.__name__ == class_name:
            return True
    return False


_TOPIC_WHITEBOARD_PRESETS: list[tuple[tuple[str, ...], str, list[str], str]] = [
    (
        ("量子", "quantum"),
        "量子计算核心原理",
        [
            "量子比特可处于 0 与 1 的叠加态",
            "量子纠缠实现强关联并行演化",
            "当前处于含噪中等规模量子 (NISQ) 时代",
        ],
        "极客科普白板 · Quantum Lab",
    ),
    (
        ("芯片", "gpu", "算力", "tensor", "显卡", "npu"),
        "AI 芯片与算力加速",
        [
            "Tensor Core 专为矩阵乘加 (GEMM) 优化",
            "显存带宽往往是推理吞吐的关键瓶颈",
            "量化与 KV Cache 压缩显著降低部署门槛",
        ],
        "极客科普白板 · Silicon Lab",
    ),
    (
        ("kv cache", "transformer", "大模型", "llm", "推理", "ai"),
        "大模型推理加速要点",
        [
            "KV Cache 缓存历史注意力键值，避免重复计算",
            "投机解码利用小模型草稿、大模型并行校验",
            "量化与算子融合共同压低首字延迟 (TTFT)",
        ],
        "极客科普白板 · AI Architecture",
    ),
    (
        ("游戏", "渲染", "帧率", "优化", "引擎"),
        "游戏底层优化黑科技",
        [
            "LOD 多细节层次：远处模型自动降模省算力",
            "视锥与遮挡剔除：看不见的三角面直接跳过",
            "DLSS / FSR 超分辨率以低渲染分辨率换高帧率",
        ],
        "极客科普白板 · Game Engine",
    ),
]

_SEARCH_CLEAN_RE = re.compile(r"(?:帮我|请|联网|去)?(?:搜索|查一下|查询|搜一下|检索)")


class DirectorLoop:
    """Background Autonomous Director Loop: LLM tool calls + deterministic offline heuristic director."""

    def __init__(
        self,
        *,
        persona: PersonaProfile,
        hub: ConnectionHub,
        tool_executor: DirectorToolExecutor | None = None,
        llm_client: MultiSlotLlmClient | None = None,
        memory_store: MemoryStore | None = None,
        on_action: Callable[[DirectorActionSummary], None] | None = None,
        on_error: Callable[[str | None], None] | None = None,
    ) -> None:
        self.persona = persona
        self.hub = hub
        self.tool_executor = tool_executor
        self.llm_client = llm_client
        self.memory_store = memory_store
        self._on_action = on_action
        self._on_error = on_error

        self.last_action: DirectorActionSummary | None = None
        self.last_error: str | None = None
        self._warmup_topic_idx: int = 0

    def _is_llm_available(self) -> bool:
        if self.llm_client is None:
            return False
        try:
            return bool(self.llm_client.is_slot_configured("director"))
        except Exception:
            return False

    def _format_stage_state(self) -> str:
        st = self.hub.state
        return (
            f"scene={st.scene.get('theme_id')} (asset={st.scene.get('asset_name')}), "
            f"lighting={st.lighting.get('mood')}/{st.lighting.get('tint_hex')}@{st.lighting.get('intensity')}, "
            f"particles={st.particles.get('preset')}@{st.particles.get('density')}, "
            f"camera={st.camera.get('preset')}, "
            f"whiteboard={'visible:' + str(st.whiteboard.get('title')) if st.whiteboard.get('visible') else 'hidden'}, "
            f"bgm={st.bgm.get('track_name')}@{st.bgm.get('volume')}, "
            f"vision={'on:' + str(st.vision.get('mode')) if st.vision.get('enabled') else 'off'}, "
            f"speaking={st.speaking}"
        )

    async def build_messages(
        self,
        *,
        trigger: str,
        command: str | None = None,
        events: list[StreamEvent] | None = None,
        session_id: int | None = None,
    ) -> list[dict[str, str]]:
        recent_lines: list[str] = []
        if self.memory_store is not None:
            try:
                turns = await self.memory_store.get_short_term_context(limit=5, session_id=session_id)
                for turn in turns[-5:]:
                    recent_lines.append(
                        f"- [{turn.get('event_type', 'danmaku')}] {turn.get('user', '观众')}: "
                        f"{str(turn.get('content', ''))[:80]} -> {str(turn.get('ai_reply', ''))[:80]}"
                    )
            except Exception:
                pass

        system_prompt = "\n\n".join(
            [
                f"你是虚拟主播「{self.persona.name}」（{self.persona.role_title}）的后台自主导播 AI。",
                "你的职责是根据直播节奏、观众高价值互动、冷场状况或人类导演的自然语言指令，"
                "合理调用舞台工具（切场景、灯光、粒子、机位、科普白板、BGM/SFX、联网搜索）并通过 inject_director_note 给前台表演环递小纸条。",
                self.persona.whiteboard_guidelines.strip() if self.persona.whiteboard_guidelines else "",
                _get_clock_prompt(),
                f"当前舞台状态：{self._format_stage_state()}",
                "规则：优先用工具调用完成舞台编排；若无需改动舞台，可以只调用 inject_director_note 或保持静默。",
            ]
        )

        user_parts = [f"触发原因：{trigger}"]
        if command:
            user_parts.append(f"人类导演指令：{command}")
        if events:
            ev_lines = [
                f"- [{ev.event_type.value}] {ev.username}: {ev.effective_content} "
                f"(gift={ev.gift_name}, count={ev.gift_count}, value={ev.value_score:g})"
                for ev in events
            ]
            user_parts.append("相关直播事件：\n" + "\n".join(ev_lines))
        if recent_lines:
            user_parts.append("近期互动摘要：\n" + "\n".join(recent_lines))
        if trigger == "dead_air":
            topics = "；".join(self.persona.default_topics or ["AI 与硬件科技冷知识"])
            user_parts.append(
                f"直播间已短暂冷场，请挑选一个有趣的科普主题（参考：{topics}），"
                "更新舞台白板要点并通过 inject_director_note 引导主播自然暖场。"
            )
        elif trigger == "high_value_event":
            user_parts.append("收到高价值礼物/SC/上舰事件，请配合氛围粒子或音效，并递小纸条让主播热情致谢。")
        elif trigger == "scheduled":
            user_parts.append("定时巡检：如有必要可微调氛围或推进话题；若当前节奏良好可轻度调整。")

        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ]

    async def _execute_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        trigger: str,
    ) -> DirectorActionSummary | None:
        if self.tool_executor is None:
            return None

        result: ToolExecutionResult = await self.tool_executor.execute(
            tool_name,
            arguments,
            trigger=trigger,
        )
        summary = DirectorActionSummary(
            tool=result.tool,
            summary=result.summary,
            ok=result.ok,
            trigger=trigger,
        )
        self.last_action = summary
        if self._on_action is not None:
            self._on_action(summary)
        await self.hub.broadcast_log(
            "director",
            f"[{trigger}] {summary.tool}: {summary.summary}",
            level="info" if summary.ok else "warning",
            meta=summary.to_dict(),
        )
        return summary

    def _build_whiteboard_for_text(self, text: str) -> dict[str, Any]:
        lowered = text.lower()
        for keywords, title, bullets, footer in _TOPIC_WHITEBOARD_PRESETS:
            if any(kw in lowered for kw in keywords):
                return {
                    "visible": True,
                    "title": title,
                    "bullets": list(bullets),
                    "footer": footer,
                }

        # Extract concise custom title from command text
        cleaned = re.sub(r"(?:切|换|打开|开启|展示|写|更新|一下|一个|舞台|白板|科普)", " ", text).strip()
        cleaned = re.sub(r"[+＋,，。!！?？/\\]+", " ", cleaned)
        parts = [p.strip() for p in cleaned.split() if len(p.strip()) >= 2]
        topic = parts[-1][:24] if parts else "极客科普专题"
        return {
            "visible": True,
            "title": topic,
            "bullets": [
                f"核心问题：拆解「{topic}」背后的关键原理",
                "工程视角：看清性能、成本与体验之间的权衡",
                "弹幕互动：欢迎分享你的实战经验与脑洞问题",
            ],
            "footer": f"{self.persona.name}的数字实验室 · 实时话题卡",
        }

    def _plan_heuristic_command(
        self,
        command: str,
        *,
        note_priority: int = 3,
    ) -> list[tuple[str, dict[str, Any]]]:
        text = command.strip()
        lowered = text.lower()
        calls: list[tuple[str, dict[str, Any]]] = []

        # 1. Scene matching
        if any(k in lowered for k in ("星空", "观测台", "天文", "starry", "observatory")):
            calls.append(("set_scene", {"theme_id": "starry_observatory"}))
            calls.append(("set_lighting", {"tint_hex": "#7c3aed", "intensity": 0.48, "mood": "dramatic"}))
        elif any(k in lowered for k in ("书房", "暖光", "温馨", "study", "cozy")):
            calls.append(("set_scene", {"theme_id": "cozy_study"}))
            calls.append(("set_lighting", {"tint_hex": "#f59e0b", "intensity": 0.42, "mood": "warm"}))
        elif any(k in lowered for k in ("霓虹", "电音", "neon")):
            calls.append(("set_scene", {"theme_id": "neon_stage"}))
            calls.append(("set_lighting", {"tint_hex": "#ec4899", "intensity": 0.55, "mood": "neon"}))
        elif any(k in lowered for k in ("实验室", "科技台", "cyber", "lab")):
            calls.append(("set_scene", {"theme_id": "cyber_lab"}))
            calls.append(("set_lighting", {"tint_hex": "#1e293b", "intensity": 0.35, "mood": "calm"}))

        # 2. Particles matching
        if any(k in lowered for k in ("关粒子", "关闭粒子", "无粒子", "清除粒子")):
            calls.append(("set_particles", {"preset": "none", "density": 0.0}))
        elif any(k in lowered for k in ("彩带", "礼花", "庆祝", "confetti")):
            calls.append(("set_particles", {"preset": "confetti", "density": 0.8}))
        elif any(k in lowered for k in ("樱花", "sakura")):
            calls.append(("set_particles", {"preset": "sakura", "density": 0.65}))
        elif any(k in lowered for k in ("星光", "星星", "starlight")):
            calls.append(("set_particles", {"preset": "starlight", "density": 0.65}))
        elif any(k in lowered for k in ("代码雨", "黑客", "矩阵", "matrix")):
            calls.append(("set_particles", {"preset": "matrix", "density": 0.6}))
        elif any(k in lowered for k in ("下雪", "雪花", "初雪", "snow")):
            calls.append(("set_particles", {"preset": "snow", "density": 0.6}))
        elif any(k in lowered for k in ("爱心", "心动", "hearts")):
            calls.append(("set_particles", {"preset": "hearts", "density": 0.7}))
        elif any(k in lowered for k in ("光斑", "bokeh")):
            calls.append(("set_particles", {"preset": "bokeh", "density": 0.55}))

        # 3. Camera matching
        if any(k in lowered for k in ("特写", "近景", "拉近", "closeup")):
            calls.append(("set_camera", {"preset": "closeup"}))
        elif any(k in lowered for k in ("全身", "远景", "拉远", "full")):
            calls.append(("set_camera", {"preset": "full"}))
        elif any(k in lowered for k in ("右下", "corner_right")):
            calls.append(("set_camera", {"preset": "corner_right"}))
        elif any(k in lowered for k in ("左下", "corner_left")):
            calls.append(("set_camera", {"preset": "corner_left"}))
        elif any(k in lowered for k in ("半身", "默认机位", "复位镜头", "bust")):
            calls.append(("set_camera", {"preset": "bust"}))

        # 4. BGM matching
        if any(k in lowered for k in ("关闭bgm", "停止bgm", "关bgm", "静音bgm", "停止音乐")):
            calls.append(("set_bgm", {"track_name": "none", "volume": 0.0}))
        elif any(k in lowered for k in ("bgm", "背景音乐", "音乐", "lofi")):
            if any(k in lowered for k in ("星空", "星海", "starlight")):
                track = "builtin:starlight_pad"
            elif any(k in lowered for k in ("霓虹", "电音", "neon")):
                track = "builtin:neon_pulse"
            else:
                track = "builtin:lofi_lab"
            calls.append(("set_bgm", {"track_name": track, "volume": 0.35}))

        # 5. SFX matching
        if any(k in lowered for k in ("欢呼", "庆祝", "礼炮", "fanfare")):
            calls.append(("play_sfx", {"sfx_name": "builtin:fanfare", "volume": 0.8}))
        elif any(k in lowered for k in ("闪耀音效", "sparkle")):
            calls.append(("play_sfx", {"sfx_name": "builtin:sparkle", "volume": 0.75}))
        elif any(k in lowered for k in ("提示音", "音效", "chime")):
            calls.append(("play_sfx", {"sfx_name": "builtin:chime", "volume": 0.75}))

        # 6. Whiteboard matching
        if any(k in lowered for k in ("关白板", "关闭白板", "隐藏白板", "清空白板")):
            calls.append(("update_whiteboard", {"visible": False, "clear": True}))
        elif any(k in lowered for k in ("白板", "黑板", "板书", "话题卡", "科普", "暖场", "whiteboard")):
            calls.append(("update_whiteboard", self._build_whiteboard_for_text(text)))

        # 7. Vision / projection mode matching
        if any(k in lowered for k in ("关闭看屏", "关看屏", "关闭投影", "关投影", "停止看屏")):
            calls.append(("set_vision_mode", {"enabled": False}))
        elif any(k in lowered for k in ("透明看屏", "纯透明看屏", "透明模式看屏", "obs透明看屏")):
            calls.append(("set_vision_mode", {"enabled": True, "display_mode": "transparent"}))
        elif any(k in lowered for k in ("投影大屏", "开启投影", "打开投影", "开启看屏", "打开看屏")):
            calls.append(("set_vision_mode", {"enabled": True, "display_mode": "projection"}))

        # 8. Web search matching
        if any(k in lowered for k in ("搜索", "查一下", "联网", "热搜", "最新新闻")):
            query = _SEARCH_CLEAN_RE.sub("", text).strip() or text
            calls.append(("web_search", {"query": query[:80]}))

        # 8. Always inject a DirectorNote so Performer naturally speaks on the human command
        calls.append(
            (
                "inject_director_note",
                {
                    "instruction": f"执行人类导演指令并向观众自然播报：{text}",
                    "priority": note_priority,
                    "topic": text[:40],
                },
            )
        )
        return calls

    def _plan_heuristic_dead_air(self) -> list[tuple[str, dict[str, Any]]]:
        topics = self.persona.default_topics or [
            "AI 芯片与大模型推理加速",
            "游戏引擎底层优化冷知识",
            "量子计算与经典算力的核心差异",
        ]
        topic = topics[self._warmup_topic_idx % len(topics)]
        self._warmup_topic_idx += 1
        wb_args = self._build_whiteboard_for_text(topic)
        return [
            ("update_whiteboard", wb_args),
            (
                "inject_director_note",
                {
                    "instruction": f"直播间短暂安静，请结合白板要点自然发起暖场科普：{topic}",
                    "priority": 2,
                    "topic": wb_args["title"],
                },
            ),
        ]

    def _plan_heuristic_high_value(self, events: list[StreamEvent]) -> list[tuple[str, dict[str, Any]]]:
        ev = events[0]
        if ev.event_type == EventType.SUPERCHAT:
            return [
                ("set_particles", {"preset": "hearts", "density": 0.75}),
                ("play_sfx", {"sfx_name": "builtin:sparkle", "volume": 0.8}),
                (
                    "inject_director_note",
                    {
                        "instruction": f"热情感谢 {ev.username} 的醒目留言（¥{ev.value_score:g}），重点回应：{ev.effective_content[:80]}",
                        "priority": 3,
                        "topic": "醒目留言致谢",
                    },
                ),
            ]
        if ev.event_type == EventType.GUARD:
            return [
                ("set_particles", {"preset": "confetti", "density": 0.85}),
                ("play_sfx", {"sfx_name": "builtin:fanfare", "volume": 0.85}),
                (
                    "inject_director_note",
                    {
                        "instruction": f"隆重欢迎 {ev.username} 成为大航海舰长，表达惊喜与感谢！",
                        "priority": 3,
                        "topic": "上舰欢迎",
                    },
                ),
            ]
        gift_name = ev.gift_name or "大额礼物"
        return [
            ("set_particles", {"preset": "confetti", "density": 0.8}),
            ("play_sfx", {"sfx_name": "builtin:fanfare", "volume": 0.8}),
            (
                "inject_director_note",
                {
                    "instruction": f"热情感谢 {ev.username} 投喂的 {ev.gift_count} 个{gift_name}！",
                    "priority": 3,
                    "topic": "大额礼物致谢",
                },
            ),
        ]

    def _plan_heuristic_scheduled(self) -> list[tuple[str, dict[str, Any]]]:
        # Keep periodic ticks light and atmospheric
        st = self.hub.state
        if st.particles.get("preset") == "none":
            return [("set_particles", {"preset": "starlight", "density": 0.35})]
        return []

    async def _run_heuristic(
        self,
        *,
        trigger: str,
        command: str | None = None,
        events: list[StreamEvent] | None = None,
        note_priority: int = 2,
    ) -> list[DirectorActionSummary]:
        planned: list[tuple[str, dict[str, Any]]]
        if command:
            planned = self._plan_heuristic_command(command, note_priority=note_priority)
        elif trigger == "dead_air":
            planned = self._plan_heuristic_dead_air()
        elif trigger == "high_value_event" and events:
            planned = self._plan_heuristic_high_value(events)
        else:
            planned = self._plan_heuristic_scheduled()

        actions: list[DirectorActionSummary] = []
        for tool_name, arguments in planned:
            summary = await self._execute_tool(tool_name, arguments, trigger=trigger)
            if summary is not None:
                actions.append(summary)
        return actions

    async def run_decision(
        self,
        *,
        trigger: str,
        command: str | None = None,
        events: list[StreamEvent] | None = None,
        session_id: int | None = None,
        note_priority: int | str = "high",
    ) -> list[DirectorActionSummary]:
        """Run a single Director decision cycle via LLM tool calls or offline heuristic fallback."""
        norm_priority = normalize_note_priority(note_priority)

        if self.tool_executor is None:
            return []

        if not self._is_llm_available() or self.llm_client is None:
            return await self._run_heuristic(
                trigger=trigger,
                command=command,
                events=events,
                note_priority=norm_priority,
            )

        messages = await self.build_messages(
            trigger=trigger,
            command=command,
            events=events,
            session_id=session_id,
        )
        tools = self.tool_executor.get_tool_schemas()

        try:
            response: LlmResponse = await self.llm_client.complete_with_tools(
                "director",
                messages,
                tools,
            )
            self.last_error = None
            if self._on_error:
                self._on_error(None)
        except Exception as exc:
            if _is_llm_error_type(exc, "LlmNotConfiguredError"):
                return await self._run_heuristic(
                    trigger=trigger,
                    command=command,
                    events=events,
                    note_priority=norm_priority,
                )
            if _is_llm_error_type(exc, "LlmBudgetExceededError") or _is_llm_error_type(
                exc, "BudgetExceededError"
            ):
                self.last_error = str(exc)
                if self._on_error:
                    self._on_error(self.last_error)
                await self.hub.broadcast_log(
                    "budget",
                    f"Director slot budget exhausted: {exc}",
                    level="warning",
                )
                return []

            self.last_error = str(exc)
            if self._on_error:
                self._on_error(self.last_error)
            await self.hub.broadcast_log(
                "director",
                f"Director LLM call failed ({trigger}): {exc}",
                level="error",
            )
            return []

        actions: list[DirectorActionSummary] = []
        for tool_call in response.tool_calls:
            args = tool_call.arguments if isinstance(tool_call.arguments, dict) else {}
            summary = await self._execute_tool(tool_call.name, args, trigger=trigger)
            if summary is not None:
                actions.append(summary)

        # If LLM responded with guidance text but no tool calls on an explicit command/dead_air,
        # convert it into an inject_director_note so the command still reaches the Performer.
        if not actions and response.content.strip() and trigger in ("director_command", "dead_air"):
            summary = await self._execute_tool(
                "inject_director_note",
                {
                    "instruction": response.content.strip()[:300],
                    "priority": norm_priority,
                    "topic": (command or "导播引导")[:40],
                },
                trigger=trigger,
            )
            if summary is not None:
                actions.append(summary)

        return actions
