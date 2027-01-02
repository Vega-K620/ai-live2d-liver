from __future__ import annotations

import asyncio
import json
import struct
import zlib
from collections.abc import Callable
from typing import Any

import brotli
import httpx
import pytest

from app.brain.events import EventType, StreamEvent
from app.danmaku.base import (
    BilibiliWebConfig,
    DanmakuConnectionState,
    DanmakuMode,
    DanmakuProtocol,
    DanmakuStatus,
)
from app.danmaku.bilibili_web import (
    HEADER_STRUCT,
    OP_AUTH,
    OP_AUTH_REPLY,
    OP_HEARTBEAT,
    OP_HEARTBEAT_REPLY,
    OP_MESSAGE,
    PROTO_BROTLI,
    PROTO_INT32,
    PROTO_JSON,
    PROTO_ZLIB,
    BilibiliWebAdapter,
    decode_bilibili_web_command,
    pack_packet,
    unpack_packets,
)


# ---------------------------------------------------------------------------
# Helpers & Test Doubles
# ---------------------------------------------------------------------------


def _json_message_frame(payload: dict[str, Any], *, seq: int = 1) -> bytes:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return pack_packet(OP_MESSAGE, body, proto_ver=PROTO_JSON, seq=seq)


def _zlib_bundle_frame(payloads: list[dict[str, Any]], *, seq: int = 1) -> bytes:
    inner = b"".join(_json_message_frame(p, seq=idx + 1) for idx, p in enumerate(payloads))
    return pack_packet(OP_MESSAGE, zlib.compress(inner), proto_ver=PROTO_ZLIB, seq=seq)


def _brotli_bundle_frame(payloads: list[dict[str, Any]], *, seq: int = 1) -> bytes:
    inner = b"".join(_json_message_frame(p, seq=idx + 1) for idx, p in enumerate(payloads))
    return pack_packet(OP_MESSAGE, brotli.compress(inner), proto_ver=PROTO_BROTLI, seq=seq)


def _auth_reply_frame(code: int = 0) -> bytes:
    body = json.dumps({"code": code}).encode("utf-8")
    return pack_packet(OP_AUTH_REPLY, body, proto_ver=PROTO_INT32, seq=1)


def _heartbeat_reply_frame(popularity: int) -> bytes:
    body = struct.pack(">I", popularity)
    return pack_packet(OP_HEARTBEAT_REPLY, body, proto_ver=PROTO_INT32, seq=1)


class FakeWebSocket:
    """Async controllable WebSocket double supporting send/recv/close and context manager."""

    def __init__(self, initial_frames: list[bytes | Exception] | None = None) -> None:
        self.sent: list[bytes] = []
        self.closed: bool = False
        self._queue: asyncio.Queue[bytes | Exception] = asyncio.Queue()
        self._sent_event = asyncio.Event()
        for item in initial_frames or []:
            self._queue.put_nowait(item)

    async def __aenter__(self) -> FakeWebSocket:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    def push(self, item: bytes | Exception) -> None:
        self._queue.put_nowait(item)

    async def send(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionError("WebSocket already closed")
        self.sent.append(data)
        self._sent_event.set()

    async def recv(self) -> bytes:
        item = await self._queue.get()
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self) -> None:
        self.closed = True

    async def wait_sent(self, count: int, timeout: float = 2.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while len(self.sent) < count:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise AssertionError(
                    f"Timed out waiting for {count} sent frames; got {len(self.sent)}"
                )
            self._sent_event.clear()
            try:
                await asyncio.wait_for(self._sent_event.wait(), timeout=min(remaining, 0.05))
            except TimeoutError:
                pass


async def _wait_until(
    predicate: Callable[[], bool],
    *,
    timeout: float = 2.0,
    interval: float = 0.01,
    desc: str = "condition",
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"Timed out waiting for {desc}")
        await asyncio.sleep(interval)


def _make_mock_http_client(
    *,
    real_room_id: int = 22637261,
    room_title: str = "小星的极客科普实验室",
    token: str = "mock-danmu-token-xyz",
    host_list: list[dict[str, Any]] | None = None,
    recorded_requests: list[httpx.Request] | None = None,
) -> httpx.AsyncClient:
    hosts = (
        [{"host": "comet-1.live.example", "wss_port": 443, "ws_port": 2244}]
        if host_list is None
        else host_list
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if recorded_requests is not None:
            recorded_requests.append(request)
        path = request.url.path
        if path.endswith("/room/v1/Room/get_info"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "uid": 999888,
                        "room_id": real_room_id,
                        "title": room_title,
                    },
                },
            )
        if path.endswith("/xlive/web-room/v1/index/getDanmuInfo"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "0",
                    "data": {
                        "token": token,
                        "host_list": hosts,
                    },
                },
            )
        return httpx.Response(404, json={"code": -404, "message": "not found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# 1. Binary Packet Framing & Compression Tests
# ---------------------------------------------------------------------------


def test_pack_and_unpack_proto_json() -> None:
    payload = {"cmd": "DANMU_MSG", "info": [[], "hello world", [1, "tester"]]}
    raw = _json_message_frame(payload, seq=7)

    total_len, header_len, proto_ver, op, seq = HEADER_STRUCT.unpack_from(raw, 0)
    assert header_len == 16
    assert total_len == len(raw)
    assert proto_ver == PROTO_JSON
    assert op == OP_MESSAGE
    assert seq == 7

    packets = unpack_packets(raw)
    assert len(packets) == 1
    assert packets[0]["operation"] == OP_MESSAGE
    assert packets[0]["proto_ver"] == PROTO_JSON
    assert packets[0]["seq"] == 7
    assert packets[0]["body"] == payload


def test_pack_and_unpack_zlib_bundle() -> None:
    msg1 = {"cmd": "DANMU_MSG", "info": [[], "第一条弹幕", [101, "观众A"]]}
    msg2 = {"cmd": "DANMU_MSG", "info": [[], "第二条弹幕", [102, "观众B"]]}
    bundled = _zlib_bundle_frame([msg1, msg2])

    packets = unpack_packets(bundled)
    assert len(packets) == 2
    assert packets[0]["operation"] == OP_MESSAGE
    assert packets[0]["body"] == msg1
    assert packets[1]["body"] == msg2


def test_pack_and_unpack_brotli_bundle() -> None:
    msg1 = {"cmd": "SUPER_CHAT_MESSAGE", "data": {"uid": 1, "message": "SC测试", "price": 30}}
    msg2 = {"cmd": "GUARD_BUY", "data": {"uid": 2, "username": "舰长", "guard_level": 3}}
    msg3 = {"cmd": "INTERACT_WORD", "data": {"uid": 3, "uname": "路人", "msg_type": 1}}
    bundled = _brotli_bundle_frame([msg1, msg2, msg3])

    packets = unpack_packets(bundled)
    assert len(packets) == 3
    assert [pkt["body"] for pkt in packets] == [msg1, msg2, msg3]


def test_unpack_heartbeat_reply_and_auth_reply() -> None:
    hb = _heartbeat_reply_frame(987654)
    auth = _auth_reply_frame(0)
    empty_auth = pack_packet(OP_AUTH_REPLY, b"", proto_ver=PROTO_INT32, seq=2)

    packets = unpack_packets(hb + auth + empty_auth)
    assert len(packets) == 3
    assert packets[0]["operation"] == OP_HEARTBEAT_REPLY
    assert packets[0]["popularity"] == 987654
    assert packets[0]["body"] == 987654
    assert packets[1]["operation"] == OP_AUTH_REPLY
    assert packets[1]["body"] == {"code": 0}
    assert packets[2]["operation"] == OP_AUTH_REPLY
    assert packets[2]["body"] == {"code": 0}


def test_unpack_malformed_and_truncated_payloads_resilience() -> None:
    # Empty & short frames
    assert unpack_packets(b"") == []
    assert unpack_packets(b"\x00\x01\x02") == []
    assert unpack_packets(None) == []  # type: ignore[arg-type]

    # Truncated packet (declared length > actual)
    truncated = HEADER_STRUCT.pack(100, 16, PROTO_JSON, OP_MESSAGE, 1) + b'{"cmd":"DANMU_MSG"}'
    assert unpack_packets(truncated) == []

    # Invalid header_len (<16) and packet_len (<header_len)
    bad_header = HEADER_STRUCT.pack(20, 8, PROTO_JSON, OP_MESSAGE, 1) + b"abcd"
    assert unpack_packets(bad_header) == []
    bad_len = HEADER_STRUCT.pack(10, 16, PROTO_JSON, OP_MESSAGE, 1)
    assert unpack_packets(bad_len) == []

    # Corrupted zlib & brotli payloads
    bad_zlib = pack_packet(OP_MESSAGE, b"not-valid-zlib-data", proto_ver=PROTO_ZLIB)
    bad_brotli = pack_packet(OP_MESSAGE, b"not-valid-brotli-data", proto_ver=PROTO_BROTLI)
    bad_json = pack_packet(OP_MESSAGE, b"{invalid json", proto_ver=PROTO_JSON)
    bad_utf8 = pack_packet(OP_MESSAGE, b"\xff\xfe\xfd", proto_ver=PROTO_JSON)
    short_hb = pack_packet(OP_HEARTBEAT_REPLY, b"\x01\x02", proto_ver=PROTO_INT32)
    good_msg = _json_message_frame({"cmd": "DANMU_MSG", "info": [[], "ok", [1, "u"]]})

    # Good frame survives alongside malformed frames
    res = unpack_packets(bad_zlib + bad_brotli + bad_json + bad_utf8 + short_hb + good_msg)
    assert len(res) == 2
    assert res[0]["operation"] == OP_HEARTBEAT_REPLY
    assert res[0]["popularity"] == 0
    assert res[1]["operation"] == OP_MESSAGE
    assert res[1]["body"]["cmd"] == "DANMU_MSG"


# ---------------------------------------------------------------------------
# 2. Pure Event Decoder Tests (All 6 Event Types)
# ---------------------------------------------------------------------------


def test_decode_danmu_msg_with_suffix_and_ms_timestamp() -> None:
    payload = {
        "cmd": "DANMU_MSG:4:0:2:2:2:0",
        "info": [
            [0, 1, 25, 16777215, 1710000000500],
            "主播讲讲 KV Cache 吧！",
            [123456, "极客观众", 0, 0, 0],
        ],
    }
    ev = decode_bilibili_web_command(payload)
    assert ev is not None
    assert ev.event_type == EventType.DANMAKU
    assert ev.platform == "bilibili_web"
    assert ev.user_id == "123456"
    assert ev.username == "极客观众"
    assert ev.content == "主播讲讲 KV Cache 吧！"
    assert ev.timestamp == pytest.approx(1710000000.5)
    assert ev.raw == payload


def test_decode_send_gift_gold_silver_and_price_fallback() -> None:
    gold_payload = {
        "cmd": "SEND_GIFT",
        "data": {
            "uid": 2001,
            "uname": "量子大佬",
            "giftName": "摩天大楼",
            "num": 2,
            "coin_type": "gold",
            "total_coin": 120000,
            "timestamp": 1710000100,
        },
    }
    ev_gold = decode_bilibili_web_command(gold_payload)
    assert ev_gold is not None
    assert ev_gold.event_type == EventType.GIFT
    assert ev_gold.platform == "bilibili_web"
    assert ev_gold.user_id == "2001"
    assert ev_gold.username == "量子大佬"
    assert ev_gold.gift_name == "摩天大楼"
    assert ev_gold.gift_count == 2
    assert ev_gold.value_score == pytest.approx(120.0)
    assert ev_gold.gift_tier == "large"
    assert ev_gold.content == "赠送了 摩天大楼 x2"
    assert ev_gold.raw == gold_payload

    # Price * num fallback when total_coin is omitted
    fallback_payload = {
        "cmd": "SEND_GIFT",
        "data": {
            "uid": 2002,
            "uname": "充电党",
            "giftName": "电池",
            "num": 5,
            "coin_type": "gold",
            "price": 3000,
        },
    }
    ev_fb = decode_bilibili_web_command(fallback_payload)
    assert ev_fb is not None
    assert ev_fb.value_score == pytest.approx(15.0)
    assert ev_fb.gift_tier == "medium"

    # Silver gift -> 0 CNY, small tier
    silver_payload = {
        "cmd": "SEND_GIFT",
        "data": {
            "uid": 2003,
            "uname": "白嫖怪",
            "giftName": "辣条",
            "num": 10,
            "coin_type": "silver",
            "total_coin": 10000,
        },
    }
    ev_silver = decode_bilibili_web_command(silver_payload)
    assert ev_silver is not None
    assert ev_silver.value_score == 0.0
    assert ev_silver.gift_tier == "small"
    assert ev_silver.content == "赠送了 辣条 x10"


def test_decode_combo_send() -> None:
    payload = {
        "cmd": "COMBO_SEND",
        "data": {
            "uid": 3001,
            "uname": "连击侠",
            "gift_name": "小花花",
            "combo_num": 15,
            "combo_total_coin": 15000,
            "coin_type": "gold",
            "timestamp": 1710000200,
        },
    }
    ev = decode_bilibili_web_command(payload)
    assert ev is not None
    assert ev.event_type == EventType.GIFT
    assert ev.platform == "bilibili_web"
    assert ev.user_id == "3001"
    assert ev.username == "连击侠"
    assert ev.gift_name == "小花花"
    assert ev.gift_count == 15
    assert ev.value_score == pytest.approx(15.0)
    assert ev.gift_tier == "medium"
    assert ev.content == "连击赠送了 小花花 x15"
    assert ev.raw == payload

    # Fallback to total_num and silver coin_type
    silver_combo = {
        "cmd": "COMBO_SEND",
        "data": {
            "uid": 3002,
            "uname": "银瓜子连击",
            "gift_name": "小心心",
            "total_num": 6,
            "combo_total_coin": 6000,
            "coin_type": "silver",
        },
    }
    ev_sc = decode_bilibili_web_command(silver_combo)
    assert ev_sc is not None
    assert ev_sc.gift_count == 6
    assert ev_sc.value_score == 0.0
    assert ev_sc.gift_tier == "small"

    # Real Bilibili COMBO_SEND often omits coin_type for gold gifts
    no_coin_type_combo = {
        "cmd": "COMBO_SEND",
        "data": {
            "uid": 3003,
            "uname": "省略币种连击",
            "gift_name": "火箭",
            "combo_num": 1,
            "combo_total_coin": 120000,
        },
    }
    ev_nct = decode_bilibili_web_command(no_coin_type_combo)
    assert ev_nct is not None
    assert ev_nct.value_score == pytest.approx(120.0)
    assert ev_nct.gift_tier == "large"


def test_decode_super_chat_message() -> None:
    payload = {
        "cmd": "SUPER_CHAT_MESSAGE",
        "data": {
            "uid": 4001,
            "user_info": {"uname": "硬核观众"},
            "message": "能用白板画一下 FlashAttention 吗？",
            "price": 50,
            "ts": 1710000300,
        },
    }
    ev = decode_bilibili_web_command(payload)
    assert ev is not None
    assert ev.event_type == EventType.SUPERCHAT
    assert ev.platform == "bilibili_web"
    assert ev.user_id == "4001"
    assert ev.username == "硬核观众"
    assert ev.content == "能用白板画一下 FlashAttention 吗？"
    assert ev.value_score == pytest.approx(50.0)
    assert ev.gift_name == "SuperChat"
    assert ev.gift_tier == "superchat"
    assert ev.raw == payload


def test_decode_guard_buy_price_and_fallback() -> None:
    payload = {
        "cmd": "GUARD_BUY",
        "data": {
            "uid": 5001,
            "username": "星海舰长",
            "guard_level": 3,
            "gift_name": "舰长",
            "num": 1,
            "price": 198000,
            "start_time": 1710000400,
        },
    }
    ev = decode_bilibili_web_command(payload)
    assert ev is not None
    assert ev.event_type == EventType.GUARD
    assert ev.platform == "bilibili_web"
    assert ev.user_id == "5001"
    assert ev.username == "星海舰长"
    assert ev.gift_name == "舰长"
    assert ev.gift_count == 1
    assert ev.value_score == pytest.approx(198.0)
    assert ev.gift_tier == "guard"
    assert ev.content == "开通了 舰长 x1"
    assert ev.raw == payload

    # Fallback when gift_name and price are absent
    fallback_payload = {
        "cmd": "GUARD_BUY",
        "data": {
            "uid": 5002,
            "username": "超级提督",
            "guard_level": 2,
            "num": 2,
        },
    }
    ev_fb = decode_bilibili_web_command(fallback_payload)
    assert ev_fb is not None
    assert ev_fb.gift_name == "提督"
    assert ev_fb.value_score == pytest.approx(3996.0)
    assert ev_fb.gift_tier == "guard"
    assert ev_fb.content == "开通了 提督 x2"


def test_decode_interact_word_and_unknown_cmds() -> None:
    enter_payload = {
        "cmd": "INTERACT_WORD",
        "data": {"uid": 6001, "uname": "新观众", "msg_type": 1, "timestamp": 1710000500},
    }
    ev_enter = decode_bilibili_web_command(enter_payload)
    assert ev_enter is not None
    assert ev_enter.event_type == EventType.ENTER
    assert ev_enter.platform == "bilibili_web"
    assert ev_enter.user_id == "6001"
    assert ev_enter.username == "新观众"
    assert ev_enter.content == "进入了直播间"
    assert ev_enter.raw == enter_payload

    follow_payload = {
        "cmd": "INTERACT_WORD",
        "data": {"uid": 6002, "uname": "关注观众", "msg_type": 2, "timestamp": 1710000501},
    }
    ev_follow = decode_bilibili_web_command(follow_payload)
    assert ev_follow is not None
    assert ev_follow.event_type == EventType.FOLLOW
    assert ev_follow.content == "关注了直播间"

    # Non-enter/follow msg_type and unknown cmd return None
    assert decode_bilibili_web_command({"cmd": "INTERACT_WORD", "data": {"msg_type": 3}}) is None
    assert decode_bilibili_web_command({"cmd": "ONLINE_RANK_COUNT", "data": {"count": 42}}) is None
    assert decode_bilibili_web_command({}) is None
    assert decode_bilibili_web_command("bad") is None  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Full Async Adapter Lifecycle Tests
# ---------------------------------------------------------------------------


def test_invalid_room_id_sets_error_gracefully() -> None:
    async def scenario() -> None:
        statuses: list[DanmakuStatus] = []
        http_called = False
        ws_called = False

        def fail_handler(request: httpx.Request) -> httpx.Response:
            nonlocal http_called
            http_called = True
            return httpx.Response(500)

        def fail_ws(url: str) -> Any:
            nonlocal ws_called
            ws_called = True
            raise AssertionError("ws_connector should not be called")

        client = httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))
        try:
            adapter = BilibiliWebAdapter(
                BilibiliWebConfig(room_id=0),
                on_status_change=statuses.append,
                http_client=client,
                ws_connector=fail_ws,
            )
            assert adapter.mode == DanmakuMode.BILIBILI.value
            assert adapter.protocol == DanmakuProtocol.WEB.value

            await adapter.start()
            status = adapter.get_status()
            assert status.status == DanmakuConnectionState.ERROR.value
            assert status.last_error is not None and "room_id" in status.last_error
            assert not adapter.is_running
            assert not http_called
            assert not ws_called
            assert statuses and statuses[-1].status == DanmakuConnectionState.ERROR.value

            await adapter.stop()
            assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value
            assert not client.is_closed
        finally:
            await client.aclose()

    asyncio.run(scenario())


def test_full_lifecycle_auth_heartbeat_zlib_and_brotli_events() -> None:
    async def scenario() -> None:
        secret_sessdata = "super_secret_sessdata_value_999"
        requests_seen: list[httpx.Request] = []
        ws_urls_seen: list[str] = []
        events: list[StreamEvent] = []
        statuses: list[DanmakuStatus] = []
        logs: list[tuple[str, str, dict[str, Any] | None]] = []

        zlib_frame = _zlib_bundle_frame(
            [
                {
                    "cmd": "DANMU_MSG:4:0:2:2:2:0",
                    "info": [[0, 1, 25, 0, 1710001000000], "zlib 弹幕测试", [1001, "观众甲"]],
                },
                {
                    "cmd": "SEND_GIFT",
                    "data": {
                        "uid": 1002,
                        "uname": "观众乙",
                        "giftName": "小花花",
                        "num": 2,
                        "coin_type": "gold",
                        "total_coin": 2000,
                    },
                },
            ]
        )
        brotli_frame = _brotli_bundle_frame(
            [
                {
                    "cmd": "SUPER_CHAT_MESSAGE",
                    "data": {
                        "uid": 1003,
                        "user_info": {"uname": "SC观众"},
                        "message": "brotli SC测试",
                        "price": 100,
                    },
                },
                {
                    "cmd": "GUARD_BUY",
                    "data": {
                        "uid": 1004,
                        "username": "新舰长",
                        "guard_level": 3,
                        "num": 1,
                        "price": 198000,
                    },
                },
                {
                    "cmd": "INTERACT_WORD",
                    "data": {"uid": 1005, "uname": "关注观众", "msg_type": 2},
                },
            ]
        )

        fake_ws = FakeWebSocket(
            [
                _auth_reply_frame(0),
                _heartbeat_reply_frame(43210),
                zlib_frame,
                brotli_frame,
            ]
        )

        def ws_connector(url: str) -> FakeWebSocket:
            ws_urls_seen.append(url)
            return fake_ws

        client = _make_mock_http_client(
            real_room_id=22637261,
            room_title="极客科普直播间",
            token="tok_abc_123",
            host_list=[{"host": "tx-live.chat.example", "wss_port": 443}],
            recorded_requests=requests_seen,
        )

        try:
            adapter = BilibiliWebAdapter(
                BilibiliWebConfig(
                    room_id=7777,
                    sessdata=secret_sessdata,
                    heartbeat_interval_sec=1.0,
                    reconnect_base_sec=0.05,
                ),
                on_event=events.append,
                on_status_change=statuses.append,
                on_log=lambda lvl, msg, meta: logs.append((lvl, msg, meta)),
                http_client=client,
                ws_connector=ws_connector,
            )

            await adapter.start()
            await _wait_until(lambda: len(events) >= 5, desc="5 decoded events")
            await fake_ws.wait_sent(2)  # auth + first heartbeat

            # Verify HTTP calls & headers
            assert len(requests_seen) == 2
            assert "room_id=7777" in str(requests_seen[0].url)
            assert "id=22637261" in str(requests_seen[1].url)
            assert "type=0" in str(requests_seen[1].url)
            assert requests_seen[1].headers.get("cookie") == f"SESSDATA={secret_sessdata}"
            assert "Mozilla/5.0" in (requests_seen[1].headers.get("user-agent") or "")
            assert "live.bilibili.com" in (requests_seen[1].headers.get("referer") or "")

            # Verify WS URL
            assert ws_urls_seen == ["wss://tx-live.chat.example:443/sub"]

            # Verify Auth packet (op=7, proto_ver=1)
            auth_raw = fake_ws.sent[0]
            _, _, auth_proto, auth_op, _ = HEADER_STRUCT.unpack_from(auth_raw, 0)
            assert auth_op == OP_AUTH
            assert auth_proto == PROTO_INT32
            auth_body = json.loads(auth_raw[16:].decode("utf-8"))
            assert auth_body == {
                "uid": 0,
                "roomid": 22637261,
                "protover": PROTO_BROTLI,
                "platform": "web",
                "type": 2,
                "key": "tok_abc_123",
            }

            # Verify Heartbeat packet (op=2, b"[object Object]")
            hb_raw = fake_ws.sent[1]
            _, _, hb_proto, hb_op, _ = HEADER_STRUCT.unpack_from(hb_raw, 0)
            assert hb_op == OP_HEARTBEAT
            assert hb_proto == PROTO_INT32
            assert hb_raw[16:] == b"[object Object]"

            # Verify events
            assert [e.event_type for e in events] == [
                EventType.DANMAKU,
                EventType.GIFT,
                EventType.SUPERCHAT,
                EventType.GUARD,
                EventType.FOLLOW,
            ]
            assert all(e.platform == "bilibili_web" for e in events)
            assert events[0].content == "zlib 弹幕测试"
            assert events[2].content == "brotli SC测试"

            # Verify telemetry status & secret non-leakage
            st = adapter.get_status()
            assert st.status == DanmakuConnectionState.CONNECTED.value
            assert st.room_id == 7777
            assert st.real_room_id == 22637261
            assert st.room_title == "极客科普直播间"
            assert st.received_count == 5
            assert st.last_event_at is not None and st.last_event_at > 0
            assert st.connected_at is not None and st.connected_at > 0
            assert st.has_sessdata is True

            serialized_status = json.dumps(adapter.get_status_dict(), ensure_ascii=False)
            assert secret_sessdata not in serialized_status
            for _, msg, meta in logs:
                assert secret_sessdata not in msg
                assert secret_sessdata not in json.dumps(meta or {}, ensure_ascii=False)

            # Stop cleans up WS & transitions to disconnected without closing injected http_client
            await adapter.stop()
            assert fake_ws.closed is True
            assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value
            assert not client.is_closed
        finally:
            await client.aclose()

    asyncio.run(scenario())


def test_disconnect_triggers_reconnecting_and_recovers_to_connected() -> None:
    async def scenario() -> None:
        events: list[StreamEvent] = []
        state_history: list[str] = []
        reconnect_snapshots: list[DanmakuStatus] = []

        ws1 = FakeWebSocket(
            [
                _auth_reply_frame(0),
                _json_message_frame(
                    {"cmd": "DANMU_MSG", "info": [[0, 1, 25, 0, 1710002000], "断线前弹幕", [1, "A"]]}
                ),
            ]
        )
        ws2 = FakeWebSocket(
            [
                _auth_reply_frame(0),
                _json_message_frame(
                    {"cmd": "DANMU_MSG", "info": [[0, 1, 25, 0, 1710002005], "重连后弹幕", [2, "B"]]}
                ),
            ]
        )
        connections = [ws1, ws2]
        connect_count = 0

        async def ws_connector(url: str) -> FakeWebSocket:
            nonlocal connect_count
            idx = connect_count
            connect_count += 1
            return connections[min(idx, len(connections) - 1)]

        def on_status(status: DanmakuStatus) -> None:
            state_history.append(status.status)
            if status.status == DanmakuConnectionState.RECONNECTING.value:
                reconnect_snapshots.append(status)

        client = _make_mock_http_client(real_room_id=54321, room_title="重连测试间")
        try:
            adapter = BilibiliWebAdapter(
                BilibiliWebConfig(
                    room_id=54321,
                    sessdata="secret_should_not_leak",
                    heartbeat_interval_sec=5.0,
                    reconnect_base_sec=0.05,
                    reconnect_max_sec=0.2,
                ),
                on_event=events.append,
                on_status_change=on_status,
                http_client=client,
                ws_connector=ws_connector,
            )

            await adapter.start()
            await _wait_until(lambda: len(events) == 1, desc="first event before drop")
            assert adapter.get_status().status == DanmakuConnectionState.CONNECTED.value

            # Trigger abrupt disconnect on first WS (include secret in exception to test redaction)
            ws1.push(ConnectionError("socket reset secret_should_not_leak"))

            await _wait_until(lambda: len(events) == 2, desc="second event after reconnect")
            assert connect_count >= 2
            assert reconnect_snapshots, "Expected at least one reconnecting status update"
            assert reconnect_snapshots[0].reconnect_attempts == 1
            assert reconnect_snapshots[0].last_error is not None
            assert "secret_should_not_leak" not in reconnect_snapshots[0].last_error

            recovered = adapter.get_status()
            assert recovered.status == DanmakuConnectionState.CONNECTED.value
            assert recovered.reconnect_attempts == 0
            assert recovered.last_error is None
            assert recovered.received_count == 2
            assert [e.content for e in events] == ["断线前弹幕", "重连后弹幕"]
            assert DanmakuConnectionState.CONNECTING.value in state_history
            assert DanmakuConnectionState.RECONNECTING.value in state_history

            await adapter.stop()
            assert ws1.closed is True
            assert ws2.closed is True
            assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value
        finally:
            await client.aclose()

    asyncio.run(scenario())


def test_fallback_ws_url_and_auth_error_retry() -> None:
    async def scenario() -> None:
        ws_urls: list[str] = []
        ws_bad_auth = FakeWebSocket([_auth_reply_frame(-101)])
        ws_ok = FakeWebSocket([_auth_reply_frame(0)])
        sockets = [ws_bad_auth, ws_ok]

        def ws_connector(url: str) -> FakeWebSocket:
            ws_urls.append(url)
            return sockets[min(len(ws_urls) - 1, len(sockets) - 1)]

        client = _make_mock_http_client(
            real_room_id=10086,
            room_title="兜底主机测试",
            host_list=[],
        )
        try:
            adapter = BilibiliWebAdapter(
                BilibiliWebConfig(
                    room_id=10086,
                    reconnect_base_sec=0.05,
                    reconnect_max_sec=0.1,
                ),
                http_client=client,
                ws_connector=ws_connector,
            )

            await adapter.start()
            await _wait_until(
                lambda: adapter.get_status().status == DanmakuConnectionState.CONNECTED.value,
                desc="connected after auth retry",
            )
            assert ws_urls[0] == "wss://broadcastlv.chat.bilibili.com/sub"
            assert len(ws_urls) >= 2

            await adapter.stop()
            assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value
        finally:
            await client.aclose()

    asyncio.run(scenario())


def test_owned_http_client_closed_on_stop() -> None:
    async def scenario() -> None:
        adapter = BilibiliWebAdapter(BilibiliWebConfig(room_id=12345))
        owned = adapter._get_http_client()
        assert not owned.is_closed
        await adapter.stop()
        assert owned.is_closed
        assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value

    asyncio.run(scenario())


def test_exponential_backoff_and_interruptible_stop() -> None:
    async def scenario() -> None:
        backoff_metas: list[dict[str, Any]] = []

        def failing_ws(url: str) -> Any:
            raise OSError("temporary network outage")

        def on_log(level: str, msg: str, meta: dict[str, Any] | None) -> None:
            if meta and "delay_sec" in meta:
                backoff_metas.append(meta)

        client = _make_mock_http_client(real_room_id=88888)
        try:
            adapter = BilibiliWebAdapter(
                BilibiliWebConfig(
                    room_id=88888,
                    reconnect_base_sec=0.05,
                    reconnect_max_sec=0.15,
                ),
                on_log=on_log,
                http_client=client,
                ws_connector=failing_ws,
            )
            await adapter.start()
            await _wait_until(lambda: len(backoff_metas) >= 3, desc="3 exponential backoff retries")

            assert [m["attempt"] for m in backoff_metas[:3]] == [1, 2, 3]
            assert backoff_metas[0]["delay_sec"] == pytest.approx(0.05)
            assert backoff_metas[1]["delay_sec"] == pytest.approx(0.10)
            assert backoff_metas[2]["delay_sec"] == pytest.approx(0.15)  # clamped to reconnect_max_sec

            # Now test immediate stop during a long backoff
            await adapter.stop()
            assert adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value

            long_adapter = BilibiliWebAdapter(
                BilibiliWebConfig(
                    room_id=88888,
                    reconnect_base_sec=30.0,
                    reconnect_max_sec=60.0,
                ),
                http_client=client,
                ws_connector=failing_ws,
            )
            await long_adapter.start()
            await _wait_until(
                lambda: long_adapter.get_status().status == DanmakuConnectionState.RECONNECTING.value,
                desc="reconnecting state before interruptible stop",
            )
            t0 = asyncio.get_running_loop().time()
            await long_adapter.stop()
            elapsed = asyncio.get_running_loop().time() - t0
            assert elapsed < 0.5
            assert long_adapter.get_status().status == DanmakuConnectionState.DISCONNECTED.value
        finally:
            await client.aclose()

    asyncio.run(scenario())
