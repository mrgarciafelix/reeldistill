"""Stage 2 — extract: audio → transcript, video → distinct frames (+ OCR), caption → cues. Local and free."""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
from pathlib import Path

from . import asr as asr_mod
from . import models
from .config import Config
from .media import MediaError, extract_audio, image_frame, probe, video_frames
from .ocr import OCR, is_strict_prefix_state
from .store import Workspace, fingerprint

log = logging.getLogger("reeldistill")

EXTRACT_VERSION = 1

URL_RE = re.compile(r"https?://[^\s)>\]]+", re.I)
MENTION_RE = re.compile(r"(?<![\w.])@([A-Za-z0-9_.]{2,30})")
HASHTAG_RE = re.compile(r"#(\w+)", re.UNICODE)

# Promotional cues in captions (English + Spanish). Labels are what the report shows.
PROMO_CUES: list[tuple[str, re.Pattern]] = [
    ("link in bio", re.compile(r"link (in|en) (my |mi )?(bio|perfil)|enlace en (mi )?bio", re.I)),
    # "Comment GUIDE", "Comenta CURSO": the keyword must be in capitals, so "comment your thoughts" doesn't count.
    ("comment-to-get funnel", re.compile(r"\b(?i:comment|comenta|escribe)\b[^.\n]{0,25}?[\"'“”‘’«»]?\b[A-Z]{3,}\b")),
    ("DM funnel", re.compile(r"\b(dm me|send me a dm|m[aá]ndame (un )?(dm|mensaje)|escr[ií]beme)\b", re.I)),
    ("discount code", re.compile(r"\b(use (my )?code|promo code|discount|coupon|descuento|cup[oó]n|c[oó]digo)\b", re.I)),
    ("sponsored", re.compile(r"#(ad|ads|sponsored|partner|publicidad|patrocinado)\b|paid partnership|colaboraci[oó]n pagada|sponsored by|patrocinado por", re.I)),
    ("affiliate", re.compile(r"\b(affiliate|afiliado|referral link)\b", re.I)),
    ("sells course/product", re.compile(r"\b(my|mi|our|nuestro)\s+(course|curso|bootcamp|mentor[ií]a|mentorship|ebook|e-book|book|libro|template|plantilla|app|saas|tool|herramienta|product|producto|newsletter)\b|\b(enroll|inscr[ií]bete|join (my|the) (course|cohort|waitlist)|waitlist|lista de espera)\b", re.I)),
    ("lead magnet", re.compile(r"\bfree (pdf|guide|cheat ?sheet|roadmap|template|ebook)\b|\b(gu[ií]a|pdf|roadmap|plantilla) gratis\b", re.I)),
]


def analyze_caption(text: str) -> dict:
    text = text or ""
    cues = [label for label, rx in PROMO_CUES if rx.search(text)]
    return {
        "text": text,
        "hashtags": sorted({h.lower() for h in HASHTAG_RE.findall(text)}),
        "mentions": sorted(set(MENTION_RE.findall(text))),
        "links": sorted(set(URL_RE.findall(text))),
        "promo_cues": cues,
    }


def _media_signature(ws: Workspace, item: dict) -> list:
    sig = []
    for m in item.get("media", []):
        p = ws.abs(m["path"])
        try:
            st = p.stat()
            sig.append((m["path"], st.st_size, int(st.st_mtime)))
        except FileNotFoundError:
            sig.append((m["path"], None, None))
    return sig


class Extractor:
    def __init__(self, ws: Workspace, cfg: Config):
        self.ws, self.cfg = ws, cfg
        self.e = cfg.extract
        self._transcriber: asr_mod.Transcriber | None = None
        self._ocr: OCR | None = None
        self._asr_warned = False
        self._asr_broken: str | None = None

    # -- engines ------------------------------------------------------------
    @property
    def ocr(self) -> OCR:
        if self._ocr is None:
            self._ocr = OCR(self.e)
            log.info("OCR engine: %s", self._ocr.engine)
        return self._ocr

    def _asr_mode(self, has_sidecar: bool) -> str:
        mode = (self.e.asr_engine or "auto").lower()
        if mode == "auto":
            if has_sidecar:
                return "sidecar"
            if asr_mod.faster_whisper_available():
                if self.e.asr_models_dir and not models.is_downloaded(Path(self.e.asr_models_dir), self.e.asr_model):
                    # The app manages the model: until it's downloaded, skip audio quietly. The transcript is
                    # fingerprinted with the mode, so reels are transcribed on the first run after the download.
                    if not self._asr_warned:
                        log.info("The speech model isn't downloaded yet, so what's said out loud is skipped in this "
                                 "run. Reels are transcribed automatically on the next run after it's downloaded.")
                        self._asr_warned = True
                    return "none"
                return "faster-whisper"
            if not self._asr_warned:
                log.warning("faster-whisper isn't installed, so audio won't be transcribed "
                            "(pip install \"reeldistill[asr]\"). Frames and captions are still analysed.")
                self._asr_warned = True
            return "none"
        if mode == "faster-whisper" and not asr_mod.faster_whisper_available():
            if not self._asr_warned:
                log.warning("asr_engine = faster-whisper but it isn't installed (pip install faster-whisper).")
                self._asr_warned = True
            return "none"
        if mode == "sidecar" and not has_sidecar:
            return "none"
        return mode

    @property
    def transcriber(self) -> asr_mod.Transcriber:
        if self._transcriber is None:
            self._transcriber = asr_mod.Transcriber(self.e)
        return self._transcriber

    # -- per item -----------------------------------------------------------
    def run(self, item: dict, force: bool = False) -> dict:
        ws, e = self.ws, self.e
        item_id = item["id"]
        ex = {} if force else (ws.load(item_id, "extraction.json", {}) or {})
        if ex.get("_version") != EXTRACT_VERSION:
            ex = {}
        warnings: list[str] = []
        msig = _media_signature(ws, item)

        # media info
        infos = []
        for m in item.get("media", []):
            path = ws.abs(m["path"])
            info = {"num": m["num"], "kind": m["kind"], "path": m["path"]}
            if not path.exists():
                warnings.append(f"missing media file {m['path']}")
                info["missing"] = True
            elif m["kind"] == "video":
                try:
                    info.update(probe(path, e.ffprobe))
                except MediaError as exc:
                    warnings.append(str(exc))
            infos.append(info)
        duration = round(sum(i.get("duration") or 0 for i in infos), 2)

        # transcript
        sidecar = item.get("transcript_sidecar") or ""
        mode = self._asr_mode(bool(sidecar))
        t_fp = fingerprint("transcript", msig, mode, e.asr_model if mode == "faster-whisper" else "",
                           e.asr_language, sidecar)
        transcript = ex.get("transcript") or {}
        if transcript.get("_fp") != t_fp:
            transcript = self._transcribe(item, infos, mode, sidecar, warnings)
            # A failed transcription is not cached as done: the next run retries it.
            transcript["_fp"] = None if transcript.pop("failed", False) else t_fp

        # frames (+ OCR, which also prunes typing-animation intermediates)
        ocr = self.ocr
        f_fp = fingerprint("visual", msig, e.frame_interval, e.max_frames, e.frame_max_side,
                           e.dedupe_pixel_delta, e.dedupe_min_pixels, ocr.engine)
        visual = ex.get("visual") or {}
        frames_ok = visual.get("_fp") == f_fp and all(ws.abs(f["path"]).exists() for f in visual.get("frames", []))
        if not frames_ok:
            visual = self._visual(item, infos, warnings)
            visual["_fp"] = None if visual.pop("failed", False) else f_fp

        result = {
            "_version": EXTRACT_VERSION,
            "media_info": infos,
            "duration": duration,
            "transcript": transcript,
            "visual": visual,
            "caption": analyze_caption(item.get("caption", "")),
            "warnings": warnings,
        }
        ws.save(item_id, "extraction.json", result)
        return result

    def _transcribe(self, item: dict, infos: list[dict], mode: str, sidecar: str, warnings: list[str]) -> dict:
        if mode == "none":
            return {"engine": "none", "model": "", "language": "", "segments": []}
        if mode == "sidecar":
            try:
                return asr_mod.read_sidecar(self.ws.abs(sidecar))
            except OSError as exc:
                warnings.append(f"couldn't read transcript sidecar: {exc}")
                return {"engine": "none", "model": "", "language": "", "segments": [], "failed": True}
        if self._asr_broken:
            warnings.append("audio skipped: speech model unavailable")
            return {"engine": "none", "model": "", "language": "", "segments": [], "failed": True}
        segments: list[dict] = []
        language = ""
        failed = False
        tmp = Path(tempfile.mkdtemp(prefix="rd-audio-"))
        try:
            for info in infos:
                if info.get("kind") != "video" or info.get("missing") or not info.get("has_audio", True):
                    continue
                wav = tmp / f"m{info['num']:02d}.wav"
                if not extract_audio(self.ws.abs(info["path"]), wav, self.e.ffmpeg):
                    continue
                try:
                    res = self.transcriber.transcribe(wav)
                except asr_mod.ASRUnavailable as exc:
                    self._asr_broken = str(exc)
                    log.warning("Couldn't load the faster-whisper model (%s). It's downloaded from Hugging Face on "
                                "first use: check your internet connection, or set [extract] asr_engine = \"none\". "
                                "Audio is skipped in this run and retried next time.", str(exc)[:200])
                    warnings.append("audio skipped: speech model unavailable")
                    failed = True
                    break
                except Exception as exc:  # keep going: frames + caption still carry information
                    warnings.append(f"transcription failed for media {info['num']}: {exc}")
                    failed = True
                    continue
                language = language or res.get("language", "")
                for seg in res["segments"]:
                    seg["media"] = info["num"]
                    segments.append(seg)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return {"engine": "faster-whisper", "model": self.e.asr_model, "language": language, "segments": segments,
                "failed": failed}

    def _visual(self, item: dict, infos: list[dict], warnings: list[str]) -> dict:
        e = self.e
        out_dir = self.ws.item_dir(item["id"]) / "frames"
        shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        videos = [i for i in infos if i.get("kind") == "video" and not i.get("missing")]
        per_video = max(4, e.max_frames // max(1, len(videos))) if videos else e.max_frames
        frames = []
        failed = False
        for info in infos:
            if info.get("missing"):
                failed = True
                continue
            path = self.ws.abs(info["path"])
            try:
                if info["kind"] == "video":
                    got = video_frames(path, out_dir, media_index=info["num"], duration=info.get("duration") or 0,
                                       interval=e.frame_interval, max_frames=per_video, max_side=e.frame_max_side,
                                       pixel_delta=e.dedupe_pixel_delta, min_pixels=e.dedupe_min_pixels,
                                       ffmpeg=e.ffmpeg)
                else:
                    got = [image_frame(path, out_dir, media_index=info["num"], max_side=e.frame_max_side)]
            except (MediaError, OSError) as exc:
                warnings.append(str(exc))
                failed = True
                continue
            frames.extend(got)

        records = [{"path": self.ws.rel(f.path), "t": f.t, "media": f.media, "slide": f.slide, "ocr": ""}
                   for f in frames]
        if self.ocr.enabled:
            for rec in records:
                try:
                    rec["ocr"] = self.ocr.read(self.ws.abs(rec["path"]))
                except Exception as exc:
                    warnings.append(f"OCR failed on {rec['path']}: {exc}")
            # Typing/reveal animations: drop a frame whose words are all contained in the next frame of the same video.
            pruned = []
            for i, rec in enumerate(records):
                nxt = records[i + 1] if i + 1 < len(records) else None
                if (rec["t"] is not None and nxt is not None and nxt["media"] == rec["media"]
                        and is_strict_prefix_state(rec["ocr"], nxt["ocr"])):
                    try:
                        self.ws.abs(rec["path"]).unlink()
                    except OSError:
                        pass
                    continue
                pruned.append(rec)
            records = pruned
        return {"ocr_engine": self.ocr.engine, "frames": records, "failed": failed}
