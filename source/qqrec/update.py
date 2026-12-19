# -*- coding: utf-8 -*-
"""GitHub release checking, in-app update download and self-replacement."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .changelog import entry_for
from .config import app_data_dir, load_config, save_config

LOG = logging.getLogger("qqrec.update")

GITHUB_REPO = (os.environ.get("THOUGHT_ANCHOR_GITHUB_REPO") or "w25077/ThoughtAnchor").strip()
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"
RELEASES_URL = f"{GITHUB_URL}/releases"
LATEST_RELEASE_API = (
    os.environ.get("THOUGHT_ANCHOR_UPDATE_API_URL")
    or f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
).strip()
USER_AGENT = f"ThoughtAnchor/{__version__} (+{GITHUB_URL})"

UPDATE_CACHE_TTL = 300
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
MIN_EXE_BYTES = 1 * 1024 * 1024


class UpdateError(RuntimeError):
    pass


_CACHE: Dict[str, Any] = {"at": 0.0, "data": None}

_APPLY_UPDATE_PS1 = r'''param(
    [Parameter(Mandatory=$true)][string]$TargetExe,
    [Parameter(Mandatory=$true)][string]$NewExe,
    [Parameter(Mandatory=$true)][string]$WorkDir,
    [int]$WaitPid = 0,
    [int]$ParentPid = 0,
    [Parameter(Mandatory=$true)][string]$LogPath
)
$ErrorActionPreference = "Stop"

function Write-UpdateLog([string]$Message) {
    try {
        Add-Content -LiteralPath $LogPath -Value ((Get-Date).ToString("yyyy-MM-dd HH:mm:ss") + " " + $Message) -Encoding UTF8
    } catch { }
}

function Test-ProcessAlive([int]$ProcId) {
    if ($ProcId -le 0) { return $false }
    return [bool](Get-Process -Id $ProcId -ErrorAction SilentlyContinue)
}

try {
    Write-UpdateLog ("helper started; waiting for app processes to exit (" + $WaitPid + "," + $ParentPid + ")")
    for ($i = 0; $i -lt 240; $i++) {
        if (-not (Test-ProcessAlive $WaitPid) -and -not (Test-ProcessAlive $ParentPid)) { break }
        Start-Sleep -Milliseconds 250
    }
    Start-Sleep -Milliseconds 600

    $replaced = $false
    for ($i = 0; $i -lt 120; $i++) {
        try {
            Copy-Item -LiteralPath $NewExe -Destination $TargetExe -Force -ErrorAction Stop
            $replaced = $true
            break
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $replaced) {
        Write-UpdateLog "replace failed; relaunching the existing exe"
        try { Start-Process -FilePath $TargetExe -WorkingDirectory $WorkDir | Out-Null } catch { Write-UpdateLog ("relaunch old failed: " + $_.Exception.Message) }
        exit 1
    }
    Write-UpdateLog "replace ok; launching new exe"
    Start-Process -FilePath $TargetExe -WorkingDirectory $WorkDir | Out-Null
    Write-UpdateLog "done"
    exit 0
} catch {
    Write-UpdateLog ("fatal: " + $_.Exception.Message)
    try { Start-Process -FilePath $TargetExe -WorkingDirectory $WorkDir | Out-Null } catch { }
    exit 1
}
'''


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _normalize_version(raw: Any) -> str:
    m = re.fullmatch(r"\s*[vV]?(\d+(?:\.\d+){1,3})\s*", str(raw or ""))
    return m.group(1) if m else ""


def _version_tuple(v: str) -> Tuple[int, ...]:
    return tuple(int(x) for x in v.split(".") if x.isdigit())


def _is_newer(remote: str, current: str = __version__) -> bool:
    a, b = _version_tuple(remote), _version_tuple(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _update_dir() -> Path:
    d = app_data_dir() / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _update_log_path() -> Path:
    return _update_dir() / "update.log"


def _log_update(message: str) -> None:
    LOG.info(message)
    try:
        with open(_update_log_path(), "a", encoding="utf-8") as f:
            f.write(f"{_now_iso()} {message}\n")
    except Exception:
        pass


def _http_request(url: str, *, accept: str, timeout: float) -> urllib.request.Request:
    return urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": accept},
    )


def _fetch_latest_release(timeout: float = 8.0) -> Dict[str, Any]:
    req = _http_request(LATEST_RELEASE_API, accept="application/vnd.github+json", timeout=timeout)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("GitHub 上还没有已发布的正式版本") from exc
        if exc.code in (403, 429):
            raise UpdateError("GitHub 接口访问受限（可能触发了频率限制），请稍后再试") from exc
        raise UpdateError(f"检查更新失败：GitHub 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise UpdateError("无法连接 GitHub，请检查网络后重试") from exc
    except TimeoutError as exc:
        raise UpdateError("连接 GitHub 超时，请稍后重试") from exc
    except Exception as exc:
        raise UpdateError(f"检查更新失败：{exc}") from exc
    if not isinstance(data, dict):
        raise UpdateError("GitHub 返回的版本信息格式不正确")
    return data


def _asset_pick(release: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    assets = release.get("assets") or []
    if not isinstance(assets, list):
        return None, None
    exe_asset: Optional[Dict[str, Any]] = None
    checksum_asset: Optional[Dict[str, Any]] = None
    normalized: List[Dict[str, Any]] = []
    for a in assets:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if not name or not url:
            continue
        entry = {
            "name": name,
            "size": int(a.get("size") or 0),
            "url": url,
        }
        normalized.append(entry)
        low = name.lower()
        if checksum_asset is None and (low in ("sha256sums.txt", "sha256sums", "checksums.txt") or low.endswith(".sha256")):
            checksum_asset = entry
    for entry in normalized:
        if entry["name"].lower() in ("thoughtanchor.exe", "思绪锚点.exe"):
            exe_asset = entry
            break
    if exe_asset is None:
        for entry in normalized:
            if entry["name"].lower().endswith(".exe") and "thoughtanchor" in entry["name"].lower():
                exe_asset = entry
                break
    if exe_asset is None:
        for entry in normalized:
            if entry["name"].lower().endswith(".exe"):
                exe_asset = entry
                break
    return exe_asset, checksum_asset


def _release_payload(release: Dict[str, Any]) -> Dict[str, Any]:
    tag = str(release.get("tag_name") or "")
    version = _normalize_version(tag) or _normalize_version(release.get("name") or "")
    if not version:
        raise UpdateError("最新 Release 的版本号格式无法识别")
    exe_asset, checksum_asset = _asset_pick(release)
    body = str(release.get("body") or "").strip()
    if not body:
        entry = entry_for(version)
        body = "\n".join("- " + note for note in entry.get("notes") or [])
    available = _is_newer(version, __version__)
    return {
        "ok": True,
        "checked_at": _now_iso(),
        "current_version": __version__,
        "latest_version": version,
        "version": version,
        "update_available": available,
        "tag": tag or ("v" + version),
        "title": str(release.get("name") or "") or ("思绪锚点 v" + version),
        "notes": body,
        "published_at": str(release.get("published_at") or ""),
        "release_url": str(release.get("html_url") or RELEASES_URL),
        "asset_name": exe_asset["name"] if exe_asset else "",
        "asset_size": exe_asset["size"] if exe_asset else 0,
        "download_url": exe_asset["url"] if exe_asset else "",
        "checksum_url": checksum_asset["url"] if checksum_asset else "",
        "download_ready": bool(exe_asset),
        "github_url": GITHUB_URL,
        "releases_url": RELEASES_URL,
    }


def _with_prefs(payload: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    out = copy.deepcopy(payload)
    out["skip_version"] = str(cfg.get("skip_update_version") or "")
    return out


def check_for_update(force: bool = False) -> Dict[str, Any]:
    """Query the latest GitHub release. Uses a 5-minute cache for automatic checks."""
    now = time.time()
    cached = _CACHE.get("data")
    if not force and cached is not None and now - float(_CACHE.get("at") or 0) < UPDATE_CACHE_TTL:
        return _with_prefs(cached)
    payload = _release_payload(_fetch_latest_release())
    _CACHE["at"] = now
    _CACHE["data"] = payload
    return _with_prefs(payload)


def update_info() -> Dict[str, Any]:
    cfg = load_config()
    entry = entry_for(__version__)
    return {
        "ok": True,
        "current_version": __version__,
        "github_url": GITHUB_URL,
        "releases_url": RELEASES_URL,
        "repo": GITHUB_REPO,
        "announcement": entry,
        "announcement_pending": str(cfg.get("last_seen_version") or "") != __version__,
        "skip_version": str(cfg.get("skip_update_version") or ""),
        "update_supported": bool(getattr(sys, "frozen", False)),
    }


def ack_announcement() -> Dict[str, Any]:
    cfg = load_config()
    cfg["last_seen_version"] = __version__
    save_config(cfg)
    return update_info()


def skip_version(version: Any) -> Dict[str, Any]:
    raw = str(version or "").strip()
    normalized = _normalize_version(raw) if raw else ""
    if raw and not normalized:
        raise UpdateError("版本号格式无效")
    cfg = load_config()
    cfg["skip_update_version"] = normalized
    save_config(cfg)
    return {"ok": True, "skip_version": normalized}


def _download_file(url: str, dest: Path, timeout: float = 30.0) -> Tuple[int, str]:
    req = _http_request(url, accept="application/octet-stream", timeout=timeout)
    digest = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as fout:
            declared = str(resp.headers.get("Content-Length") or "").strip()
            if declared.isdigit() and int(declared) > MAX_DOWNLOAD_BYTES:
                raise UpdateError("更新包大小超出限制")
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise UpdateError("更新包大小超出限制")
                fout.write(chunk)
                digest.update(chunk)
    except UpdateError:
        raise
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"下载更新包失败：GitHub 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise UpdateError("下载更新包失败：无法连接 GitHub") from exc
    except TimeoutError as exc:
        raise UpdateError("下载更新包超时，请重试") from exc
    except Exception as exc:
        raise UpdateError(f"下载更新包失败：{exc}") from exc
    return total, digest.hexdigest()


def _fetch_text(url: str, timeout: float = 10.0) -> str:
    req = _http_request(url, accept="text/plain, */*", timeout=timeout)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(512 * 1024).decode("utf-8", "replace")
    except Exception as exc:
        raise UpdateError("下载校验文件失败，已取消更新") from exc


def _expected_checksum(text: str, asset_name: str) -> str:
    want = asset_name.strip().lower()
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) < 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            continue
        name = parts[-1].lstrip("*").strip().lower()
        if name == want:
            return parts[0].lower()
    return ""


def _clean_child_env() -> Dict[str, str]:
    """Strip PyInstaller's onefile environment so the relaunched exe starts fresh.

    A frozen app's child processes inherit _PYI_APPLICATION_HOME_DIR and friends,
    which point at the old process's temporary extraction directory. If the
    updater / new exe inherits them after the old process exits, the bootloader
    tries to reuse a deleted directory and shows an "Error" dialog.
    """
    env = os.environ.copy()
    for key in list(env.keys()):
        if key.startswith("_PYI_") or key == "_MEIPASS2":
            env.pop(key, None)
    return env


def _launch_updater(target_exe: Path, new_exe: Path) -> None:
    updates = new_exe.parent
    script_path = updates / "apply_update.ps1"
    script_path.write_text(_APPLY_UPDATE_PS1, encoding="utf-8")
    log_path = _update_log_path()
    args = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(script_path),
        "-TargetExe",
        str(target_exe),
        "-NewExe",
        str(new_exe),
        "-WorkDir",
        str(target_exe.parent),
        "-WaitPid",
        str(os.getpid()),
        "-ParentPid",
        str(os.getppid()),
        "-LogPath",
        str(log_path),
    ]
    flags = 0
    for name in ("CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        flags |= int(getattr(subprocess, name, 0) or 0)
    subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags,
        env=_clean_child_env(),
    )


def apply_update(version_hint: Any = None) -> Dict[str, Any]:
    """Download the latest release, verify it and hand over to the updater helper."""
    if not getattr(sys, "frozen", False):
        raise UpdateError("源码运行模式不支持自动更新，请使用打包后的 exe。")
    info = check_for_update(force=True)
    if not info.get("update_available"):
        raise UpdateError("当前已经是最新版本")
    version = info["version"]
    hint = _normalize_version(version_hint) if version_hint else ""
    if hint and hint != version:
        raise UpdateError("版本信息已经变化，请重新检查更新")
    if not info.get("download_ready") or not info.get("download_url"):
        raise UpdateError("最新版本还没有可下载的安装包，请前往 GitHub Releases 查看")

    target_exe = Path(sys.executable).resolve()
    workdir = target_exe.parent
    probe = workdir / f".ta_update_probe_{os.getpid()}"
    try:
        probe.write_bytes(b"ok")
        probe.unlink()
    except Exception as exc:
        raise UpdateError("程序所在文件夹不可写，无法自动更新；请把程序移到有写入权限的目录后再试") from exc

    updates = _update_dir()
    new_exe = updates / f"ThoughtAnchor-{version}.exe"
    temp_exe = updates / f"download-{version}-{os.getpid()}.tmp"
    _log_update(f"update start: {__version__} -> {version}, asset={info.get('asset_name')}")
    try:
        if temp_exe.exists():
            temp_exe.unlink()
        size, sha256 = _download_file(str(info["download_url"]), temp_exe)
        if size < MIN_EXE_BYTES:
            raise UpdateError("下载的更新包大小异常，已取消更新")
        checksum_url = str(info.get("checksum_url") or "")
        if checksum_url:
            expected = _expected_checksum(_fetch_text(checksum_url), str(info.get("asset_name") or ""))
            if not expected:
                raise UpdateError("更新包校验文件格式无法识别，已取消更新")
            if expected != sha256:
                raise UpdateError("下载的更新包校验失败，已取消更新")
            _log_update("checksum ok: " + sha256)
        else:
            _log_update("release has no checksum asset; skipped sha256 check")
        with open(temp_exe, "rb") as f:
            if f.read(2) != b"MZ":
                raise UpdateError("下载的文件不是有效的 Windows 程序，已取消更新")
        try:
            os.replace(temp_exe, new_exe)
        except Exception:
            # A previous update left this exact version file in use or read-only.
            new_exe = updates / f"ThoughtAnchor-{version}-{int(time.time())}.exe"
            os.replace(temp_exe, new_exe)
        _launch_updater(target_exe, new_exe)
        _log_update(f"updater launched: {new_exe.name} -> {target_exe}")
        return {
            "ok": True,
            "version": version,
            "asset_name": info.get("asset_name") or "",
            "asset_size": size,
            "sha256": sha256,
            "restarting": True,
            "message": "更新包已下载，正在替换程序并重启。",
        }
    except Exception:
        try:
            if temp_exe.exists():
                temp_exe.unlink()
        except Exception:
            pass
        raise
