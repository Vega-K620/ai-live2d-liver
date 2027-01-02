from __future__ import annotations

import asyncio
import inspect
import json
import struct
import time
import zlib
from collections.abc import Callable
from typing import Any

import brotli
import httpx
import websockets

from app.brain.events import EventType, StreamEvent
from app.danmaku.base import (
    BilibiliWebConfig,
    DanmakuAdapter,
    DanmakuConnectionState,
    DanmakuMode,
    DanmakuProtocol,
    EventCallback,
    LogCallback,
    StatusCallback,
    classify_gift_tier,
    guard_level_name,
    guard_level_price_cny,
)

# ---------------------------------------------------------------------------
# Bilibili Web Live Protocol Constants & Binary Framing Helpers
# ---------------------------------------------------------------------------

OP_HEARTBEAT = 2
OP_HEARTBEAT_REPLY = 3
OP_MESSAGE = 5
OP_AUTH = 7
OP_AUTH_REPLY = 8

PROTO_JSON = 0
PROTO_INT32 = 1
PROTO_ZLIB = 2
PROTO_BROTLI = 3

HEADER_STRUCT = struct.Struct(">IHHII")
HEADER_SIZE = HEADER_STRUCT.size

HEARTBEAT_BODY = b"[object Object]"
ROOM_INFO_URL = "https://api.live.bilibili.com/room/v1/Room/get_info"
DANMU_INFO_URL = "https://api.live.bilibili.com/xlive/web-room/v1/index/getDanmuInfo"
DEFAULT_WS_PORT = 443
DEFAULT_WS_FALLBACK_URL = "wss://broadcastlv.chat.bilibili.com/sub"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

_MAX_UNPACK_DEPTH = 8


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_timestamp(raw_ts: Any) -> float:
    ts = _safe_float(raw_ts, 0.0)
    if ts <= 0:
        return time.time()
    if ts > 1e12:
        return ts / 1000.0
    return ts


def pack_packet(
    operation: int,
    body: bytes = b"",
    *,
    proto_ver: int = 1,
    seq: int = 1,
) -> bytes:
    """Pack a Bilibili live WebSocket binary frame with a 16-byte big-endian header."""
    payload = bytes(body)
    total_len = HEADER_SIZE + len(payload)
    header = HEADER_STRUCT.pack(total_len, HEADER_SIZE, int(proto_ver), int(operation), int(seq))
    return header + payload


def _unpack_packets_recursive(raw: bytes, *, depth: int) -> list[dict[str, Any]]:
    if depth > _MAX_UNPACK_DEPTH or not isinstance(raw, (bytes, bytearray, memoryview)):
        return []
    buf = bytes(raw)
    total_size = len(buf)
    if total_size < HEADER_SIZE:
        return []

    packets: list[dict[str, Any]] = []
    offset = 0
    while offset + HEADER_SIZE <= total_size:
        packet_len, header_len, proto_ver, operation, seq = HEADER_STRUCT.unpack_from(buf, offset)
        if header_len < HEADER_SIZE or packet_len < header_len:
            break
        frame_end = offset + packet_len
        if frame_end > total_size:
            break

        body = buf[offset + header_len : frame_end]
        offset = frame_end

        if operation == OP_MESSAGE and proto_ver == PROTO_ZLIB:
            try:
                decompressed = zlib.decompress(body)
            except zlib.error:
                continue
            packets.extend(_unpack_packets_recursive(decompressed, depth=depth + 1))
            continue

        if operation == OP_MESSAGE and proto_ver == PROTO_BROTLI:
            try:
                decompressed = brotli.decompress(body)
            except Exception:
                continue
            packets.extend(_unpack_packets_recursive(decompressed, depth=depth + 1))
            continue

        if operation == OP_HEARTBEAT_REPLY:
            popularity = struct.unpack_from(">I", body, 0)[0] if len(body) >= 4 else 0
            packets.append(
                {
                    "operation": operation,
                    "proto_ver": proto_ver,
                    "seq": seq,
                    "popularity": popularity,
                    "body": popularity,
                }
            )
            continue

        if proto_ver == PROTO_JSON or operation == OP_AUTH_REPLY:
            if not body and operation == OP_AUTH_REPLY:
                parsed: Any = {"code": 0}
            else:
                try:
                    parsed = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
            packets.append(
                {
                    "operation": operation,
                    "proto_ver": proto_ver,
                    "seq": seq,
                    "body": parsed,
                }
            )
            continue

        packets.append(
            {
                "operation": operation,
                "proto_ver": proto_ver,
                "seq": seq,
                "body": body,
            }
        )

    return packets


def unpack_packets(raw: bytes) -> list[dict[str, Any]]:
    """Recursively unpack Bilibili live WS binary packets (including zlib/brotli bundles)."""
    return _unpack_packets_recursive(raw, depth=0)


# ---------------------------------------------------------------------------
# Pure Command-to-StreamEvent Decoder
# ---------------------------------------------------------------------------


def decode_bilibili_web_command(payload: dict[str, Any]) -> StreamEvent | None:
    """Decode a Bilibili Web live JSON command payload into a unified StreamEvent."""
    if not isinstance(payload, dict):
        return None

    raw_cmd = str(payload.get("cmd", "") or "").strip()
    if not raw_cmd:
        return None
    cmd = raw_cmd.split(":")[0]

    if cmd == "DANMU_MSG":
        info = payload.get("info")
        if not isinstance(info, list) or len(info) < 2:
            return None
        content = str(info[1] or "").strip()
        if not content:
            return None

        meta = info[0] if isinstance(info[0], list) else []
        user_info = info[2] if len(info) > 2 and isinstance(info[2], list) else []

        uid = str(user_info[0]) if len(user_info) > 0 and user_info[0] is not None else ""
        username = (
            str(user_info[1] or "观众").strip() or "观众"
            if len(user_info) > 1
            else "观众"
        )
        raw_ts = meta[4] if len(meta) > 4 else None
        return StreamEvent(
            event_type=EventType.DANMAKU,
            user_id=uid,
            username=username,
            content=content,
            value_score=0.0,
            timestamp=_normalize_timestamp(raw_ts),
            platform="bilibili_web",
            raw=dict(payload),
        )

    if cmd == "SEND_GIFT":
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        uid = str(data.get("uid", "") or "")
        username = str(data.get("uname") or data.get("username") or "观众").strip() or "观众"
        gift_name = str(data.get("giftName") or data.get("gift_name") or "礼物").strip() or "礼物"
        count = max(1, _safe_int(data.get("num", 1), 1))
        coin_type = str(data.get("coin_type", "") or "").strip().lower()

        total_coin = _safe_float(data.get("total_coin"), 0.0)
        if total_coin <= 0.0:
            total_coin = max(0.0, _safe_float(data.get("price"), 0.0)) * count

        price_cny = (total_coin / 1000.0) if coin_type == "gold" else 0.0
        gift_tier = classify_gift_tier(price_cny)
        return StreamEvent(
            event_type=EventType.GIFT,
            user_id=uid,
            username=username,
            content=f"赠送了 {gift_name} x{count}",
            value_score=price_cny,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform="bilibili_web",
            gift_name=gift_name,
            gift_count=count,
            gift_tier=gift_tier,
            raw=dict(payload),
        )

    if cmd == "COMBO_SEND":
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        uid = str(data.get("uid", "") or "")
        username = str(data.get("uname") or data.get("username") or "观众").strip() or "观众"
        gift_name = str(data.get("gift_name") or data.get("giftName") or "礼物").strip() or "礼物"

        raw_combo = _safe_int(data.get("combo_num"), 0)
        count = max(1, raw_combo if raw_combo > 0 else _safe_int(data.get("total_num", 1), 1))

        coin_type = str(data.get("coin_type", "") or "").strip().lower()
        total_coin = _safe_float(data.get("combo_total_coin"), 0.0)
        if total_coin <= 0.0:
            total_coin = _safe_float(data.get("total_coin"), 0.0)
        if total_coin <= 0.0:
            total_coin = max(0.0, _safe_float(data.get("price"), 0.0)) * count

        is_gold = (not coin_type) or (coin_type == "gold")
        price_cny = (total_coin / 1000.0) if is_gold else 0.0
        gift_tier = classify_gift_tier(price_cny)
        return StreamEvent(
            event_type=EventType.GIFT,
            user_id=uid,
            username=username,
            content=f"连击赠送了 {gift_name} x{count}",
            value_score=price_cny,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform="bilibili_web",
            gift_name=gift_name,
            gift_count=count,
            gift_tier=gift_tier,
            raw=dict(payload),
        )

    if cmd == "SUPER_CHAT_MESSAGE":
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        user_info = data.get("user_info") if isinstance(data.get("user_info"), dict) else {}
        uid = str(data.get("uid", "") or "")
        username = str(user_info.get("uname") or data.get("uname") or "观众").strip() or "观众"
        message = str(data.get("message") or "").strip()
        price_cny = max(0.0, _safe_float(data.get("price"), 0.0))
        raw_ts = data.get("ts") or data.get("start_time") or data.get("timestamp")
        return StreamEvent(
            event_type=EventType.SUPERCHAT,
            user_id=uid,
            username=username,
            content=message,
            value_score=price_cny,
            timestamp=_normalize_timestamp(raw_ts),
            platform="bilibili_web",
            gift_name="SuperChat",
            gift_count=1,
            gift_tier="superchat",
            raw=dict(payload),
        )

    if cmd == "GUARD_BUY":
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        uid = str(data.get("uid", "") or "")
        username = str(data.get("username") or data.get("uname") or "观众").strip() or "观众"
        guard_level = _safe_int(data.get("guard_level"), 3)
        gift_name = str(data.get("gift_name") or "").strip() or guard_level_name(guard_level)
        count = max(1, _safe_int(data.get("num", 1), 1))
        raw_price = _safe_float(data.get("price"), 0.0)
        price_cny = (
            raw_price / 1000.0
            if raw_price > 0.0
            else guard_level_price_cny(guard_level) * count
        )
        raw_ts = data.get("start_time") or data.get("timestamp")
        return StreamEvent(
            event_type=EventType.GUARD,
            user_id=uid,
            username=username,
            content=f"开通了 {gift_name} x{count}",
            value_score=price_cny,
            timestamp=_normalize_timestamp(raw_ts),
            platform="bilibili_web",
            gift_name=gift_name,
            gift_count=count,
            gift_tier="guard",
            raw=dict(payload),
        )

    if cmd == "INTERACT_WORD":
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        msg_type = _safe_int(data.get("msg_type"), 0)
        if msg_type == 1:
            event_type = EventType.ENTER
            content = "进入了直播间"
        elif msg_type == 2:
            event_type = EventType.FOLLOW
            content = "关注了直播间"
        else:
            return None

        uid = str(data.get("uid", "") or "")
        username = str(data.get("uname") or data.get("username") or "观众").strip() or "观众"
        return StreamEvent(
            event_type=event_type,
            user_id=uid,
            username=username,
            content=content,
            value_score=0.0,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform="bilibili_web",
            raw=dict(payload),
        )

    return None


# ---------------------------------------------------------------------------
# Bilibili Web Direct Danmaku Adapter
# ---------------------------------------------------------------------------


class BilibiliWebAdapter(DanmakuAdapter):
    """Direct Bilibili Web protocol live danmaku adapter (binary WS + zlib/brotli)."""

    mode: str = DanmakuMode.BILIBILI.value
    protocol: str = DanmakuProtocol.WEB.value

    def __init__(
        self,
        config: BilibiliWebConfig,
        *,
        on_event: EventCallback | None = None,
        on_status_change: StatusCallback | None = None,
        on_log: LogCallback | None = None,
        http_client: httpx.AsyncClient | None = None,
        ws_connector: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(
            room_id=config.room_id,
            on_event=on_event,
            on_status_change=on_status_change,
            on_log=on_log,
            has_sessdata=bool(config.sessdata),
            has_openlive_credentials=False,
        )
        self._config = config
        self._injected_http_client: httpx.AsyncClient | None = http_client
        self._owned_http_client: httpx.AsyncClient | None = None
        self._ws_connector: Callable[..., Any] = ws_connector or websockets.connect
        self._stop_event: asyncio.Event | None = None
        self._runner_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._active_ws: Any = None
        self._seq: int = 1
        self._popularity: int = 0
        self._session_established: bool = False

    def _next_seq(self) -> int:
        seq = self._seq
        self._seq += 1
        return seq

    def _redact_secret(self, text: str) -> str:
        result = str(text or "")
        if self._config.sessdata:
            result = result.replace(self._config.sessdata, "***")
        return result

    def _build_http_headers(
        self,
        *,
        referer_room_id: int | None = None,
        include_cookie: bool = False,
    ) -> dict[str, str]:
        ref_room = referer_room_id or self._config.room_id
        headers: dict[str, str] = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Referer": f"https://live.bilibili.com/{ref_room}",
            "Origin": "https://live.bilibili.com",
        }
        if include_cookie and self._config.sessdata:
            headers["Cookie"] = f"SESSDATA={self._config.sessdata}"
        return headers

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._injected_http_client is not None:
            return self._injected_http_client
        if self._owned_http_client is None or self._owned_http_client.is_closed:
            self._owned_http_client = httpx.AsyncClient(
                timeout=self._config.request_timeout_sec,
                follow_redirects=True,
            )
        return self._owned_http_client

    async def start(self) -> None:
        if self._runner_task is not None and not self._runner_task.done():
            return

        if self._config.room_id <= 0:
            await self._set_status(
                DanmakuConnectionState.ERROR,
                last_error="未配置有效的 B站直播间房间号 (room_id)",
            )
            await self._emit_log(
                "B站 Web 弹幕启动失败：未配置有效的 room_id",
                level="error",
            )
            return

        self._stop_event = asyncio.Event()
        self._session_established = False
        await self._set_status(
            DanmakuConnectionState.CONNECTING,
            room_id=self._config.room_id,
            reconnect_attempts=0,
            last_error=None,
        )
        self._runner_task = asyncio.create_task(
            self._run_loop(self._stop_event),
            name=f"bilibili-web-adapter-{self._config.room_id}",
        )

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

        ws = self._active_ws
        self._active_ws = None
        if ws is not None:
            await self._close_ws_quietly(ws)

        current = asyncio.current_task()
        tasks_to_cancel: list[asyncio.Task[Any]] = []
        for task in (self._heartbeat_task, self._runner_task):
            if task is not None and not task.done() and task is not current:
                task.cancel()
                tasks_to_cancel.append(task)

        if tasks_to_cancel:
            await asyncio.gather(*tasks_to_cancel, return_exceptions=True)

        self._heartbeat_task = None
        self._runner_task = None

        if self._owned_http_client is not None:
            client = self._owned_http_client
            self._owned_http_client = None
            try:
                await client.aclose()
            except Exception:
                pass

        await self._set_status(DanmakuConnectionState.DISCONNECTED)

    async def _close_ws_quietly(self, ws: Any) -> None:
        close_fn = getattr(ws, "close", None)
        if callable(close_fn):
            try:
                res = close_fn()
                if inspect.isawaitable(res):
                    await res
            except Exception:
                pass

    async def _fetch_room_and_danmu_info(
        self,
    ) -> tuple[int, str | None, int | None, str, list[str]]:
        client = self._get_http_client()

        # 1. Resolve real room_id, room title, and optional anchor uid
        room_url = f"{ROOM_INFO_URL}?room_id={self._config.room_id}"
        room_resp = await client.get(
            room_url,
            headers=self._build_http_headers(include_cookie=False),
        )
        room_resp.raise_for_status()
        room_json = room_resp.json()
        if not isinstance(room_json, dict):
            raise RuntimeError("get_info 返回格式异常")
        room_code = _safe_int(room_json.get("code"), -1)
        if room_code != 0:
            msg = room_json.get("message") or room_json.get("msg") or "unknown"
            raise RuntimeError(f"get_info 返回错误 (code={room_code}): {msg}")

        room_data = room_json.get("data") if isinstance(room_json.get("data"), dict) else {}
        real_room_id = _safe_int(room_data.get("room_id"), 0) or self._config.room_id
        room_title = str(room_data.get("title") or "").strip() or None
        raw_anchor_uid = _safe_int(room_data.get("uid"), 0)
        anchor_uid = raw_anchor_uid if raw_anchor_uid > 0 else None

        # 2. Fetch danmu WS token & host_list (sending SESSDATA cookie if configured)
        danmu_url = f"{DANMU_INFO_URL}?id={real_room_id}&type=0"
        danmu_resp = await client.get(
            danmu_url,
            headers=self._build_http_headers(
                referer_room_id=real_room_id,
                include_cookie=True,
            ),
        )
        danmu_resp.raise_for_status()
        danmu_json = danmu_resp.json()
        if not isinstance(danmu_json, dict):
            raise RuntimeError("getDanmuInfo 返回格式异常")
        danmu_code = _safe_int(danmu_json.get("code"), -1)
        if danmu_code != 0:
            msg = danmu_json.get("message") or danmu_json.get("msg") or "unknown"
            raise RuntimeError(f"getDanmuInfo 返回错误 (code={danmu_code}): {msg}")

        danmu_data = danmu_json.get("data") if isinstance(danmu_json.get("data"), dict) else {}
        token = str(danmu_data.get("token") or "").strip()

        ws_urls: list[str] = []
        raw_hosts = danmu_data.get("host_list")
        if isinstance(raw_hosts, list):
            for entry in raw_hosts:
                if not isinstance(entry, dict):
                    continue
                host = str(entry.get("host") or "").strip()
                if not host:
                    continue
                wss_port = _safe_int(entry.get("wss_port"), DEFAULT_WS_PORT) or DEFAULT_WS_PORT
                candidate = f"wss://{host}:{wss_port}/sub"
                if candidate not in ws_urls:
                    ws_urls.append(candidate)

        if not ws_urls:
            ws_urls.append(DEFAULT_WS_FALLBACK_URL)

        return real_room_id, room_title, anchor_uid, token, ws_urls

    def _call_ws_connector(self, ws_url: str) -> Any:
        if self._ws_connector is websockets.connect:
            return websockets.connect(
                ws_url,
                additional_headers={
                    "User-Agent": DEFAULT_USER_AGENT,
                    "Origin": "https://live.bilibili.com",
                },
                open_timeout=self._config.request_timeout_sec,
                ping_interval=None,
                ping_timeout=None,
                max_size=None,
            )
        return self._ws_connector(ws_url)

    async def _run_loop(self, stop_event: asyncio.Event) -> None:
        attempt = 0
        while not stop_event.is_set():
            self._session_established = False
            try:
                await self._connect_and_stream(stop_event, attempt=attempt)
                if stop_event.is_set():
                    break
                raise ConnectionError("B站 WebSocket 连接已关闭")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if stop_event.is_set():
                    break
                if self._session_established:
                    attempt = 0
                attempt += 1
                err_msg = self._redact_secret(str(exc) or exc.__class__.__name__)
                delay = min(
                    self._config.reconnect_base_sec * (2 ** (attempt - 1)),
                    self._config.reconnect_max_sec,
                )
                await self._set_status(
                    DanmakuConnectionState.RECONNECTING,
                    reconnect_attempts=attempt,
                    last_error=err_msg,
                )
                await self._emit_log(
                    f"B站 Web 弹幕连接中断，将在 {delay:.2f}s 后第 {attempt} 次重连: {err_msg}",
                    level="warning",
                    meta={"attempt": attempt, "delay_sec": delay},
                )
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=delay)
                    break
                except TimeoutError:
                    continue

    async def _connect_and_stream(self, stop_event: asyncio.Event, *, attempt: int) -> None:
        real_room_id, room_title, anchor_uid, token, ws_urls = (
            await self._fetch_room_and_danmu_info()
        )
        if stop_event.is_set():
            return

        ws_url = ws_urls[attempt % len(ws_urls)]
        conn = self._call_ws_connector(ws_url)

        if hasattr(conn, "__aenter__") and hasattr(conn, "__aexit__"):
            async with conn as ws:
                await self._handle_ws_session(
                    ws,
                    stop_event,
                    real_room_id=real_room_id,
                    room_title=room_title,
                    anchor_uid=anchor_uid,
                    token=token,
                )
            return

        ws = await conn if inspect.isawaitable(conn) else conn
        if hasattr(ws, "__aenter__") and hasattr(ws, "__aexit__") and not hasattr(ws, "recv"):
            async with ws as inner_ws:
                await self._handle_ws_session(
                    inner_ws,
                    stop_event,
                    real_room_id=real_room_id,
                    room_title=room_title,
                    anchor_uid=anchor_uid,
                    token=token,
                )
            return

        try:
            await self._handle_ws_session(
                ws,
                stop_event,
                real_room_id=real_room_id,
                room_title=room_title,
                anchor_uid=anchor_uid,
                token=token,
            )
        finally:
            await self._close_ws_quietly(ws)

    async def _handle_ws_session(
        self,
        ws: Any,
        stop_event: asyncio.Event,
        *,
        real_room_id: int,
        room_title: str | None,
        anchor_uid: int | None,
        token: str,
    ) -> None:
        self._active_ws = ws
        try:
            # Send Auth packet (op=7, protover=1)
            auth_payload = {
                "uid": 0,
                "roomid": real_room_id,
                "protover": PROTO_BROTLI,
                "platform": "web",
                "type": 2,
                "key": token,
            }
            auth_body = json.dumps(
                auth_payload,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            await ws.send(
                pack_packet(OP_AUTH, auth_body, proto_ver=PROTO_INT32, seq=self._next_seq())
            )

            # Await Auth reply (op=8)
            pending_events = await self._await_auth_reply(ws)
            if stop_event.is_set():
                return

            self._session_established = True
            await self._set_status(
                DanmakuConnectionState.CONNECTED,
                room_id=self._config.room_id,
                real_room_id=real_room_id,
                room_title=room_title,
                last_error=None,
            )
            title_suffix = f" ({room_title})" if room_title else ""
            await self._emit_log(
                f"B站 Web 弹幕已连接: room={real_room_id}{title_suffix}",
                level="info",
                meta={
                    "room_id": self._config.room_id,
                    "real_room_id": real_room_id,
                    "anchor_uid": anchor_uid,
                    "has_sessdata": bool(self._config.sessdata),
                },
            )

            for event in pending_events:
                await self._safe_emit_event(event)

            # Run heartbeat & receive loops concurrently
            hb_task = asyncio.create_task(
                self._heartbeat_loop(ws, stop_event),
                name=f"bilibili-web-hb-{real_room_id}",
            )
            self._heartbeat_task = hb_task
            recv_task = asyncio.create_task(
                self._recv_loop(ws, stop_event),
                name=f"bilibili-web-recv-{real_room_id}",
            )
            stop_wait_task = asyncio.create_task(stop_event.wait())

            try:
                done, pending = await asyncio.wait(
                    {hb_task, recv_task, stop_wait_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                for task in (hb_task, recv_task, stop_wait_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(hb_task, recv_task, stop_wait_task, return_exceptions=True)
                self._heartbeat_task = None

            if stop_event.is_set():
                return

            for task in done:
                if task is stop_wait_task:
                    continue
                exc = task.exception()
                if exc is not None:
                    raise exc
        finally:
            if self._active_ws is ws:
                self._active_ws = None

    async def _await_auth_reply(self, ws: Any) -> list[StreamEvent]:
        pending_events: list[StreamEvent] = []
        deadline = asyncio.get_running_loop().time() + self._config.request_timeout_sec
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError("B站 WebSocket 鉴权响应超时")
            raw_msg = await asyncio.wait_for(ws.recv(), timeout=remaining)
            if raw_msg is None:
                raise ConnectionError("B站 WebSocket 鉴权阶段连接已关闭")
            raw_bytes = raw_msg.encode("utf-8") if isinstance(raw_msg, str) else bytes(raw_msg)
            for pkt in unpack_packets(raw_bytes):
                op = pkt.get("operation")
                if op == OP_AUTH_REPLY:
                    body = pkt.get("body")
                    code = _safe_int(body.get("code", 0), 0) if isinstance(body, dict) else 0
                    if code != 0:
                        raise RuntimeError(f"B站 WebSocket 鉴权失败 (code={code})")
                    return pending_events
                if op == OP_HEARTBEAT_REPLY:
                    self._popularity = _safe_int(pkt.get("popularity"), 0)
                elif op == OP_MESSAGE and isinstance(pkt.get("body"), dict):
                    ev = decode_bilibili_web_command(pkt["body"])
                    if ev is not None:
                        pending_events.append(ev)

    async def _heartbeat_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            packet = pack_packet(
                OP_HEARTBEAT,
                HEARTBEAT_BODY,
                proto_ver=PROTO_INT32,
                seq=self._next_seq(),
            )
            await ws.send(packet)
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self._config.heartbeat_interval_sec,
                )
                return
            except TimeoutError:
                continue

    async def _recv_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            raw_msg = await ws.recv()
            if raw_msg is None:
                raise ConnectionError("B站 WebSocket 连接已关闭")
            raw_bytes = raw_msg.encode("utf-8") if isinstance(raw_msg, str) else bytes(raw_msg)
            for pkt in unpack_packets(raw_bytes):
                op = pkt.get("operation")
                if op == OP_HEARTBEAT_REPLY:
                    self._popularity = _safe_int(pkt.get("popularity"), 0)
                elif op == OP_MESSAGE:
                    body = pkt.get("body")
                    if isinstance(body, dict):
                        event = decode_bilibili_web_command(body)
                        if event is not None:
                            await self._safe_emit_event(event)

    async def _safe_emit_event(self, event: StreamEvent) -> None:
        try:
            await self._emit_event(event)
        except Exception as exc:
            await self._emit_log(
                f"处理 B站 Web 弹幕事件回调异常: {self._redact_secret(str(exc))}",
                level="error",
                meta={"event_type": event.event_type.value},
            )
