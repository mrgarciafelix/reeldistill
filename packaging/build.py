#!/usr/bin/env python3
"""Build the ReelDistill Windows app: the folder, a portable .zip and the installer (.exe).

    python packaging/build.py                 # everything (needs Node.js and Python 3.13)
    python packaging/build.py --no-installer  # just the app folder and the zip

It runs on Windows (the release workflow) and on Linux (cross-build). It downloads, once, into packaging/work/cache:
Electron (Windows x64), Python for Windows (python.org's NuGet build), ffmpeg/ffprobe, and NSIS when no makensis is
installed. The engine and its dependencies are installed for Windows with uv, so Linux builds get Windows wheels.

Layout of the result (dist/ReelDistill/):
    ReelDistill.exe                 Electron, renamed, with the app's icon and version
    resources/app/                  the desktop shell (desktop/)
    resources/ui/                   the interface (ui/dist)
    resources/runtime/python/       Python + the engine + its dependencies
    resources/runtime/ffmpeg/       ffmpeg.exe, ffprobe.exe
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packaging"
WORK = PKG / "work"
CACHE = WORK / "cache"
DIST = ROOT / "dist"

ELECTRON_VERSION = "45.5.0"
ELECTRON_CONDA_BUILD = "h57928b3_0"
PYTHON_VERSION = "3.13.17"
PY_MINOR = "3.13"
NSIS_CONDA = {"linux": "linux-64/nsis-3.13-hc6190d5_0.conda", "win32": "win-64/nsis-3.12-h2be35fd_0.conda"}
FFMPEG_NPM = [
    ("https://registry.npmjs.org/@ffmpeg-installer/win32-x64/-/win32-x64-4.1.0.tgz", "package/ffmpeg.exe", "ffmpeg.exe"),
    ("https://registry.npmjs.org/@ffprobe-installer/win32-x64/-/win32-x64-5.1.0.tgz", "package/ffprobe.exe", "ffprobe.exe"),
]
WINDOWS_ONLY_DEPS = ["pywin32-ctypes", "colorama", "pyreadline3"]  # in case markers were evaluated for the build OS
STDLIB_DROP = ["test", "idlelib", "turtledemo", "tkinter", "ensurepip", "lib2to3", "pydoc_data"]


def say(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def run(cmd: list[str], **kw) -> None:
    say("$ " + " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


# ---------------------------------------------------------------------------
# downloads
# ---------------------------------------------------------------------------

def download(url: str, name: str | None = None, attempts: int = 3) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    dest = CACHE / (name or url.rstrip("/").rsplit("/", 1)[-1])
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    part = dest.with_name(dest.name + ".part")
    last: Exception | None = None
    for i in range(attempts):
        try:
            say(f"downloading {url}")
            req = urllib.request.Request(url, headers={"User-Agent": "reeldistill-build"})
            with urllib.request.urlopen(req, timeout=120) as resp, part.open("wb") as fh:
                shutil.copyfileobj(resp, fh, 1 << 20)
            part.replace(dest)
            return dest
        except Exception as exc:  # network hiccup or blocked host
            last = exc
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"couldn't download {url}: {last}")


def conda_members(path: Path, prefix: str, dest: Path, strip: str = "") -> int:
    """Extract files under `prefix` from a .conda package into dest (optionally removing `strip` from the paths)."""
    import zstandard

    n = 0
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not (name.startswith("pkg-") and name.endswith(".tar.zst")):
                continue
            data = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(z.read(name))).read()
            with tarfile.open(fileobj=io.BytesIO(data)) as t:
                for m in t.getmembers():
                    if not m.name.startswith(prefix) or not (m.isfile() or m.issym()):
                        continue
                    rel = m.name[len(strip):] if strip and m.name.startswith(strip) else m.name
                    target = dest / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if m.issym():
                        continue
                    with t.extractfile(m) as src, target.open("wb") as out:  # type: ignore[union-attr]
                        shutil.copyfileobj(src, out)
                    if m.mode & 0o111:
                        target.chmod(0o755)
                    n += 1
    return n


# ---------------------------------------------------------------------------
# pieces
# ---------------------------------------------------------------------------

def get_electron(dest: Path) -> str:
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    try:
        z = download(f"https://github.com/electron/electron/releases/download/v{ELECTRON_VERSION}/"
                     f"electron-v{ELECTRON_VERSION}-win32-x64.zip")
        with zipfile.ZipFile(z) as zf:
            zf.extractall(dest)
        return "github"
    except Exception as exc:
        say(f"GitHub download failed ({exc}); using conda-forge's Electron build")
    pkg = download(f"https://conda.anaconda.org/conda-forge/win-64/electron-{ELECTRON_VERSION}-{ELECTRON_CONDA_BUILD}.conda")
    conda_members(pkg, "Library/lib/electron/", dest, strip="Library/lib/electron/")
    return "conda-forge"


def get_python(dest: Path) -> None:
    shutil.rmtree(dest, ignore_errors=True)
    nupkg = download(f"https://api.nuget.org/v3-flatcontainer/python/{PYTHON_VERSION}/python.{PYTHON_VERSION}.nupkg")
    with zipfile.ZipFile(nupkg) as z:
        for info in z.infolist():
            if not info.filename.startswith("tools/") or info.is_dir():
                continue
            target = dest / info.filename[len("tools/"):]
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
    for name in STDLIB_DROP:
        shutil.rmtree(dest / "Lib" / name, ignore_errors=True)
    (dest / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
    if not (dest / "python.exe").exists():
        raise RuntimeError("the Python package has no python.exe")


def build_engine_wheel(out: Path) -> Path:
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", out, ROOT / "engine"])
    wheels = sorted(out.glob("reeldistill-*.whl"))
    if not wheels:
        raise RuntimeError("no engine wheel was built")
    return wheels[-1]


def install_packages(site: Path, wheel: Path) -> None:
    uv = shutil.which("uv")
    if not uv:
        run([sys.executable, "-m", "pip", "install", "--quiet", "uv"])
        uv = shutil.which("uv") or str(Path(sys.executable).with_name("uv" + (".exe" if os.name == "nt" else "")))
    reqs = [f"{wheel}[all]", *WINDOWS_ONLY_DEPS]
    run([uv, "pip", "install", "--target", site, "--python-platform", "x86_64-pc-windows-msvc", "--python-version",
         PY_MINOR, "--only-binary", ":all:", "--no-cache", "--link-mode", "copy", *reqs])
    for p in site.rglob("__pycache__"):
        shutil.rmtree(p, ignore_errors=True)
    # Never used at run time: pip, and OpenCV's video plugin (the app reads video with ffmpeg).
    for pattern in ("pip", "pip-*.dist-info"):
        for p in site.glob(pattern):
            shutil.rmtree(p, ignore_errors=True)
    for p in site.glob("cv2/opencv_videoio_ffmpeg*.dll"):
        p.unlink()
    # Scripts uv may have written for the target: the app runs modules with python -m.
    shutil.rmtree(site / "bin", ignore_errors=True)


def compile_bytecode(lib: Path) -> None:
    """Precompile with the same Python minor version, as unchecked-hash .pyc: the first start is faster and the
    files stay valid whatever timestamps the installer gives them."""
    if f"{sys.version_info.major}.{sys.version_info.minor}" != PY_MINOR:
        say(f"skipping bytecode: this is Python {sys.version_info.major}.{sys.version_info.minor}, the app uses {PY_MINOR}")
        return
    subprocess.run([sys.executable, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    str(lib)], check=False, stdout=subprocess.DEVNULL)


def latest_btbn_zip() -> str:
    """The newest release-branch LGPL build; the shared one (ffmpeg and ffprobe share their DLLs) when there is one."""
    req = urllib.request.Request("https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest",
                                 headers={"User-Agent": "reeldistill-build", "Accept": "application/vnd.github+json",
                                          **({"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"}
                                             if os.environ.get("GITHUB_TOKEN") else {})})
    with urllib.request.urlopen(req, timeout=60) as resp:
        assets = json.load(resp).get("assets", [])
    best = None
    for a in assets:
        m = re.fullmatch(r"ffmpeg-n(\d+)\.(\d+)-latest-win64-lgpl(-shared)?-\d+\.\d+\.zip", a.get("name", ""))
        if m:
            key = (int(m.group(1)), int(m.group(2)), bool(m.group(3)))
            if best is None or key > best[0]:
                best = (key, a["browser_download_url"])
    if not best:
        raise RuntimeError("no LGPL win64 build in the latest BtbN release")
    return best[1]


def get_ffmpeg(dest: Path, source: str) -> str:
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    if source in ("auto", "btbn"):
        try:
            url = latest_btbn_zip()
            z = download(url)
            with zipfile.ZipFile(z) as zf:
                for name in zf.namelist():
                    base = name.rsplit("/", 1)[-1]
                    in_bin = "/bin/" in name
                    if (in_bin and (base.endswith(".dll") or base in ("ffmpeg.exe", "ffprobe.exe"))) or base == "LICENSE.txt":
                        (dest / base).write_bytes(zf.read(name))
            if (dest / "ffmpeg.exe").exists() and (dest / "ffprobe.exe").exists():
                (dest / "SOURCE.txt").write_text(f"FFmpeg LGPL build by BtbN ({url.rsplit('/', 1)[-1]}): "
                                                 "https://github.com/BtbN/FFmpeg-Builds\n"
                                                 "Source code: https://ffmpeg.org/download.html\n")
                return "btbn (LGPL)"
        except Exception as exc:
            if source == "btbn":
                raise
            say(f"BtbN ffmpeg not available ({exc}); using the npm builds")
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
    for url, member, out in FFMPEG_NPM:
        tgz = download(url, name=url.rsplit("/", 3)[-3] + "-" + url.rsplit("/", 1)[-1])
        with tarfile.open(tgz) as t:
            src = t.extractfile(member)
            if src is None:
                raise RuntimeError(f"{member} missing in {url}")
            (dest / out).write_bytes(src.read())
    (dest / "SOURCE.txt").write_text("FFmpeg Windows builds from the @ffmpeg-installer and @ffprobe-installer npm "
                                     "packages (GPL). Source code: https://ffmpeg.org/download.html\n")
    return "npm"


def build_ui(skip: bool) -> Path:
    dist = ROOT / "ui" / "dist"
    if not skip:
        npm = shutil.which("npm") or "npm"
        if not (ROOT / "ui" / "node_modules").exists():
            run([npm, "ci"] if (ROOT / "ui" / "package-lock.json").exists() else [npm, "install"], cwd=ROOT / "ui")
        run([npm, "run", "build"], cwd=ROOT / "ui")
    if not (dist / "index.html").exists():
        raise RuntimeError("ui/dist is missing: build the interface first")
    return dist


def set_exe_info(exe: Path, version: str) -> None:
    npm = shutil.which("npm") or "npm"
    node = shutil.which("node") or "node"
    if not (PKG / "node_modules" / "resedit").exists():
        run([npm, "install", "--no-audit", "--no-fund", "--silent"], cwd=PKG)
    run([node, PKG / "exe-info.mjs", exe, PKG / "icon.ico", version])


def find_makensis() -> list[str]:
    for cand in (os.environ.get("MAKENSIS"), shutil.which("makensis"),
                 r"C:\Program Files (x86)\NSIS\makensis.exe", r"C:\Program Files\NSIS\makensis.exe"):
        if cand and Path(cand).exists():
            return [cand]
    key = "win32" if os.name == "nt" else "linux"
    pkg = download(f"https://conda.anaconda.org/conda-forge/{NSIS_CONDA[key]}")
    root = WORK / "nsis"
    if not root.exists():
        conda_members(pkg, "", root)
    names = ("makensis.exe",) if os.name == "nt" else ("makensis",)
    found = sorted((p for p in root.rglob("makensis*") if p.is_file() and p.name in names), key=lambda p: len(p.parts))
    if not found:
        raise RuntimeError("couldn't find makensis in the NSIS package")
    exe = found[0]
    exe.chmod(0o755) if os.name != "nt" else None
    nsisdir = next((d for d in (root / "NSIS", root / "share" / "nsis", root / "Library" / "share" / "nsis", exe.parent,
                                exe.parent.parent) if (d / "Include" / "MUI2.nsh").exists()), None)
    if nsisdir:
        os.environ["NSISDIR"] = str(nsisdir)
    return [str(exe)]


def du(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-installer", action="store_true", help="skip the NSIS installer")
    ap.add_argument("--skip-ui", action="store_true", help="use the existing ui/dist")
    ap.add_argument("--ffmpeg", choices=["auto", "btbn", "npm"], default="auto")
    ap.add_argument("--reuse-runtime", action="store_true", help="keep packaging/work/python if it's there")
    args = ap.parse_args()

    from importlib import util

    if not util.find_spec("zstandard"):
        run([sys.executable, "-m", "pip", "install", "--quiet", "zstandard"])

    version = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "engine/src/reeldistill/__init__.py").read_text()).group(1)
    say(f"ReelDistill {version}: Electron {ELECTRON_VERSION}, Python {PYTHON_VERSION}")
    WORK.mkdir(parents=True, exist_ok=True)

    ui = build_ui(args.skip_ui)

    electron = WORK / "electron"
    electron_source = get_electron(electron)
    say(f"Electron from {electron_source}")

    python = WORK / "python"
    if not (args.reuse_runtime and (python / "python.exe").exists()):
        get_python(python)
        wheel = build_engine_wheel(WORK / "wheels")
        install_packages(python / "Lib" / "site-packages", wheel)
        compile_bytecode(python / "Lib")
    ffmpeg = WORK / "ffmpeg"
    ffmpeg_source = get_ffmpeg(ffmpeg, args.ffmpeg)
    say(f"ffmpeg from {ffmpeg_source}")

    app = DIST / "ReelDistill"
    shutil.rmtree(app, ignore_errors=True)
    shutil.copytree(electron, app)
    (app / "electron.exe").rename(app / "ReelDistill.exe")
    (app / "resources" / "default_app.asar").unlink(missing_ok=True)
    res = app / "resources"
    shutil.copytree(ROOT / "desktop", res / "app", ignore=shutil.ignore_patterns("node_modules", "*.log", "out", "dist"))
    shutil.copytree(ui, res / "ui")
    shutil.copytree(python, res / "runtime" / "python")
    shutil.copytree(ffmpeg, res / "runtime" / "ffmpeg")
    (res / "app" / "build.json").write_text(json.dumps({"version": version, "electron": electron_source,
                                                         "ffmpeg": ffmpeg_source, "python": PYTHON_VERSION,
                                                         "built": time.strftime("%Y-%m-%d %H:%M")}, indent=2))
    set_exe_info(app / "ReelDistill.exe", version)
    say(f"app folder: {app} ({du(app) / 1e6:.0f} MB)")

    DIST.mkdir(exist_ok=True)
    portable = DIST / f"ReelDistill-{version}-win-x64.zip"
    portable.unlink(missing_ok=True)
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(app.rglob("*")):
            if p.is_file():
                z.write(p, Path("ReelDistill") / p.relative_to(app))
    say(f"portable zip: {portable} ({portable.stat().st_size / 1e6:.0f} MB)")

    if not args.no_installer:
        makensis = find_makensis()
        out = DIST / f"ReelDistill-Setup-{version}.exe"
        run([*makensis, "-V2", f"-DVERSION={version}", f"-DAPPDIR={app}", f"-DOUTFILE={out}",
             f"-DICON={PKG / 'icon.ico'}", PKG / "installer.nsi"])
        say(f"installer: {out} ({out.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
