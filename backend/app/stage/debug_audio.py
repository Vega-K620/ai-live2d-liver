from __future__ import annotations

import io
import math
import struct
import uuid
import wave
from collections import OrderedDict
from dataclasses import dataclass

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_STORED_CLIPS = 16

ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".ogg", ".m4a", ".webm", ".flac"}


@dataclass
class StoredAudioClip:
    audio_id: str
    filename: str
    content_type: str
    data: bytes


class DebugAudioStore:
    """Bounded in-memory store for Phase 1 uploaded lip-sync test audio."""

    def __init__(self, max_items: int = MAX_STORED_CLIPS) -> None:
        self._max_items = max_items
        self._items: OrderedDict[str, StoredAudioClip] = OrderedDict()

    def put(self, filename: str, content_type: str, data: bytes) -> StoredAudioClip:
        if len(data) == 0:
            raise ValueError("Uploaded audio file is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError(f"Audio file exceeds maximum size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")

        audio_id = uuid.uuid4().hex[:12]
        clip = StoredAudioClip(
            audio_id=audio_id,
            filename=filename,
            content_type=content_type or "application/octet-stream",
            data=data,
        )
        self._items[audio_id] = clip
        self._items.move_to_end(audio_id)
        while len(self._items) > self._max_items:
            self._items.popitem(last=False)
        return clip

    def get(self, audio_id: str) -> StoredAudioClip | None:
        return self._items.get(audio_id)


def _synth_formant_segment(
    sample_rate: int,
    duration_sec: float,
    f0_start: float,
    f0_end: float,
    formants: list[tuple[float, float, float]],
    gain: float = 0.72,
) -> list[float]:
    """Synthesize a smooth vowel-like formant sound using additive harmonic weighting."""
    total_samples = int(sample_rate * duration_sec)
    out: list[float] = [0.0] * total_samples
    if total_samples == 0:
        return out

    fade = max(1, int(sample_rate * 0.04))
    phase = 0.0

    for i in range(total_samples):
        progress = i / total_samples
        f0 = f0_start + (f0_end - f0_start) * progress
        # Mild vibrato for liveliness
        f0 *= 1.0 + 0.008 * math.sin(2.0 * math.pi * 5.2 * (i / sample_rate))
        phase += 2.0 * math.pi * f0 / sample_rate

        # Sum harmonics shaped by Gaussian formant envelopes (F1/F2/F3)
        sample = 0.0
        for harmonic in range(1, 18):
            freq = f0 * harmonic
            if freq >= sample_rate * 0.45:
                break
            weight = 0.0
            for center_hz, bandwidth_hz, amp in formants:
                diff = (freq - center_hz) / bandwidth_hz
                weight += amp * math.exp(-0.5 * diff * diff)
            if weight > 1e-4:
                sample += weight * math.sin(phase * harmonic)

        # Amplitude envelope (attack + decay + subtle syllable pulse)
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > total_samples - fade:
            env = (total_samples - i) / fade

        out[i] = max(-0.98, min(0.98, sample * gain * 0.32 * env))
    return out


_CACHED_DEMO_WAV: bytes | None = None


def build_vowel_demo_wav() -> bytes:
    """Generate a ~4.2s A-I-U-E-O vowel formant test WAV in memory (no external deps)."""
    global _CACHED_DEMO_WAV
    if _CACHED_DEMO_WAV is not None:
        return _CACHED_DEMO_WAV

    sample_rate = 22050
    silence_short = [0.0] * int(sample_rate * 0.14)
    silence_lead = [0.0] * int(sample_rate * 0.12)

    # Distinct F1 / F2 / F3 targets aligned with the frontend vowel analyzer bands:
    # A: strong low-mid (~750 Hz, 1200 Hz)
    # I: low F1 (~300 Hz) + high F2 (~2400 Hz)
    # U: very low concentrated energy (~330 Hz, 750 Hz)
    # E: mid F1 (~520 Hz) + upper-mid F2 (~1950 Hz)
    # O: lower-mid F1 (~480 Hz) + low-mid F2 (~920 Hz)
    segments: list[list[float]] = [
        silence_lead,
        _synth_formant_segment(
            sample_rate, 0.56, 235.0, 260.0, [(760.0, 140.0, 1.25), (1220.0, 180.0, 0.95), (2550.0, 240.0, 0.30)]
        ),
        silence_short,
        _synth_formant_segment(
            sample_rate, 0.56, 255.0, 275.0, [(310.0, 90.0, 0.85), (2350.0, 220.0, 1.35), (3100.0, 280.0, 0.60)]
        ),
        silence_short,
        _synth_formant_segment(
            sample_rate, 0.56, 230.0, 215.0, [(320.0, 95.0, 1.35), (720.0, 130.0, 0.65), (2350.0, 240.0, 0.12)]
        ),
        silence_short,
        _synth_formant_segment(
            sample_rate, 0.56, 245.0, 265.0, [(530.0, 120.0, 1.0), (1950.0, 210.0, 1.25), (2750.0, 260.0, 0.45)]
        ),
        silence_short,
        _synth_formant_segment(
            sample_rate, 0.58, 240.0, 210.0, [(470.0, 110.0, 1.25), (900.0, 150.0, 1.0), (2450.0, 220.0, 0.18)]
        ),
        silence_short,
        # Closing quick A-E-O phrase for dynamic syllable transition testing
        _synth_formant_segment(
            sample_rate, 0.24, 250.0, 280.0, [(750.0, 140.0, 1.2), (1250.0, 180.0, 0.9)]
        ),
        _synth_formant_segment(
            sample_rate, 0.24, 280.0, 260.0, [(520.0, 120.0, 1.0), (1980.0, 210.0, 1.2)]
        ),
        _synth_formant_segment(
            sample_rate, 0.30, 260.0, 220.0, [(480.0, 115.0, 1.25), (900.0, 150.0, 0.95)]
        ),
        silence_lead,
    ]

    pcm_frames = bytearray()
    for seg in segments:
        for sample in seg:
            pcm_frames.extend(struct.pack("<h", int(sample * 32767.0)))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm_frames))

    _CACHED_DEMO_WAV = buf.getvalue()
    return _CACHED_DEMO_WAV
