from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqrec import __version__
from qqrec import webapi
from qqrec.config import load_config, resolve_data_dir

DATA_DIR = resolve_data_dir(load_config())
PID_FILE = DATA_DIR / "ui.pid"
LOG_DIR = DATA_DIR / "logs"


def _say(msg: str) -> None:
    if sys.stdout is not None:
        try:
            print(msg, flush=True)
        except Exception:
            pass


def setup_logging(quiet: bool = False) -> logging.Logger:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("qqrec")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    fh = logging.FileHandler(LOG_DIR / "ui.log", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if sys.stdout is not None and not quiet:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


def _write_pid(port: int) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "port": int(port),
                    "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass


def _remove_pid() -> None:
    try:
        data = json.loads(PID_FILE.read_text(encoding="utf-8"))
        if int(data.get("pid") or 0) == os.getpid():
            PID_FILE.unlink()
    except Exception:
        pass


def _port_free(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def _find_edge():
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


def open_browser(url: str, mode: str = "auto") -> None:
    if os.environ.get("THOUGHT_ANCHOR_NO_BROWSER", "").strip().lower() in ("1", "true", "yes"):
        return
    if mode == "default":
        webbrowser.open(url)
        return
    edge = _find_edge()
    if mode == "edge-app" or (mode == "auto" and edge):
        if edge:
            try:
                subprocess.Popen(
                    [
                        edge,
                        f"--app={url}",
                        "--window-size=1480,940",
                        "--disable-features=msEdgeSidebarV2",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
    webbrowser.open(url)


def stop_server() -> int:
    data = None
    try:
        data = json.loads(PID_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = None
    stopped = False
    if data:
        port = int(data.get("port") or 0)
        if port:
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/shutdown",
                    data=b"{}",
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                urllib.request.urlopen(req, timeout=2).read()
                stopped = True
            except Exception:
                pass
        time.sleep(0.7)
        try:
            pid = int(data.get("pid") or 0)
            if pid and pid != os.getpid():
                os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
    try:
        PID_FILE.unlink()
    except Exception:
        pass
    if stopped or data:
        _say("前端本地服务已停止。")
        return 0
    _say("没有发现正在运行的前端服务。")
    return 0


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="思绪锚点 - ThoughtAnchor 本地前端")
    ap.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器/应用窗口")
    ap.add_argument(
        "--browser",
        choices=["auto", "edge-app", "default"],
        default="auto",
        help="打开方式：auto 优先 Edge 应用窗口，default 使用默认浏览器",
    )
    ap.add_argument("--quiet", action="store_true", help="尽量不输出控制台信息")
    ap.add_argument("--stop", action="store_true", help="停止正在运行的前端本地服务")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    try:
        if sys.stdout and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr and hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    args = parse_args(argv)
    if args.stop:
        return stop_server()

    logger = setup_logging(quiet=args.quiet)

    existing_port = None
    chosen_port = None
    for p in range(args.port, args.port + 20):
        if webapi.is_our_server(p):
            existing_port = p
            break
        if _port_free(p):
            chosen_port = p
            break

    if existing_port:
        url = f"http://127.0.0.1:{existing_port}/"
        logger.info("前端本地服务已在运行: %s", url)
        _say(f"前端已在运行: {url}")
        if not args.no_browser:
            open_browser(url, args.browser)
        return 0

    if not chosen_port:
        _say("找不到可用端口，无法启动前端服务。")
        return 1

    try:
        server = webapi.create_server("127.0.0.1", chosen_port)
    except Exception as exc:
        logger.exception("启动前端服务失败")
        _say(f"启动前端服务失败: {exc}")
        return 1

    _write_pid(chosen_port)
    url = f"http://127.0.0.1:{chosen_port}/"
    logger.info("思绪锚点前端已启动: %s (pid=%s, version=%s)", url, os.getpid(), __version__)
    _say(f"思绪锚点已启动: {url}")
    _say("关闭服务：运行 stop_ui.bat，或在前端设置页点击「停止本地服务」。")

    if not args.no_browser:
        def _open_later():
            time.sleep(0.5)
            try:
                open_browser(url, args.browser)
            except Exception:
                logger.exception("打开浏览器失败")
        threading.Thread(target=_open_later, daemon=True).start()

    try:
        server.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.server_close()
        except Exception:
            pass
        _remove_pid()
        logger.info("前端服务已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())