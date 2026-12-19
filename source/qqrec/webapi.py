from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter, deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import __version__
from . import people as people_service
from . import update as update_service
from . import winmem
from .config import CONTEXT_MAX, CONTEXT_MIN, PROJECT_ROOT, load_config, resolve_data_dir, resolve_qq_data_root, save_config
from .keys import detect_account_dir, load_key_cache
from .store import SCHEMA_VERSION, init_db

LOG = logging.getLogger("qqrec.ui")

WEB_DIR = PROJECT_ROOT / "web"
TASK_NAME = "ThoughtAnchor-Daily"
SCHEDULE_SCRIPT = PROJECT_ROOT / "tools" / "schedule_api.ps1"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DEFAULT_AI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_AI_MODEL = "gpt-4o-mini"
MODE_BUDGETS = {"fast": 25000, "standard": 60000}
DEEP_CHUNK_CHARS = 14000
DEEP_MAX_CHUNKS = 12

_INIT_LOCK = threading.Lock()
_INITIALIZED: set = set()
_SESSION_AI: Dict[str, str] = {}
_AI_LOCK = threading.Lock()

AI_EVAL_DDL = """
CREATE TABLE IF NOT EXISTS ai_evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    target_kind TEXT NOT NULL DEFAULT 'me',
    target_key TEXT NOT NULL DEFAULT 'me',
    target_name TEXT NOT NULL DEFAULT '我',
    scope_type TEXT NOT NULL,
    date_from TEXT,
    date_to TEXT,
    mode TEXT,
    focus TEXT,
    model TEXT,
    base_url TEXT,
    stats_json TEXT,
    response_markdown TEXT,
    parsed_json TEXT,
    duration_seconds REAL,
    status TEXT,
    error TEXT
)
"""


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class ClientGone(Exception):
    pass


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _data_dir() -> Path:
    return resolve_data_dir(load_config())


def _db_file() -> Path:
    return _data_dir() / "qq_thoughts.db"


def _safe(row: Any, key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except Exception:
        return default


def _json_loads(value: Any, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def _i(v: Any, default: int = 0) -> int:
    try:
        if v is None:
            return default
        return int(v)
    except Exception:
        return default


def _s(v: Any) -> str:
    if v is None:
        return ""
    return str(v)


def _read_json_file(path: Path, default: Any) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json_file(path: Path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _like_pattern(q: str) -> str:
    s = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{s}%"


def _parse_date(s: str) -> str:
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except Exception:
        raise ApiError(f"日期格式无效，应为 YYYY-MM-DD: {s}", 400)
    return s


def _bool_param(v: Any, default: bool = False) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# database
# ---------------------------------------------------------------------------

def _ensure_db() -> None:
    p = _db_file()
    key = str(p)
    with _INIT_LOCK:
        if key in _INITIALIZED:
            return
        if not p.exists():
            init_db(p)
        con = sqlite3.connect(str(p), timeout=20)
        try:
            con.execute(AI_EVAL_DDL)
            con.execute("CREATE INDEX IF NOT EXISTS idx_ai_eval_created ON ai_evaluations(created_at)")
            cols = {str(r[1]) for r in con.execute("PRAGMA table_info(ai_evaluations)")}
            for col_name, col_ddl in (
                ("target_kind", "TEXT NOT NULL DEFAULT 'me'"),
                ("target_key", "TEXT NOT NULL DEFAULT 'me'"),
                ("target_name", "TEXT NOT NULL DEFAULT '我'"),
            ):
                if col_name not in cols:
                    con.execute(f"ALTER TABLE ai_evaluations ADD COLUMN {col_name} {col_ddl}")
            con.commit()
        finally:
            con.close()
        _INITIALIZED.add(key)


def _connect() -> sqlite3.Connection:
    _ensure_db()
    con = sqlite3.connect(str(_db_file()), timeout=20)
    con.row_factory = sqlite3.Row
    return con


def msg_to_json(row: Any, segment_id: Optional[str] = None) -> Dict[str, Any]:
    reasons = _json_loads(_safe(row, "anchor_reasons"), [])
    reply = None
    if any(_safe(row, k) for k in ("reply_to_uin", "reply_to_uid", "reply_to_msg_id", "reply_preview")):
        reply = {
            "to_uin": _safe(row, "reply_to_uin"),
            "to_name": _safe(row, "reply_to_name"),
            "to_uid": _safe(row, "reply_to_uid"),
            "to_msg_id": _safe(row, "reply_to_msg_id"),
            "preview": _safe(row, "reply_preview") or "",
        }
    out: Dict[str, Any] = {
        "msg_uid": _safe(row, "msg_uid"),
        "raw_msg_id": _safe(row, "raw_msg_id"),
        "chat_key": _safe(row, "chat_key"),
        "chat_type": _safe(row, "chat_type"),
        "chat_name": _safe(row, "chat_name") or "",
        "time": _safe(row, "ts_iso") or "",
        "ts": _safe(row, "ts") or 0,
        "day": _safe(row, "day") or "",
        "seq": _safe(row, "seq") or 0,
        "sender": {
            "uid": _safe(row, "sender_uid") or "",
            "uin": _safe(row, "sender_uin") or 0,
            "name": _safe(row, "sender_name") or "",
            "is_me": bool(_safe(row, "is_me")),
        },
        "kind": _safe(row, "kind") or "other",
        "text": _safe(row, "text") or "",
        "is_anchor": bool(_safe(row, "is_anchor")),
        "anchor_reasons": reasons,
        "reply": reply,
    }
    if segment_id:
        out["segment_id"] = segment_id
    return out


# ---------------------------------------------------------------------------
# overview / chats
# ---------------------------------------------------------------------------

def api_overview() -> Dict[str, Any]:
    con = _connect()
    try:
        cur = con.cursor()
        totals_row = cur.execute(
            """
            SELECT COUNT(*) AS messages,
                   COALESCE(SUM(is_me), 0) AS my_messages,
                   COUNT(DISTINCT chat_key) AS chats_in_messages,
                   COUNT(DISTINCT day) AS active_days,
                   MIN(day) AS first_day,
                   MAX(day) AS last_day
            FROM messages
            """
        ).fetchone()
        totals = dict(totals_row) if totals_row else {}
        totals["anchors"] = cur.execute(
            "SELECT COUNT(*) FROM messages WHERE is_anchor = 1"
        ).fetchone()[0]
        totals["segments"] = cur.execute("SELECT COUNT(*) FROM segments").fetchone()[0]
        totals["chats"] = cur.execute("SELECT COUNT(*) FROM chats").fetchone()[0]

        chats_by_type: Dict[str, int] = {}
        for r in cur.execute("SELECT chat_type, COUNT(*) AS n FROM chats GROUP BY chat_type"):
            chats_by_type[_s(r["chat_type"])] = _i(r["n"])

        reasons = [
            {"reason": r["reason"], "count": r["n"]}
            for r in cur.execute(
                "SELECT reason, COUNT(*) AS n FROM message_anchors GROUP BY reason ORDER BY n DESC"
            )
        ]
        kinds = [
            {"kind": r["kind"], "count": r["n"]}
            for r in cur.execute(
                "SELECT kind, COUNT(*) AS n FROM messages GROUP BY kind ORDER BY n DESC"
            )
        ]
        daily = [
            {
                "day": r["day"],
                "total": _i(r["total"]),
                "mine": _i(r["mine"]),
                "anchors": _i(r["anchors"]),
            }
            for r in cur.execute(
                """
                SELECT day, COUNT(*) AS total, COALESCE(SUM(is_me), 0) AS mine,
                       COALESCE(SUM(is_anchor), 0) AS anchors
                FROM messages GROUP BY day ORDER BY day ASC
                """
            )
        ]
        top_chats = []
        for r in cur.execute(
            """
            SELECT c.chat_key, c.chat_type, c.name, c.anchor_count, c.self_message_count,
                   (SELECT COUNT(*) FROM messages m WHERE m.chat_key = c.chat_key) AS captured_count
            FROM chats c
            ORDER BY c.anchor_count DESC, c.self_message_count DESC, c.name ASC
            LIMIT 8
            """
        ):
            top_chats.append(
                {
                    "chat_key": r["chat_key"],
                    "chat_type": r["chat_type"],
                    "name": r["name"],
                    "anchor_count": _i(r["anchor_count"]),
                    "self_message_count": _i(r["self_message_count"]),
                    "captured_count": _i(r["captured_count"]),
                }
            )

        recent_anchors = []
        for r in cur.execute(
            """
            SELECT m.*,
                   (SELECT sm.segment_id FROM segment_messages sm
                    WHERE sm.msg_uid = m.msg_uid LIMIT 1) AS segment_id
            FROM messages m
            WHERE m.is_anchor = 1
            ORDER BY m.ts DESC, m.raw_msg_id DESC
            LIMIT 8
            """
        ):
            j = msg_to_json(r)
            j["segment_id"] = _safe(r, "segment_id")
            recent_anchors.append(j)

        runs = [
            {
                "run_id": r["run_id"],
                "status": r["status"],
                "finished_at": r["finished_at"],
                "chats": _i(r["chats"]),
                "anchors": _i(r["anchors"]),
                "segments": _i(r["segments"]),
                "messages": _i(r["messages"]),
                "scanned": _i(r["scanned"]),
                "error": r["error"],
            }
            for r in cur.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT 5"
            )
        ]
        meta = {r["key"]: r["value"] for r in cur.execute("SELECT key, value FROM meta")}
        ai_eval_count = cur.execute("SELECT COUNT(*) FROM ai_evaluations").fetchone()[0]
    finally:
        con.close()

    qq_running = False
    account_dir: Optional[Path] = None
    try:
        cfg = load_config()
        account_dir = detect_account_dir(
            resolve_qq_data_root(cfg), str(cfg.get("account_uin") or "").strip()
        )
    except Exception:
        account_dir = None
    try:
        qq_running = bool(winmem.list_process_ids("QQ.exe"))
    except Exception:
        qq_running = False

    key_cache_path = _data_dir() / "state" / "db_keys.json"
    key_cache_count = len(load_key_cache(key_cache_path))
    db_path = _db_file()
    db_size = db_path.stat().st_size if db_path.exists() else 0
    account_uin = meta.get("account_uin") or (account_dir.name if account_dir else "")
    account_uid = meta.get("account_uid") or ""
    nickname = meta.get("my_nickname") or ""

    return {
        "app": {"name": "思绪锚点", "version": __version__, "schema_version": SCHEMA_VERSION},
        "totals": totals,
        "chats_by_type": chats_by_type,
        "anchor_reasons": reasons,
        "kinds": kinds,
        "daily": daily,
        "top_chats": top_chats,
        "recent_anchors": recent_anchors,
        "runs": runs,
        "account": {
            "uin": account_uin,
            "uid": account_uid,
            "nickname": nickname,
            "name": nickname or account_uin or "我",
        },
        "db": {"path": str(db_path), "size_bytes": db_size},
        "qq_running": qq_running,
        "key_cache": {"exists": key_cache_path.exists(), "count": key_cache_count},
        "ai_evaluations": ai_eval_count,
        "last_run": _read_json_file(_data_dir() / "last_run.json", {}),
    }


def api_chats() -> Dict[str, Any]:
    con = _connect()
    try:
        rows = con.execute(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM messages m WHERE m.chat_key = c.chat_key) AS captured_count,
                   (SELECT MAX(m.ts) FROM messages m WHERE m.chat_key = c.chat_key) AS last_message_ts
            FROM chats c
            ORDER BY c.chat_type ASC, c.anchor_count DESC, c.name ASC
            """
        ).fetchall()
        chats = []
        for r in rows:
            chats.append(
                {
                    "chat_key": r["chat_key"],
                    "chat_type": r["chat_type"],
                    "name": r["name"] or "",
                    "remark": r["remark"] or "",
                    "peer_uid": r["peer_uid"] or "",
                    "peer_uin": _i(r["peer_uin"]),
                    "self_message_count": _i(r["self_message_count"]),
                    "anchor_count": _i(r["anchor_count"]),
                    "captured_count": _i(r["captured_count"]),
                    "first_ts": _i(r["first_ts"]),
                    "last_ts": _i(r["last_message_ts"] or r["last_ts"]),
                    "raw_chat_type": _i(r["raw_chat_type"]),
                }
            )
        return {"chats": chats, "total": len(chats)}
    finally:
        con.close()

# ---------------------------------------------------------------------------
# segments / messages
# ---------------------------------------------------------------------------

def _fetch_segment_messages(con: sqlite3.Connection, segment_id: str) -> List[Dict[str, Any]]:
    rows = con.execute(
        """
        SELECT sm.position, m.*
        FROM segment_messages sm
        JOIN messages m ON m.msg_uid = sm.msg_uid
        WHERE sm.segment_id = ?
        ORDER BY sm.position ASC
        """,
        (segment_id,),
    ).fetchall()
    msgs: List[Dict[str, Any]] = []
    for r in rows:
        j = msg_to_json(r, segment_id=segment_id)
        j["position"] = _i(_safe(r, "position"))
        msgs.append(j)
    return msgs


def _segment_to_json(con: sqlite3.Connection, row: Any) -> Dict[str, Any]:
    sid = row["segment_id"]
    msgs = _fetch_segment_messages(con, sid)
    anchor_ids = _json_loads(row["anchor_msg_uids"], [])
    start_time = msgs[0]["time"] if msgs else ""
    end_time = msgs[-1]["time"] if msgs else ""
    chat_key = row["chat_key"]
    chat_type = row["chat_type"]
    chat_name = row["chat_name"] or ""
    return {
        "segment_id": sid,
        "chat_key": chat_key,
        "chat_type": chat_type,
        "chat_name": chat_name,
        "chat": {"key": chat_key, "type": chat_type, "name": chat_name},
        "start_ts": _i(row["start_ts"]),
        "end_ts": _i(row["end_ts"]),
        "start_time": start_time,
        "end_time": end_time,
        "message_count": _i(row["message_count"]) or len(msgs),
        "anchor_count": _i(row["anchor_count"]),
        "anchor_msg_uids": anchor_ids,
        "messages": msgs,
    }


def _q(query: Dict[str, List[str]], key: str, default: str = "") -> str:
    vals = query.get(key)
    if not vals:
        return default
    return _s(vals[0]).strip()


def _q_int(query: Dict[str, List[str]], key: str, default: int, lo: int, hi: int) -> int:
    v = _q(query, key, "")
    if not v:
        return default
    try:
        n = int(v)
    except Exception:
        return default
    return max(lo, min(hi, n))


SELF_ANCHOR_REASONS = (
    "self_sent", "at_me", "reply_to_me", "qq_mentioned",
    "text_mentioned", "keyword_mentioned", "at_all",
)


def _find_record_target(raw_target: str):
    """Resolve the anchor-object filter. Returns (target_info, unknown)."""
    key = _s(raw_target or "").strip()
    if not key:
        return None, False
    catalog = _ai_target_catalog()
    if key in ("me", "self") and catalog:
        return catalog[0], False
    for item in catalog[1:]:
        if key in (item.get("key"), item.get("uin"), item.get("uid")):
            return item, False
    return None, True


def _target_anchor_condition(
    target: Optional[Dict[str, Any]], alias: str = "m", unknown: bool = False
) -> Tuple[str, List[Any]]:
    """SQL predicate selecting anchor messages belonging to a filter target."""
    if unknown:
        return "0 = 1", []
    if target is None:
        return "", []
    if target.get("kind") == "me":
        marks = ",".join("?" * len(SELF_ANCHOR_REASONS))
        return (
            f"{alias}.is_anchor = 1 AND EXISTS ("
            f"SELECT 1 FROM message_anchors ta WHERE ta.msg_uid = {alias}.msg_uid "
            f"AND ta.reason IN ({marks}))",
            list(SELF_ANCHOR_REASONS),
        )
    rules = target.get("rules") or {}
    uin = _s(target.get("uin") or "").strip()
    uid = _s(target.get("uid") or "").strip()
    names = _target_names(target)

    def reason_part(reason: str, extra_sql: str = "", extra_params: Optional[List[Any]] = None):
        if not extra_sql:
            return (
                f"EXISTS (SELECT 1 FROM message_anchors ta WHERE ta.msg_uid = {alias}.msg_uid AND ta.reason = ?)",
                [reason],
            )
        return (
            f"EXISTS (SELECT 1 FROM message_anchors ta WHERE ta.msg_uid = {alias}.msg_uid AND ta.reason = ?) "
            f"AND ({extra_sql})",
            [reason] + list(extra_params or []),
        )

    clauses: List[str] = []
    params: List[Any] = []

    def add(clause_pair) -> None:
        sql, ps = clause_pair
        clauses.append("(" + sql + ")")
        params.extend(ps)

    if rules.get("user_sent", True):
        sender_parts: List[str] = []
        sender_params: List[Any] = []
        if uid:
            sender_parts.append(f"{alias}.sender_uid = ?")
            sender_params.append(uid)
        if uin:
            sender_parts.append(f"{alias}.sender_uin = ?")
            sender_params.append(_i(uin, 0))
        if sender_parts:
            add(reason_part("other_sent", " OR ".join(sender_parts), sender_params))

    if rules.get("at_user", True) and names:
        text_parts: List[str] = []
        text_params: List[Any] = []
        for name in names:
            text_parts.append(f"instr({alias}.text, ?) > 0")
            text_params.append("@" + name)
            text_parts.append(f"instr({alias}.text, ?) > 0")
            text_params.append("@ " + name)
        add(reason_part("other_at", " OR ".join(text_parts), text_params))

    if rules.get("reply_to_user", True):
        reply_parts: List[str] = []
        reply_params: List[Any] = []
        if uid:
            reply_parts.append(f"{alias}.reply_to_uid = ?")
            reply_params.append(uid)
        if uin:
            reply_parts.append(f"{alias}.reply_to_uin = ?")
            reply_params.append(_i(uin, 0))
        if reply_parts:
            add(reason_part("other_reply", " OR ".join(reply_parts), reply_params))

    if rules.get("qq_mentioned", True) and uin:
        add(reason_part("other_qq", f"instr({alias}.text, ?) > 0", [uin]))

    keywords = [k for k in (rules.get("keywords") or []) if _s(k).strip()]
    if keywords:
        kw_parts = [f"instr({alias}.text, ?) > 0" for _ in keywords]
        kw_params = [_s(k).strip() for k in keywords]
        add(reason_part("other_keyword", " OR ".join(kw_parts), kw_params))

    if rules.get("include_at_all"):
        add(reason_part("at_all", f"instr({alias}.text, ?) > 0", ["@全体成员"]))

    if not clauses:
        return "0 = 1", []
    return f"{alias}.is_anchor = 1 AND (" + " OR ".join(clauses) + ")", params


def api_segments(query: Dict[str, List[str]]) -> Dict[str, Any]:
    chat = _q(query, "chat")
    reason = _q(query, "reason")
    kind = _q(query, "kind")
    target = _q(query, "target")
    date_from = _q(query, "date_from")
    date_to = _q(query, "date_to")
    q = _q(query, "q")
    offset = _q_int(query, "offset", 0, 0, 1000000)
    limit = _q_int(query, "limit", 12, 1, 50)

    if date_from:
        _parse_date(date_from)
    if date_to:
        _parse_date(date_to)

    where: List[str] = []
    params: List[Any] = []

    if chat:
        where.append("s.chat_key = ?")
        params.append(chat)
    if reason:
        where.append(
            "EXISTS (SELECT 1 FROM segment_messages smr JOIN message_anchors ar ON ar.msg_uid = smr.msg_uid "
            "WHERE smr.segment_id = s.segment_id AND ar.reason = ?)"
        )
        params.append(reason)
    if kind:
        where.append(
            "EXISTS (SELECT 1 FROM segment_messages smk JOIN messages mk ON mk.msg_uid = smk.msg_uid "
            "WHERE smk.segment_id = s.segment_id AND mk.kind = ?)"
        )
        params.append(kind)
    if target:
        target_info, target_unknown = _find_record_target(target)
        tcond, tparams = _target_anchor_condition(target_info, "mt", target_unknown)
        if tcond:
            # Keep the target subquery uncorrelated so SQLite can evaluate it
            # once; a correlated EXISTS over 50k+ messages takes tens of seconds.
            where.append(
                "s.segment_id IN (SELECT smt.segment_id FROM segment_messages smt "
                "JOIN messages mt ON mt.msg_uid = smt.msg_uid WHERE " + tcond + ")"
            )
            params.extend(tparams)
    if date_from:
        where.append(
            "EXISTS (SELECT 1 FROM segment_messages smd JOIN messages md ON md.msg_uid = smd.msg_uid "
            "WHERE smd.segment_id = s.segment_id AND md.day >= ?)"
        )
        params.append(date_from)
    if date_to:
        where.append(
            "EXISTS (SELECT 1 FROM segment_messages smd JOIN messages md ON md.msg_uid = smd.msg_uid "
            "WHERE smd.segment_id = s.segment_id AND md.day <= ?)"
        )
        params.append(date_to)
    if q:
        pat = _like_pattern(q)
        where.append(
            "(s.chat_name LIKE ? ESCAPE '\\' OR EXISTS ("
            "SELECT 1 FROM segment_messages smq JOIN messages mq ON mq.msg_uid = smq.msg_uid "
            "WHERE smq.segment_id = s.segment_id AND ("
            "mq.text LIKE ? ESCAPE '\\' OR mq.sender_name LIKE ? ESCAPE '\\')))"
        )
        params.extend([pat, pat, pat])

    where_sql = " AND ".join(where) if where else "1 = 1"
    con = _connect()
    try:
        total = con.execute(
            f"SELECT COUNT(*) FROM segments s WHERE {where_sql}", params
        ).fetchone()[0]
        rows = con.execute(
            f"SELECT s.* FROM segments s WHERE {where_sql} "
            f"ORDER BY s.start_ts DESC, s.segment_id ASC LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
        segments = [_segment_to_json(con, r) for r in rows]
        return {
            "total": int(total),
            "offset": offset,
            "limit": limit,
            "segments": segments,
            "filters": {
                "chat": chat,
                "reason": reason,
                "kind": kind,
                "target": target,
                "date_from": date_from,
                "date_to": date_to,
                "q": q,
            },
        }
    finally:
        con.close()


def api_segment_detail(segment_id: str) -> Dict[str, Any]:
    con = _connect()
    try:
        row = con.execute(
            "SELECT * FROM segments WHERE segment_id = ?", (segment_id,)
        ).fetchone()
        if not row:
            raise ApiError("片段不存在", 404)
        return {"segment": _segment_to_json(con, row)}
    finally:
        con.close()


def api_messages(query: Dict[str, List[str]]) -> Dict[str, Any]:
    chat = _q(query, "chat")
    reason = _q(query, "reason")
    kind = _q(query, "kind")
    target = _q(query, "target")
    date_from = _q(query, "date_from")
    date_to = _q(query, "date_to")
    q = _q(query, "q")
    is_me = _q(query, "is_me")
    anchor_only = _q(query, "anchor_only")
    offset = _q_int(query, "offset", 0, 0, 1000000)
    limit = _q_int(query, "limit", 50, 1, 200)

    if date_from:
        _parse_date(date_from)
    if date_to:
        _parse_date(date_to)

    where: List[str] = []
    params: List[Any] = []
    if chat:
        where.append("m.chat_key = ?")
        params.append(chat)
    if reason:
        where.append(
            "EXISTS (SELECT 1 FROM message_anchors a WHERE a.msg_uid = m.msg_uid AND a.reason = ?)"
        )
        params.append(reason)
    if kind:
        where.append("m.kind = ?")
        params.append(kind)
    if target:
        target_info, target_unknown = _find_record_target(target)
        tcond, tparams = _target_anchor_condition(target_info, "m", target_unknown)
        if tcond:
            where.append("(" + tcond + ")")
            params.extend(tparams)
    if date_from:
        where.append("m.day >= ?")
        params.append(date_from)
    if date_to:
        where.append("m.day <= ?")
        params.append(date_to)
    if is_me in ("0", "1"):
        where.append("m.is_me = ?")
        params.append(int(is_me))
    if _bool_param(anchor_only, False):
        where.append("m.is_anchor = 1")
    if q:
        pat = _like_pattern(q)
        where.append(
            "(m.text LIKE ? ESCAPE '\\' OR m.sender_name LIKE ? ESCAPE '\\' "
            "OR m.chat_name LIKE ? ESCAPE '\\')"
        )
        params.extend([pat, pat, pat])
    where_sql = " AND ".join(where) if where else "1 = 1"
    con = _connect()
    try:
        total = con.execute(
            f"SELECT COUNT(*) FROM messages m WHERE {where_sql}", params
        ).fetchone()[0]
        rows = con.execute(
            f"SELECT m.* FROM messages m WHERE {where_sql} "
            f"ORDER BY m.ts DESC, m.seq DESC, m.raw_msg_id DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
        messages = [msg_to_json(r) for r in rows]
        return {"total": int(total), "offset": offset, "limit": limit, "messages": messages}
    finally:
        con.close()


# ---------------------------------------------------------------------------
# schedule control (Windows Task Scheduler)
# ---------------------------------------------------------------------------

def _run_schedule_script(args: List[str], timeout: int = 40) -> Dict[str, Any]:
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(SCHEDULE_SCRIPT),
    ] + args
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
    except Exception as exc:
        raise ApiError(f"调用计划任务脚本失败: {exc}", 500)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise ApiError("计划任务操作失败: " + detail[:500], 500)
    out = (res.stdout or "").strip()
    start = out.find("{")
    if start >= 0:
        try:
            return json.loads(out[start:])
        except Exception:
            pass
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except Exception:
                continue
    raise ApiError("计划任务脚本没有返回有效 JSON: " + out[:300], 500)


def _schedule_payload(task: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    payload = dict(task or {})
    payload["config_time"] = _s(cfg.get("schedule_time") or "23:30")
    if payload.get("time") is None:
        payload["time"] = ""
    if payload.get("next_run") is None:
        payload["next_run"] = ""
    if payload.get("last_run") is None:
        payload["last_run"] = ""
    return payload


def _schedule_action_params() -> Dict[str, str]:
    """Return (exe, args, workdir) used when Windows Task Scheduler runs a capture."""
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return {"exe": exe, "args": "--scheduled-capture", "workdir": str(Path(exe).parent)}
    python = Path(sys.executable)
    pyw = python.with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else python)
    script = str(PROJECT_ROOT / "run.py")
    return {"exe": exe, "args": f'"{script}" --scheduled', "workdir": str(PROJECT_ROOT)}


def api_schedule_get() -> Dict[str, Any]:
    act = _schedule_action_params()
    task = _run_schedule_script(
        [
            "-Action", "migrate",
            "-ExePath", act["exe"],
            "-ExeArgs", act["args"],
            "-WorkDir", act["workdir"],
        ]
    )
    return _schedule_payload(task)


def api_schedule_set(body: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    time_str = _s(body.get("time") or cfg.get("schedule_time") or "23:30").strip()
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time_str):
        raise ApiError("时间格式无效，请使用 HH:mm，例如 23:30", 400)
    enabled = _bool_param(body.get("enabled"), True)
    cfg["schedule_time"] = time_str
    save_config(cfg)
    act = _schedule_action_params()
    task = _run_schedule_script(
        [
            "-Action", "set",
            "-Time", time_str,
            "-Enabled", "true" if enabled else "false",
            "-ExePath", act["exe"],
            "-ExeArgs", act["args"],
            "-WorkDir", act["workdir"],
        ]
    )
    return _schedule_payload(task)


# ---------------------------------------------------------------------------
# manual capture manager
# ---------------------------------------------------------------------------

class CaptureManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = self._blank_state()
        self.state["last_run"] = _read_json_file(_data_dir() / "last_run.json", {})
        self._preload_log()

    def _blank_state(self) -> Dict[str, Any]:
        return {
            "running": False,
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "pid": None,
            "before_messages": None,
            "after_messages": None,
            "delta": None,
            "error": None,
            "summary": None,
            "last_run": None,
            "log": [],
        }

    def _preload_log(self) -> None:
        try:
            log_path = _data_dir() / "logs" / "qqrec.log"
            if log_path.exists():
                lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                self.state["log"] = lines[-80:]
        except Exception:
            pass

    def _db_message_count(self) -> int:
        try:
            con = _connect()
            try:
                return int(con.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            finally:
                con.close()
        except Exception:
            return 0

    def status(self) -> Dict[str, Any]:
        with self._lock:
            out = dict(self.state)
            out["log"] = list(self.state.get("log") or [])
            return out

    def start(self) -> Dict[str, Any]:
        with self._lock:
            if self.state.get("running"):
                out = dict(self.state)
                out["log"] = list(self.state.get("log") or [])
                out["already_running"] = True
                return out
            self.state = self._blank_state()
            self.state["running"] = True
            self.state["started_at"] = _now_iso()
            self.state["before_messages"] = self._db_message_count()
            self.state["log"] = []
            thread = threading.Thread(target=self._worker, daemon=True)
            thread.start()
        return self.status()

    def _append_log(self, line: str) -> None:
        with self._lock:
            log = self.state.setdefault("log", [])
            log.append(line)
            if len(log) > 400:
                del log[: len(log) - 400]

    def _worker(self) -> None:
        code = -1
        error: Optional[str] = None
        try:
            from . import capture_job
            with self._lock:
                self.state["pid"] = os.getpid()
            code = capture_job.run_capture_job(console=False, log_callback=self._append_log)
            if code != 0:
                error = "抓取任务失败，请查看日志"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            self._append_log("抓取任务异常: " + error)
        after = self._db_message_count()
        last_run = _read_json_file(_data_dir() / "last_run.json", {})
        with self._lock:
            before = self.state.get("before_messages")
            self.state["running"] = False
            self.state["finished_at"] = _now_iso()
            self.state["exit_code"] = code
            self.state["after_messages"] = after
            self.state["delta"] = (after - before) if (code == 0 and isinstance(before, int)) else None
            self.state["error"] = error
            self.state["last_run"] = last_run
            self.state["summary"] = last_run.get("stats") if isinstance(last_run, dict) else None


CAPTURE = CaptureManager()


# ---------------------------------------------------------------------------
# app settings / onboarding support
# ---------------------------------------------------------------------------

def _clamp_int_setting(value: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool):
        raise ApiError(f"{name} 必须是整数", 400)
    try:
        n = int(value)
    except Exception:
        raise ApiError(f"{name} 必须是整数", 400)
    if n < lo or n > hi:
        raise ApiError(f"{name} 范围应为 {lo} - {hi}", 400)
    return n


def _normalize_string_list(value: Any, max_items: int = 50, max_len: int = 200) -> List[str]:
    if isinstance(value, str):
        parts = re.split(r"[\n,，;；]+", value)
    elif isinstance(value, (list, tuple)):
        parts = [_s(x) for x in value]
    else:
        parts = []
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if len(p) > max_len:
            p = p[:max_len]
        if p not in out:
            out.append(p)
        if len(out) >= max_items:
            break
    return out


def _normalize_other_anchor_rules(raw: Any, uin: str) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "user_sent": _bool_param(raw.get("user_sent"), True),
        "at_user": _bool_param(raw.get("at_user"), True),
        "reply_to_user": _bool_param(raw.get("reply_to_user"), True),
        "qq_mentioned": _bool_param(raw.get("qq_mentioned"), True) and bool(uin),
        "keywords": _normalize_string_list(raw.get("keywords"), 50, 200),
        "include_at_all": _bool_param(raw.get("include_at_all"), False),
    }


def _normalize_other_anchors(value: Any, self_uin: str = "") -> List[Dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    out: List[Dict[str, Any]] = []
    seen_uins = set()
    seen_uids = set()
    for raw in value:
        if not isinstance(raw, dict):
            continue
        uin = _s(raw.get("uin") or "").strip()
        if not re.fullmatch(r"\d{5,15}", uin):
            uin = ""
        uid = _s(raw.get("uid") or "").strip()[:160]
        if not uin and not uid:
            continue
        if self_uin and uin == self_uin:
            continue
        if (uin and uin in seen_uins) or (uid and uid in seen_uids):
            continue
        if uin:
            seen_uins.add(uin)
        if uid:
            seen_uids.add(uid)
        out.append(
            {
                "uin": uin,
                "uid": uid,
                "name": _s(raw.get("name") or "").strip()[:80] or (uin or uid),
                "remark": _s(raw.get("remark") or "").strip()[:80],
                "nick": _s(raw.get("nick") or "").strip()[:80],
                "is_friend": _bool_param(raw.get("is_friend"), False),
                "group_count": max(0, min(100000, _i(raw.get("group_count"), 0))),
                "rules": _normalize_other_anchor_rules(raw.get("rules"), uin),
            }
        )
        if len(out) >= 100:
            break
    return out


def _public_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    ar = cfg.get("anchor_rules") or {}
    return {
        "account_uin": _s(cfg.get("account_uin") or "").strip(),
        "qq_data_root": _s(cfg.get("qq_data_root") or ""),
        "context_window": int(cfg.get("context_window", 10)),
        "anchor_rules": {
            "self_sent": bool(ar.get("self_sent", True)),
            "at_me": bool(ar.get("at_me", True)),
            "reply_to_me": bool(ar.get("reply_to_me", True)),
            "text_terms": list(ar.get("text_terms") or []),
            "keywords": list(ar.get("keywords") or []),
            "at_me_names": list(ar.get("at_me_names") or []),
            "include_at_all": bool(ar.get("include_at_all", False)),
        },
        "other_anchors": _normalize_other_anchors(
            cfg.get("other_anchors") or [], _s(cfg.get("account_uin") or "").strip()
        ),
        "schedule_time": _s(cfg.get("schedule_time") or "23:30"),
        "timezone": _s(cfg.get("timezone") or ""),
        "onboarding_done": bool(cfg.get("onboarding_done", False)),
    }


def _scan_qq_accounts(cfg: Dict[str, Any]) -> Dict[str, Any]:
    root = resolve_qq_data_root(cfg)
    candidates: List[Dict[str, Any]] = []
    try:
        if root.exists():
            for child in root.iterdir():
                if not child.is_dir() or not child.name.isdigit():
                    continue
                msgdb = child / "nt_qq" / "nt_db" / "nt_msg.db"
                if not msgdb.exists():
                    continue
                stamps = [msgdb.stat().st_mtime]
                for suffix in ("-wal", "-shm"):
                    side = Path(str(msgdb) + suffix)
                    if side.exists():
                        try:
                            stamps.append(side.stat().st_mtime)
                        except OSError:
                            pass
                candidates.append({"uin": child.name, "path": str(child), "mtime": max(stamps)})
    except Exception:
        pass
    candidates.sort(key=lambda x: x["mtime"], reverse=True)
    selected = _s(cfg.get("account_uin") or "").strip()
    if not selected and candidates:
        selected = candidates[0]["uin"]
    qq_running = False
    try:
        qq_running = bool(winmem.list_process_ids("QQ.exe"))
    except Exception:
        qq_running = False
    cache_path = _data_dir() / "state" / "db_keys.json"
    cache_count = len(load_key_cache(cache_path))
    return {
        "qq_data_root": str(root),
        "accounts_found": len(candidates),
        "candidates": [{"uin": c["uin"], "path": c["path"]} for c in candidates],
        "selected_uin": selected,
        "selected_exists": any(c["uin"] == selected for c in candidates),
        "qq_running": qq_running,
        "key_cache_count": cache_count,
    }


def _db_quick_stats() -> Dict[str, int]:
    try:
        con = _connect()
        try:
            msgs = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            chats = con.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
            anchors = con.execute(
                "SELECT COUNT(*) FROM messages WHERE is_anchor = 1"
            ).fetchone()[0]
            return {"messages": int(msgs), "chats": int(chats), "anchors": int(anchors)}
        finally:
            con.close()
    except Exception:
        return {"messages": 0, "chats": 0, "anchors": 0}


def api_settings_get() -> Dict[str, Any]:
    cfg = load_config()
    data_dir = _data_dir()
    return {
        "ok": True,
        "config": _public_config(cfg),
        "defaults": {
            "context_window": 10,
            "context_min": CONTEXT_MIN,
            "context_max": CONTEXT_MAX,
            "schedule_time": "23:30",
        },
        "detected": _scan_qq_accounts(cfg),
        "data_dir": str(data_dir),
        "db_stats": _db_quick_stats(),
        "last_run": _read_json_file(data_dir / "last_run.json", {}),
        "ai_saved": (_data_dir() / "state" / "ai_config.json").exists(),
        "app": {
            "name": "思绪锚点",
            "version": __version__,
            "schema_version": SCHEMA_VERSION,
            "frozen": bool(getattr(sys, "frozen", False)),
        },
    }


def api_settings_set(body: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    if "account_uin" in body:
        v = _s(body.get("account_uin") or "").strip()
        if v and not re.fullmatch(r"\d{5,15}", v):
            raise ApiError("QQ 号格式无效，应为 5-15 位数字", 400)
        cfg["account_uin"] = v
    if "context_window" in body:
        cfg["context_window"] = _clamp_int_setting(
            body.get("context_window"), "锚点上下文条数", CONTEXT_MIN, CONTEXT_MAX
        )
    if isinstance(body.get("anchor_rules"), dict):
        raw = body["anchor_rules"]
        cur = copy.deepcopy(cfg.get("anchor_rules") or {})
        for key in ("self_sent", "at_me", "reply_to_me", "include_at_all"):
            if key in raw:
                cur[key] = _bool_param(raw.get(key), bool(cur.get(key, False)))
        if "text_terms" in raw:
            cur["text_terms"] = _normalize_string_list(raw.get("text_terms"), 20, 120)
        if "keywords" in raw:
            cur["keywords"] = _normalize_string_list(raw.get("keywords"), 50, 200)
        if "at_me_names" in raw:
            cur["at_me_names"] = _normalize_string_list(raw.get("at_me_names"), 50, 100)
        cfg["anchor_rules"] = cur
    if "other_anchors" in body:
        cfg["other_anchors"] = _normalize_other_anchors(
            body.get("other_anchors"), _s(cfg.get("account_uin") or "").strip()
        )
    if "onboarding_done" in body:
        cfg["onboarding_done"] = _bool_param(body.get("onboarding_done"), False)
    if "schedule_time" in body:
        t = _s(body.get("schedule_time") or "").strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise ApiError("时间格式无效，请使用 HH:mm，例如 23:30", 400)
        cfg["schedule_time"] = t
    if "timezone" in body:
        cfg["timezone"] = _s(body.get("timezone") or "").strip()[:64]
    save_config(cfg)
    LOG.info(
        "设置已更新: context_window=%s onboarding_done=%s",
        cfg.get("context_window"), cfg.get("onboarding_done"),
    )
    res = api_settings_get()
    res["ok"] = True
    return res


# ---------------------------------------------------------------------------
# logs / open folder
# ---------------------------------------------------------------------------

def api_logs(query: Dict[str, List[str]]) -> Dict[str, Any]:
    n = _q_int(query, "lines", 200, 10, 2000)
    log_dir = _data_dir() / "logs"
    out: Dict[str, Any] = {}
    for source, name in (("qqrec", "qqrec.log"), ("ui", "ui.log")):
        p = log_dir / name
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines() if p.exists() else []
            out[source] = lines[-n:]
        except Exception as exc:
            out[source] = [f"(读取日志失败: {exc})"]
    return out


def api_open_folder() -> Dict[str, Any]:
    d = _data_dir()
    d.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(str(d))  # type: ignore[attr-defined]
        else:
            webbrowser.open(d.as_uri())
    except Exception as exc:
        raise ApiError(f"打开文件夹失败: {exc}", 500)
    return {"ok": True, "path": str(d)}

# ---------------------------------------------------------------------------
# AI evaluation: config, provider, scope, prompt, generation
# ---------------------------------------------------------------------------
import mimetypes  # noqa: E402


class AIError(Exception):
    pass


REASON_LABELS = {
    "self_sent": "我发出的",
    "at_me": "@我",
    "reply_to_me": "回复我",
    "qq_mentioned": "提到QQ号",
    "text_mentioned": "正文提及",
    "keyword_mentioned": "关键词",
    "at_all": "@全体成员",
    "other_sent": "他人发言",
    "other_at": "他人被@",
    "other_reply": "回复他人",
    "other_qq": "提到他人QQ号",
    "other_keyword": "他人关键词",
}
KIND_LABELS = {
    "text": "文本",
    "image": "图片",
    "file": "文件",
    "voice": "语音",
    "video": "视频",
    "sticker": "表情",
    "reply": "回复",
    "card": "卡片",
    "call": "通话",
    "poke": "拍一拍",
    "mixed": "图文混合",
    "system": "系统消息",
    "other": "其它",
}

FOCUS_INSTRUCTIONS = {
    "comprehensive": "评价侧重：全面评价我的思考内容、表达互动、情绪状态、兴趣与行动力，各方面均衡。",
    "thinking": "评价侧重：重点评价我的思考方式、观点深度、关注主题与认知特点，其他方面可以简略。",
    "social": "评价侧重：重点评价我的表达方式、沟通风格、与朋友或群友的互动模式、社交角色，其他方面可以简略。",
    "emotion": "评价侧重：重点评价我的情绪状态、压力与能量变化、自我觉察与调节方式，其他方面可以简略。",
}

OTHER_FOCUS_INSTRUCTIONS = {
    "comprehensive": "评价侧重：全面分析「{name}」的思考内容、表达互动、情绪状态、兴趣与行动力，各方面均衡。",
    "thinking": "评价侧重：重点分析「{name}」的思考方式、观点深度、关注主题与认知特点，其他方面可以简略。",
    "social": "评价侧重：重点分析「{name}」的表达方式、沟通风格、与朋友或群友的互动模式、社交角色，其他方面可以简略。",
    "emotion": "评价侧重：重点分析「{name}」在记录中的情绪状态、压力与能量变化、自我觉察与调节方式，其他方面可以简略。",
}

SYSTEM_PROMPT = (
    "你是一位温和、敏锐、客观的个人成长分析助手。"
    "用户会提供他本人的 QQ 聊天本地纯文本记录（含上下文）。"
    "你的任务是基于这些记录评价用户本人：思考方式、关注主题、表达风格、情绪状态、社交互动与行动力。"
    "要求：1) 只依据记录，不臆测、不编造；2) 不评价、不揣测其他人的隐私；"
    "3) 不复述或输出敏感个人信息（手机号、住址、证件号、密码、密钥等）；"
    "4) 引用记录时简短自然；5) 语气真诚、有洞察、有建设性，既不空洞吹捧也不刻薄；"
    "6) 严格按要求输出 JSON 代码块和 Markdown 正文。"
)

MAP_SYSTEM_PROMPT = (
    "你是一位细致、客观的个人成长分析助手。"
    "用户会给你一部分他本人的 QQ 聊天记录。请只提炼与用户本人（记录中标记为【我】的人）有关的信息，"
    "不要评价或揣测其他人，不要编造记录中没有的内容，不要输出敏感个人信息。"
)

OTHER_SYSTEM_PROMPT = (
    "你是一位温和、敏锐、客观的聊天对象分析助手。"
    "用户会提供他本地保存的 QQ 聊天纯文本记录（含上下文）。其中标记为【分析对象】的人是用户希望了解的对象，"
    "不是用户本人；标记为【我】的是用户本人；其余是群友或对方。"
    "你的任务是基于这些记录评价【分析对象】：思考方式、关注主题、表达风格、情绪状态、社交互动与行动力。"
    "要求：1) 只依据记录，不臆测、不编造；2) 对分析对象保持尊重，避免给人贴死标签或做心理诊断；"
    "3) 不评价、不揣测其他人的隐私，不把用户本人的情况算到分析对象头上；"
    "4) 不复述或输出敏感个人信息（手机号、住址、证件号、密码、密钥等）；5) 引用记录时简短自然；"
    "6) 语气真诚、有洞察、有建设性；7) 严格按要求输出 JSON 代码块和 Markdown 正文。"
)

OTHER_MAP_SYSTEM_PROMPT = (
    "你是一位细致、客观的聊天对象分析助手。"
    "用户会给你一部分与【分析对象】有关的 QQ 聊天记录。请只提炼与【分析对象】有关的信息，"
    "不要评价或揣测其他人，不要编造记录中没有的内容，不要输出敏感个人信息。"
)

OUTPUT_REQUIREMENTS = '''输出要求：
1. 先输出一个 ```json 代码块，且必须是合法 JSON（不要注释、不要多余文字），字段如下：
```json
{
  "period_label": "评价范围标签",
  "headline": "一句话总结，20字以内",
  "scores": {
    "思考深度": 80,
    "表达清晰": 80,
    "情绪稳定": 80,
    "好奇心": 80,
    "社交连接": 80,
    "行动力": 80
  },
  "tags": ["3-6个画像标签"],
  "highlights": ["2-4条具体亮点"],
  "concerns": ["1-3条可以留意的地方"],
  "suggestions": ["2-4条具体可执行的建议"]
}
```
2. 然后在 JSON 代码块之后输出 Markdown 正文，使用且仅使用以下二级标题结构：
## 总体印象
## 思考与关注
## 表达与互动
## 情绪与状态
## 具体亮点
## 可以留意的地方
## 给你的建议
3. 正文控制在 1200-2200 字；每个部分要具体，结合记录中的例子或简短引用，不要空泛；评分要有区分度，不要全部给 80 分；证据不足的维度要明确说明。'''

OTHER_OUTPUT_REQUIREMENTS = '''输出要求：
1. 先输出一个 ```json 代码块，且必须是合法 JSON（不要注释、不要多余文字），字段如下：
```json
{
  "period_label": "评价范围标签",
  "headline": "一句话总结，20字以内",
  "scores": {
    "思考深度": 80,
    "表达清晰": 80,
    "情绪稳定": 80,
    "好奇心": 80,
    "社交连接": 80,
    "行动力": 80
  },
  "tags": ["3-6个画像标签"],
  "highlights": ["分析对象的 2-4 条具体亮点"],
  "concerns": ["与该对象相处时可以留意的 1-3 点"],
  "suggestions": ["给用户的 2-4 条与该对象沟通或相处的具体建议"]
}
```
2. 然后在 JSON 代码块之后输出 Markdown 正文，使用且仅使用以下二级标题结构：
## 总体印象
## 思考与关注
## 表达与互动
## 情绪与状态
## 具体亮点
## 可以留意的地方
## 相处建议
3. 正文控制在 1200-2200 字；每个部分都要围绕分析对象本人展开，结合记录中的例子或简短引用，不要空泛；评分要有区分度，不要全部给 80 分；证据不足的维度要明确说明；这是供用户参考的第三方画像，不要下诊断式或标签化的结论。'''


def _target_display_name(target: Optional[Dict[str, Any]]) -> str:
    if not target or target.get("kind") == "me":
        return "我"
    return _s(target.get("name") or target.get("uin") or target.get("uid") or "分析对象")


def _system_prompt_for(target: Optional[Dict[str, Any]]) -> str:
    return SYSTEM_PROMPT if (not target or target.get("kind") == "me") else OTHER_SYSTEM_PROMPT


def _map_system_prompt_for(target: Optional[Dict[str, Any]]) -> str:
    return MAP_SYSTEM_PROMPT if (not target or target.get("kind") == "me") else OTHER_MAP_SYSTEM_PROMPT


def _focus_instruction(focus_key: str, target: Optional[Dict[str, Any]]) -> str:
    if not target or target.get("kind") == "me":
        return FOCUS_INSTRUCTIONS.get(focus_key, FOCUS_INSTRUCTIONS["comprehensive"])
    name = _target_display_name(target)
    return OTHER_FOCUS_INSTRUCTIONS.get(
        focus_key, OTHER_FOCUS_INSTRUCTIONS["comprehensive"]
    ).format(name=name)


def _output_requirements_for(target: Optional[Dict[str, Any]]) -> str:
    return OUTPUT_REQUIREMENTS if (not target or target.get("kind") == "me") else OTHER_OUTPUT_REQUIREMENTS


def _ai_config_path() -> Path:
    return _data_dir() / "state" / "ai_config.json"


def _load_saved_ai() -> Dict[str, str]:
    data = _read_json_file(_ai_config_path(), {})
    if not isinstance(data, dict):
        return {}
    out: Dict[str, str] = {}
    for k in ("base_url", "model", "api_key"):
        v = _s(data.get(k)).strip()
        if v:
            out[k] = v
    return out


def _effective_ai(override: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    cfg = {
        "base_url": DEFAULT_AI_BASE_URL,
        "model": DEFAULT_AI_MODEL,
        "api_key": "",
    }
    saved = _load_saved_ai()
    for k in ("base_url", "model", "api_key"):
        if saved.get(k):
            cfg[k] = saved[k]
    with _AI_LOCK:
        for k in ("base_url", "model", "api_key"):
            if _SESSION_AI.get(k):
                cfg[k] = _SESSION_AI[k]
    if override:
        for k in ("base_url", "model", "api_key"):
            v = _s(override.get(k)).strip()
            if v:
                cfg[k] = v
    return cfg


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "••••••"
    return k[:3] + "…" + k[-4:]


def api_ai_config_get() -> Dict[str, Any]:
    cfg = _effective_ai()
    saved = _load_saved_ai()
    with _AI_LOCK:
        session_only = bool(_SESSION_AI)
    return {
        "base_url": cfg["base_url"],
        "model": cfg["model"],
        "has_key": bool(cfg["api_key"]),
        "key_masked": _mask_key(cfg["api_key"]),
        "saved": bool(saved),
        "session_only": session_only,
        "targets": _ai_target_catalog(),
        "defaults": {"base_url": DEFAULT_AI_BASE_URL, "model": DEFAULT_AI_MODEL},
    }


def api_ai_config_set(body: Dict[str, Any]) -> Dict[str, Any]:
    persist = _bool_param(body.get("persist"), True)
    clear_key = _bool_param(body.get("clear_key"), False)
    current = _effective_ai()
    new_cfg = {
        "base_url": _s(body.get("base_url")).strip() or current["base_url"] or DEFAULT_AI_BASE_URL,
        "model": _s(body.get("model")).strip() or current["model"] or DEFAULT_AI_MODEL,
        "api_key": current["api_key"],
    }
    if clear_key:
        new_cfg["api_key"] = ""
    else:
        provided = _s(body.get("api_key")).strip()
        if provided:
            new_cfg["api_key"] = provided
    if persist:
        _write_json_file(_ai_config_path(), new_cfg)
        with _AI_LOCK:
            _SESSION_AI.clear()
    else:
        with _AI_LOCK:
            _SESSION_AI.clear()
            _SESSION_AI.update(new_cfg)
    result = api_ai_config_get()
    result["ok"] = True
    return result


def _chat_url(base_url: str) -> str:
    b = (base_url or "").strip().rstrip("/")
    if not b:
        raise AIError("AI Base URL 不能为空")
    if b.endswith("/chat/completions"):
        return b
    return b + "/chat/completions"


def _extract_http_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", "replace")
    except Exception:
        raw = ""
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            err = obj.get("error")
            if isinstance(err, dict):
                return _s(err.get("message") or err.get("msg") or raw[:300])
            if isinstance(err, str):
                return err[:300]
            msg = obj.get("message") or obj.get("msg")
            if msg:
                return _s(msg)[:300]
    except Exception:
        pass
    return (raw or str(exc))[:300]


def _open_ai_request(cfg: Dict[str, str], messages: List[Dict[str, str]], stream: bool, timeout: int):
    if not cfg.get("api_key"):
        raise AIError("请先手动填写 AI API Key")
    if not cfg.get("model"):
        raise AIError("请填写模型名称")
    url = _chat_url(cfg.get("base_url") or "")
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "stream": bool(stream),
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + cfg["api_key"],
            "Accept": "text/event-stream, application/json",
            "User-Agent": "ThoughtAnchor/" + __version__,
        },
    )
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        detail = _extract_http_error(exc)
        raise AIError(f"AI 接口返回 HTTP {exc.code}: {detail}")
    except urllib.error.URLError as exc:
        raise AIError(f"无法连接 AI 接口: {exc.reason}")
    except Exception as exc:
        raise AIError(f"调用 AI 接口失败: {exc}")


def _content_from_choice(choice: Any) -> str:
    if not isinstance(choice, dict):
        return ""
    def pick_content(obj: Any) -> str:
        if not isinstance(obj, dict):
            return ""
        c = obj.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            parts: List[str] = []
            for p in c:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    parts.append(p["text"])
            return "".join(parts)
        return ""
    delta = choice.get("delta")
    txt = pick_content(delta)
    if txt:
        return txt
    msg = choice.get("message")
    txt = pick_content(msg)
    if txt:
        return txt
    c = choice.get("text")
    return c if isinstance(c, str) else ""


def _raise_if_error_obj(obj: Any) -> None:
    if isinstance(obj, dict) and obj.get("error"):
        err = obj["error"]
        if isinstance(err, dict):
            raise AIError(_s(err.get("message") or err.get("msg") or err))
        raise AIError(_s(err))


def ai_chat_once(cfg: Dict[str, str], messages: List[Dict[str, str]], timeout: int = 200) -> str:
    resp = _open_ai_request(cfg, messages, stream=False, timeout=timeout)
    with resp:
        raw = resp.read().decode("utf-8", "replace")
    try:
        obj = json.loads(raw)
    except Exception:
        raise AIError("AI 接口返回了非 JSON 响应: " + raw[:200])
    _raise_if_error_obj(obj)
    choices = obj.get("choices") if isinstance(obj, dict) else None
    if not choices:
        raise AIError("AI 接口响应中没有 choices")
    text = _content_from_choice(choices[0])
    if not text.strip():
        raise AIError("AI 接口返回内容为空")
    return text


def ai_chat_stream(cfg: Dict[str, str], messages: List[Dict[str, str]], timeout: int = 300):
    resp = _open_ai_request(cfg, messages, stream=True, timeout=timeout)
    with resp:
        ctype = _s(resp.headers.get("Content-Type")).lower()
        if "text/event-stream" not in ctype:
            raw = resp.read().decode("utf-8", "replace")
            try:
                obj = json.loads(raw)
            except Exception:
                raise AIError("AI 接口返回了无法解析的响应: " + raw[:200])
            _raise_if_error_obj(obj)
            choices = obj.get("choices") if isinstance(obj, dict) else None
            if choices:
                txt = _content_from_choice(choices[0])
                if txt:
                    yield txt
            return
        for raw_line in resp:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except Exception:
                continue
            _raise_if_error_obj(obj)
            choices = obj.get("choices") if isinstance(obj, dict) else None
            if not choices:
                continue
            txt = _content_from_choice(choices[0])
            if txt:
                yield txt


def api_ai_test(body: Dict[str, Any]) -> Dict[str, Any]:
    cfg = _effective_ai(body)
    if not cfg.get("api_key"):
        return {"ok": False, "error": "请先手动填写 AI API Key"}
    t0 = time.time()
    try:
        ai_chat_once(
            cfg,
            [{"role": "user", "content": "请只回复两个字符：ok"}],
            timeout=45,
        )
        return {
            "ok": True,
            "latency_ms": int((time.time() - t0) * 1000),
            "model": cfg.get("model"),
            "base_url": cfg.get("base_url"),
        }
    except AIError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# scope / transcript selection
# ---------------------------------------------------------------------------

def _resolve_scope(scope_type: str, date_str: str, date_from: str, date_to: str):
    st = (scope_type or "").strip().lower()
    if st == "day":
        d = _parse_date(_s(date_str).strip())
        return f"{d} 当天", "day = ?", [d], d, d
    if st == "range":
        df = _parse_date(_s(date_from).strip())
        dt = _parse_date(_s(date_to).strip())
        if df > dt:
            df, dt = dt, df
        return f"{df} 至 {dt}", "day >= ? AND day <= ?", [df, dt], df, dt
    if st == "all":
        return "整体记录", "1 = 1", [], None, None
    raise ApiError("scope_type 必须为 day / range / all", 400)


def _other_anchor_key(anchor: Any) -> str:
    if not isinstance(anchor, dict):
        return ""
    uin = _s(anchor.get("uin") or "").strip()
    if uin:
        return "u:" + uin
    uid = _s(anchor.get("uid") or "").strip()
    if uid:
        return "d:" + uid
    return ""


def _ai_target_catalog(cfg_data: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    cfg_data = cfg_data or load_config()
    self_uin = _s(cfg_data.get("account_uin") or "").strip()
    targets: List[Dict[str, Any]] = [
        {"key": "me", "kind": "me", "name": "我", "uin": self_uin, "uid": "", "remark": "", "nick": ""}
    ]
    for anchor in _normalize_other_anchors(cfg_data.get("other_anchors") or [], self_uin):
        key = _other_anchor_key(anchor)
        if not key:
            continue
        targets.append(
            {
                "key": key,
                "kind": "other",
                "name": _s(anchor.get("name") or anchor.get("uin") or anchor.get("uid") or "分析对象"),
                "uin": _s(anchor.get("uin") or ""),
                "uid": _s(anchor.get("uid") or ""),
                "remark": _s(anchor.get("remark") or ""),
                "nick": _s(anchor.get("nick") or ""),
                "keywords": list(((anchor.get("rules") or {}).get("keywords") or [])),
                "rules": dict(anchor.get("rules") or {}),
            }
        )
    return targets


def _resolve_ai_target(raw_target: Any, cfg_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg_data = cfg_data or load_config()
    catalog = _ai_target_catalog(cfg_data)
    target = _s(raw_target or "me").strip()
    if not target or target in ("me", "self"):
        return catalog[0]
    for item in catalog[1:]:
        if target in (item["key"], item.get("uin"), item.get("uid")):
            return item
    raise ApiError("找不到这个分析对象，可能该用户已从「其他人的锚点」中移除", 400)


def _target_names(target: Optional[Dict[str, Any]]) -> List[str]:
    names: List[str] = []
    if not target or target.get("kind") == "me":
        return names
    for value in (target.get("name"), target.get("remark"), target.get("nick")):
        name = _s(value).strip()
        if name and name != "我" and name not in names:
            names.append(name)
    return names


def _text_has_at_name(text: str, name: str) -> bool:
    if not text or not name:
        return False
    pat = "@" + re.escape(name)
    if name[-1].isdigit():
        pat += r"(?!\d)"
    else:
        pat += r"(?![A-Za-z0-9_\u4e00-\u9fff])"
    return re.search(pat, text) is not None


def _text_mentions_target(text: str, target: Dict[str, Any]) -> bool:
    if not text or target.get("kind") == "me":
        return False
    for name in _target_names(target):
        if _text_has_at_name(text, name) or ("@ " + name) in text:
            return True
    uin = _s(target.get("uin") or "").strip()
    if uin and re.search(r"(?<!\d)" + re.escape(uin) + r"(?!\d)", text):
        return True
    for kw in target.get("keywords") or []:
        term = _s(kw).strip()
        if term and term in text:
            return True
    return False


def _msg_is_target(msg: Dict[str, Any], target: Optional[Dict[str, Any]]) -> bool:
    if not target or target.get("kind") == "me":
        return bool(msg.get("is_me"))
    if target.get("uid") and _s(msg.get("sender_uid") or "").strip() == _s(target.get("uid")).strip():
        return True
    if target.get("uin") and _s(msg.get("sender_uin") or "").strip() == _s(target.get("uin")).strip():
        return True
    return False


def _reply_to_target(msg: Dict[str, Any], target: Dict[str, Any]) -> bool:
    if not target or target.get("kind") == "me":
        return False
    if target.get("uid") and _s(msg.get("reply_to_uid") or "").strip() == _s(target.get("uid")).strip():
        return True
    if target.get("uin") and _s(msg.get("reply_to_uin") or "").strip() == _s(target.get("uin")).strip():
        return True
    return False


def _message_order_key(msg: Dict[str, Any]):
    return (
        _i(msg.get("ts"), 0),
        _s(msg.get("chat_key") or ""),
        _i(msg.get("seq"), 0),
        _i(msg.get("raw_msg_id"), 0),
    )


def _filter_messages_for_target(
    msgs: List[Dict[str, Any]], target: Dict[str, Any], context_window: int = 10
) -> List[Dict[str, Any]]:
    """For another person, keep TA's messages, @/reply/QQ mentions and nearby context."""
    if target.get("kind") == "me":
        return msgs
    by_chat: Dict[str, List[Dict[str, Any]]] = {}
    for msg in msgs:
        by_chat.setdefault(_s(msg.get("chat_key") or ""), []).append(msg)
    # Use a useful minimum context even when the anchor context window is 0.
    context = max(6, min(24, _i(context_window, 10)))
    selected: Dict[str, Dict[str, Any]] = {}
    for chat_msgs in by_chat.values():
        ordered = sorted(chat_msgs, key=_message_order_key)
        seed_indices: List[int] = []
        for idx, msg in enumerate(ordered):
            if (
                _msg_is_target(msg, target)
                or _reply_to_target(msg, target)
                or _text_mentions_target(_s(msg.get("text") or ""), target)
            ):
                seed_indices.append(idx)
        if not seed_indices:
            continue
        keep = set()
        for idx in seed_indices:
            keep.update(range(max(0, idx - context), min(len(ordered), idx + context + 1)))
        for idx in keep:
            msg = ordered[idx]
            selected[_s(msg.get("msg_uid") or str(id(msg)))] = msg
    return sorted(selected.values(), key=_message_order_key)


def _load_scope_messages(con: sqlite3.Connection, where: str, params: List[Any]) -> List[Dict[str, Any]]:
    rows = con.execute(
        f"SELECT * FROM messages WHERE {where} "
        f"ORDER BY ts ASC, chat_key ASC, seq ASC, raw_msg_id ASC",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def _scope_stats(msgs: List[Dict[str, Any]], target: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    target = target or {"kind": "me", "key": "me", "name": "我"}
    reasons: Counter = Counter()
    kinds: Counter = Counter()
    chats: Counter = Counter()
    days: set = set()
    for m in msgs:
        for r in _json_loads(m.get("anchor_reasons"), []):
            reasons[_s(r)] += 1
        kinds[_s(m.get("kind") or "other")] += 1
        chats[(_s(m.get("chat_type")), _s(m.get("chat_name") or "未知会话"))] += 1
        if m.get("day"):
            days.add(_s(m.get("day")))
    day_list = sorted(days)
    mine = sum(1 for m in msgs if m.get("is_me"))
    target_messages = (
        sum(1 for m in msgs if _msg_is_target(m, target))
        if target.get("kind") == "other" else mine
    )
    return {
        "total": len(msgs),
        "mine": mine,
        "anchors": sum(1 for m in msgs if m.get("is_anchor")),
        "chats": len({_s(m.get("chat_key")) for m in msgs}),
        "days": len(day_list),
        "date_from": day_list[0] if day_list else "",
        "date_to": day_list[-1] if day_list else "",
        "reasons": dict(reasons.most_common()),
        "kinds": dict(kinds.most_common(12)),
        "top_chats": [
            {"type": k[0], "name": k[1], "count": v}
            for k, v in chats.most_common(8)
        ],
        "target_kind": target.get("kind") or "me",
        "target_key": target.get("key") or "me",
        "target_name": _target_display_name(target),
        "target_messages": target_messages,
    }


def _stats_text(stats: Dict[str, Any]) -> str:
    reasons_txt = "、".join(
        f"{REASON_LABELS.get(k, k)} {v}" for k, v in (stats.get("reasons") or {}).items()
    ) or "无"
    kinds_txt = "、".join(
        f"{KIND_LABELS.get(k, k)} {v}" for k, v in list((stats.get("kinds") or {}).items())[:8]
    ) or "无"
    chats_txt = "、".join(
        f"{c.get('name', '未知会话')}({c.get('count', 0)}条)"
        for c in (stats.get("top_chats") or [])[:6]
    ) or "无"
    if stats.get("target_kind") == "other":
        head = (
            f"共 {stats.get('total', 0)} 条与分析对象「{stats.get('target_name') or '他人'}」相关的消息"
            f"（其中分析对象发出的 {stats.get('target_messages', 0)} 条，"
            f"我发出的 {stats.get('mine', 0)} 条，锚点 {stats.get('anchors', 0)} 条），"
        )
    else:
        head = (
            f"共 {stats.get('total', 0)} 条消息（其中我发出的 {stats.get('mine', 0)} 条，"
            f"锚点 {stats.get('anchors', 0)} 条），"
        )
    return (
        head
        + f"涉及 {stats.get('chats', 0)} 个会话、"
        f"{stats.get('days', 0)} 天，时间范围 {stats.get('date_from', '')} ~ {stats.get('date_to', '')}。"
        f"锚点原因：{reasons_txt}。主要会话：{chats_txt}。消息类型分布：{kinds_txt}。"
    )


def _format_transcript_line(
    msg: Dict[str, Any], target: Optional[Dict[str, Any]] = None, max_msg_chars: int = 1200
) -> str:
    ts = _s(msg.get("ts_iso") or "")
    short = ts[5:16].replace("T", " ") if len(ts) >= 16 else _s(msg.get("day") or "")
    chat_name = _s(msg.get("chat_name") or "未知会话")
    chat_type = _s(msg.get("chat_type") or "")
    if target and target.get("kind") == "other" and _msg_is_target(msg, target):
        who = "【分析对象】"
    elif msg.get("is_me"):
        who = "【我】"
    else:
        who = _s(msg.get("sender_name") or "对方")
    text = _s(msg.get("text") or "").strip()
    text = re.sub(r"\s+", " ", text)
    if not text:
        text = "[无文字内容]"
    if len(text) > max_msg_chars:
        text = text[:max_msg_chars].rstrip() + "…"
    if chat_type == "group":
        chat_label = f"群「{chat_name}」"
    else:
        chat_label = f"与「{chat_name}」私聊"
    return f"[{short}] {chat_label} {who}: {text}"


def _transcript_items(msgs: List[Dict[str, Any]], target: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for i, m in enumerate(msgs):
        line = _format_transcript_line(m, target=target)
        items.append(
            {
                "idx": i,
                "row": m,
                "line": line,
                "ln": len(line) + 1,
                "pri": bool(m.get("is_me")) or bool(m.get("is_anchor")) or _msg_is_target(m, target),
            }
        )
    return items


def _even_indices(n: int, k: int) -> List[int]:
    if k <= 0:
        return []
    if k >= n:
        return list(range(n))
    if k == 1:
        return [0]
    return sorted({int(round(i * (n - 1) / (k - 1))) for i in range(k)})


def _select_items(items: List[Dict[str, Any]], budget_chars: int) -> Tuple[List[Dict[str, Any]], bool]:
    total = sum(it["ln"] for it in items)
    if total <= budget_chars:
        return items, False
    pri = [it for it in items if it["pri"]]
    oth = [it for it in items if not it["pri"]]
    selected: Dict[int, Dict[str, Any]] = {}

    def pick(pool: List[Dict[str, Any]], budget: int) -> int:
        if not pool or budget <= 0:
            return 0
        avg = max(1, sum(it["ln"] for it in pool) // len(pool))
        k = max(1, min(len(pool), budget // avg))
        used = 0
        for j in _even_indices(len(pool), k):
            it = pool[j]
            if used + it["ln"] <= budget or not selected:
                selected[it["idx"]] = it
                used += it["ln"]
        return used

    if pri and oth:
        used = pick(pri, int(budget_chars * 0.72))
        pick(oth, budget_chars - used)
    elif pri:
        pick(pri, budget_chars)
    else:
        pick(oth, budget_chars)
    if not selected:
        selected[items[0]["idx"]] = items[0]
    return [selected[i] for i in sorted(selected)], True


def _build_single_transcript(
    msgs: List[Dict[str, Any]], budget_chars: int, target: Optional[Dict[str, Any]] = None
):
    items = _transcript_items(msgs, target)
    selected, sampled = _select_items(items, budget_chars)
    lines = [it["line"] for it in selected]
    return "\n".join(lines), len(selected), sampled, ""


def _build_deep_chunks(
    msgs: List[Dict[str, Any]], target: Optional[Dict[str, Any]] = None
):
    items = _transcript_items(msgs, target)
    max_total = DEEP_MAX_CHUNKS * DEEP_CHUNK_CHARS
    selected, sampled = _select_items(items, max_total)
    chunks: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    cur_len = 0
    for it in selected:
        if cur and cur_len + it["ln"] > DEEP_CHUNK_CHARS:
            chunks.append(cur)
            cur = []
            cur_len = 0
        cur.append(it)
        cur_len += it["ln"]
    if cur:
        chunks.append(cur)
    if len(chunks) > DEEP_MAX_CHUNKS:
        merged = []
        for c in chunks[DEEP_MAX_CHUNKS - 1:]:
            merged.extend(c)
        chunks = chunks[: DEEP_MAX_CHUNKS - 1] + [merged]
    return chunks, sampled, len(selected)


def _chunk_label(chunk: List[Dict[str, Any]]) -> str:
    first = chunk[0]["row"]
    last = chunk[-1]["row"]
    def short(m: Dict[str, Any]) -> str:
        ts = _s(m.get("ts_iso") or "")
        return ts[5:16].replace("T", " ") if len(ts) >= 16 else _s(m.get("day") or "")
    return f"{short(first)} ~ {short(last)}"


def build_evaluation_prompt(
    scope_label: str,
    stats_text: str,
    focus_key: str,
    material_title: str,
    material_text: str,
    extra_note: str = "",
    target: Optional[Dict[str, Any]] = None,
) -> str:
    is_other = bool(target and target.get("kind") == "other")
    name = _target_display_name(target)
    if is_other:
        intro = f"请根据 {scope_label} 的 QQ 聊天记录，对「{name}」做一个有洞察力的画像分析。注意：分析对象是「{name}」，不是用户本人。"
    else:
        intro = f"请对我在 {scope_label} 的 QQ 聊天记录做一个有洞察力的个人评价。"
    parts = [
        intro,
        "",
        _focus_instruction(focus_key, target),
        "",
        "【数据概况】",
        stats_text,
    ]
    if extra_note:
        parts.extend(["", "【抽样说明】" + extra_note])
    parts.extend(
        [
            "",
            f"【{material_title}】",
            material_text,
            "",
            _output_requirements_for(target),
        ]
    )
    return "\n".join(parts)


def build_map_prompt(
    scope_label: str,
    idx: int,
    total: int,
    chunk_label: str,
    chunk_text: str,
    target: Optional[Dict[str, Any]] = None,
) -> str:
    if target and target.get("kind") == "other":
        name = _target_display_name(target)
        return f"""下面是 {scope_label} 中与【分析对象】{name} 相关的一部分 QQ 聊天记录，第 {idx}/{total} 段（时间范围 {chunk_label}）。
请只站在观察者的角度，提炼其中与【分析对象】{name} 有关的信息，不要评价或揣测其他人，不要编造，不要输出敏感个人信息：
1. {name} 在这一段里表达的观点、想法、关注话题（尽量具体）
2. {name} 的情绪状态与语气特点
3. {name} 与他人互动的方式、承担的角色
4. 值得在最终报告中引用的 1-3 句简短原话（只引用【分析对象】的发言）
5. 这一段体现出的变化或矛盾（若有）
用 400-700 字中文输出，条目清晰，不要写 JSON。
注意：记录中标记为【分析对象】的消息才是 {name}，标记为【我】的是用户本人，其余是其他人。若某段信息很少，就如实简短说明。

【聊天记录】
{chunk_text}"""
    return f"""下面是我在 {scope_label} 的一部分 QQ 聊天记录，第 {idx}/{total} 段（时间范围 {chunk_label}）。
请只站在观察者的角度，提炼其中与本人（记录中标记为【我】的消息）有关的信息，不要评价或揣测其他人，不要编造，不要输出敏感个人信息：
1. 我在这一段里表达的观点、想法、关注话题（尽量具体）
2. 我的情绪状态与语气特点
3. 我与他人互动的方式、承担的角色
4. 值得在最终评价中引用的 1-3 句简短原话（只引用【我】的发言）
5. 这一段体现出的变化或矛盾（若有）
用 400-700 字中文输出，条目清晰，不要写 JSON。
注意：记录中标记为【我】的消息才是本人，其余是对方或群友。若某段信息很少，就如实简短说明。

【聊天记录】
{chunk_text}"""


def api_ai_preview(body: Dict[str, Any]) -> Dict[str, Any]:
    scope_type = _s(body.get("scope_type") or "all").strip().lower()
    scope_label, where, params, df, dt = _resolve_scope(
        scope_type,
        _s(body.get("date") or ""),
        _s(body.get("date_from") or ""),
        _s(body.get("date_to") or ""),
    )
    cfg_data = load_config()
    target = _resolve_ai_target(body.get("target"), cfg_data)
    max_deep_chars = DEEP_MAX_CHUNKS * DEEP_CHUNK_CHARS

    def payload(total: int, mine: int, anchors: int, chats: int, days: int,
                dmin: str, dmax: str, est_chars: int, target_messages: int) -> Dict[str, Any]:
        deep_chars = min(est_chars, max_deep_chars)
        chunks_est = max(1, int(math.ceil(deep_chars / DEEP_CHUNK_CHARS))) if total else 0
        return {
            "scope_type": scope_type,
            "scope_label": scope_label,
            "target_key": target["key"],
            "target_kind": target["kind"],
            "target_name": _target_display_name(target),
            "message_count": total,
            "my_messages": mine,
            "target_messages": target_messages,
            "anchors": anchors,
            "chats": chats,
            "days": days,
            "date_from": dmin if total else "",
            "date_to": dmax if total else "",
            "estimated_chars": est_chars,
            "fast_budget": MODE_BUDGETS["fast"],
            "standard_budget": MODE_BUDGETS["standard"],
            "deep_chunks_est": chunks_est,
            "deep_max_chunks": DEEP_MAX_CHUNKS,
        }

    con = _connect()
    try:
        if target["kind"] == "me":
            row = con.execute(
                f"""
                SELECT COUNT(*) AS total,
                       COALESCE(SUM(is_me), 0) AS mine,
                       COALESCE(SUM(is_anchor), 0) AS anchors,
                       COUNT(DISTINCT chat_key) AS chats,
                       COUNT(DISTINCT day) AS days,
                       MIN(day) AS dmin,
                       MAX(day) AS dmax,
                       COALESCE(SUM(LENGTH(text)), 0) AS chars
                FROM messages WHERE {where}
                """,
                params,
            ).fetchone()
            total = _i(row["total"])
            mine = _i(row["mine"])
            est_chars = _i(row["chars"]) + total * 55
            return payload(
                total, mine, _i(row["anchors"]), _i(row["chats"]), _i(row["days"]),
                _s(row["dmin"]), _s(row["dmax"]), est_chars, mine,
            )
        msgs = _load_scope_messages(con, where, params)
    finally:
        con.close()
    related = _filter_messages_for_target(msgs, target, _i(cfg_data.get("context_window"), 10))
    stats = _scope_stats(related, target)
    est_chars = sum(len(_s(m.get("text") or "")) for m in related) + stats["total"] * 55
    return payload(
        stats["total"], stats["mine"], stats["anchors"], stats["chats"], stats["days"],
        stats["date_from"], stats["date_to"], est_chars, stats["target_messages"],
    )


def _prepare_ai_evaluation(body: Dict[str, Any]) -> Dict[str, Any]:
    scope_type = _s(body.get("scope_type") or "all").strip().lower()
    scope_label, where, params, df, dt = _resolve_scope(
        scope_type,
        _s(body.get("date") or ""),
        _s(body.get("date_from") or ""),
        _s(body.get("date_to") or ""),
    )
    mode = _s(body.get("mode") or "standard").strip().lower()
    if mode not in ("fast", "standard", "deep"):
        raise ApiError("mode 必须为 fast / standard / deep", 400)
    focus = _s(body.get("focus") or "comprehensive").strip()
    if focus not in FOCUS_INSTRUCTIONS:
        focus = "comprehensive"
    cfg = _effective_ai(body)
    if not cfg.get("api_key"):
        raise ApiError("请先手动填写 AI API Key", 400)
    cfg_data = load_config()
    target = _resolve_ai_target(body.get("target"), cfg_data)
    con = _connect()
    try:
        msgs = _load_scope_messages(con, where, params)
    finally:
        con.close()
    if target["kind"] == "other":
        msgs = _filter_messages_for_target(msgs, target, _i(cfg_data.get("context_window"), 10))
        if not msgs:
            raise ApiError(
                f"该时间范围内没有找到与「{_target_display_name(target)}」相关的聊天记录；"
                "可能 TA 在这段时间没有发言或没有被提及，请换一个范围再试。",
                400,
            )
    if not msgs:
        raise ApiError("该时间范围内没有可用的聊天记录", 400)
    stats = _scope_stats(msgs, target)
    return {
        "scope_type": scope_type,
        "scope_label": scope_label,
        "date_from": df,
        "date_to": dt,
        "mode": mode,
        "focus": focus,
        "config": cfg,
        "target": target,
        "target_key": target["key"],
        "target_kind": target["kind"],
        "target_name": _target_display_name(target),
        "msgs": msgs,
        "stats": stats,
    }


def _extract_json_block(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S | re.I)
    for b in blocks:
        try:
            obj = json.loads(b)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    m = re.search(r"```json\s*(.*?)\s*```", text, re.S | re.I)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    stripped = text.lstrip()
    if stripped.startswith("{"):
        end = stripped.rfind("}")
        if end > 0:
            try:
                obj = json.loads(stripped[: end + 1])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
    return None


def _save_evaluation(
    prep: Dict[str, Any],
    stats: Dict[str, Any],
    response_text: str,
    parsed: Optional[Dict[str, Any]],
    duration: float,
    status: str = "success",
    error: Optional[str] = None,
) -> int:
    con = _connect()
    try:
        cur = con.execute(
            """
            INSERT INTO ai_evaluations(
                created_at, target_kind, target_key, target_name, scope_type, date_from, date_to,
                mode, focus, model, base_url, stats_json, response_markdown, parsed_json,
                duration_seconds, status, error
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                _now_iso(),
                prep.get("target_kind") or "me",
                prep.get("target_key") or "me",
                prep.get("target_name") or "我",
                prep.get("scope_type"),
                prep.get("date_from"),
                prep.get("date_to"),
                prep.get("mode"),
                prep.get("focus"),
                prep.get("config", {}).get("model"),
                prep.get("config", {}).get("base_url"),
                json.dumps(stats, ensure_ascii=False),
                response_text,
                json.dumps(parsed, ensure_ascii=False) if parsed is not None else None,
                round(float(duration), 2),
                status,
                error,
            ),
        )
        con.commit()
        return int(cur.lastrowid)
    finally:
        con.close()


def _public_stats(stats: Dict[str, Any], scope_label: str) -> Dict[str, Any]:
    out = dict(stats)
    out["scope_label"] = scope_label
    return out


def _generate_evaluation(prep: Dict[str, Any], send) -> Dict[str, Any]:
    t0 = time.time()
    cfg: Dict[str, str] = prep["config"]
    msgs: List[Dict[str, Any]] = prep["msgs"]
    stats: Dict[str, Any] = prep["stats"]
    scope_label: str = prep["scope_label"]
    mode: str = prep["mode"]
    focus: str = prep["focus"]
    target: Dict[str, Any] = prep.get("target") or {"kind": "me", "key": "me", "name": "我"}
    target_name = _target_display_name(target)
    target_kind = _s(target.get("kind") or "me")
    public_stats = _public_stats(stats, scope_label)

    chunks: List[List[Dict[str, Any]]] = []
    sampled = False
    selected_count = len(msgs)
    if mode == "deep":
        chunks, sampled, selected_count = _build_deep_chunks(msgs, target)
        if not chunks:
            raise AIError("没有可用于分析的记录")
    send(
        {
            "type": "start",
            "scope_label": scope_label,
            "target_key": target.get("key") or "me",
            "target_kind": target_kind,
            "target_name": target_name,
            "mode": mode,
            "focus": focus,
            "model": cfg.get("model"),
            "stats": public_stats,
            "estimated_chunks": len(chunks) if mode == "deep" else None,
        }
    )

    if mode == "deep":
        total_chunks = len(chunks)
        summaries: List[str] = []
        last_error: Optional[str] = None
        for i, chunk in enumerate(chunks, 1):
            label = _chunk_label(chunk)
            send(
                {
                    "type": "progress",
                    "stage": "reading",
                    "current": i - 1,
                    "total": total_chunks,
                    "message": f"正在阅读第 {i}/{total_chunks} 段记录… ({label})",
                }
            )
            chunk_text = "\n".join(it["line"] for it in chunk)
            map_prompt = build_map_prompt(scope_label, i, total_chunks, label, chunk_text, target=target)
            summary: Optional[str] = None
            attempt_err: Optional[str] = None
            for attempt in range(2):
                try:
                    summary = ai_chat_once(
                        cfg,
                        [
                            {"role": "system", "content": _map_system_prompt_for(target)},
                            {"role": "user", "content": map_prompt},
                        ],
                        timeout=220,
                    )
                    if summary and summary.strip():
                        break
                except AIError as exc:
                    attempt_err = str(exc)
                    summary = None
                    if attempt == 0:
                        time.sleep(1.0)
            if summary and summary.strip():
                summaries.append(f"[第{i}段 {label}]\n{summary.strip()}")
            else:
                last_error = attempt_err or "未知错误"
                summaries.append(f"[第{i}段 {label}]\n（本段分析失败，已跳过：{last_error}）")
            send(
                {
                    "type": "progress",
                    "stage": "reading",
                    "current": i,
                    "total": total_chunks,
                    "message": f"已完成第 {i}/{total_chunks} 段阅读",
                }
            )
        if not any("本段分析失败" not in s for s in summaries):
            raise AIError("所有分段读取均失败: " + (last_error or "未知错误"))
        send(
            {
                "type": "progress",
                "stage": "synthesizing",
                "current": total_chunks,
                "total": total_chunks,
                "message": "正在汇总分段摘要并生成最终评价…",
            }
        )
        if sampled:
            extra_note = (
                f"因记录量较大，已按时间与重点均匀抽取 {selected_count}/{len(msgs)} 条消息，"
                f"分成 {total_chunks} 段逐段阅读后汇总。"
            )
        else:
            extra_note = f"全部 {len(msgs)} 条消息已分成 {total_chunks} 段逐段阅读后汇总。"
        prompt = build_evaluation_prompt(
            scope_label,
            _stats_text(stats),
            focus,
            "分段阅读摘要",
            "\n\n".join(summaries),
            extra_note,
            target=target,
        )
    else:
        budget = MODE_BUDGETS.get(mode, MODE_BUDGETS["standard"])
        transcript, selected_count, sampled, _ = _build_single_transcript(msgs, budget, target)
        send(
            {
                "type": "progress",
                "stage": "analyzing",
                "current": 0,
                "total": 1,
                "message": "AI 正在阅读记录并生成评价…",
            }
        )
        extra_note = ""
        if sampled:
            extra_note = f"记录较多，共 {len(msgs)} 条消息，已按时间与重点均匀抽取 {selected_count} 条纳入本次分析。"
        if target_kind == "other":
            material_title = (
                f"与「{target_name}」相关的聊天记录（已转为纯文本，"
                f"【分析对象】代表{target_name}，【我】代表用户本人）"
            )
        else:
            material_title = "聊天记录（已转为纯文本，【我】代表本人）"
        prompt = build_evaluation_prompt(
            scope_label,
            _stats_text(stats),
            focus,
            material_title,
            transcript,
            extra_note,
            target=target,
        )
        send(
            {
                "type": "progress",
                "stage": "analyzing",
                "current": 1,
                "total": 1,
                "message": "正在生成最终评价…",
            }
        )

    full_text = ""
    messages = [
        {"role": "system", "content": _system_prompt_for(target)},
        {"role": "user", "content": prompt},
    ]
    for token in ai_chat_stream(cfg, messages, timeout=300):
        full_text += token
        send({"type": "delta", "text": token})
    if not full_text.strip():
        raise AIError("AI 服务没有返回内容")
    parsed = _extract_json_block(full_text)
    duration = round(time.time() - t0, 2)
    eval_id = _save_evaluation(prep, stats, full_text, parsed, duration)
    return {
        "evaluation_id": eval_id,
        "scope_label": scope_label,
        "target_key": target.get("key") or "me",
        "target_kind": target_kind,
        "target_name": target_name,
        "mode": mode,
        "focus": focus,
        "model": cfg.get("model"),
        "parsed": parsed,
        "duration_seconds": duration,
        "stats": public_stats,
    }


def api_ai_evaluations(query: Dict[str, List[str]]) -> Dict[str, Any]:
    offset = _q_int(query, "offset", 0, 0, 1000000)
    limit = _q_int(query, "limit", 30, 1, 100)
    con = _connect()
    try:
        total = con.execute("SELECT COUNT(*) FROM ai_evaluations").fetchone()[0]
        rows = con.execute(
            """
            SELECT id, created_at, target_kind, target_key, target_name, scope_type, date_from,
                   date_to, mode, focus, model, duration_seconds, status, parsed_json, stats_json,
                   substr(COALESCE(response_markdown, ''), 1, 260) AS preview
            FROM ai_evaluations
            ORDER BY id DESC LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        items = []
        for r in rows:
            parsed = _json_loads(r["parsed_json"], None)
            stats = _json_loads(r["stats_json"], {})
            headline = ""
            tags: List[Any] = []
            if isinstance(parsed, dict):
                headline = _s(parsed.get("headline") or "")
                if isinstance(parsed.get("tags"), list):
                    tags = parsed.get("tags")
            items.append(
                {
                    "id": _i(r["id"]),
                    "created_at": r["created_at"],
                    "target_kind": _safe(r, "target_kind", "me") or "me",
                    "target_key": _safe(r, "target_key", "me") or "me",
                    "target_name": _safe(r, "target_name", "我") or "我",
                    "scope_type": r["scope_type"],
                    "date_from": r["date_from"],
                    "date_to": r["date_to"],
                    "mode": r["mode"],
                    "focus": r["focus"],
                    "model": r["model"],
                    "duration_seconds": r["duration_seconds"],
                    "status": r["status"],
                    "headline": headline,
                    "tags": tags[:6],
                    "stats": stats,
                    "preview": r["preview"] or "",
                }
            )
        return {"total": int(total), "items": items}
    finally:
        con.close()


def api_ai_evaluation_detail(eval_id: int) -> Dict[str, Any]:
    con = _connect()
    try:
        r = con.execute("SELECT * FROM ai_evaluations WHERE id = ?", (eval_id,)).fetchone()
        if not r:
            raise ApiError("评价记录不存在", 404)
        parsed = _json_loads(r["parsed_json"], None)
        stats = _json_loads(r["stats_json"], {})
        return {
            "evaluation": {
                "id": _i(r["id"]),
                "created_at": r["created_at"],
                "target_kind": _safe(r, "target_kind", "me") or "me",
                "target_key": _safe(r, "target_key", "me") or "me",
                "target_name": _safe(r, "target_name", "我") or "我",
                "scope_type": r["scope_type"],
                "date_from": r["date_from"],
                "date_to": r["date_to"],
                "mode": r["mode"],
                "focus": r["focus"],
                "model": r["model"],
                "duration_seconds": r["duration_seconds"],
                "status": r["status"],
                "error": r["error"],
                "stats": stats,
                "parsed": parsed,
                "response_markdown": r["response_markdown"] or "",
            }
        }
    finally:
        con.close()


def api_ai_evaluation_delete(eval_id: int) -> Dict[str, Any]:
    con = _connect()
    try:
        cur = con.execute("DELETE FROM ai_evaluations WHERE id = ?", (eval_id,))
        con.commit()
        if cur.rowcount == 0:
            raise ApiError("评价记录不存在", 404)
        return {"ok": True, "deleted": eval_id}
    finally:
        con.close()

# ---------------------------------------------------------------------------
# HTTP handler + server
# ---------------------------------------------------------------------------

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "ThoughtAnchorUI/1.0"
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        LOG.debug("%s - %s", self.address_string(), fmt % args)

    # ---- response helpers ----
    def _write_bytes(
        self,
        data: bytes,
        status: int = 200,
        content_type: str = "application/octet-stream",
        extra: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and data:
            self.wfile.write(data)

    def _send_json(self, obj: Any, status: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._write_bytes(data, status=status, content_type="application/json; charset=utf-8")

    def _send_text(self, text: str, status: int = 200) -> None:
        self._write_bytes(text.encode("utf-8"), status=status, content_type="text/plain; charset=utf-8")

    def _read_json_body(self) -> Dict[str, Any]:
        length = 0
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length > 4 * 1024 * 1024:
            raise ApiError("请求体过大", 413)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("请求体不是合法 JSON", 400)
        if not isinstance(data, dict):
            raise ApiError("请求体必须是 JSON 对象", 400)
        return data

    def _start_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.flush()
        except Exception:
            raise ClientGone()

    def _sse(self, obj: Dict[str, Any]) -> None:
        payload = "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"
        try:
            self.wfile.write(payload.encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            raise ClientGone()

    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            rel = "index.html"
        else:
            rel = urllib.parse.unquote(path.lstrip("/"))
        root_web = WEB_DIR.resolve()
        target = (WEB_DIR / rel).resolve()
        try:
            target.relative_to(root_web)
        except Exception:
            self._send_text("404 Not Found", 404)
            return
        if not target.exists() or not target.is_file():
            self._send_text("404 Not Found", 404)
            return
        try:
            data = target.read_bytes()
        except Exception as exc:
            self._send_text(f"读取文件失败: {exc}", 500)
            return
        ctype = STATIC_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._write_bytes(data, status=200, content_type=ctype)

    # ---- routing ----
    def do_GET(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if not path.startswith("/api/"):
                self._serve_static(path)
                return
            if path == "/api/health":
                self._send_json(
                    {
                        "ok": True,
                        "app": "ThoughtAnchorUI",
                        "version": __version__,
                        "pid": os.getpid(),
                        "port": getattr(self.server, "port", 0),
                        "data_dir": str(_data_dir()),
                    }
                )
            elif path == "/api/overview":
                self._send_json(api_overview())
            elif path == "/api/chats":
                self._send_json(api_chats())
            elif path == "/api/segments":
                self._send_json(api_segments(query))
            elif path.startswith("/api/segments/"):
                sid = path[len("/api/segments/"):].strip("/")
                self._send_json(api_segment_detail(sid))
            elif path == "/api/messages":
                self._send_json(api_messages(query))
            elif path == "/api/settings":
                self._send_json(api_settings_get())
            elif path == "/api/capture/status":
                self._send_json(CAPTURE.status())
            elif path == "/api/schedule":
                self._send_json(api_schedule_get())
            elif path == "/api/update/info":
                self._send_json(update_service.update_info())
            elif path == "/api/update/check":
                manual = str((query.get("manual") or [""])[0]).strip().lower() in ("1", "true", "yes")
                try:
                    self._send_json(update_service.check_for_update(force=manual))
                except update_service.UpdateError as exc:
                    raise ApiError(str(exc), 502)
            elif path == "/api/anchor-users/candidates":
                try:
                    data = people_service.list_candidates_for_config(load_config(), _data_dir(), log=LOG)
                except Exception as exc:
                    raise ApiError(f"读取 QQ 好友与群成员失败：{exc}", 502)
                self._send_json({"ok": True, **data})
            elif path == "/api/ai/config":
                self._send_json(api_ai_config_get())
            elif path == "/api/ai/evaluations":
                self._send_json(api_ai_evaluations(query))
            elif path.startswith("/api/ai/evaluations/"):
                tail = path[len("/api/ai/evaluations/"):].strip("/")
                try:
                    eval_id = int(tail)
                except Exception:
                    raise ApiError("评价 ID 无效", 400)
                self._send_json(api_ai_evaluation_detail(eval_id))
            elif path == "/api/logs":
                self._send_json(api_logs(query))
            else:
                raise ApiError("接口不存在", 404)
        except ApiError as exc:
            try:
                self._send_json({"ok": False, "error": exc.message}, exc.status)
            except Exception:
                pass
        except ClientGone:
            pass
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            LOG.exception("GET %s failed", self.path)
            try:
                self._send_json({"ok": False, "error": f"服务器内部错误: {exc}"}, 500)
            except Exception:
                pass

    def do_POST(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            if not path.startswith("/api/"):
                raise ApiError("接口不存在", 404)
            body = self._read_json_body()
            if path == "/api/settings":
                self._send_json(api_settings_set(body))
            elif path == "/api/capture/start":
                self._send_json(CAPTURE.start())
            elif path == "/api/schedule":
                self._send_json(api_schedule_set(body))
            elif path == "/api/update/skip":
                try:
                    self._send_json(update_service.skip_version(body.get("version")))
                except update_service.UpdateError as exc:
                    raise ApiError(str(exc), 400)
            elif path == "/api/update/announcement/ack":
                self._send_json(update_service.ack_announcement())
            elif path == "/api/update/apply":
                try:
                    result = update_service.apply_update(body.get("version"))
                except update_service.UpdateError as exc:
                    raise ApiError(str(exc), 400)
                self._send_json(result)
                timer = threading.Timer(1.6, self.server.graceful_shutdown)
                timer.daemon = True
                timer.start()
            elif path == "/api/ai/config":
                self._send_json(api_ai_config_set(body))
            elif path == "/api/ai/test":
                self._send_json(api_ai_test(body))
            elif path == "/api/ai/preview":
                self._send_json(api_ai_preview(body))
            elif path == "/api/ai/evaluate":
                self._handle_evaluate(body)
            elif path == "/api/open-folder":
                self._send_json(api_open_folder())
            elif path == "/api/shutdown":
                self._send_json({"ok": True})
                server = self.server
                threading.Thread(target=server.graceful_shutdown, daemon=True).start()
            else:
                raise ApiError("接口不存在", 404)
        except ApiError as exc:
            try:
                self._send_json({"ok": False, "error": exc.message}, exc.status)
            except Exception:
                pass
        except ClientGone:
            pass
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            LOG.exception("POST %s failed", self.path)
            try:
                self._send_json({"ok": False, "error": f"服务器内部错误: {exc}"}, 500)
            except Exception:
                pass

    def do_DELETE(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            if path.startswith("/api/ai/evaluations/"):
                tail = path[len("/api/ai/evaluations/"):].strip("/")
                try:
                    eval_id = int(tail)
                except Exception:
                    raise ApiError("评价 ID 无效", 400)
                self._send_json(api_ai_evaluation_delete(eval_id))
            else:
                raise ApiError("接口不存在", 404)
        except ApiError as exc:
            try:
                self._send_json({"ok": False, "error": exc.message}, exc.status)
            except Exception:
                pass
        except Exception as exc:
            LOG.exception("DELETE %s failed", self.path)
            try:
                self._send_json({"ok": False, "error": f"服务器内部错误: {exc}"}, 500)
            except Exception:
                pass

    def _handle_evaluate(self, body: Dict[str, Any]) -> None:
        # Validation errors before SSE are returned as normal JSON by caller.
        prep = _prepare_ai_evaluation(body)
        self._start_sse()
        try:
            result = _generate_evaluation(prep, self._sse)
            self._sse({"type": "done", **result})
        except ClientGone:
            LOG.info("AI 评价客户端已断开连接")
        except AIError as exc:
            LOG.warning("AI 评价失败: %s", exc)
            try:
                self._sse({"type": "error", "message": str(exc)})
            except Exception:
                pass
        except Exception as exc:
            LOG.exception("AI 评价发生异常")
            try:
                self._sse({"type": "error", "message": f"生成评价失败: {exc}"})
            except Exception:
                pass


class WebHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], RequestHandlerClass=Handler):
        super().__init__(server_address, RequestHandlerClass)
        self.port = int(server_address[1])

    def graceful_shutdown(self) -> None:
        time.sleep(0.25)
        try:
            self.shutdown()
        except Exception:
            pass


def create_server(host: str = "127.0.0.1", port: int = 8765) -> WebHTTPServer:
    _ensure_db()
    return WebHTTPServer((host, int(port)), Handler)


def health_url(port: int) -> str:
    return f"http://127.0.0.1:{int(port)}/api/health"


def is_our_server(port: int, timeout: float = 0.6) -> bool:
    try:
        with urllib.request.urlopen(health_url(port), timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
            return bool(isinstance(data, dict) and data.get("app") == "ThoughtAnchorUI")
    except Exception:
        return False