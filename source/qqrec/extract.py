from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .config import expand_placeholders
from .render import render_message
from .sqlcipher_reader import sqlite_uri_ro

LOG = logging.getLogger("qqrec.extract")

REASON_KEYS = (
    "self_sent", "at_me", "reply_to_me", "qq_mentioned", "text_mentioned",
    "keyword_mentioned", "at_all", "other_sent", "other_at", "other_reply",
    "other_qq", "other_keyword",
)


def _open_ro(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(sqlite_uri_ro(path), uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name=? LIMIT 1", (name,)
    ).fetchone()
    return row is not None


def _table_cols(con: sqlite3.Connection, table: str) -> Set[str]:
    return {str(r[1]) for r in con.execute(f'PRAGMA table_info("{table}")')}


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
    if isinstance(v, (bytes, bytearray)):
        try:
            return bytes(v).decode("utf-8")
        except Exception:
            return ""
    return str(v)


def _chunks(seq: List[Any], size: int = 400) -> Iterable[List[Any]]:
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _fmt_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


class ChatContext:
    def __init__(self, snapshots: Dict[str, Path], account_uin: int, cfg: Dict[str, Any]):
        self.snapshots = snapshots
        self.account_uin = int(account_uin)
        self.cfg = cfg
        self.log = LOG
        self.now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        tz_name = str(cfg.get("timezone") or "").strip()
        self.tz = ZoneInfo(tz_name) if tz_name else None

        self.my_uid: Optional[str] = None
        self.my_nickname: str = ""
        self.profile_by_uid: Dict[str, Dict[str, Any]] = {}
        self.profile_by_uin: Dict[int, Dict[str, Any]] = {}
        self.uid_to_uin: Dict[str, int] = {}
        self.group_names: Dict[int, str] = {}
        self.members: Dict[Tuple[int, str], Dict[str, Any]] = {}
        self.member_by_uin: Dict[Tuple[int, int], Dict[str, Any]] = {}
        self.recent_names: Dict[str, Dict[str, str]] = {}
        self.file_lookup: Dict[int, Tuple[str, int]] = {}
        self.at_me_map: Dict[int, Dict[str, Any]] = {}

    # ---------- loading lookups ----------
    def load_lookups(self) -> None:
        p = self.snapshots.get("profile_info.db")
        if p and Path(p).exists():
            con = _open_ro(Path(p))
            try:
                if _table_exists(con, "profile_info_v6"):
                    cols = _table_cols(con, "profile_info_v6")
                    def col(c: str) -> str:
                        return f"[{c}]" if c in cols else "NULL"
                    q = f"SELECT {col('1000')} AS uid, {col('1002')} AS uin, {col('20002')} AS nick, {col('20009')} AS remark FROM profile_info_v6"
                    for r in con.execute(q):
                        uid = _s(r["uid"]).strip()
                        uin = _i(r["uin"], 0)
                        info = {
                            "uid": uid,
                            "uin": uin,
                            "nick": _s(r["nick"]).strip(),
                            "remark": _s(r["remark"]).strip(),
                        }
                        if uid:
                            self.profile_by_uid[uid] = info
                        if uin:
                            self.profile_by_uin[uin] = info
            finally:
                con.close()

        gp = self.snapshots.get("group_info.db")
        if gp and Path(gp).exists():
            con = _open_ro(Path(gp))
            try:
                if _table_exists(con, "group_list"):
                    for r in con.execute("SELECT [60001],[60007] FROM group_list"):
                        g = _i(r[0], 0)
                        name = _s(r[1]).strip()
                        if g and name:
                            self.group_names[g] = name
                if _table_exists(con, "group_detail_info_ver1"):
                    for r in con.execute("SELECT [60001],[60007] FROM group_detail_info_ver1"):
                        g = _i(r[0], 0)
                        name = _s(r[1]).strip()
                        if g and name and g not in self.group_names:
                            self.group_names[g] = name
                if _table_exists(con, "group_member3"):
                    cols = _table_cols(con, "group_member3")
                    def gcol(c: str) -> str:
                        return f"[{c}]" if c in cols else "NULL"
                    q = f"SELECT {gcol('60001')} g,{gcol('1000')} uid,{gcol('1002')} uin,{gcol('20002')} nick,{gcol('64029')} card FROM group_member3"
                    for r in con.execute(q):
                        g = _i(r["g"], 0)
                        uid = _s(r["uid"]).strip()
                        if g and uid:
                            mem = {
                                "uin": _i(r["uin"], 0),
                                "nick": _s(r["nick"]).strip(),
                                "card": _s(r["card"]).strip(),
                            }
                            self.members[(g, uid)] = mem
                            if mem["uin"]:
                                self.member_by_uin[(g, mem["uin"])] = mem
            finally:
                con.close()

        fp = self.snapshots.get("files_in_chat.db")
        if fp and Path(fp).exists():
            con = _open_ro(Path(fp))
            try:
                if _table_exists(con, "files_in_chat_table"):
                    cols = _table_cols(con, "files_in_chat_table")
                    def fcol(c: str) -> str:
                        return f"[{c}]" if c in cols else "NULL"
                    q = f"SELECT {fcol('40001')} mid,{fcol('45402')} name,{fcol('45405')} size FROM files_in_chat_table"
                    for r in con.execute(q):
                        mid = _i(r["mid"], 0)
                        if mid:
                            self.file_lookup[mid] = (_s(r["name"]).strip(), _i(r["size"], 0))
            finally:
                con.close()

        np_ = self.snapshots.get("nt_msg.db")
        if np_ and Path(np_).exists():
            con = _open_ro(Path(np_))
            try:
                if _table_exists(con, "nt_uid_mapping_table"):
                    for r in con.execute("SELECT [48902],[1002] FROM nt_uid_mapping_table"):
                        uid = _s(r[0]).strip()
                        uin = _i(r[1], 0)
                        if uid and uin:
                            self.uid_to_uin[uid] = uin
                if _table_exists(con, "recent_contact_v3_table"):
                    for r in con.execute(
                        "SELECT [40021],[40094],[40095],[41135],[40091] FROM recent_contact_v3_table"
                    ):
                        peer = _s(r[0]).strip()
                        if peer:
                            self.recent_names[peer] = {
                                "nick": _s(r[1]).strip(),
                                "remark": _s(r[3]).strip() or _s(r[2]).strip(),
                                "title": _s(r[4]).strip(),
                            }
                if _table_exists(con, "group_at_me_msg"):
                    for r in con.execute(
                        "SELECT [40001],[40027],[40020],[40100],[40050],[40003] FROM group_at_me_msg"
                    ):
                        mid = _i(r[0], 0)
                        if mid:
                            self.at_me_map[mid] = {
                                "group": _i(r[1], 0),
                                "sender_uid": _s(r[2]).strip(),
                                "code": _i(r[3], 0),
                                "ts": _i(r[4], 0),
                                "seq": _i(r[5], 0),
                            }
            finally:
                con.close()

        # Resolve my uid / nickname
        me = self.profile_by_uin.get(self.account_uin)
        if me:
            self.my_uid = me["uid"] or None
            self.my_nickname = me["nick"] or ""
        if not self.my_uid:
            for uid, uin in self.uid_to_uin.items():
                if uin == self.account_uin:
                    self.my_uid = uid
                    break
        if not self.my_uid:
            # last resort: infer from recent contact rows
            me2 = self.recent_names.get("")
        if not self.my_nickname and self.my_uid:
            info = self.profile_by_uid.get(self.my_uid)
            if info:
                self.my_nickname = info.get("nick") or ""

    # ---------- helpers ----------
    def _ts_fields(self, ts: int) -> Tuple[str, str]:
        if ts <= 0:
            return "", ""
        dt = datetime.fromtimestamp(ts, tz=self.tz) if self.tz else datetime.fromtimestamp(ts).astimezone()
        return dt.isoformat(timespec="seconds"), dt.strftime("%Y-%m-%d")

    def _chat_key(self, chat_type: str, peer_uid: str, group_uin: int, peer_uin: int) -> str:
        if chat_type == "group":
            g = group_uin or _i(peer_uid, 0)
            return f"group:{g}"
        peer = peer_uid or str(peer_uin or "")
        return f"c2c:{peer}"

    def _resolve_chat_name(self, chat: Dict[str, Any]) -> Tuple[str, str]:
        if chat["chat_type"] == "c2c":
            peer_uid = chat.get("peer_uid") or ""
            peer_uin = _i(chat.get("peer_uin"), 0)
            prof = self.profile_by_uid.get(peer_uid) or (self.profile_by_uin.get(peer_uin) if peer_uin else None)
            if prof:
                if not peer_uin:
                    peer_uin = _i(prof.get("uin"), 0)
                remark = prof.get("remark") or ""
                name = remark or prof.get("nick") or str(peer_uin or peer_uid or "未知好友")
                return name, remark
            if self.my_uid and peer_uid == self.my_uid:
                return "（自己）", ""
            rn = self.recent_names.get(peer_uid)
            if rn:
                remark = rn.get("remark") or ""
                name = remark or rn.get("nick") or rn.get("title") or str(peer_uin or peer_uid)
                return name, remark
            return str(peer_uin or peer_uid or "未知好友"), ""
        g = _i(chat.get("group_uin"), 0)
        name = self.group_names.get(g) or ""
        if not name:
            rn = self.recent_names.get(str(g))
            if rn:
                name = rn.get("title") or ""
        return name or f"群 {g}", ""

    def _resolve_sender_name(self, chat: Dict[str, Any], meta: Dict[str, Any]) -> str:
        uid = meta.get("sender_uid") or ""
        uin = _i(meta.get("sender_uin"), 0)
        if chat["chat_type"] == "group":
            g = _i(chat.get("group_uin"), 0)
            mem = self.members.get((g, uid))
            if mem:
                name = mem.get("card") or mem.get("nick") or ""
                if name:
                    return name
            prof = self.profile_by_uid.get(uid) or (self.profile_by_uin.get(uin) if uin else None)
            if prof:
                name = prof.get("remark") or prof.get("nick") or ""
                if name:
                    return name
        else:
            prof = self.profile_by_uid.get(uid) or (self.profile_by_uin.get(uin) if uin else None)
            if prof:
                name = prof.get("remark") or prof.get("nick") or ""
                if name:
                    return name
            if self.my_uid and uid == self.my_uid and self.my_nickname:
                return self.my_nickname
        name = (meta.get("name_b") or meta.get("name_a") or "").strip()
        if name:
            return name
        if uin:
            return str(uin)
        return uid or "未知"

    def _resolve_name_by_uin(self, chat: Dict[str, Any], uin: Any) -> str:
        try:
            q_uin = int(uin)
        except Exception:
            return ""
        if q_uin <= 0:
            return ""
        if chat.get("chat_type") == "group":
            g = _i(chat.get("group_uin"), 0)
            mem = self.member_by_uin.get((g, q_uin))
            if mem:
                name = mem.get("card") or mem.get("nick") or ""
                if name:
                    return name
        prof = self.profile_by_uin.get(q_uin)
        if prof:
            name = prof.get("remark") or prof.get("nick") or ""
            if name:
                return name
        return ""

    def _collect_my_names(self, rules: Dict[str, Any]) -> List[str]:
        names: List[str] = []
        def add(x: Any) -> None:
            s = _s(x).strip()
            if s and "{" not in s and s not in names:
                names.append(s)
        add(self.my_nickname)
        for (g, uid), mem in self.members.items():
            if self.my_uid and uid == self.my_uid:
                add(mem.get("card"))
                add(mem.get("nick"))
        for x in rules.get("at_me_names") or []:
            add(expand_placeholders(x, {"my_uin": self.account_uin, "my_nickname": self.my_nickname or ""}))
        return names

    def _collect_other_target_names(self, uid: str, uin: int, extra: Iterable[Any] = ()) -> List[str]:
        names: List[str] = []
        def add(x: Any) -> None:
            s = _s(x).strip()
            if s and "{" not in s and s not in names:
                names.append(s)
        for x in extra:
            add(x)
        infos: List[Dict[str, Any]] = []
        if uid and uid in self.profile_by_uid:
            infos.append(self.profile_by_uid[uid])
        if uin and uin in self.profile_by_uin:
            infos.append(self.profile_by_uin[uin])
        for info in infos:
            add(info.get("nick"))
            add(info.get("remark"))
        for (_g, muid), mem in self.members.items():
            if (uid and muid == uid) or (uin and _i(mem.get("uin"), 0) == uin):
                add(mem.get("card"))
                add(mem.get("nick"))
        return names

    # ---------- main extraction ----------
    def extract(self) -> Dict[str, Any]:
        self.load_lookups()
        if not self.my_uid:
            self.log.warning("未能从资料库解析出当前账号的 UID；将仅按 QQ 号判断是否本人")
        self.log.info(
            "账号 %s: 我的 UID=%s, 昵称=%s", self.account_uin, self.my_uid or "?", self.my_nickname or "?"
        )

        nt_snapshot = self.snapshots.get("nt_msg.db")
        if not nt_snapshot:
            raise RuntimeError("缺少 nt_msg.db 快照")

        con = _open_ro(Path(nt_snapshot))
        try:
            return self._extract_from_nt(con)
        finally:
            con.close()

    def _extract_from_nt(self, con: sqlite3.Connection) -> Dict[str, Any]:
        ctx = {"my_uin": self.account_uin, "my_nickname": self.my_nickname or ""}
        rules = expand_placeholders(self.cfg.get("anchor_rules") or {}, ctx)
        window = max(0, _i(self.cfg.get("context_window"), 10))

        # ----- extra anchor users (each with its own rules) -----
        other_specs: List[Dict[str, Any]] = []
        for raw in self.cfg.get("other_anchors") or []:
            if not isinstance(raw, dict):
                continue
            uid_s = _s(raw.get("uid") or "").strip()
            uin_s = _s(raw.get("uin") or "").strip()
            if not uin_s:
                info = self.profile_by_uid.get(uid_s) if uid_s else None
                if info:
                    uin_s = str(_i(info.get("uin"), 0) or "")
            if uin_s.isdigit() and not uid_s:
                info = self.profile_by_uin.get(_i(uin_s, 0))
                if info:
                    uid_s = _s(info.get("uid")).strip()
            if not uin_s.isdigit():
                uin_s = ""
            uin_i = _i(uin_s, 0)
            if not uin_i and not uid_s:
                continue
            if (uin_i and uin_i == self.account_uin) or (self.my_uid and uid_s == self.my_uid):
                continue
            rr = raw.get("rules") if isinstance(raw.get("rules"), dict) else {}
            kws: List[str] = []
            for x in rr.get("keywords") or []:
                term = _s(x).strip()
                if term and "{" not in term and term not in kws:
                    kws.append(term)
            at_names = self._collect_other_target_names(
                uid_s, uin_i, [raw.get("name"), raw.get("remark"), raw.get("nick")]
            )
            other_specs.append(
                {
                    "name": _s(raw.get("name") or raw.get("remark") or raw.get("nick") or "他人").strip() or "他人",
                    "uid": uid_s,
                    "uin": uin_i,
                    "user_sent": bool(rr.get("user_sent", True)),
                    "at_user": bool(rr.get("at_user", True)),
                    "reply_to_user": bool(rr.get("reply_to_user", True)),
                    "qq_mentioned": bool(rr.get("qq_mentioned", True)) and bool(uin_i),
                    "keywords": kws,
                    "at_names": at_names,
                    "include_at_all": bool(rr.get("include_at_all", False)),
                }
            )
        if other_specs:
            self.log.info("额外锚点用户: %s", ", ".join(f"{s['name']}({s['uin'] or s['uid']})" for s in other_specs))

        # ----- load message metadata (no blobs) -----
        base_cols = [
            "40001", "40002", "40003", "40010", "40011", "40012", "40013",
            "40020", "40021", "40027", "40030", "40033", "40040", "40041",
            "40050", "40090", "40093", "40850", "40851",
        ]
        chats: Dict[str, Dict[str, Any]] = {}
        meta_by_key: Dict[Tuple[str, int], Dict[str, Any]] = {}
        msgid_owner: Dict[int, Tuple[str, int]] = {}
        scanned = 0

        for table, chat_type in (("c2c_msg_table", "c2c"), ("group_msg_table", "group")):
            if not _table_exists(con, table):
                self.log.warning("消息表不存在: %s", table)
                continue
            cols = _table_cols(con, table)
            exprs = [f"[{c}]" if c in cols else f"NULL AS [{c}]" for c in base_cols]
            has_blob = "40800" in cols
            blob_expr = "CASE WHEN [40800] IS NULL THEN 0 ELSE 1 END AS has_blob" if has_blob else "0 AS has_blob"
            q = f'SELECT {", ".join(exprs)}, {blob_expr} FROM "{table}"'
            for r in con.execute(q):
                scanned += 1
                ts = _i(r["40050"], 0)
                blob_flag = _i(r["has_blob"], 0)
                if ts == 0 and not blob_flag:
                    continue
                msg_id = _i(r["40001"], 0)
                if not msg_id:
                    continue
                sender_uid = _s(r["40020"]).strip()
                sender_uin = _i(r["40033"], 0)
                is_me = bool(self.my_uid and sender_uid == self.my_uid) or (
                    bool(self.account_uin and sender_uin == self.account_uin)
                )
                peer_uid = _s(r["40021"]).strip()
                group_uin = _i(r["40027"], 0) if chat_type == "group" else 0
                peer_uin = _i(r["40030"], 0)
                if chat_type == "c2c":
                    if not peer_uin and peer_uid:
                        prof = self.profile_by_uid.get(peer_uid)
                        if prof:
                            peer_uin = _i(prof.get("uin"), 0)
                    if peer_uid and peer_uid == (self.my_uid or ""):
                        peer_uin = peer_uin or self.account_uin
                chat_key = self._chat_key(chat_type, peer_uid, group_uin, peer_uin)
                chat = chats.get(chat_key)
                if chat is None:
                    chat = {
                        "chat_key": chat_key,
                        "chat_type": chat_type,
                        "peer_uid": peer_uid,
                        "peer_uin": peer_uin,
                        "group_uin": group_uin,
                        "raw_chat_type": _i(r["40010"], 0),
                        "msgs": [],
                    }
                    chats[chat_key] = chat
                else:
                    if not chat.get("peer_uid") and peer_uid:
                        chat["peer_uid"] = peer_uid
                    if not chat.get("peer_uin") and peer_uin:
                        chat["peer_uin"] = peer_uin
                    if not chat.get("group_uin") and group_uin:
                        chat["group_uin"] = group_uin

                meta = {
                    "msg_id": msg_id,
                    "table": table,
                    "chat_type": chat_type,
                    "chat_key": chat_key,
                    "ts": ts,
                    "seq": _i(r["40003"], 0),
                    "sender_uid": sender_uid,
                    "sender_uin": sender_uin,
                    "is_me": is_me,
                    "peer_uid": peer_uid,
                    "peer_uin": peer_uin,
                    "group_uin": group_uin,
                    "raw_type_1": _i(r["40011"], 0),
                    "raw_type_2": _i(r["40012"], 0),
                    "raw_type_3": _i(r["40013"], 0),
                    "reply_seq_hint": _i(r["40850"], 0),
                    "reply_time_hint": _i(r["40851"], 0),
                    "name_a": _s(r["40090"]).strip(),
                    "name_b": _s(r["40093"]).strip(),
                    "has_blob": bool(blob_flag),
                }
                chat["msgs"].append(meta)
                key = (table, msg_id)
                if key in meta_by_key:
                    continue
                meta_by_key[key] = meta
                if msg_id in msgid_owner:
                    self.log.warning("发现重复消息 ID %s（跨表），后一条将以表名区分存储", msg_id)
                else:
                    msgid_owner[msg_id] = key

        for chat in chats.values():
            chat["msgs"].sort(key=lambda m: (m["ts"] if m["ts"] > 0 else -1, m["seq"], m["msg_id"]))

        # global lookup by msg_id for group_at_me / anchors (msg ids unique)
        meta_by_msgid: Dict[int, Dict[str, Any]] = {}
        for (table, mid), m in meta_by_key.items():
            if mid not in meta_by_msgid:
                meta_by_msgid[mid] = m

        # ----- anchor detection -----
        anchors: Dict[int, Set[str]] = defaultdict(set)

        if rules.get("self_sent", True):
            for chat in chats.values():
                for m in chat["msgs"]:
                    if m["is_me"]:
                        anchors[m["msg_id"]].add("self_sent")

        for spec in other_specs:
            if not spec["user_sent"]:
                continue
            for chat in chats.values():
                for m in chat["msgs"]:
                    if (spec["uid"] and m.get("sender_uid") == spec["uid"]) or (
                        spec["uin"] and _i(m.get("sender_uin"), 0) == spec["uin"]
                    ):
                        anchors[m["msg_id"]].add("other_sent")

        # group_at_me_msg: code 6/7 = reply/@ me; 1/3 = @all (not anchor unless configured)
        at_me_enabled = bool(rules.get("at_me", True))
        include_at_all = bool(rules.get("include_at_all", False))
        include_at_all_any = include_at_all or any(bool(s.get("include_at_all")) for s in other_specs)
        for mid, at in self.at_me_map.items():
            if mid not in meta_by_msgid:
                continue
            code = at.get("code")
            if at_me_enabled and code in (6, 7):
                anchors[mid].add("at_me")
            if include_at_all_any and code in (1, 3, 7):
                anchors[mid].add("at_all")

        text_terms: List[str] = []
        for t in rules.get("text_terms") or []:
            s = _s(t).strip()
            if s and "{" not in s and s not in text_terms:
                text_terms.append(s)
        keywords: List[str] = []
        for t in rules.get("keywords") or []:
            s = _s(t).strip()
            if s and "{" not in s and s not in keywords:
                keywords.append(s)
        at_names = self._collect_my_names(rules)

        def contains_text_term(text: str, term: str) -> bool:
            if not term:
                return False
            if term.isdigit():
                return re.search(r"(?<!\d)" + re.escape(term) + r"(?!\d)", text) is not None
            return term in text

        def contains_at_name(text: str, name: str) -> bool:
            if not name:
                return False
            pat = "@" + re.escape(name)
            if name[-1].isdigit():
                pat += r"(?!\d)"
            else:
                pat += r"(?![A-Za-z0-9_\u4e00-\u9fff])"
            return re.search(pat, text) is not None

        # candidate prefilter substrings (raw UTF-8 inside protobuf text elements)
        prefilter_subs: List[bytes] = []
        for t in text_terms:
            prefilter_subs.append(t.encode("utf-8"))
        for n in at_names:
            prefilter_subs.append(("@ " + n).encode("utf-8"))
            prefilter_subs.append(("@" + n).encode("utf-8"))
        for k in keywords:
            prefilter_subs.append(k.encode("utf-8"))
        for spec in other_specs:
            if spec["qq_mentioned"] and spec["uin"]:
                prefilter_subs.append(str(spec["uin"]).encode("utf-8"))
            if spec["at_user"]:
                for n in spec["at_names"]:
                    prefilter_subs.append(("@ " + n).encode("utf-8"))
                    prefilter_subs.append(("@" + n).encode("utf-8"))
            for k in spec["keywords"]:
                prefilter_subs.append(k.encode("utf-8"))
        if include_at_all_any:
            prefilter_subs.append("@全体成员".encode("utf-8"))
        # dedupe preserving order
        seen_sub = set()
        uniq_subs = []
        for b in prefilter_subs:
            if b and b not in seen_sub:
                seen_sub.add(b)
                uniq_subs.append(b)

        primary_reply_enabled = bool(rules.get("reply_to_me", True))
        any_reply_scan = primary_reply_enabled or any(bool(s.get("reply_to_user")) for s in other_specs)
        render_cache: Dict[Tuple[str, int], Dict[str, Any]] = {}

        for table in ("c2c_msg_table", "group_msg_table"):
            if not _table_exists(con, table):
                continue
            cols = _table_cols(con, table)
            if "40800" not in cols:
                continue
            where_parts: List[str] = []
            params: List[Any] = []
            if any_reply_scan and "40850" in cols:
                where_parts.append("[40850] > 0")
            for sub in uniq_subs:
                where_parts.append("instr([40800], ?) > 0")
                params.append(sub)
            if not where_parts:
                continue
            q = (
                f'SELECT [40001] FROM "{table}" WHERE [40800] IS NOT NULL AND ('
                + " OR ".join(where_parts) + ")"
            )
            cand_ids: List[int] = []
            for r in con.execute(q, params):
                mid = _i(r[0], 0)
                if mid and mid not in cand_ids:
                    cand_ids.append(mid)
            if not cand_ids:
                continue
            self.log.info("候选消息 %s: %d 条", table, len(cand_ids))
            for chunk in _chunks(cand_ids, 400):
                ph = ",".join("?" * len(chunk))
                rows = con.execute(
                    f'SELECT [40001],[40800],[40900] FROM "{table}" WHERE [40001] IN ({ph})', chunk
                ).fetchall()
                for rr in rows:
                    mid = _i(rr[0], 0)
                    b40800 = rr[1]
                    b40900 = rr[2]
                    rendered = render_message(b40800, b40900, file_lookup=self.file_lookup, msg_id=mid)
                    render_cache[(table, mid)] = rendered
                    # Match against real message content and quoted preview only;
                    # never against the synthetic "[回复 <uin>]" display prefix.
                    content_all = rendered.get("content_text") or ""
                    preview_all = rendered.get("reply_preview") or ""
                    check_text = content_all
                    if preview_all and preview_all not in check_text:
                        check_text += " " + preview_all

                    if primary_reply_enabled:
                        ruin = rendered.get("reply_to_uin")
                        ruid = rendered.get("reply_to_uid")
                        if (ruin and _i(ruin) == self.account_uin) or (
                            self.my_uid and ruid and ruid == self.my_uid
                        ):
                            anchors[mid].add("reply_to_me")

                    reply_uin = _i(rendered.get("reply_to_uin"), 0)
                    reply_uid = _s(rendered.get("reply_to_uid")).strip()
                    for term in text_terms:
                        if contains_text_term(check_text, term):
                            if term == str(self.account_uin):
                                anchors[mid].add("qq_mentioned")
                            else:
                                anchors[mid].add("text_mentioned")
                    for name in at_names:
                        if contains_at_name(check_text, name):
                            anchors[mid].add("at_me")
                            break
                    for kw in keywords:
                        if kw in check_text:
                            anchors[mid].add("keyword_mentioned")
                    if include_at_all and "@全体成员" in check_text:
                        anchors[mid].add("at_all")

                    for spec in other_specs:
                        if spec["reply_to_user"] and (
                            (spec["uin"] and reply_uin == spec["uin"])
                            or (spec["uid"] and reply_uid and reply_uid == spec["uid"])
                        ):
                            anchors[mid].add("other_reply")
                        if spec["qq_mentioned"] and spec["uin"] and contains_text_term(check_text, str(spec["uin"])):
                            anchors[mid].add("other_qq")
                        if spec["at_user"]:
                            for name in spec["at_names"]:
                                if contains_at_name(check_text, name):
                                    anchors[mid].add("other_at")
                                    break
                        for kw in spec["keywords"]:
                            if kw in check_text:
                                anchors[mid].add("other_keyword")
                                break
                        if spec["include_at_all"] and "@全体成员" in check_text:
                            anchors[mid].add("at_all")

        self.log.info(
            "锚点统计: %d 条消息，原因 %s",
            len(anchors),
            dict((k, sum(1 for v in anchors.values() if k in v)) for k in REASON_KEYS),
        )

        # ----- build context windows and merge into segments -----
        segments_raw: List[Dict[str, Any]] = []
        selected_pairs: Set[Tuple[str, int]] = set()
        for chat_key in sorted(chats.keys()):
            chat = chats[chat_key]
            msgs = chat["msgs"]
            anchor_idxs = [i for i, m in enumerate(msgs) if m["msg_id"] in anchors]
            if not anchor_idxs:
                continue
            windows: List[List[int]] = []
            for idx in anchor_idxs:
                s = max(0, idx - window)
                e = min(len(msgs) - 1, idx + window)
                if windows and s <= windows[-1][1] + 1:
                    windows[-1][1] = max(windows[-1][1], e)
                else:
                    windows.append([s, e])
            for s, e in windows:
                seg_msgs = msgs[s:e + 1]
                seg_anchor_ids = [m["msg_id"] for m in seg_msgs if m["msg_id"] in anchors]
                segments_raw.append(
                    {"chat_key": chat_key, "chat": chat, "msgs": seg_msgs, "anchor_ids": seg_anchor_ids}
                )
                for m in seg_msgs:
                    selected_pairs.add((m["table"], m["msg_id"]))

        self.log.info("已选择 %d 条消息（锚点+上下文），生成 %d 个初始片段", len(selected_pairs), len(segments_raw))

        # ----- fetch & render selected messages not already rendered -----
        need_by_table: Dict[str, List[int]] = defaultdict(list)
        for table, mid in selected_pairs:
            if (table, mid) not in render_cache:
                need_by_table[table].append(mid)
        for table, ids in need_by_table.items():
            self.log.info("渲染 %s: %d 条消息", table, len(ids))
            for chunk in _chunks(ids, 400):
                ph = ",".join("?" * len(chunk))
                rows = con.execute(
                    f'SELECT [40001],[40800],[40900] FROM "{table}" WHERE [40001] IN ({ph})', chunk
                ).fetchall()
                for rr in rows:
                    mid = _i(rr[0], 0)
                    render_cache[(table, mid)] = render_message(
                        rr[1], rr[2], file_lookup=self.file_lookup, msg_id=mid
                    )

        # ----- materialize messages & chats & segments -----
        messages_out: Dict[str, Dict[str, Any]] = {}
        chats_out: Dict[str, Dict[str, Any]] = {}
        segments_out: List[Dict[str, Any]] = []
        segment_msgs_out: List[Dict[str, Any]] = []
        sync_out: Dict[str, Dict[str, Any]] = {}

        ts_cache: Dict[int, Tuple[str, str]] = {}

        def ts_fields(ts: int) -> Tuple[str, str]:
            if ts not in ts_cache:
                ts_cache[ts] = self._ts_fields(ts)
            return ts_cache[ts]

        used_uids: Set[str] = set()

        def make_msg_uid(mid: int, table: str) -> str:
            uid = f"nt:{mid}"
            if uid in used_uids:
                uid = f"nt:{table}:{mid}"
            used_uids.add(uid)
            return uid

        def materialize_msg(meta: Dict[str, Any], chat: Dict[str, Any], chat_name: str) -> Dict[str, Any]:
            mid = meta["msg_id"]
            table = meta["table"]
            rendered = render_cache.get((table, mid)) or render_message(
                None, None, file_lookup=self.file_lookup, msg_id=mid
            )
            reasons = sorted(anchors.get(mid, set()))
            ts = meta["ts"]
            ts_iso, day = ts_fields(ts)
            sender_name = self._resolve_sender_name(chat, meta)
            msg_uid = make_msg_uid(mid, table)
            reply_to_name = None
            text = rendered.get("text") or ""
            if rendered.get("kind") == "reply":
                q_uin = rendered.get("reply_to_uin")
                q_name = self._resolve_name_by_uin(chat, q_uin) if q_uin else ""
                if q_name:
                    reply_to_name = q_name
                    q_prev = (rendered.get("reply_preview") or "").strip()
                    if len(q_prev) > 160:
                        q_prev = q_prev[:160].rstrip() + "…"
                    if q_prev:
                        prefix = f"[回复 {q_name}: {q_prev}]"
                    else:
                        prefix = f"[回复 {q_name}]"
                    content = (rendered.get("content_text") or "").strip()
                    text = (prefix + (" " + content if content else "")).strip()
            return {
                "msg_uid": msg_uid,
                "raw_msg_id": mid,
                "chat_key": chat["chat_key"],
                "chat_type": chat["chat_type"],
                "chat_name": chat_name,
                "ts": ts,
                "ts_iso": ts_iso,
                "day": day,
                "seq": meta["seq"],
                "sender_uid": meta.get("sender_uid") or "",
                "sender_uin": meta.get("sender_uin") or 0,
                "sender_name": sender_name,
                "is_me": 1 if meta.get("is_me") else 0,
                "kind": rendered.get("kind") or "other",
                "text": text,
                "reply_to_uin": rendered.get("reply_to_uin"),
                "reply_to_name": reply_to_name,
                "reply_to_uid": rendered.get("reply_to_uid"),
                "reply_to_msg_id": rendered.get("reply_to_msg_id"),
                "reply_preview": rendered.get("reply_preview"),
                "anchor_reasons": reasons,
                "is_anchor": 1 if reasons else 0,
                "raw_type_1": meta.get("raw_type_1") or 0,
                "raw_type_2": meta.get("raw_type_2") or 0,
                "raw_type_3": meta.get("raw_type_3") or 0,
            }

        # chat name cache
        chat_names: Dict[str, Tuple[str, str]] = {}
        for ck, chat in chats.items():
            chat_names[ck] = self._resolve_chat_name(chat)

        for seg in segments_raw:
            chat = seg["chat"]
            ck = chat["chat_key"]
            chat_name, remark = chat_names[ck]
            msg_uids: List[str] = []
            seg_anchor_uids: List[str] = []
            for m in seg["msgs"]:
                rec = materialize_msg(m, chat, chat_name)
                uid = rec["msg_uid"]
                messages_out[uid] = rec
                msg_uids.append(uid)
                if rec["is_anchor"]:
                    seg_anchor_uids.append(uid)
            # chat record
            if ck not in chats_out:
                all_msgs = chat["msgs"]
                anchor_count = sum(1 for m in all_msgs if m["msg_id"] in anchors)
                self_count = sum(1 for m in all_msgs if m.get("is_me"))
                first_ts = next((m["ts"] for m in all_msgs if m["ts"] > 0), 0)
                last_ts = next((m["ts"] for m in reversed(all_msgs) if m["ts"] > 0), 0)
                peer_uin = _i(chat.get("peer_uin"), 0)
                if not peer_uin and chat.get("peer_uid"):
                    prof = self.profile_by_uid.get(chat["peer_uid"])
                    if prof:
                        peer_uin = _i(prof.get("uin"), 0)
                chats_out[ck] = {
                    "chat_key": ck,
                    "chat_type": chat["chat_type"],
                    "peer_uid": chat.get("peer_uid") or "",
                    "peer_uin": peer_uin,
                    "name": chat_name,
                    "remark": remark,
                    "self_message_count": self_count,
                    "anchor_count": anchor_count,
                    "first_ts": first_ts,
                    "last_ts": last_ts,
                    "raw_chat_type": _i(chat.get("raw_chat_type"), 0),
                }
                last_msg = all_msgs[-1] if all_msgs else None
                sync_out[ck] = {
                    "chat_key": ck,
                    "last_ts": last_msg["ts"] if last_msg else 0,
                    "last_msg_id": last_msg["msg_id"] if last_msg else 0,
                    "message_count": len(all_msgs),
                }

            seg_id_src = f"{ck}|{msg_uids[0]}|{msg_uids[-1]}"
            seg_id = "seg_" + hashlib.sha1(seg_id_src.encode("utf-8")).hexdigest()[:16]
            seg_msgs_meta = seg["msgs"]
            start_ts = seg_msgs_meta[0]["ts"] if seg_msgs_meta else 0
            end_ts = seg_msgs_meta[-1]["ts"] if seg_msgs_meta else 0
            segments_out.append(
                {
                    "segment_id": seg_id,
                    "chat_key": ck,
                    "chat_type": chat["chat_type"],
                    "chat_name": chat_name,
                    "start_ts": start_ts,
                    "end_ts": end_ts,
                    "message_count": len(msg_uids),
                    "anchor_count": len(seg_anchor_uids),
                    "anchor_msg_uids": seg_anchor_uids,
                }
            )
            for pos, uid in enumerate(msg_uids):
                segment_msgs_out.append(
                    {
                        "segment_id": seg_id,
                        "msg_uid": uid,
                        "position": pos,
                        "is_anchor": messages_out[uid]["is_anchor"],
                    }
                )

        anchor_counts = {
            k: sum(1 for v in anchors.values() if k in v)
            for k in REASON_KEYS
        }
        stats = {
            "scanned_messages": scanned,
            "anchor_messages": len(anchors),
            "selected_messages": len(messages_out),
            "segments": len(segments_out),
            "chats": len(chats_out),
            "anchor_counts": {k: v for k, v in anchor_counts.items() if v},
            "self_messages": sum(1 for u in messages_out.values() if u["is_me"]),
        }
        return {
            "chats": list(chats_out.values()),
            "messages": list(messages_out.values()),
            "segments": segments_out,
            "segment_messages": segment_msgs_out,
            "sync_state": list(sync_out.values()),
            "stats": stats,
        }