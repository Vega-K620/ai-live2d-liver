from __future__ import annotations

import asyncio
import io
import json
import sys
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.api.ws_hub import ConnectionHub
from app.config import AppConfig, load_app_config
from app.stage.state import StageState
from app.tts import (
    EdgeTtsClient,
    GptSoVitsClient,
    ParsedSegment,
    SynthesizedAudio,
    TtsAudioCache,
    TtsEngineError,
    TtsPipelineManager,
    TtsSynthesizer,
    parse_tagged_speech,
)


def _make_wav_bytes(duration_ms: int = 200, sample_rate: int = 16000) -> bytes:
    n_frames = int(sample_rate * duration_ms / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


class FakeWebSocket:
    def __init__(self) -> None:
        self.accepted = False
        self.messages: list[dict[str, Any]] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, message: dict[str, Any]) -> None:
        self.messages.append(message)


def _make_config(
    *,
    timeout_sec: float = 2.0,
    emotion_refs: dict[str, dict[str, Any]] | None = None,
    primary: str = "gpt_sovits",
    fallback: str = "edge_tts",
) -> AppConfig:
    refs = emotion_refs if emotion_refs is not None else {
        "normal": {
            "ref_audio_path": "assets/voices/normal.wav",
            "prompt_text": "默认参考台词。",
            "prompt_lang": "zh",
        },
        "happy": {
            "ref_audio_path": "assets/voices/happy.wav",
            "prompt_text": "开心参考台词！",
            "prompt_lang": "zh",
        },
        "star_eyes": {
            "ref_audio_path": "assets/voices/star_eyes.wav",
            "prompt_text": "星星眼参考台词！",
            "prompt_lang": "zh",
        },
    }
    return AppConfig(
        tts={
            "primary": primary,
            "fallback": fallback,
            "timeout_sec": timeout_sec,
            "gpt_sovits": {
                "api_url": "http://127.0.0.1:9880/tts",
                "text_lang": "zh",
                "media_type": "wav",
                "streaming_mode": False,
                "emotion_refs": refs,
            },
            "edge_tts": {
                "voice": "zh-CN-XiaoyiNeural",
                "rate": "+5%",
                "pitch": "+2Hz",
            },
        }
    )


def _make_fake_edge_factory(
    *,
    chunks: list[dict[str, Any]] | None = None,
    delay_sec: float = 0.0,
    error: Exception | None = None,
    recorded_calls: list[dict[str, Any]] | None = None,
):
    payload_chunks = chunks if chunks is not None else [
        {"type": "WordBoundary", "offset": 0},
        {"type": "audio", "data": b"ID3-FAKE-MP3-1"},
        {"type": "audio", "data": b"-PART-2"},
    ]

    class _FakeCommunicate:
        def __init__(self, *, text: str, voice: str, rate: str, pitch: str) -> None:
            self.text = text
            self.voice = voice
            self.rate = rate
            self.pitch = pitch
            if recorded_calls is not None:
                recorded_calls.append(
                    {"text": text, "voice": voice, "rate": rate, "pitch": pitch}
                )

        async def stream(self):
            if delay_sec > 0:
                await asyncio.sleep(delay_sec)
            if error is not None:
                raise error
            for item in payload_chunks:
                yield item

    return _FakeCommunicate


# ---------------------------------------------------------------------------
# 1. Parser Tests
# ---------------------------------------------------------------------------


def test_parser_tags_persistence_motion_oneshot_and_punctuation() -> None:
    raw = (
        "[star_eyes][lean_in] 哇，这个新架构把 KV Cache 压缩了一大半？！"
        "第二句延续星星眼……[happy][nod] 第三句开心点头！\n"
        "第四句仍然开心但不再点头。"
    )
    segs = parse_tagged_speech(raw)
    assert segs == [
        ParsedSegment(
            index=0,
            text="哇，这个新架构把 KV Cache 压缩了一大半？！",
            expression="star_eyes",
            motion="lean_in",
        ),
        ParsedSegment(
            index=1,
            text="第二句延续星星眼……",
            expression="star_eyes",
            motion=None,
        ),
        ParsedSegment(
            index=2,
            text="第三句开心点头！",
            expression="happy",
            motion="nod",
        ),
        ParsedSegment(
            index=3,
            text="第四句仍然开心但不再点头。",
            expression="happy",
            motion=None,
        ),
    ]


def test_parser_edge_cases_unknown_tags_empty_and_punctuation_only() -> None:
    # Empty, whitespace, punctuation-only, tags-only
    assert parse_tagged_speech("") == []
    assert parse_tagged_speech("   \n\t  ") == []
    assert parse_tagged_speech("！？……。。。!!!") == []
    assert parse_tagged_speech("[happy][nod][unknown_tag] ？！……") == []

    # Unknown ASCII identifier tags stripped cleanly; non-identifier brackets kept; decimals not split
    segs = parse_tagged_speech(
        "[foo_bar][UNKNOWN-1] 版本 v2.0 得分 3.14 [baz] 索引 a[0]！[dark][shake] ……无语了！！"
    )
    assert segs == [
        ParsedSegment(
            index=0,
            text="版本 v2.0 得分 3.14 索引 a[0]！",
            expression="normal",
            motion=None,
        ),
        ParsedSegment(
            index=1,
            text="无语了！！",
            expression="dark",
            motion="shake",
        ),
    ]

    # CJK closing quotes attach cleanly; trailing tags after punctuation don't mutate prior segment
    quoted = parse_tagged_speech("她说：“太酷了！”下一句。[angry]")
    assert quoted == [
        ParsedSegment(index=0, text="她说：“太酷了！”", expression="normal", motion=None),
        ParsedSegment(index=1, text="下一句。", expression="normal", motion=None),
    ]

    # Default expression & motion plus invalid default graceful fallback
    with_defaults = parse_tagged_speech(
        "第一句！第二句。",
        default_expression="blush",
        default_motion="tilt",
    )
    assert with_defaults == [
        ParsedSegment(index=0, text="第一句！", expression="blush", motion="tilt"),
        ParsedSegment(index=1, text="第二句。", expression="blush", motion=None),
    ]

    invalid_defaults = parse_tagged_speech(
        "测试。",
        default_expression="not_a_real_expr",
        default_motion="not_a_real_motion",
    )
    assert invalid_defaults == [
        ParsedSegment(index=0, text="测试。", expression="normal", motion=None),
    ]


# ---------------------------------------------------------------------------
# 2. Audio Cache Tests
# ---------------------------------------------------------------------------


def test_audio_cache_lru_ttl_and_utterance_cleanup() -> None:
    now = [1000.0]
    cache = TtsAudioCache(max_items=2, ttl_sec=10.0, clock=lambda: now[0])

    c1 = cache.put("utt_1", b"aaa", "audio/wav", "wav")
    c2 = cache.put("utt_2", b"bbb", "audio/mpeg", "mp3")
    assert cache.size == 2

    # Touch c1 so c2 becomes least recently used
    assert cache.get(c1.audio_id) is not None
    c3 = cache.put("utt_3", b"ccc", "audio/wav", "wav")
    assert cache.size == 2
    assert cache.get(c2.audio_id) is None
    assert cache.get(c1.audio_id) is not None
    assert cache.get(c3.audio_id) is not None

    # Delete by utterance
    removed = cache.delete_by_utterance("utt_1")
    assert removed == 1
    assert cache.get(c1.audio_id) is None
    assert cache.size == 1

    # TTL expiration
    now[0] += 11.0
    assert cache.get(c3.audio_id) is None
    assert cache.size == 0

    # Empty bytes rejected
    with pytest.raises(ValueError):
        cache.put("utt_empty", b"", "audio/wav", "wav")


# ---------------------------------------------------------------------------
# 3. GPT-SoVITS Client & Emotion Ref Resolution Tests
# ---------------------------------------------------------------------------


def test_gpt_sovits_emotion_ref_matching_and_normal_fallback(tmp_path: Path) -> None:
    async def _run() -> None:
        voices_dir = tmp_path / "assets" / "voices"
        voices_dir.mkdir(parents=True)
        normal_wav = voices_dir / "normal.wav"
        happy_wav = voices_dir / "happy.wav"
        normal_wav.write_bytes(_make_wav_bytes(100))
        happy_wav.write_bytes(_make_wav_bytes(100))
        # star_eyes.wav intentionally absent on disk

        sent_payloads: list[dict[str, Any]] = []
        demo_wav = _make_wav_bytes(250)

        def handler(request: httpx.Request) -> httpx.Response:
            sent_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, content=demo_wav, headers={"content-type": "audio/wav"})

        cfg = _make_config()
        client = GptSoVitsClient(cfg, tmp_path, transport=httpx.MockTransport(handler))
        try:
            # 1) Exact emotion match ("happy")
            res_happy = await client.synthesize("太开心了！", expression="happy")
            assert res_happy.engine == "gpt_sovits"
            assert res_happy.fallback_active is False
            assert res_happy.content_type == "audio/wav"
            assert res_happy.media_ext == "wav"
            assert res_happy.duration_ms == 250
            assert Path(sent_payloads[-1]["ref_audio_path"]) == happy_wav.resolve()
            assert sent_payloads[-1]["prompt_text"] == "开心参考台词！"
            assert sent_payloads[-1]["text"] == "太开心了！"
            assert sent_payloads[-1]["text_lang"] == "zh"
            assert sent_payloads[-1]["media_type"] == "wav"
            assert sent_payloads[-1]["streaming_mode"] is False

            # 2) Emotion ref file missing ("star_eyes") -> falls back to "normal"
            res_star = await client.synthesize("哇塞好酷！", expression="star_eyes")
            assert res_star.engine == "gpt_sovits"
            assert Path(sent_payloads[-1]["ref_audio_path"]) == normal_wav.resolve()
            assert sent_payloads[-1]["prompt_text"] == "默认参考台词。"

            # 3) Unconfigured expression ("sweat") -> falls back to "normal"
            await client.synthesize("额有点超纲。", expression="sweat")
            assert Path(sent_payloads[-1]["ref_audio_path"]) == normal_wav.resolve()
        finally:
            await client.close()

    asyncio.run(_run())


def test_gpt_sovits_checks_disk_before_http_and_raises_on_errors(tmp_path: Path) -> None:
    async def _run() -> None:
        http_calls = 0

        def counting_handler(request: httpx.Request) -> httpx.Response:
            nonlocal http_calls
            http_calls += 1
            return httpx.Response(200, content=b"WAV")

        cfg = _make_config()
        client = GptSoVitsClient(cfg, tmp_path, transport=httpx.MockTransport(counting_handler))
        try:
            # Neither happy.wav nor normal.wav exists -> must raise BEFORE HTTP call
            with pytest.raises(TtsEngineError, match="reference audio not found"):
                await client.synthesize("测试", expression="happy")
            assert http_calls == 0
        finally:
            await client.close()

        # Create normal.wav and test timeout / network error / non-200 / empty body
        voices_dir = tmp_path / "assets" / "voices"
        voices_dir.mkdir(parents=True)
        (voices_dir / "normal.wav").write_bytes(b"RIFF")

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out")

        def status_500_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="internal server error")

        def empty_body_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"")

        for handler, expected_match in [
            (timeout_handler, "timed out"),
            (status_500_handler, "HTTP 500"),
            (empty_body_handler, "empty audio"),
        ]:
            c = GptSoVitsClient(cfg, tmp_path, transport=httpx.MockTransport(handler))
            try:
                with pytest.raises(TtsEngineError, match=expected_match):
                    await c.synthesize("测试", expression="normal")
            finally:
                await c.close()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 4. Edge-TTS Client & Synthesizer Fallback + Recovery Tests
# ---------------------------------------------------------------------------


def test_edge_tts_client_and_missing_package_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _run() -> None:
        cfg = _make_config()
        calls: list[dict[str, Any]] = []
        client = EdgeTtsClient(cfg, communicate_factory=_make_fake_edge_factory(recorded_calls=calls))
        res = await client.synthesize("你好世界")
        assert res.audio_bytes == b"ID3-FAKE-MP3-1-PART-2"
        assert res.content_type == "audio/mpeg"
        assert res.media_ext == "mp3"
        assert res.engine == "edge_tts"
        assert res.fallback_active is False
        assert calls == [
            {
                "text": "你好世界",
                "voice": "zh-CN-XiaoyiNeural",
                "rate": "+5%",
                "pitch": "+2Hz",
            }
        ]

        # Missing edge_tts package raises TtsEngineError gracefully
        monkeypatch.setitem(sys.modules, "edge_tts", None)
        bare_client = EdgeTtsClient(cfg)
        with pytest.raises(TtsEngineError, match="edge-tts"):
            await bare_client.synthesize("测试")

    asyncio.run(_run())


def test_synthesizer_fallback_on_missing_ref_timeout_non200_and_recovery(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_config()
        mode = ["ok"]
        demo_wav = _make_wav_bytes(150)

        def handler(request: httpx.Request) -> httpx.Response:
            if mode[0] == "timeout":
                raise httpx.ReadTimeout("slow local gpu")
            if mode[0] == "500":
                return httpx.Response(503, text="service unavailable")
            return httpx.Response(200, content=demo_wav, headers={"content-type": "audio/wav"})

        sovits = GptSoVitsClient(cfg, tmp_path, transport=httpx.MockTransport(handler))
        edge = EdgeTtsClient(cfg, communicate_factory=_make_fake_edge_factory())
        synth = TtsSynthesizer(cfg, tmp_path, gpt_sovits_client=sovits, edge_tts_client=edge)

        try:
            # Case A: Missing reference audio on disk -> seamless Edge-TTS fallback
            r1 = await synth.synthesize("无参考音频兜底", expression="normal")
            assert r1.engine == "edge_tts"
            assert r1.fallback_active is True
            assert synth.active_engine == "edge_tts"
            assert synth.fallback_active is True
            assert synth.last_error is not None and "reference audio" in synth.last_error

            # Create normal.wav on disk for subsequent cases
            voices_dir = tmp_path / "assets" / "voices"
            voices_dir.mkdir(parents=True)
            (voices_dir / "normal.wav").write_bytes(demo_wav)

            # Case B: Timeout -> fallback
            mode[0] = "timeout"
            r2 = await synth.synthesize("超时兜底", expression="normal")
            assert r2.engine == "edge_tts"
            assert r2.fallback_active is True
            assert synth.fallback_active is True
            assert synth.last_error is not None and "timed out" in synth.last_error

            # Case C: Non-200 -> fallback
            mode[0] = "500"
            r3 = await synth.synthesize("非200兜底", expression="normal")
            assert r3.engine == "edge_tts"
            assert r3.fallback_active is True
            assert synth.last_error is not None and "HTTP 503" in synth.last_error

            # Case D: Primary recovers -> resets fallback_active & last_error
            mode[0] = "ok"
            r4 = await synth.synthesize("主引擎恢复", expression="normal")
            assert r4.engine == "gpt_sovits"
            assert r4.fallback_active is False
            assert synth.active_engine == "gpt_sovits"
            assert synth.fallback_active is False
            assert synth.last_error is None
        finally:
            await synth.close()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 5. TtsPipelineManager: Concurrent Out-of-Order Synth -> Ordered Dispatch
# ---------------------------------------------------------------------------


def test_manager_concurrent_out_of_order_synthesis_dispatches_strictly_in_order(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_config()
        hub = ConnectionHub(StageState())
        stage_ws = FakeWebSocket()
        await hub.connect_stage(stage_ws)

        completion_order: list[str] = []
        active_synth = 0
        max_active_synth = 0

        delays = {
            "第一句慢！": 0.09,
            "第二句极快！": 0.01,
            "第三句中等。": 0.02,
        }

        class _OutOfOrderSynthesizer(TtsSynthesizer):
            async def synthesize(self, text: str, *, expression: str = "normal") -> SynthesizedAudio:
                nonlocal active_synth, max_active_synth
                active_synth += 1
                max_active_synth = max(max_active_synth, active_synth)
                try:
                    await asyncio.sleep(delays[text])
                    completion_order.append(text)
                    return SynthesizedAudio(
                        audio_bytes=f"AUDIO:{text}".encode("utf-8"),
                        content_type="audio/wav",
                        media_ext="wav",
                        engine="gpt_sovits",
                        fallback_active=False,
                        duration_ms=120,
                    )
                finally:
                    active_synth -= 1

        synth = _OutOfOrderSynthesizer(cfg, tmp_path)
        manager = TtsPipelineManager(
            config=cfg,
            project_root=tmp_path,
            hub=hub,
            synthesizer=synth,
            max_concurrency=2,
            max_in_flight_stage=5,
        )
        manager.bind_hub_hooks()

        try:
            resp = await manager.speak_text(
                "[star_eyes][lean_in] 第一句慢！[happy] 第二句极快！[blush][nod] 第三句中等。",
                reply_to={"user": "极客观众", "text": "讲讲架构"},
            )
            assert resp["accepted"] is True
            assert resp["segment_count"] == 3
            assert [s["index"] for s in resp["segments"]] == [0, 1, 2]
            assert [s["expression"] for s in resp["segments"]] == ["star_eyes", "happy", "blush"]
            assert [s["motion"] for s in resp["segments"]] == ["lean_in", None, "nod"]

            await manager.wait_idle(timeout=2.0)

            # Synthesis ran concurrently (bounded by 2) and seg 1 finished BEFORE seg 0
            assert max_active_synth == 2
            assert completion_order.index("第二句极快！") < completion_order.index("第一句慢！")

            # Stage received speech.enqueue STRICTLY in segment order [0, 1, 2]
            enqueued = [m["payload"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert [p["text"] for p in enqueued] == ["第一句慢！", "第二句极快！", "第三句中等。"]
            assert [p["utterance_id"] for p in enqueued] == [s["utterance_id"] for s in resp["segments"]]
            assert [p["expression"] for p in enqueued] == ["star_eyes", "happy", "blush"]
            assert [p["motion"] for p in enqueued] == ["lean_in", None, "nod"]
            assert all(p["reply_to"] == {"user": "极客观众", "text": "讲讲架构"} for p in enqueued)
            assert all(p["engine"] == "gpt_sovits" and p["fallback_active"] is False for p in enqueued)

            # Cached audio retrievable via get_audio(audio_id)
            for payload in enqueued:
                assert payload["audio_url"].startswith("/api/tts/audio/")
                audio_id = payload["audio_url"].rsplit("/", 1)[-1]
                clip = manager.get_audio(audio_id)
                assert clip is not None
                assert clip.data == f"AUDIO:{payload['text']}".encode("utf-8")

            # Telemetry hook reports accurate live status
            telemetry = hub.build_telemetry()
            assert telemetry["tts_engine"] == "gpt_sovits"
            assert telemetry["tts_fallback_active"] is False
            assert telemetry["tts_queue_size"] == 0
        finally:
            await manager.close()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 6. Backpressure & speech.finished Audio Cache Cleanup Tests
# ---------------------------------------------------------------------------


def test_manager_stage_backpressure_and_finished_cleanup(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_config()
        hub = ConnectionHub(StageState())
        stage_ws = FakeWebSocket()
        await hub.connect_stage(stage_ws)

        class _InstantSynth(TtsSynthesizer):
            async def synthesize(self, text: str, *, expression: str = "normal") -> SynthesizedAudio:
                return SynthesizedAudio(
                    audio_bytes=f"BYTES:{text}".encode("utf-8"),
                    content_type="audio/mpeg",
                    media_ext="mp3",
                    engine="edge_tts",
                    fallback_active=True,
                )

        manager = TtsPipelineManager(
            config=cfg,
            project_root=tmp_path,
            hub=hub,
            synthesizer=_InstantSynth(cfg, tmp_path),
            max_concurrency=2,
            max_in_flight_stage=2,
            receipt_timeout_sec=5.0,
        )
        manager.bind_hub_hooks()

        try:
            resp = await manager.speak_text("第一句。第二句。第三句。第四句。")
            assert resp["segment_count"] == 4

            # Allow first 2 segments to dispatch and hit max_in_flight_stage=2
            for _ in range(40):
                enqueued = [m["payload"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
                if len(enqueued) == 2:
                    break
                await asyncio.sleep(0.01)

            enqueued = [m["payload"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert len(enqueued) == 2
            assert manager.get_status()["in_flight_count"] == 2
            assert manager.get_status()["queue_size"] == 2
            assert manager.get_status()["cached_audio_count"] == 2

            # Verify segment 3 is held back by backpressure
            await asyncio.sleep(0.04)
            assert len([m for m in stage_ws.messages if m["type"] == "speech.enqueue"]) == 2

            # Stage starts & finishes utterance 0 -> deletes clip 0 and unlocks segment 3
            utt_0 = enqueued[0]["utterance_id"]
            audio_id_0 = enqueued[0]["audio_url"].rsplit("/", 1)[-1]
            assert manager.get_audio(audio_id_0) is not None

            await hub.handle_stage_message(stage_ws, {"type": "speech.started", "payload": {"utterance_id": utt_0}})
            await hub.handle_stage_message(stage_ws, {"type": "speech.finished", "payload": {"utterance_id": utt_0}})

            assert manager.get_audio(audio_id_0) is None

            for _ in range(40):
                if len([m for m in stage_ws.messages if m["type"] == "speech.enqueue"]) == 3:
                    break
                await asyncio.sleep(0.01)
            assert len([m for m in stage_ws.messages if m["type"] == "speech.enqueue"]) == 3

            # Finish utterance 1 -> unlocks segment 4
            utt_1 = enqueued[1]["utterance_id"]
            audio_id_1 = enqueued[1]["audio_url"].rsplit("/", 1)[-1]
            await hub.handle_stage_message(stage_ws, {"type": "speech.finished", "payload": {"utterance_id": utt_1}})
            assert manager.get_audio(audio_id_1) is None

            await manager.wait_idle(timeout=2.0)
            all_enqueued = [m["payload"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert [p["text"] for p in all_enqueued] == ["第一句。", "第二句。", "第三句。", "第四句。"]
        finally:
            await manager.close()

    asyncio.run(_run())


def test_manager_no_stage_clients_and_receipt_timeout_never_hang(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_config()
        hub = ConnectionHub(StageState())

        class _FastSynth(TtsSynthesizer):
            async def synthesize(self, text: str, *, expression: str = "normal") -> SynthesizedAudio:
                return SynthesizedAudio(
                    audio_bytes=b"MP3",
                    content_type="audio/mpeg",
                    media_ext="mp3",
                    engine="edge_tts",
                    fallback_active=True,
                )

        # 1) No stage clients connected -> should dispatch all 3 without hanging
        manager = TtsPipelineManager(
            config=cfg,
            project_root=tmp_path,
            hub=hub,
            synthesizer=_FastSynth(cfg, tmp_path),
            max_in_flight_stage=1,
            receipt_timeout_sec=0.06,
        )
        manager.bind_hub_hooks()
        try:
            empty_resp = await manager.speak_text("   ！？ ")
            assert empty_resp["accepted"] is False
            assert empty_resp["segment_count"] == 0
            assert empty_resp["segments"] == []

            await manager.speak_text("一。二。三。")
            await manager.wait_idle(timeout=1.0)
            assert manager.get_status()["queue_size"] == 0
            assert manager.get_status()["in_flight_count"] == 0

            # 2) Stage client connected but never sends speech.finished -> receipt_timeout_sec unblocks
            stage_ws = FakeWebSocket()
            await hub.connect_stage(stage_ws)
            await manager.speak_text("甲。乙。")
            await manager.wait_idle(timeout=1.0)
            enqueued = [m["payload"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert [p["text"] for p in enqueued] == ["甲。", "乙。"]
        finally:
            await manager.close()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 7. Interrupt & Generation Guard (Zero Stale Dispatches + No Recursion)
# ---------------------------------------------------------------------------


def test_manager_interrupt_cancels_pending_synthesis_with_zero_stale_dispatches(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_config()
        hub = ConnectionHub(StageState())
        stage_ws = FakeWebSocket()
        await hub.connect_stage(stage_ws)

        synth_started = asyncio.Event()
        cancelled_counter = 0

        class _SlowSynth(TtsSynthesizer):
            async def synthesize(self, text: str, *, expression: str = "normal") -> SynthesizedAudio:
                nonlocal cancelled_counter
                synth_started.set()
                try:
                    if text.startswith("新句子"):
                        await asyncio.sleep(0.01)
                    else:
                        await asyncio.sleep(0.5)
                    return SynthesizedAudio(
                        audio_bytes=f"DATA:{text}".encode("utf-8"),
                        content_type="audio/wav",
                        media_ext="wav",
                        engine="gpt_sovits",
                        fallback_active=False,
                    )
                except asyncio.CancelledError:
                    cancelled_counter += 1
                    raise

        manager = TtsPipelineManager(
            config=cfg,
            project_root=tmp_path,
            hub=hub,
            synthesizer=_SlowSynth(cfg, tmp_path),
            max_concurrency=2,
            max_in_flight_stage=2,
        )
        manager.bind_hub_hooks()

        try:
            await manager.speak_text("旧一。旧二。旧三。旧四。")
            await asyncio.wait_for(synth_started.wait(), timeout=1.0)

            res = await manager.interrupt("manual_emergency")
            assert res["interrupted"] is True
            assert res["cancelled_count"] == 4
            assert res["queue_size"] == 0
            assert cancelled_counter >= 1

            status = manager.get_status()
            assert status["queue_size"] == 0
            assert status["in_flight_count"] == 0
            assert status["cached_audio_count"] == 0

            # Wait briefly to verify ZERO stale dispatches leak onto stage
            await asyncio.sleep(0.08)
            stale_enqueues = [m for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert stale_enqueues == []
            interrupt_msgs = [m for m in stage_ws.messages if m["type"] == "speech.interrupt"]
            assert len(interrupt_msgs) == 1

            # Verify hub-driven interrupt does not recurse infinitely
            synth_started.clear()
            await manager.speak_text("旧五。旧六。")
            await asyncio.wait_for(synth_started.wait(), timeout=1.0)
            await hub.interrupt_speech("control.emergency_mute")
            assert manager.get_status()["queue_size"] == 0

            # Verify speak_text(..., interrupt_current=True) replaces old batch cleanly
            synth_started.clear()
            await manager.speak_text("旧七。旧八。")
            await asyncio.wait_for(synth_started.wait(), timeout=1.0)

            new_resp = await manager.speak_text("新句子一！新句子二！", interrupt_current=True)
            assert new_resp["accepted"] is True
            await manager.wait_idle(timeout=2.0)

            final_enqueues = [m["payload"]["text"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert final_enqueues == ["新句子一！", "新句子二！"]
        finally:
            await manager.close()

    asyncio.run(_run())


def test_default_example_config_loads_for_tts_clients(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[2]
    cfg, _, _ = load_app_config(config_path=tmp_path / "missing.yaml", project_root=project_root)
    sovits = GptSoVitsClient(cfg, project_root)
    edge = EdgeTtsClient(cfg)
    assert sovits.api_url == "http://127.0.0.1:9880/tts"
    assert sovits.timeout_sec == 12.0
    assert "normal" in sovits.emotion_refs
    assert "star_eyes" in sovits.emotion_refs
    assert edge.voice == "zh-CN-XiaoyiNeural"
    assert edge.rate == "+5%"
    assert edge.pitch == "+2Hz"


def test_manager_end_to_end_fallback_telemetry_and_total_failure_resilience(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_config()
        hub = ConnectionHub(StageState())
        stage_ws = FakeWebSocket()
        ctrl_ws = FakeWebSocket()
        await hub.connect_stage(stage_ws)
        await hub.connect_control(ctrl_ws)

        edge_fail = [False]

        def edge_factory(*, text: str, voice: str, rate: str, pitch: str):
            err = RuntimeError("edge offline") if edge_fail[0] else None
            return _make_fake_edge_factory(error=err)(text=text, voice=voice, rate=rate, pitch=pitch)

        sovits = GptSoVitsClient(
            cfg,
            tmp_path,
            transport=httpx.MockTransport(lambda req: httpx.Response(500, text="down")),
        )
        edge = EdgeTtsClient(cfg, communicate_factory=edge_factory)
        synth = TtsSynthesizer(cfg, tmp_path, gpt_sovits_client=sovits, edge_tts_client=edge)
        manager = TtsPipelineManager(
            config=cfg,
            project_root=tmp_path,
            hub=hub,
            synthesizer=synth,
            max_in_flight_stage=4,
        )
        manager.bind_hub_hooks()

        try:
            # 1) Primary fails (no ref audio) -> Edge-TTS fallback succeeds and updates telemetry
            await manager.speak_text("[happy] 自动兜底播报测试！")
            await manager.wait_idle(timeout=2.0)

            enqueued = [m["payload"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert len(enqueued) == 1
            assert enqueued[0]["engine"] == "edge_tts"
            assert enqueued[0]["fallback_active"] is True

            telemetry = hub.build_telemetry()
            assert telemetry["tts_engine"] == "edge_tts"
            assert telemetry["tts_fallback_active"] is True
            assert telemetry["tts_last_error"] is not None

            # 2) Both primary & fallback fail -> logs error and does not crash dispatcher
            edge_fail[0] = True
            await manager.speak_text("这条会双双失败。")
            await manager.wait_idle(timeout=2.0)
            error_logs = [
                m["payload"]
                for m in ctrl_ws.messages
                if m["type"] == "control.log" and m["payload"].get("level") == "error"
            ]
            assert len(error_logs) >= 1

            # 3) Subsequent speak still works once fallback recovers
            edge_fail[0] = False
            await manager.speak_text("恢复正常播报！")
            await manager.wait_idle(timeout=2.0)
            enqueued_after = [m["payload"] for m in stage_ws.messages if m["type"] == "speech.enqueue"]
            assert [p["text"] for p in enqueued_after] == ["自动兜底播报测试！", "恢复正常播报！"]
        finally:
            await manager.close()

    asyncio.run(_run())

