"""NVIDIA's cuBLAS library, so speech recognition runs on an NVIDIA graphics card (Windows).

CTranslate2, the engine under faster-whisper, needs only the graphics card's driver and cuBLAS 12 (cublas64_12.dll,
which loads cublasLt64_12.dll) to run Whisper on an NVIDIA card. The driver doesn't include cuBLAS, so the app
downloads it once, when asked, from NVIDIA's own package on PyPI, checks it against a pinned SHA-256, and keeps just
those two libraries in <models>/cuda. Runs then load them from there (activate()), and fall back to the processor if
the card can't use them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Callable

import requests

from .store import replace_file

log = logging.getLogger("reeldistill")

# NVIDIA's cuBLAS for CUDA 12 (Windows, 64-bit). CUDA 12 libraries run with any CUDA 12 build of CTranslate2 and an
# NVIDIA driver from 2023 or later.
PACK = {
    "package": "nvidia-cublas-cu12",
    "version": "12.9.2.10",
    "url": "https://files.pythonhosted.org/packages/20/e2/fc9a0e985249d873150276d5afb02e39a66817fedbf1a385724393e505ed/"
           "nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl",
    "sha256": "623f43027d40d44ceadf0043f002bd25cf353e8f13ce90b9a87057019f560661",
    "size": 553162896,
    "files": {"nvidia/cublas/bin/cublasLt64_12.dll": "cublasLt64_12.dll",
              "nvidia/cublas/bin/cublas64_12.dll": "cublas64_12.dll"},
}
DLLS = ("cublasLt64_12.dll", "cublas64_12.dll")  # in load order: the first is what the second needs
MARKER = "pack.json"

_dll_dirs: list = []  # keeps os.add_dll_directory handles alive


class DownloadError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


def pack_dir(models_dir: Path) -> Path:
    return Path(models_dir) / "cuda"


def is_installed(folder: Path) -> bool:
    folder = Path(folder)
    marker = folder / MARKER
    return marker.exists() and all((folder / name).exists() for name in DLLS)


def status(models_dir: Path) -> dict:
    folder = pack_dir(models_dir)
    installed = is_installed(folder)
    info: dict = {}
    if installed:
        try:
            info = json.loads((folder / MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
    size = sum(p.stat().st_size for p in folder.glob("*.dll")) if installed else 0
    return {"installed": installed, "version": info.get("version", ""), "bytes": size, "path": str(folder),
            "download_mb": round(PACK["size"] / 1e6), "supported": sys.platform == "win32"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def download(models_dir: Path, progress: Callable[[int, int], None] | None = None,
             should_stop: Callable[[], bool] | None = None, pack: dict | None = None) -> Path:
    """Download NVIDIA's package, check it, and keep its two libraries in <models_dir>/cuda. An interrupted download
    continues where it stopped."""
    pack = pack or PACK
    folder = pack_dir(models_dir)
    if is_installed(folder):
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    wheel = folder / "package.whl"
    part = folder / "package.whl.part"
    total = int(pack["size"])
    if not (wheel.exists() and wheel.stat().st_size == total):
        have = part.stat().st_size if part.exists() else 0
        if have > total:
            have = 0
        if have < total:
            try:
                headers = {"Range": f"bytes={have}-"} if have else {}
                with requests.get(pack["url"], stream=True, timeout=60, headers=headers) as resp:
                    if have and resp.status_code == 206:
                        mode = "ab"
                    elif resp.status_code == 200:
                        mode, have = "wb", 0
                    else:
                        raise DownloadError(f"NVIDIA's library couldn't be downloaded (HTTP {resp.status_code}).")
                    done = have
                    with part.open(mode) as fh:
                        for chunk in resp.iter_content(1 << 20):
                            if should_stop and should_stop():
                                raise Cancelled("Download cancelled.")
                            fh.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
            except requests.RequestException as exc:
                log.warning("cuBLAS download failed: %s", exc)
                raise DownloadError("The download was interrupted. Try again: it continues where it stopped.") from exc
        got = part.stat().st_size if part.exists() else 0
        if got != total:
            part.unlink(missing_ok=True)
            raise DownloadError(f"The download was incomplete ({got} of {total} bytes). Try again.")
        replace_file(part, wheel)
    if _sha256(wheel) != pack["sha256"]:
        wheel.unlink(missing_ok=True)
        raise DownloadError("The downloaded file didn't match NVIDIA's published checksum, so it was deleted. Try again.")
    try:
        with zipfile.ZipFile(wheel) as z:
            for member, name in pack["files"].items():
                tmp = folder / (name + ".part")
                with z.open(member) as src, tmp.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 22)
                replace_file(tmp, folder / name)
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        raise DownloadError(f"NVIDIA's package couldn't be unpacked: {exc}") from exc
    (folder / MARKER).write_text(json.dumps({"package": pack["package"], "version": pack["version"],
                                             "files": sorted(pack["files"].values())}), encoding="utf-8")
    wheel.unlink(missing_ok=True)
    if progress:
        progress(total, total)
    log.info("NVIDIA cuBLAS %s installed in %s", pack["version"], folder)
    return folder


def remove(models_dir: Path) -> None:
    shutil.rmtree(pack_dir(models_dir), ignore_errors=True)


def activate(folder: Path | str) -> bool:
    """Make the downloaded libraries the ones CTranslate2 finds, by loading them now (and adding their folder to the
    search path for anything that looks them up by name). Windows only; False when there's nothing to load."""
    folder = Path(folder)
    if sys.platform != "win32" or not is_installed(folder):
        return False
    path = os.environ.get("PATH", "")
    if str(folder) not in path.split(os.pathsep):
        os.environ["PATH"] = str(folder) + os.pathsep + path
    try:
        _dll_dirs.append(os.add_dll_directory(str(folder)))
    except (AttributeError, OSError):
        pass
    import ctypes

    try:
        for name in DLLS:
            ctypes.WinDLL(str(folder / name))
    except OSError as exc:
        log.info("NVIDIA's cuBLAS in %s didn't load: %s", folder, exc)
        return False
    return True
