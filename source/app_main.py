from __future__ import annotations

import ctypes
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _fatal_log(text: str) -> None:
    try:
        from qqrec.config import app_data_dir
        d = app_data_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        from datetime import datetime
        with open(d / "fatal.log", "a", encoding="utf-8") as f:
            f.write(datetime.now().astimezone().isoformat(timespec="seconds") + "\n")
            f.write(text.rstrip() + "\n\n")
    except Exception:
        pass


def _msgbox(title: str, text: str) -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    except Exception:
        pass


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--scheduled-capture" in args:
        try:
            from qqrec.capture_job import run_scheduled_capture
            return run_scheduled_capture()
        except Exception:
            _fatal_log(traceback.format_exc())
            return 1

    try:
        import run_ui
        return run_ui.main(args)
    except SystemExit:
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        _fatal_log(tb)
        _msgbox(
            "思绪锚点 - 启动失败",
            "应用启动失败，请查看日志后重试。\n\n错误信息：\n" + str(exc),
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())