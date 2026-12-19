from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from .store import SCHEMA_VERSION, connect_db

LOG = logging.getLogger("qqrec.export")


def _msg_to_json(row: Any, chat: Dict[str, Any]) -> Dict[str, Any]:
    reasons = []
    try:
        reasons = json.loads(row["anchor_reasons"] or "[]")
    except Exception:
        pass
    reply = None
    if row["reply_to_uin"] or row["reply_to_uid"] or row["reply_to_msg_id"] or row["reply_preview"]:
        try:
            reply_to_name = row["reply_to_name"]
        except Exception:
            reply_to_name = None
        reply = {
            "to_uin": row["reply_to_uin"],
            "to_name": reply_to_name,
            "to_uid": row["reply_to_uid"],
            "to_msg_id": row["reply_to_msg_id"],
            "preview": row["reply_preview"],
        }
    return {
        "msg_uid": row["msg_uid"],
        "raw_msg_id": row["raw_msg_id"],
        "chat_key": row["chat_key"],
        "chat_type": row["chat_type"],
        "chat_name": row["chat_name"] or chat.get("name") or "",
        "time": row["ts_iso"],
        "ts": row["ts"],
        "day": row["day"],
        "seq": row["seq"],
        "sender": {
            "uid": row["sender_uid"],
            "uin": row["sender_uin"],
            "name": row["sender_name"],
            "is_me": bool(row["is_me"]),
        },
        "kind": row["kind"],
        "text": row["text"],
        "is_anchor": bool(row["is_anchor"]),
        "anchor_reasons": reasons,
        "reply": reply,
    }


def export_jsonl(db_path: Path, out_dir: Path) -> Dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    con = connect_db(db_path)
    try:
        chats = {r["chat_key"]: dict(r) for r in con.execute("SELECT * FROM chats")}
        segs = con.execute("SELECT * FROM segments ORDER BY start_ts, chat_key, segment_id").fetchall()
        seg_messages = con.execute(
            """
            SELECT sm.segment_id, sm.position, m.*
            FROM segment_messages sm
            JOIN messages m ON m.msg_uid = sm.msg_uid
            ORDER BY sm.segment_id, sm.position
            """
        ).fetchall()
        by_seg: Dict[str, List[Any]] = {}
        seg_ids_by_msg: Dict[str, List[str]] = {}
        for r in seg_messages:
            by_seg.setdefault(r["segment_id"], []).append(r)
            seg_ids_by_msg.setdefault(r["msg_uid"], []).append(r["segment_id"])

        seg_path = out_dir / "segments.jsonl"
        msg_path = out_dir / "messages.jsonl"
        chat_path = out_dir / "chats.json"
        manifest_path = out_dir / "manifest.json"

        seg_count = 0
        with open(seg_path, "w", encoding="utf-8") as sf:
            for seg in segs:
                sid = seg["segment_id"]
                chat = chats.get(seg["chat_key"], {})
                rows = by_seg.get(sid, [])
                msgs = [_msg_to_json(r, chat) for r in rows]
                start_iso = msgs[0]["time"] if msgs else ""
                end_iso = msgs[-1]["time"] if msgs else ""
                obj = {
                    "schema_version": SCHEMA_VERSION,
                    "segment_id": sid,
                    "chat": {
                        "key": seg["chat_key"],
                        "type": seg["chat_type"],
                        "name": seg["chat_name"] or chat.get("name") or "",
                    },
                    "start_time": start_iso,
                    "end_time": end_iso,
                    "start_ts": seg["start_ts"],
                    "end_ts": seg["end_ts"],
                    "message_count": seg["message_count"],
                    "anchor_count": seg["anchor_count"],
                    "messages": msgs,
                }
                sf.write(json.dumps(obj, ensure_ascii=False) + "\n")
                seg_count += 1

        msg_count = 0
        with open(msg_path, "w", encoding="utf-8") as mf:
            rows = con.execute("SELECT * FROM messages ORDER BY ts, chat_key, seq").fetchall()
            for r in rows:
                obj = _msg_to_json(r, chats.get(r["chat_key"], {}))
                obj["segment_ids"] = seg_ids_by_msg.get(r["msg_uid"], [])
                mf.write(json.dumps(obj, ensure_ascii=False) + "\n")
                msg_count += 1

        chat_list = []
        for ck in sorted(chats.keys()):
            c = chats[ck]
            chat_list.append({
                "chat_key": c["chat_key"],
                "chat_type": c["chat_type"],
                "name": c["name"],
                "remark": c["remark"],
                "peer_uid": c["peer_uid"],
                "peer_uin": c["peer_uin"],
                "self_message_count": c["self_message_count"],
                "anchor_count": c["anchor_count"],
                "first_ts": c["first_ts"],
                "last_ts": c["last_ts"],
            })
        chat_path.write_text(json.dumps(chat_list, ensure_ascii=False, indent=2), encoding="utf-8")

        manifest = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source": "ThoughtAnchor (local QQ NTQQ database)",
            "counts": {
                "chats": len(chat_list),
                "segments": seg_count,
                "messages": msg_count,
            },
            "files": {
                "segments": "segments.jsonl",
                "messages": "messages.jsonl",
                "chats": "chats.json",
            },
            "notes": {
                "segments": "每行一个片段（锚点 + 前后上下文），包含完整 messages 数组，适合前端直接渲染时间线。",
                "messages": "每行一条消息，带 segment_ids 与 anchor_reasons。",
                "text": "所有消息均已转为纯文本，图片/文件/语音等只保留占位文字。",
            },
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest
    finally:
        con.close()
