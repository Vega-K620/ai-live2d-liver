from __future__ import annotations

import asyncio
import heapq
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.brain.events import EventPriority, EventType, StreamEvent

_NON_EXPIRING_TYPES: frozenset[EventType] = frozenset(
    {
        EventType.EMERGENCY,
        EventType.DIRECTOR_COMMAND,
        EventType.SUPERCHAT,
        EventType.GUARD,
        EventType.GIFT,
        EventType.SYSTEM,
    }
)

_EXPIRING_TYPES: frozenset[EventType] = frozenset(
    {
        EventType.DANMAKU,
        EventType.VISION_UPDATE,
        EventType.FOLLOW,
        EventType.ENTER,
        EventType.DEAD_AIR,
    }
)

_COOLDOWN_TYPES: frozenset[EventType] = frozenset({EventType.FOLLOW, EventType.ENTER})

_GIFT_TIER_RANK: dict[str, int] = {
    "small": 1,
    "medium": 2,
    "large": 3,
    "superchat": 4,
    "guard": 5,
}

_QUESTION_PATTERN = re.compile(
    r"[?？]|(?:为什么|怎么|如何|什么|是不是|能不能|能否|请问|科普|原理|区别|推荐|吗|呢)$"
)
_QUESTION_KEYWORDS = (
    "为什么",
    "怎么",
    "如何",
    "什么",
    "是不是",
    "能不能",
    "能否",
    "请问",
    "科普",
    "原理",
    "区别",
    "推荐",
    "讲讲",
    "解释",
)
_LOW_VALUE_FILLER = frozenset(
    {
        "1",
        "6",
        "66",
        "666",
        "233",
        "2333",
        "w",
        "ww",
        "www",
        "草",
        "哈哈",
        "哈哈哈",
        "哈哈哈哈",
        "来了",
        "打卡",
        "签到",
        "前排",
        "好耶",
        "牛",
        "nb",
        "lol",
    }
)


def score_danmaku_density(text: str) -> float:
    """Estimate information density of a danmaku message for high-frequency sampling."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return -5.0

    lowered = cleaned.lower()
    if lowered in _LOW_VALUE_FILLER:
        return -2.0

    score = 0.0
    length = len(cleaned)
    # Prefer informative messages up to ~80 chars
    score += min(length, 80) / 14.0

    # Reward questions and explicit technical curiosity
    if "?" in cleaned or "？" in cleaned:
        score += 3.5
    elif _QUESTION_PATTERN.search(cleaned) or any(kw in cleaned for kw in _QUESTION_KEYWORDS):
        score += 2.5

    # Reward unique character diversity; penalize repeated spam like "66666666" or "哈哈哈哈哈"
    unique_chars = len(set(lowered))
    if length >= 4:
        diversity = unique_chars / length
        if unique_chars <= 2:
            score -= 4.5
        elif diversity < 0.35:
            score -= 2.0
        elif diversity >= 0.7:
            score += 1.0
    elif length <= 2:
        score -= 1.0

    return round(score, 3)


def _gift_combo_key(event: StreamEvent) -> tuple[str, str]:
    user_key = (event.user_id or event.username).strip().lower()
    gift_key = (event.gift_name or event.content or "gift").strip().lower()
    return user_key, gift_key


@dataclass(order=False)
class _QueueItem:
    priority: int
    seq: int
    event: StreamEvent
    cancelled: bool = False
    sort_key: tuple[int, int] = field(init=False)

    def __post_init__(self) -> None:
        self.sort_key = (self.priority, self.seq)

    def __lt__(self, other: _QueueItem) -> bool:
        return self.sort_key < other.sort_key


class StreamEventQueue:
    """Priority event queue with gift coalescing, stale expiration, danmaku batching, and cooldowns."""

    def __init__(
        self,
        *,
        stale_danmaku_sec: float = 45.0,
        max_danmaku_batch: int = 5,
        enter_welcome_cooldown_sec: float = 15.0,
        max_queue_size: int = 200,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.stale_danmaku_sec = max(0.0, float(stale_danmaku_sec))
        self.max_danmaku_batch = max(1, int(max_danmaku_batch))
        self.enter_welcome_cooldown_sec = max(0.0, float(enter_welcome_cooldown_sec))
        self.max_queue_size = max(10, int(max_queue_size))
        self._clock: Callable[[], float] = clock or time.time

        self._heap: list[_QueueItem] = []
        self._active_items: list[_QueueItem] = []
        self._pending_gifts: dict[tuple[str, str], _QueueItem] = {}
        self._pending_dead_air: _QueueItem | None = None
        self._last_cooldown_ts: dict[EventType, float] = {}
        self._seq: int = 0

        self._notify_event = asyncio.Event()
        self.expired_count: int = 0
        self.throttled_count: int = 0
        self.coalesced_count: int = 0

    def _now(self) -> float:
        return float(self._clock())

    def _is_stale(self, event: StreamEvent, now: float) -> bool:
        if self.stale_danmaku_sec <= 0:
            return False
        if event.event_type in _NON_EXPIRING_TYPES:
            return False
        if event.event_type not in _EXPIRING_TYPES:
            return False
        return (now - event.timestamp) > self.stale_danmaku_sec

    def _remove_item(self, item: _QueueItem) -> None:
        if item.cancelled:
            return
        item.cancelled = True
        if item.event.event_type == EventType.GIFT:
            key = _gift_combo_key(item.event)
            if self._pending_gifts.get(key) is item:
                self._pending_gifts.pop(key, None)
        if item.event.event_type == EventType.DEAD_AIR and self._pending_dead_air is item:
            self._pending_dead_air = None

    def _compact_if_needed(self) -> None:
        if len(self._heap) > max(64, len(self._active_items) * 3):
            self._heap = [item for item in self._heap if not item.cancelled]
            heapq.heapify(self._heap)

    def prune_stale(self, now: float | None = None) -> int:
        """Expire stale danmaku / transient events while preserving high-value & control events."""
        ref_now = self._now() if now is None else float(now)
        if not self._active_items:
            return 0

        removed = 0
        kept: list[_QueueItem] = []
        for item in self._active_items:
            if item.cancelled:
                continue
            if self._is_stale(item.event, ref_now):
                self._remove_item(item)
                removed += 1
            else:
                kept.append(item)

        if removed > 0:
            self._active_items = kept
            self.expired_count += removed
            self._compact_if_needed()
        return removed

    def _enforce_capacity(self) -> None:
        if len(self._active_items) < self.max_queue_size:
            return
        # Drop lowest-priority (highest numeric priority) / lowest-density danmaku first
        droppable = [
            item
            for item in self._active_items
            if not item.cancelled and item.event.event_type not in _NON_EXPIRING_TYPES
        ]
        if not droppable:
            return
        victim = min(
            droppable,
            key=lambda it: (
                -it.priority,
                score_danmaku_density(it.event.effective_content)
                if it.event.event_type == EventType.DANMAKU
                else 0.0,
                it.seq,
            ),
        )
        self._remove_item(victim)
        self._active_items = [it for it in self._active_items if not it.cancelled]
        self._compact_if_needed()

    def push(self, event: StreamEvent) -> bool:
        """Enqueue a StreamEvent with gift coalescing and FOLLOW/ENTER cooldown throttling."""
        now = self._now()

        # Cooldown throttling for FOLLOW and ENTER
        if event.event_type in _COOLDOWN_TYPES and self.enter_welcome_cooldown_sec > 0:
            last_ts = self._last_cooldown_ts.get(event.event_type)
            if last_ts is not None and (now - last_ts) < self.enter_welcome_cooldown_sec:
                self.throttled_count += 1
                return False
            self._last_cooldown_ts[event.event_type] = now

        # Deduplicate pending DEAD_AIR events
        if event.event_type == EventType.DEAD_AIR:
            if self._pending_dead_air is not None and not self._pending_dead_air.cancelled:
                self._pending_dead_air.event.timestamp = max(
                    self._pending_dead_air.event.timestamp, event.timestamp
                )
                self._notify_event.set()
                return True

        # Gift combo coalescing for pending GIFT events from same (user, gift_name)
        if event.event_type == EventType.GIFT:
            key = _gift_combo_key(event)
            existing_item = self._pending_gifts.get(key)
            if existing_item is not None and not existing_item.cancelled:
                existing = existing_item.event
                existing.gift_count += event.gift_count
                existing.value_score += event.value_score
                existing.timestamp = max(existing.timestamp, event.timestamp)
                if event.gift_tier:
                    prev_rank = _GIFT_TIER_RANK.get(existing.gift_tier or "", 0)
                    new_rank = _GIFT_TIER_RANK.get(event.gift_tier, 0)
                    if new_rank > prev_rank:
                        existing.gift_tier = event.gift_tier
                if event.content and not existing.content:
                    existing.content = event.content
                existing.raw["combo_merged_count"] = int(existing.raw.get("combo_merged_count", 1)) + 1
                self.coalesced_count += 1
                self._notify_event.set()
                return True

        self._enforce_capacity()

        self._seq += 1
        priority = int(event.priority if event.priority is not None else EventPriority.DANMAKU)
        item = _QueueItem(priority=priority, seq=self._seq, event=event)
        heapq.heappush(self._heap, item)
        self._active_items.append(item)

        if event.event_type == EventType.GIFT:
            self._pending_gifts[_gift_combo_key(event)] = item
        elif event.event_type == EventType.DEAD_AIR:
            self._pending_dead_air = item

        self._notify_event.set()
        return True

    def _peek_live_head(self) -> _QueueItem | None:
        while self._heap:
            head = self._heap[0]
            if head.cancelled:
                heapq.heappop(self._heap)
                continue
            return head
        return None

    def pop_next(self) -> StreamEvent | None:
        """Pop the single highest-priority non-stale event."""
        self.prune_stale()
        while self._heap:
            item = heapq.heappop(self._heap)
            if item.cancelled:
                continue
            self._remove_item(item)
            self._active_items = [it for it in self._active_items if not it.cancelled]
            return item.event
        return None

    def pop_batch(self, max_danmaku: int | None = None) -> list[StreamEvent]:
        """Pop either one high-priority event or a sampled batch of up to max_danmaku DANMAKU."""
        self.prune_stale()
        head = self._peek_live_head()
        if head is None:
            return []

        # Non-danmaku events are always dispatched individually in strict priority order
        if head.event.event_type != EventType.DANMAKU:
            ev = self.pop_next()
            return [ev] if ev is not None else []

        limit = max(1, int(max_danmaku)) if max_danmaku is not None else self.max_danmaku_batch
        danmaku_items = [
            it
            for it in self._active_items
            if not it.cancelled and it.event.event_type == EventType.DANMAKU
        ]
        if not danmaku_items:
            return []

        if len(danmaku_items) <= limit:
            chosen = sorted(danmaku_items, key=lambda it: it.seq)
        else:
            now = self._now()
            # Rank by information density (questions / meaningful length / diversity) + slight recency
            ranked = sorted(
                danmaku_items,
                key=lambda it: (
                    score_danmaku_density(it.event.effective_content)
                    + max(0.0, 0.5 - (it.event.age_sec(now) / max(1.0, self.stale_danmaku_sec)) * 0.5),
                    -it.seq,
                ),
                reverse=True,
            )
            chosen = sorted(ranked[:limit], key=lambda it: it.seq)

        for item in chosen:
            self._remove_item(item)
        self._active_items = [it for it in self._active_items if not it.cancelled]
        self._compact_if_needed()
        return [item.event for item in chosen]

    def clear(self, *, reset_cooldowns: bool = False) -> int:
        """Clear all pending events from the queue and return the number cleared."""
        cleared = sum(1 for item in self._active_items if not item.cancelled)
        for item in self._active_items:
            item.cancelled = True
        self._heap.clear()
        self._active_items.clear()
        self._pending_gifts.clear()
        self._pending_dead_air = None
        if reset_cooldowns:
            self._last_cooldown_ts.clear()
        self._notify_event.clear()
        return cleared

    def wake(self) -> None:
        """Wake any coroutine awaiting wait_for_event()."""
        self._notify_event.set()

    async def wait_for_event(self, timeout: float | None = None) -> bool:
        """Wait until at least one non-stale event is available or timeout expires."""
        if self.size > 0:
            return True
        self._notify_event.clear()
        if self.size > 0:
            return True
        try:
            await asyncio.wait_for(self._notify_event.wait(), timeout=timeout)
        except TimeoutError:
            return False
        return self.size > 0

    @property
    def size(self) -> int:
        self.prune_stale()
        return sum(1 for item in self._active_items if not item.cancelled)

    def pending_summary(self) -> dict[str, Any]:
        """Return compact diagnostics of pending events by type."""
        now = self._now()
        self.prune_stale(now)
        by_type: dict[str, int] = {}
        oldest_age = 0.0
        live_count = 0
        for item in self._active_items:
            if item.cancelled:
                continue
            live_count += 1
            key = item.event.event_type.value
            by_type[key] = by_type.get(key, 0) + 1
            age = item.event.age_sec(now)
            if age > oldest_age:
                oldest_age = age

        return {
            "total": live_count,
            "by_type": by_type,
            "oldest_age_sec": round(oldest_age, 2),
            "expired_count": self.expired_count,
            "throttled_count": self.throttled_count,
            "coalesced_count": self.coalesced_count,
        }
