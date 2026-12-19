from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional

APP_DIR_NAME = "ThoughtAnchor"
LEGACY_APP_DIR_NAME = "ThoughtRecorder"
CONTEXT_MIN = 0
CONTEXT_MAX = 100
DEFAULT_CONTEXT_WINDOW = 10


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Directory containing bundled resources (web/, tools/) in both source and frozen modes."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


PROJECT_ROOT = resource_root()

DEFAULT_CONFIG: Dict[str, Any] = {
    "account_uin": "",
    "qq_data_root": "",
    "context_window": DEFAULT_CONTEXT_WINDOW,
    "anchor_rules": {
        "self_sent": True,
        "at_me": True,
        "reply_to_me": True,
        "text_terms": ["{my_uin}"],
        "keywords": [],
        "at_me_names": ["{my_nickname}"],
        "include_at_all": False,
    },
    "schedule_time": "23:30",
    "timezone": "",
    "log_level": "INFO",
    "onboarding_done": False,
    "last_seen_version": "",
    "skip_update_version": "",
    "other_anchors": [],
}


def _local_appdata(dir_name: str = APP_DIR_NAME) -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / dir_name


def _local_appdata_dir() -> Path:
    """Return %LOCALAPPDATA%/ThoughtAnchor, migrating the old ThoughtRecorder folder once."""
    target = _local_appdata()
    if target.exists():
        return target
    legacy = _local_appdata(LEGACY_APP_DIR_NAME)
    if not legacy.exists():
        return target
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(legacy), str(target))
    except Exception:
        # If the old folder is locked (for example, an older build is still running),
        # keep using it rather than silently starting with an empty data directory.
        if not target.exists():
            return legacy
    return target


def app_data_dir() -> Path:
    """
    Resolve the local data directory.

    Priority:
      1. THOUGHT_ANCHOR_DATA_DIR environment variable (legacy aliases:
         THOUGHT_RECORDER_DATA_DIR, QQR_DATA_DIR; used for tests / advanced users)
      2. Frozen app:
           - if a sibling 'data' folder exists next to the exe, use it (portable / current machine)
           - otherwise %LOCALAPPDATA%/ThoughtAnchor (auto-migrates legacy ThoughtRecorder data)
      3. Source mode: <project>/data
    """
    env = (
        os.environ.get("THOUGHT_ANCHOR_DATA_DIR")
        or os.environ.get("THOUGHT_RECORDER_DATA_DIR")
        or os.environ.get("QQR_DATA_DIR")
        or ""
    ).strip()
    if env:
        return Path(os.path.expandvars(os.path.expanduser(env)))
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        portable = exe_dir / "data"
        if portable.exists():
            return portable
        return _local_appdata_dir()
    return PROJECT_ROOT / "data"


def resolve_data_dir(cfg: Optional[Dict[str, Any]] = None) -> Path:
    return app_data_dir()


def config_path() -> Path:
    return app_data_dir() / "config.json"


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _write_json(path: Path, obj: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _db_has_records(data_dir: Path) -> bool:
    """Heuristic for migrating older installs: a non-trivial local DB means onboarding was done."""
    try:
        p = data_dir / "qq_thoughts.db"
        return p.exists() and p.stat().st_size > 100_000
    except Exception:
        return False


def _normalize_loaded(raw: Dict[str, Any]) -> Dict[str, Any]:
    merged = deep_merge(DEFAULT_CONFIG, raw or {})
    merged.pop("data_dir", None)
    try:
        cw = int(merged.get("context_window", DEFAULT_CONTEXT_WINDOW))
    except Exception:
        cw = DEFAULT_CONTEXT_WINDOW
    merged["context_window"] = max(CONTEXT_MIN, min(CONTEXT_MAX, cw))
    merged["account_uin"] = str(merged.get("account_uin") or "").strip()
    if not isinstance(merged.get("anchor_rules"), dict):
        merged["anchor_rules"] = copy.deepcopy(DEFAULT_CONFIG["anchor_rules"])
    if not isinstance(merged.get("other_anchors"), list):
        merged["other_anchors"] = []
    return merged


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    if path:
        p = Path(path)
        if not p.exists():
            return copy.deepcopy(DEFAULT_CONFIG)
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig")) or {}
        except Exception:
            raw = {}
        return _normalize_loaded(raw)

    data_dir = app_data_dir()
    p = data_dir / "config.json"
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig")) or {}
        except Exception:
            raw = {}
        merged = _normalize_loaded(raw)
        changed = False
        if "onboarding_done" not in raw:
            merged["onboarding_done"] = _db_has_records(data_dir)
            changed = True
        elif "context_window" not in raw or not isinstance(raw.get("context_window"), int):
            changed = True
        if changed:
            try:
                _write_json(p, merged)
            except Exception:
                pass
        return merged

    # No config in the data directory yet: migrate legacy source config if present.
    raw: Dict[str, Any] = {}
    legacy = PROJECT_ROOT / "config.json"
    if not is_frozen() and legacy.exists():
        try:
            raw = json.loads(legacy.read_text(encoding="utf-8-sig")) or {}
        except Exception:
            raw = {}
    merged = _normalize_loaded(raw)
    if "onboarding_done" not in raw:
        merged["onboarding_done"] = _db_has_records(data_dir)
    try:
        _write_json(p, merged)
    except Exception:
        pass
    return merged


def save_config(cfg: Dict[str, Any], path: Optional[str] = None) -> None:
    p = Path(path) if path else config_path()
    _write_json(p, _normalize_loaded(cfg))


def resolve_qq_data_root(cfg: Dict[str, Any]) -> Path:
    raw = str(cfg.get("qq_data_root") or "").strip()
    if raw:
        return Path(os.path.expandvars(os.path.expanduser(raw)))
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents" / "Tencent Files"


def expand_placeholders(value: Any, ctx: Dict[str, Any]) -> Any:
    if isinstance(value, str):
        out = value
        for k, v in ctx.items():
            out = out.replace("{" + k + "}", str(v))
        return out
    if isinstance(value, list):
        return [expand_placeholders(x, ctx) for x in value]
    if isinstance(value, dict):
        return {k: expand_placeholders(v, ctx) for k, v in value.items()}
    return value