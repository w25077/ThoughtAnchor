from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

LOG = logging.getLogger("qqrec.store")
SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS chats (
    chat_key TEXT PRIMARY KEY,
    chat_type TEXT NOT NULL,
    peer_uid TEXT,
    peer_uin INTEGER,
    name TEXT,
    remark TEXT,
    self_message_count INTEGER NOT NULL DEFAULT 0,
    anchor_count INTEGER NOT NULL DEFAULT 0,
    first_ts INTEGER,
    last_ts INTEGER,
    raw_chat_type INTEGER,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    msg_uid TEXT PRIMARY KEY,
    raw_msg_id INTEGER NOT NULL,
    chat_key TEXT NOT NULL,
    chat_type TEXT NOT NULL,
    chat_name TEXT,
    ts INTEGER NOT NULL,
    ts_iso TEXT NOT NULL,
    day TEXT NOT NULL,
    seq INTEGER,
    sender_uid TEXT,
    sender_uin INTEGER,
    sender_name TEXT,
    is_me INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'other',
    text TEXT NOT NULL DEFAULT '',
    reply_to_uin INTEGER,
    reply_to_name TEXT,
    reply_to_uid TEXT,
    reply_to_msg_id INTEGER,
    reply_preview TEXT,
    is_anchor INTEGER NOT NULL DEFAULT 0,
    anchor_reasons TEXT NOT NULL DEFAULT '[]',
    raw_type_1 INTEGER,
    raw_type_2 INTEGER,
    raw_type_3 INTEGER,
    first_seen_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_chat_ts ON messages(chat_key, ts, seq);
CREATE INDEX IF NOT EXISTS idx_messages_anchor ON messages(is_anchor);
CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts);
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender_uin);

CREATE TABLE IF NOT EXISTS message_anchors (
    msg_uid TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (msg_uid, reason)
);

CREATE TABLE IF NOT EXISTS segments (
    segment_id TEXT PRIMARY KEY,
    chat_key TEXT NOT NULL,
    chat_type TEXT NOT NULL,
    chat_name TEXT,
    start_ts INTEGER,
    end_ts INTEGER,
    message_count INTEGER NOT NULL DEFAULT 0,
    anchor_count INTEGER NOT NULL DEFAULT 0,
    anchor_msg_uids TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_segments_chat ON segments(chat_key);
CREATE INDEX IF NOT EXISTS idx_segments_start ON segments(start_ts);

CREATE TABLE IF NOT EXISTS segment_messages (
    segment_id TEXT NOT NULL,
    msg_uid TEXT NOT NULL,
    position INTEGER NOT NULL,
    is_anchor INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (segment_id, msg_uid)
);
CREATE INDEX IF NOT EXISTS idx_segment_messages_order ON segment_messages(segment_id, position);

CREATE TABLE IF NOT EXISTS sync_state (
    chat_key TEXT PRIMARY KEY,
    last_ts INTEGER,
    last_msg_id INTEGER,
    message_count INTEGER,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT,
    finished_at TEXT,
    status TEXT,
    chats INTEGER,
    anchors INTEGER,
    segments INTEGER,
    messages INTEGER,
    scanned INTEGER,
    error TEXT
);

CREATE VIEW IF NOT EXISTS v_anchor_messages AS
SELECT * FROM messages WHERE is_anchor = 1;
"""


def connect_db(path: Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def _ensure_column(con: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    try:
        cols = {str(r[1]) for r in con.execute(f'PRAGMA table_info("{table}")')}
    except Exception:
        return
    if column not in cols:
        con.execute(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {decl}')


def init_db(path: Path) -> None:
    con = connect_db(path)
    try:
        con.executescript(DDL)
        _ensure_column(con, "messages", "reply_to_name", "TEXT")
        con.execute(
            "INSERT INTO meta(key,value) VALUES('schema_version',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        con.commit()
    finally:
        con.close()


def _meta_set(con: sqlite3.Connection, key: str, value: Any) -> None:
    con.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, "" if value is None else str(value)),
    )


def save_results(path: Path, result: Dict[str, Any], run_meta: Dict[str, Any]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = connect_db(path)
    try:
        con.executescript(DDL)
        _ensure_column(con, "messages", "reply_to_name", "TEXT")
        now = run_meta.get("finished_at") or run_meta.get("started_at") or ""
        with con:
            _meta_set(con, "schema_version", SCHEMA_VERSION)
            _meta_set(con, "last_run_at", now)
            _meta_set(con, "account_uin", run_meta.get("account_uin", ""))
            _meta_set(con, "account_uid", run_meta.get("account_uid", ""))
            _meta_set(con, "my_nickname", run_meta.get("my_nickname", ""))
            _meta_set(con, "context_window", run_meta.get("context_window", ""))

            for chat in result.get("chats", []):
                con.execute(
                    """
                    INSERT INTO chats(chat_key,chat_type,peer_uid,peer_uin,name,remark,
                        self_message_count,anchor_count,first_ts,last_ts,raw_chat_type,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(chat_key) DO UPDATE SET
                        chat_type=excluded.chat_type,
                        peer_uid=excluded.peer_uid,
                        peer_uin=excluded.peer_uin,
                        name=excluded.name,
                        remark=excluded.remark,
                        self_message_count=excluded.self_message_count,
                        anchor_count=excluded.anchor_count,
                        first_ts=excluded.first_ts,
                        last_ts=excluded.last_ts,
                        raw_chat_type=excluded.raw_chat_type,
                        updated_at=excluded.updated_at
                    """,
                    (
                        chat["chat_key"], chat["chat_type"], chat.get("peer_uid", ""),
                        chat.get("peer_uin", 0), chat.get("name", ""), chat.get("remark", ""),
                        chat.get("self_message_count", 0), chat.get("anchor_count", 0),
                        chat.get("first_ts", 0), chat.get("last_ts", 0),
                        chat.get("raw_chat_type", 0), now,
                    ),
                )

            for m in result.get("messages", []):
                reasons_json = json.dumps(m.get("anchor_reasons") or [], ensure_ascii=False)
                con.execute(
                    """
                    INSERT INTO messages(
                        msg_uid,raw_msg_id,chat_key,chat_type,chat_name,ts,ts_iso,day,seq,
                        sender_uid,sender_uin,sender_name,is_me,kind,text,
                        reply_to_uin,reply_to_name,reply_to_uid,reply_to_msg_id,reply_preview,
                        is_anchor,anchor_reasons,raw_type_1,raw_type_2,raw_type_3,
                        first_seen_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(msg_uid) DO UPDATE SET
                        raw_msg_id=excluded.raw_msg_id,
                        chat_key=excluded.chat_key,
                        chat_type=excluded.chat_type,
                        chat_name=excluded.chat_name,
                        ts=excluded.ts,
                        ts_iso=excluded.ts_iso,
                        day=excluded.day,
                        seq=excluded.seq,
                        sender_uid=excluded.sender_uid,
                        sender_uin=excluded.sender_uin,
                        sender_name=excluded.sender_name,
                        is_me=excluded.is_me,
                        kind=excluded.kind,
                        text=excluded.text,
                        reply_to_uin=excluded.reply_to_uin,
                        reply_to_name=excluded.reply_to_name,
                        reply_to_uid=excluded.reply_to_uid,
                        reply_to_msg_id=excluded.reply_to_msg_id,
                        reply_preview=excluded.reply_preview,
                        is_anchor=excluded.is_anchor,
                        anchor_reasons=excluded.anchor_reasons,
                        raw_type_1=excluded.raw_type_1,
                        raw_type_2=excluded.raw_type_2,
                        raw_type_3=excluded.raw_type_3,
                        first_seen_at=COALESCE(messages.first_seen_at, excluded.first_seen_at),
                        updated_at=excluded.updated_at
                    """,
                    (
                        m["msg_uid"], m["raw_msg_id"], m["chat_key"], m["chat_type"],
                        m.get("chat_name", ""), m["ts"], m["ts_iso"], m["day"], m.get("seq", 0),
                        m.get("sender_uid", ""), m.get("sender_uin", 0), m.get("sender_name", ""),
                        m.get("is_me", 0), m.get("kind", "other"), m.get("text", ""),
                        m.get("reply_to_uin"), m.get("reply_to_name"), m.get("reply_to_uid"),
                        m.get("reply_to_msg_id"), m.get("reply_preview"), m.get("is_anchor", 0), reasons_json,
                        m.get("raw_type_1", 0), m.get("raw_type_2", 0), m.get("raw_type_3", 0),
                        now, now,
                    ),
                )

            # Rebuild message_anchors from messages.anchor_reasons so removed
            # reasons never linger across runs.
            con.execute("DELETE FROM message_anchors")
            for row in con.execute(
                "SELECT msg_uid, anchor_reasons FROM messages WHERE is_anchor=1"
            ).fetchall():
                try:
                    reasons = json.loads(row["anchor_reasons"] or "[]")
                except Exception:
                    reasons = []
                for reason in reasons:
                    con.execute(
                        "INSERT OR IGNORE INTO message_anchors(msg_uid, reason) VALUES(?,?)",
                        (row["msg_uid"], reason),
                    )

            con.execute("DELETE FROM segment_messages")
            con.execute("DELETE FROM segments")
            for seg in result.get("segments", []):
                con.execute(
                    """
                    INSERT INTO segments(segment_id,chat_key,chat_type,chat_name,start_ts,end_ts,
                        message_count,anchor_count,anchor_msg_uids,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        seg["segment_id"], seg["chat_key"], seg["chat_type"], seg.get("chat_name", ""),
                        seg.get("start_ts", 0), seg.get("end_ts", 0), seg.get("message_count", 0),
                        seg.get("anchor_count", 0),
                        json.dumps(seg.get("anchor_msg_uids") or [], ensure_ascii=False),
                        now,
                    ),
                )
            for sm in result.get("segment_messages", []):
                con.execute(
                    "INSERT OR REPLACE INTO segment_messages(segment_id,msg_uid,position,is_anchor) VALUES(?,?,?,?)",
                    (sm["segment_id"], sm["msg_uid"], sm["position"], sm.get("is_anchor", 0)),
                )

            for st in result.get("sync_state", []):
                con.execute(
                    """
                    INSERT INTO sync_state(chat_key,last_ts,last_msg_id,message_count,updated_at)
                    VALUES(?,?,?,?,?)
                    ON CONFLICT(chat_key) DO UPDATE SET
                        last_ts=excluded.last_ts,
                        last_msg_id=excluded.last_msg_id,
                        message_count=excluded.message_count,
                        updated_at=excluded.updated_at
                    """,
                    (st["chat_key"], st.get("last_ts", 0), st.get("last_msg_id", 0),
                     st.get("message_count", 0), now),
                )

            stats = result.get("stats", {})
            con.execute(
                """
                INSERT INTO runs(run_id,started_at,finished_at,status,chats,anchors,segments,messages,scanned,error)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(run_id) DO UPDATE SET
                    started_at=excluded.started_at, finished_at=excluded.finished_at,
                    status=excluded.status, chats=excluded.chats, anchors=excluded.anchors,
                    segments=excluded.segments, messages=excluded.messages,
                    scanned=excluded.scanned, error=excluded.error
                """,
                (
                    run_meta["run_id"], run_meta.get("started_at"), run_meta.get("finished_at"),
                    run_meta.get("status", "success"), stats.get("chats", 0),
                    stats.get("anchor_messages", 0), stats.get("segments", 0),
                    stats.get("selected_messages", 0), stats.get("scanned_messages", 0),
                    run_meta.get("error"),
                ),
            )
    finally:
        con.close()


def record_failure(path: Path, run_meta: Dict[str, Any], error: str) -> None:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        con = connect_db(path)
        try:
            con.executescript(DDL)
            with con:
                _meta_set(con, "schema_version", SCHEMA_VERSION)
                _meta_set(con, "last_run_at", run_meta.get("finished_at") or run_meta.get("started_at") or "")
                _meta_set(con, "last_error", error)
                con.execute(
                    """
                    INSERT INTO runs(run_id,started_at,finished_at,status,chats,anchors,segments,messages,scanned,error)
                    VALUES(?,?,?,?,0,0,0,0,0,?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        started_at=excluded.started_at, finished_at=excluded.finished_at,
                        status=excluded.status, error=excluded.error
                    """,
                    (
                        run_meta["run_id"], run_meta.get("started_at"),
                        run_meta.get("finished_at"), "failed", error,
                    ),
                )
        finally:
            con.close()
    except Exception as exc:
        LOG.error("记录失败运行状态时出错: %s", exc)