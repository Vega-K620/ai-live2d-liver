from __future__ import annotations

import asyncio
import inspect
import time
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.brain.director import DirectorLoop
from app.brain.events import (
    DirectorActionSummary,
    DirectorNote,
    EventType,
    RuntimeState,
    StreamEvent,
    ToolExecutionResult,
    VALID_LLM_SLOTS,
    VALID_POWER_ACTIONS,
    default_budget_snapshot,
    normalize_note_priority,
)
from app.brain.performer import PerformerLoop
from app.brain.queue import StreamEventQueue
from app.config import AppConfig, PersonaProfile
from app.stage.state import VALID_GIFT_TIERS

if TYPE_CHECKING:
    from app.api.ws_hub import ConnectionHub
    from app.brain.llm_client import MultiSlotLlmClient
    from app.memory import MemoryStore
    from app.safety import HourlyBudgetLimiter, SafetyGuard
    from app.tools import DirectorToolExecutor, WebSearchTool
    from app.tts.manager import TtsPipelineManager

_USER_SCREENED_EVENT_TYPES: frozenset[EventType] = frozenset(
    {
        EventType.DANMAKU,
        EventType.SUPERCHAT,
        EventType.GUARD,
        EventType.GIFT,
        EventType.FOLLOW,
        EventType.ENTER,
    }
)


def _optional_import(module_path: str, symbol: str) -> Any | None:
    """Import a sibling Phase 3 symbol, returning None only when that sibling module is absent."""
    try:
        mod = __import__(module_path, fromlist=[symbol])
        return getattr(mod, symbol)
    except ModuleNotFoundError as exc:
        top = module_path.split(".", 2)
        prefix = ".".join(top[:2]) if len(top) >= 2 else module_path
        if exc.name and (exc.name == module_path or exc.name.startswith(prefix)):
            return None
        raise
    except ImportError:
        return None


class _FallbackStageToolExecutor:
    """Minimal stage/note tool executor used only if sibling app.tools is not installed yet."""

    def __init__(
        self,
        hub: ConnectionHub,
        *,
        on_inject_note: Callable[[DirectorNote], Awaitable[None] | None] | None = None,
    ) -> None:
        self.hub = hub
        self._on_inject_note = on_inject_note

    def set_note_callback(
        self,
        callback: Callable[[DirectorNote], Awaitable[None] | None] | None,
    ) -> None:
        self._on_inject_note = callback

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        return [
            {"type": "function", "function": {"name": name, "parameters": {"type": "object", "properties": {}}}}
            for name in (
                "set_scene",
                "set_lighting",
                "set_particles",
                "set_camera",
                "update_whiteboard",
                "set_bgm",
                "play_sfx",
                "web_search",
                "inject_director_note",
            )
        ]

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        trigger: str = "director",
    ) -> ToolExecutionResult:
        del trigger
        args = dict(arguments or {})
        stage_map = {
            "set_scene": "stage.scene",
            "set_lighting": "stage.lighting",
            "set_particles": "stage.particles",
            "set_camera": "live2d.camera",
            "update_whiteboard": "stage.whiteboard",
            "set_bgm": "stage.bgm",
            "play_sfx": "stage.sfx",
        }
        try:
            if tool_name in stage_map:
                await self.hub.apply_stage_command(stage_map[tool_name], args)
                return ToolExecutionResult(
                    tool=tool_name,
                    ok=True,
                    summary=f"{tool_name} applied ({args})",
                    data=args,
                )
            if tool_name == "inject_director_note":
                note = DirectorNote(
                    instruction=str(args.get("instruction", "")).strip(),
                    priority=normalize_note_priority(args.get("priority", 1)),
                    topic=args.get("topic"),
                    source="director",
                )
                if self._on_inject_note is not None:
                    res = self._on_inject_note(note)
                    if inspect.isawaitable(res):
                        await res
                return ToolExecutionResult(
                    tool=tool_name,
                    ok=True,
                    summary=f"Injected note: {note.instruction[:80]}",
                    data=note.to_dict(),
                )
            if tool_name == "web_search":
                query = str(args.get("query", "")).strip()
                return ToolExecutionResult(
                    tool=tool_name,
                    ok=True,
                    summary=f"Search unavailable in isolated mode: {query}",
                    data={"query": query, "results": []},
                )
            return ToolExecutionResult(
                tool=tool_name,
                ok=False,
                summary=f"Unknown tool: {tool_name}",
                error=f"Unknown tool '{tool_name}'",
            )
        except Exception as exc:
            return ToolExecutionResult(
                tool=tool_name,
                ok=False,
                summary=f"{tool_name} failed: {exc}",
                error=str(exc),
            )


class BrainOrchestrator:
    """Unified Phase 3 autonomous brain controller coordinating Performer, Director, Safety, and Memory."""

    def __init__(
        self,
        config: AppConfig,
        persona: PersonaProfile | None,
        project_root: Path,
        hub: ConnectionHub,
        tts_manager: TtsPipelineManager,
        *,
        llm_client: MultiSlotLlmClient | None = None,
        safety_guard: SafetyGuard | None = None,
        memory_store: MemoryStore | None = None,
        tool_executor: DirectorToolExecutor | None = None,
        budget_limiter: HourlyBudgetLimiter | None = None,
        search_tool: WebSearchTool | None = None,
        event_queue: StreamEventQueue | None = None,
        clock: Callable[[], float] | None = None,
        director_interval_sec: float | None = None,
        dead_air_sec: float | None = None,
    ) -> None:
        self.config = config
        self.persona = persona if persona is not None else PersonaProfile()
        self.project_root = Path(project_root).resolve()
        self.hub = hub
        self.tts_manager = tts_manager
        self._clock: Callable[[], float] = clock or time.time

        autonomy_cfg = config.autonomy if isinstance(config.autonomy, dict) else {}
        danmaku_events_cfg = (
            config.danmaku.get("events", {}) if isinstance(config.danmaku, dict) else {}
        )
        if not isinstance(danmaku_events_cfg, dict):
            danmaku_events_cfg = {}

        self.director_interval_sec = max(
            0.05,
            float(
                director_interval_sec
                if director_interval_sec is not None
                else autonomy_cfg.get("director_interval_sec", 30.0)
            ),
        )
        self.dead_air_sec = max(
            0.05,
            float(
                dead_air_sec
                if dead_air_sec is not None
                else autonomy_cfg.get("dead_air_sec", 18.0)
            ),
        )

        # 1. Event Queue
        self.event_queue: StreamEventQueue = event_queue or StreamEventQueue(
            stale_danmaku_sec=float(autonomy_cfg.get("stale_danmaku_sec", 45.0)),
            max_danmaku_batch=int(autonomy_cfg.get("max_danmaku_batch", 5)),
            enter_welcome_cooldown_sec=float(danmaku_events_cfg.get("enter_welcome_cooldown_sec", 15.0)),
            clock=self._clock,
        )

        # 2. MemoryStore (lazy sibling default if available)
        self.memory_store: Any | None = memory_store
        if self.memory_store is None:
            memory_cls = _optional_import("app.memory", "MemoryStore")
            if memory_cls is not None:
                mem_cfg = config.memory if isinstance(config.memory, dict) else {}
                raw_db = Path(str(mem_cfg.get("sqlite_path", "data/memory.db")))
                db_path = raw_db if raw_db.is_absolute() else (self.project_root / raw_db).resolve()
                self.memory_store = memory_cls(
                    db_path,
                    short_term_turns=int(mem_cfg.get("short_term_turns", 24)),
                )

        # 3. HourlyBudgetLimiter (lazy sibling default if available)
        self.budget_limiter: Any | None = budget_limiter
        if self.budget_limiter is None:
            limiter_cls = _optional_import("app.safety", "HourlyBudgetLimiter")
            if limiter_cls is not None:
                safety_cfg = config.safety if isinstance(config.safety, dict) else {}
                self.budget_limiter = limiter_cls(
                    safety_cfg.get("budget"),
                    window_sec=3600,
                )
        if self.budget_limiter is not None and hasattr(self.budget_limiter, "set_on_record"):
            self.budget_limiter.set_on_record(self._on_budget_record)

        # 4. MultiSlotLlmClient (lazy sibling default if available)
        self.llm_client: Any | None = llm_client
        if self.llm_client is None:
            llm_cls = _optional_import("app.brain.llm_client", "MultiSlotLlmClient")
            if llm_cls is not None:
                self.llm_client = llm_cls(
                    config,
                    budget_limiter=self.budget_limiter,
                )

        # 5. SafetyGuard (lazy sibling default if available)
        self.safety_guard: Any | None = safety_guard
        if self.safety_guard is None:
            guard_cls = _optional_import("app.safety", "SafetyGuard")
            if guard_cls is not None:
                self.safety_guard = guard_cls(
                    config,
                    self.project_root,
                    llm_client=self.llm_client,
                    on_block=self._on_safety_block,
                )

        # 6. WebSearchTool & DirectorToolExecutor (lazy sibling default if available)
        self.search_tool: Any | None = search_tool
        self.tool_executor: Any | None = tool_executor
        if self.tool_executor is None:
            search_cls = _optional_import("app.tools", "WebSearchTool")
            exec_cls = _optional_import("app.tools", "DirectorToolExecutor")
            if self.search_tool is None and search_cls is not None:
                search_cfg = config.search if isinstance(config.search, dict) else {}
                self.search_tool = search_cls(search_cfg)
            if exec_cls is not None:
                self.tool_executor = exec_cls(
                    hub,
                    search_tool=self.search_tool,
                    on_inject_note=self.inject_note,
                )
            else:
                self.tool_executor = _FallbackStageToolExecutor(
                    hub,
                    on_inject_note=self.inject_note,
                )
        elif hasattr(self.tool_executor, "set_note_callback") and getattr(
            self.tool_executor, "_on_inject_note", None
        ) is None:
            self.tool_executor.set_note_callback(self.inject_note)

        # Runtime state & queues
        self.runtime_state: RuntimeState = RuntimeState.STOPPED
        self.active_session_id: int | None = None
        self.last_director_action: DirectorActionSummary | None = None
        self.last_error: str | None = None

        self._notes: list[tuple[int, int, DirectorNote]] = []
        self._note_seq: int = 0
        self._latest_note_instruction: str | None = None

        self._pending_director_events: deque[StreamEvent] = deque(maxlen=20)
        self._run_gate = asyncio.Event()
        self._performer_wakeup = asyncio.Event()
        self._director_wakeup = asyncio.Event()

        now = self._clock()
        self._last_speech_finished_at: float = now
        self._last_dead_air_trigger_at: float = 0.0
        self._last_director_tick_at: float = now
        self._is_stage_speaking: bool = False

        self._performer_task: asyncio.Task[None] | None = None
        self._director_task: asyncio.Task[None] | None = None
        self._initialized: bool = False
        self._hooks_bound: bool = False
        self._in_emergency_mute: bool = False

        # Sub-loops
        self.performer = PerformerLoop(
            persona=self.persona,
            hub=self.hub,
            tts_manager=self.tts_manager,
            llm_client=self.llm_client,
            safety_guard=self.safety_guard,
            memory_store=self.memory_store,
            on_error=self._set_last_error,
        )
        self.director = DirectorLoop(
            persona=self.persona,
            hub=self.hub,
            tool_executor=self.tool_executor,
            llm_client=self.llm_client,
            memory_store=self.memory_store,
            on_action=self._record_director_action,
            on_error=self._set_last_error,
        )

    def _set_last_error(self, err: str | None) -> None:
        self.last_error = err

    def _record_director_action(self, action: DirectorActionSummary) -> None:
        self.last_director_action = action

    async def _on_budget_record(self, slot: str, tokens_est: int = 0) -> None:
        if self.memory_store is None or not self._initialized:
            return
        try:
            await self.memory_store.record_budget_event(slot, tokens_est=tokens_est)
        except Exception:
            pass

    async def _on_safety_block(self, layer: str, reason: str, detail: str = "") -> None:
        del layer, reason, detail
        try:
            await self.hub.broadcast_telemetry()
        except Exception:
            pass

    def bind_hub_hooks(self) -> None:
        """Wire Brain hooks and speech lifecycle listeners into ConnectionHub."""
        self.hub.set_brain_hooks(
            status_provider=self.get_status,
            on_power=self.handle_power,
            on_director_command=self._handle_ws_director_command,
            on_sandbox_emit=self.ingest_event,
        )
        if not self._hooks_bound:
            self.hub.add_speech_listeners(
                on_speech_started=self._on_speech_started,
                on_speech_finished=self._on_speech_finished,
                on_speech_interrupt=self._on_speech_interrupt,
            )
            self._hooks_bound = True

    def _on_speech_started(self, utterance_id: str) -> None:
        del utterance_id
        self._is_stage_speaking = True

    def _on_speech_finished(self, utterance_id: str) -> None:
        del utterance_id
        self._is_stage_speaking = False
        self._last_speech_finished_at = self._clock()

    async def _on_speech_interrupt(self, reason: str) -> None:
        self._is_stage_speaking = False
        self._last_speech_finished_at = self._clock()
        if reason == "control.emergency_mute" and not self._in_emergency_mute:
            self.event_queue.clear()
            self.clear_notes()
            self._pending_director_events.clear()
            await self.performer.interrupt(reason)

    async def _handle_ws_director_command(
        self,
        command: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        priority = payload.get("priority", "urgent")
        run_immediately = bool(payload.get("run_immediately", True))
        return await self.submit_director_command(
            command,
            priority=priority,
            run_immediately=run_immediately,
        )

    async def initialize(self) -> None:
        """Initialize persistent memory and bind ConnectionHub hooks (idempotent)."""
        if self._initialized:
            return
        if self.memory_store is not None:
            await self.memory_store.initialize()
        self.bind_hub_hooks()
        self._initialized = True
        await self.hub.broadcast_telemetry()

    @property
    def is_mock_mode(self) -> bool:
        if self.llm_client is None:
            return True
        try:
            return not bool(self.llm_client.is_slot_configured("performer"))
        except Exception:
            return True

    @property
    def safety_blocked_count(self) -> int:
        if self.safety_guard is None:
            return 0
        try:
            return max(0, int(getattr(self.safety_guard, "blocked_count", 0)))
        except Exception:
            return 0

    @property
    def memory_viewer_count(self) -> int:
        if self.memory_store is None:
            return 0
        try:
            return max(0, int(getattr(self.memory_store, "viewer_count", 0)))
        except Exception:
            return 0

    def _prune_expired_notes(self) -> None:
        now = self._clock()
        self._notes = [item for item in self._notes if not item[2].is_expired(now)]

    @property
    def director_note_count(self) -> int:
        self._prune_expired_notes()
        return len(self._notes)

    def inject_note(self, note: DirectorNote) -> None:
        """Enqueue a DirectorNote for the Performer Loop and wake it immediately."""
        if isinstance(note, dict):
            note = DirectorNote(
                instruction=str(note.get("instruction", "")),
                priority=note.get("priority", 1),
                source=str(note.get("source", "director")),
                topic=note.get("topic"),
                expires_at=note.get("expires_at"),
                metadata=note.get("metadata") if isinstance(note.get("metadata"), dict) else {},
            )
        self._prune_expired_notes()
        self._note_seq += 1
        self._notes.append((-note.priority, self._note_seq, note))
        self._notes.sort(key=lambda item: (item[0], item[1]))
        if len(self._notes) > 20:
            self._notes = self._notes[:20]
        self._latest_note_instruction = note.instruction
        self._performer_wakeup.set()
        self.event_queue.wake()

    def pop_pending_notes(self, max_notes: int = 3) -> list[DirectorNote]:
        self._prune_expired_notes()
        if not self._notes:
            return []
        take = self._notes[: max(1, int(max_notes))]
        self._notes = self._notes[len(take) :]
        return [item[2] for item in take]

    def clear_notes(self) -> int:
        count = len(self._notes)
        self._notes.clear()
        return count

    def get_budget_snapshot(self) -> dict[str, Any]:
        if self.budget_limiter is not None:
            try:
                snap = self.budget_limiter.get_snapshot()
                if isinstance(snap, dict):
                    return snap
            except Exception:
                pass
        safety_cfg = self.config.safety if isinstance(self.config.safety, dict) else {}
        return default_budget_snapshot(safety_cfg.get("budget"))

    def get_llm_slots_summary(self) -> dict[str, dict[str, Any]]:
        if self.llm_client is not None:
            try:
                raw = self.llm_client.get_slots_summary()
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
        slots_cfg = (
            self.config.llm.get("slots", {}) if isinstance(self.config.llm, dict) else {}
        )
        summary: dict[str, dict[str, Any]] = {}
        for slot in VALID_LLM_SLOTS:
            entry = slots_cfg.get(slot, {}) if isinstance(slots_cfg, dict) else {}
            summary[slot] = {
                "provider": str(entry.get("provider", "")) if isinstance(entry, dict) else "",
                "model": str(entry.get("model", "")) if isinstance(entry, dict) else "",
                "configured": False,
            }
        return summary

    def get_status(self) -> dict[str, Any]:
        """Return exact BrainStatusResponse dict matching ws_hub.py and frontend protocol.ts."""
        return {
            "runtime_state": self.runtime_state.value,
            "mock_mode": self.is_mock_mode,
            "event_queue_size": self.event_queue.size,
            "director_note_count": self.director_note_count,
            "safety_blocked_count": self.safety_blocked_count,
            "memory_viewer_count": self.memory_viewer_count,
            "budget": self.get_budget_snapshot(),
            "last_director_action": (
                self.last_director_action.to_dict() if self.last_director_action is not None else None
            ),
            "last_error": self.last_error,
            "active_session_id": self.active_session_id,
            "llm_slots": self.get_llm_slots_summary(),
        }

    async def start(self, *, speak_greeting: bool = False) -> dict[str, Any]:
        """Start background Performer and Director loops."""
        await self.initialize()
        if self.runtime_state == RuntimeState.RUNNING:
            return {
                "ok": True,
                "runtime_state": self.runtime_state.value,
                "message": "Already running.",
            }
        if self.runtime_state == RuntimeState.PAUSED:
            return await self.resume()

        self.runtime_state = RuntimeState.RUNNING
        self.last_error = None
        now = self._clock()
        self._last_speech_finished_at = now
        self._last_director_tick_at = now
        self._last_dead_air_trigger_at = 0.0
        self._run_gate.set()

        if self.memory_store is not None and self.active_session_id is None:
            try:
                self.active_session_id = await self.memory_store.start_session(
                    title=f"{self.persona.name} 极客科普直播"
                )
            except Exception as exc:
                self.last_error = f"start_session failed: {exc}"

        if self._performer_task is None or self._performer_task.done():
            self._performer_task = asyncio.create_task(self._performer_worker_loop())
        if self._director_task is None or self._director_task.done():
            self._director_task = asyncio.create_task(self._director_worker_loop())

        if speak_greeting and self.persona.opening_greeting:
            await self.tts_manager.speak_text(self.persona.opening_greeting, default_expression="happy")

        self._performer_wakeup.set()
        await self.hub.broadcast_telemetry()
        await self.hub.broadcast_log(
            "brain",
            f"Autonomous brain started (mock_mode={self.is_mock_mode}).",
        )
        return {
            "ok": True,
            "runtime_state": self.runtime_state.value,
            "message": "Autonomous brain started.",
        }

    async def pause(self) -> dict[str, Any]:
        """Pause background loops without closing the active session or losing queued events."""
        if self.runtime_state == RuntimeState.STOPPED:
            return {
                "ok": True,
                "runtime_state": self.runtime_state.value,
                "message": "Brain is stopped.",
            }
        self.runtime_state = RuntimeState.PAUSED
        self._run_gate.clear()
        await self.performer.interrupt("paused")
        await self.hub.broadcast_telemetry()
        await self.hub.broadcast_log("brain", "Autonomous brain paused.")
        return {
            "ok": True,
            "runtime_state": self.runtime_state.value,
            "message": "Autonomous brain paused.",
        }

    async def resume(self) -> dict[str, Any]:
        """Resume paused loops (or start if currently stopped)."""
        if self.runtime_state == RuntimeState.STOPPED:
            return await self.start()
        self.runtime_state = RuntimeState.RUNNING
        now = self._clock()
        self._last_speech_finished_at = now
        self._run_gate.set()
        self._performer_wakeup.set()
        self._director_wakeup.set()
        await self.hub.broadcast_telemetry()
        await self.hub.broadcast_log("brain", "Autonomous brain resumed.")
        return {
            "ok": True,
            "runtime_state": self.runtime_state.value,
            "message": "Autonomous brain resumed.",
        }

    async def stop(self) -> dict[str, Any]:
        """Stop background loops and finalize the active stream session."""
        self.runtime_state = RuntimeState.STOPPED
        self._run_gate.clear()

        tasks: list[asyncio.Task[Any]] = []
        for attr in ("_performer_task", "_director_task"):
            task = getattr(self, attr)
            setattr(self, attr, None)
            if task is not None and not task.done():
                task.cancel()
                tasks.append(task)

        await self.performer.interrupt("stopped")
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        if self.memory_store is not None and self.active_session_id is not None:
            sid = self.active_session_id
            self.active_session_id = None
            try:
                await self.memory_store.end_session(sid, summary="直播会话正常结束", highlights=[])
            except Exception:
                pass

        await self.hub.broadcast_telemetry()
        await self.hub.broadcast_log("brain", "Autonomous brain stopped.")
        return {
            "ok": True,
            "runtime_state": self.runtime_state.value,
            "message": "Autonomous brain stopped.",
        }

    async def emergency_mute(self, reason: str = "emergency_mute") -> dict[str, Any]:
        """Immediately halt performer streaming, flush event/note queues, and interrupt TTS playback."""
        self._in_emergency_mute = True
        try:
            # Clear pending queues BEFORE awaiting interrupt so the worker loop cannot pop queued items mid-cancel
            cleared_events = self.event_queue.clear()
            cleared_notes = self.clear_notes()
            self._pending_director_events.clear()
            await self.performer.interrupt(reason)
            await self.tts_manager.interrupt(reason=reason)
            self._is_stage_speaking = False
            self._last_speech_finished_at = self._clock()
            await self.hub.broadcast_telemetry()
            await self.hub.broadcast_log(
                "brain",
                f"Emergency mute ({reason}): cleared {cleared_events} events, {cleared_notes} notes.",
                level="warning",
            )
            return {
                "ok": True,
                "interrupted": True,
                "reason": reason,
                "cleared_events": cleared_events,
                "cleared_notes": cleared_notes,
                "runtime_state": self.runtime_state.value,
            }
        finally:
            self._in_emergency_mute = False

    async def handle_power(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Dispatch control.power actions (start | pause | resume | stop)."""
        del payload
        normalized = str(action or "").strip().lower()
        if normalized not in VALID_POWER_ACTIONS:
            raise ValueError(
                f"Invalid power action '{action}'. Expected one of {VALID_POWER_ACTIONS}."
            )
        if normalized == "start":
            return await self.start()
        if normalized == "pause":
            return await self.pause()
        if normalized == "resume":
            return await self.resume()
        return await self.stop()

    async def submit_director_command(
        self,
        command: str,
        *,
        priority: int | str = "urgent",
        run_immediately: bool = True,
    ) -> dict[str, Any]:
        """Accept a human natural-language director command and execute or enqueue it."""
        cleaned = str(command or "").strip()
        if not cleaned:
            raise ValueError("Director command must be non-empty.")

        norm_priority = normalize_note_priority(priority)
        event = StreamEvent(
            event_type=EventType.DIRECTOR_COMMAND,
            user_id="director",
            username="人类导演",
            content=cleaned,
            platform="control",
        )

        if run_immediately:
            prev_note = self._latest_note_instruction
            self._latest_note_instruction = None
            actions = await self.director.run_decision(
                trigger="director_command",
                command=cleaned,
                events=[event],
                session_id=self.active_session_id,
                note_priority=norm_priority,
            )
            note_text = self._latest_note_instruction
            if note_text is None:
                self._latest_note_instruction = prev_note
            await self.hub.broadcast_telemetry()
            return {
                "accepted": True,
                "event_id": event.event_id,
                "actions": [a.to_dict() for a in actions],
                "note": note_text,
                "message": f"Executed {len(actions)} director action(s).",
            }

        self.event_queue.push(event)
        self._performer_wakeup.set()
        await self.hub.broadcast_telemetry()
        return {
            "accepted": True,
            "event_id": event.event_id,
            "actions": [],
            "note": None,
            "message": "Director command enqueued.",
        }

    def _resolve_gift_tier(self, event: StreamEvent) -> str:
        if event.gift_tier and event.gift_tier in VALID_GIFT_TIERS:
            return event.gift_tier
        if event.event_type == EventType.SUPERCHAT:
            return "superchat"
        if event.event_type == EventType.GUARD:
            return "guard"
        if event.value_score >= 100:
            return "large"
        if event.value_score >= 10:
            return "medium"
        return "small"

    def _is_high_value_event(self, event: StreamEvent, resolved_tier: str | None = None) -> bool:
        if event.event_type in (EventType.SUPERCHAT, EventType.GUARD):
            return True
        if event.event_type == EventType.GIFT:
            tier = resolved_tier or self._resolve_gift_tier(event)
            return tier in ("large", "superchat", "guard") or event.value_score >= 50.0
        return False

    def _is_event_enabled(self, event_type: EventType) -> bool:
        danmaku_cfg = self.config.danmaku if isinstance(self.config.danmaku, dict) else {}
        events_cfg = danmaku_cfg.get("events", {}) if isinstance(danmaku_cfg, dict) else {}
        if not isinstance(events_cfg, dict):
            return True
        flag_map = {
            EventType.DANMAKU: "handle_danmaku",
            EventType.GIFT: "handle_gift",
            EventType.SUPERCHAT: "handle_superchat",
            EventType.GUARD: "handle_guard",
            EventType.FOLLOW: "handle_follow",
            EventType.ENTER: "handle_enter",
        }
        key = flag_map.get(event_type)
        if key is None or key not in events_cfg:
            return True
        return bool(events_cfg[key])

    async def ingest_event(self, event: StreamEvent | dict[str, Any]) -> dict[str, Any]:
        """Screen via Layer 1 safety, trigger gift FX, enqueue, and wake loops."""
        ev = event if isinstance(event, StreamEvent) else StreamEvent.from_dict(event)

        if not self._is_event_enabled(ev.event_type):
            return {
                "accepted": False,
                "blocked": False,
                "reason": "disabled_by_config",
                "event_id": ev.event_id,
                "queue_size": self.event_queue.size,
                "message": f"Event type '{ev.event_type.value}' disabled by config.",
            }

        # Layer 1 input anti-injection & blocklist screening
        if ev.event_type in _USER_SCREENED_EVENT_TYPES and self.safety_guard is not None:
            screen_text = ev.content or (ev.gift_name or "")
            decision = self.safety_guard.check_input(screen_text, username=ev.username)
            if not decision.allowed:
                reason = decision.reason or decision.matched_rule or "layer1_blocked"
                ev.safety_blocked = True
                ev.safety_reason = reason
                if self.memory_store is not None:
                    try:
                        await self.memory_store.log_interaction(
                            session_id=self.active_session_id,
                            event_type=ev.event_type.value,
                            user=ev.username,
                            content=ev.content[:400],
                            ai_reply="",
                            blocked=True,
                        )
                    except Exception:
                        pass
                await self.hub.broadcast_log(
                    "safety",
                    f"Layer 1 blocked [{ev.event_type.value}] {ev.username}: {reason}",
                    level="warning",
                    meta={
                        "event_id": ev.event_id,
                        "layer": decision.layer,
                        "matched_rule": decision.matched_rule,
                    },
                )
                await self.hub.broadcast_telemetry()
                return {
                    "accepted": False,
                    "blocked": True,
                    "reason": reason,
                    "event_id": ev.event_id,
                    "queue_size": self.event_queue.size,
                    "message": f"Layer 1 风控拦截：{reason}",
                }
            if ev.content:
                ev.sanitized_content = decision.sanitized_text

        # Emergency event triggers immediate mute
        if ev.event_type == EventType.EMERGENCY:
            await self.emergency_mute(reason=ev.effective_content or "emergency_event")
            return {
                "accepted": True,
                "blocked": False,
                "reason": None,
                "event_id": ev.event_id,
                "queue_size": self.event_queue.size,
                "message": "Emergency mute executed.",
            }

        # Stage gift FX for GIFT / SUPERCHAT / GUARD
        resolved_tier: str | None = None
        if ev.event_type in (EventType.GIFT, EventType.SUPERCHAT, EventType.GUARD):
            resolved_tier = self._resolve_gift_tier(ev)
            default_gift_name = {
                EventType.SUPERCHAT: "SuperChat",
                EventType.GUARD: "大航海舰长",
                EventType.GIFT: "礼物",
            }[ev.event_type]
            gift_name = ev.gift_name or default_gift_name
            await self.hub.apply_stage_command(
                "stage.gift_fx",
                {
                    "user": ev.username,
                    "gift_name": gift_name,
                    "count": ev.gift_count,
                    "tier": resolved_tier,
                    "message": ev.effective_content[:160],
                },
            )

        enqueued = self.event_queue.push(ev)
        if not enqueued:
            await self.hub.broadcast_telemetry()
            return {
                "accepted": False,
                "blocked": False,
                "reason": "throttled",
                "event_id": ev.event_id,
                "queue_size": self.event_queue.size,
                "message": "Event throttled by cooldown.",
            }

        self._performer_wakeup.set()

        # Trigger Director immediately for SC / GUARD / large GIFT
        if self._is_high_value_event(ev, resolved_tier):
            self._pending_director_events.append(ev)
            self._director_wakeup.set()

        await self.hub.broadcast_telemetry()
        return {
            "accepted": True,
            "blocked": False,
            "reason": None,
            "event_id": ev.event_id,
            "queue_size": self.event_queue.size,
            "message": "Event enqueued.",
        }

    def _is_dead_air(self, now: float) -> bool:
        if self.runtime_state != RuntimeState.RUNNING:
            return False
        if self._is_stage_speaking or self.hub.state.speaking or self.performer.is_busy:
            return False
        if (
            getattr(self.tts_manager, "queue_size", 0) > 0
            or getattr(self.tts_manager, "in_flight_count", 0) > 0
        ):
            return False
        if self.event_queue.size > 0 or self.director_note_count > 0:
            return False
        if (now - self._last_speech_finished_at) < self.dead_air_sec:
            return False
        if self._last_dead_air_trigger_at > 0 and (now - self._last_dead_air_trigger_at) < self.dead_air_sec:
            return False
        return True

    async def _performer_worker_loop(self) -> None:
        try:
            while self.runtime_state != RuntimeState.STOPPED:
                await self._run_gate.wait()
                if self.runtime_state != RuntimeState.RUNNING:
                    continue

                self._performer_wakeup.clear()
                if self.event_queue.size == 0 and self.director_note_count == 0:
                    try:
                        await asyncio.wait_for(self._performer_wakeup.wait(), timeout=0.25)
                    except TimeoutError:
                        continue
                    continue

                events = self.event_queue.pop_batch()
                if len(events) == 1 and events[0].event_type == EventType.DIRECTOR_COMMAND:
                    await self.director.run_decision(
                        trigger="director_command",
                        command=events[0].effective_content,
                        events=events,
                        session_id=self.active_session_id,
                        note_priority="urgent",
                    )
                notes = self.pop_pending_notes()
                if not events and not notes:
                    continue

                await self.performer.process_turn(
                    events=events,
                    notes=notes,
                    session_id=self.active_session_id,
                )
                self._last_speech_finished_at = self._clock()
                await self.hub.broadcast_telemetry()
        except asyncio.CancelledError:
            return

    async def _director_worker_loop(self) -> None:
        try:
            while self.runtime_state != RuntimeState.STOPPED:
                await self._run_gate.wait()
                if self.runtime_state != RuntimeState.RUNNING:
                    continue

                # 1. Immediate high-value event reactions
                if self._pending_director_events:
                    high_value_batch: list[StreamEvent] = []
                    while self._pending_director_events:
                        high_value_batch.append(self._pending_director_events.popleft())
                    await self.director.run_decision(
                        trigger="high_value_event",
                        events=high_value_batch,
                        session_id=self.active_session_id,
                        note_priority="urgent",
                    )
                    self._last_director_tick_at = self._clock()
                    await self.hub.broadcast_telemetry()
                    continue

                now = self._clock()

                # 2. Dead-air detection
                if self._is_dead_air(now):
                    self._last_dead_air_trigger_at = now
                    await self.director.run_decision(
                        trigger="dead_air",
                        session_id=self.active_session_id,
                        note_priority="high",
                    )
                    # Ensure dead-air always triggers Performer even if custom LLM made only stage edits
                    if self.director_note_count == 0 and self.event_queue.size == 0:
                        self.event_queue.push(
                            StreamEvent(
                                event_type=EventType.DEAD_AIR,
                                username="system",
                                content="弹幕区安静，请自然发起一个科普暖场话题",
                                platform="system",
                            )
                        )
                        self._performer_wakeup.set()
                    self._last_director_tick_at = self._clock()
                    await self.hub.broadcast_telemetry()
                    continue

                # 3. Periodic interval tick
                if (now - self._last_director_tick_at) >= self.director_interval_sec:
                    self._last_director_tick_at = now
                    await self.director.run_decision(
                        trigger="scheduled",
                        session_id=self.active_session_id,
                        note_priority="normal",
                    )
                    await self.hub.broadcast_telemetry()
                    continue

                # Sleep until earliest next deadline or wakeup signal
                next_periodic = self._last_director_tick_at + self.director_interval_sec
                dead_air_base = max(self._last_speech_finished_at, self._last_dead_air_trigger_at)
                next_dead_air = dead_air_base + self.dead_air_sec
                wait_sec = max(0.02, min(next_periodic - now, next_dead_air - now, 0.5))

                self._director_wakeup.clear()
                if self._pending_director_events:
                    continue
                try:
                    await asyncio.wait_for(self._director_wakeup.wait(), timeout=wait_sec)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            return

    async def close(self) -> None:
        """Gracefully shut down loops and owned resources."""
        await self.stop()
        for resource in (self.llm_client, self.search_tool, self.memory_store):
            if resource is not None and hasattr(resource, "close"):
                try:
                    res = resource.close()
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    pass
