from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqrec.capture_job import run_capture_job


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="抓取 QQ 本地聊天记录（单次运行）")
    ap.add_argument("--config", default="", help="可选配置文件路径")
    ap.add_argument("--scheduled", action="store_true", help="计划任务模式（不输出控制台）")
    ap.add_argument("--refresh-keys", action="store_true", help="忽略密钥缓存，重新从 QQ 内存提取")
    ap.add_argument("--skip-export", action="store_true", help="只更新 SQLite，不导出 JSONL")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    return run_capture_job(
        config_path=args.config or None,
        refresh_keys=args.refresh_keys,
        skip_export=args.skip_export,
        console=(not args.scheduled and sys.stdout is not None),
    )


if __name__ == "__main__":
    sys.exit(main())