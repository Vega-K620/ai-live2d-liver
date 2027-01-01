from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.brain.events import VALID_LLM_SLOTS

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS viewers (
    uid TEXT PRIMARY KEY,
    username TEXT,
    platform TEXT,
    traits_json TEXT,
    notes TEXT,
    interaction_count INTEGER,
    last_seen_at TEXT
);

CREATE TABLE IF NOT EXISTS stream_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT,
    ended_at TEXT,
    title TEXT,
    summary TEXT,
    highlights_json TEXT
);

CREATE TABLE IF NOT EXISTS interaction_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    event_type TEXT,
    user TEXT,
    content TEXT,
    ai_reply TEXT,
    blocked INTEGER,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS budget_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot TEXT,
    tokens_est INTEGER,
    created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_viewers_last_seen
    ON viewers(last_seen_at DESC);

CREATE INDEX IF NOT EXISTS idx_interaction_logs_session_id
    ON interaction_logs(session_id, id DESC);

CREATE INDEX IF NOT EXISTS idx_interaction_logs_created_at
    ON interaction_logs(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_budget_events_created_at
    ON budget_events(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_budget_events_slot_created
    ON budget_events(slot, created_at DESC);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _parse_iso_to_timestamp(raw: str | None) -> float | None:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return None


def _safe_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed if str(item).strip()]
        return []
    except (ValueError, TypeError):
        return []


def _truncate(text: str, max_len: int) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)] + "…"


class MemoryStore:
    """Async SQLite persistence layer for viewers, sessions, interaction logs, and budget events."""

    def __init__(self, db_path: Path | str, *, short_term_turns: int = 24) -> None:
        raw_path = str(db_path).strip()
        self._is_memory = raw_path == ":memory:"
        self.db_path = Path(raw_path) if not self._is_memory else Path(":memory:")
        self._db_target = ":memory:" if self._is_memory else str(self.db_path)
        self.short_term_turns = max(1, int(short_term_turns))

        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._initialized = False
        self._viewer_count: int = 0

    @property
    def viewer_count(self) -> int:
        return self._viewer_count

    def _initialize_locked(self) -> sqlite3.Connection:
        if self._conn is None:
            if not self._is_memory:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._db_target, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.executescript(_SCHEMA_SQL)
            conn.commit()
            self._conn = conn
            self._initialized = True
        elif not self._initialized:
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()
            self._initialized = True

        row = self._conn.execute("SELECT COUNT(*) AS cnt FROM viewers").fetchone()
        self._viewer_count = int(row["cnt"]) if row is not None else 0
        return self._conn

    def _ensure_conn_locked(self) -> sqlite3.Connection:
        if self._conn is None or not self._initialized:
            return self._initialize_locked()
        return self._conn

    def _initialize_sync(self) -> None:
        with self._lock:
            self._initialize_locked()

    async def initialize(self) -> None:
        await asyncio.to_thread(self._initialize_sync)

    def _close_sync(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
                    self._initialized = False

    async def close(self) -> None:
        await asyncio.to_thread(self._close_sync)

    # ------------------------------------------------------------------
    # Stream Sessions
    # ------------------------------------------------------------------

    def _start_session_sync(self, title: str) -> int:
        clean_title = str(title or "").strip() or "AI Live2D 极客科普直播"
        now_iso = _utc_now_iso()
        with self._lock:
            conn = self._ensure_conn_locked()
            cur = conn.execute(
                """
                INSERT INTO stream_sessions (started_at, ended_at, title, summary, highlights_json)
                VALUES (?, NULL, ?, '', '[]')
                """,
                (now_iso, clean_title),
            )
            conn.commit()
            return int(cur.lastrowid)

    async def start_session(self, title: str = "AI Live2D 极客科普直播") -> int:
        return await asyncio.to_thread(self._start_session_sync, title)

    def _end_session_sync(
        self,
        session_id: int,
        summary: str,
        highlights: list[str] | None,
    ) -> None:
        now_iso = _utc_now_iso()
        clean_summary = str(summary or "").strip()
        with self._lock:
            conn = self._ensure_conn_locked()
            existing = conn.execute(
                "SELECT summary, highlights_json FROM stream_sessions WHERE id = ?",
                (int(session_id),),
            ).fetchone()
            if existing is None:
                return
            final_summary = clean_summary if clean_summary else str(existing["summary"] or "")
            if highlights is not None:
                cleaned_hl = [str(item).strip() for item in highlights if str(item).strip()]
                final_hl_json = json.dumps(cleaned_hl, ensure_ascii=False)
            else:
                final_hl_json = str(existing["highlights_json"] or "[]")

            conn.execute(
                """
                UPDATE stream_sessions
                SET ended_at = ?, summary = ?, highlights_json = ?
                WHERE id = ?
                """,
                (now_iso, final_summary, final_hl_json, int(session_id)),
            )
            conn.commit()

    async def end_session(
        self,
        session_id: int,
        *,
        summary: str = "",
        highlights: list[str] | None = None,
    ) -> None:
        await asyncio.to_thread(self._end_session_sync, session_id, summary, highlights)

    def _update_session_summary_sync(
        self,
        session_id: int,
        summary: str,
        highlights: list[str] | None,
    ) -> None:
        clean_summary = str(summary or "").strip()
        with self._lock:
            conn = self._ensure_conn_locked()
            if highlights is not None:
                cleaned_hl = [str(item).strip() for item in highlights if str(item).strip()]
                hl_json = json.dumps(cleaned_hl, ensure_ascii=False)
                conn.execute(
                    """
                    UPDATE stream_sessions
                    SET summary = ?, highlights_json = ?
                    WHERE id = ?
                    """,
                    (clean_summary, hl_json, int(session_id)),
                )
            else:
                conn.execute(
                    """
                    UPDATE stream_sessions
                    SET summary = ?
                    WHERE id = ?
                    """,
                    (clean_summary, int(session_id)),
                )
            conn.commit()

    async def update_session_summary(
        self,
        session_id: int,
        *,
        summary: str,
        highlights: list[str] | None = None,
    ) -> None:
        await asyncio.to_thread(self._update_session_summary_sync, session_id, summary, highlights)

    def _get_recent_sessions_sync(self, limit: int) -> list[dict[str, Any]]:
        clamped = int(limit)
        if clamped <= 0:
            return []
        with self._lock:
            conn = self._ensure_conn_locked()
            rows = conn.execute(
                """
                SELECT id, started_at, ended_at, title, summary, highlights_json
                FROM stream_sessions
                ORDER BY id DESC
                LIMIT ?
                """,
                (clamped,),
            ).fetchall()
            return [
                {
                    "id": int(row["id"]),
                    "started_at": row["started_at"],
                    "ended_at": row["ended_at"],
                    "title": str(row["title"] or ""),
                    "summary": str(row["summary"] or ""),
                    "highlights": _safe_json_list(row["highlights_json"]),
                }
                for row in rows
            ]

    async def get_recent_sessions(self, limit: int = 3) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._get_recent_sessions_sync, limit)

    # ------------------------------------------------------------------
    # Viewers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_viewer(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "uid": str(row["uid"]),
            "username": str(row["username"] or ""),
            "platform": str(row["platform"] or "sandbox"),
            "traits": _safe_json_dict(row["traits_json"]),
            "notes": str(row["notes"] or ""),
            "interaction_count": int(row["interaction_count"] or 0),
            "last_seen_at": row["last_seen_at"],
        }

    def _upsert_viewer_sync(
        self,
        uid: str,
        username: str,
        platform: str,
        traits: dict[str, Any] | None,
        notes: str | None,
        increment_interaction: bool,
    ) -> dict[str, Any]:
        clean_platform = str(platform or "sandbox").strip() or "sandbox"
        clean_username = str(username or "").strip()
        clean_uid = str(uid or "").strip()
        if not clean_uid:
            if not clean_username:
                raise ValueError("Either 'uid' or 'username' must be non-empty.")
            clean_uid = f"{clean_platform}:{clean_username}"
        if not clean_username:
            clean_username = clean_uid

        now_iso = _utc_now_iso()
        with self._lock:
            conn = self._ensure_conn_locked()
            existing = conn.execute(
                """
                SELECT uid, username, platform, traits_json, notes, interaction_count, last_seen_at
                FROM viewers
                WHERE uid = ?
                """,
                (clean_uid,),
            ).fetchone()

            if existing is None:
                merged_traits = dict(traits) if isinstance(traits, dict) else {}
                final_notes = str(notes).strip() if notes is not None else ""
                count = 1 if increment_interaction else 0
                conn.execute(
                    """
                    INSERT INTO viewers (uid, username, platform, traits_json, notes, interaction_count, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_uid,
                        clean_username,
                        clean_platform,
                        json.dumps(merged_traits, ensure_ascii=False),
                        final_notes,
                        count,
                        now_iso,
                    ),
                )
            else:
                merged_traits = _safe_json_dict(existing["traits_json"])
                if isinstance(traits, dict):
                    merged_traits.update(traits)
                final_notes = str(notes).strip() if notes is not None else str(existing["notes"] or "")
                final_username = clean_username or str(existing["username"] or clean_uid)
                final_platform = clean_platform or str(existing["platform"] or "sandbox")
                count = int(existing["interaction_count"] or 0) + (1 if increment_interaction else 0)
                conn.execute(
                    """
                    UPDATE viewers
                    SET username = ?, platform = ?, traits_json = ?, notes = ?,
                        interaction_count = ?, last_seen_at = ?
                    WHERE uid = ?
                    """,
                    (
                        final_username,
                        final_platform,
                        json.dumps(merged_traits, ensure_ascii=False),
                        final_notes,
                        count,
                        now_iso,
                        clean_uid,
                    ),
                )
                clean_username = final_username
                clean_platform = final_platform

            cnt_row = conn.execute("SELECT COUNT(*) AS cnt FROM viewers").fetchone()
            self._viewer_count = int(cnt_row["cnt"]) if cnt_row is not None else self._viewer_count
            conn.commit()

            return {
                "uid": clean_uid,
                "username": clean_username,
                "platform": clean_platform,
                "traits": merged_traits,
                "notes": final_notes,
                "interaction_count": count,
                "last_seen_at": now_iso,
            }

    async def upsert_viewer(
        self,
        uid: str,
        username: str,
        *,
        platform: str = "sandbox",
        traits: dict[str, Any] | None = None,
        notes: str | None = None,
        increment_interaction: bool = True,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._upsert_viewer_sync,
            uid,
            username,
            platform,
            traits,
            notes,
            increment_interaction,
        )

    def _get_viewer_sync(self, uid: str) -> dict[str, Any] | None:
        clean_uid = str(uid or "").strip()
        if not clean_uid:
            return None
        with self._lock:
            conn = self._ensure_conn_locked()
            row = conn.execute(
                """
                SELECT uid, username, platform, traits_json, notes, interaction_count, last_seen_at
                FROM viewers
                WHERE uid = ?
                """,
                (clean_uid,),
            ).fetchone()
            return self._row_to_viewer(row) if row is not None else None

    async def get_viewer(self, uid: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._get_viewer_sync, uid)

    def _list_viewers_sync(self, limit: int) -> list[dict[str, Any]]:
        clamped = int(limit)
        if clamped <= 0:
            return []
        with self._lock:
            conn = self._ensure_conn_locked()
            rows = conn.execute(
                """
                SELECT uid, username, platform, traits_json, notes, interaction_count, last_seen_at
                FROM viewers
                ORDER BY last_seen_at DESC, interaction_count DESC
                LIMIT ?
                """,
                (clamped,),
            ).fetchall()
            return [self._row_to_viewer(row) for row in rows]

    async def list_viewers(self, limit: int = 20) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._list_viewers_sync, limit)

    def _get_viewer_count_sync(self) -> int:
        with self._lock:
            conn = self._ensure_conn_locked()
            row = conn.execute("SELECT COUNT(*) AS cnt FROM viewers").fetchone()
            self._viewer_count = int(row["cnt"]) if row is not None else 0
            return self._viewer_count

    async def get_viewer_count(self) -> int:
        return await asyncio.to_thread(self._get_viewer_count_sync)

    # ------------------------------------------------------------------
    # Interaction Logs & Short-Term Context
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_interaction(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "session_id": int(row["session_id"]) if row["session_id"] is not None else None,
            "event_type": str(row["event_type"] or ""),
            "user": str(row["user"] or ""),
            "content": str(row["content"] or ""),
            "ai_reply": str(row["ai_reply"] or ""),
            "blocked": bool(row["blocked"]),
            "created_at": row["created_at"],
        }

    def _log_interaction_sync(
        self,
        session_id: int | None,
        event_type: str,
        user: str,
        content: str,
        ai_reply: str,
        blocked: bool,
    ) -> int:
        now_iso = _utc_now_iso()
        with self._lock:
            conn = self._ensure_conn_locked()
            cur = conn.execute(
                """
                INSERT INTO interaction_logs (session_id, event_type, user, content, ai_reply, blocked, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(session_id) if session_id is not None else None,
                    str(event_type or "").strip(),
                    str(user or "").strip(),
                    str(content or ""),
                    str(ai_reply or ""),
                    1 if blocked else 0,
                    now_iso,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    async def log_interaction(
        self,
        *,
        session_id: int | None,
        event_type: str,
        user: str,
        content: str,
        ai_reply: str = "",
        blocked: bool = False,
    ) -> int:
        return await asyncio.to_thread(
            self._log_interaction_sync,
            session_id,
            event_type,
            user,
            content,
            ai_reply,
            blocked,
        )

    def _get_recent_interactions_sync(
        self,
        limit: int | None,
        session_id: int | None,
        include_blocked: bool,
    ) -> list[dict[str, Any]]:
        effective_limit = self.short_term_turns if limit is None else int(limit)
        if effective_limit <= 0:
            return []

        clauses: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(int(session_id))
        if not include_blocked:
            clauses.append("blocked = 0")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(effective_limit)

        with self._lock:
            conn = self._ensure_conn_locked()
            rows = conn.execute(
                f"""
                SELECT id, session_id, event_type, user, content, ai_reply, blocked, created_at
                FROM interaction_logs
                {where_sql}
                ORDER BY id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            return [self._row_to_interaction(row) for row in rows]

    async def get_recent_interactions(
        self,
        limit: int | None = None,
        *,
        session_id: int | None = None,
        include_blocked: bool = True,
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            self._get_recent_interactions_sync,
            limit,
            session_id,
            include_blocked,
        )

    async def get_short_term_context(
        self,
        limit: int | None = None,
        *,
        session_id: int | None = None,
    ) -> list[dict[str, Any]]:
        newest_first = await self.get_recent_interactions(
            limit=limit,
            session_id=session_id,
            include_blocked=False,
        )
        newest_first.reverse()
        return newest_first

    # ------------------------------------------------------------------
    # Budget Events
    # ------------------------------------------------------------------

    def _record_budget_event_sync(self, slot: str, tokens_est: int) -> int:
        clean_slot = str(slot or "").strip().lower()
        if not clean_slot:
            raise ValueError("Budget event 'slot' must be non-empty.")
        clean_tokens = max(0, int(tokens_est or 0))
        now_iso = _utc_now_iso()
        with self._lock:
            conn = self._ensure_conn_locked()
            cur = conn.execute(
                """
                INSERT INTO budget_events (slot, tokens_est, created_at)
                VALUES (?, ?, ?)
                """,
                (clean_slot, clean_tokens, now_iso),
            )
            conn.commit()
            return int(cur.lastrowid)

    async def record_budget_event(self, slot: str, tokens_est: int = 0) -> int:
        return await asyncio.to_thread(self._record_budget_event_sync, slot, tokens_est)

    def _get_hourly_budget_counts_sync(self, window_sec: int) -> dict[str, dict[str, int]]:
        effective_window = max(1, int(window_sec))
        now_ts = time.time()
        cutoff_ts = now_ts - effective_window
        coarse_date = (datetime.now(timezone.utc) - timedelta(seconds=effective_window + 86400)).strftime(
            "%Y-%m-%d"
        )

        counts: dict[str, dict[str, int]] = {
            slot: {"used": 0, "tokens_est": 0} for slot in VALID_LLM_SLOTS
        }

        with self._lock:
            conn = self._ensure_conn_locked()
            rows = conn.execute(
                """
                SELECT slot, tokens_est, created_at
                FROM budget_events
                WHERE created_at >= ?
                ORDER BY id DESC
                """,
                (coarse_date,),
            ).fetchall()

        for row in rows:
            event_ts = _parse_iso_to_timestamp(row["created_at"])
            if event_ts is None or event_ts < cutoff_ts:
                continue
            slot_name = str(row["slot"] or "").strip().lower()
            if not slot_name:
                continue
            bucket = counts.setdefault(slot_name, {"used": 0, "tokens_est": 0})
            bucket["used"] += 1
            bucket["tokens_est"] += max(0, int(row["tokens_est"] or 0))

        return counts

    async def get_hourly_budget_counts(self, window_sec: int = 3600) -> dict[str, dict[str, int]]:
        return await asyncio.to_thread(self._get_hourly_budget_counts_sync, window_sec)

    # ------------------------------------------------------------------
    # Prompt Memory Builder
    # ------------------------------------------------------------------

    def _build_memory_context_sync(
        self,
        uid: str | None,
        username: str | None,
        session_id: int | None,
    ) -> str:
        sections: list[str] = []

        with self._lock:
            conn = self._ensure_conn_locked()

            # 1) Viewer profile
            viewer_row: sqlite3.Row | None = None
            clean_uid = str(uid or "").strip()
            clean_username = str(username or "").strip()
            if clean_uid:
                viewer_row = conn.execute(
                    """
                    SELECT uid, username, platform, traits_json, notes, interaction_count, last_seen_at
                    FROM viewers
                    WHERE uid = ?
                    """,
                    (clean_uid,),
                ).fetchone()
            if viewer_row is None and clean_username:
                viewer_row = conn.execute(
                    """
                    SELECT uid, username, platform, traits_json, notes, interaction_count, last_seen_at
                    FROM viewers
                    WHERE username = ?
                    ORDER BY last_seen_at DESC
                    LIMIT 1
                    """,
                    (clean_username,),
                ).fetchone()

            if viewer_row is not None:
                viewer = self._row_to_viewer(viewer_row)
                familiarity = "常客老观众" if viewer["interaction_count"] >= 3 else (
                    "回访观众" if viewer["interaction_count"] == 2 else "新/近期观众"
                )
                parts = [
                    f"观众「{viewer['username']}」（{familiarity}，平台：{viewer['platform']}，历史互动 {viewer['interaction_count']} 次）"
                ]
                if viewer["traits"]:
                    traits_text = "、".join(
                        f"{k}={v}" for k, v in list(viewer["traits"].items())[:8]
                    )
                    parts.append(f"特征：{traits_text}")
                if viewer["notes"]:
                    parts.append(f"备注：{_truncate(viewer['notes'], 120)}")
                sections.append("【当前观众记忆】\n" + "；".join(parts))

            # 2) Recent stream session summaries
            session_rows = conn.execute(
                """
                SELECT id, title, summary, highlights_json
                FROM stream_sessions
                WHERE COALESCE(summary, '') != '' OR COALESCE(highlights_json, '[]') != '[]'
                ORDER BY id DESC
                LIMIT 3
                """
            ).fetchall()
            if session_rows:
                session_lines: list[str] = []
                for srow in session_rows:
                    title = str(srow["title"] or f"场次 #{srow['id']}")
                    summary = _truncate(str(srow["summary"] or ""), 160)
                    highlights = _safe_json_list(srow["highlights_json"])[:4]
                    line = f"- 《{title}》"
                    if summary:
                        line += f"：{summary}"
                    if highlights:
                        line += f"（亮点：{' / '.join(highlights)}）"
                    session_lines.append(line)
                sections.append("【近期场次记忆】\n" + "\n".join(session_lines))

            # 3) Short-term unblocked conversation context (oldest to newest)
            clauses = ["blocked = 0"]
            params: list[Any] = []
            if session_id is not None:
                clauses.append("session_id = ?")
                params.append(int(session_id))
            params.append(self.short_term_turns)

            log_rows = conn.execute(
                f"""
                SELECT event_type, user, content, ai_reply
                FROM interaction_logs
                WHERE {' AND '.join(clauses)}
                ORDER BY id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            if log_rows:
                turns = list(reversed(log_rows))
                turn_lines: list[str] = []
                for trow in turns:
                    ev = str(trow["event_type"] or "danmaku")
                    usr = str(trow["user"] or "观众")
                    content = _truncate(str(trow["content"] or ""), 140)
                    reply = _truncate(str(trow["ai_reply"] or ""), 160)
                    line = f"- [{ev}] {usr}: {content}"
                    if reply:
                        line += f" -> 主播: {reply}"
                    turn_lines.append(line)
                sections.append("【近期互动上下文】\n" + "\n".join(turn_lines))

        return "\n\n".join(sections)

    async def build_memory_context_for_prompt(
        self,
        *,
        uid: str | None = None,
        username: str | None = None,
        session_id: int | None = None,
    ) -> str:
        return await asyncio.to_thread(self._build_memory_context_sync, uid, username, session_id)
