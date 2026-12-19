from __future__ import annotations

import html
import json
import re
from typing import Any, Dict, List, Optional, Tuple

# QQ NT message element type codes (field 45002)
ELEM_TEXT = 1
ELEM_IMAGE = 2
ELEM_FILE = 3
ELEM_VOICE = 4
ELEM_VIDEO = 5
ELEM_FACE = 6
ELEM_REPLY = 7
ELEM_POKE = 8
ELEM_ARK9 = 9
ELEM_ARK10 = 10
ELEM_MARKET_FACE = 11
ELEM_MARKDOWN = 14
ELEM_XML = 16
ELEM_CALL = 21


def read_varint(b: bytes, i: int) -> Tuple[int, int]:
    value = 0
    shift = 0
    n = len(b)
    while i < n:
        x = b[i]
        i += 1
        value |= (x & 0x7F) << shift
        if not (x & 0x80):
            return value, i
        shift += 7
        if shift > 70:
            break
    raise ValueError("truncated varint")


def parse_pb_fields(blob: bytes, max_fields: int = 1000) -> List[Tuple[int, int, Any]]:
    out: List[Tuple[int, int, Any]] = []
    if not blob:
        return out
    i = 0
    n = len(blob)
    while i < n and len(out) < max_fields:
        try:
            tag, i = read_varint(blob, i)
        except Exception:
            break
        fld, wt = tag >> 3, tag & 7
        if fld == 0:
            break
        if wt == 0:
            try:
                v, i = read_varint(blob, i)
            except Exception:
                break
            out.append((fld, 0, v))
        elif wt == 2:
            try:
                ln, i = read_varint(blob, i)
            except Exception:
                break
            if ln < 0 or i + ln > n:
                break
            out.append((fld, 2, blob[i:i + ln]))
            i += ln
        elif wt == 1:
            if i + 8 > n:
                break
            out.append((fld, 1, int.from_bytes(blob[i:i + 8], "little")))
            i += 8
        elif wt == 5:
            if i + 4 > n:
                break
            out.append((fld, 5, int.from_bytes(blob[i:i + 4], "little")))
            i += 4
        else:
            break
    return out


def _to_dict(fields: List[Tuple[int, int, Any]]) -> Dict[int, List[Any]]:
    d: Dict[int, List[Any]] = {}
    for fld, _wt, val in fields:
        d.setdefault(fld, []).append(val)
    return d


def decode_utf8(b: bytes) -> Optional[str]:
    if not isinstance(b, (bytes, bytearray)):
        return None
    if len(b) == 0:
        return ""
    try:
        s = bytes(b).decode("utf-8")
    except Exception:
        return None
    if all(ch.isprintable() or ch in "\r\n\t" for ch in s):
        return s
    return None


def first_str(d: Dict[int, List[Any]], field: int) -> str:
    for v in d.get(field, []):
        if isinstance(v, (bytes, bytearray)):
            s = decode_utf8(v)
            if s:
                return s
    return ""


def first_int(d: Dict[int, List[Any]], field: int) -> Optional[int]:
    for v in d.get(field, []):
        if isinstance(v, int):
            return v
    return None


def fmt_size(n: Any) -> str:
    try:
        n = int(n)
    except Exception:
        return ""
    if n < 0:
        return ""
    if n < 1024:
        return f"{n}B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f}KB"
    if n < 1024 ** 3:
        return f"{n / 1024 / 1024:.1f}MB"
    return f"{n / 1024 ** 3:.2f}GB"


def _clean(s: str, max_len: int = 0) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n").strip()
    if max_len and len(s) > max_len:
        s = s[:max_len].rstrip() + "…"
    return s


def _json_find_text(obj: Any, keys: Tuple[str, ...]) -> str:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in keys and isinstance(v, str) and v.strip():
                return v.strip()
        for v in obj.values():
            r = _json_find_text(v, keys)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _json_find_text(v, keys)
            if r:
                return r
    return ""


def render_element(
    d: Dict[int, List[Any]],
    file_lookup: Optional[Dict[int, Tuple[str, int]]] = None,
    msg_id: Optional[int] = None,
) -> Tuple[str, str, Dict[str, Any]]:
    et = first_int(d, 45002)
    meta: Dict[str, Any] = {}

    if et == ELEM_TEXT:
        text = "".join(decode_utf8(v) or "" for v in d.get(45101, []))
        return "text", text, meta

    if et == ELEM_IMAGE:
        return "image", "[图片]", meta

    if et == ELEM_FILE:
        name = first_str(d, 45402)
        size = first_int(d, 45405)
        if (not name or not size) and file_lookup and msg_id is not None:
            fb = file_lookup.get(msg_id)
            if fb:
                name = name or (fb[0] or "")
                size = size or (fb[1] or None)
        txt = "[文件]"
        if name:
            txt += " " + name
        if size:
            txt += f" ({fmt_size(size)})"
        return "file", txt, meta

    if et == ELEM_VOICE:
        dur = first_int(d, 45906)
        txt = "[语音]"
        if dur and 0 < dur <= 7200:
            txt += f" {dur}秒"
        return "voice", txt, meta

    if et == ELEM_VIDEO:
        name = first_str(d, 45402)
        if name and re.fullmatch(r"[0-9a-fA-F]{24,}\.[A-Za-z0-9]{2,5}", name):
            name = ""
        size = first_int(d, 45405)
        txt = "[视频]"
        if name:
            txt += " " + name
        if size:
            txt += f" ({fmt_size(size)})"
        return "video", txt, meta

    if et == ELEM_FACE:
        desc = first_str(d, 47602)
        txt = "[表情]" + (f" {desc}" if desc else "")
        return "sticker", txt, meta

    if et == ELEM_REPLY:
        q_uin = first_int(d, 47403)
        q_id = first_int(d, 47422)
        q_time = first_int(d, 47404)
        previews: List[str] = []
        for raw in d.get(47423, []):
            if not isinstance(raw, (bytes, bytearray)):
                continue
            sub = _to_dict(parse_pb_fields(bytes(raw), 200))
            _sk, stxt, _sm = render_element(sub, file_lookup, None)
            if stxt:
                previews.append(stxt)
        meta = {
            "reply_to_uin": q_uin or None,
            "reply_to_msg_id": q_id or None,
            "reply_to_time": q_time or None,
            "reply_preview": _clean(" ".join(previews)),
        }
        return "reply", "", meta

    if et == ELEM_POKE:
        return "poke", "[拍一拍]", meta

    if et == ELEM_ARK9:
        return "card", "[卡片消息]", meta

    if et == ELEM_ARK10:
        raw = d.get(47901, [b""])[0]
        s = decode_utf8(raw) if isinstance(raw, (bytes, bytearray)) else ""
        title = ""
        if s:
            try:
                obj = json.loads(s)
                title = _json_find_text(
                    obj, ("title", "subtitle", "prompt", "desc", "summary", "content")
                )
            except Exception:
                m = re.search(r'"(?:title|subTitle|prompt|desc|summary)"\s*:\s*"([^"]{1,100})"', s)
                if m:
                    title = m.group(1)
        title = _clean(html.unescape(re.sub(r"<[^>]+>", "", title)), 100)
        return "card", "[卡片]" + (f" {title}" if title else ""), meta

    if et == ELEM_MARKET_FACE:
        desc = first_str(d, 80900)
        return "sticker", "[表情]" + (f" {desc}" if desc else ""), meta

    if et == ELEM_MARKDOWN:
        text = first_str(d, 48701)
        return "text", text, meta

    if et == ELEM_XML:
        raw = d.get(48602, [b""])[0]
        xml = decode_utf8(raw) if isinstance(raw, (bytes, bytearray)) else ""
        if not xml and isinstance(raw, (bytes, bytearray)):
            xml = bytes(raw).decode("utf-8", "ignore")
        title = ""
        if xml:
            m = re.search(r"<title[^>]*>(.*?)</title>", xml, re.S | re.I)
            if m:
                title = m.group(1)
            else:
                m = re.search(r'\b(?:brief|title|summary)\s*=\s*"([^"]{1,120})"', xml, re.S | re.I)
                if m:
                    title = m.group(1)
            title = _clean(html.unescape(re.sub(r"<[^>]+>", "", title)), 100)
        return "card", "[卡片]" + (f" {title}" if title else ""), meta

    if et == ELEM_CALL:
        desc = first_str(d, 48153) or first_str(d, 48157)
        return "call", "[通话]" + (f" {desc}" if desc else ""), meta

    return "other", f"[消息类型 {et if et is not None else '?'}]", meta


def extract_elements(blob: bytes) -> List[Dict[int, List[Any]]]:
    """Top-level 40800 column contains repeated field 40800 wrapping each element."""
    elems: List[Dict[int, List[Any]]] = []
    for fld, wt, val in parse_pb_fields(blob, 800):
        if fld == 40800 and wt == 2 and isinstance(val, (bytes, bytearray)):
            elems.append(_to_dict(parse_pb_fields(bytes(val), 400)))
    if not elems:
        # Some contexts store a bare element; accept it as a fallback.
        d = _to_dict(parse_pb_fields(blob, 400))
        if 45002 in d:
            elems.append(d)
    return elems


def parse_quoted_record(blob: bytes) -> Dict[str, Any]:
    """Parse 40900 column (serialized source MsgRecord for a reply)."""
    if not blob:
        return {}
    inner = blob
    for fld, wt, val in parse_pb_fields(blob, 40):
        if fld == 40900 and wt == 2 and isinstance(val, (bytes, bytearray)):
            inner = bytes(val)
            break
    d = _to_dict(parse_pb_fields(inner, 500))
    previews: List[str] = []
    for raw in d.get(40800, []):
        if not isinstance(raw, (bytes, bytearray)):
            continue
        sub = _to_dict(parse_pb_fields(bytes(raw), 300))
        _k, txt, _m = render_element(sub)
        if txt:
            previews.append(txt)
    sender_uid = first_str(d, 40020)
    return {
        "msg_id": first_int(d, 40001),
        "sender_uid": sender_uid or None,
        "sender_uin": first_int(d, 40033),
        "time": first_int(d, 40050),
        "preview": _clean(" ".join(previews)),
    }


def render_message(
    blob_40800: Optional[bytes],
    blob_40900: Optional[bytes] = None,
    file_lookup: Optional[Dict[int, Tuple[str, int]]] = None,
    msg_id: Optional[int] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "kind": "system",
        "text": "[系统消息]",
        "content_text": "",
        "reply_to_uin": None,
        "reply_to_uid": None,
        "reply_to_msg_id": None,
        "reply_preview": None,
    }
    if not blob_40800:
        return out

    elems = extract_elements(blob_40800)
    if not elems:
        return out

    kinds: List[str] = []
    parts: List[str] = []
    reply_meta: Dict[str, Any] = {}

    for d in elems:
        kind, txt, meta = render_element(d, file_lookup=file_lookup, msg_id=msg_id)
        kinds.append(kind)
        if kind == "reply":
            for k in ("reply_to_uin", "reply_to_msg_id", "reply_preview"):
                v = meta.get(k)
                if v and (not reply_meta.get(k) or (k == "reply_preview" and len(str(v)) > len(str(reply_meta.get(k) or "")))):
                    reply_meta[k] = v
        else:
            txt = _clean(txt)
            if txt:
                if txt not in parts:
                    parts.append(txt)

    has_reply = any(k == "reply" for k in kinds)
    if has_reply and blob_40900:
        q = parse_quoted_record(blob_40900)
        if q:
            if not reply_meta.get("reply_to_uin") and q.get("sender_uin"):
                reply_meta["reply_to_uin"] = q["sender_uin"]
            if not reply_meta.get("reply_to_msg_id") and q.get("msg_id"):
                reply_meta["reply_to_msg_id"] = q["msg_id"]
            if not reply_meta.get("reply_preview") and q.get("preview"):
                reply_meta["reply_preview"] = q["preview"]
            if q.get("sender_uid"):
                reply_meta["reply_to_uid"] = q["sender_uid"]

    content = " ".join(p for p in parts if p).strip()

    if has_reply:
        q_uin = reply_meta.get("reply_to_uin")
        q_prev = _clean(str(reply_meta.get("reply_preview") or ""), 160)
        if q_uin and q_prev:
            prefix = f"[回复 {q_uin}: {q_prev}]"
        elif q_uin:
            prefix = f"[回复 {q_uin}]"
        elif q_prev:
            prefix = f"[回复: {q_prev}]"
        else:
            prefix = "[回复]"
        text = (prefix + (" " + content if content else "")).strip()
        kind_out = "reply"
    else:
        text = content
        non_reply_kinds = [k for k in kinds if k != "reply"]
        if not text:
            text = "[非文本消息]"
        if non_reply_kinds and all(k == "text" for k in non_reply_kinds):
            kind_out = "text"
        elif len(set(non_reply_kinds)) == 1:
            kind_out = non_reply_kinds[0]
        elif non_reply_kinds:
            kind_out = "mixed"
        else:
            kind_out = "other"

    out.update(
        {
            "kind": kind_out,
            "text": text,
            "content_text": content if has_reply else text,
            "reply_to_uin": reply_meta.get("reply_to_uin") if has_reply else None,
            "reply_to_uid": reply_meta.get("reply_to_uid") if has_reply else None,
            "reply_to_msg_id": reply_meta.get("reply_to_msg_id") if has_reply else None,
            "reply_preview": reply_meta.get("reply_preview") if has_reply else None,
        }
    )
    return out