from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class TtsAudioClip:
    audio_id: str
    utterance_id: str
    data: bytes
    content_type: str
    media_ext: str
    created_at: float
    expires_at: float


class TtsAudioCache:
    """Bounded in-memory TTS audio store with automatic TTL and LRU eviction."""

    def __init__(
        self,
        max_items: int = 64,
        ttl_sec: float = 300.0,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._max_items = max(1, int(max_items))
        self._ttl_sec = max(0.01, float(ttl_sec))
        self._clock = clock
        self._clips: OrderedDict[str, TtsAudioClip] = OrderedDict()
        self._by_utterance: dict[str, set[str]] = {}

    def _remove_internal(self, audio_id: str) -> bool:
        clip = self._clips.pop(audio_id, None)
        if clip is None:
            return False
        utt_ids = self._by_utterance.get(clip.utterance_id)
        if utt_ids is not None:
            utt_ids.discard(audio_id)
            if not utt_ids:
                self._by_utterance.pop(clip.utterance_id, None)
        return True

    def _purge_expired(self) -> int:
        now = self._clock()
        expired = [aid for aid, clip in self._clips.items() if clip.expires_at <= now]
        for aid in expired:
            self._remove_internal(aid)
        return len(expired)

    def put(
        self,
        utterance_id: str,
        data: bytes,
        content_type: str,
        media_ext: str,
        *,
        audio_id: str | None = None,
    ) -> TtsAudioClip:
        if not data:
            raise ValueError("TTS audio clip data must be non-empty.")

        self._purge_expired()
        now = self._clock()
        resolved_id = audio_id or f"tts_{uuid.uuid4().hex[:12]}"

        if resolved_id in self._clips:
            self._remove_internal(resolved_id)

        clip = TtsAudioClip(
            audio_id=resolved_id,
            utterance_id=utterance_id,
            data=bytes(data),
            content_type=content_type or "application/octet-stream",
            media_ext=media_ext or "bin",
            created_at=now,
            expires_at=now + self._ttl_sec,
        )
        self._clips[resolved_id] = clip
        self._clips.move_to_end(resolved_id)
        self._by_utterance.setdefault(utterance_id, set()).add(resolved_id)

        while len(self._clips) > self._max_items:
            oldest_id, _ = next(iter(self._clips.items()))
            self._remove_internal(oldest_id)

        return clip

    def get(self, audio_id: str) -> TtsAudioClip | None:
        clip = self._clips.get(audio_id)
        if clip is None:
            return None
        if clip.expires_at <= self._clock():
            self._remove_internal(audio_id)
            return None
        self._clips.move_to_end(audio_id)
        return clip

    def delete(self, audio_id: str) -> bool:
        self._purge_expired()
        return self._remove_internal(audio_id)

    def delete_by_utterance(self, utterance_id: str) -> int:
        self._purge_expired()
        audio_ids = list(self._by_utterance.get(utterance_id, ()))
        removed = 0
        for aid in audio_ids:
            if self._remove_internal(aid):
                removed += 1
        return removed

    def clear(self) -> int:
        count = len(self._clips)
        self._clips.clear()
        self._by_utterance.clear()
        return count

    @property
    def size(self) -> int:
        self._purge_expired()
        return len(self._clips)

    def __len__(self) -> int:
        return self.size
