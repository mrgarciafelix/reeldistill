"""Progress events and cooperative stopping, for interfaces that drive the pipeline.

The CLI prints human-readable log lines as before. With ``--events`` it also prints one machine-readable line per
event, prefixed with ``EVENT_PREFIX``, so a UI can follow a run without parsing prose. A UI asks a run to stop by
creating the workspace's stop file; the pipeline checks it between reels and between AI batches, saves what it has
and exits with code 130.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

EVENT_PREFIX = "@@rd "
STOP_FILE_NAME = "stop"

_sink: Callable[[dict], None] | None = None
_stop_file: Path | None = None


class Stopped(BaseException):
    """The user asked the run to stop. A BaseException, so per-reel `except Exception` handlers don't swallow it."""


# ---------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------

def set_sink(fn: Callable[[dict], None] | None) -> None:
    global _sink
    _sink = fn


def print_sink(event: dict) -> None:
    """Write one event as a single JSON line on stdout (used by `reeldistill --events`)."""
    try:
        sys.stdout.write(EVENT_PREFIX + json.dumps(event, ensure_ascii=False, default=str) + "\n")
        sys.stdout.flush()
    except (OSError, ValueError):  # closed pipe: the UI went away; keep working
        pass


def emit(kind: str, **data: Any) -> None:
    if _sink is None:
        return
    event = {"type": kind, "time": round(time.time(), 3), **data}
    try:
        _sink(event)
    except Exception:  # an event must never break the pipeline
        pass


def parse_event(line: str) -> dict | None:
    """The event in a stdout line, or None if it's an ordinary log line."""
    if not line.startswith(EVENT_PREFIX):
        return None
    try:
        data = json.loads(line[len(EVENT_PREFIX):])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------
# stopping
# ---------------------------------------------------------------------------

def stop_file_for(workspace_root: Path) -> Path:
    return Path(workspace_root) / "state" / STOP_FILE_NAME


def set_stop_file(path: Path | None) -> None:
    global _stop_file
    _stop_file = Path(path) if path else None


def request_stop(workspace_root: Path) -> Path:
    path = stop_file_for(workspace_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(time.time()), encoding="utf-8")
    return path


def clear_stop(workspace_root: Path) -> None:
    try:
        stop_file_for(workspace_root).unlink()
    except FileNotFoundError:
        pass


def stop_requested() -> bool:
    return _stop_file is not None and _stop_file.exists()


def check_stop() -> None:
    if stop_requested():
        raise Stopped()


def sleep(seconds: float) -> None:
    """time.sleep that wakes up early (raising Stopped) when a stop is requested."""
    seconds = max(0.0, float(seconds))
    if _stop_file is None:  # nobody can ask us to stop: plain sleep
        time.sleep(seconds)
        return
    end = time.monotonic() + seconds
    while True:
        check_stop()
        left = end - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(0.5, left))
