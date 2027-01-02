from __future__ import annotations

from app.danmaku.base import (
    BilibiliOpenLiveConfig,
    BilibiliWebConfig,
    DanmakuAdapter,
    DanmakuConnectionState,
    DanmakuMode,
    DanmakuProtocol,
    DanmakuStatus,
    EventCallback,
    LogCallback,
    SENSITIVE_DANMAKU_KEYS,
    StatusCallback,
    VALID_DANMAKU_MODES,
    VALID_DANMAKU_PROTOCOLS,
    VALID_DANMAKU_STATES,
    classify_gift_tier,
    default_danmaku_status,
    guard_level_name,
    guard_level_price_cny,
    sanitize_danmaku_status,
)
from app.danmaku.bilibili_openlive import (
    BilibiliOpenLiveAdapter,
    OP_AUTH,
    OP_AUTH_REPLY,
    OP_HEARTBEAT,
    OP_HEARTBEAT_REPLY,
    OP_MESSAGE,
    OpenLivePacket,
    PACKET_HEADER_FORMAT,
    PACKET_HEADER_LEN,
    PROTO_BROTLI,
    PROTO_INT,
    PROTO_PLAIN,
    PROTO_ZLIB,
    build_openlive_headers,
    decode_openlive_command,
    pack_openlive_packet,
    unpack_openlive_packets,
)
from app.danmaku.manager import DanmakuManager

try:
    from app.danmaku.bilibili_web import BilibiliWebAdapter
except ImportError:
    BilibiliWebAdapter = None  # type: ignore[assignment,misc]

__all__ = [
    "BilibiliOpenLiveAdapter",
    "BilibiliOpenLiveConfig",
    "BilibiliWebConfig",
    "DanmakuAdapter",
    "DanmakuConnectionState",
    "DanmakuManager",
    "DanmakuMode",
    "DanmakuProtocol",
    "DanmakuStatus",
    "EventCallback",
    "LogCallback",
    "OP_AUTH",
    "OP_AUTH_REPLY",
    "OP_HEARTBEAT",
    "OP_HEARTBEAT_REPLY",
    "OP_MESSAGE",
    "OpenLivePacket",
    "PACKET_HEADER_FORMAT",
    "PACKET_HEADER_LEN",
    "PROTO_BROTLI",
    "PROTO_INT",
    "PROTO_PLAIN",
    "PROTO_ZLIB",
    "SENSITIVE_DANMAKU_KEYS",
    "StatusCallback",
    "VALID_DANMAKU_MODES",
    "VALID_DANMAKU_PROTOCOLS",
    "VALID_DANMAKU_STATES",
    "build_openlive_headers",
    "classify_gift_tier",
    "decode_openlive_command",
    "default_danmaku_status",
    "guard_level_name",
    "guard_level_price_cny",
    "pack_openlive_packet",
    "sanitize_danmaku_status",
    "unpack_openlive_packets",
]

if BilibiliWebAdapter is not None:
    __all__.append("BilibiliWebAdapter")
