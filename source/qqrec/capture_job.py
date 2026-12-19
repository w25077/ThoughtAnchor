from __future__ import annotations

import json
import logging
import shutil
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import __version__
from .config import (
    app_data_dir,
    load_config,
    resolve_data_dir,
    resolve_qq_data_root,
)
from .export import export_jsonl
from .extract import ChatContext
from .keys import DB_NAMES, detect_account_dir, ensure_keys
from .sqlcipher_reader import SnapshotError, build_all_snapshots
from .store import record_failure, save_results

LOG = logging.getLogger("qqrec.capture")


class _CallbackHandler(logging.Handler):
    def __init__(self, callback: Callable[[str], None], formatter: logging.Formatter):
        super().__init__(level=logging.INFO)
        self.callback = callback
        self.setFormatter(formatter)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.callback(self.format(record))
        except Exception:
            pass


def _setup_job_logging(
    data_dir: Path,
    console: bool,
    callback: Optional[Callable[[str], None]],
) -> tuple:
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("qqrec")
    prev_level = logger.level
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    attached: List[logging.Handler] = []
    fh = logging.FileHandler(log_dir / "qqrec.log", encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    attached.append(fh)

    if callback is not None:
        ch = _CallbackHandler(callback, fmt)
        logger.addHandler(ch)
        attached.append(ch)

    if console and sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setLevel(logging.INFO)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
        attached.append(sh)

    return logger, prev_level, attached


def _detach_job_logging(logger: logging.Logger, prev_level: int, handlers: List[logging.Handler]) -> None:
    for h in handlers:
        try:
            logger.removeHandler(h)
            h.close()
        except Exception:
            pass
    try:
        logger.setLevel(prev_level)
    except Exception:
        pass


def _write_last_run(data_dir: Path, summary: Dict[str, Any]) -> None:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "last_run.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def run_capture_job(
    config_path: Optional[str] = None,
    refresh_keys: bool = False,
    skip_export: bool = False,
    console: bool = False,
    log_callback: Optional[Callable[[str], None]] = None,
) -> int:
    """
    Run one full capture pass:
      detect QQ account -> ensure DB keys -> decrypt snapshots -> extract anchors/context
      -> upsert local SQLite -> export JSONL -> update last_run.json.

    Returns 0 on success, 1 on failure. Never raises for expected failures.
    """
    data_dir = resolve_data_dir()
    logger, prev_level, handlers = _setup_job_logging(data_dir, console, log_callback)
    log = logging.getLogger("qqrec.capture")
    started = datetime.now().astimezone()
    run_id = started.strftime("%Y%m%d_%H%M%S")
    run_meta: Dict[str, Any] = {
        "run_id": run_id,
        "started_at": started.isoformat(timespec="seconds"),
        "status": "running",
        "account_uin": "",
    }
    db_path = data_dir / "qq_thoughts.db"
    tmp_dir = data_dir / "tmp" / f"run_{run_id}"

    log.info("=" * 18 + f" 思绪锚点 数据抓取 v{__version__} 开始 (run_id={run_id}) " + "=" * 18)
    try:
        cfg = load_config(config_path)
        data_dir = resolve_data_dir(cfg)
        root = resolve_qq_data_root(cfg)
        account_dir = detect_account_dir(root, str(cfg.get("account_uin") or "").strip())
        account_uin = int(account_dir.name)
        run_meta["account_uin"] = account_uin
        log.info("QQ 账号: %s, 数据目录: %s", account_uin, account_dir)
        log.info("记录设置: 锚点前后各 %s 条上下文", cfg.get("context_window", 10))

        key_cache = data_dir / "state" / "db_keys.json"
        keys_info = ensure_keys(
            account_dir, key_cache, DB_NAMES, refresh=refresh_keys, log=log
        )
        log.info("数据库密钥就绪: %s", ", ".join(sorted(keys_info.keys())))

        snapshots = build_all_snapshots(
            account_dir, keys_info, tmp_dir, list(keys_info.keys()), log=log
        )

        extractor = ChatContext(snapshots, account_uin, cfg)
        result = extractor.extract()

        run_meta["account_uid"] = extractor.my_uid or ""
        run_meta["my_nickname"] = extractor.my_nickname or ""
        run_meta["context_window"] = cfg.get("context_window", 10)
        finished = datetime.now().astimezone()
        run_meta["finished_at"] = finished.isoformat(timespec="seconds")
        run_meta["status"] = "success"

        save_results(db_path, result, run_meta)
        manifest = None
        if not skip_export:
            try:
                manifest = export_jsonl(db_path, data_dir / "exports")
            except Exception as exc:
                log.warning("导出 JSONL 失败（不影响 SQLite 入库）: %s", exc)

        stats = result.get("stats", {})
        duration = round((finished - started).total_seconds(), 1)
        summary = {
            "run_id": run_id,
            "status": "success",
            "started_at": run_meta["started_at"],
            "finished_at": run_meta["finished_at"],
            "duration_seconds": duration,
            "account_uin": account_uin,
            "account_uid": extractor.my_uid or "",
            "my_nickname": extractor.my_nickname or "",
            "stats": stats,
            "export": manifest.get("counts") if manifest else None,
            "db_path": str(db_path),
        }
        _write_last_run(data_dir, summary)
        log.info("抓取完成 (%.1fs): %s", duration, json.dumps(stats, ensure_ascii=False))
        return 0
    except Exception as exc:
        finished = datetime.now().astimezone()
        run_meta["finished_at"] = finished.isoformat(timespec="seconds")
        run_meta["status"] = "failed"
        err = f"{type(exc).__name__}: {exc}"
        log.error("抓取失败: %s", err)
        log.debug("traceback:\n%s", traceback.format_exc())
        try:
            record_failure(db_path, run_meta, err)
        except Exception:
            pass
        hint = (
            "如果提示无法获取密钥：请确认 QQ 已登录并保持运行后重试；"
            "成功运行一次后密钥会缓存到 data/state/db_keys.json。"
        )
        if isinstance(exc, SnapshotError):
            hint = (
                "QQ 数据库快照读取失败：请确认 QQ 正在运行且登录正常，然后重试；"
                "如果连续失败，请完全退出并重新登录 QQ 后再抓取。"
            )
        _write_last_run(
            data_dir,
            {
                "run_id": run_id,
                "status": "failed",
                "started_at": run_meta["started_at"],
                "finished_at": run_meta["finished_at"],
                "error": err,
                "hint": hint,
            },
        )
        return 1
    finally:
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass
        _detach_job_logging(logger, prev_level, handlers)


def run_scheduled_capture() -> int:
    return run_capture_job(console=False)