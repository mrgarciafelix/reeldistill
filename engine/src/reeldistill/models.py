"""Download faster-whisper speech models into a plain folder, with byte-level progress and cancellation.

The desktop app downloads the model once during setup (with a progress bar) into <models_dir>/<name>/ and passes
[extract] asr_models_dir, so runs never wait on, or depend on, the Hugging Face cache.
"""

from __future__ import annotations

import fnmatch
import logging
import shutil
from pathlib import Path
from typing import Callable

import requests

from .store import replace_file

log = logging.getLogger("reeldistill")

HF = "https://huggingface.co"
ALLOW = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]

# The choices offered in the app. Sizes are approximate download sizes.
SPEECH_MODELS = [
    {"id": "base", "label": "Fast", "size_mb": 145, "note": "The quickest and the least accurate. For slow computers."},
    {"id": "small", "label": "Standard", "size_mb": 485,
     "note": "Faster than Most accurate, but it mishears more words, names and numbers."},
    {"id": "turbo", "label": "Most accurate", "size_mb": 1620,
     "note": "The best transcripts, in Spanish and English alike. Fastest on an NVIDIA graphics card; on the processor "
             "it takes a few times longer than Standard.", "recommended": True},
]
DEFAULT_SPEECH_MODEL = "turbo"

REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
    "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}


class DownloadError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


def model_dir(models_dir: Path, name: str) -> Path:
    return Path(models_dir) / name


def is_downloaded(models_dir: Path, name: str) -> bool:
    d = model_dir(models_dir, name)
    return (d / "model.bin").exists() and (d / "config.json").exists()


def status(models_dir: Path, name: str) -> dict:
    d = model_dir(models_dir, name)
    size = sum(p.stat().st_size for p in d.glob("*") if p.is_file() and not p.name.endswith(".part")) if d.exists() else 0
    return {"name": name, "downloaded": is_downloaded(models_dir, name), "path": str(d), "bytes": size}


def _files(session: requests.Session, repo: str) -> list[str]:
    resp = session.get(f"{HF}/api/models/{repo}", timeout=30)
    if resp.status_code != 200:
        raise DownloadError(f"Couldn't look up the speech model {repo} (HTTP {resp.status_code}).")
    names = [s.get("rfilename", "") for s in resp.json().get("siblings", [])]
    return [n for n in names if any(fnmatch.fnmatch(n, pat) for pat in ALLOW)]


def _size(session: requests.Session, url: str) -> int:
    resp = session.head(url, allow_redirects=True, timeout=30)
    try:
        return int(resp.headers.get("Content-Length") or resp.headers.get("X-Linked-Size") or 0)
    except ValueError:
        return 0


def download(models_dir: Path, name: str, progress: Callable[[int, int], None] | None = None,
             should_stop: Callable[[], bool] | None = None) -> Path:
    """Download model `name` into <models_dir>/<name>/. Calls progress(done_bytes, total_bytes).

    An interrupted download resumes: finished files are kept, and a half-downloaded file continues from where it
    stopped (HTTP Range) when the server allows it."""
    repo = REPOS.get(name, name if "/" in name else "")
    if not repo:
        raise DownloadError(f"Unknown speech model {name!r}.")
    dest = model_dir(models_dir, name)
    if is_downloaded(models_dir, name):
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    try:
        files = _files(session, repo)
        if "model.bin" not in files:
            raise DownloadError(f"{repo} doesn't look like a faster-whisper model.")
        urls = {f: f"{HF}/{repo}/resolve/main/{f}" for f in files}
        sizes = {f: _size(session, u) for f, u in urls.items()}
    except requests.RequestException as exc:
        log.warning("Speech model lookup failed: %s", exc)
        raise DownloadError("Couldn't reach Hugging Face (huggingface.co), where the speech model is downloaded from. "
                            "Check your internet connection, then try again.") from exc
    total = sum(sizes.values())
    done = 0
    # Small files first, so an interrupted download leaves at most the big file half-written (and that resumes).
    for f in sorted(files, key=lambda x: sizes.get(x, 0)):
        target = dest / f
        if target.exists() and sizes.get(f) and target.stat().st_size == sizes[f]:
            done += sizes[f]
            continue
        part = target.with_name(target.name + ".part")
        have = part.stat().st_size if part.exists() else 0
        if sizes.get(f) and have == sizes[f]:  # finished last time, just not renamed
            replace_file(part, target)
            done += have
            continue
        if sizes.get(f) and have > sizes[f]:  # a stale leftover: start that file again
            have = 0
        try:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with session.get(urls[f], stream=True, timeout=60, headers=headers) as resp:
                if have and resp.status_code == 206:
                    mode = "ab"
                elif resp.status_code == 200:
                    mode, have = "wb", 0
                else:
                    raise DownloadError(f"Download of {f} failed (HTTP {resp.status_code}).")
                done += have
                with part.open(mode) as fh:
                    for chunk in resp.iter_content(1 << 20):
                        if should_stop and should_stop():
                            raise Cancelled("Download cancelled.")
                        fh.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
        except requests.RequestException as exc:
            log.warning("Speech model download of %s failed: %s", f, exc)
            raise DownloadError("The download was interrupted. Try again: it continues where it stopped.") from exc
        if sizes.get(f) and part.stat().st_size != sizes[f]:
            got = part.stat().st_size
            part.unlink(missing_ok=True)
            raise DownloadError(f"The download of {f} was incomplete ({got} of {sizes[f]} bytes). Try again.")
        replace_file(part, target)
    if progress:
        progress(total, total)
    log.info("Speech model %s downloaded to %s", name, dest)
    return dest


def remove(models_dir: Path, name: str) -> None:
    shutil.rmtree(model_dir(models_dir, name), ignore_errors=True)
