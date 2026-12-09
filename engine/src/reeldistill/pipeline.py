"""The per-reel loops of the extract and understand stages, shared by the CLI and the desktop app.

Each loop reports progress through `control.emit` and checks for a stop request between reels, so an interface
can show "reel 3 of 57" and stop a run cleanly. The CLI keeps printing the same log lines as before.
"""

from __future__ import annotations

import logging
import time

from . import control
from .config import Config
from .store import Workspace

log = logging.getLogger("reeldistill")


def extract_items(ws: Workspace, cfg: Config, items: list[dict], force: bool = False) -> dict:
    """Transcribe, pick frames and OCR each item. Returns {"total", "ok", "failed"}."""
    from .extract import Extractor

    total = len(items)
    control.emit("stage_start", stage="extract", total=total)
    ex = Extractor(ws, cfg)  # holds the speech model: create once
    failed = 0
    for n, it in enumerate(items, 1):
        control.check_stop()
        control.emit("item_start", stage="extract", index=n, total=total, item=it["id"])
        t0 = time.time()
        try:
            res = ex.run(it, force=force)
        except (KeyboardInterrupt, control.Stopped):
            raise
        except Exception as exc:
            failed += 1
            log.error("[%d/%d] %s: extraction failed: %s", n, total, it["id"], exc)
            control.emit("item_done", stage="extract", index=n, total=total, item=it["id"], status="failed",
                         detail=str(exc)[:300])
            continue
        segs = len(res["transcript"].get("segments", []))
        frames = len(res["visual"].get("frames", []))
        warnings = res.get("warnings") or []
        warn = f" ⚠ {'; '.join(warnings)[:120]}" if warnings else ""
        log.info("[%d/%d] %s: %d speech segments, %d frames (%.1fs)%s", n, total, it["id"], segs, frames,
                 time.time() - t0, warn)
        control.emit("item_done", stage="extract", index=n, total=total, item=it["id"], status="ok",
                     detail=f"{segs} speech segments, {frames} frames", warnings=warnings[:5],
                     seconds=round(time.time() - t0, 1))
    control.emit("stage_end", stage="extract", total=total, ok=total - failed, failed=failed)
    return {"total": total, "ok": total - failed, "failed": failed}


def understand_items(ws: Workspace, cfg: Config, items: list[dict], force: bool = False) -> dict:
    """One AI call per item. Raises ProviderError if the provider can't be set up and StopRun on quota/key errors."""
    from .providers import StopRun
    from .understand import Understander

    und = Understander(ws, cfg)  # may raise ProviderError (bad provider name, no model)
    total = len(items)
    model = f"{und.provider.name}/{und.provider.model}"
    log.info("Understanding %d reels with %s…", total, model)
    control.emit("stage_start", stage="understand", total=total, model=model)
    failed = 0
    try:
        for n, it in enumerate(items, 1):
            control.check_stop()
            control.emit("item_start", stage="understand", index=n, total=total, item=it["id"])
            try:
                card = und.run(it, force=force)
            except (KeyboardInterrupt, control.Stopped, StopRun):
                raise
            except Exception as exc:
                failed += 1
                log.error("[%d/%d] %s: %s", n, total, it["id"], exc)
                control.emit("item_done", stage="understand", index=n, total=total, item=it["id"], status="failed",
                             detail=str(exc)[:300])
                continue
            if card is None:
                failed += 1
                control.emit("item_done", stage="understand", index=n, total=total, item=it["id"], status="failed",
                             detail="not extracted yet")
                continue
            promo = " · promotional" if card["promo"]["is_promotional"] else ""
            promo += " · partial (the AI's answer went wrong part-way)" if card.get("partial") else ""
            log.info("[%d/%d] %s: %d claims%s — %s", n, total, it["id"], len(card["claims"]), promo,
                     (card.get("summary") or "")[:90])
            control.emit("item_done", stage="understand", index=n, total=total, item=it["id"], status="ok",
                         detail=f"{len(card['claims'])} claims{promo}", summary=(card.get("summary") or "")[:160],
                         calls=und.provider.calls, cache_hits=und.provider.cache_hits)
    finally:
        log.info("AI calls: %d, cache hits: %d", und.provider.calls, und.provider.cache_hits)
        control.emit("stage_end", stage="understand", total=total, ok=total - failed, failed=failed,
                     calls=und.provider.calls, cache_hits=und.provider.cache_hits)
    return {"total": total, "ok": total - failed, "failed": failed, "calls": und.provider.calls,
            "cache_hits": und.provider.cache_hits}
