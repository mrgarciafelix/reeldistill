"""Windows: keep child processes (ffmpeg, gallery-dl, yt-dlp…) from flashing console windows.

When the desktop app starts the engine without a console, every console program the engine starts would get a
window of its own. Setting REELDISTILL_NO_CONSOLE=1 makes every subprocess.Popen in this Python process (and, via
the environment, in the Python processes it starts through reeldistill) default to CREATE_NO_WINDOW.
"""

from __future__ import annotations

import os
import subprocess
import sys

_applied = False


def apply() -> None:
    global _applied
    if _applied or sys.platform != "win32" or os.environ.get("REELDISTILL_NO_CONSOLE") != "1":
        return
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    original = subprocess.Popen.__init__

    def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = flag
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = __init__  # type: ignore[method-assign]
    _applied = True
