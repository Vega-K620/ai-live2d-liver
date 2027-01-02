from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from app.brain.events import EventType, StreamEvent
from app.brain.llm_client import LlmBudgetExceededError, MultiSlotLlmClient
from app.config import AppConfig
from app.safety.budget import BudgetExceededError, HourlyBudgetLimiter
from app.stage.state import (
    VALID_VISION_MODES,
    VALID_VISION_TARGET_MODES,
    default_vision_state,
    now_ms,
)
from app.vision.capture import (
    CapturedFrame,
    MonitorInfo,
    WindowInfo,
    WindowsScreenCapturer,
    compute_frame_diff,
)

if TYPE_CHECKING:
    from app.api.ws_hub import ConnectionHub

logger = logging.getLogger(__name__)

VisionEventCallback = Callable[[StreamEvent], Awaitable[Any] | Any]

_VISION_SYSTEM_PROMPT = (
    "你是 AI 虚拟主播「小星」的屏幕视觉观察助手。"
    "请用简洁自然的中文（1~2 句话，不超过 90 字）客观概括当前屏幕或窗口的核心内容与主要变化，"
    "便于主播顺势解说或互动；不要编造画面中看不清的细节。"
)


def _clamp_float(value: Any, *, default: float, low: float, high: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        num = default
    return max(low, min(high, num))


def _clamp_int(value: Any, *, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        num = default
    return max(low, min(high, num))


def _describe_brightness_tone(grayscale_thumb: bytes) -> str:
    if not grayscale_thumb:
        return "中性色调画面"
    avg = sum(grayscale_thumb) / float(len(grayscale_thumb))
    if avg < 60.0:
        return "深色暗调界面（如代码编辑器/终端/夜间模式）"
    if avg < 130.0:
        return "中暗色调画面（如暗色网页/演示或游戏场景）"
    if avg < 195.0:
        return "均衡自然色调画面（如图文网页/文档界面）"
    return "明亮浅色界面（如白底文档/PPT/浅色网页）"


class VisionManager:
    """Frame-diff throttled screen/window perception engine with dual stage mode coordination."""

    def __init__(
        self,
        config: AppConfig,
        hub: ConnectionHub,
        *,
        llm_client: MultiSlotLlmClient | None = None,
        budget_limiter: HourlyBudgetLimiter | None = None,
        on_event: VisionEventCallback | None = None,
        capturer: WindowsScreenCapturer | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self.hub = hub
        self.llm_client: MultiSlotLlmClient | None = llm_client
        self.budget_limiter: HourlyBudgetLimiter | None = (
            budget_limiter
            if budget_limiter is not None
            else (
                getattr(llm_client, "budget_limiter", None)
                if llm_client is not None
                else None
            )
        )
        self._on_event: VisionEventCallback | None = on_event
        self.capturer: WindowsScreenCapturer = (
            capturer if capturer is not None else WindowsScreenCapturer()
        )
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic

        vcfg = config.vision if isinstance(config.vision, dict) else {}
        defaults = default_vision_state()

        self.enabled: bool = bool(vcfg.get("enabled", defaults["enabled"]))

        raw_mode = str(
            vcfg.get("stage_display_mode", vcfg.get("mode", defaults["mode"])) or defaults["mode"]
        ).strip().lower()
        self.mode: str = raw_mode if raw_mode in VALID_VISION_MODES else defaults["mode"]

        raw_target_mode = str(
            vcfg.get("target_mode", defaults["target_mode"]) or defaults["target_mode"]
        ).strip().lower()
        self.target_mode: str = (
            raw_target_mode
            if raw_target_mode in VALID_VISION_TARGET_MODES
            else defaults["target_mode"]
        )

        self.target_window_keyword: str = str(
            vcfg.get("target_window_keyword", defaults["target_window_keyword"]) or ""
        ).strip()[:200]
        self.target_monitor_index: int = _clamp_int(
            vcfg.get("target_monitor_index", defaults["target_monitor_index"]),
            default=1,
            low=1,
            high=16,
        )
        self.poll_interval_sec: float = round(
            _clamp_float(
                vcfg.get("poll_interval_sec", defaults["poll_interval_sec"]),
                default=2.0,
                low=0.2,
                high=60.0,
            ),
            3,
        )
        self.diff_threshold: float = round(
            _clamp_float(
                vcfg.get("diff_threshold", defaults["diff_threshold"]),
                default=0.08,
                low=0.001,
                high=1.0,
            ),
            4,
        )
        self.min_llm_interval_sec: float = round(
            _clamp_float(
                vcfg.get("min_llm_interval_sec", defaults["min_llm_interval_sec"]),
                default=15.0,
                low=1.0,
                high=300.0,
            ),
            2,
        )
        self.preview_fps: float = round(
            _clamp_float(
                vcfg.get("preview_fps", defaults["preview_fps"]),
                default=2.0,
                low=0.2,
                high=15.0,
            ),
            2,
        )
        self.max_width: int = _clamp_int(vcfg.get("max_width", 960), default=960, low=160, high=1920)
        self.jpeg_quality: int = _clamp_int(
            vcfg.get("jpeg_quality", 68), default=68, low=20, high=95
        )

        # Live runtime state
        self._visible: bool = False
        self._target_label: str = ""
        self._last_diff: float = 0.0
        self._last_observation: str = ""
        self._last_observation_at: int | None = None
        self._last_frame_at: int | None = None
        self._last_error: str | None = None
        self._frame_width: int = 0
        self._frame_height: int = 0

        # Throttling & diff memory
        self._prev_thumb: bytes | None = None
        self._last_llm_at: float | None = None
        self._last_preview_push_at: float | None = None

        # Saved stage coordination states for clean restore
        self._saved_camera_preset: str | None = None
        self._saved_transparent: bool | None = None

        # Async lifecycle controls
        self._config_lock = asyncio.Lock()
        self._frame_lock = asyncio.Lock()
        self._loop_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def is_llm_configured(self) -> bool:
        if self.llm_client is None:
            return False
        checker = getattr(self.llm_client, "is_slot_configured", None)
        if callable(checker):
            try:
                return bool(checker("vision"))
            except Exception:
                return False
        return False

    @property
    def mock_mode(self) -> bool:
        return not self.is_llm_configured

    def get_status(self) -> dict[str, Any]:
        """Return a VisionStatus dict strictly aligned with default_vision_state()."""
        visible = False if self.mode == "transparent" else bool(self._visible and self.enabled)
        return {
            "enabled": bool(self.enabled),
            "visible": visible,
            "mode": self.mode,
            "target_mode": self.target_mode,
            "target_window_keyword": self.target_window_keyword,
            "target_monitor_index": int(self.target_monitor_index),
            "target_label": self._target_label,
            "poll_interval_sec": round(float(self.poll_interval_sec), 3),
            "diff_threshold": round(float(self.diff_threshold), 4),
            "min_llm_interval_sec": round(float(self.min_llm_interval_sec), 2),
            "preview_fps": round(float(self.preview_fps), 2),
            "last_diff": round(float(self._last_diff), 4),
            "last_observation": self._last_observation,
            "last_observation_at": self._last_observation_at,
            "last_frame_at": self._last_frame_at,
            "last_error": self._last_error,
            "frame_width": int(self._frame_width),
            "frame_height": int(self._frame_height),
            "mock_mode": self.mock_mode,
        }

    def _sync_hub_state(self) -> dict[str, Any]:
        status = self.get_status()
        self.hub.state.set_vision(**status)
        self.hub.set_vision_status(status)
        return status

    def bind_hub_hooks(self) -> None:
        self.hub.set_vision_hooks(
            status_provider=self.get_status,
            on_configure=self.configure,
            on_snapshot=self.trigger_snapshot,
        )
        self._sync_hub_state()

    async def initialize(self) -> None:
        self.bind_hub_hooks()
        if self.enabled:
            await self.configure({"enabled": True, "mode": self.mode})
        else:
            self._sync_hub_state()

    async def close(self) -> None:
        await self._stop_loop()

    def _enumerate_sources_sync(self) -> tuple[list[MonitorInfo], list[WindowInfo]]:
        monitors = self.capturer.list_monitors()
        windows = self.capturer.list_windows()
        return monitors, windows

    async def list_sources(self) -> dict[str, Any]:
        """Enumerate monitors and visible windows off the event loop."""
        try:
            monitors, windows = await asyncio.to_thread(self._enumerate_sources_sync)
            return {
                "ok": True,
                "monitors": [m.to_dict() for m in monitors],
                "windows": [w.to_dict() for w in windows],
                "active_target_mode": self.target_mode,
                "active_target_label": self._target_label,
                "capture_backend": self.capturer.capture_backend,
                "error": None,
            }
        except Exception as exc:
            err = f"枚举屏幕与窗口源失败: {exc}"
            logger.warning("%s", err)
            return {
                "ok": False,
                "monitors": [],
                "windows": [],
                "active_target_mode": self.target_mode,
                "active_target_label": self._target_label,
                "capture_backend": getattr(self.capturer, "capture_backend", "fallback"),
                "error": err,
            }

    def _current_loop_interval_sec(self) -> float:
        poll_sec = max(0.2, float(self.poll_interval_sec))
        if self.mode == "projection":
            preview_sec = 1.0 / max(0.2, float(self.preview_fps))
            return max(0.05, min(poll_sec, preview_sec))
        return poll_sec

    def _ensure_loop_running(self) -> None:
        if self._loop_task is not None and not self._loop_task.done():
            return
        self._stop_event.clear()
        self._loop_task = asyncio.create_task(self._capture_loop(), name="vision_capture_loop")

    async def _stop_loop(self) -> None:
        self._stop_event.set()
        task = self._loop_task
        self._loop_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _capture_loop(self) -> None:
        while self.enabled and not self._stop_event.is_set():
            try:
                frame = await asyncio.to_thread(
                    self.capturer.capture,
                    target_mode=self.target_mode,
                    monitor_index=self.target_monitor_index,
                    window_keyword=self.target_window_keyword,
                    max_width=self.max_width,
                    jpeg_quality=self.jpeg_quality,
                )
                if not self.enabled or self._stop_event.is_set():
                    break
                await self.process_single_frame(
                    frame,
                    force_llm=False,
                    inject_event=True,
                    allow_preview_push=True,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"后台看屏采集异常: {exc}"[:300]
                logger.warning("Vision background loop error: %s", exc)
                try:
                    self._sync_hub_state()
                    await self.hub.broadcast_telemetry()
                except Exception:
                    pass

            if not self.enabled or self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._current_loop_interval_sec(),
                )
            except asyncio.TimeoutError:
                continue

    async def _restore_camera_if_needed(self) -> None:
        if self._saved_camera_preset is not None:
            restore_preset = self._saved_camera_preset
            self._saved_camera_preset = None
            await self.hub.apply_stage_command(
                "live2d.camera",
                {"preset": restore_preset, "duration_ms": 500},
            )

    async def _restore_transparent_if_needed(self) -> None:
        if self._saved_transparent is not None:
            restore_transparent = self._saved_transparent
            self._saved_transparent = None
            if bool(self.hub.state.transparent) != restore_transparent:
                await self.hub.apply_stage_command(
                    "stage.transparent",
                    {"transparent": restore_transparent},
                )

    async def configure(
        self,
        payload: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Update vision settings, coordinate dual stage display modes, and broadcast state."""
        merged: dict[str, Any] = {}
        if isinstance(payload, dict):
            merged.update(payload)
        merged.update(kwargs)

        async with self._config_lock:
            prev_mode = self.mode
            prev_target_key = (
                self.target_mode,
                self.target_window_keyword,
                self.target_monitor_index,
            )

            raw_mode = merged.get("mode")
            if raw_mode is None:
                raw_mode = merged.get("display_mode")
            if raw_mode is None:
                raw_mode = merged.get("stage_display_mode")
            if raw_mode is not None:
                norm_mode = str(raw_mode).strip().lower()
                if norm_mode not in VALID_VISION_MODES:
                    raise ValueError(
                        f"Invalid vision mode '{raw_mode}'. Expected one of {VALID_VISION_MODES}."
                    )
                self.mode = norm_mode

            if "target_mode" in merged and merged["target_mode"] is not None:
                norm_target = str(merged["target_mode"]).strip().lower()
                if norm_target not in VALID_VISION_TARGET_MODES:
                    raise ValueError(
                        f"Invalid vision target_mode '{merged['target_mode']}'. "
                        f"Expected one of {VALID_VISION_TARGET_MODES}."
                    )
                self.target_mode = norm_target

            if "target_window_keyword" in merged and merged["target_window_keyword"] is not None:
                self.target_window_keyword = str(merged["target_window_keyword"]).strip()[:200]

            if "target_monitor_index" in merged and merged["target_monitor_index"] is not None:
                self.target_monitor_index = _clamp_int(
                    merged["target_monitor_index"], default=self.target_monitor_index, low=1, high=16
                )

            if "poll_interval_sec" in merged and merged["poll_interval_sec"] is not None:
                self.poll_interval_sec = round(
                    _clamp_float(
                        merged["poll_interval_sec"],
                        default=self.poll_interval_sec,
                        low=0.2,
                        high=60.0,
                    ),
                    3,
                )

            if "diff_threshold" in merged and merged["diff_threshold"] is not None:
                self.diff_threshold = round(
                    _clamp_float(
                        merged["diff_threshold"],
                        default=self.diff_threshold,
                        low=0.001,
                        high=1.0,
                    ),
                    4,
                )

            if "min_llm_interval_sec" in merged and merged["min_llm_interval_sec"] is not None:
                self.min_llm_interval_sec = round(
                    _clamp_float(
                        merged["min_llm_interval_sec"],
                        default=self.min_llm_interval_sec,
                        low=1.0,
                        high=300.0,
                    ),
                    2,
                )

            if "preview_fps" in merged and merged["preview_fps"] is not None:
                self.preview_fps = round(
                    _clamp_float(
                        merged["preview_fps"],
                        default=self.preview_fps,
                        low=0.2,
                        high=15.0,
                    ),
                    2,
                )

            if "enabled" in merged and merged["enabled"] is not None:
                self.enabled = bool(merged["enabled"])

            new_target_key = (
                self.target_mode,
                self.target_window_keyword,
                self.target_monitor_index,
            )
            if new_target_key != prev_target_key:
                self._prev_thumb = None
                self._last_preview_push_at = None

            self._last_error = None

            if self.enabled and self.mode == "projection":
                current_preset = str(self.hub.state.camera.get("preset", "bust"))
                if self._saved_camera_preset is None and current_preset not in (
                    "corner_right",
                    "corner_left",
                ):
                    self._saved_camera_preset = current_preset
                    await self.hub.apply_stage_command(
                        "live2d.camera",
                        {"preset": "corner_right", "duration_ms": 500},
                    )

                if self._saved_transparent is not None or prev_mode == "transparent":
                    self._saved_transparent = None
                    if self.hub.state.transparent:
                        await self.hub.apply_stage_command(
                            "stage.transparent",
                            {"transparent": False},
                        )

                self._visible = True
                self._ensure_loop_running()
                message = "已开启投影大屏看屏模式"

            elif self.enabled and self.mode == "transparent":
                self._visible = False
                await self.hub.broadcast_vision_frame(
                    {
                        "visible": False,
                        "mode": "transparent",
                        "image_b64": "",
                        "width": 0,
                        "height": 0,
                        "target_label": self._target_label,
                        "last_diff": self._last_diff,
                        "last_observation": self._last_observation,
                    }
                )

                if self._saved_transparent is None:
                    self._saved_transparent = bool(self.hub.state.transparent)
                if not self.hub.state.transparent:
                    await self.hub.apply_stage_command(
                        "stage.transparent",
                        {"transparent": True},
                    )

                await self._restore_camera_if_needed()
                self._ensure_loop_running()
                message = "已切换至纯透明叠加看屏模式（后台视觉解读保持运行）"

            else:
                await self._stop_loop()
                self._visible = False
                await self.hub.broadcast_vision_frame(
                    {
                        "visible": False,
                        "mode": self.mode,
                        "image_b64": "",
                        "width": 0,
                        "height": 0,
                        "target_label": self._target_label,
                        "last_diff": self._last_diff,
                        "last_observation": self._last_observation,
                    }
                )
                await self._restore_camera_if_needed()
                await self._restore_transparent_if_needed()
                message = "已关闭屏幕视觉感知"

            status = self._sync_hub_state()
            await self.hub.broadcast_stage("stage.vision", status)
            await self.hub.broadcast_snapshot_to_all()
            await self.hub.broadcast_telemetry()
            await self.hub.broadcast_log("vision", message, meta={"mode": self.mode, "enabled": self.enabled})
            return {
                "ok": True,
                "message": message,
                "status": status,
            }

    def _build_vision_messages(
        self,
        frame: CapturedFrame,
        *,
        diff: float,
        prompt_hint: str = "",
    ) -> list[dict[str, Any]]:
        hint = str(prompt_hint or "").strip()
        user_text = (
            f"当前采集目标：{frame.target_label or '屏幕画面'}，"
            f"分辨率：{frame.width}x{frame.height}，帧差变化率：{diff:.3f}。"
            "请简明描述画面里的主要信息与变化。"
        )
        if hint:
            user_text += f"\n额外关注提示：{hint}"
        data_uri = f"data:{frame.mime_type};base64,{frame.image_b64}"
        return [
            {"role": "system", "content": _VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            },
        ]

    def _build_mock_observation(
        self,
        frame: CapturedFrame,
        *,
        diff: float,
        prompt_hint: str = "",
    ) -> str:
        tone = _describe_brightness_tone(frame.grayscale_thumb)
        label = frame.target_label or "屏幕画面"
        pct = round(max(0.0, min(1.0, diff)) * 100.0, 1)
        base = (
            f"[本地模拟视觉] 观测源「{label}」({frame.width}x{frame.height}) "
            f"画面变化约 {pct:.1f}%，当前呈{tone}。"
        )
        hint = str(prompt_hint or "").strip()
        if hint:
            base += f"（关注重点：{hint[:60]}）"
        return base

    def _check_budget_available(self) -> bool:
        if self.budget_limiter is not None and not self.budget_limiter.can_consume("vision"):
            return False
        if self.is_llm_configured and self.llm_client is not None:
            client_limiter = getattr(self.llm_client, "budget_limiter", None)
            if (
                client_limiter is not None
                and client_limiter is not self.budget_limiter
                and not client_limiter.can_consume("vision")
            ):
                return False
        return True

    async def process_single_frame(
        self,
        frame: CapturedFrame,
        *,
        now: float | None = None,
        force_llm: bool = False,
        inject_event: bool = True,
        allow_preview_push: bool = True,
        prompt_hint: str = "",
    ) -> dict[str, Any]:
        """Process one captured frame: compute diff, push preview if due, and trigger throttled analysis."""
        async with self._frame_lock:
            current_time = float(now) if now is not None else float(self._clock())
            diff = compute_frame_diff(self._prev_thumb, frame.grayscale_thumb)

            self._prev_thumb = frame.grayscale_thumb
            self._last_diff = round(diff, 4)
            self._target_label = frame.target_label
            self._frame_width = int(frame.width)
            self._frame_height = int(frame.height)
            self._last_frame_at = int(frame.captured_at_ms)

            preview_pushed = False
            if allow_preview_push and self.enabled and self.mode == "projection":
                min_preview_interval = 1.0 / max(0.2, float(self.preview_fps))
                due_for_preview = (
                    force_llm
                    or self._last_preview_push_at is None
                    or (current_time - self._last_preview_push_at) >= min_preview_interval
                )
                if due_for_preview:
                    self._last_preview_push_at = current_time
                    await self.hub.broadcast_vision_frame(
                        {
                            "visible": True,
                            "mode": "projection",
                            "image_b64": frame.image_b64,
                            "mime_type": frame.mime_type,
                            "width": frame.width,
                            "height": frame.height,
                            "target_label": frame.target_label,
                            "last_diff": self._last_diff,
                            "last_observation": self._last_observation,
                            "frame_at": frame.captured_at_ms,
                        }
                    )
                    preview_pushed = True

            cooldown_ok = (
                self._last_llm_at is None
                or (current_time - self._last_llm_at) >= self.min_llm_interval_sec
            )
            should_analyze = bool(force_llm) or (diff >= self.diff_threshold and cooldown_ok)

            analyzed = False
            budget_exhausted = False
            event_emitted = False
            observation = ""
            error: str | None = None
            used_mock = self.mock_mode

            if should_analyze:
                if not self._check_budget_available():
                    budget_exhausted = True
                    error = "视觉感知小时预算已耗尽，本轮跳过多模态解读。"
                    self._last_error = error
                    logger.warning("Vision hourly budget exhausted; degrading gracefully.")
                    await self.hub.broadcast_log("vision", error, level="warning")
                elif self.is_llm_configured and self.llm_client is not None:
                    messages = self._build_vision_messages(
                        frame,
                        diff=diff,
                        prompt_hint=prompt_hint,
                    )
                    try:
                        response = await self.llm_client.complete_with_tools(
                            "vision",
                            messages,
                            tools=[],
                        )
                        client_limiter = getattr(self.llm_client, "budget_limiter", None)
                        if (
                            self.budget_limiter is not None
                            and self.budget_limiter is not client_limiter
                        ):
                            tokens_est = max(
                                1,
                                int(getattr(response, "tokens_est", 256) or 256),
                            )
                            await self.budget_limiter.consume("vision", tokens_est=tokens_est)

                        raw_text = (
                            response.content
                            if hasattr(response, "content")
                            else str(response or "")
                        )
                        observation = str(raw_text or "").strip()
                        if not observation:
                            observation = (
                                f"观测源「{frame.target_label or '屏幕'}」画面发生更新"
                                f"（变化幅度 {diff * 100.0:.1f}%）。"
                            )
                        used_mock = False
                        analyzed = True
                    except (LlmBudgetExceededError, BudgetExceededError):
                        budget_exhausted = True
                        error = "视觉感知小时预算已耗尽，本轮跳过多模态解读。"
                        self._last_error = error
                        logger.warning("Vision hourly budget exceeded during LLM call.")
                        await self.hub.broadcast_log("vision", error, level="warning")
                    except Exception as exc:
                        error = f"多模态视觉解读失败: {exc}"[:300]
                        self._last_error = error
                        logger.warning("Vision LLM analysis failed: %s", exc)
                        await self.hub.broadcast_log("vision", error, level="error")
                else:
                    if self.budget_limiter is not None:
                        try:
                            await self.budget_limiter.consume("vision", tokens_est=128)
                        except BudgetExceededError:
                            budget_exhausted = True
                            error = "视觉感知小时预算已耗尽，本轮跳过本地模拟解读。"
                            self._last_error = error
                            logger.warning("Vision hourly budget exhausted in mock mode.")
                            await self.hub.broadcast_log("vision", error, level="warning")
                    if not budget_exhausted:
                        observation = self._build_mock_observation(
                            frame,
                            diff=diff,
                            prompt_hint=prompt_hint,
                        )
                        used_mock = True
                        analyzed = True

                if analyzed:
                    self._last_llm_at = current_time
                    self._last_observation = observation[:1000]
                    self._last_observation_at = now_ms()
                    self._last_error = None

            status = self._sync_hub_state()

            if analyzed:
                await self.hub.broadcast_stage("stage.vision", status)
                await self.hub.broadcast_control("stage.snapshot", self.hub.state.to_snapshot())
                await self.hub.broadcast_telemetry()
                await self.hub.broadcast_log(
                    "vision",
                    f"画面解读完成 (diff={self._last_diff:.3f}): {self._last_observation[:100]}",
                    meta={"mock_mode": used_mock, "target_label": frame.target_label},
                )
                if inject_event and self._on_event is not None:
                    event = StreamEvent(
                        event_type=EventType.VISION_UPDATE,
                        user_id="vision",
                        username="视觉感知",
                        content=self._last_observation,
                        platform="vision",
                        raw={
                            "target_mode": self.target_mode,
                            "target_label": frame.target_label,
                            "diff": self._last_diff,
                            "width": frame.width,
                            "height": frame.height,
                            "mode": self.mode,
                            "mock_mode": used_mock,
                            "captured_at_ms": frame.captured_at_ms,
                        },
                    )
                    res = self._on_event(event)
                    if inspect.isawaitable(res):
                        await res
                    event_emitted = True
            elif budget_exhausted or error is not None:
                await self.hub.broadcast_telemetry()

            return {
                "ok": error is None,
                "captured": True,
                "analyzed": analyzed,
                "budget_exhausted": budget_exhausted,
                "event_emitted": event_emitted,
                "preview_pushed": preview_pushed,
                "mock_mode": used_mock,
                "diff": self._last_diff,
                "observation": observation,
                "target_label": frame.target_label,
                "width": frame.width,
                "height": frame.height,
                "error": error,
                "status": status,
            }

    async def trigger_snapshot(
        self,
        payload: dict[str, Any] | None = None,
        *,
        force_llm: bool = True,
        inject_event: bool = True,
        prompt_hint: str = "",
    ) -> dict[str, Any]:
        """Capture one frame on demand and run vision processing (VisionSnapshotResponse)."""
        eff_force_llm = bool(force_llm)
        eff_inject_event = bool(inject_event)
        eff_prompt_hint = str(prompt_hint or "").strip()

        if isinstance(payload, dict):
            if "force_llm" in payload and payload["force_llm"] is not None:
                eff_force_llm = bool(payload["force_llm"])
            if "inject_event" in payload and payload["inject_event"] is not None:
                eff_inject_event = bool(payload["inject_event"])
            if payload.get("prompt_hint") is not None:
                eff_prompt_hint = str(payload.get("prompt_hint") or "").strip()

        try:
            frame = await asyncio.to_thread(
                self.capturer.capture,
                target_mode=self.target_mode,
                monitor_index=self.target_monitor_index,
                window_keyword=self.target_window_keyword,
                max_width=self.max_width,
                jpeg_quality=self.jpeg_quality,
            )
        except Exception as exc:
            err_msg = f"屏幕采集失败: {exc}"[:300]
            self._last_error = err_msg
            status = self._sync_hub_state()
            await self.hub.broadcast_telemetry()
            await self.hub.broadcast_log("vision", err_msg, level="error")
            return {
                "ok": False,
                "captured": False,
                "analyzed": False,
                "mock_mode": self.mock_mode,
                "diff": self._last_diff,
                "observation": "",
                "target_label": self._target_label,
                "width": 0,
                "height": 0,
                "image_b64": None,
                "message": "屏幕截图失败",
                "error": err_msg,
                "status": status,
            }

        result = await self.process_single_frame(
            frame,
            force_llm=eff_force_llm,
            inject_event=eff_inject_event,
            allow_preview_push=True,
            prompt_hint=eff_prompt_hint,
        )

        ok = bool(result.get("ok", True))
        analyzed = bool(result.get("analyzed", False))
        if result.get("budget_exhausted"):
            message = "已采集画面，但视觉小时预算已耗尽，跳过多模态解读"
        elif analyzed:
            message = "已完成即时看屏与画面解读"
        elif not ok:
            message = "已采集画面，但视觉解读失败"
        else:
            message = "已采集画面（当前未触发多模态解读）"

        return {
            "ok": ok,
            "captured": True,
            "analyzed": analyzed,
            "mock_mode": bool(result.get("mock_mode", self.mock_mode)),
            "diff": float(result.get("diff", self._last_diff)),
            "observation": str(result.get("observation", "")),
            "target_label": frame.target_label,
            "width": frame.width,
            "height": frame.height,
            "image_b64": frame.image_b64,
            "message": message,
            "error": result.get("error"),
            "status": result["status"],
        }
