"""Start the ReelDistill server: `python -m reeldistill.server` (desktop app) or `reeldistill ui` (browser).

The desktop app passes --token, --data-dir, --static-dir and --parent-pid, then waits for the line
``REELDISTILL_READY {"port": …}`` on stdout before opening its window.
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .. import __version__, _winfix
from .appdata import AppData, default_data_dir

log = logging.getLogger("reeldistill.server")


def _setup_logging(logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(logs_dir / "server.log", maxBytes=2_000_000, backupCount=3,
                                              encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    root = logging.getLogger("reeldistill.server")
    root.handlers[:] = [fh, sh]
    root.setLevel(logging.INFO)
    root.propagate = False


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it exists; anything else: it's gone
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def default_static_dir() -> Path | None:
    here = Path(__file__).resolve().parent
    for cand in (here / "static", here.parents[3] / "ui" / "dist"):
        if (cand / "index.html").exists():
            return cand
    return None


def serve(port: int = 0, data_dir: str | None = None, static_dir: str | None = None, token: str | None = None,
          open_browser: bool = False, parent_pid: int | None = None, models_dir: str | None = None,
          library_dir: str | None = None, desktop: bool = False, host: str = "127.0.0.1") -> int:
    import uvicorn

    from .app import create_app
    from .service import Service

    _winfix.apply()
    os.environ.setdefault("REELDISTILL_NO_CONSOLE", "1" if desktop else "0")
    appdata = AppData(Path(data_dir) if data_dir else default_data_dir(),
                      Path(models_dir) if models_dir else None, Path(library_dir) if library_dir else None)
    _setup_logging(appdata.logs_dir)
    os.environ.setdefault("HF_HOME", str(appdata.models_dir / "huggingface"))
    service = Service(appdata, desktop=desktop)
    token = token or secrets.token_urlsafe(24)
    static = Path(static_dir) if static_dir else default_static_dir()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform != "win32":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, int(port or 0)))
    real_port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{real_port}/"
    server_box: dict = {}

    def on_ready() -> None:
        print("REELDISTILL_READY " + json.dumps({"port": real_port, "url": url, "version": __version__}), flush=True)
        log.info("ReelDistill %s listening on %s (data: %s)", __version__, url, appdata.dir)
        if open_browser:
            webbrowser.open(f"{url}#token={token}")

    def on_shutdown() -> None:
        srv = server_box.get("server")
        if srv is not None:
            threading.Timer(0.3, lambda: setattr(srv, "should_exit", True)).start()

    app = create_app(service, token, static, on_shutdown=on_shutdown, on_ready=on_ready)
    config = uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=3)
    server = uvicorn.Server(config)
    server_box["server"] = server

    if parent_pid:
        def watchdog() -> None:
            while not server.should_exit:
                if not _alive(parent_pid):
                    log.info("The app closed; shutting down.")
                    service.bus.close()
                    service.jobs.stop_all()
                    server.should_exit = True
                    return
                time.sleep(2)

        threading.Thread(target=watchdog, daemon=True, name="parent-watchdog").start()

    if not desktop and not open_browser:
        print(f"Open {url}#token={token}", flush=True)
    server.run(sockets=[sock])
    service.jobs.stop_all()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m reeldistill.server")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--data-dir")
    p.add_argument("--static-dir")
    p.add_argument("--models-dir")
    p.add_argument("--library-dir")
    p.add_argument("--token", default=os.environ.get("REELDISTILL_TOKEN"))
    p.add_argument("--parent-pid", type=int)
    p.add_argument("--desktop", action="store_true")
    p.add_argument("--open-browser", action="store_true")
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    return serve(port=args.port, data_dir=args.data_dir, static_dir=args.static_dir, token=args.token,
                 open_browser=args.open_browser, parent_pid=args.parent_pid, models_dir=args.models_dir,
                 library_dir=args.library_dir, desktop=args.desktop)
