from __future__ import annotations

import asyncio
import base64
import io
from typing import Any

import pytest
from PIL import Image, ImageDraw

from app.api.ws_hub import ConnectionHub
from app.brain.events import EventType, StreamEvent
from app.brain.llm_client import MultiSlotLlmClient, _convert_content_to_gemini_parts
from app.config import AppConfig
from app.safety.budget import HourlyBudgetLimiter
from app.stage.state import StageState, default_vision_state
from app.vision import (
    CapturedFrame,
    MonitorInfo,
    VisionManager,
    WindowInfo,
    WindowsScreenCapturer,
    compute_frame_diff,
    encode_pil_image,
)


# ---------------------------------------------------------------------------
# Offline Test Helpers & Fakes
# ---------------------------------------------------------------------------


class FakeWebSocket:
    """In-memory WebSocket double recording all JSON envelopes sent by ConnectionHub."""

    def __init__(self) -> None:
        self.accepted: bool = False
        self.messages: list[dict[str, Any]] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, message: dict[str, Any]) -> None:
        self.messages.append(message)

    def messages_of(self, msg_type: str) -> list[dict[str, Any]]:
        return [m for m in self.messages if m.get("type") == msg_type]


class FakeClock:
    """Deterministic monotonic clock for cooldown & preview FPS tests."""

    def __init__(self, initial: float = 100.0) -> None:
        self.now: float = float(initial)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


class FakeCapturer:
    """Programmable screen capturer returning queued synthetic frames or raising errors."""

    def __init__(
        self,
        frames: list[CapturedFrame] | None = None,
        *,
        monitors: list[MonitorInfo] | None = None,
        windows: list[WindowInfo] | None = None,
        error: Exception | None = None,
        backend: str = "mss+win32",
    ) -> None:
        self._frames: list[CapturedFrame] = list(frames or [])
        self._monitors: list[MonitorInfo] = list(monitors or [])
        self._windows: list[WindowInfo] = list(windows or [])
        self.error: Exception | None = error
        self._backend = backend
        self.capture_calls: list[dict[str, Any]] = []

    @property
    def capture_backend(self) -> str:
        return self._backend

    def list_monitors(self) -> list[MonitorInfo]:
        return list(self._monitors)

    def list_windows(self) -> list[WindowInfo]:
        return list(self._windows)

    def capture(self, **kwargs: Any) -> CapturedFrame:
        self.capture_calls.append(dict(kwargs))
        if self.error is not None:
            raise self.error
        if not self._frames:
            raise RuntimeError("No synthetic frame queued in FakeCapturer")
        if len(self._frames) > 1:
            return self._frames.pop(0)
        return self._frames[0]


def make_solid_image(
    color: tuple[int, int, int],
    *,
    size: tuple[int, int] = (320, 180),
) -> Image.Image:
    return Image.new("RGB", size, color)


def make_panel_image(
    bg: tuple[int, int, int],
    panel_color: tuple[int, int, int],
    *,
    panel_box: tuple[int, int, int, int] = (0, 0, 160, 180),
    size: tuple[int, int] = (320, 180),
) -> Image.Image:
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle(panel_box, fill=panel_color)
    return img


def make_frame(
    img: Image.Image,
    *,
    label: str = "显示器 1 (1920x1080)",
    captured_at_ms: int = 1_700_000_000_000,
    max_width: int = 960,
) -> CapturedFrame:
    return encode_pil_image(
        img,
        target_label=label,
        max_width=max_width,
        captured_at_ms=captured_at_ms,
    )


def make_config(
    *,
    vision_overrides: dict[str, Any] | None = None,
    vision_budget_limit: int = 60,
) -> AppConfig:
    vision_cfg: dict[str, Any] = {
        "enabled": False,
        "target_mode": "window",
        "target_window_keyword": "",
        "target_monitor_index": 1,
        "poll_interval_sec": 2.0,
        "diff_threshold": 0.08,
        "min_llm_interval_sec": 15.0,
        "stage_display_mode": "projection",
        "preview_fps": 2.0,
    }
    if vision_overrides:
        vision_cfg.update(vision_overrides)
    return AppConfig(
        vision=vision_cfg,
        safety={"budget": {"max_vision_calls_per_hour": vision_budget_limit}},
    )


def make_hub() -> tuple[ConnectionHub, FakeWebSocket, FakeWebSocket]:
    hub = ConnectionHub(StageState())
    stage_ws = FakeWebSocket()
    control_ws = FakeWebSocket()
    hub.stage_clients.add(stage_ws)  # type: ignore[arg-type]
    hub.control_clients.add(control_ws)  # type: ignore[arg-type]
    return hub, stage_ws, control_ws


# ---------------------------------------------------------------------------
# 1. Frame Diff & Encoding Tests
# ---------------------------------------------------------------------------


def test_compute_frame_diff_first_identical_subtle_and_major() -> None:
    dark_frame = make_frame(make_solid_image((20, 24, 30)))
    identical_frame = make_frame(make_solid_image((20, 24, 30)))
    # Subtle brightness drift (+3 luma) simulating compression / minor noise
    subtle_frame = make_frame(make_solid_image((23, 27, 33)))
    # Major UI scene switch (dark editor -> bright slide with contrast block)
    major_frame = make_frame(make_panel_image((235, 240, 245), (30, 120, 220)))

    # First frame always returns 1.0
    assert compute_frame_diff(None, dark_frame.grayscale_thumb) == 1.0

    # Identical thumbnails return exact 0.0
    assert compute_frame_diff(dark_frame.grayscale_thumb, identical_frame.grayscale_thumb) == 0.0

    # Minor noise stays well below 0.02
    subtle_diff = compute_frame_diff(dark_frame.grayscale_thumb, subtle_frame.grayscale_thumb)
    assert 0.0 < subtle_diff < 0.02

    # Real scene switch clearly exceeds 0.08
    major_diff = compute_frame_diff(dark_frame.grayscale_thumb, major_frame.grayscale_thumb)
    assert major_diff > 0.08
    assert major_diff <= 1.0

    # Mismatched thumbnail length returns 1.0 safely
    assert compute_frame_diff(b"\x00\x00", dark_frame.grayscale_thumb) == 1.0


def test_encode_pil_image_resizes_and_encodes_valid_jpeg() -> None:
    rgba_img = Image.new("RGBA", (1920, 1080), (45, 90, 180, 200))
    frame = encode_pil_image(
        rgba_img,
        target_label="测试窗口",
        max_width=640,
        jpeg_quality=72,
        thumb_size=(64, 36),
        captured_at_ms=123456,
    )

    assert frame.width == 640
    assert frame.height == 360
    assert frame.mime_type == "image/jpeg"
    assert frame.target_label == "测试窗口"
    assert frame.captured_at_ms == 123456
    assert len(frame.grayscale_thumb) == 64 * 36
    assert base64.b64decode(frame.image_b64) == frame.image_bytes

    decoded = Image.open(io.BytesIO(frame.image_bytes))
    assert decoded.format == "JPEG"
    assert decoded.size == (640, 360)


# ---------------------------------------------------------------------------
# 2. Static Frame Sequence Skipped
# ---------------------------------------------------------------------------


def test_static_frame_sequence_skips_llm_and_events() -> None:
    async def _run() -> None:
        clock = FakeClock(100.0)
        hub, _, _ = make_hub()
        cfg = make_config(vision_overrides={"diff_threshold": 0.08, "min_llm_interval_sec": 10.0})
        limiter = HourlyBudgetLimiter(cfg.safety["budget"], clock=clock)

        llm_calls: list[Any] = []
        client = MultiSlotLlmClient(cfg, budget_limiter=limiter)
        client.set_mock_handler("vision", lambda messages: (llm_calls.append(messages), "静态测试画面")[1])

        events: list[StreamEvent] = []
        mgr = VisionManager(
            cfg,
            hub,
            llm_client=client,
            budget_limiter=limiter,
            on_event=events.append,
            capturer=FakeCapturer(),
            clock=clock,
        )

        # Seed initial frame directly so subsequent static frames have diff < threshold
        base_frame = make_frame(make_solid_image((60, 60, 60)))
        mgr._prev_thumb = base_frame.grayscale_thumb

        for i in range(4):
            clock.advance(20.0)
            # Identical and +2 luma micro-jitter frames
            delta = i % 2
            frame = make_frame(make_solid_image((60 + delta, 60 + delta, 60 + delta)))
            res = await mgr.process_single_frame(frame, now=clock.now)
            assert res["analyzed"] is False
            assert res["event_emitted"] is False
            assert res["diff"] < 0.08

        assert len(llm_calls) == 0
        assert len(events) == 0
        assert limiter.get_snapshot()["slots"]["vision"]["used"] == 0

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. Significant Frame Change Triggers Observation + VISION_UPDATE (Mock & LLM)
# ---------------------------------------------------------------------------


def test_significant_change_local_mock_mode_emits_vision_update() -> None:
    async def _run() -> None:
        clock = FakeClock(200.0)
        hub, stage_ws, control_ws = make_hub()
        cfg = make_config()
        limiter = HourlyBudgetLimiter(cfg.safety["budget"], clock=clock)

        events: list[StreamEvent] = []
        mgr = VisionManager(
            cfg,
            hub,
            llm_client=None,
            budget_limiter=limiter,
            on_event=events.append,
            capturer=FakeCapturer(),
            clock=clock,
        )

        assert mgr.mock_mode is True
        assert set(mgr.get_status().keys()) == set(default_vision_state().keys())

        # Seed dark frame, then jump to bright frame
        dark = make_frame(make_solid_image((15, 15, 20)), label="窗口: VS Code")
        bright = make_frame(make_solid_image((235, 240, 245)), label="窗口: Chrome 文档")
        mgr._prev_thumb = dark.grayscale_thumb

        res = await mgr.process_single_frame(bright, now=clock.now)

        assert res["ok"] is True
        assert res["analyzed"] is True
        assert res["mock_mode"] is True
        assert res["event_emitted"] is True
        assert res["diff"] > 0.08
        assert "窗口: Chrome 文档" in res["observation"]
        assert f"{bright.width}x{bright.height}" in res["observation"]
        assert "明亮浅色" in res["observation"]

        assert len(events) == 1
        ev = events[0]
        assert ev.event_type == EventType.VISION_UPDATE
        assert ev.user_id == "vision"
        assert ev.username == "视觉感知"
        assert ev.platform == "vision"
        assert ev.content == res["observation"]
        assert ev.raw["mock_mode"] is True
        assert ev.raw["target_label"] == "窗口: Chrome 文档"

        # Budget consumed once in mock mode and synced to hub telemetry
        assert limiter.get_snapshot()["slots"]["vision"]["used"] == 1
        assert hub.state.vision["last_observation"] == res["observation"]
        assert len(stage_ws.messages_of("stage.vision")) >= 1
        assert len(control_ws.messages_of("control.telemetry")) >= 1

    asyncio.run(_run())


def test_significant_change_configured_multimodal_llm_emits_vision_update() -> None:
    async def _run() -> None:
        clock = FakeClock(300.0)
        hub, _, _ = make_hub()
        cfg = make_config()
        limiter = HourlyBudgetLimiter(cfg.safety["budget"], clock=clock)

        captured_messages: list[list[dict[str, Any]]] = []

        async def _vision_handler(messages: list[dict[str, Any]], tools: list[Any]) -> str:
            captured_messages.append(messages)
            assert tools == []
            return "屏幕上展示了 Python 异步架构图，右侧终端刚刚跑通全部单元测试。"

        client = MultiSlotLlmClient(cfg, budget_limiter=limiter)
        client.set_mock_handler("vision", _vision_handler)

        events: list[StreamEvent] = []

        async def _on_event(ev: StreamEvent) -> None:
            events.append(ev)

        mgr = VisionManager(
            cfg,
            hub,
            llm_client=client,
            budget_limiter=limiter,
            on_event=_on_event,
            capturer=FakeCapturer(),
            clock=clock,
        )

        assert mgr.mock_mode is False
        assert mgr.get_status()["mock_mode"] is False

        frame = make_frame(
            make_panel_image((20, 30, 45), (220, 220, 230)),
            label="窗口: Cursor IDE",
        )
        res = await mgr.process_single_frame(frame, now=clock.now, prompt_hint="关注终端输出")

        assert res["ok"] is True
        assert res["analyzed"] is True
        assert res["mock_mode"] is False
        assert res["event_emitted"] is True
        assert res["observation"] == "屏幕上展示了 Python 异步架构图，右侧终端刚刚跑通全部单元测试。"

        # Verify OpenAI-style multimodal data URI AND Gemini conversion compatibility
        assert len(captured_messages) == 1
        user_content = captured_messages[0][1]["content"]
        assert isinstance(user_content, list)
        image_parts = [p for p in user_content if isinstance(p, dict) and p.get("type") == "image_url"]
        assert len(image_parts) == 1
        url = image_parts[0]["image_url"]["url"]
        assert url == f"data:image/jpeg;base64,{frame.image_b64}"

        gemini_parts = _convert_content_to_gemini_parts(user_content)
        inline_parts = [p for p in gemini_parts if "inlineData" in p]
        assert len(inline_parts) == 1
        assert inline_parts[0]["inlineData"]["mimeType"] == "image/jpeg"
        assert inline_parts[0]["inlineData"]["data"] == frame.image_b64

        # Verify single budget consumption (no double-counting between VisionManager & MultiSlotLlmClient)
        assert limiter.get_snapshot()["slots"]["vision"]["used"] == 1
        assert len(events) == 1
        assert events[0].event_type == EventType.VISION_UPDATE
        assert events[0].content == res["observation"]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 4. Cooldown Throttling
# ---------------------------------------------------------------------------


def test_cooldown_throttles_rapid_changes_and_recovers_after_interval() -> None:
    async def _run() -> None:
        clock = FakeClock(500.0)
        hub, _, _ = make_hub()
        cfg = make_config(vision_overrides={"min_llm_interval_sec": 15.0, "diff_threshold": 0.08})
        limiter = HourlyBudgetLimiter(cfg.safety["budget"], clock=clock)

        call_count = 0

        def _handler(messages: list[dict[str, Any]]) -> str:
            nonlocal call_count
            call_count += 1
            return f"第 {call_count} 次场景解读"

        client = MultiSlotLlmClient(cfg, budget_limiter=limiter)
        client.set_mock_handler("vision", _handler)

        events: list[StreamEvent] = []
        mgr = VisionManager(
            cfg,
            hub,
            llm_client=client,
            budget_limiter=limiter,
            on_event=events.append,
            capturer=FakeCapturer(),
            clock=clock,
        )

        f1 = make_frame(make_solid_image((10, 10, 10)))
        f2 = make_frame(make_solid_image((240, 240, 240)))
        f3 = make_frame(make_solid_image((20, 20, 20)))
        f4 = make_frame(make_solid_image((230, 230, 230)))

        # t=500: first frame triggers
        r1 = await mgr.process_single_frame(f1, now=clock.now)
        assert r1["analyzed"] is True
        assert call_count == 1

        # t=505 (5s < 15s): big change skipped by cooldown
        clock.advance(5.0)
        r2 = await mgr.process_single_frame(f2, now=clock.now)
        assert r2["diff"] > 0.5
        assert r2["analyzed"] is False
        assert r2["event_emitted"] is False
        assert call_count == 1

        # t=514.5 (14.5s < 15s): still within cooldown
        clock.advance(9.5)
        r3 = await mgr.process_single_frame(f3, now=clock.now)
        assert r3["diff"] > 0.5
        assert r3["analyzed"] is False
        assert call_count == 1

        # t=515.5 (15.5s >= 15s): cooldown expired -> triggers again!
        clock.advance(1.0)
        r4 = await mgr.process_single_frame(f4, now=clock.now)
        assert r4["diff"] > 0.5
        assert r4["analyzed"] is True
        assert r4["event_emitted"] is True
        assert call_count == 2
        assert len(events) == 2

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 5. Hourly Vision Budget Exhaustion Graceful Degradation
# ---------------------------------------------------------------------------


def test_budget_exhaustion_degrades_gracefully_without_raising() -> None:
    async def _run() -> None:
        clock = FakeClock(1000.0)
        hub, _, control_ws = make_hub()
        cfg = make_config(
            vision_overrides={"min_llm_interval_sec": 1.0, "diff_threshold": 0.08},
            vision_budget_limit=1,
        )
        limiter = HourlyBudgetLimiter(cfg.safety["budget"], clock=clock)

        llm_invocations = 0

        def _handler(messages: list[dict[str, Any]]) -> str:
            nonlocal llm_invocations
            llm_invocations += 1
            return "预算内首次视觉解读"

        client = MultiSlotLlmClient(cfg, budget_limiter=limiter)
        client.set_mock_handler("vision", _handler)

        events: list[StreamEvent] = []
        mgr = VisionManager(
            cfg,
            hub,
            llm_client=client,
            budget_limiter=limiter,
            on_event=events.append,
            capturer=FakeCapturer(),
            clock=clock,
        )

        f1 = make_frame(make_solid_image((15, 15, 15)))
        f2 = make_frame(make_solid_image((240, 240, 240)))

        # First call consumes the sole hourly vision call
        r1 = await mgr.process_single_frame(f1, now=clock.now)
        assert r1["analyzed"] is True
        assert r1["budget_exhausted"] is False
        assert llm_invocations == 1
        assert len(events) == 1

        # Second call after cooldown hits exhausted budget -> degrades cleanly
        clock.advance(5.0)
        r2 = await mgr.process_single_frame(f2, now=clock.now)
        assert r2["analyzed"] is False
        assert r2["budget_exhausted"] is True
        assert r2["event_emitted"] is False
        assert r2["error"] is not None
        assert "预算" in r2["error"]
        assert mgr.get_status()["last_error"] == r2["error"]
        assert llm_invocations == 1
        assert len(events) == 1
        assert len(control_ws.messages_of("control.telemetry")) >= 1

        # Also test mock-mode budget exhaustion with limit=0
        cfg_zero = make_config(vision_budget_limit=0)
        limiter_zero = HourlyBudgetLimiter(cfg_zero.safety["budget"], clock=clock)
        mgr_mock = VisionManager(
            cfg_zero,
            hub,
            llm_client=None,
            budget_limiter=limiter_zero,
            on_event=events.append,
            capturer=FakeCapturer(),
            clock=clock,
        )
        r3 = await mgr_mock.process_single_frame(f1, now=clock.now, force_llm=True)
        assert r3["analyzed"] is False
        assert r3["budget_exhausted"] is True
        assert "预算" in str(r3["error"])

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 6. Projection Mode Frame Push + Camera Auto-Shift & Restore
# ---------------------------------------------------------------------------


def test_projection_mode_pushes_frames_and_coordinates_camera() -> None:
    async def _run() -> None:
        clock = FakeClock(2000.0)
        hub, stage_ws, control_ws = make_hub()
        hub.state.set_camera(preset="closeup")
        assert hub.state.camera["preset"] == "closeup"

        frame_a = make_frame(make_solid_image((30, 80, 140)), label="显示器 1 (1920x1080)")
        frame_b = make_frame(make_solid_image((200, 120, 40)), label="显示器 1 (1920x1080)")
        capturer = FakeCapturer([frame_a, frame_b])
        cfg = make_config(
            vision_overrides={
                "poll_interval_sec": 60.0,  # prevent background ticks from interfering with manual frame checks
                "preview_fps": 2.0,         # 0.5s min interval
            }
        )
        mgr = VisionManager(cfg, hub, capturer=capturer, clock=clock)
        await mgr.initialize()

        try:
            # Enable projection mode -> camera auto-shifts to corner_right
            res = await mgr.configure({"enabled": True, "mode": "projection"})
            assert res["ok"] is True
            assert res["status"]["enabled"] is True
            assert res["status"]["visible"] is True
            assert res["status"]["mode"] == "projection"
            assert hub.state.camera["preset"] == "corner_right"
            assert len(stage_ws.messages_of("stage.vision")) >= 1
            assert len(control_ws.messages_of("stage.snapshot")) >= 1
            assert len(control_ws.messages_of("control.telemetry")) >= 1

            # Clear recorded messages to test preview FPS pushing cleanly
            stage_ws.messages.clear()

            # t=2000: first frame pushes stage.vision_frame
            r1 = await mgr.process_single_frame(frame_a, now=clock.now, force_llm=False)
            assert r1["preview_pushed"] is True
            pushed = stage_ws.messages_of("stage.vision_frame")
            assert len(pushed) == 1
            assert pushed[0]["payload"]["visible"] is True
            assert pushed[0]["payload"]["mode"] == "projection"
            assert pushed[0]["payload"]["image_b64"] == frame_a.image_b64
            assert pushed[0]["payload"]["width"] == frame_a.width

            # t=2000.1 (0.1s < 0.5s): preview push rate-limited
            clock.advance(0.1)
            r2 = await mgr.process_single_frame(frame_b, now=clock.now, force_llm=False)
            assert r2["preview_pushed"] is False
            assert len(stage_ws.messages_of("stage.vision_frame")) == 1

            # t=2000.6 (0.6s >= 0.5s): preview push allowed again
            clock.advance(0.5)
            r3 = await mgr.process_single_frame(frame_b, now=clock.now, force_llm=False)
            assert r3["preview_pushed"] is True
            assert len(stage_ws.messages_of("stage.vision_frame")) == 2

            # Disable -> restores original 'closeup' camera and sends empty visible=False frame
            stage_ws.messages.clear()
            off = await mgr.configure({"enabled": False})
            assert off["ok"] is True
            assert off["status"]["enabled"] is False
            assert off["status"]["visible"] is False
            assert hub.state.camera["preset"] == "closeup"
            hide_frames = stage_ws.messages_of("stage.vision_frame")
            assert len(hide_frames) == 1
            assert hide_frames[0]["payload"]["visible"] is False
            assert hide_frames[0]["payload"]["image_b64"] == ""
        finally:
            await mgr.close()

    asyncio.run(_run())


def test_projection_mode_preserves_existing_corner_camera() -> None:
    async def _run() -> None:
        hub, _, _ = make_hub()
        hub.state.set_camera(preset="corner_left")

        cfg = make_config(vision_overrides={"poll_interval_sec": 60.0})
        mgr = VisionManager(cfg, hub, capturer=FakeCapturer([make_frame(make_solid_image((50, 50, 50)))]))
        await mgr.initialize()
        try:
            await mgr.configure({"enabled": True, "mode": "projection"})
            # Already in corner_left -> do not force corner_right
            assert hub.state.camera["preset"] == "corner_left"

            await mgr.configure({"enabled": False})
            assert hub.state.camera["preset"] == "corner_left"
        finally:
            await mgr.close()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 7. Transparent Mode Hides Projection & Sets Transparent While Observing
# ---------------------------------------------------------------------------


def test_transparent_mode_hides_projection_and_keeps_observation_active() -> None:
    async def _run() -> None:
        clock = FakeClock(3000.0)
        hub, stage_ws, _ = make_hub()
        hub.state.set_camera(preset="bust")
        hub.state.set_transparent(False)

        f1 = make_frame(make_solid_image((20, 20, 20)), label="窗口: 游戏画面")
        f2 = make_frame(make_solid_image((230, 230, 230)), label="窗口: 游戏画面")
        capturer = FakeCapturer([f1, f2])

        events: list[StreamEvent] = []
        cfg = make_config(
            vision_overrides={
                "poll_interval_sec": 0.2,
                "min_llm_interval_sec": 1.0,
                "diff_threshold": 0.08,
            }
        )
        mgr = VisionManager(
            cfg,
            hub,
            on_event=events.append,
            capturer=capturer,
            clock=clock,
        )
        await mgr.initialize()

        try:
            # First enable projection -> camera moves to corner_right, transparent=False
            await mgr.configure({"enabled": True, "mode": "projection"})
            assert hub.state.camera["preset"] == "corner_right"
            assert hub.state.transparent is False

            # Switch to transparent mode -> hides projection, sets transparent=True, restores camera
            stage_ws.messages.clear()
            res = await mgr.configure({"display_mode": "transparent"})
            assert res["ok"] is True
            assert res["status"]["enabled"] is True
            assert res["status"]["mode"] == "transparent"
            assert res["status"]["visible"] is False
            assert hub.state.transparent is True
            assert hub.state.camera["preset"] == "bust"

            hide_msgs = stage_ws.messages_of("stage.vision_frame")
            assert len(hide_msgs) >= 1
            assert hide_msgs[-1]["payload"]["visible"] is False
            assert hide_msgs[-1]["payload"]["mode"] == "transparent"
            assert hide_msgs[-1]["payload"]["image_b64"] == ""

            # Background loop stays alive in transparent mode and emits VISION_UPDATE without pushing frames
            stage_ws.messages.clear()
            clock.advance(20.0)
            r = await mgr.process_single_frame(f2, now=clock.now)
            assert r["preview_pushed"] is False
            assert r["analyzed"] is True
            assert r["event_emitted"] is True
            assert len(stage_ws.messages_of("stage.vision_frame")) == 0
            assert any(ev.event_type == EventType.VISION_UPDATE for ev in events)

            # Switch back to projection while enabled -> transparent turns back False, camera to corner_right
            back = await mgr.configure({"stage_display_mode": "projection"})
            assert back["status"]["mode"] == "projection"
            assert back["status"]["visible"] is True
            assert hub.state.transparent is False
            assert hub.state.camera["preset"] == "corner_right"

            # Switch to transparent again and then disable -> restores transparent=False
            await mgr.configure({"mode": "transparent"})
            assert hub.state.transparent is True
            await mgr.configure({"enabled": False})
            assert hub.state.transparent is False
            assert hub.state.camera["preset"] == "bust"
        finally:
            await mgr.close()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 8. trigger_snapshot Forced Capture & Graceful Capture Error
# ---------------------------------------------------------------------------


def test_trigger_snapshot_success_and_capture_error() -> None:
    async def _run() -> None:
        clock = FakeClock(4000.0)
        hub, _, _ = make_hub()
        cfg = make_config()

        snap_frame = make_frame(make_solid_image((200, 210, 220)), label="显示器 1 (1920x1080)")
        capturer = FakeCapturer([snap_frame])
        events: list[StreamEvent] = []

        mgr = VisionManager(
            cfg,
            hub,
            on_event=events.append,
            capturer=capturer,
            clock=clock,
        )
        mgr.bind_hub_hooks()

        # Forced snapshot succeeds even when continuous monitoring is disabled
        resp = await mgr.trigger_snapshot({"force_llm": True, "inject_event": True, "prompt_hint": "看图表"})
        assert resp["ok"] is True
        assert resp["captured"] is True
        assert resp["analyzed"] is True
        assert resp["mock_mode"] is True
        assert resp["target_label"] == "显示器 1 (1920x1080)"
        assert resp["width"] == snap_frame.width
        assert resp["height"] == snap_frame.height
        assert resp["image_b64"] == snap_frame.image_b64
        assert "看图表" in resp["observation"]
        assert resp["error"] is None
        assert len(events) == 1
        assert events[0].event_type == EventType.VISION_UPDATE

        # Also verify WS hub hook invocation for vision.snapshot
        await hub.apply_stage_command("vision.snapshot", {"force_llm": True, "inject_event": False})
        assert len(capturer.capture_calls) == 2
        assert len(events) == 1  # inject_event=False kept event count unchanged

        # Capture failure returns structured ok=False response without raising
        failing_capturer = FakeCapturer(error=RuntimeError("Desktop session locked"))
        mgr_fail = VisionManager(cfg, hub, capturer=failing_capturer, clock=clock)
        err_resp = await mgr_fail.trigger_snapshot()
        assert err_resp["ok"] is False
        assert err_resp["captured"] is False
        assert err_resp["analyzed"] is False
        assert err_resp["image_b64"] is None
        assert "Desktop session locked" in str(err_resp["error"])
        assert "Desktop session locked" in str(mgr_fail.get_status()["last_error"])

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 9. WindowsScreenCapturer Enumeration, Clamping & Safe Fallbacks
# ---------------------------------------------------------------------------


class _FakeMssShot:
    def __init__(self, img: Image.Image) -> None:
        rgb_img = img.convert("RGB")
        self.size = rgb_img.size
        self.rgb = rgb_img.tobytes()


class _FakeMssContext:
    def __init__(
        self,
        monitors: list[dict[str, int]],
        *,
        grab_error: Exception | None = None,
    ) -> None:
        self.monitors = monitors
        self.grab_error = grab_error
        self.grabbed_rects: list[dict[str, int]] = []

    def __enter__(self) -> _FakeMssContext:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def grab(self, rect: dict[str, int]) -> _FakeMssShot:
        self.grabbed_rects.append(dict(rect))
        if self.grab_error is not None:
            raise self.grab_error
        w = max(1, int(rect["width"]))
        h = max(1, int(rect["height"]))
        return _FakeMssShot(Image.new("RGB", (min(w, 320), min(h, 180)), (90, 140, 210)))


class _FakeUser32:
    """In-memory Win32 user32 stub supporting EnumWindows + rect/title/visibility checks."""

    def __init__(self, windows: list[dict[str, Any]]) -> None:
        self._by_hwnd = {int(w["hwnd"]): w for w in windows}
        self._order = [int(w["hwnd"]) for w in windows]

    def EnumWindows(self, callback: Any, lparam: int) -> int:
        for hwnd in self._order:
            if not callback(hwnd, lparam):
                break
        return 1

    def IsWindowVisible(self, hwnd: int) -> int:
        return 1 if self._by_hwnd[hwnd].get("visible", True) else 0

    def GetWindowTextLengthW(self, hwnd: int) -> int:
        return len(self._by_hwnd[hwnd].get("title", ""))

    def GetWindowTextW(self, hwnd: int, buf: Any, max_count: int) -> int:
        text = self._by_hwnd[hwnd].get("title", "")[: max(0, max_count - 1)]
        buf.value = text
        return len(text)

    def GetWindowRect(self, hwnd: int, rect_ptr: Any) -> int:
        info = self._by_hwnd[hwnd]
        rect_obj = rect_ptr._obj
        rect_obj.left = int(info["left"])
        rect_obj.top = int(info["top"])
        rect_obj.right = int(info["left"]) + int(info["width"])
        rect_obj.bottom = int(info["top"]) + int(info["height"])
        return 1

    def IsIconic(self, hwnd: int) -> int:
        return 1 if self._by_hwnd[hwnd].get("minimized", False) else 0


def test_windows_screen_capturer_enumeration_matching_clamping_and_fallback() -> None:
    monitors = [
        {"left": 0, "top": 0, "width": 3840, "height": 1080},  # virtual
        {"left": 0, "top": 0, "width": 1920, "height": 1080},  # primary monitor 1
        {"left": 1920, "top": 0, "width": 1920, "height": 1080},  # secondary monitor 2
    ]
    fake_windows = [
        {"hwnd": 101, "title": "", "visible": True, "left": 0, "top": 0, "width": 800, "height": 600},
        {"hwnd": 102, "title": "Program Manager", "visible": True, "left": 0, "top": 0, "width": 1920, "height": 1080},
        {"hwnd": 103, "title": "Hidden App", "visible": False, "left": 10, "top": 10, "width": 800, "height": 600},
        {"hwnd": 104, "title": "Tiny Tooltip", "visible": True, "left": 10, "top": 10, "width": 40, "height": 30},
        {
            "hwnd": 105,
            "title": "Minimized Browser",
            "visible": True,
            "minimized": True,
            "left": 50,
            "top": 50,
            "width": 900,
            "height": 600,
        },
        {
            "hwnd": 106,
            "title": "Visual Studio Code - ai-live2d-liver",
            "visible": True,
            "minimized": False,
            "left": -100,  # overhangs left edge -> must be clamped to virtual left=0
            "top": 40,
            "width": 1200,
            "height": 800,
        },
        {
            "hwnd": 107,
            "title": "Offscreen Ghost",
            "visible": True,
            "minimized": False,
            "left": 9000,
            "top": 9000,
            "width": 500,
            "height": 400,
        },
    ]

    last_ctx: dict[str, _FakeMssContext] = {}

    def _mss_factory() -> _FakeMssContext:
        ctx = _FakeMssContext(monitors)
        last_ctx["ctx"] = ctx
        return ctx

    capturer = WindowsScreenCapturer(
        mss_factory=_mss_factory,
        win32_user32=_FakeUser32(fake_windows),
        platform_name="win32",
    )

    assert capturer.capture_backend == "mss+win32"

    # Monitor enumeration
    mon_list = capturer.list_monitors()
    assert len(mon_list) == 2
    assert mon_list[0].index == 1 and mon_list[0].is_primary is True
    assert mon_list[1].index == 2 and mon_list[1].is_primary is False
    assert mon_list[0].to_dict()["width"] == 1920

    # Window enumeration filters empty, Program Manager, invisible, tiny windows
    win_list = capturer.list_windows()
    titles = [w.title for w in win_list]
    assert titles == [
        "Minimized Browser",
        "Visual Studio Code - ai-live2d-liver",
        "Offscreen Ghost",
    ]
    assert win_list[0].is_minimized is True
    assert win_list[1].is_minimized is False
    assert win_list[1].to_dict()["hwnd"] == 106

    # Capture matched window with virtual screen rect clamping (case-insensitive)
    frame = capturer.capture(target_mode="window", window_keyword="studio code", monitor_index=1)
    assert frame.target_label == "窗口: Visual Studio Code - ai-live2d-liver"
    assert last_ctx["ctx"].grabbed_rects[-1] == {"left": 0, "top": 40, "width": 1100, "height": 800}

    # Unmatched keyword falls back cleanly to monitor 2 with clear label
    fb_frame = capturer.capture(target_mode="window", window_keyword="nonexistent-app", monitor_index=2)
    assert "显示器 2" in fb_frame.target_label
    assert "回退" in fb_frame.target_label
    assert last_ctx["ctx"].grabbed_rects[-1] == {"left": 1920, "top": 0, "width": 1920, "height": 1080}

    # Offscreen window rect falls back cleanly to monitor 1
    off_frame = capturer.capture(target_mode="window", window_keyword="offscreen ghost", monitor_index=1)
    assert "显示器 1" in off_frame.target_label
    assert "回退" in off_frame.target_label
    assert last_ctx["ctx"].grabbed_rects[-1] == {"left": 0, "top": 0, "width": 1920, "height": 1080}

    # Monitor mode clamps out-of-range monitor index
    mon_frame = capturer.capture(target_mode="monitor", monitor_index=99)
    assert "显示器 2" in mon_frame.target_label


def test_windows_screen_capturer_headless_and_non_windows_fallbacks() -> None:
    def _failing_mss() -> Any:
        raise OSError("No display available (headless CI)")

    # Headless mss failure: list_monitors -> [], list_windows (non-win32) -> [], capture -> RuntimeError
    capturer = WindowsScreenCapturer(
        mss_factory=_failing_mss,
        win32_user32=None,
        platform_name="linux",
    )
    assert capturer.capture_backend == "mss"
    assert capturer.list_monitors() == []
    assert capturer.list_windows() == []

    with pytest.raises(RuntimeError, match="Screen capture failed"):
        capturer.capture(target_mode="monitor", monitor_index=1)


def test_list_sources_and_background_loop_resilience() -> None:
    async def _run() -> None:
        hub, _, _ = make_hub()
        capturer = FakeCapturer(
            monitors=[
                MonitorInfo(
                    index=1,
                    label="显示器 1 (1920x1080) [主屏]",
                    width=1920,
                    height=1080,
                    left=0,
                    top=0,
                    is_primary=True,
                )
            ],
            windows=[
                WindowInfo(
                    hwnd=42,
                    title="Demo Slides",
                    width=1280,
                    height=720,
                    left=100,
                    top=80,
                    is_minimized=False,
                )
            ],
            error=RuntimeError("Transient grab error"),
        )
        cfg = make_config(vision_overrides={"poll_interval_sec": 0.2, "preview_fps": 5.0})
        mgr = VisionManager(cfg, hub, capturer=capturer)
        await mgr.initialize()

        try:
            sources = await mgr.list_sources()
            assert sources["ok"] is True
            assert len(sources["monitors"]) == 1
            assert len(sources["windows"]) == 1
            assert sources["capture_backend"] == "mss+win32"

            # Enable loop even while capturer throws -> loop records error and stays alive without crashing
            await mgr.configure({"enabled": True, "mode": "projection"})
            await asyncio.sleep(0.08)
            assert mgr._loop_task is not None
            assert not mgr._loop_task.done()
            assert "Transient grab error" in str(mgr.get_status()["last_error"])
        finally:
            await mgr.close()
            assert mgr._loop_task is None

    asyncio.run(_run())
