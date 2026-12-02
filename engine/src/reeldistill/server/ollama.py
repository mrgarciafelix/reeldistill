"""Ollama (local AI) helpers: detect, start, install (Windows) and pull models with progress."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

import requests

from .. import control

INSTALLER_URL = "https://ollama.com/download/OllamaSetup.exe"
DOWNLOAD_PAGE = "https://ollama.com/download"


def _exe_candidates() -> list[Path]:
    out = []
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            out += [Path(local) / "Programs" / "Ollama" / "ollama.exe",
                    Path(local) / "Programs" / "Ollama" / "ollama app.exe"]
    elif sys.platform == "darwin":
        out += [Path("/Applications/Ollama.app/Contents/Resources/ollama"), Path("/usr/local/bin/ollama")]
    found = shutil.which("ollama")
    if found:
        out.insert(0, Path(found))
    return out


def find_exe() -> Path | None:
    return next((p for p in _exe_candidates() if p.exists() and p.name.startswith("ollama") and "app" not in p.name), None)


def status(url: str) -> dict:
    url = (url or "http://localhost:11434").rstrip("/")
    exe = find_exe()
    try:
        resp = requests.get(f"{url}/api/tags", timeout=2.5)
        models = [{"name": m.get("name", ""), "size": m.get("size", 0)} for m in resp.json().get("models", [])]
        running = True
    except (requests.RequestException, ValueError):
        models, running = [], False
    return {"installed": bool(exe) or running, "running": running, "models": models, "exe": str(exe or ""),
            "can_install": sys.platform == "win32", "download_page": DOWNLOAD_PAGE}


def start(url: str, wait: float = 30.0) -> bool:
    """Start the Ollama server in the background (the tray app on Windows). True once it answers."""
    if status(url)["running"]:
        return True
    app = None
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        cand = Path(local) / "Programs" / "Ollama" / "ollama app.exe"
        app = [str(cand)] if cand.exists() else None
    elif sys.platform == "darwin" and Path("/Applications/Ollama.app").exists():
        app = ["open", "-a", "Ollama"]
    if app is None:
        exe = find_exe()
        if not exe:
            return False
        app = [str(exe), "serve"]
    kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(app, **kwargs)
    end = time.time() + wait
    while time.time() < end:
        if status(url)["running"]:
            return True
        time.sleep(1)
    return False


def install_windows(progress: Callable[[str, int, int], None], should_stop: Callable[[], bool]) -> None:
    """Download OllamaSetup.exe and run it silently (per-user install, no admin needed)."""
    if sys.platform != "win32":
        raise RuntimeError("Automatic install is only available on Windows. Get Ollama from " + DOWNLOAD_PAGE)
    tmp = Path(tempfile.mkdtemp(prefix="rd-ollama-"))
    target = tmp / "OllamaSetup.exe"
    with requests.get(INSTALLER_URL, stream=True, timeout=60) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with target.open("wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                if should_stop():
                    raise control.Stopped()
                fh.write(chunk)
                done += len(chunk)
                progress("Downloading Ollama", done, total)
    progress("Installing Ollama", 0, 0)
    proc = subprocess.run([str(target), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=1800)
    shutil.rmtree(tmp, ignore_errors=True)
    if proc.returncode != 0:
        raise RuntimeError(f"The Ollama installer stopped with code {proc.returncode}.")


def pull(url: str, model: str, progress: Callable[[str, int, int], None], should_stop: Callable[[], bool]) -> None:
    """Download a model through Ollama's API, reporting overall bytes across its layers."""
    url = (url or "http://localhost:11434").rstrip("/")
    layers: dict[str, tuple[int, int]] = {}
    with requests.post(f"{url}/api/pull", json={"model": model, "name": model, "stream": True}, stream=True,
                       timeout=(10, 600)) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"Ollama couldn't download {model} (HTTP {resp.status_code}): {resp.text[:200]}")
        for raw in resp.iter_lines():
            if should_stop():
                raise control.Stopped()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if msg.get("error"):
                raise RuntimeError(str(msg["error"]))
            if msg.get("digest") and msg.get("total"):
                layers[msg["digest"]] = (int(msg.get("completed") or 0), int(msg["total"]))
            done = sum(d for d, _ in layers.values())
            total = sum(t for _, t in layers.values())
            progress(str(msg.get("status") or "Downloading"), done, total)
            if msg.get("status") == "success":
                return
