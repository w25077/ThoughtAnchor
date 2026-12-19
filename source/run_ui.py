from __future__ import annotations

import argparse
import json
import logging
import os
import re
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
        # Deliberately no SO_REUSEADDR here: on Windows that can report a port
        # as reusable while another QQ/ThoughtAnchor server is still bound to it.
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


def _version_tuple(value: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(value or "")))


def _version_is_newer(current: str, remote: str) -> bool:
    """True when the locally launched version should replace a running older server."""
    cur = _version_tuple(current)
    rem = _version_tuple(remote)
    if not cur:
        return False
    # If an older build has no version in /api/health, treat the local build as newer.
    if not rem:
        return True
    n = max(len(cur), len(rem))
    return cur + (0,) * (n - len(cur)) > rem + (0,) * (n - len(rem))


def _health_info(port: int, timeout: float = 0.6):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/api/health", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(data, dict) and data.get("app") == "ThoughtAnchorUI":
            return data
    except Exception:
        pass
    return None


def _wait_server_gone(port: int, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _health_info(port, timeout=0.35) and _port_free(port):
            return True
        time.sleep(0.2)
    return False


def _terminate_pid(pid: int) -> None:
    if not pid or pid == os.getpid():
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception:
        pass
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0) or 0),
                timeout=5,
            )
        except Exception:
            pass


def _stop_old_version_server(port: int, info: dict, logger: logging.Logger) -> bool:
    old_version = str(info.get("version") or "未知")
    old_pid = int(info.get("pid") or 0)
    logger.info(
        "检测到旧版本前端服务 v%s (pid=%s, port=%s)，自动停止并切换到 v%s",
        old_version, old_pid, port, __version__,
    )
    _say(f"检测到旧版本 v{old_version} 正在运行，正在自动停止并启动 v{__version__}…")
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{int(port)}/api/shutdown",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        pass
    if _wait_server_gone(port, 8.0):
        return True
    logger.warning("旧版本服务未在 8 秒内退出，尝试结束进程 pid=%s", old_pid)
    _terminate_pid(old_pid)
    ok = _wait_server_gone(port, 4.0)
    if not ok:
        logger.warning("旧版本服务仍占用端口 %s，无法自动停止", port)
    return ok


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
    stopped_ports = []
    ports = list(range(args.port, args.port + 20))
    # If an older version of the app is still serving a port (for example after
    # replacing the exe manually), stop it first instead of attaching to it.
    for p in ports:
        # Avoid an HTTP probe on every empty port: on Windows a closed loopback
        # port can wait for the full urllib timeout, making startup feel stuck.
        if _port_free(p):
            continue
        info = _health_info(p)
        if not info:
            continue
        remote_version = str(info.get("version") or "")
        if _version_is_newer(__version__, remote_version):
            _stop_old_version_server(p, info, logger)
            stopped_ports.append(p)
            continue
        existing_port = p
        break

    if existing_port:
        url = f"http://127.0.0.1:{existing_port}/"
        logger.info("前端本地服务已在运行: %s", url)
        _say(f"前端已在运行: {url}")
        if not args.no_browser:
            open_browser(url, args.browser)
        return 0

    candidate_ports = []
    for p in stopped_ports + ports:
        if p not in candidate_ports:
            candidate_ports.append(p)

    server = None
    last_start_error = None
    for p in candidate_ports:
        # Ports we just stopped are tried with a real bind too, because they may
        # be briefly in TIME_WAIT while the HTTP server's socket is closing.
        if p not in stopped_ports and not _port_free(p):
            continue
        try:
            server = webapi.create_server("127.0.0.1", p)
            chosen_port = p
            break
        except Exception as exc:
            last_start_error = exc
            logger.warning("在端口 %s 启动前端服务失败，尝试下一个端口: %s", p, exc)
    if server is None:
        logger.error("启动前端服务失败: %s", last_start_error)
        _say(f"启动前端服务失败: {last_start_error}")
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