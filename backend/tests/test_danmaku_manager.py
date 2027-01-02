from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import json
import zlib
from typing import Any

import brotli
import httpx
import pytest

from app.api.ws_hub import ConnectionHub
from app.brain.events import EventType, StreamEvent
from app.config import AppConfig
from app.danmaku import (
    BilibiliOpenLiveAdapter,
    BilibiliOpenLiveConfig,
    BilibiliWebConfig,
    DanmakuAdapter,
    DanmakuConnectionState,
    DanmakuManager,
    DanmakuMode,
    DanmakuProtocol,
    OP_AUTH,
    OP_AUTH_REPLY,
    OP_HEARTBEAT,
    OP_HEARTBEAT_REPLY,
    OP_MESSAGE,
    PROTO_BROTLI,
    PROTO_INT,
    PROTO_PLAIN,
    PROTO_ZLIB,
    build_openlive_headers,
    decode_openlive_command,
    pack_openlive_packet,
    unpack_openlive_packets,
)
from app.stage.state import StageState


class FakeControlWebSocket:
    def __init__(self) -> None:
        self.accepted = False
        self.messages: list[dict[str, Any]] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, message: dict[str, Any]) -> None:
        self.messages.append(message)


class FakeBinaryWebSocket:
    """In-memory mock WebSocket for BilibiliOpenLiveAdapter tests."""

    def __init__(
        self,
        incoming_frames: list[bytes] | None = None,
        *,
        hold_open: bool = True,
    ) -> None:
        self.sent_frames: list[bytes] = []
        self.closed = False
        self._hold_open = hold_open
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        for frame in incoming_frames or []:
            self._queue.put_nowait(frame)
        if not hold_open:
            self._queue.put_nowait(None)

    def push_frame(self, frame: bytes) -> None:
        self._queue.put_nowait(frame)

    def trigger_eof(self) -> None:
        self._queue.put_nowait(None)

    async def send(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionError("WebSocket already closed")
        self.sent_frames.append(bytes(data))

    async def recv(self) -> bytes | None:
        if self.closed:
            return None
        item = await self._queue.get()
        return item

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._queue.put_nowait(None)


class FakeDanmakuAdapter(DanmakuAdapter):
    """Controllable mock adapter for DanmakuManager tests."""

    def __init__(
        self,
        *,
        protocol: str,
        room_id: int = 0,
        has_sessdata: bool = False,
        has_openlive_credentials: bool = False,
        on_event=None,
        on_status_change=None,
        on_log=None,
        fail_on_start: str | None = None,
    ) -> None:
        self.mode = DanmakuMode.BILIBILI.value
        self.protocol = protocol
        super().__init__(
            room_id=room_id,
            on_event=on_event,
            on_status_change=on_status_change,
            on_log=on_log,
            has_sessdata=has_sessdata,
            has_openlive_credentials=has_openlive_credentials,
        )
        self.started = False
        self.stopped = False
        self.fail_on_start = fail_on_start

    async def start(self) -> None:
        self.started = True
        if self.fail_on_start is not None:
            await self._set_status(DanmakuConnectionState.ERROR, last_error=self.fail_on_start)
            return
        await self._set_status(
            DanmakuConnectionState.CONNECTED,
            room_id=self._status.room_id,
            real_room_id=self._status.room_id if self._status.room_id > 0 else 889900,
            anchor_name="MockAnchor",
        )

    async def stop(self) -> None:
        self.stopped = True
        await self._set_status(DanmakuConnectionState.DISCONNECTED, reconnect_attempts=0)

    async def emit_test_event(self, event: StreamEvent) -> Any:
        return await self._emit_event(event)

    async def emit_test_log(
        self,
        message: str,
        *,
        level: str = "info",
        meta: dict[str, Any] | None = None,
    ) -> None:
        await self._emit_log(message, level=level, meta=meta)


async def _wait_until(predicate, *, timeout: float = 2.0, interval: float = 0.01) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("Timed out waiting for condition.")
        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# 1. HMAC-SHA256 Signing Helper Tests
# ---------------------------------------------------------------------------


def test_build_openlive_headers_exact_hmac_and_md5() -> None:
    body_json = json.dumps({"code": "ID_CODE_123", "app_id": 1650000123456}, separators=(",", ":"))
    access_key_id = "ak_test_001"
    access_key_secret = "sk_super_secret_xyz"
    timestamp = 1710000123
    nonce = "fixed_nonce_abc"

    headers = build_openlive_headers(
        body_json,
        access_key_id=access_key_id,
        access_key_secret=access_key_secret,
        timestamp=timestamp,
        nonce=nonce,
    )

    expected_md5 = hashlib.md5(body_json.encode("utf-8")).hexdigest()
    expected_canonical = "\n".join(
        [
            f"x-bili-accesskeyid:{access_key_id}",
            f"x-bili-content-md5:{expected_md5}",
            "x-bili-signature-method:HMAC-SHA256",
            f"x-bili-signature-nonce:{nonce}",
            "x-bili-signature-version:1.0",
            f"x-bili-timestamp:{timestamp}",
        ]
    )
    expected_sig = hmac.new(
        access_key_secret.encode("utf-8"),
        expected_canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    assert headers["x-bili-accesskeyid"] == access_key_id
    assert headers["x-bili-content-md5"] == expected_md5
    assert headers["x-bili-signature-method"] == "HMAC-SHA256"
    assert headers["x-bili-signature-nonce"] == nonce
    assert headers["x-bili-signature-version"] == "1.0"
    assert headers["x-bili-timestamp"] == str(timestamp)
    assert headers["Authorization"] == expected_sig
    assert headers["Authorization"] == headers["Authorization"].lower()
    assert headers["Accept"] == "application/json"
    assert headers["Content-Type"] == "application/json"


def test_build_openlive_headers_defaults_nonce_and_timestamp() -> None:
    headers = build_openlive_headers(
        '{"game_id":"g_1"}',
        access_key_id="ak",
        access_key_secret="sk",
    )
    assert len(headers["x-bili-signature-nonce"]) >= 16
    assert int(headers["x-bili-timestamp"]) > 1700000000
    assert len(headers["Authorization"]) == 64


# ---------------------------------------------------------------------------
# 2. Binary Packet Encoding/Decoding Tests (plain / zlib / brotli)
# ---------------------------------------------------------------------------


def test_pack_and_unpack_plain_zlib_and_brotli_packets() -> None:
    msg1 = {"cmd": "LIVE_OPEN_PLATFORM_DM", "data": {"open_id": "u1", "uname": "Alice", "msg": "hello"}}
    msg2 = {"cmd": "LIVE_OPEN_PLATFORM_LIVE_ROOM_ENTER", "data": {"open_id": "u2", "uname": "Bob"}}

    inner1 = pack_openlive_packet(msg1, OP_MESSAGE, protover=PROTO_PLAIN)
    inner2 = pack_openlive_packet(msg2, OP_MESSAGE, protover=PROTO_PLAIN)

    # Plain single & concatenated
    plain_packets = unpack_openlive_packets(inner1 + inner2)
    assert len(plain_packets) == 2
    assert json.loads(plain_packets[0].body.decode("utf-8")) == msg1
    assert json.loads(plain_packets[1].body.decode("utf-8")) == msg2

    # Zlib compressed nested frames
    zlib_frame = pack_openlive_packet(zlib.compress(inner1 + inner2), OP_MESSAGE, protover=PROTO_ZLIB)
    zlib_packets = unpack_openlive_packets(zlib_frame)
    assert len(zlib_packets) == 2
    assert json.loads(zlib_packets[0].body.decode("utf-8")) == msg1
    assert json.loads(zlib_packets[1].body.decode("utf-8")) == msg2

    # Brotli compressed nested frames
    brotli_frame = pack_openlive_packet(
        brotli.compress(inner1 + inner2), OP_MESSAGE, protover=PROTO_BROTLI
    )
    brotli_packets = unpack_openlive_packets(brotli_frame)
    assert len(brotli_packets) == 2
    assert json.loads(brotli_packets[0].body.decode("utf-8")) == msg1
    assert json.loads(brotli_packets[1].body.decode("utf-8")) == msg2

    # Corrupted compressed payloads do not crash
    bad_zlib = pack_openlive_packet(b"not-valid-zlib", OP_MESSAGE, protover=PROTO_ZLIB)
    bad_brotli = pack_openlive_packet(b"not-valid-brotli", OP_MESSAGE, protover=PROTO_BROTLI)
    assert unpack_openlive_packets(bad_zlib + bad_brotli) == []


# ---------------------------------------------------------------------------
# 3. OpenLive Event Decoder Tests
# ---------------------------------------------------------------------------


def test_decode_openlive_commands_all_six_types() -> None:
    dm_evt = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_DM",
            "data": {
                "open_id": "open_u_1",
                "uid": 0,
                "uname": "极客小明",
                "msg": "今天讲什么架构？",
                "timestamp": 1710000100,
                "room_id": 223344,
            },
        }
    )
    assert dm_evt is not None
    assert dm_evt.event_type == EventType.DANMAKU
    assert dm_evt.user_id == "open_u_1"
    assert dm_evt.username == "极客小明"
    assert dm_evt.content == "今天讲什么架构？"
    assert dm_evt.platform == "bilibili_openlive"
    assert dm_evt.timestamp == 1710000100.0

    # Paid gift -> value_score = (price * gift_num) / 1000.0
    paid_gift = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_SEND_GIFT",
            "data": {
                "uid": 998877,
                "uname": "氪金大佬",
                "gift_name": "小电视飞船",
                "gift_num": 2,
                "price": 62000,
                "paid": True,
                "timestamp": 1710000101,
            },
        }
    )
    assert paid_gift is not None
    assert paid_gift.event_type == EventType.GIFT
    assert paid_gift.user_id == "998877"
    assert paid_gift.gift_name == "小电视飞船"
    assert paid_gift.gift_count == 2
    assert paid_gift.value_score == pytest.approx(124.0)
    assert paid_gift.gift_tier == "large"
    assert paid_gift.content == "赠送了 小电视飞船 x2"
    assert paid_gift.platform == "bilibili_openlive"

    # Free gift -> paid=False -> value_score = 0.0
    free_gift = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_SEND_GIFT",
            "data": {
                "open_id": "open_free",
                "uname": "白嫖星人",
                "gift_name": "辣条",
                "gift_num": 5,
                "price": 100,
                "paid": False,
                "timestamp": 1710000102,
            },
        }
    )
    assert free_gift is not None
    assert free_gift.value_score == 0.0
    assert free_gift.gift_tier == "small"
    assert free_gift.content == "赠送了 辣条 x5"

    # SuperChat
    sc_evt = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_SUPER_CHAT",
            "data": {
                "open_id": "open_sc",
                "uname": "科研鹅",
                "message": "求科普 FlashAttention-3!",
                "rmb": 50,
                "timestamp": 1710000103,
            },
        }
    )
    assert sc_evt is not None
    assert sc_evt.event_type == EventType.SUPERCHAT
    assert sc_evt.value_score == pytest.approx(50.0)
    assert sc_evt.gift_name == "SuperChat"
    assert sc_evt.gift_tier == "superchat"
    assert sc_evt.content == "求科普 FlashAttention-3!"

    # Guard with explicit price (1/1000 RMB) and fallback price
    guard_priced = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_GUARD",
            "data": {
                "user_info": {"open_id": "open_guard_1", "uname": "舰长一号"},
                "guard_level": 3,
                "guard_num": 1,
                "price": 138000,
                "timestamp": 1710000104,
            },
        }
    )
    assert guard_priced is not None
    assert guard_priced.event_type == EventType.GUARD
    assert guard_priced.user_id == "open_guard_1"
    assert guard_priced.username == "舰长一号"
    assert guard_priced.gift_name == "舰长"
    assert guard_priced.gift_tier == "guard"
    assert guard_priced.value_score == pytest.approx(138.0)
    assert guard_priced.content == "开通了 舰长 x1"

    guard_fallback = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_GUARD",
            "data": {
                "user_info": {"uid": 5566, "uname": "提督大人"},
                "guard_level": 2,
                "guard_num": 2,
                "price": 0,
                "timestamp": 1710000105,
            },
        }
    )
    assert guard_fallback is not None
    assert guard_fallback.gift_name == "提督"
    assert guard_fallback.value_score == pytest.approx(3996.0)
    assert guard_fallback.content == "开通了 提督 x2"

    # Like -> FOLLOW
    like_default = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_LIKE",
            "data": {
                "open_id": "open_like",
                "uname": "点赞狂魔",
                "like_count": 7,
                "like_text": "",
                "timestamp": 1710000106,
            },
        }
    )
    assert like_default is not None
    assert like_default.event_type == EventType.FOLLOW
    assert like_default.content == "点赞了直播间 x7"
    assert like_default.raw["openlive_cmd"] == "LIVE_OPEN_PLATFORM_LIKE"

    like_custom = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_LIKE",
            "data": {
                "open_id": "open_like2",
                "uname": "点赞君",
                "like_count": 3,
                "like_text": "为主播点了个赞",
            },
        }
    )
    assert like_custom is not None
    assert like_custom.content == "为主播点了个赞"
    assert like_custom.raw["openlive_cmd"] == "LIVE_OPEN_PLATFORM_LIKE"

    # Room Enter -> ENTER
    enter_evt = decode_openlive_command(
        {
            "cmd": "LIVE_OPEN_PLATFORM_LIVE_ROOM_ENTER",
            "data": {
                "open_id": "open_enter",
                "uname": "路过观众",
                "timestamp": 1710000107,
            },
        }
    )
    assert enter_evt is not None
    assert enter_evt.event_type == EventType.ENTER
    assert enter_evt.username == "路过观众"
    assert enter_evt.content == "进入了直播间"

    # Unknown cmd
    assert decode_openlive_command({"cmd": "LIVE_OPEN_PLATFORM_UNKNOWN", "data": {}}) is None


# ---------------------------------------------------------------------------
# 4. BilibiliOpenLiveAdapter Lifecycle Tests (Zero External Network)
# ---------------------------------------------------------------------------


def test_openlive_adapter_missing_credentials_graceful_error() -> None:
    async def _run() -> None:
        statuses = []
        logs = []
        cfg = BilibiliOpenLiveConfig(access_key_id="only_ak", access_key_secret="", app_id=0, id_code="")
        adapter = BilibiliOpenLiveAdapter(
            cfg,
            on_status_change=lambda st: statuses.append(st),
            on_log=lambda level, msg, meta: logs.append((level, msg, meta)),
        )
        await adapter.start()
        status = adapter.get_status()
        assert status.status == DanmakuConnectionState.ERROR.value
        assert status.last_error is not None
        assert "access_key_secret" in status.last_error
        assert "app_id" in status.last_error
        assert "id_code" in status.last_error
        assert "OpenLive 凭证不完整" in status.last_error
        assert len(logs) == 1 and logs[0][0] == "error"

        await adapter.stop()
        assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value

    asyncio.run(_run())


def test_openlive_adapter_full_lifecycle_packets_and_heartbeats() -> None:
    async def _run() -> None:
        access_key_id = "ak_live_test_99"
        access_key_secret = "sk_live_secret_99"
        app_id = 1770001122
        id_code = "IDCODE_SECRET_7788"
        game_id = "game_session_abc123"
        auth_body = '{"roomid":223344,"protover":3,"uid":0,"key":"auth_token_secret"}'
        wss_url = "wss://mock.openlive.local/sub"

        http_calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            raw_body = request.content.decode("utf-8")
            parsed_body = json.loads(raw_body)
            hdrs = {k.lower(): v for k, v in request.headers.items()}
            http_calls.append((request.url.path, parsed_body, hdrs))

            # Verify HMAC-SHA256 signature on every OpenLive REST call
            recomputed = build_openlive_headers(
                raw_body,
                access_key_id=access_key_id,
                access_key_secret=access_key_secret,
                timestamp=int(hdrs["x-bili-timestamp"]),
                nonce=hdrs["x-bili-signature-nonce"],
            )
            assert hdrs["authorization"] == recomputed["Authorization"]
            assert hdrs["x-bili-content-md5"] == recomputed["x-bili-content-md5"]

            if request.url.path == "/v2/app/start":
                assert parsed_body == {"code": id_code, "app_id": app_id}
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "message": "0",
                        "data": {
                            "game_info": {"game_id": game_id},
                            "websocket_info": {
                                "auth_body": auth_body,
                                "wss_link": [wss_url],
                            },
                            "anchor_info": {
                                "room_id": 223344,
                                "uname": "小星测试间",
                            },
                        },
                    },
                )
            if request.url.path == "/v2/app/heartbeat":
                assert parsed_body == {"game_id": game_id}
                return httpx.Response(200, json={"code": 0, "message": "0", "data": {}})
            if request.url.path == "/v2/app/end":
                assert parsed_body == {"app_id": app_id, "game_id": game_id}
                return httpx.Response(200, json={"code": 0, "message": "0", "data": {}})
            return httpx.Response(404, json={"code": 404, "message": "not found"})

        auth_reply_frame = pack_openlive_packet({"code": 0}, OP_AUTH_REPLY, protover=PROTO_INT)
        hb_reply_frame = pack_openlive_packet(b"\x00\x00\x00\x01", OP_HEARTBEAT_REPLY, protover=PROTO_INT)

        # Plain DM + ENTER
        plain_dm = pack_openlive_packet(
            {
                "cmd": "LIVE_OPEN_PLATFORM_DM",
                "data": {"open_id": "op_dm", "uname": "弹幕君", "msg": "OpenLive 通啦！"},
            },
            OP_MESSAGE,
            protover=PROTO_PLAIN,
        )
        plain_enter = pack_openlive_packet(
            {
                "cmd": "LIVE_OPEN_PLATFORM_LIVE_ROOM_ENTER",
                "data": {"open_id": "op_enter", "uname": "新观众"},
            },
            OP_MESSAGE,
            protover=PROTO_PLAIN,
        )

        # Zlib GIFT + LIKE
        zlib_inner = pack_openlive_packet(
            {
                "cmd": "LIVE_OPEN_PLATFORM_SEND_GIFT",
                "data": {
                    "open_id": "op_gift",
                    "uname": "投喂员",
                    "gift_name": "小花花",
                    "gift_num": 10,
                    "price": 1000,
                    "paid": True,
                },
            },
            OP_MESSAGE,
            protover=PROTO_PLAIN,
        ) + pack_openlive_packet(
            {
                "cmd": "LIVE_OPEN_PLATFORM_LIKE",
                "data": {"open_id": "op_like", "uname": "点赞侠", "like_count": 5},
            },
            OP_MESSAGE,
            protover=PROTO_PLAIN,
        )
        zlib_frame = pack_openlive_packet(zlib.compress(zlib_inner), OP_MESSAGE, protover=PROTO_ZLIB)

        # Brotli SUPER_CHAT + GUARD
        brotli_inner = pack_openlive_packet(
            {
                "cmd": "LIVE_OPEN_PLATFORM_SUPER_CHAT",
                "data": {
                    "open_id": "op_sc",
                    "uname": "SC大佬",
                    "message": "加油做完 Phase 4！",
                    "rmb": 100,
                },
            },
            OP_MESSAGE,
            protover=PROTO_PLAIN,
        ) + pack_openlive_packet(
            {
                "cmd": "LIVE_OPEN_PLATFORM_GUARD",
                "data": {
                    "user_info": {"open_id": "op_guard", "uname": "大航海舰长"},
                    "guard_level": 3,
                    "guard_num": 1,
                    "price": 198000,
                },
            },
            OP_MESSAGE,
            protover=PROTO_PLAIN,
        )
        brotli_frame = pack_openlive_packet(
            brotli.compress(brotli_inner), OP_MESSAGE, protover=PROTO_BROTLI
        )

        fake_ws = FakeBinaryWebSocket(
            [auth_reply_frame, hb_reply_frame, plain_dm, plain_enter, zlib_frame, brotli_frame],
            hold_open=True,
        )
        connected_urls: list[str] = []

        async def _ws_connector(url: str) -> FakeBinaryWebSocket:
            connected_urls.append(url)
            return fake_ws

        received_events: list[StreamEvent] = []
        logs: list[tuple[str, str, dict[str, Any] | None]] = []

        cfg = BilibiliOpenLiveConfig(
            access_key_id=access_key_id,
            access_key_secret=access_key_secret,
            app_id=app_id,
            id_code=id_code,
            api_base_url="https://mock.openlive.local",
        )
        # Speed up heartbeats for deterministic unit test
        cfg.app_heartbeat_interval_sec = 0.04
        cfg.ws_heartbeat_interval_sec = 0.04

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
            adapter = BilibiliOpenLiveAdapter(
                cfg,
                on_event=lambda evt: received_events.append(evt),
                on_log=lambda lvl, msg, meta: logs.append((lvl, msg, meta)),
                http_client=http_client,
                ws_connector=_ws_connector,
            )
            await adapter.start()

            await _wait_until(
                lambda: len(received_events) == 6
                and any(path == "/v2/app/heartbeat" for path, _, _ in http_calls)
                and len(fake_ws.sent_frames) >= 2
            )

            status = adapter.get_status()
            assert status.status == DanmakuConnectionState.CONNECTED.value
            assert status.room_id == 223344
            assert status.real_room_id == 223344
            assert status.anchor_name == "小星测试间"
            assert status.received_count == 6
            assert status.has_openlive_credentials is True
            assert connected_urls == [wss_url]

            # Verify first WS frame is OP_AUTH(7) with exact auth_body, subsequent is OP_HEARTBEAT(2)
            auth_pkts = unpack_openlive_packets(fake_ws.sent_frames[0])
            assert len(auth_pkts) == 1
            assert auth_pkts[0].op == OP_AUTH
            assert auth_pkts[0].body == auth_body.encode("utf-8")

            hb_pkts = unpack_openlive_packets(fake_ws.sent_frames[1])
            assert len(hb_pkts) == 1
            assert hb_pkts[0].op == OP_HEARTBEAT

            # Verify all 6 event types decoded properly
            by_type = {evt.event_type: evt for evt in received_events}
            assert set(by_type.keys()) == {
                EventType.DANMAKU,
                EventType.ENTER,
                EventType.GIFT,
                EventType.FOLLOW,
                EventType.SUPERCHAT,
                EventType.GUARD,
            }
            assert by_type[EventType.GIFT].value_score == pytest.approx(10.0)
            assert by_type[EventType.GIFT].gift_tier == "medium"
            assert by_type[EventType.SUPERCHAT].value_score == pytest.approx(100.0)
            assert by_type[EventType.GUARD].value_score == pytest.approx(198.0)
            assert by_type[EventType.FOLLOW].raw["openlive_cmd"] == "LIVE_OPEN_PLATFORM_LIKE"

            await adapter.stop()

            assert fake_ws.closed is True
            assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value
            assert any(path == "/v2/app/end" for path, _, _ in http_calls)

            # Ensure zero secret leakage in logs & status
            serialized = json.dumps({"status": adapter.get_status_dict(), "logs": logs}, ensure_ascii=False)
            for secret in (access_key_id, access_key_secret, id_code, "auth_token_secret"):
                assert secret not in serialized

    asyncio.run(_run())


def test_openlive_adapter_reconnects_after_ws_drop() -> None:
    async def _run() -> None:
        start_count = 0
        end_count = 0

        def _handler(request: httpx.Request) -> httpx.Response:
            nonlocal start_count, end_count
            if request.url.path == "/v2/app/start":
                start_count += 1
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "game_info": {"game_id": f"game_{start_count}"},
                            "websocket_info": {
                                "auth_body": '{"protover":3}',
                                "wss_link": ["wss://mock.reconnect.local/sub"],
                            },
                            "anchor_info": {"room_id": 667788, "uname": "重连主播"},
                        },
                    },
                )
            if request.url.path == "/v2/app/end":
                end_count += 1
                return httpx.Response(200, json={"code": 0, "data": {}})
            return httpx.Response(200, json={"code": 0, "data": {}})

        auth_reply = pack_openlive_packet({"code": 0}, OP_AUTH_REPLY, protover=PROTO_INT)
        ws1 = FakeBinaryWebSocket([auth_reply], hold_open=False)  # drops immediately after auth
        ws2 = FakeBinaryWebSocket([auth_reply], hold_open=True)   # stays connected
        ws_pool = [ws1, ws2]
        observed_states: list[str] = []

        async def _ws_connector(_url: str) -> FakeBinaryWebSocket:
            return ws_pool.pop(0) if ws_pool else FakeBinaryWebSocket([auth_reply], hold_open=True)

        cfg = BilibiliOpenLiveConfig(
            access_key_id="ak_r",
            access_key_secret="sk_r",
            app_id=999,
            id_code="id_r",
            api_base_url="https://mock.reconnect.local",
            reconnect_base_sec=0.05,
            reconnect_max_sec=0.2,
        )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
            adapter = BilibiliOpenLiveAdapter(
                cfg,
                on_status_change=lambda st: observed_states.append(st.status),
                http_client=http_client,
                ws_connector=_ws_connector,
            )
            await adapter.start()
            await _wait_until(
                lambda: start_count >= 2
                and adapter.get_status().status == DanmakuConnectionState.CONNECTED.value
            )
            assert DanmakuConnectionState.RECONNECTING.value in observed_states
            assert end_count >= 1
            await adapter.stop()
            assert end_count >= 2

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 5. DanmakuManager Lifecycle, Security & Telemetry Tests
# ---------------------------------------------------------------------------


def test_danmaku_manager_full_flow_and_zero_credential_leakage() -> None:
    async def _run() -> None:
        raw_danmaku_cfg = {
            "mode": "sandbox",
            "bilibili": {
                "connection": "web",
                "web": {"room_id": 0, "sessdata": ""},
                "openlive": {
                    "access_key_id": "",
                    "access_key_secret": "",
                    "app_id": 0,
                    "id_code": "",
                },
            },
            "events": {
                "handle_danmaku": True,
                "handle_gift": True,
                "handle_superchat": True,
                "handle_guard": True,
                "handle_follow": True,
                "handle_enter": False,
                "enter_welcome_cooldown_sec": 20,
            },
        }
        original_snapshot = copy.deepcopy(raw_danmaku_cfg)
        app_config = AppConfig(danmaku=raw_danmaku_cfg)
        hub = ConnectionHub(StageState())
        control_ws = FakeControlWebSocket()
        await hub.connect_control(control_ws)

        forwarded_events: list[StreamEvent] = []
        created_web_adapters: list[tuple[BilibiliWebConfig, FakeDanmakuAdapter]] = []
        created_ol_adapters: list[tuple[BilibiliOpenLiveConfig, FakeDanmakuAdapter]] = []

        def _web_factory(cfg: BilibiliWebConfig, *, on_event=None, on_status_change=None, on_log=None):
            adapter = FakeDanmakuAdapter(
                protocol=DanmakuProtocol.WEB.value,
                room_id=cfg.room_id,
                has_sessdata=bool(cfg.sessdata),
                on_event=on_event,
                on_status_change=on_status_change,
                on_log=on_log,
            )
            created_web_adapters.append((cfg, adapter))
            return adapter

        def _ol_factory(
            cfg: BilibiliOpenLiveConfig, *, on_event=None, on_status_change=None, on_log=None
        ):
            adapter = FakeDanmakuAdapter(
                protocol=DanmakuProtocol.OPENLIVE.value,
                room_id=778899,
                has_openlive_credentials=cfg.has_credentials(),
                on_event=on_event,
                on_status_change=on_status_change,
                on_log=on_log,
            )
            created_ol_adapters.append((cfg, adapter))
            return adapter

        manager = DanmakuManager(
            app_config,
            hub,
            on_event=lambda evt: forwarded_events.append(evt),
            web_adapter_factory=_web_factory,
            openlive_adapter_factory=_ol_factory,
        )
        await manager.initialize()

        # 1. Default sandbox mode
        st = manager.get_status_with_events()
        assert st["mode"] == "sandbox"
        assert st["protocol"] == "sandbox"
        assert st["status"] == "connected"
        assert st["received_count"] == 0
        assert st["events_config"]["handle_danmaku"] is True
        assert st["events_config"]["handle_enter"] is False
        assert st["events_config"]["enter_welcome_cooldown_sec"] == 20.0

        await manager.record_sandbox_event(
            StreamEvent(event_type=EventType.DANMAKU, username="沙盒观众", content="测试一下")
        )
        assert manager.get_status()["received_count"] == 1
        assert manager.get_status()["last_event_at"] is not None

        # 2. Connect Bilibili Web with runtime secrets
        secret_sessdata = "SECRET_SESSDATA_VALUE_ABC123"
        web_res = await manager.connect(
            mode="bilibili",
            protocol="web",
            room_id=21452505,
            sessdata=secret_sessdata,
        )
        assert web_res["ok"] is True
        assert web_res["status"]["mode"] == "bilibili"
        assert web_res["status"]["protocol"] == "web"
        assert web_res["status"]["status"] == "connected"
        assert web_res["status"]["room_id"] == 21452505
        assert web_res["status"]["has_sessdata"] is True
        assert len(created_web_adapters) == 1
        web_cfg, web_adapter = created_web_adapters[0]
        assert web_cfg.sessdata == secret_sessdata

        # 3. Emit live events (DANMAKU forwarded; ENTER filtered by handle_enter=False)
        await web_adapter.emit_test_event(
            StreamEvent(
                event_type=EventType.DANMAKU,
                user_id="u100",
                username="真实弹幕观众",
                content="你好小星！",
                platform="bilibili_web",
            )
        )
        await web_adapter.emit_test_event(
            StreamEvent(
                event_type=EventType.ENTER,
                user_id="u101",
                username="进房观众",
                content="进入了直播间",
                platform="bilibili_web",
            )
        )
        # Also test secret redaction if an adapter log accidentally includes a secret
        await web_adapter.emit_test_log(
            f"debug cookie leaked {secret_sessdata}",
            meta={"sessdata": secret_sessdata, "safe": "ok"},
        )

        assert len(forwarded_events) == 1
        assert forwarded_events[0].content == "你好小星！"
        assert manager.get_status()["received_count"] == 2

        # 4. Switch to OpenLive with missing credentials -> graceful error, web adapter stopped
        ol_err = await manager.connect(mode="bilibili", protocol="openlive")
        assert ol_err["ok"] is False
        assert web_adapter.stopped is True
        assert ol_err["status"]["mode"] == "bilibili"
        assert ol_err["status"]["protocol"] == "openlive"
        assert ol_err["status"]["status"] == "error"
        assert "access_key_id" in (ol_err["status"]["last_error"] or "")
        assert "access_key_secret" in (ol_err["status"]["last_error"] or "")
        assert "app_id" in (ol_err["status"]["last_error"] or "")
        assert "id_code" in (ol_err["status"]["last_error"] or "")

        # 5. Connect OpenLive with valid runtime credentials
        secret_ak = "SECRET_AK_ID_999"
        secret_sk = "SECRET_AK_KEY_888"
        secret_id_code = "SECRET_ID_CODE_777"
        ol_ok = await manager.connect(
            mode="bilibili",
            protocol="openlive",
            access_key_id=secret_ak,
            access_key_secret=secret_sk,
            app_id=16550099,
            id_code=secret_id_code,
        )
        assert ol_ok["ok"] is True
        assert ol_ok["status"]["mode"] == "bilibili"
        assert ol_ok["status"]["protocol"] == "openlive"
        assert ol_ok["status"]["status"] == "connected"
        assert ol_ok["status"]["has_openlive_credentials"] is True
        assert len(created_ol_adapters) == 1
        ol_cfg, ol_adapter = created_ol_adapters[0]
        assert ol_cfg.access_key_secret == secret_sk
        assert ol_cfg.id_code == secret_id_code

        await ol_adapter.emit_test_event(
            StreamEvent(
                event_type=EventType.SUPERCHAT,
                user_id="op_1",
                username="开放平台大佬",
                content="SC 测试",
                value_score=50.0,
                gift_name="SuperChat",
                gift_tier="superchat",
                platform="bilibili_openlive",
            )
        )
        assert len(forwarded_events) == 2
        assert forwarded_events[1].event_type == EventType.SUPERCHAT

        # 6. Disconnect without switching to sandbox
        disc_res = await manager.disconnect(switch_to_sandbox=False, reason="test_stop")
        assert disc_res["ok"] is True
        assert ol_adapter.stopped is True
        assert disc_res["status"]["mode"] == "bilibili"
        assert disc_res["status"]["protocol"] == "openlive"
        assert disc_res["status"]["status"] == "disconnected"

        # 7. Switch back to sandbox (both via disconnect(switch_to_sandbox=True) & hub WS hook)
        back_res = await manager.disconnect(switch_to_sandbox=True, reason="back_to_sandbox")
        assert back_res["ok"] is True
        assert back_res["status"]["mode"] == "sandbox"
        assert back_res["status"]["protocol"] == "sandbox"
        assert back_res["status"]["status"] == "connected"
        assert back_res["status"]["received_count"] == 1

        # Verify WS hub control hooks work end-to-end
        await hub.handle_control_message(
            control_ws,
            {"type": "danmaku.connect", "payload": {"mode": "bilibili", "protocol": "web"}},
        )
        assert manager.get_status()["protocol"] == "web"
        assert manager.get_status()["status"] == "connected"

        await hub.handle_control_message(
            control_ws,
            {"type": "danmaku.mode", "payload": {"mode": "sandbox"}},
        )
        assert manager.get_status()["mode"] == "sandbox"
        assert manager.get_status()["status"] == "connected"

        # 8. Close cleanly
        await manager.close()

        # 9. Verify ZERO credential leakage across status, telemetry, and all WS frames
        all_public_payload = json.dumps(
            {
                "status": manager.get_status_with_events(),
                "telemetry": hub.build_telemetry(),
                "ws_messages": control_ws.messages,
                "web_res": web_res,
                "ol_err": ol_err,
                "ol_ok": ol_ok,
                "disc_res": disc_res,
                "back_res": back_res,
            },
            ensure_ascii=False,
        )
        for secret in (secret_sessdata, secret_ak, secret_sk, secret_id_code):
            assert secret not in all_public_payload
        for forbidden_key in ("sessdata", "access_key_id", "access_key_secret", "id_code"):
            assert forbidden_key not in manager.get_status()
            assert forbidden_key not in hub.build_telemetry()["danmaku"]

        # 10. Verify original AppConfig.danmaku dict was NEVER mutated
        assert app_config.danmaku == original_snapshot

    asyncio.run(_run())


def test_danmaku_manager_initialize_bilibili_mode_handles_missing_and_valid_targets() -> None:
    async def _run() -> None:
        # Case A: bilibili web configured with room_id=0 -> stays cleanly disconnected without crash
        cfg_empty = AppConfig(
            danmaku={
                "mode": "bilibili",
                "bilibili": {"connection": "web", "web": {"room_id": 0}},
            }
        )
        hub_a = ConnectionHub(StageState())
        mgr_a = DanmakuManager(cfg_empty, hub_a)
        await mgr_a.initialize()
        st_a = mgr_a.get_status()
        assert st_a["mode"] == "bilibili"
        assert st_a["protocol"] == "web"
        assert st_a["status"] == "disconnected"
        await mgr_a.close()

        # Case B: bilibili web configured with valid room_id -> auto-connects on initialize
        cfg_valid = AppConfig(
            danmaku={
                "mode": "bilibili",
                "bilibili": {"connection": "web", "web": {"room_id": 123456}},
            }
        )
        hub_b = ConnectionHub(StageState())
        started_adapters: list[FakeDanmakuAdapter] = []

        def _web_factory(cfg: BilibiliWebConfig, *, on_event=None, on_status_change=None, on_log=None):
            ad = FakeDanmakuAdapter(
                protocol=DanmakuProtocol.WEB.value,
                room_id=cfg.room_id,
                on_event=on_event,
                on_status_change=on_status_change,
                on_log=on_log,
            )
            started_adapters.append(ad)
            return ad

        mgr_b = DanmakuManager(cfg_valid, hub_b, web_adapter_factory=_web_factory)
        await mgr_b.initialize()
        assert len(started_adapters) == 1
        assert started_adapters[0].started is True
        assert mgr_b.get_status()["status"] == "connected"
        assert mgr_b.get_status()["room_id"] == 123456
        await mgr_b.close()
        assert started_adapters[0].stopped is True

    asyncio.run(_run())


def test_danmaku_manager_real_openlive_integration_and_validation() -> None:
    async def _run() -> None:
        hub = ConnectionHub(StageState())
        control_ws = FakeControlWebSocket()
        await hub.connect_control(control_ws)

        end_called = False

        def _handler(request: httpx.Request) -> httpx.Response:
            nonlocal end_called
            if request.url.path == "/v2/app/start":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "game_info": {"game_id": "g_mgr_01"},
                            "websocket_info": {
                                "auth_body": '{"protover":3}',
                                "wss_link": ["wss://mock.mgr.local/sub"],
                            },
                            "anchor_info": {"room_id": 554433, "uname": "集成测试主播"},
                        },
                    },
                )
            if request.url.path == "/v2/app/end":
                end_called = True
            return httpx.Response(200, json={"code": 0, "data": {}})

        auth_reply = pack_openlive_packet({"code": 0}, OP_AUTH_REPLY, protover=PROTO_INT)
        dm_frame = pack_openlive_packet(
            {
                "cmd": "LIVE_OPEN_PLATFORM_DM",
                "data": {"open_id": "u_mgr", "uname": "集成弹幕", "msg": "联动成功！"},
            },
            OP_MESSAGE,
            protover=PROTO_PLAIN,
        )
        fake_ws = FakeBinaryWebSocket([auth_reply, dm_frame], hold_open=True)

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
            manager = DanmakuManager(
                AppConfig(),
                hub,
                openlive_adapter_factory=lambda cfg, *, on_event=None, on_status_change=None, on_log=None: BilibiliOpenLiveAdapter(
                    cfg,
                    on_event=on_event,
                    on_status_change=on_status_change,
                    on_log=on_log,
                    http_client=http_client,
                    ws_connector=lambda _url: fake_ws,
                ),
            )
            received: list[StreamEvent] = []
            manager.set_event_callback(lambda evt: received.append(evt))
            await manager.initialize()

            # Invalid mode / protocol / missing room_id checks
            bad_mode = await manager.connect(mode="twitch")
            assert bad_mode["ok"] is False

            bad_proto = await manager.connect(mode="bilibili", protocol="grpc")
            assert bad_proto["ok"] is False

            no_room = await manager.connect(mode="bilibili", protocol="web", room_id=0)
            assert no_room["ok"] is False
            assert no_room["status"]["status"] == "error"

            # Real BilibiliOpenLiveAdapter through DanmakuManager
            res = await manager.connect(
                mode="bilibili",
                protocol="openlive",
                access_key_id="ak_int",
                access_key_secret="sk_int_secret",
                app_id=987654,
                id_code="id_code_int",
            )
            assert res["ok"] is True

            await _wait_until(
                lambda: len(received) == 1
                and manager.get_status()["status"] == DanmakuConnectionState.CONNECTED.value
            )
            assert received[0].content == "联动成功！"
            assert manager.get_status()["room_id"] == 554433
            assert manager.get_status()["anchor_name"] == "集成测试主播"

            await manager.close()
            assert end_called is True
            assert manager.get_status()["status"] == DanmakuConnectionState.DISCONNECTED.value

            dumped = json.dumps(control_ws.messages, ensure_ascii=False)
            assert "sk_int_secret" not in dumped
            assert "id_code_int" not in dumped

    asyncio.run(_run())
