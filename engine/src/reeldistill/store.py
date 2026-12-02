"""Workspace layout, atomic JSON I/O and fingerprints used for caching."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable


def fingerprint(*parts: Any) -> str:
    """Stable short hash of JSON-serialisable parts (used to detect stale artifacts)."""
    blob = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def file_sha1(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _retry(fn, attempts: int = 12):
    """Run fn(), retrying briefly on PermissionError. On Windows a file that another process (the app reading it, an
    antivirus scan) holds open for a moment can't be replaced or opened; a short wait is enough."""
    for i in range(attempts):
        try:
            return fn()
        except PermissionError:
            if os.name != "nt" or i == attempts - 1:
                raise
            time.sleep(0.05 * (i + 1))


def replace_file(src: str | Path, dst: str | Path) -> None:
    """os.replace that waits out a reader or virus scanner briefly holding the destination open (Windows)."""
    _retry(lambda: os.replace(src, dst))


def read_json(path: Path, default: Any = None) -> Any:
    def load() -> Any:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    try:
        return _retry(load)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError:
        return default


def write_json(path: Path, data: Any) -> None:
    """Write JSON atomically (temp file + rename) so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, default=str)
        replace_file(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=path.suffix, dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        replace_file(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


_SAFE = re.compile(r"[^A-Za-z0-9_\-]+")


def safe_id(text: str, max_len: int = 64) -> str:
    cleaned = _SAFE.sub("-", text).strip("-")
    if not cleaned:
        cleaned = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    return cleaned[:max_len]


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.downloads = self.root / "downloads"
        self.items_dir = self.root / "items"
        self.synth_dir = self.root / "synth"
        self.cache_dir = self.root / "cache"
        self.out_dir = self.root / "out"
        self.state_dir = self.root / "state"

    def ensure(self) -> None:
        for d in (self.downloads, self.items_dir, self.synth_dir, self.cache_dir, self.out_dir, self.state_dir):
            d.mkdir(parents=True, exist_ok=True)

    # --- paths -----------------------------------------------------------
    def item_dir(self, item_id: str) -> Path:
        return self.items_dir / item_id

    def rel(self, path: Path) -> str:
        """Path relative to the workspace, with forward slashes (portable across OSes)."""
        try:
            return Path(os.path.relpath(Path(path).resolve(), self.root)).as_posix()
        except ValueError:  # different drive on Windows
            return Path(path).resolve().as_posix()

    def abs(self, rel_path: str) -> Path:
        p = Path(rel_path)
        return p if p.is_absolute() else (self.root / p)

    # --- items -----------------------------------------------------------
    def item_ids(self) -> list[str]:
        items = self.items()
        return [it["id"] for it in items]

    def items(self) -> list[dict]:
        out = []
        if not self.items_dir.exists():
            return out
        for d in self.items_dir.iterdir():
            data = read_json(d / "item.json")
            if data:
                out.append(data)
        out.sort(key=lambda it: (it.get("order", 0), it.get("id", "")))
        return out

    def load(self, item_id: str, name: str, default: Any = None) -> Any:
        return read_json(self.item_dir(item_id) / name, default)

    def save(self, item_id: str, name: str, data: Any) -> None:
        write_json(self.item_dir(item_id) / name, data)


def chunks(seq: list, size: int) -> Iterable[list]:
    size = max(1, int(size))
    for i in range(0, len(seq), size):
        yield seq[i : i + size]
