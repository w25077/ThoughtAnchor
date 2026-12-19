from __future__ import annotations

import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from . import keys as keys_mod
from .config import resolve_qq_data_root
from .extract import _i, _open_ro, _s, _table_cols, _table_exists
from .sqlcipher_reader import build_all_snapshots

LOG = logging.getLogger("qqrec.people")


def _clean(value: Any) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", "", _s(value)).strip()


def _add_unique(items: List[str], value: Any, limit: int = 24) -> None:
    text = _clean(value)
    if text and text not in items and len(items) < limit:
        items.append(text)


def read_people_from_snapshots(
    snapshots: Dict[str, Path],
    account_uin: int,
    log: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    """Build the QQ friend / group-member candidate list from decrypted snapshots."""
    log = log or LOG
    account_uin = int(account_uin or 0)
    profiles_by_uid: Dict[str, Dict[str, Any]] = {}
    profiles_by_uin: Dict[int, Dict[str, Any]] = {}
    friend_pairs: Set[Tuple[str, int]] = set()

    pp = snapshots.get("profile_info.db")
    if pp and Path(pp).exists():
        con = _open_ro(Path(pp))
        try:
            if _table_exists(con, "profile_info_v6"):
                cols = _table_cols(con, "profile_info_v6")
                def col(c: str) -> str:
                    return f"[{c}]" if c in cols else "NULL"
                q = (
                    f"SELECT {col('1000')} AS uid, {col('1002')} AS uin, "
                    f"{col('20002')} AS nick, {col('20009')} AS remark FROM profile_info_v6"
                )
                for r in con.execute(q):
                    uid = _s(r["uid"]).strip()
                    uin = _i(r["uin"], 0)
                    info = {
                        "uid": uid,
                        "uin": uin,
                        "nick": _clean(r["nick"]),
                        "remark": _clean(r["remark"]),
                    }
                    if uid:
                        profiles_by_uid[uid] = info
                    if uin:
                        profiles_by_uin[uin] = info
            if _table_exists(con, "buddy_list"):
                cols = _table_cols(con, "buddy_list")
                uid_col = "[1000]" if "1000" in cols else "NULL"
                uin_col = "[1002]" if "1002" in cols else "NULL"
                for r in con.execute(f"SELECT {uid_col}, {uin_col} FROM buddy_list"):
                    uid = _s(r[0]).strip()
                    uin = _i(r[1], 0)
                    if uid or uin:
                        friend_pairs.add((uid, uin))
        finally:
            con.close()

    group_names: Dict[int, str] = {}
    member_rows: List[Tuple[int, str, int, str, str]] = []
    gp = snapshots.get("group_info.db")
    if gp and Path(gp).exists():
        con = _open_ro(Path(gp))
        try:
            for table in ("group_list", "group_detail_info_ver1"):
                if not _table_exists(con, table):
                    continue
                cols = _table_cols(con, table)
                if "60001" not in cols or "60007" not in cols:
                    continue
                for r in con.execute(f'SELECT [60001],[60007] FROM "{table}"'):
                    g = _i(r[0], 0)
                    name = _clean(r[1])
                    if g and name:
                        group_names.setdefault(g, name)
            if _table_exists(con, "group_member3"):
                cols = _table_cols(con, "group_member3")
                def gcol(c: str) -> str:
                    return f"[{c}]" if c in cols else "NULL"
                q = (
                    f"SELECT {gcol('60001')} AS g, {gcol('1000')} AS uid, {gcol('1002')} AS uin, "
                    f"{gcol('20002')} AS nick, {gcol('64029')} AS card FROM group_member3"
                )
                for r in con.execute(q):
                    g = _i(r["g"], 0)
                    uid = _s(r["uid"]).strip()
                    uin = _i(r["uin"], 0)
                    nick = _clean(r["nick"])
                    card = _clean(r["card"])
                    if uid or uin:
                        member_rows.append((g, uid, uin, nick, card))
        finally:
            con.close()

    me = profiles_by_uin.get(account_uin) or {}
    my_uid = _s(me.get("uid")).strip()

    by_key: Dict[str, Dict[str, Any]] = {}

    def ensure(uid: str, uin: int) -> Optional[Dict[str, Any]]:
        uid = (uid or "").strip()
        uin = _i(uin, 0)
        if (uin and uin == account_uin) or (my_uid and uid == my_uid):
            return None
        if not uid and not uin:
            return None
        key = uid or f"uin:{uin}"
        rec = by_key.get(key)
        if rec is None:
            rec = {
                "uid": uid,
                "uin": uin,
                "is_friend": False,
                "groups": set(),
                "cards": [],
                "gnicks": [],
            }
            by_key[key] = rec
        else:
            if uid and not rec["uid"]:
                rec["uid"] = uid
            if uin and not rec["uin"]:
                rec["uin"] = uin
        return rec

    for uid, uin in friend_pairs:
        rec = ensure(uid, uin)
        if rec is not None:
            rec["is_friend"] = True

    for g, uid, uin, nick, card in member_rows:
        rec = ensure(uid, uin)
        if rec is None:
            continue
        if g:
            rec["groups"].add(group_names.get(g) or f"群 {g}")
        _add_unique(rec["cards"], card)
        _add_unique(rec["gnicks"], nick)

    # Merge records that only joined through group rows / profile UID mappings.
    merged: Dict[str, Dict[str, Any]] = {}
    for rec in by_key.values():
        uid = _s(rec.get("uid")).strip()
        uin = _i(rec.get("uin"), 0)
        if not uin and uid in profiles_by_uid:
            uin = _i(profiles_by_uid[uid].get("uin"), 0)
        if not uid and uin and uin in profiles_by_uin:
            uid = _s(profiles_by_uin[uin].get("uid")).strip()
        if (uin and uin == account_uin) or (my_uid and uid == my_uid):
            continue
        if not uid and not uin:
            continue
        key = f"u:{uin}" if uin else f"d:{uid}"
        target = merged.get(key)
        if target is None:
            merged[key] = {
                "uid": uid,
                "uin": uin,
                "is_friend": bool(rec.get("is_friend")),
                "groups": set(rec.get("groups") or set()),
                "cards": list(rec.get("cards") or []),
                "gnicks": list(rec.get("gnicks") or []),
            }
        else:
            if uid and not target["uid"]:
                target["uid"] = uid
            if uin and not target["uin"]:
                target["uin"] = uin
            target["is_friend"] = bool(target["is_friend"] or rec.get("is_friend"))
            target["groups"].update(rec.get("groups") or set())
            for value in rec.get("cards") or []:
                _add_unique(target["cards"], value)
            for value in rec.get("gnicks") or []:
                _add_unique(target["gnicks"], value)

    candidates: List[Dict[str, Any]] = []
    for rec in merged.values():
        uid = rec["uid"]
        uin = rec["uin"]
        prof = profiles_by_uid.get(uid) or (profiles_by_uin.get(uin) if uin else None) or {}
        prof2 = profiles_by_uin.get(uin) if uin else None
        nick = _clean(prof.get("nick")) or _clean((prof2 or {}).get("nick"))
        if not nick and rec["gnicks"]:
            nick = _clean(rec["gnicks"][0])
        remark = _clean(prof.get("remark")) or _clean((prof2 or {}).get("remark"))
        first_card = _clean(rec["cards"][0]) if rec["cards"] else ""
        if rec["is_friend"]:
            name = remark or nick or first_card or (str(uin) if uin else uid)
        else:
            name = first_card or remark or nick or (str(uin) if uin else uid)
        name = _clean(name) or _clean(str(uin)) or _clean(uid)
        if not name:
            continue

        aliases: List[str] = []
        for value in [remark, nick, first_card] + rec["cards"] + rec["gnicks"]:
            value = _clean(value)
            if value and value != name and value not in aliases and len(aliases) < 8:
                aliases.append(value)

        groups = sorted(g for g in rec["groups"] if g)
        candidates.append(
            {
                "uin": str(uin) if uin else "",
                "uid": uid,
                "name": name[:80],
                "remark": remark[:80],
                "nick": nick[:80],
                "aliases": aliases,
                "is_friend": bool(rec["is_friend"]),
                "group_count": len(groups),
                "groups": groups[:6],
            }
        )

    candidates.sort(key=lambda c: (0 if c["is_friend"] else 1, c["name"].lower(), c["uin"]))
    friend_count = sum(1 for c in candidates if c["is_friend"])
    group_member_count = sum(1 for c in candidates if c["group_count"] > 0)
    log.info(
        "候选锚点用户: 好友 %d，群成员 %d，去重后共 %d",
        friend_count, group_member_count, len(candidates),
    )
    return {
        "candidates": candidates,
        "total": len(candidates),
        "friend_count": friend_count,
        "group_member_count": group_member_count,
    }


def list_candidates_for_config(cfg: Dict[str, Any], data_dir: Path, log: Optional[logging.Logger] = None) -> Dict[str, Any]:
    """Decrypt profile/group databases and return the friend + group-member picker list."""
    log = log or LOG
    root = resolve_qq_data_root(cfg)
    account_dir = keys_mod.detect_account_dir(root, str(cfg.get("account_uin") or "").strip())
    account_uin = _i(cfg.get("account_uin") or account_dir.name, 0)
    wanted = [n for n in ("group_info.db", "profile_info.db") if keys_mod.db_path(account_dir, n).exists()]
    if not wanted:
        raise RuntimeError("没有找到 QQ 好友或群成员数据库")
    cache_path = Path(data_dir) / "state" / "db_keys.json"
    keys_info = keys_mod.ensure_keys(account_dir, cache_path, wanted, refresh=False, log=log)
    tmp_root = Path(data_dir) / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    snap_dir = Path(tempfile.mkdtemp(prefix="people_", dir=str(tmp_root)))
    try:
        snapshots = build_all_snapshots(account_dir, keys_info, snap_dir, wanted, log=log, retries=2)
        result = read_people_from_snapshots(snapshots, account_uin, log=log)
        result["account_uin"] = str(account_uin)
        return result
    finally:
        shutil.rmtree(snap_dir, ignore_errors=True)
