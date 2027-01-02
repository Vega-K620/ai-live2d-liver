from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.api.ws_hub import ConnectionHub
from app.config import AppConfig
from app.tts.audio_cache import TtsAudioCache, TtsAudioClip
from app.tts.engines import SynthesizedAudio, TtsEngineError, TtsSynthesizer
from app.tts.parser import parse_tagged_speech


@dataclass
class _QueuedUtterance:
    batch_id: str
    utterance_id: str
    index: int
    text: str
    expression: str
    motion: str | None
    reply_to: dict[str, str] | None
    generation: int
    synth_task: asyncio.Task[SynthesizedAudio | None] | None = None


class TtsPipelineManager:
    """Concurrent TTS synthesis + strictly ordered speech.enqueue dispatcher with stage backpressure."""

    def __init__(
        self,
        config: AppConfig,
        project_root: Path,
        hub: ConnectionHub,
        synthesizer: TtsSynthesizer | None = None,
        audio_cache: TtsAudioCache | None = None,
        max_concurrency: int = 2,
        max_in_flight_stage: int = 2,
        receipt_timeout_sec: float = 30.0,
    ) -> None:
        self.config = config
        self.project_root = Path(project_root).resolve()
        self.hub = hub
        self.synthesizer = synthesizer if synthesizer is not None else TtsSynthesizer(config, self.project_root)
        self.audio_cache = audio_cache if audio_cache is not None else TtsAudioCache()
        self.max_concurrency = max(1, int(max_concurrency))
        self.max_in_flight_stage = max(1, int(max_in_flight_stage))
        self.receipt_timeout_sec = max(0.01, float(receipt_timeout_sec))

        self._generation: int = 0
        self._synth_semaphore = asyncio.Semaphore(self.max_concurrency)
        self._pending_items: deque[_QueuedUtterance] = deque()
        self._synth_tasks: set[asyncio.Task[Any]] = set()
        self._in_flight_utterances: OrderedDict[str, float] = OrderedDict()
        self._active_utterance_id: str | None = None

        self._dispatcher_task: asyncio.Task[None] | None = None
        self._slot_event = asyncio.Event()
        self._idle_event = asyncio.Event()
        self._idle_event.set()
        self._suppress_hub_interrupt_hook: bool = False

    def bind_hub_hooks(self) -> None:
        """Bind status telemetry and speech receipt/interrupt hooks to ConnectionHub."""
        self.hub.set_tts_hooks(
            status_provider=self.get_status,
            on_speech_started=self.on_speech_started,
            on_speech_finished=self.on_speech_finished,
            on_speech_interrupt=self._handle_hub_interrupt,
        )

    @property
    def queue_size(self) -> int:
        return len(self._pending_items)

    @property
    def in_flight_count(self) -> int:
        return len(self._in_flight_utterances)

    def get_audio(self, audio_id: str) -> TtsAudioClip | None:
        return self.audio_cache.get(audio_id)

    def get_status(self) -> dict[str, Any]:
        return {
            "primary_engine": self.synthesizer.primary_engine,
            "fallback_engine": self.synthesizer.fallback_engine,
            "active_engine": self.synthesizer.active_engine,
            "fallback_active": self.synthesizer.fallback_active,
            "queue_size": self.queue_size,
            "in_flight_count": self.in_flight_count,
            "cached_audio_count": self.audio_cache.size,
            "last_error": self.synthesizer.last_error,
        }

    def on_speech_started(self, utterance_id: str) -> None:
        if not utterance_id:
            return
        self._active_utterance_id = utterance_id
        if utterance_id in self._in_flight_utterances:
            self._in_flight_utterances[utterance_id] = time.monotonic()

    def on_speech_finished(self, utterance_id: str) -> None:
        if not utterance_id:
            return
        self._in_flight_utterances.pop(utterance_id, None)
        if self._active_utterance_id == utterance_id:
            self._active_utterance_id = None
        self.audio_cache.delete_by_utterance(utterance_id)
        self._slot_event.set()

    async def _handle_hub_interrupt(self, reason: str) -> None:
        """Called by ConnectionHub.interrupt_speech without recursing back into hub."""
        if self._suppress_hub_interrupt_hook:
            return
        await self.cancel_all(reason=reason)

    async def cancel_all(self, reason: str = "manual") -> int:
        """Immediately cancel all pending/active synthesis and dispatch work and clear cache."""
        del reason
        self._generation += 1
        self._synth_semaphore = asyncio.Semaphore(self.max_concurrency)

        cancelled_count = len(self._pending_items) + len(self._in_flight_utterances)
        tasks_to_cancel: list[asyncio.Task[Any]] = []

        while self._pending_items:
            item = self._pending_items.popleft()
            if item.synth_task is not None and not item.synth_task.done():
                item.synth_task.cancel()
                tasks_to_cancel.append(item.synth_task)

        for task in list(self._synth_tasks):
            if not task.done():
                task.cancel()
                tasks_to_cancel.append(task)
        self._synth_tasks.clear()

        dispatcher = self._dispatcher_task
        self._dispatcher_task = None
        if dispatcher is not None and not dispatcher.done():
            dispatcher.cancel()
            tasks_to_cancel.append(dispatcher)

        self._in_flight_utterances.clear()
        self._active_utterance_id = None
        self.audio_cache.clear()
        self._slot_event.set()
        self._idle_event.set()

        if tasks_to_cancel:
            await asyncio.gather(*tasks_to_cancel, return_exceptions=True)

        return cancelled_count

    async def interrupt(self, reason: str = "manual") -> dict[str, Any]:
        """Cancel all queued/in-flight TTS work and notify connected stage clients to stop."""
        cancelled_count = await self.cancel_all(reason=reason)
        self._suppress_hub_interrupt_hook = True
        try:
            await self.hub.interrupt_speech(reason)
        finally:
            self._suppress_hub_interrupt_hook = False
        return {
            "interrupted": True,
            "cancelled_count": cancelled_count,
            "queue_size": self.queue_size,
        }

    def _ensure_dispatcher(self) -> None:
        if self._dispatcher_task is None or self._dispatcher_task.done():
            gen = self._generation
            self._dispatcher_task = asyncio.create_task(self._dispatch_loop(gen))

    async def _synthesize_item(
        self,
        item: _QueuedUtterance,
        semaphore: asyncio.Semaphore,
    ) -> SynthesizedAudio | None:
        try:
            async with semaphore:
                if item.generation != self._generation:
                    return None
                audio = await self.synthesizer.synthesize(
                    item.text,
                    expression=item.expression,
                )
                if item.generation != self._generation:
                    return None
                return audio
        except TtsEngineError as exc:
            if item.generation == self._generation:
                await self.hub.broadcast_log(
                    "tts",
                    f"TTS synthesis failed for '{item.utterance_id}': {exc}",
                    level="error",
                    meta={"utterance_id": item.utterance_id},
                )
                await self.hub.broadcast_telemetry()
            return None

    async def _wait_for_stage_slot(self, generation: int) -> bool:
        """Apply backpressure when stage clients are connected, with receipt timeout recovery."""
        while (
            generation == self._generation
            and len(self.hub.stage_clients) > 0
            and len(self._in_flight_utterances) >= self.max_in_flight_stage
        ):
            self._slot_event.clear()
            try:
                await asyncio.wait_for(self._slot_event.wait(), timeout=self.receipt_timeout_sec)
            except TimeoutError:
                if generation != self._generation:
                    return False
                if self._in_flight_utterances:
                    stale_utt, _ = self._in_flight_utterances.popitem(last=False)
                    if self._active_utterance_id == stale_utt:
                        self._active_utterance_id = None
                    self.audio_cache.delete_by_utterance(stale_utt)
                    await self.hub.broadcast_log(
                        "tts",
                        f"Receipt timeout ({self.receipt_timeout_sec}s); released slot for '{stale_utt}'.",
                        level="warning",
                        meta={"utterance_id": stale_utt},
                    )
        return generation == self._generation

    async def _dispatch_loop(self, generation: int) -> None:
        current_task = asyncio.current_task()
        try:
            while generation == self._generation:
                if not self._pending_items:
                    break

                item = self._pending_items[0]
                if item.generation != self._generation:
                    self._pending_items.popleft()
                    continue

                audio: SynthesizedAudio | None = None
                if item.synth_task is not None:
                    try:
                        audio = await item.synth_task
                    except asyncio.CancelledError:
                        if generation != self._generation:
                            return
                        audio = None

                if generation != self._generation or item.generation != self._generation:
                    return

                if audio is None:
                    if self._pending_items and self._pending_items[0] is item:
                        self._pending_items.popleft()
                    continue

                if not await self._wait_for_stage_slot(generation):
                    return

                if generation != self._generation or item.generation != self._generation:
                    return

                clip = self.audio_cache.put(
                    utterance_id=item.utterance_id,
                    data=audio.audio_bytes,
                    content_type=audio.content_type,
                    media_ext=audio.media_ext,
                )

                if self._pending_items and self._pending_items[0] is item:
                    self._pending_items.popleft()

                track_in_flight = len(self.hub.stage_clients) > 0
                if track_in_flight:
                    self._in_flight_utterances[item.utterance_id] = time.monotonic()

                enqueue_payload: dict[str, Any] = {
                    "utterance_id": item.utterance_id,
                    "text": item.text,
                    "expression": item.expression,
                    "motion": item.motion,
                    "audio_url": f"/api/tts/audio/{clip.audio_id}",
                    "engine": audio.engine,
                    "fallback_active": audio.fallback_active,
                }
                if audio.duration_ms is not None:
                    enqueue_payload["duration_ms"] = audio.duration_ms
                if item.reply_to is not None:
                    enqueue_payload["reply_to"] = item.reply_to

                try:
                    await self.hub.enqueue_speech(enqueue_payload)
                except Exception:
                    if track_in_flight:
                        self._in_flight_utterances.pop(item.utterance_id, None)
                    self.audio_cache.delete(clip.audio_id)
                    raise
        except asyncio.CancelledError:
            return
        finally:
            if self._dispatcher_task is current_task:
                self._dispatcher_task = None
                if not self._pending_items:
                    self._idle_event.set()
                elif generation == self._generation:
                    self._ensure_dispatcher()

    async def speak_text(
        self,
        text: str,
        *,
        default_expression: str = "normal",
        default_motion: str | None = None,
        interrupt_current: bool = False,
        reply_to: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        batch_id = f"batch_{uuid.uuid4().hex[:10]}"
        segments = parse_tagged_speech(
            text,
            default_expression=default_expression,
            default_motion=default_motion,
        )
        if not segments:
            return {
                "batch_id": batch_id,
                "accepted": False,
                "segment_count": 0,
                "segments": [],
                "queue_size": self.queue_size,
                "tts_engine": self.synthesizer.active_engine,
                "tts_fallback_active": self.synthesizer.fallback_active,
            }

        if interrupt_current:
            if self.hub._on_speech_interrupt != self._handle_hub_interrupt:
                await self.cancel_all(reason="tts_speak_interrupt")
            await self.hub.interrupt_speech("tts_speak_interrupt")

        normalized_reply_to: dict[str, str] | None = None
        if isinstance(reply_to, dict):
            normalized_reply_to = {
                "user": str(reply_to.get("user", "")),
                "text": str(reply_to.get("text", "")),
            }

        generation = self._generation
        semaphore = self._synth_semaphore
        segment_summaries: list[dict[str, Any]] = []

        self._idle_event.clear()
        for seg in segments:
            utterance_id = f"utt_{uuid.uuid4().hex[:10]}"
            item = _QueuedUtterance(
                batch_id=batch_id,
                utterance_id=utterance_id,
                index=seg.index,
                text=seg.text,
                expression=seg.expression,
                motion=seg.motion,
                reply_to=normalized_reply_to,
                generation=generation,
            )
            task = asyncio.create_task(self._synthesize_item(item, semaphore))
            item.synth_task = task
            self._synth_tasks.add(task)
            task.add_done_callback(self._synth_tasks.discard)

            self._pending_items.append(item)
            segment_summaries.append(
                {
                    "utterance_id": utterance_id,
                    "index": seg.index,
                    "text": seg.text,
                    "expression": seg.expression,
                    "motion": seg.motion,
                }
            )

        self._ensure_dispatcher()
        await self.hub.broadcast_telemetry()

        return {
            "batch_id": batch_id,
            "accepted": True,
            "segment_count": len(segment_summaries),
            "segments": segment_summaries,
            "queue_size": self.queue_size,
            "tts_engine": self.synthesizer.active_engine,
            "tts_fallback_active": self.synthesizer.fallback_active,
        }

    async def wait_idle(self, timeout: float | None = None) -> None:
        """Wait until all currently queued segments have been dispatched or cancelled."""
        await asyncio.wait_for(self._idle_event.wait(), timeout=timeout)

    async def close(self) -> None:
        await self.cancel_all(reason="shutdown")
        await self.synthesizer.close()
