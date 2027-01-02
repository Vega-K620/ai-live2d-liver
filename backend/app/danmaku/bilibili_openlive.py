from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import struct
import time
import uuid
import zlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import brotli
import httpx

from app.brain.events import EventType, StreamEvent
from app.danmaku.base import (
    BilibiliOpenLiveConfig,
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

# 16-byte Bilibili live binary WebSocket packet header (!IHHII)
PACKET_HEADER_FORMAT = "!IHHII"
PACKET_HEADER_LEN = 16

PROTO_PLAIN = 0
PROTO_INT = 1
PROTO_ZLIB = 2
PROTO_BROTLI = 3

OP_HEARTBEAT = 2
OP_HEARTBEAT_REPLY = 3
OP_MESSAGE = 5
OP_AUTH = 7
OP_AUTH_REPLY = 8

_MAX_UNPACK_DEPTH = 4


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


def _normalize_timestamp(value: Any) -> float:
    ts = _safe_float(value, 0.0)
    if ts <= 0:
        return time.time()
    if ts > 1e12:
        return ts / 1000.0
    return ts


def _extract_user_id(data: dict[str, Any]) -> str:
    open_id = str(data.get("open_id") or "").strip()
    if open_id:
        return open_id
    uid = data.get("uid")
    if uid is not None:
        uid_str = str(uid).strip()
        if uid_str and uid_str != "0":
            return uid_str
    union_id = str(data.get("union_id") or "").strip()
    if union_id:
        return union_id
    return ""


def build_openlive_headers(
    body_json: str,
    *,
    access_key_id: str,
    access_key_secret: str,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """Build signed HTTP headers complying with Bilibili OpenLive v2 HMAC-SHA256 spec."""
    body_bytes = body_json.encode("utf-8")
    content_md5 = hashlib.md5(body_bytes).hexdigest()
    ts_value = str(int(timestamp if timestamp is not None else time.time()))
    nonce_value = nonce or uuid.uuid4().hex

    sign_headers: dict[str, str] = {
        "x-bili-accesskeyid": access_key_id,
        "x-bili-content-md5": content_md5,
        "x-bili-signature-method": "HMAC-SHA256",
        "x-bili-signature-nonce": nonce_value,
        "x-bili-signature-version": "1.0",
        "x-bili-timestamp": ts_value,
    }
    canonical = "\n".join(f"{k}:{v}" for k, v in sorted(sign_headers.items()))
    signature = hmac.new(
        access_key_secret.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    return {
        **sign_headers,
        "Authorization": signature,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


@dataclass(frozen=True)
class OpenLivePacket:
    """Decoded 16-byte Bilibili binary WebSocket packet."""

    op: int
    protover: int
    seq: int
    body: bytes


def pack_openlive_packet(
    body: bytes | str | dict[str, Any],
    op: int,
    *,
    protover: int = PROTO_PLAIN,
    seq: int = 1,
) -> bytes:
    """Encode payload into a 16-byte header Bilibili binary packet."""
    if isinstance(body, dict):
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    elif isinstance(body, str):
        payload = body.encode("utf-8")
    else:
        payload = bytes(body)

    header = struct.pack(
        PACKET_HEADER_FORMAT,
        PACKET_HEADER_LEN + len(payload),
        PACKET_HEADER_LEN,
        int(protover),
        int(op),
        int(seq),
    )
    return header + payload


def _looks_like_framed_packets(data: bytes) -> bool:
    if len(data) < PACKET_HEADER_LEN:
        return False
    packet_len, header_len, _protover, _op, _seq = struct.unpack_from(PACKET_HEADER_FORMAT, data, 0)
    return header_len == PACKET_HEADER_LEN and PACKET_HEADER_LEN <= packet_len <= len(data)


def unpack_openlive_packets(data: bytes, *, _depth: int = 0) -> list[OpenLivePacket]:
    """Unpack one or more Bilibili binary packets, recursively expanding zlib/brotli payloads."""
    if not data or _depth > _MAX_UNPACK_DEPTH:
        return []

    packets: list[OpenLivePacket] = []
    offset = 0
    total = len(data)

    while offset + PACKET_HEADER_LEN <= total:
        packet_len, header_len, protover, op, seq = struct.unpack_from(
            PACKET_HEADER_FORMAT, data, offset
        )
        if header_len < PACKET_HEADER_LEN or packet_len < header_len:
            break
        end = offset + packet_len
        if end > total:
            break

        body = data[offset + header_len : end]
        offset = end

        if protover == PROTO_ZLIB:
            try:
                decompressed = zlib.decompress(body)
            except zlib.error:
                continue
            if _looks_like_framed_packets(decompressed):
                packets.extend(unpack_openlive_packets(decompressed, _depth=_depth + 1))
            else:
                packets.append(OpenLivePacket(op=op, protover=PROTO_PLAIN, seq=seq, body=decompressed))
            continue

        if protover == PROTO_BROTLI:
            try:
                decompressed = brotli.decompress(body)
            except brotli.error:
                continue
            if _looks_like_framed_packets(decompressed):
                packets.extend(unpack_openlive_packets(decompressed, _depth=_depth + 1))
            else:
                packets.append(OpenLivePacket(op=op, protover=PROTO_PLAIN, seq=seq, body=decompressed))
            continue

        packets.append(OpenLivePacket(op=op, protover=protover, seq=seq, body=body))

    return packets


def decode_openlive_command(payload: dict[str, Any]) -> StreamEvent | None:
    """Decode a Bilibili OpenLive v2 JSON message into a unified StreamEvent."""
    if not isinstance(payload, dict):
        return None

    cmd = str(payload.get("cmd") or "").strip()
    data = payload.get("data")
    if not cmd or not isinstance(data, dict):
        return None

    platform = "bilibili_openlive"

    if cmd == "LIVE_OPEN_PLATFORM_DM":
        msg = str(data.get("msg") or "").strip()
        if not msg:
            return None
        return StreamEvent(
            event_type=EventType.DANMAKU,
            user_id=_extract_user_id(data),
            username=str(data.get("uname") or "观众").strip() or "观众",
            content=msg,
            value_score=0.0,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform=platform,
            raw={
                "openlive_cmd": cmd,
                "room_id": data.get("room_id"),
                "msg_id": data.get("msg_id"),
                "guard_level": data.get("guard_level"),
                "fans_medal_level": data.get("fans_medal_level"),
                "fans_medal_name": data.get("fans_medal_name"),
                "dm_type": data.get("dm_type"),
            },
        )

    if cmd == "LIVE_OPEN_PLATFORM_SEND_GIFT":
        gift_name = str(data.get("gift_name") or "礼物").strip() or "礼物"
        gift_num = max(1, _safe_int(data.get("gift_num", 1), 1))
        paid = bool(data.get("paid", False))
        unit_price = max(0.0, _safe_float(data.get("price"), 0.0))
        value_score = (unit_price * gift_num) / 1000.0 if paid else 0.0
        gift_tier = classify_gift_tier(value_score)
        return StreamEvent(
            event_type=EventType.GIFT,
            user_id=_extract_user_id(data),
            username=str(data.get("uname") or "观众").strip() or "观众",
            content=f"赠送了 {gift_name} x{gift_num}",
            value_score=value_score,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform=platform,
            gift_name=gift_name,
            gift_count=gift_num,
            gift_tier=gift_tier,
            raw={
                "openlive_cmd": cmd,
                "gift_id": data.get("gift_id"),
                "paid": paid,
                "price": data.get("price"),
                "room_id": data.get("room_id"),
                "msg_id": data.get("msg_id"),
            },
        )

    if cmd == "LIVE_OPEN_PLATFORM_SUPER_CHAT":
        message = str(data.get("message") or "").strip()
        rmb = max(0.0, _safe_float(data.get("rmb"), 0.0))
        return StreamEvent(
            event_type=EventType.SUPERCHAT,
            user_id=_extract_user_id(data),
            username=str(data.get("uname") or "观众").strip() or "观众",
            content=message,
            value_score=rmb,
            timestamp=_normalize_timestamp(data.get("timestamp") or data.get("start_time")),
            platform=platform,
            gift_name="SuperChat",
            gift_count=1,
            gift_tier="superchat",
            raw={
                "openlive_cmd": cmd,
                "message_id": data.get("message_id"),
                "rmb": rmb,
                "start_time": data.get("start_time"),
                "end_time": data.get("end_time"),
                "room_id": data.get("room_id"),
                "msg_id": data.get("msg_id"),
            },
        )

    if cmd == "LIVE_OPEN_PLATFORM_GUARD":
        user_info = data.get("user_info") if isinstance(data.get("user_info"), dict) else data
        guard_level = _safe_int(data.get("guard_level", 3), 3)
        guard_num = max(1, _safe_int(data.get("guard_num", 1), 1))
        raw_price = _safe_float(data.get("price"), 0.0)
        value_score = (
            raw_price / 1000.0
            if raw_price > 0
            else guard_level_price_cny(guard_level) * guard_num
        )
        gift_name = guard_level_name(guard_level)
        return StreamEvent(
            event_type=EventType.GUARD,
            user_id=_extract_user_id(user_info),
            username=str(user_info.get("uname") or "观众").strip() or "观众",
            content=f"开通了 {gift_name} x{guard_num}",
            value_score=value_score,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform=platform,
            gift_name=gift_name,
            gift_count=guard_num,
            gift_tier="guard",
            raw={
                "openlive_cmd": cmd,
                "guard_level": guard_level,
                "guard_num": guard_num,
                "guard_unit": data.get("guard_unit"),
                "price": data.get("price"),
                "room_id": data.get("room_id"),
                "msg_id": data.get("msg_id"),
            },
        )

    if cmd == "LIVE_OPEN_PLATFORM_LIKE":
        like_count = max(1, _safe_int(data.get("like_count", 1), 1))
        like_text = str(data.get("like_text") or "").strip()
        content = like_text or f"点赞了直播间 x{like_count}"
        return StreamEvent(
            event_type=EventType.FOLLOW,
            user_id=_extract_user_id(data),
            username=str(data.get("uname") or "观众").strip() or "观众",
            content=content,
            value_score=0.0,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform=platform,
            raw={
                "openlive_cmd": "LIVE_OPEN_PLATFORM_LIKE",
                "like_count": like_count,
                "like_text": like_text,
                "room_id": data.get("room_id"),
                "msg_id": data.get("msg_id"),
            },
        )

    if cmd == "LIVE_OPEN_PLATFORM_LIVE_ROOM_ENTER":
        return StreamEvent(
            event_type=EventType.ENTER,
            user_id=_extract_user_id(data),
            username=str(data.get("uname") or "观众").strip() or "观众",
            content="进入了直播间",
            value_score=0.0,
            timestamp=_normalize_timestamp(data.get("timestamp")),
            platform=platform,
            raw={
                "openlive_cmd": cmd,
                "room_id": data.get("room_id"),
                "msg_id": data.get("msg_id"),
            },
        )

    return None


class BilibiliOpenLiveAdapter(DanmakuAdapter):
    """Official Bilibili OpenLive v2 adapter (HMAC-SHA256 REST lifecycle + binary WSS)."""

    mode = DanmakuMode.BILIBILI.value
    protocol = DanmakuProtocol.OPENLIVE.value

    def __init__(
        self,
        config: BilibiliOpenLiveConfig,
        *,
        on_event: EventCallback | None = None,
        on_status_change: StatusCallback | None = None,
        on_log: LogCallback | None = None,
        http_client: httpx.AsyncClient | None = None,
        ws_connector: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(
            room_id=0,
            on_event=on_event,
            on_status_change=on_status_change,
            on_log=on_log,
            has_sessdata=False,
            has_openlive_credentials=config.has_credentials(),
        )
        self.config = config
        self._http_client: httpx.AsyncClient | None = http_client
        self._owns_http_client: bool = http_client is None
        self._ws_connector: Callable[..., Any] | None = ws_connector

        self._stop_event: asyncio.Event | None = None
        self._runner_task: asyncio.Task[None] | None = None
        self._active_ws: Any | None = None
        self._game_id: str = ""

    def _redact_secrets(self, text: str) -> str:
        redacted = str(text or "")
        for secret in (
            self.config.access_key_secret,
            self.config.id_code,
            self.config.access_key_id,
        ):
            if secret:
                redacted = redacted.replace(secret, "***")
        return redacted

    def _ensure_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=self.config.request_timeout_sec)
            self._owns_http_client = True
        return self._http_client

    async def _post_signed(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        client = self._ensure_http_client()
        url = f"{self.config.api_base_url}{path}"
        body_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        headers = build_openlive_headers(
            body_json,
            access_key_id=self.config.access_key_id,
            access_key_secret=self.config.access_key_secret,
        )
        response = await client.post(
            url,
            content=body_json.encode("utf-8"),
            headers=headers,
        )
        response.raise_for_status()
        parsed = response.json()
        if not isinstance(parsed, dict):
            raise RuntimeError(f"OpenLive {path} 返回了非 JSON 对象响应。")
        return parsed

    async def _start_app_session(self) -> tuple[str, str, list[str], int, str | None]:
        body = await self._post_signed(
            "/v2/app/start",
            {"code": self.config.id_code, "app_id": self.config.app_id},
        )
        code = _safe_int(body.get("code", -1), -1)
        if code != 0:
            msg = self._redact_secrets(str(body.get("message") or ""))
            raise RuntimeError(f"OpenLive /v2/app/start 失败 (code={code}): {msg or 'unknown error'}")

        data = body.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("OpenLive /v2/app/start 响应缺少 data 字段。")

        game_info = data.get("game_info") if isinstance(data.get("game_info"), dict) else {}
        game_id = str(game_info.get("game_id") or "").strip()

        ws_info = data.get("websocket_info") if isinstance(data.get("websocket_info"), dict) else {}
        auth_body = str(ws_info.get("auth_body") or "").strip()
        raw_links = ws_info.get("wss_link")
        if isinstance(raw_links, str):
            wss_links = [raw_links.strip()] if raw_links.strip() else []
        elif isinstance(raw_links, list):
            wss_links = [str(item).strip() for item in raw_links if str(item).strip()]
        else:
            wss_links = []

        if not game_id or not auth_body or not wss_links:
            raise RuntimeError("OpenLive /v2/app/start 响应缺少 game_id 或 websocket_info。")

        anchor_info = data.get("anchor_info") if isinstance(data.get("anchor_info"), dict) else {}
        room_id = max(0, _safe_int(anchor_info.get("room_id", 0), 0))
        anchor_name = str(anchor_info.get("uname") or "").strip() or None
        return game_id, auth_body, wss_links, room_id, anchor_name

    async def _send_app_heartbeat(self, game_id: str) -> None:
        body = await self._post_signed("/v2/app/heartbeat", {"game_id": game_id})
        code = _safe_int(body.get("code", -1), -1)
        if code != 0:
            msg = self._redact_secrets(str(body.get("message") or ""))
            raise RuntimeError(
                f"OpenLive /v2/app/heartbeat 失败 (code={code}): {msg or 'unknown error'}"
            )

    async def _end_app_session(self) -> None:
        game_id = self._game_id
        if not game_id:
            return
        self._game_id = ""
        try:
            await self._post_signed(
                "/v2/app/end",
                {"app_id": self.config.app_id, "game_id": game_id},
            )
        except asyncio.CancelledError:
            self._game_id = game_id
            raise
        except Exception:
            # Best-effort teardown on shutdown/reconnect
            pass

    @asynccontextmanager
    async def _open_websocket(self, url: str) -> AsyncIterator[Any]:
        connector = self._ws_connector
        if connector is None:
            import websockets

            async with websockets.connect(
                url,
                open_timeout=self.config.request_timeout_sec,
                ping_interval=None,
            ) as ws:
                yield ws
            return

        conn = connector(url)
        if hasattr(conn, "__aenter__") and hasattr(conn, "__aexit__"):
            async with conn as ws:
                yield ws
            return

        ws = await conn if inspect.isawaitable(conn) else conn
        try:
            yield ws
        finally:
            close_fn = getattr(ws, "close", None)
            if callable(close_fn):
                res = close_fn()
                if inspect.isawaitable(res):
                    try:
                        await res
                    except Exception:
                        pass

    async def _process_packets(self, packets: list[OpenLivePacket]) -> None:
        for pkt in packets:
            if pkt.op != OP_MESSAGE:
                continue
            try:
                text = pkt.body.decode("utf-8")
                payload = json.loads(text)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            event = decode_openlive_command(payload)
            if event is not None:
                await self._emit_event(event)

    async def _authenticate_ws(self, ws: Any, auth_body: str) -> list[OpenLivePacket]:
        auth_frame = pack_openlive_packet(
            auth_body.encode("utf-8"),
            OP_AUTH,
            protover=PROTO_INT,
            seq=1,
        )
        await ws.send(auth_frame)

        raw = await asyncio.wait_for(ws.recv(), timeout=self.config.request_timeout_sec)
        if isinstance(raw, str):
            raw_bytes = raw.encode("utf-8")
        elif isinstance(raw, (bytes, bytearray, memoryview)):
            raw_bytes = bytes(raw)
        else:
            raise RuntimeError("OpenLive WSS 鉴权响应为空或格式无效。")

        packets = unpack_openlive_packets(raw_bytes)
        auth_reply = next((pkt for pkt in packets if pkt.op == OP_AUTH_REPLY), None)
        if auth_reply is None:
            raise RuntimeError("OpenLive WSS 未收到 OP_AUTH_REPLY(8) 鉴权回复。")

        if auth_reply.body:
            try:
                parsed = json.loads(auth_reply.body.decode("utf-8"))
                if isinstance(parsed, dict) and _safe_int(parsed.get("code", 0), 0) != 0:
                    raise RuntimeError(f"OpenLive WSS 鉴权失败 (code={parsed.get('code')})。")
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass

        return [pkt for pkt in packets if pkt.op == OP_MESSAGE]

    async def _app_heartbeat_loop(self, game_id: str, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            interval = max(0.01, float(self.config.app_heartbeat_interval_sec))
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass
            if stop_event.is_set():
                return
            await self._send_app_heartbeat(game_id)

    async def _ws_heartbeat_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        hb_packet = pack_openlive_packet(b"", OP_HEARTBEAT, protover=PROTO_INT, seq=1)
        while not stop_event.is_set():
            interval = max(0.01, float(self.config.ws_heartbeat_interval_sec))
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass
            if stop_event.is_set():
                return
            await ws.send(hb_packet)

    async def _ws_receive_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                raw = await ws.recv()
            except StopAsyncIteration:
                return
            if raw is None:
                return
            if isinstance(raw, str):
                raw_bytes = raw.encode("utf-8")
            elif isinstance(raw, (bytes, bytearray, memoryview)):
                raw_bytes = bytes(raw)
            else:
                continue
            if not raw_bytes:
                return
            packets = unpack_openlive_packets(raw_bytes)
            await self._process_packets(packets)

    async def _run_session(self, stop_event: asyncio.Event) -> None:
        game_id, auth_body, wss_links, room_id, anchor_name = await self._start_app_session()
        self._game_id = game_id
        await self._set_status(
            DanmakuConnectionState.CONNECTING,
            room_id=room_id,
            real_room_id=room_id if room_id > 0 else None,
            anchor_name=anchor_name,
        )

        last_ws_exc: Exception | None = None
        for wss_url in wss_links:
            if stop_event.is_set():
                return
            authenticated = False
            try:
                async with self._open_websocket(wss_url) as ws:
                    self._active_ws = ws
                    extra_messages = await self._authenticate_ws(ws, auth_body)
                    authenticated = True

                    await self._set_status(
                        DanmakuConnectionState.CONNECTED,
                        last_error=None,
                        room_id=room_id,
                        real_room_id=room_id if room_id > 0 else None,
                        anchor_name=anchor_name,
                    )
                    await self._emit_log(
                        f"B站 OpenLive 已连接（房间 {room_id or '未知'}）。",
                        level="info",
                        meta={"room_id": room_id, "anchor_name": anchor_name},
                    )
                    if extra_messages:
                        await self._process_packets(extra_messages)

                    app_hb_task = asyncio.create_task(
                        self._app_heartbeat_loop(game_id, stop_event),
                        name="openlive-app-heartbeat",
                    )
                    ws_hb_task = asyncio.create_task(
                        self._ws_heartbeat_loop(ws, stop_event),
                        name="openlive-ws-heartbeat",
                    )
                    recv_task = asyncio.create_task(
                        self._ws_receive_loop(ws, stop_event),
                        name="openlive-ws-recv",
                    )
                    stop_task = asyncio.create_task(
                        stop_event.wait(),
                        name="openlive-stop-wait",
                    )
                    tasks = {app_hb_task, ws_hb_task, recv_task, stop_task}

                    try:
                        done, pending = await asyncio.wait(
                            tasks,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for task in pending:
                            task.cancel()
                        if pending:
                            await asyncio.gather(*pending, return_exceptions=True)

                        if stop_event.is_set():
                            return

                        for task in done:
                            if task is stop_task:
                                continue
                            exc = task.exception()
                            if exc is not None:
                                raise exc

                        raise ConnectionError("OpenLive WebSocket 连接已关闭。")
                    finally:
                        self._active_ws = None
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._active_ws = None
                last_ws_exc = exc
                if stop_event.is_set():
                    return
                if authenticated:
                    raise

        if last_ws_exc is not None:
            raise last_ws_exc

    async def _run_loop(self) -> None:
        stop_event = self._stop_event
        if stop_event is None:
            return

        attempt = 0
        try:
            while not stop_event.is_set():
                try:
                    await self._run_session(stop_event)
                    if stop_event.is_set():
                        break
                    attempt = 0
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if stop_event.is_set():
                        break
                    await self._end_app_session()
                    attempt += 1
                    safe_err = self._redact_secrets(str(exc)) or type(exc).__name__
                    delay = min(
                        float(self.config.reconnect_max_sec),
                        float(self.config.reconnect_base_sec) * (2 ** (attempt - 1)),
                    )
                    await self._set_status(
                        DanmakuConnectionState.RECONNECTING,
                        last_error=safe_err,
                        reconnect_attempts=attempt,
                    )
                    await self._emit_log(
                        f"B站 OpenLive 连接异常，{delay:.1f}s 后第 {attempt} 次重连：{safe_err}",
                        level="warning",
                        meta={"attempt": attempt, "delay_sec": round(delay, 2)},
                    )
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=max(0.01, delay))
                        break
                    except asyncio.TimeoutError:
                        continue
        except asyncio.CancelledError:
            pass
        finally:
            self._active_ws = None

    async def start(self) -> None:
        missing = self.config.missing_fields()
        self._status.has_openlive_credentials = len(missing) == 0
        if missing:
            err_msg = f"OpenLive 凭证不完整，缺少：{', '.join(missing)}"
            await self._set_status(DanmakuConnectionState.ERROR, last_error=err_msg)
            await self._emit_log(err_msg, level="error", meta={"missing_fields": missing})
            return

        if self._runner_task is not None and not self._runner_task.done():
            return

        self._stop_event = asyncio.Event()
        await self._set_status(
            DanmakuConnectionState.CONNECTING,
            last_error=None,
            reconnect_attempts=0,
        )
        self._runner_task = asyncio.create_task(
            self._run_loop(),
            name="bilibili-openlive-adapter",
        )

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

        ws = self._active_ws
        self._active_ws = None
        if ws is not None:
            close_fn = getattr(ws, "close", None)
            if callable(close_fn):
                try:
                    res = close_fn()
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    pass

        task = self._runner_task
        self._runner_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        await self._end_app_session()

        if self._owns_http_client and self._http_client is not None:
            try:
                await self._http_client.aclose()
            except Exception:
                pass
            self._http_client = None

        await self._set_status(
            DanmakuConnectionState.DISCONNECTED,
            reconnect_attempts=0,
        )
