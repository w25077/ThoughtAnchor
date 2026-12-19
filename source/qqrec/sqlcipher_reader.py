from __future__ import annotations

import logging
import shutil
import sqlite3
import struct
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

LOG = logging.getLogger("qqrec.cipher")

PREFIX_SIZE = 1024
PAGE_SIZE = 4096
RESERVE_SIZE = 48
DATA_END = PAGE_SIZE - RESERVE_SIZE  # 4048
IV_START = DATA_END                  # 4048
IV_END = IV_START + 16               # 4064
RAW_COPY_ATTEMPTS = 4


class SnapshotError(RuntimeError):
    pass


def sqlite_uri_ro(path: Path) -> str:
    p = str(Path(path).resolve()).replace("\\", "/")
    return "file:" + quote(p) + "?mode=ro"


def decrypt_db_page(page: bytes, key: bytes, page_no: int) -> bytes:
    """Decrypt one SQLCipher page (page_no is 1-based)."""
    if len(page) != PAGE_SIZE:
        raise ValueError(f"bad page size {len(page)}")
    iv = page[IV_START:IV_END]
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    if page_no == 1:
        body = dec.update(page[16:DATA_END]) + dec.finalize()
        pt = b"SQLite format 3\x00" + body
    else:
        pt = dec.update(page[:DATA_END]) + dec.finalize()
    if len(pt) < PAGE_SIZE:
        pt += b"\x00" * (PAGE_SIZE - len(pt))
    return pt[:PAGE_SIZE]


def _wal_checksum(data: bytes, s0: int, s1: int, endian: str) -> Tuple[int, int]:
    for i in range(0, len(data), 8):
        x = int.from_bytes(data[i:i + 4], endian)
        y = int.from_bytes(data[i + 4:i + 8], endian)
        s0 = (s0 + x + s1) & 0xFFFFFFFF
        s1 = (s1 + y + s0) & 0xFFFFFFFF
    return s0, s1


def parse_wal(wal_path: Path) -> Tuple[List[Tuple[int, bytes]], int]:
    """
    Parse a SQLite WAL, verify salts and cumulative checksums, and return
    (committed_frames[(pgno, encrypted_page_bytes)], target_page_count).
    Stale frames from previous WAL generations (different salt) are ignored.
    """
    wal_path = Path(wal_path)
    if not wal_path.exists():
        return [], 0
    data = wal_path.read_bytes()
    if len(data) < 32:
        return [], 0

    magic = struct.unpack_from(">I", data, 0)[0]
    page_size = struct.unpack_from(">I", data, 8)[0]
    if magic not in (0x377F0682, 0x377F0683) or page_size != PAGE_SIZE:
        LOG.warning("WAL 头部不符合预期 (magic=%#x, page=%s)，忽略 WAL", magic, page_size)
        return [], 0

    endian = "little" if magic == 0x377F0682 else "big"
    salt1, salt2 = struct.unpack_from(">II", data, 16)
    hdr_ck = struct.unpack_from(">II", data, 24)
    calc = _wal_checksum(data[:24], 0, 0, endian)
    if calc != hdr_ck:
        LOG.warning("WAL 头部校验和不匹配，忽略 WAL")
        return [], 0

    frames: List[Tuple[int, int, bytes]] = []
    s0, s1 = hdr_ck
    pos = 32
    last_commit = -1
    target_pages = 0
    frame_size = 24 + PAGE_SIZE
    while pos + frame_size <= len(data):
        fh = data[pos:pos + 24]
        page = data[pos + 24:pos + 24 + PAGE_SIZE]
        pgno, dbsize = struct.unpack_from(">II", fh, 0)
        fs1, fs2 = struct.unpack_from(">II", fh, 8)
        if (fs1, fs2) != (salt1, salt2):
            break
        s0, s1 = _wal_checksum(fh[:8], s0, s1, endian)
        s0, s1 = _wal_checksum(page, s0, s1, endian)
        stored = struct.unpack_from(">II", fh, 16)
        if stored != (s0, s1):
            break
        frames.append((pgno, dbsize, page))
        if dbsize != 0:
            last_commit = len(frames) - 1
            target_pages = dbsize
        pos += frame_size

    if last_commit < 0:
        return [], 0
    committed = frames[:last_commit + 1]
    return [(pgno, page) for pgno, _dbsize, page in committed], target_pages


def _quick_check(path: Path) -> Tuple[bool, str]:
    try:
        con = sqlite3.connect(sqlite_uri_ro(path), uri=True, timeout=5)
        try:
            res = con.execute("PRAGMA quick_check").fetchall()
        finally:
            con.close()
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if len(res) == 1 and str(res[0][0]).lower() == "ok":
        return True, "ok"
    detail = "; ".join(str(r[0]) for r in res[:3])[:300]
    return False, detail or "完整性检查未通过"


def _header_page_count(path: Path) -> int:
    try:
        with open(path, "rb") as f:
            f.seek(28)
            raw = f.read(4)
            return struct.unpack(">I", raw)[0] if len(raw) == 4 else 0
    except Exception:
        return 0


def _copy_file_buffered(src: Path, dst: Path, chunk_size: int) -> None:
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        shutil.copyfileobj(fin, fout, chunk_size)


def _copy_stable_files(src_db: Path, raw_dir: Path) -> Tuple[Path, Path]:
    """
    Copy the main database and its WAL into raw_dir before decrypting.

    QQ is usually running while we read its database and may checkpoint the WAL
    into the main file at any moment. Decrypting straight from the live files
    makes that race much wider (decrypting a large DB takes seconds), and a
    checkpoint landing in the middle produces a page mixture that SQLite reports
    as "database disk image is malformed". Copying first keeps the live-file
    window down to a plain byte copy and retries when the main file changed
    while we copied it.
    """
    raw_db = raw_dir / "main.db"
    raw_wal = raw_dir / "main.db-wal"
    wal_src = Path(str(src_db) + "-wal")
    last_exc: Optional[Exception] = None

    for _attempt in range(RAW_COPY_ATTEMPTS):
        try:
            st_before = src_db.stat()
            _copy_file_buffered(src_db, raw_db, 4 * 1024 * 1024)
            st_mid = src_db.stat()
            if wal_src.exists():
                _copy_file_buffered(wal_src, raw_wal, 1024 * 1024)
            else:
                try:
                    raw_wal.unlink()
                except FileNotFoundError:
                    pass
            st_after = src_db.stat()
            stable = (
                st_before.st_size == st_mid.st_size == st_after.st_size
                and st_before.st_mtime_ns == st_mid.st_mtime_ns == st_after.st_mtime_ns
            )
            if stable:
                return raw_db, raw_wal
        except Exception as exc:
            last_exc = exc
        time.sleep(0.15)

    detail = f" ({type(last_exc).__name__}: {last_exc})" if last_exc else ""
    raise SnapshotError(f"数据库在复制期间持续变化或无法读取: {src_db}{detail}")


def _decrypt_main(raw_db: Path, key: bytes, dest_db: Path, source_label: Path) -> int:
    with open(raw_db, "rb") as fin:
        magic = fin.read(16)
        if magic != b"SQLite header 3\x00":
            raise SnapshotError(f"不是预期的 QQ NT 数据库头: {source_label}")
        fin.seek(PREFIX_SIZE)
        pages = 0
        with open(dest_db, "wb") as fout:
            page_no = 1
            while True:
                pg = fin.read(PAGE_SIZE)
                if len(pg) < PAGE_SIZE:
                    break
                fout.write(decrypt_db_page(pg, key, page_no))
                pages += 1
                page_no += 1
    if pages == 0:
        raise SnapshotError(f"数据库为空: {source_label}")
    return pages


def _apply_wal(base_db: Path, frames: List[Tuple[int, bytes]], key: bytes, dest: Path) -> None:
    shutil.copyfile(base_db, dest)
    with open(dest, "r+b") as f:
        for pgno, raw_page in frames:
            if pgno <= 0:
                continue
            pt = decrypt_db_page(raw_page, key, pgno)
            f.seek((pgno - 1) * PAGE_SIZE)
            f.write(pt)


def _wal_candidate(base_work: Path, dest: Path, mode: str, target_pages: int, header_pages: int) -> None:
    """Create a WAL-finished candidate file and adjust its size/header as requested."""
    shutil.copyfile(base_work, dest)
    cur_pages = dest.stat().st_size // PAGE_SIZE
    with open(dest, "r+b") as f:
        if mode == "target":
            target_bytes = target_pages * PAGE_SIZE
            if cur_pages < target_pages:
                f.truncate(target_bytes)
            f.seek(28)
            f.write(struct.pack(">I", target_pages))
        elif mode == "header":
            if 0 < header_pages < cur_pages:
                f.truncate(header_pages * PAGE_SIZE)


def build_snapshot(src_db: Path, key: bytes, dest_db: Path) -> Dict[str, int]:
    src_db = Path(src_db)
    dest_db = Path(dest_db)
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    raw_dir = Path(tempfile.mkdtemp(prefix=".snap_", dir=str(dest_db.parent)))
    try:
        raw_db, raw_wal = _copy_stable_files(src_db, raw_dir)
        base_pages = _decrypt_main(raw_db, key, dest_db, src_db)

        frames: List[Tuple[int, bytes]] = []
        target_pages = 0
        wal_path = Path(str(src_db) + "-wal")
        try:
            frames, target_pages = parse_wal(raw_wal)
        except Exception as exc:
            LOG.warning("读取 WAL 失败 %s: %s", wal_path, exc)
            frames, target_pages = [], 0

        if not frames or target_pages <= 0:
            ok, detail = _quick_check(dest_db)
            if not ok:
                raise SnapshotError(f"主数据库解密后校验失败 ({detail}): {src_db}")
            return {
                "pages": dest_db.stat().st_size // PAGE_SIZE,
                "wal_frames": 0,
                "wal_target": 0,
                "wal_applied": False,
                "base_pages": base_pages,
            }

        work = raw_dir / "wal_applied.db"
        _apply_wal(dest_db, frames, key, work)
        checks: List[Tuple[str, str]] = []

        # 1) Leave the file untouched: SQLite ignores page-preallocation slack
        #    beyond the page count in page 1, and this avoids cutting off pages
        #    when the header page count is stale.
        ok, detail = _quick_check(work)
        checks.append(("保留 WAL 页", detail))
        if ok:
            shutil.copyfile(work, dest_db)
            return {
                "pages": work.stat().st_size // PAGE_SIZE,
                "wal_frames": len(frames),
                "wal_target": target_pages,
                "wal_applied": True,
                "base_pages": base_pages,
            }

        # 2) Trust the WAL commit size (SQLite's own recovery uses this value).
        cand = raw_dir / "wal_target.db"
        _wal_candidate(work, cand, "target", target_pages, 0)
        ok, detail = _quick_check(cand)
        checks.append((f"按 WAL 页数 {target_pages}", detail))
        if ok:
            shutil.copyfile(cand, dest_db)
            return {
                "pages": cand.stat().st_size // PAGE_SIZE,
                "wal_frames": len(frames),
                "wal_target": target_pages,
                "wal_applied": True,
                "base_pages": base_pages,
            }

        # 3) Legacy behaviour: truncate to the page count stored in page 1.
        header_pages = _header_page_count(work)
        if 0 < header_pages < work.stat().st_size // PAGE_SIZE:
            cand = raw_dir / "header_pages.db"
            _wal_candidate(work, cand, "header", target_pages, header_pages)
            ok, detail = _quick_check(cand)
            checks.append((f"按头部页数 {header_pages}", detail))
            if ok:
                shutil.copyfile(cand, dest_db)
                return {
                    "pages": header_pages,
                    "wal_frames": len(frames),
                    "wal_target": target_pages,
                    "wal_applied": True,
                    "base_pages": base_pages,
                }

        # 4) If every WAL variant fails, use the decrypted main DB when it is
        #    valid on its own. It may be one checkpoint behind, but the next
        #    capture run can catch up and the user still gets their records.
        base_ok, base_detail = _quick_check(dest_db)
        if base_ok:
            LOG.warning(
                "WAL 应用后校验失败，已回退到主数据库快照 %s（%s；WAL 帧 %d，目标页数 %d）",
                src_db,
                "; ".join(f"{label}: {detail}" for label, detail in checks),
                len(frames),
                target_pages,
            )
            return {
                "pages": dest_db.stat().st_size // PAGE_SIZE,
                "wal_frames": 0,
                "wal_target": target_pages,
                "wal_applied": False,
                "wal_skipped": len(frames),
                "base_pages": base_pages,
                "fallback": True,
            }

        raise SnapshotError(
            "WAL 应用后校验失败 ("
            + "; ".join(f"{label}: {detail}" for label, detail in checks)
            + f"；主库校验: {base_detail}；WAL 帧 {len(frames)}，目标页数 {target_pages}): {src_db}"
        )
    finally:
        shutil.rmtree(raw_dir, ignore_errors=True)


def build_all_snapshots(
    account_dir: Path,
    keys_info: Dict[str, Dict[str, str]],
    out_dir: Path,
    db_names: List[str],
    log: Optional[logging.Logger] = None,
    retries: int = 3,
) -> Dict[str, Path]:
    from . import keys as keys_mod

    log = log or LOG
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    last_error: Optional[Exception] = None

    for attempt in range(1, retries + 1):
        result: Dict[str, Path] = {}
        try:
            for name in db_names:
                if name not in keys_info:
                    continue
                src = keys_mod.db_path(account_dir, name)
                if not src.exists():
                    log.warning("数据库不存在，跳过: %s", src)
                    continue
                key = bytes.fromhex(keys_info[name]["key"])
                dest = out_dir / name.replace(".db", "_plain.db")
                try:
                    info = build_snapshot(src, key, dest)
                except Exception as exc:
                    raise SnapshotError(f"{name}: {exc}") from exc
                result[name] = dest
                if info.get("fallback"):
                    log.warning(
                        "已解密 %s: %d 页；WAL 未通过校验，已回退到主数据库快照（跳过 %d 帧）",
                        name, info["pages"], info.get("wal_skipped", 0),
                    )
                else:
                    log.info(
                        "已解密 %s: %d 页, 应用 WAL %d 帧",
                        name, info["pages"], info["wal_frames"],
                    )
            return result
        except Exception as exc:
            last_error = exc
            log.warning("构建数据库快照失败 (第 %d/%d 次): %s", attempt, retries, exc)
            time.sleep(0.8)
    raise SnapshotError(f"无法构建一致的数据库快照: {last_error}")
