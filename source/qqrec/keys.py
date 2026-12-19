from __future__ import annotations

import hashlib
import json
import logging
import re
import struct
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import winmem

LOG = logging.getLogger("qqrec.keys")

DB_NAMES = ["nt_msg.db", "group_info.db", "profile_info.db", "files_in_chat.db"]
PREFIX_SIZE = 1024
PAGE_SIZE = 4096
RESERVE_SIZE = 48
DATA_END = PAGE_SIZE - RESERVE_SIZE  # 4048
IV_OFFSET = DATA_END                # 4048

# SQLCipher codec_ctx field block observed in QQNT 9.9.x:
# ints: 2,16,32,16,16,4096,99,48,20,0,0,2,0,0,3,0
CODEC_SIG = struct.pack(
    "<16I", 2, 16, 32, 16, 16, 4096, 99, 48, 20, 0, 0, 2, 0, 0, 3, 0
)

# NTQQ calls sqlite3_key_v2 with a C string passphrase (16 or 32 printable
# ASCII chars). Newer QQ builds may change the internal codec_ctx layout that
# holds the already-derived key, so scanning for the passphrase itself is a
# version-independent fallback.
PASSPHRASE_RE = re.compile(rb"(?<![\x20-\x7e])(?:[\x20-\x7e]{16}|[\x20-\x7e]{32})\x00")
PASSPHRASE_KDF_ITER = 4000
PASSPHRASE_SCAN_SECONDS = 25.0
PASSPHRASE_CHUNK_OVERLAP = 128


class KeyExtractionError(RuntimeError):
    pass


def db_dir(account_dir: Path) -> Path:
    return Path(account_dir) / "nt_qq" / "nt_db"


def db_path(account_dir: Path, name: str) -> Path:
    return db_dir(account_dir) / name


def detect_account_dir(root: Path, account_uin: str = "") -> Path:
    root = Path(root)
    if account_uin:
        p = root / str(account_uin).strip()
        if (p / "nt_qq" / "nt_db" / "nt_msg.db").exists():
            return p
        raise KeyExtractionError(f"找不到指定 QQ 号的数据目录: {p}")

    candidates: List[Tuple[float, Path]] = []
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
            candidates.append((max(stamps), child))
    if not candidates:
        raise KeyExtractionError(f"在 {root} 下没有找到任何 QQ 账号数据目录")
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def read_page1(path: Path) -> bytes:
    with open(path, "rb") as f:
        magic = f.read(16)
        if magic != b"SQLite header 3\x00":
            raise KeyExtractionError(f"不是预期的 QQ NT 数据库文件: {path}")
        f.seek(PREFIX_SIZE)
        data = f.read(PAGE_SIZE)
    if len(data) < PAGE_SIZE:
        raise KeyExtractionError(f"数据库页不完整: {path}")
    return data


def verify_page1_key(page1: bytes, key: bytes) -> bool:
    try:
        iv = page1[IV_OFFSET:IV_OFFSET + 16]
        dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        b0 = dec.update(page1[16:32]) + dec.finalize()
    except Exception:
        return False
    if b0[:2] == b"\x10\x00" and b0[5:8] == b"\x40\x20\x20":
        return True
    return b0 == b"SQLite format 3\x00"


def load_key_cache(path: Path) -> Dict[str, str]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        keys = raw.get("keys", {}) if isinstance(raw, dict) else {}
        return {str(k): str(v) for k, v in keys.items()}
    except Exception:
        return {}


def save_key_cache(path: Path, keys: Dict[str, str]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "keys": keys,
    }
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _fast_key_check(key: bytes, page1: bytes) -> bool:
    try:
        iv = page1[IV_OFFSET:IV_OFFSET + 16]
        dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        b0 = dec.update(page1[16:32]) + dec.finalize()
    except Exception:
        return False
    if b0[:2] == b"\x10\x00" and b0[5:8] == b"\x40\x20\x20":
        return True
    return b0 == b"SQLite format 3\x00"


def _collect_candidate_buffers(
    pm: winmem.ProcessMemory, ptrs: Iterable[int], max_buffers: int = 600
) -> List[bytes]:
    visited = set()
    buffers: List[bytes] = []
    queue = deque((int(p), 0) for p in ptrs if p)
    while queue and len(visited) < max_buffers:
        addr, depth = queue.popleft()
        if addr in visited or addr < 0x10000 or addr >= 0x7FFFFFFFFFFF:
            continue
        if depth > 2:
            continue
        buf = pm.read(addr, 0x200)
        if not buf:
            continue
        visited.add(addr)
        buffers.append(buf)
        if depth < 2:
            for off in range(0, len(buf) - 7, 8):
                v = struct.unpack_from("<Q", buf, off)[0]
                if 0x10000 <= v < 0x7FFFFFFFFFFF and not (0x7FF000000000 <= v < 0x7FFFFFFFFFFF):
                    if v not in visited:
                        queue.append((v, depth + 1))
    return buffers


def _find_key_in_buffers(buffers: List[bytes], page1: bytes) -> Optional[bytes]:
    tested = set()
    for step in (8, 1):
        for buf in buffers:
            if len(buf) < 32:
                continue
            for off in range(0, len(buf) - 31, step):
                key = buf[off:off + 32]
                if key in tested or len(set(key)) < 8:
                    continue
                tested.add(key)
                if _fast_key_check(key, page1):
                    return key
    return None


def _derive_passphrase_key(passphrase: bytes, page1: bytes) -> Optional[bytes]:
    """Derive an NTQQ SQLCipher key from the ASCII passphrase and verify it."""
    try:
        key = hashlib.pbkdf2_hmac(
            "sha512", passphrase, page1[:16], PASSPHRASE_KDF_ITER, dklen=32
        )
    except Exception:
        return None
    return key if _fast_key_check(key, page1) else None


def _scan_codec_windows(
    pm: winmem.ProcessMemory,
    targets: Dict[str, Dict[str, Any]],
    found: Dict[str, str],
    private_only: bool,
) -> None:
    """Scan SQLCipher codec_ctx-like structures and test nearby key pointers.

    The original implementation assumed the salt pointer is always the first
    qword at hit+0x40. Newer builds may move/expand fields, so inspect every
    pointer-sized value in the surrounding window instead of one fixed offset.
    """
    hits = winmem.search_everywhere(
        pm,
        CODEC_SIG,
        private_only=private_only,
        overlap=len(CODEC_SIG) - 1,
        max_hits=250,
    )
    if not hits:
        return
    for hit in hits:
        if len(found) >= len(targets):
            return
        window = pm.read(hit, 0x140)
        if not window:
            continue
        ptrs: List[int] = []
        for off in range(0, len(window) - 7, 8):
            value = struct.unpack_from("<Q", window, off)[0]
            if 0x10000 <= value < 0x7FFFFFFFFFFF:
                ptrs.append(value)
        if not ptrs:
            continue
        pending_salts: List[str] = []
        for ptr in ptrs:
            salt = pm.read(ptr, 16)
            if not salt:
                continue
            salt_hex = salt.hex()
            if salt_hex in targets and salt_hex not in found and salt_hex not in pending_salts:
                pending_salts.append(salt_hex)
        if not pending_salts:
            continue
        buffers = _collect_candidate_buffers(pm, ptrs)
        for salt_hex in pending_salts:
            key = _find_key_in_buffers(buffers, targets[salt_hex]["page1"])
            if key:
                found[salt_hex] = key.hex()
                LOG.info("已从 QQ 进程内存提取 %s 的密钥", targets[salt_hex]["name"])


def _scan_passphrases(
    pm: winmem.ProcessMemory,
    targets: Dict[str, Dict[str, Any]],
    found: Dict[str, str],
    seen: set,
    private_only: bool,
    deadline: float,
) -> None:
    """Find the NTQQ ASCII passphrase in memory and derive every DB key from it."""
    if len(found) >= len(targets):
        return
    for _base, data in pm.iter_chunks(
        private_only=private_only, chunk_size=4 * 1024 * 1024, overlap=PASSPHRASE_CHUNK_OVERLAP
    ):
        if time.monotonic() >= deadline:
            LOG.info("内存口令扫描达到 %.0f 秒上限，已停止", PASSPHRASE_SCAN_SECONDS)
            return
        for match in PASSPHRASE_RE.finditer(data):
            if time.monotonic() >= deadline:
                LOG.info("内存口令扫描达到 %.0f 秒上限，已停止", PASSPHRASE_SCAN_SECONDS)
                return
            candidate = match.group(0)[:-1]
            if candidate in seen:
                continue
            seen.add(candidate)
            pending = [salt for salt in targets if salt not in found]
            if not pending:
                return
            probe = pending[0]
            key = _derive_passphrase_key(candidate, targets[probe]["page1"])
            if not key:
                continue
            # All QQ databases use the same passphrase but different KDF salts.
            for salt in pending:
                if salt in found:
                    continue
                derived = key if salt == probe else _derive_passphrase_key(candidate, targets[salt]["page1"])
                if derived:
                    found[salt] = derived.hex()
                    LOG.info("已通过内存口令提取 %s 的密钥", targets[salt]["name"])
            if len(found) >= len(targets):
                return


def extract_keys_from_qq(
    account_dir: Path,
    db_names: Iterable[str] = DB_NAMES,
) -> Dict[str, str]:
    """Extract AES keys for QQ NT SQLCipher DBs from the running QQ process."""
    targets: Dict[str, Dict[str, Any]] = {}
    for name in db_names:
        p = db_path(account_dir, name)
        if not p.exists():
            continue
        page1 = read_page1(p)
        salt_hex = page1[:16].hex()
        targets[salt_hex] = {"name": name, "page1": page1, "path": p}

    if not targets:
        raise KeyExtractionError("没有可用的 QQ 数据库文件")

    entries = winmem.list_process_entries("QQ.exe")
    if not entries:
        raise KeyExtractionError("QQ 未在运行，且本地没有可用的密钥缓存。请先登录 QQ 后重新运行。")
    pids = [pid for pid, _ppid in entries]
    pid_set = set(pids)
    root_pids = {pid for pid, ppid in entries if ppid not in pid_set}

    scored: List[Tuple[int, int, int]] = []
    for pid in pids:
        try:
            with winmem.ProcessMemory(pid) as pm:
                has_wrapper = 1 if pm.has_module("wrapper.node") else 0
            scored.append((pid, has_wrapper, 1 if pid in root_pids else 0))
        except Exception:
            continue
    if not scored:
        LOG.warning(
            "检测到 %d 个 QQ.exe 进程，但都打不开其内存（可能 QQ 以管理员身份运行，或当前用户权限不同）",
            len(pids),
        )
    # The logged-in root QQ process owns the database passphrase; helpers may
    # have wrapper.node too, so root comes first and wrapper-loaded next.
    scored.sort(key=lambda x: (x[2], x[1]), reverse=True)
    ordered = [pid for pid, _has_wrapper, _is_root in scored]
    wrapper_pids = [pid for pid, has_wrapper, _is_root in scored if has_wrapper]
    passphrase_pids = [pid for pid, has_wrapper, is_root in scored if is_root or has_wrapper]
    if not passphrase_pids:
        passphrase_pids = ordered[:1]

    found: Dict[str, str] = {}

    # 1) Fast path: codec_ctx-like structures plus nearby key pointers.
    for pid in ordered:
        if len(found) >= len(targets):
            break
        try:
            pm = winmem.ProcessMemory(pid)
        except Exception as exc:
            LOG.debug("open pid %s failed: %s", pid, exc)
            continue
        try:
            for private_only in (True, False):
                if len(found) >= len(targets):
                    break
                _scan_codec_windows(pm, targets, found, private_only)
        finally:
            pm.close()

    # 2) Version-independent fallback: scan for the C-string passphrase that
    #    NTQQ passes to sqlite3_key_v2 and derive each DB's key with its salt.
    if len(found) < len(targets):
        LOG.info(
            "codec 结构密钥未全部命中，尝试扫描 QQ 内存中的数据库口令 (%d/%d 已找到)",
            len(found), len(targets),
        )
        fallback_pids = passphrase_pids[:2]
        seen = set()
        deadline = time.monotonic() + PASSPHRASE_SCAN_SECONDS
        for pid in fallback_pids:
            if len(found) >= len(targets) or time.monotonic() >= deadline:
                break
            try:
                pm = winmem.ProcessMemory(pid)
            except Exception:
                continue
            try:
                _scan_passphrases(pm, targets, found, seen, True, deadline)
            finally:
                pm.close()

    if not found:
        LOG.warning(
            "未能从 QQ 进程内存中找到可用密钥（QQ 进程 %d 个，wrapper 进程 %d 个）",
            len(ordered), len(wrapper_pids),
        )

    result: Dict[str, str] = {}
    for salt_hex, info in targets.items():
        if salt_hex in found:
            result[info["name"]] = found[salt_hex]
    return result


def ensure_keys(
    account_dir: Path,
    cache_path: Path,
    db_names: Iterable[str] = DB_NAMES,
    refresh: bool = False,
    log: Optional[logging.Logger] = None,
) -> Dict[str, Dict[str, str]]:
    """
    Returns {db_name: {"key": hex, "salt": hex}}.
    Uses salt->key cache first; extracts from running QQ only when needed.
    """
    log = log or LOG
    names = [n for n in db_names if db_path(account_dir, n).exists()]
    page1_map: Dict[str, bytes] = {}
    salt_by_db: Dict[str, str] = {}
    for name in names:
        page1 = read_page1(db_path(account_dir, name))
        page1_map[name] = page1
        salt_by_db[name] = page1[:16].hex()

    cache = load_key_cache(cache_path)
    chosen: Dict[str, str] = {}
    missing: List[str] = []
    for name in names:
        salt_hex = salt_by_db[name]
        key_hex = cache.get(salt_hex)
        ok = False
        if key_hex and not refresh:
            try:
                ok = verify_page1_key(page1_map[name], bytes.fromhex(key_hex))
            except Exception:
                ok = False
        if ok:
            chosen[name] = key_hex
        else:
            missing.append(name)

    if missing:
        remaining = list(missing)
        for attempt in range(1, 4):
            extracted = {}
            try:
                extracted = extract_keys_from_qq(account_dir, remaining)
            except Exception as exc:
                log.warning("密钥提取尝试 %d/3 失败: %s", attempt, exc)
            if extracted:
                for name, key_hex in extracted.items():
                    cache[salt_by_db[name]] = key_hex
                    try:
                        if verify_page1_key(page1_map[name], bytes.fromhex(key_hex)):
                            chosen[name] = key_hex
                    except Exception:
                        pass
                save_key_cache(cache_path, cache)
            else:
                log.warning("密钥提取尝试 %d/3 未找到任何密钥", attempt)
            remaining = [n for n in missing if n not in chosen]
            if not remaining:
                break
            if attempt < 3:
                log.warning(
                    "仍有数据库密钥未获取 (%s)，1.2 秒后重试 (%d/3)…",
                    ", ".join(remaining), attempt,
                )
                time.sleep(1.2)
        for name in missing:
            if name in chosen:
                continue
            key_hex = cache.get(salt_by_db[name])
            if key_hex and verify_page1_key(page1_map[name], bytes.fromhex(key_hex)):
                chosen[name] = key_hex

    still_missing = [n for n in names if n not in chosen]
    if still_missing:
        raise KeyExtractionError(
            "无法获取以下数据库的密钥: " + ", ".join(still_missing) +
            "。请确认 QQ 已登录并保持运行；如果刚更新或切换 QQ 账号，请重新登录一次后再试。"
            "若持续失败，请确认 QQ 与思绪锚点在同一 Windows 用户下运行（QQ 若以管理员身份运行，普通权限程序无法读取其内存）。"
        )

    return {name: {"key": chosen[name], "salt": salt_by_db[name]} for name in names}