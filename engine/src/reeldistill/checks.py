"""Setup checks as data: what `reeldistill doctor` prints and what the desktop app's setup screen shows.

Each check is a dict: {"id", "label", "ok" (True / False / None for information only), "detail", "fix"}.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from typing import Any

from . import __version__
from .config import Config
from .store import Workspace

CHROMIUM_BROWSERS = ("chrome", "edge", "brave", "chromium", "opera", "vivaldi")


def check(id: str, label: str, ok: bool | None, detail: str = "", fix: str = "") -> dict[str, Any]:
    return {"id": id, "label": label, "ok": ok, "detail": detail, "fix": fix}


def _first_line(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=20)
        return (out.stdout or out.stderr).decode(errors="replace").splitlines()[0][:80]
    except Exception:
        return ""


def environment() -> dict[str, str]:
    return {"reeldistill": __version__, "python": platform.python_version(), "platform": platform.platform(),
            "executable": sys.executable}


def tool_checks(cfg: Config) -> list[dict]:
    """ffmpeg, ffprobe, the downloaders, speech recognition and OCR. Quick and offline."""
    out = []
    for tool in (cfg.extract.ffmpeg, cfg.extract.ffprobe):
        found = shutil.which(tool)
        version = _first_line([tool, "-version"]) if found else ""
        out.append(check(tool.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].removesuffix(".exe"), tool,
                         bool(found), version if found else "not found",
                         "" if found else "Install ffmpeg (Windows: winget install Gyan.FFmpeg) and reopen the app."))
    try:
        from gallery_dl import version as gdv

        out.append(check("gallery-dl", "gallery-dl", True, gdv.__version__))
    except Exception:
        out.append(check("gallery-dl", "gallery-dl", False, "not installed",
                         "pip install gallery-dl (needed to download from Instagram)"))
    try:
        from yt_dlp import version as ytv

        out.append(check("yt-dlp", "yt-dlp", True, ytv.__version__))
    except Exception:
        out.append(check("yt-dlp", "yt-dlp", None, "not installed: videos fall back to lower quality",
                         "pip install yt-dlp"))
    from .asr import faster_whisper_available

    fw = faster_whisper_available()
    out.append(check("faster-whisper", "faster-whisper", fw, "installed" if fw else "not installed",
                     "" if fw else "pip install faster-whisper (audio won't be transcribed)"))
    from .ocr import OCR

    ocr = OCR(cfg.extract)
    out.append(check("ocr", "OCR engine", True if ocr.enabled else None, ocr.engine,
                     "" if ocr.enabled else "pip install rapidocr_onnxruntime to read on-screen text"))
    return out


def cookie_check(cfg: Config) -> dict:
    f = cfg.fetch
    if f.cookies_file:
        from pathlib import Path

        exists = Path(f.cookies_file).expanduser().exists()
        return check("cookies", "Instagram login", exists, f"cookies file {f.cookies_file}",
                     "" if exists else "The cookies file doesn't exist: connect Instagram again.")
    if sys.platform == "win32" and f.browser.lower() in CHROMIUM_BROWSERS:
        return check("cookies", "Instagram login", False, f"from browser '{f.browser}'",
                     "Chromium browsers on Windows can't be read (app-bound encryption): use Firefox or a cookies.txt")
    return check("cookies", "Instagram login", None, f"from browser '{f.browser}'")


def provider_check(cfg: Config, ws: Workspace, online: bool = True, want_models: bool = False) -> dict:
    """Can the configured AI provider be reached, and does it offer the configured model?"""
    from .providers import ProviderError, make_provider

    try:
        prov = make_provider(cfg, ws, "understand")
    except ProviderError as exc:
        return check("ai", "AI provider", False, str(exc), "Check [ai] provider and model.")
    result = check("ai", "AI provider", None, f"{prov.name} / {prov.model}")
    result.update(provider=prov.name, model=prov.model, synth_model=cfg.ai.synth_model or prov.model)
    if prov.name == "mock" or not online:
        return result
    try:
        models = prov.list_models()
    except ProviderError as exc:
        result.update(ok=False, detail=str(exc), fix="Check the API key or that the local server is running.")
        return result
    except Exception as exc:
        result.update(ok=False, detail=f"couldn't list models: {exc}", fix="Check your internet connection.")
        return result
    if want_models:
        result["models"] = sorted(models)
    if models:
        present = prov.model in models
        result.update(ok=present, detail=f"{prov.name} / {prov.model}" + ("" if present else " (not available)"),
                      fix="" if present else f"Pick one of: {', '.join(sorted(models)[:12])}")
    else:
        result.update(ok=True, detail=f"{prov.name} reachable")
    return result


def all_checks(cfg: Config, ws: Workspace, online: bool = True, want_models: bool = False) -> list[dict]:
    return tool_checks(cfg) + [cookie_check(cfg), provider_check(cfg, ws, online, want_models)]
