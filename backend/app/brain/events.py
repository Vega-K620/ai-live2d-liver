from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any

from app.stage.state import now_ms


class RuntimeState(str, Enum):
    STOPPED = "stopped"
    RUNNING = "running"
    PAUSED = "paused"


VALID_RUNTIME_STATES: tuple[str, ...] = tuple(item.value for item in RuntimeState)
VALID_POWER_ACTIONS: tuple[str, ...] = ("start", "pause", "resume", "stop")


class LlmSlot(str, Enum):
    PERFORMER = "performer"
    DIRECTOR = "director"
    VISION = "vision"
    SAFETY = "safety"


VALID_LLM_SLOTS: tuple[str, ...] = tuple(item.value for item in LlmSlot)


class EventType(str, Enum):
    EMERGENCY = "emergency"
    DIRECTOR_COMMAND = "director_command"
    SUPERCHAT = "superchat"
    GUARD = "guard"
    GIFT = "gift"
    DANMAKU = "danmaku"
    VISION_UPDATE = "vision_update"
    FOLLOW = "follow"
    ENTER = "enter"
    DEAD_AIR = "dead_air"
    SYSTEM = "system"


VALID_EVENT_TYPES: tuple[str, ...] = tuple(item.value for item in EventType)


class EventPriority(IntEnum):
    """Lower numeric value means higher dispatch priority."""

    EMERGENCY = 0
    DIRECTOR_COMMAND = 10
    SUPERCHAT = 20
    GUARD = 25
    GIFT = 30
    DANMAKU = 40
    VISION_UPDATE = 45
    FOLLOW = 50
    ENTER = 60
    DEAD_AIR = 70
    SYSTEM = 80


DEFAULT_EVENT_PRIORITY: dict[EventType, EventPriority] = {
    EventType.EMERGENCY: EventPriority.EMERGENCY,
    EventType.DIRECTOR_COMMAND: EventPriority.DIRECTOR_COMMAND,
    EventType.SUPERCHAT: EventPriority.SUPERCHAT,
    EventType.GUARD: EventPriority.GUARD,
    EventType.GIFT: EventPriority.GIFT,
    EventType.DANMAKU: EventPriority.DANMAKU,
    EventType.VISION_UPDATE: EventPriority.VISION_UPDATE,
    EventType.FOLLOW: EventPriority.FOLLOW,
    EventType.ENTER: EventPriority.ENTER,
    EventType.DEAD_AIR: EventPriority.DEAD_AIR,
    EventType.SYSTEM: EventPriority.SYSTEM,
}

DEFAULT_SLOT_BUDGET_LIMITS: dict[str, int] = {
    LlmSlot.PERFORMER.value: 240,
    LlmSlot.DIRECTOR.value: 120,
    LlmSlot.VISION.value: 60,
    LlmSlot.SAFETY.value: 300,
}

_NOTE_PRIORITY_MAP: dict[str, int] = {
    "low": 0,
    "normal": 1,
    "medium": 1,
    "high": 2,
    "urgent": 3,
}


def priority_for_event_type(event_type: EventType | str) -> EventPriority:
    et = event_type if isinstance(event_type, EventType) else EventType(str(event_type).strip().lower())
    return DEFAULT_EVENT_PRIORITY[et]


def normalize_note_priority(value: int | str | None) -> int:
    if value is None:
        return 1
    if isinstance(value, str):
        key = value.strip().lower()
        if key in _NOTE_PRIORITY_MAP:
            return _NOTE_PRIORITY_MAP[key]
        try:
            value = int(key)
        except ValueError:
            return 1
    return max(0, min(3, int(value)))


def default_budget_snapshot(
    budget_cfg: dict[str, Any] | None = None,
    *,
    window_sec: int = 3600,
) -> dict[str, Any]:
    """Build a normalized 4-slot hourly budget snapshot matching control.telemetry."""
    cfg = budget_cfg if isinstance(budget_cfg, dict) else {}
    cfg_key_map = {
        LlmSlot.PERFORMER.value: "max_performer_calls_per_hour",
        LlmSlot.DIRECTOR.value: "max_director_calls_per_hour",
        LlmSlot.VISION.value: "max_vision_calls_per_hour",
        LlmSlot.SAFETY.value: "max_safety_calls_per_hour",
    }
    slots: dict[str, dict[str, Any]] = {}
    for slot in VALID_LLM_SLOTS:
        default_limit = DEFAULT_SLOT_BUDGET_LIMITS[slot]
        raw_limit = cfg.get(cfg_key_map[slot], default_limit)
        try:
            limit = max(0, int(raw_limit))
        except (TypeError, ValueError):
            limit = default_limit
        slots[slot] = {
            "used": 0,
            "limit": limit,
            "remaining": limit,
            "tokens_est": 0,
            "exhausted": limit == 0,
        }
    return {
        "window_sec": max(60, int(window_sec)),
        "slots": slots,
    }


@dataclass
class StreamEvent:
    """Unified internal stream event shared by sandbox, Bilibili adapters, queue, and brain loops."""

    event_type: EventType
    user_id: str = ""
    username: str = "观众"
    content: str = ""
    value_score: float = 0.0
    timestamp: float = field(default_factory=time.time)
    raw: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:10]}")
    priority: int | None = None
    platform: str = "sandbox"
    gift_name: str | None = None
    gift_count: int = 1
    gift_tier: str | None = None
    sanitized_content: str | None = None
    safety_blocked: bool = False
    safety_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.event_type, EventType):
            raw_type = str(self.event_type).strip().lower()
            try:
                self.event_type = EventType(raw_type)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid event_type '{self.event_type}'. Expected one of {VALID_EVENT_TYPES}."
                ) from exc
        if self.priority is None:
            self.priority = int(priority_for_event_type(self.event_type))
        else:
            self.priority = int(self.priority)
        self.user_id = str(self.user_id or "").strip()
        self.username = str(self.username or "观众").strip() or "观众"
        self.content = str(self.content or "").strip()
        self.value_score = max(0.0, float(self.value_score or 0.0))
        self.timestamp = float(self.timestamp)
        self.platform = str(self.platform or "sandbox").strip() or "sandbox"
        self.gift_count = max(1, int(self.gift_count or 1))
        if self.gift_name is not None:
            cleaned_gift = str(self.gift_name).strip()
            self.gift_name = cleaned_gift or None
        if self.gift_tier is not None:
            cleaned_tier = str(self.gift_tier).strip().lower()
            self.gift_tier = cleaned_tier or None
        if not isinstance(self.raw, dict):
            self.raw = {}

    @property
    def effective_content(self) -> str:
        return self.sanitized_content if self.sanitized_content is not None else self.content

    def age_sec(self, now: float | None = None) -> float:
        ref = time.time() if now is None else float(now)
        return max(0.0, ref - self.timestamp)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type.value,
            "priority": self.priority,
            "user_id": self.user_id,
            "username": self.username,
            "content": self.content,
            "sanitized_content": self.sanitized_content,
            "value_score": self.value_score,
            "timestamp": self.timestamp,
            "platform": self.platform,
            "gift_name": self.gift_name,
            "gift_count": self.gift_count,
            "gift_tier": self.gift_tier,
            "safety_blocked": self.safety_blocked,
            "safety_reason": self.safety_reason,
            "raw": dict(self.raw),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StreamEvent:
        if not isinstance(data, dict):
            raise ValueError("StreamEvent payload must be a JSON object.")
        raw_type = data.get("event_type", data.get("type", "danmaku"))
        raw_user_id = data.get("user_id", data.get("uid", ""))
        raw_username = data.get("username", data.get("user", "观众"))
        raw_content = data.get("content", data.get("text", data.get("message", "")))
        raw_value = data.get("value_score", data.get("price", data.get("value", 0.0)))
        raw_ts = data.get("timestamp", time.time())
        raw_gift_count = data.get("gift_count", data.get("count", 1))
        raw_gift_tier = data.get("gift_tier", data.get("tier"))
        raw_meta = data.get("raw") if isinstance(data.get("raw"), dict) else {}

        return cls(
            event_type=raw_type,
            user_id=str(raw_user_id or ""),
            username=str(raw_username or "观众"),
            content=str(raw_content or ""),
            value_score=float(raw_value or 0.0),
            timestamp=float(raw_ts),
            raw=raw_meta,
            event_id=str(data["event_id"]) if data.get("event_id") else f"evt_{uuid.uuid4().hex[:10]}",
            priority=int(data["priority"]) if data.get("priority") is not None else None,
            platform=str(data.get("platform", "sandbox")),
            gift_name=str(data["gift_name"]) if data.get("gift_name") is not None else None,
            gift_count=int(raw_gift_count or 1),
            gift_tier=str(raw_gift_tier) if raw_gift_tier is not None else None,
        )


@dataclass
class DirectorNote:
    """Guidance note injected by the Director Loop (or human director) for the Performer Loop."""

    instruction: str
    priority: int = 1
    note_id: str = field(default_factory=lambda: f"note_{uuid.uuid4().hex[:8]}")
    source: str = "director"
    topic: str | None = None
    created_at: float = field(default_factory=time.time)
    expires_at: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.instruction = str(self.instruction or "").strip()
        if not self.instruction:
            raise ValueError("DirectorNote 'instruction' must be non-empty.")
        self.priority = normalize_note_priority(self.priority)
        self.source = str(self.source or "director").strip() or "director"
        if self.topic is not None:
            cleaned = str(self.topic).strip()
            self.topic = cleaned or None

    def is_expired(self, now: float | None = None) -> bool:
        if self.expires_at is None:
            return False
        ref = time.time() if now is None else float(now)
        return ref > self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "note_id": self.note_id,
            "instruction": self.instruction,
            "priority": self.priority,
            "source": self.source,
            "topic": self.topic,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "metadata": dict(self.metadata),
        }


@dataclass
class DirectorActionSummary:
    """Compact summary of the latest director tool execution for control.telemetry."""

    tool: str
    summary: str
    ok: bool = True
    trigger: str = "scheduled"
    action_id: str = field(default_factory=lambda: f"act_{uuid.uuid4().hex[:8]}")
    ts: int = field(default_factory=now_ms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "tool": self.tool,
            "summary": self.summary,
            "trigger": self.trigger,
            "ok": self.ok,
            "ts": self.ts,
        }


@dataclass
class SafetyInputDecision:
    """Result of Layer 1 input anti-injection & blocklist screening."""

    allowed: bool
    sanitized_text: str
    reason: str | None = None
    layer: str = "layer1_input"
    matched_rule: str | None = None


@dataclass
class SafetyOutputDecision:
    """Result of Layer 2 (blocklist) + Layer 3 (safety LLM) output verification."""

    safe: bool
    final_text: str
    fallback_used: bool = False
    reason: str | None = None
    layer: str = "passed"
    matched_rule: str | None = None


@dataclass
class ToolCallRequest:
    """Normalized LLM tool invocation emitted by openai_compatible or gemini adapters."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class LlmResponse:
    """Unified non-streaming response from MultiSlotLlmClient."""

    content: str
    slot: str
    provider: str
    model: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tokens_est: int = 0
    raw: dict[str, Any] | None = None


@dataclass
class ToolExecutionResult:
    """Standardized result returned by DirectorToolExecutor."""

    tool: str
    ok: bool
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "ok": self.ok,
            "summary": self.summary,
            "data": dict(self.data),
            "error": self.error,
        }
