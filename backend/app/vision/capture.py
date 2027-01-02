from __future__ import annotations

import base64
import ctypes
import io
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PIL import Image

from app.stage.state import now_ms

try:
    import mss as _mss_module
except Exception:  # pragma: no cover - optional in minimal environments
    _mss_module = None

logger = logging.getLogger(__name__)

_IGNORED_WINDOW_TITLES: frozenset[str] = frozenset(
    {
        "program manager",
        "windows input experience",
        "default ime",
        "msctfime ui",
    }
)
_MIN_WINDOW_WIDTH = 80
_MIN_WINDOW_HEIGHT = 60
_MIN_CLAMPED_CAPTURE_SIZE = 32
_DIFF_PIXEL_CHANGE_THRESHOLD = 20

_RESAMPLE_LANCZOS = (
    Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else getattr(Image, "LANCZOS", 1)
)
_RESAMPLE_BILINEAR = (
    Image.Resampling.BILINEAR if hasattr(Image, "Resampling") else getattr(Image, "BILINEAR", 2)
)


@dataclass(slots=True)
class MonitorInfo:
    """Physical display monitor descriptor matching VisionMonitorSource."""

    index: int
    label: str
    width: int
    height: int
    left: int
    top: int
    is_primary: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": int(self.index),
            "label": str(self.label),
            "width": int(self.width),
            "height": int(self.height),
            "left": int(self.left),
            "top": int(self.top),
            "is_primary": bool(self.is_primary),
        }


@dataclass(slots=True)
class WindowInfo:
    """Visible top-level window descriptor matching VisionWindowSource."""

    hwnd: int
    title: str
    width: int
    height: int
    left: int
    top: int
    is_minimized: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": int(self.hwnd),
            "title": str(self.title),
            "width": int(self.width),
            "height": int(self.height),
            "left": int(self.left),
            "top": int(self.top),
            "is_minimized": bool(self.is_minimized),
        }


@dataclass(slots=True)
class CapturedFrame:
    """Encoded JPEG screenshot plus lightweight grayscale thumbnail for diff checks."""

    image_bytes: bytes
    image_b64: str
    width: int
    height: int
    grayscale_thumb: bytes
    target_label: str
    captured_at_ms: int
    mime_type: str = "image/jpeg"


def compute_frame_diff(prev_thumb: bytes | None, curr_thumb: bytes) -> float:
    """Compute normalized frame difference in [0.0, 1.0] from two grayscale thumbnails.

    - Returns 1.0 when prev_thumb is None or dimensions mismatch.
    - Returns 0.0 for identical thumbnails.
    - Blends mean normalized absolute delta with significantly changed pixel fraction so
      minor jitter stays < 0.02 while real UI/scene switches clearly exceed 0.08.
    """
    if prev_thumb is None:
        return 1.0
    if not curr_thumb:
        return 0.0 if not prev_thumb else 1.0
    if prev_thumb == curr_thumb:
        return 0.0
    total_pixels = len(curr_thumb)
    if len(prev_thumb) != total_pixels:
        return 1.0

    abs_sum = 0
    changed_count = 0
    threshold = _DIFF_PIXEL_CHANGE_THRESHOLD
    for a, b in zip(prev_thumb, curr_thumb):
        delta = a - b if a >= b else b - a
        abs_sum += delta
        if delta >= threshold:
            changed_count += 1

    mean_abs = abs_sum / (255.0 * total_pixels)
    changed_frac = changed_count / float(total_pixels)
    score = 0.6 * mean_abs + 0.4 * changed_frac
    return max(0.0, min(1.0, float(score)))


def encode_pil_image(
    img: Image.Image,
    *,
    target_label: str,
    max_width: int = 960,
    jpeg_quality: int = 68,
    thumb_size: tuple[int, int] = (64, 36),
    captured_at_ms: int | None = None,
) -> CapturedFrame:
    """Resize if needed, JPEG-encode to bytes/base64, and extract a grayscale diff thumbnail."""
    rgb = img.convert("RGB") if img.mode != "RGB" else img
    clamped_max_width = max(64, int(max_width))
    clamped_quality = max(20, min(95, int(jpeg_quality)))

    if rgb.width > clamped_max_width and rgb.width > 0:
        scale = clamped_max_width / float(rgb.width)
        new_height = max(1, int(round(rgb.height * scale)))
        rgb = rgb.resize((clamped_max_width, new_height), resample=_RESAMPLE_LANCZOS)

    buffer = io.BytesIO()
    rgb.save(buffer, format="JPEG", quality=clamped_quality, optimize=True)
    image_bytes = buffer.getvalue()
    image_b64 = base64.b64encode(image_bytes).decode("ascii")

    thumb_w = max(4, int(thumb_size[0]))
    thumb_h = max(4, int(thumb_size[1]))
    grayscale_thumb = (
        rgb.convert("L")
        .resize((thumb_w, thumb_h), resample=_RESAMPLE_BILINEAR)
        .tobytes()
    )

    ts = int(captured_at_ms) if captured_at_ms is not None else now_ms()
    clean_label = str(target_label or "").strip()[:200]
    return CapturedFrame(
        image_bytes=image_bytes,
        image_b64=image_b64,
        width=int(rgb.width),
        height=int(rgb.height),
        grayscale_thumb=grayscale_thumb,
        target_label=clean_label,
        captured_at_ms=ts,
        mime_type="image/jpeg",
    )


def _screenshot_to_pil(raw_shot: Any) -> Image.Image:
    """Convert an mss ScreenShot (or PIL.Image in tests) to a PIL RGB Image."""
    if isinstance(raw_shot, Image.Image):
        return raw_shot.convert("RGB") if raw_shot.mode != "RGB" else raw_shot
    size = getattr(raw_shot, "size", None)
    if size is None:
        width = getattr(raw_shot, "width", 0)
        height = getattr(raw_shot, "height", 0)
        size = (int(width), int(height))
    rgb_bytes = getattr(raw_shot, "rgb", None)
    if isinstance(rgb_bytes, (bytes, bytearray)) and rgb_bytes:
        return Image.frombytes("RGB", size, bytes(rgb_bytes))
    bgra_bytes = getattr(raw_shot, "bgra", None)
    if isinstance(bgra_bytes, (bytes, bytearray)) and bgra_bytes:
        return Image.frombytes("RGB", size, bytes(bgra_bytes), "raw", "BGRX")
    raise RuntimeError(f"Unsupported screenshot object returned by capture backend: {type(raw_shot).__name__}")


class _FallbackRect(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _get_rect_type() -> type[ctypes.Structure]:
    try:
        from ctypes import wintypes

        return wintypes.RECT
    except Exception:  # pragma: no cover - non-Windows fallback
        return _FallbackRect


_WIN32_ENUM_PROC_CACHE: Any | None = None


def _get_win32_enum_proc() -> Any:
    global _WIN32_ENUM_PROC_CACHE
    if _WIN32_ENUM_PROC_CACHE is None:
        from ctypes import wintypes

        _WIN32_ENUM_PROC_CACHE = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    return _WIN32_ENUM_PROC_CACHE


def _create_win32_user32() -> Any | None:
    """Create a private Win32 user32 WinDLL binding with 64-bit safe prototypes."""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_proc = _get_win32_enum_proc()
        user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        return user32
    except Exception:
        return None


class WindowsScreenCapturer:
    """Cross-safe Windows screen and window capturer built on mss + Win32 user32."""

    def __init__(
        self,
        *,
        mss_factory: Callable[[], Any] | None = None,
        win32_user32: Any | None = None,
        platform_name: str | None = None,
    ) -> None:
        self._mss_factory = mss_factory
        self._injected_user32 = win32_user32
        self._platform = platform_name if platform_name is not None else sys.platform
        self._cached_user32: Any | None = None
        self._user32_checked: bool = False

    def _has_mss(self) -> bool:
        return self._mss_factory is not None or _mss_module is not None

    def _get_user32(self) -> Any | None:
        if self._injected_user32 is not None:
            return self._injected_user32
        if self._platform != "win32":
            return None
        if not self._user32_checked:
            self._user32_checked = True
            self._cached_user32 = _create_win32_user32()
        return self._cached_user32

    def _open_mss(self) -> Any:
        if self._mss_factory is not None:
            return self._mss_factory()
        if _mss_module is None:
            raise RuntimeError("mss library is not installed; screen capture is unavailable.")
        return _mss_module.mss()

    @property
    def capture_backend(self) -> str:
        has_mss = self._has_mss()
        has_win32 = self._get_user32() is not None
        if has_mss and has_win32:
            return "mss+win32"
        if has_mss:
            return "mss"
        return "fallback"

    def list_monitors(self) -> list[MonitorInfo]:
        """Safely enumerate physical monitors (1-indexed); returns [] if unavailable."""
        if not self._has_mss():
            return []
        try:
            with self._open_mss() as sct:
                raw_monitors = list(getattr(sct, "monitors", []) or [])
        except Exception as exc:
            logger.debug("Failed to enumerate monitors via mss: %s", exc)
            return []

        if not raw_monitors:
            return []

        physical = raw_monitors[1:] if len(raw_monitors) > 1 else [raw_monitors[0]]
        valid_entries: list[tuple[int, int, int, int, int]] = []
        for idx, mon in enumerate(physical, start=1):
            if not isinstance(mon, dict):
                continue
            width = int(mon.get("width", 0) or 0)
            height = int(mon.get("height", 0) or 0)
            left = int(mon.get("left", 0) or 0)
            top = int(mon.get("top", 0) or 0)
            if width <= 0 or height <= 0:
                continue
            valid_entries.append((idx, left, top, width, height))

        if not valid_entries:
            return []

        has_origin_primary = any(left == 0 and top == 0 for _, left, top, _, _ in valid_entries)
        monitors: list[MonitorInfo] = []
        for idx, left, top, width, height in valid_entries:
            is_primary = (left == 0 and top == 0) if has_origin_primary else (idx == 1)
            suffix = " [主屏]" if is_primary else ""
            label = f"显示器 {idx} ({width}x{height}){suffix}"
            monitors.append(
                MonitorInfo(
                    index=idx,
                    label=label,
                    width=width,
                    height=height,
                    left=left,
                    top=top,
                    is_primary=is_primary,
                )
            )
        return monitors

    def list_windows(self) -> list[WindowInfo]:
        """Safely enumerate visible titled Windows GUI windows with non-trivial area."""
        user32 = self._get_user32()
        if user32 is None:
            return []

        try:
            rect_cls = _get_rect_type()
            windows: list[WindowInfo] = []
            seen_hwnds: set[int] = set()

            def _collect_window(hwnd: int) -> bool:
                hwnd_int = int(hwnd)
                if hwnd_int in seen_hwnds:
                    return True
                seen_hwnds.add(hwnd_int)

                if not user32.IsWindowVisible(hwnd):
                    return True

                length = int(user32.GetWindowTextLengthW(hwnd))
                if length <= 0:
                    return True

                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = str(buf.value or "").strip()
                if not title or title.lower() in _IGNORED_WINDOW_TITLES:
                    return True

                rect = rect_cls()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return True

                width = int(rect.right) - int(rect.left)
                height = int(rect.bottom) - int(rect.top)
                if width < _MIN_WINDOW_WIDTH or height < _MIN_WINDOW_HEIGHT:
                    return True

                is_minimized = bool(user32.IsIconic(hwnd))
                windows.append(
                    WindowInfo(
                        hwnd=hwnd_int,
                        title=title,
                        width=width,
                        height=height,
                        left=int(rect.left),
                        top=int(rect.top),
                        is_minimized=is_minimized,
                    )
                )
                return True

            if self._injected_user32 is not None and not isinstance(user32, ctypes.WinDLL):
                # Test double path: invoke EnumWindows directly with a Python callback
                user32.EnumWindows(lambda hwnd, _lparam: _collect_window(hwnd), 0)
            else:
                enum_proc = _get_win32_enum_proc()
                callback = enum_proc(lambda hwnd, _lparam: _collect_window(hwnd))
                user32.EnumWindows(callback, 0)

            return windows
        except Exception as exc:
            logger.debug("Failed to enumerate Win32 windows: %s", exc)
            return []

    def capture(
        self,
        target_mode: str = "monitor",
        monitor_index: int = 1,
        window_keyword: str = "",
        max_width: int = 960,
        jpeg_quality: int = 68,
        thumb_size: tuple[int, int] = (64, 36),
    ) -> CapturedFrame:
        """Capture a monitor or matched window and return an encoded CapturedFrame."""
        if not self._has_mss():
            raise RuntimeError("Screen capture backend (mss) is unavailable in this environment.")

        mode = str(target_mode or "monitor").strip().lower()
        keyword = str(window_keyword or "").strip()

        try:
            with self._open_mss() as sct:
                raw_monitors = list(getattr(sct, "monitors", []) or [])
                if not raw_monitors:
                    raise RuntimeError("No display monitors detected by capture backend.")

                virtual = raw_monitors[0]
                physical = raw_monitors[1:] if len(raw_monitors) > 1 else [raw_monitors[0]]

                def _resolve_monitor(idx: int) -> tuple[dict[str, int], str]:
                    clamped = max(1, min(len(physical), int(idx or 1)))
                    mon = physical[clamped - 1]
                    rect = {
                        "left": int(mon.get("left", 0)),
                        "top": int(mon.get("top", 0)),
                        "width": int(mon.get("width", 0)),
                        "height": int(mon.get("height", 0)),
                    }
                    if rect["width"] <= 0 or rect["height"] <= 0:
                        raise RuntimeError(f"Monitor {clamped} reported invalid dimensions: {rect}")
                    return rect, f"显示器 {clamped} ({rect['width']}x{rect['height']})"

                grab_rect: dict[str, int]
                target_label: str

                if mode == "window":
                    windows = self.list_windows()
                    usable = [
                        w
                        for w in windows
                        if not w.is_minimized
                        and w.width >= _MIN_WINDOW_WIDTH
                        and w.height >= _MIN_WINDOW_HEIGHT
                    ]
                    matched: WindowInfo | None = None
                    if keyword:
                        kw_lower = keyword.lower()
                        for win in usable:
                            if kw_lower in win.title.lower():
                                matched = win
                                break
                    elif usable:
                        matched = usable[0]

                    if matched is not None:
                        v_left = int(virtual.get("left", 0))
                        v_top = int(virtual.get("top", 0))
                        v_right = v_left + int(virtual.get("width", 0))
                        v_bottom = v_top + int(virtual.get("height", 0))

                        clamped_left = max(v_left, matched.left)
                        clamped_top = max(v_top, matched.top)
                        clamped_right = min(v_right, matched.left + matched.width)
                        clamped_bottom = min(v_bottom, matched.top + matched.height)
                        clamped_w = clamped_right - clamped_left
                        clamped_h = clamped_bottom - clamped_top

                        if clamped_w >= _MIN_CLAMPED_CAPTURE_SIZE and clamped_h >= _MIN_CLAMPED_CAPTURE_SIZE:
                            grab_rect = {
                                "left": clamped_left,
                                "top": clamped_top,
                                "width": clamped_w,
                                "height": clamped_h,
                            }
                            target_label = f"窗口: {matched.title[:60]}"
                        else:
                            grab_rect, mon_label = _resolve_monitor(monitor_index)
                            target_label = f"{mon_label} (回退: 窗口区域无效)"
                    else:
                        grab_rect, mon_label = _resolve_monitor(monitor_index)
                        if keyword:
                            target_label = f"{mon_label} (回退: 未匹配窗口「{keyword[:30]}」)"
                        else:
                            target_label = f"{mon_label} (回退: 无可用窗口)"
                else:
                    grab_rect, target_label = _resolve_monitor(monitor_index)

                raw_shot = sct.grab(grab_rect)
                pil_img = _screenshot_to_pil(raw_shot)
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Screen capture failed: {exc}") from exc

        return encode_pil_image(
            pil_img,
            target_label=target_label,
            max_width=max_width,
            jpeg_quality=jpeg_quality,
            thumb_size=thumb_size,
        )
