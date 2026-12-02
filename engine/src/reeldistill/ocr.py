"""Optional OCR of selected frames: RapidOCR (pip-only, bundled models) or Tesseract (system binary)."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path

from .config import ExtractCfg

log = logging.getLogger("reeldistill")


class OCR:
    def __init__(self, cfg: ExtractCfg):
        self.cfg = cfg
        self.engine = self._pick(cfg.ocr_engine)
        self._rapid = None

    def _pick(self, wanted: str) -> str:
        wanted = (wanted or "auto").lower()
        if wanted == "none":
            return "none"
        if wanted in ("auto", "rapidocr"):
            try:
                import rapidocr_onnxruntime  # noqa: F401
                return "rapidocr"
            except Exception:
                if wanted == "rapidocr":
                    log.warning("rapidocr_onnxruntime isn't installed; OCR disabled (pip install rapidocr_onnxruntime).")
                    return "none"
        if wanted in ("auto", "tesseract"):
            if shutil.which(self.cfg.tesseract_cmd):
                return "tesseract"
            if wanted == "tesseract":
                log.warning("tesseract not found on PATH; OCR disabled.")
        return "none"

    @property
    def enabled(self) -> bool:
        return self.engine != "none"

    def read(self, image: Path) -> str:
        if self.engine == "rapidocr":
            return self._read_rapid(image)
        if self.engine == "tesseract":
            return self._read_tesseract(image)
        return ""

    def _read_rapid(self, image: Path) -> str:
        if self._rapid is None:
            from rapidocr_onnxruntime import RapidOCR

            self._rapid = RapidOCR()
        result, _ = self._rapid(str(image))
        if not result:
            return ""
        rows = []
        for box, text, score in result:
            try:
                if float(score) < 0.5:
                    continue
                y = min(pt[1] for pt in box)
                x = min(pt[0] for pt in box)
            except Exception:
                y = x = 0
            rows.append((y, x, str(text)))
        rows.sort()
        # Merge boxes on the same visual line.
        lines: list[list] = []
        for y, x, text in rows:
            if lines and abs(lines[-1][0] - y) < 12:
                lines[-1][1].append((x, text))
            else:
                lines.append([y, [(x, text)]])
        return "\n".join(" ".join(t for _, t in sorted(parts)) for _, parts in lines).strip()

    def _read_tesseract(self, image: Path) -> str:
        try:
            proc = subprocess.run([self.cfg.tesseract_cmd, str(image), "stdout", "--psm", "6"],
                                  capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.debug("tesseract failed on %s: %s", image.name, exc)
            return ""
        return proc.stdout.decode("utf-8", errors="replace").strip()


_WORD = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text or "")]


def is_strict_prefix_state(earlier: str, later: str) -> bool:
    """True when every word of `earlier` also appears in `later` (multiset) and `later` has more.

    That's a typing/reveal animation: the later frame supersedes the earlier one. If any word *changed*
    (e.g. ❌ var → ✅ const) this is False and both frames are kept.
    """
    a, b = words(earlier), words(later)
    if not a or len(b) <= len(a):
        return False
    pool: dict[str, int] = {}
    for w in b:
        pool[w] = pool.get(w, 0) + 1
    for w in a:
        if pool.get(w, 0) <= 0:
            return False
        pool[w] -= 1
    return True


def dedupe_lines(entries: list[tuple[float | None, str]], max_chars: int = 6000) -> list[tuple[float | None, str]]:
    """Keep each distinct OCR line once (first time seen), capped in total size."""
    seen: set[str] = set()
    out: list[tuple[float | None, str]] = []
    total = 0
    for t, text in entries:
        lines = []
        for line in (text or "").splitlines():
            key = re.sub(r"\s+", " ", line).strip().lower()
            if len(key) < 2 or key in seen:
                continue
            seen.add(key)
            lines.append(line.rstrip())
        if lines:
            block = "\n".join(lines)
            if total + len(block) > max_chars:
                break
            out.append((t, block))
            total += len(block)
    return out
