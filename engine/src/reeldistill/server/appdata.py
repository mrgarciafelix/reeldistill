"""The app's own state, outside any workspace: settings, the list of collections and per-machine paths."""

from __future__ import annotations

import copy
import datetime as dt
import os
import re
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from ..store import read_json, write_json

DEFAULT_SETTINGS: dict[str, Any] = {
    "setup_done": False,
    "library_dir": "",                  # "" = <Documents>/ReelDistill
    "default_language": "English",      # output language for new collections
    "ai": {
        "provider": "gemini",           # gemini | ollama | anthropic | openai | mock
        "model": "",
        "synth_model": "",
        "video_mode": "frames",
        "grounded_verification": False,
        "ollama_url": "http://localhost:11434",
        "openai_base_url": "https://api.openai.com/v1",
    },
    "speech": {"model": "turbo"},          # models.DEFAULT_SPEECH_MODEL; a saved choice is kept
    "instagram": {"mode": "app", "cookies_file": "", "browser": "firefox"},  # app | firefox | file
}


def default_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "ReelDistill"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ReelDistill"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "reeldistill"


def default_models_dir(data_dir: Path) -> Path:
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "ReelDistill" / "models"
    return data_dir / "models"


def documents_dir() -> Path:
    if sys.platform == "win32":
        try:  # the real Documents folder, even when OneDrive moved it
            import ctypes
            from ctypes import wintypes

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # CSIDL_PERSONAL
                return Path(buf.value)
        except Exception:
            pass
    docs = Path.home() / "Documents"
    return docs if docs.exists() else Path.home()


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def slugify(text: str) -> str:
    s = re.sub(r"[^\w\- ]+", "", text or "", flags=re.UNICODE).strip().replace(" ", "-")
    s = re.sub(r"-{2,}", "-", s).strip("-")[:60].strip("-")
    if s.lower() in WINDOWS_RESERVED:  # Windows can't create a folder called CON, NUL, COM1…
        s += "-collection"
    return s or "collection"


class AppData:
    def __init__(self, data_dir: Path, models_dir: Path | None = None, library_dir: Path | None = None):
        self.dir = Path(data_dir).expanduser()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.models_dir = Path(models_dir) if models_dir else default_models_dir(self.dir)
        self._library_override = Path(library_dir) if library_dir else None
        self._lock = threading.RLock()
        self.instagram_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    # -- paths ---------------------------------------------------------------
    @property
    def settings_path(self) -> Path:
        return self.dir / "settings.json"

    @property
    def collections_path(self) -> Path:
        return self.dir / "collections.json"

    @property
    def instagram_dir(self) -> Path:
        return self.dir / "instagram"

    @property
    def logs_dir(self) -> Path:
        return self.dir / "logs"

    @property
    def library_dir(self) -> Path:
        if self._library_override:
            return self._library_override
        custom = self.settings().get("library_dir")
        return Path(custom).expanduser() if custom else documents_dir() / "ReelDistill"

    # -- settings ------------------------------------------------------------
    def settings(self) -> dict:
        with self._lock:
            return _merge(DEFAULT_SETTINGS, read_json(self.settings_path, {}) or {})

    def update_settings(self, patch: dict) -> dict:
        with self._lock:
            merged = _merge(self.settings(), patch or {})
            write_json(self.settings_path, merged)
            return merged

    # -- collections registry ---------------------------------------------------
    def collections(self) -> list[dict]:
        with self._lock:
            data = read_json(self.collections_path, []) or []
            return [c for c in data if isinstance(c, dict) and c.get("id") and c.get("path")]

    def collection(self, cid: str) -> dict | None:
        return next((c for c in self.collections() if c["id"] == cid), None)

    def _save_collections(self, rows: list[dict]) -> None:
        write_json(self.collections_path, rows)

    def add_collection(self, name: str, path: Path, source: dict, language: str) -> dict:
        with self._lock:
            rows = self.collections()
            entry = {
                "id": "c" + uuid.uuid4().hex[:10],
                "name": name,
                "path": str(Path(path).resolve()),
                "source": source,
                "language": language,
                "created_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
            rows.append(entry)
            self._save_collections(rows)
            return entry

    def update_collection(self, cid: str, patch: dict) -> dict | None:
        with self._lock:
            rows = self.collections()
            for row in rows:
                if row["id"] == cid:
                    row.update({k: v for k, v in patch.items() if k not in ("id", "path")})
                    self._save_collections(rows)
                    return row
            return None

    def remove_collection(self, cid: str) -> dict | None:
        with self._lock:
            rows = self.collections()
            keep = [r for r in rows if r["id"] != cid]
            gone = next((r for r in rows if r["id"] == cid), None)
            self._save_collections(keep)
            return gone

    def new_workspace_path(self, name: str) -> Path:
        base = self.library_dir / slugify(name)
        path, n = base, 2
        taken = {Path(c["path"]).resolve() for c in self.collections()}
        while path.exists() or path.resolve() in taken:
            path = base.with_name(f"{base.name}-{n}")
            n += 1
        return path
