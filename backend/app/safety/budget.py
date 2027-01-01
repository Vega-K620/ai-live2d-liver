from __future__ import annotations

import inspect
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.brain.events import DEFAULT_SLOT_BUDGET_LIMITS, VALID_LLM_SLOTS, LlmSlot

_CFG_KEY_MAP: dict[str, str] = {
    LlmSlot.PERFORMER.value: "max_performer_calls_per_hour",
    LlmSlot.DIRECTOR.value: "max_director_calls_per_hour",
    LlmSlot.VISION.value: "max_vision_calls_per_hour",
    LlmSlot.SAFETY.value: "max_safety_calls_per_hour",
}


class BudgetExceededError(RuntimeError):
    """Raised when an LLM slot exceeds its sliding hourly call budget."""

    def __init__(
        self,
        slot: str,
        used: int,
        limit: int,
        message: str | None = None,
    ) -> None:
        self.slot = str(slot)
        self.used = int(used)
        self.limit = int(limit)
        super().__init__(
            message or f"Hourly budget exceeded for slot '{self.slot}': {self.used}/{self.limit}"
        )


@dataclass
class _BudgetEventRecord:
    ts: float
    tokens_est: int


def _normalize_slot(slot: str | LlmSlot) -> str:
    if isinstance(slot, LlmSlot):
        return slot.value
    key = str(slot).strip().lower()
    if key not in VALID_LLM_SLOTS:
        raise ValueError(f"Unknown LLM slot '{slot}'. Expected one of {VALID_LLM_SLOTS}.")
    return key


class HourlyBudgetLimiter:
    """Sliding-window per-slot call & token-estimate limiter."""

    def __init__(
        self,
        budget_cfg: dict[str, Any] | None = None,
        *,
        window_sec: int = 3600,
        on_record: Callable[[str, int], Awaitable[None] | None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        cfg = budget_cfg if isinstance(budget_cfg, dict) else {}
        self.window_sec: int = max(1, int(window_sec))
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._on_record: Callable[[str, int], Awaitable[None] | None] | None = on_record
        self._lock = threading.Lock()

        self._limits: dict[str, int] = {}
        self._records: dict[str, deque[_BudgetEventRecord]] = {}
        for slot in VALID_LLM_SLOTS:
            default_limit = DEFAULT_SLOT_BUDGET_LIMITS[slot]
            cfg_key = _CFG_KEY_MAP[slot]
            if cfg_key in cfg:
                raw_limit = cfg[cfg_key]
            elif slot in cfg:
                raw_limit = cfg[slot]
            else:
                raw_limit = default_limit
            try:
                limit = max(0, int(raw_limit))
            except (TypeError, ValueError):
                limit = default_limit
            self._limits[slot] = limit
            self._records[slot] = deque()

    def _prune_locked(self, slot_name: str, now: float) -> deque[_BudgetEventRecord]:
        cutoff = now - self.window_sec
        dq = self._records[slot_name]
        while dq and dq[0].ts <= cutoff:
            dq.popleft()
        return dq

    def _slot_dict_locked(self, slot_name: str, now: float) -> dict[str, Any]:
        dq = self._prune_locked(slot_name, now)
        used = len(dq)
        limit = self._limits[slot_name]
        remaining = max(0, limit - used)
        tokens_est = sum(rec.tokens_est for rec in dq)
        return {
            "used": used,
            "limit": limit,
            "remaining": remaining,
            "tokens_est": tokens_est,
            "exhausted": used >= limit,
        }

    def can_consume(self, slot: str | LlmSlot) -> bool:
        slot_name = _normalize_slot(slot)
        with self._lock:
            now = float(self._clock())
            dq = self._prune_locked(slot_name, now)
            return len(dq) < self._limits[slot_name]

    async def consume(self, slot: str | LlmSlot, *, tokens_est: int = 0) -> dict[str, Any]:
        slot_name = _normalize_slot(slot)
        est = max(0, int(tokens_est))
        with self._lock:
            now = float(self._clock())
            dq = self._prune_locked(slot_name, now)
            used = len(dq)
            limit = self._limits[slot_name]
            if used >= limit:
                raise BudgetExceededError(slot_name, used, limit)
            dq.append(_BudgetEventRecord(ts=now, tokens_est=est))
            snapshot = self._slot_dict_locked(slot_name, now)
            callback = self._on_record

        if callback is not None:
            result = callback(slot_name, est)
            if inspect.isawaitable(result):
                await result

        return snapshot

    def record_tokens(self, slot: str | LlmSlot, tokens_est: int) -> None:
        """Add estimated tokens to the latest active record without incrementing call count."""
        slot_name = _normalize_slot(slot)
        delta = max(0, int(tokens_est))
        if delta <= 0:
            return
        with self._lock:
            now = float(self._clock())
            dq = self._prune_locked(slot_name, now)
            if dq:
                dq[-1].tokens_est += delta

    def set_on_record(
        self,
        callback: Callable[[str, int], Awaitable[None] | None] | None,
    ) -> None:
        with self._lock:
            self._on_record = callback

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = float(self._clock())
            slots = {
                slot: self._slot_dict_locked(slot, now)
                for slot in VALID_LLM_SLOTS
            }
        return {
            "window_sec": self.window_sec,
            "slots": slots,
        }
