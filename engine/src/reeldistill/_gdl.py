"""Run gallery-dl in-process after applying the Windows no-console fix (``python -m reeldistill._gdl …``)."""

from __future__ import annotations

import sys

from . import _winfix


def main() -> int:
    _winfix.apply()
    from gallery_dl import main as gallery_dl_main

    sys.argv[0] = "gallery-dl"
    return int(gallery_dl_main() or 0)


if __name__ == "__main__":
    sys.exit(main())
