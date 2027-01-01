from __future__ import annotations

import asyncio
import io
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.config import AppConfig

_MEDIA_TYPE_TO_MIME: dict[str, str] = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "aac": "audio/aac",
    "flac": "audio/flac",
    "raw": "audio/pcm",
}


class TtsEngineError(RuntimeError):
    """Raised when a TTS engine cannot synthesize audio."""

    def __init__(self, message: str, *, engine: str | None = None) -> None:
        super().__init__(message)
        self.engine = engine


@dataclass(frozen=True)
class SynthesizedAudio:
    audio_bytes: bytes
    content_type: str
    media_ext: str
    engine: str
    fallback_active: bool
    duration_ms: int | None = None
    voice_ref: str | None = None


def _estimate_wav_duration_ms(audio_bytes: bytes) -> int | None:
    if len(audio_bytes) < 44 or audio_bytes[:4] != b"RIFF":
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            frame_rate = wf.getframerate()
            if frame_rate <= 0:
                return None
            return int(round((wf.getnframes() / frame_rate) * 1000))
    except Exception:
        return None


class GptSoVitsClient:
    """Async HTTP client for local GPT-SoVITS API v2 with emotion-based reference audio lookup."""

    engine_name: str = "gpt_sovits"

    def __init__(
        self,
        config: AppConfig,
        project_root: Path,
        *,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self.project_root = Path(project_root).resolve()

        tts_cfg = config.tts if isinstance(config.tts, dict) else {}
        sovits_cfg = tts_cfg.get("gpt_sovits", {}) if isinstance(tts_cfg.get("gpt_sovits"), dict) else {}

        self.timeout_sec: float = max(0.01, float(tts_cfg.get("timeout_sec", 12)))
        self.api_url: str = str(sovits_cfg.get("api_url") or "http://127.0.0.1:9880/tts").strip()
        self.text_lang: str = str(sovits_cfg.get("text_lang") or "zh").strip()
        self.media_type: str = str(sovits_cfg.get("media_type") or "wav").strip().lower()
        self.streaming_mode: bool = bool(sovits_cfg.get("streaming_mode", False))

        raw_refs = sovits_cfg.get("emotion_refs", {})
        self.emotion_refs: dict[str, dict[str, Any]] = (
            {str(k): dict(v) for k, v in raw_refs.items() if isinstance(v, dict)}
            if isinstance(raw_refs, dict)
            else {}
        )

        self._client: httpx.AsyncClient | None = client
        self._transport: httpx.AsyncBaseTransport | None = transport
        self._owns_client: bool = client is None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_sec),
                transport=self._transport,
            )
            self._owns_client = True
        return self._client

    def _resolve_ref_path(self, raw_path: str) -> Path:
        path = Path(raw_path)
        if path.is_absolute():
            return path
        return (self.project_root / path).resolve()

    def resolve_emotion_ref(self, expression: str) -> tuple[Path, str, str]:
        """Resolve (ref_audio_path, prompt_text, prompt_lang) with fallback to 'normal'."""
        expr_key = str(expression or "normal").strip().lower()
        candidates = [expr_key] if expr_key == "normal" else [expr_key, "normal"]

        for key in candidates:
            entry = self.emotion_refs.get(key)
            if not isinstance(entry, dict):
                continue
            raw_ref = str(entry.get("ref_audio_path") or "").strip()
            if not raw_ref:
                continue
            resolved = self._resolve_ref_path(raw_ref)
            if resolved.is_file():
                prompt_text = str(entry.get("prompt_text") or "")
                prompt_lang = str(entry.get("prompt_lang") or self.text_lang).strip()
                return resolved, prompt_text, prompt_lang

        raise TtsEngineError(
            f"GPT-SoVITS reference audio not found on disk for expression '{expr_key}' (nor 'normal' fallback).",
            engine=self.engine_name,
        )

    async def synthesize(self, text: str, *, expression: str = "normal") -> SynthesizedAudio:
        cleaned_text = str(text or "").strip()
        if not cleaned_text:
            raise TtsEngineError("Cannot synthesize empty text with GPT-SoVITS.", engine=self.engine_name)

        ref_path, prompt_text, prompt_lang = self.resolve_emotion_ref(expression)

        payload: dict[str, Any] = {
            "text": cleaned_text,
            "text_lang": self.text_lang,
            "ref_audio_path": str(ref_path),
            "prompt_text": prompt_text,
            "prompt_lang": prompt_lang,
            "media_type": self.media_type,
            "streaming_mode": self.streaming_mode,
        }

        client = self._get_client()
        try:
            response = await client.post(
                self.api_url,
                json=payload,
                timeout=self.timeout_sec,
            )
        except httpx.TimeoutException as exc:
            raise TtsEngineError(
                f"GPT-SoVITS request timed out after {self.timeout_sec}s: {exc}",
                engine=self.engine_name,
            ) from exc
        except (httpx.HTTPError, OSError) as exc:
            raise TtsEngineError(
                f"GPT-SoVITS HTTP request failed: {exc}",
                engine=self.engine_name,
            ) from exc

        if response.status_code != 200:
            snippet = response.text[:200].strip() if response.text else ""
            raise TtsEngineError(
                f"GPT-SoVITS returned HTTP {response.status_code}"
                + (f": {snippet}" if snippet else "."),
                engine=self.engine_name,
            )

        audio_bytes = response.content
        if not audio_bytes:
            raise TtsEngineError(
                "GPT-SoVITS returned an empty audio response body.",
                engine=self.engine_name,
            )

        header_ct = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
        content_type = (
            header_ct
            if header_ct.startswith("audio/")
            else _MEDIA_TYPE_TO_MIME.get(self.media_type, "audio/wav")
        )
        duration_ms = _estimate_wav_duration_ms(audio_bytes) if self.media_type == "wav" else None

        return SynthesizedAudio(
            audio_bytes=audio_bytes,
            content_type=content_type,
            media_ext=self.media_type,
            engine=self.engine_name,
            fallback_active=False,
            duration_ms=duration_ms,
            voice_ref=str(ref_path),
        )

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None


class EdgeTtsClient:
    """Async Edge-TTS fallback client with injectable Communicate factory for deterministic tests."""

    engine_name: str = "edge_tts"

    def __init__(
        self,
        config: AppConfig,
        *,
        communicate_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        tts_cfg = config.tts if isinstance(config.tts, dict) else {}
        edge_cfg = tts_cfg.get("edge_tts", {}) if isinstance(tts_cfg.get("edge_tts"), dict) else {}

        self.timeout_sec: float = max(0.01, float(tts_cfg.get("timeout_sec", 12)))
        self.voice: str = str(edge_cfg.get("voice") or "zh-CN-XiaoyiNeural").strip()
        self.rate: str = str(edge_cfg.get("rate") or "+5%").strip()
        self.pitch: str = str(edge_cfg.get("pitch") or "+2Hz").strip()
        self._communicate_factory = communicate_factory

    def _resolve_factory(self) -> Callable[..., Any]:
        if self._communicate_factory is not None:
            return self._communicate_factory
        try:
            import edge_tts  # type: ignore[import-not-found]
        except ImportError as exc:
            raise TtsEngineError(
                "edge-tts package is not installed; cannot run Edge-TTS synthesis.",
                engine=self.engine_name,
            ) from exc
        return edge_tts.Communicate

    async def _collect_stream(self, communicator: Any) -> bytes:
        chunks: list[bytes] = []
        async for chunk in communicator.stream():
            if isinstance(chunk, dict):
                if chunk.get("type") == "audio" and chunk.get("data"):
                    chunks.append(bytes(chunk["data"]))
            elif isinstance(chunk, (bytes, bytearray)):
                chunks.append(bytes(chunk))
        return b"".join(chunks)

    async def synthesize(
        self,
        text: str,
        *,
        expression: str = "normal",
        fallback_active: bool = False,
    ) -> SynthesizedAudio:
        del expression  # Edge-TTS uses configured voice/rate/pitch uniformly.
        cleaned_text = str(text or "").strip()
        if not cleaned_text:
            raise TtsEngineError("Cannot synthesize empty text with Edge-TTS.", engine=self.engine_name)

        factory = self._resolve_factory()
        try:
            communicator = factory(
                text=cleaned_text,
                voice=self.voice,
                rate=self.rate,
                pitch=self.pitch,
            )
            audio_bytes = await asyncio.wait_for(
                self._collect_stream(communicator),
                timeout=self.timeout_sec,
            )
        except TimeoutError as exc:
            raise TtsEngineError(
                f"Edge-TTS synthesis timed out after {self.timeout_sec}s.",
                engine=self.engine_name,
            ) from exc
        except TtsEngineError:
            raise
        except Exception as exc:
            raise TtsEngineError(
                f"Edge-TTS synthesis failed: {exc}",
                engine=self.engine_name,
            ) from exc

        if not audio_bytes:
            raise TtsEngineError(
                "Edge-TTS returned an empty audio stream.",
                engine=self.engine_name,
            )

        return SynthesizedAudio(
            audio_bytes=audio_bytes,
            content_type="audio/mpeg",
            media_ext="mp3",
            engine=self.engine_name,
            fallback_active=fallback_active,
            duration_ms=None,
            voice_ref=self.voice,
        )

    async def close(self) -> None:
        return None


class TtsSynthesizer:
    """Coordinates primary TTS engine with seamless fallback and automatic recovery tracking."""

    def __init__(
        self,
        config: AppConfig,
        project_root: Path,
        *,
        gpt_sovits_client: GptSoVitsClient | None = None,
        edge_tts_client: EdgeTtsClient | None = None,
    ) -> None:
        self.config = config
        self.project_root = Path(project_root).resolve()

        tts_cfg = config.tts if isinstance(config.tts, dict) else {}
        self.primary_engine: str = str(tts_cfg.get("primary") or "gpt_sovits").strip()
        self.fallback_engine: str = str(tts_cfg.get("fallback") or "edge_tts").strip()
        self.active_engine: str = self.primary_engine
        self.fallback_active: bool = False
        self.last_error: str | None = None

        self.gpt_sovits = gpt_sovits_client or GptSoVitsClient(config, self.project_root)
        self.edge_tts = edge_tts_client or EdgeTtsClient(config)
        self._engines: dict[str, GptSoVitsClient | EdgeTtsClient] = {
            "gpt_sovits": self.gpt_sovits,
            "edge_tts": self.edge_tts,
        }

    def _get_engine(self, name: str) -> GptSoVitsClient | EdgeTtsClient | None:
        if not name or name == "none":
            return None
        return self._engines.get(name)

    async def synthesize(self, text: str, *, expression: str = "normal") -> SynthesizedAudio:
        primary_client = self._get_engine(self.primary_engine)
        fallback_client = self._get_engine(self.fallback_engine)

        if primary_client is None:
            raise TtsEngineError(f"Configured primary TTS engine '{self.primary_engine}' is not supported.")

        try:
            result = await primary_client.synthesize(text, expression=expression)
            self.active_engine = result.engine
            self.fallback_active = False
            self.last_error = None
            if result.fallback_active:
                return SynthesizedAudio(
                    audio_bytes=result.audio_bytes,
                    content_type=result.content_type,
                    media_ext=result.media_ext,
                    engine=result.engine,
                    fallback_active=False,
                    duration_ms=result.duration_ms,
                    voice_ref=result.voice_ref,
                )
            return result
        except TtsEngineError as primary_err:
            self.last_error = str(primary_err)
            if fallback_client is None or self.fallback_engine == self.primary_engine:
                raise

            try:
                fb_result = await fallback_client.synthesize(text, expression=expression)
            except TtsEngineError as fb_err:
                combined_msg = (
                    f"Primary TTS ({self.primary_engine}) failed: {primary_err}; "
                    f"Fallback TTS ({self.fallback_engine}) failed: {fb_err}"
                )
                self.last_error = combined_msg
                raise TtsEngineError(combined_msg, engine=self.fallback_engine) from fb_err

            self.active_engine = fb_result.engine
            self.fallback_active = True
            return SynthesizedAudio(
                audio_bytes=fb_result.audio_bytes,
                content_type=fb_result.content_type,
                media_ext=fb_result.media_ext,
                engine=fb_result.engine,
                fallback_active=True,
                duration_ms=fb_result.duration_ms,
                voice_ref=fb_result.voice_ref,
            )

    async def close(self) -> None:
        await self.gpt_sovits.close()
        await self.edge_tts.close()
