"""Speech-to-text: faster-whisper (local) or sidecar subtitle files (.srt/.vtt/.txt)."""

from __future__ import annotations

import logging
import re
import sys
import wave
from pathlib import Path

from .config import ExtractCfg

log = logging.getLogger("reeldistill")

# Phrases Whisper tends to hallucinate over music or silence.
_HALLUCINATIONS = re.compile(
    r"^(thanks? (you )?for watching|thank you\.?|subtitles? by|subscribe|♪+|\[music\]|\(music\)|"
    r"gracias por ver|suscr[ií]bete|música)[.! ]*$",
    re.I,
)


def _ts(value: str) -> float:
    value = value.strip().replace(",", ".")
    parts = value.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return 0.0
    while len(nums) < 3:
        nums.insert(0, 0.0)
    h, m, s = nums[-3:]
    return h * 3600 + m * 60 + s


_CUE = re.compile(r"(\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3}\s*-->\s*(\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3}")


def parse_subtitles(text: str) -> list[dict]:
    """Parse SRT or WebVTT into [{start, end, text}]. Plain text becomes one segment."""
    segments: list[dict] = []
    if not _CUE.search(text):
        plain = " ".join(line.strip() for line in text.splitlines() if line.strip())
        return [{"start": 0.0, "end": 0.0, "text": plain}] if plain else []
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip()]
        cue_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if cue_idx is None:
            continue
        start_s, _, rest = lines[cue_idx].partition("-->")
        end_s = rest.strip().split(" ")[0]
        body = " ".join(re.sub(r"<[^>]+>", "", ln).strip() for ln in lines[cue_idx + 1 :])
        if body:
            segments.append({"start": round(_ts(start_s), 2), "end": round(_ts(end_s), 2), "text": body})
    # WebVTT auto-captions often repeat the previous line; collapse consecutive duplicates.
    collapsed: list[dict] = []
    for seg in segments:
        if collapsed and seg["text"] == collapsed[-1]["text"]:
            collapsed[-1]["end"] = seg["end"]
        else:
            collapsed.append(seg)
    return collapsed


def read_sidecar(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    return {"engine": "sidecar", "model": path.suffix.lstrip("."), "language": "", "segments": parse_subtitles(text)}


def faster_whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


class ASRUnavailable(RuntimeError):
    """The speech model couldn't be loaded (not installed, no network for the first download, broken GPU libs)."""


class Transcriber:
    """Lazy faster-whisper wrapper; the model is loaded once and reused for every reel."""

    def __init__(self, cfg: ExtractCfg):
        self.cfg = cfg
        self._model = None
        self._device = cfg.asr_device
        self.gpu_error = ""  # why the graphics card wasn't used, when it was tried and failed

    def source(self) -> str:
        """A local model folder when one was downloaded into asr_models_dir, else the model name (Hugging Face)."""
        if self.cfg.asr_models_dir:
            local = Path(self.cfg.asr_models_dir).expanduser() / self.cfg.asr_model
            if (local / "model.bin").exists():
                return str(local)
        return self.cfg.asr_model

    def _load(self, device: str, compute_type: str):
        from faster_whisper import WhisperModel

        src = self.source()
        log.info("Loading faster-whisper model %r on %s%s…", self.cfg.asr_model, device,
                 "" if src != self.cfg.asr_model else " (first run downloads it)")
        src, files = _windows_safe_model(src)
        if files:
            return WhisperModel(self.cfg.asr_model, device=device, compute_type=compute_type, files=files)
        return WhisperModel(src, device=device, compute_type=compute_type)

    def _ensure(self):
        if self._model is not None:
            return
        if self._device != "cpu" and self.cfg.asr_cuda_dir:
            from . import gpu

            gpu.activate(Path(self.cfg.asr_cuda_dir).expanduser())  # NVIDIA's cuBLAS, when the app downloaded it
        if self._device == "auto":
            ready, why = gpu_ready()
            if not ready:
                if why:
                    log.info("Speech runs on the processor: %s.", why)
                self._device = "cpu"
        try:
            self._model = self._load(self._device, "int8" if self._device == "cpu" else self.cfg.asr_compute_type)
            return
        except Exception as exc:  # an old driver, a card CUDA 12 doesn't support, no network for the download, etc.
            if self._device == "cpu":
                raise ASRUnavailable(str(exc)) from exc
            self.gpu_error = str(exc)[:300]
            log.info("Speech couldn't start on the graphics card (%s), so it runs on the processor.", self.gpu_error)
        self._device = "cpu"
        try:
            self._model = self._load("cpu", "int8")
        except Exception as exc:
            raise ASRUnavailable(str(exc)) from exc

    def transcribe(self, wav: Path) -> dict:
        self._ensure()
        kwargs = {"vad_filter": True, "beam_size": 5}
        if self.cfg.asr_language:
            kwargs["language"] = self.cfg.asr_language
        audio = read_wav(wav)
        try:
            segments, info = self._model.transcribe(audio, **kwargs)
            segments = list(segments)
        except RuntimeError as exc:
            if self._device != "cpu" and re.search(r"cuda|cudnn|cublas", str(exc), re.I):
                log.warning("GPU transcription failed (%s); retrying on CPU.", exc)
                self.gpu_error = str(exc)[:300]
                self._device, self._model = "cpu", None
                self._model = self._load("cpu", "int8")
                segments, info = self._model.transcribe(audio, **kwargs)
                segments = list(segments)
            else:
                raise
        out = []
        for s in segments:
            text = (s.text or "").strip()
            if not text:
                continue
            no_speech = getattr(s, "no_speech_prob", 0.0) or 0.0
            logprob = getattr(s, "avg_logprob", 0.0) or 0.0
            if no_speech > 0.6 and logprob < -1.0:
                continue  # likely music/noise
            if _HALLUCINATIONS.match(text) and no_speech > 0.3:
                continue
            out.append({"start": round(float(s.start), 2), "end": round(float(s.end), 2), "text": text})
        return {
            "engine": "faster-whisper",
            "model": self.cfg.asr_model,
            "language": getattr(info, "language", "") or "",
            "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
            "segments": out,
        }


# What CTranslate2's Windows build loads to run Whisper on an NVIDIA graphics card, besides the driver: cuBLAS 12 (it
# doesn't use cuDNN). NVIDIA's driver doesn't include it; the app downloads it on request (see gpu.py).
CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll")


def gpu_ready() -> tuple[bool, str]:
    """Can speech run on the graphics card? (False, why) when not; why is "" when there's no NVIDIA card at all.
    Checking first avoids a failed attempt (and a warning) on every run of a PC with a card but no CUDA libraries."""
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() < 1:
            return False, ""
    except Exception:
        return False, ""
    if sys.platform != "win32":
        return True, ""  # elsewhere: try it, and fall back to the processor if it fails
    import ctypes

    missing = []
    for dll in CUDA_DLLS:
        try:
            ctypes.WinDLL(dll, winmode=0)  # the usual search order, PATH included, like CTranslate2's own loading
        except OSError:
            missing.append(dll)
    if missing:
        return False, NEEDS_CUBLAS
    return True, ""


NEEDS_CUBLAS = "the graphics card needs NVIDIA's cuBLAS library, which the driver doesn't include"


def _windows_safe_model(src: str) -> tuple[str, dict | None]:
    """CTranslate2 can't open model files under a path with non-ASCII characters on Windows (a user folder like
    C:\\Users\\José). Use the folder's short 8.3 name when it's plain ASCII, else hand the files over in memory."""
    if sys.platform != "win32" or src.isascii() or not Path(src).is_dir():
        return src, None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(src, buf, len(buf)) and buf.value.isascii():  # type: ignore[attr-defined]
            return buf.value, None
    except Exception:
        pass
    log.info("Loading the speech model through memory (its folder's name has non-ASCII characters).")
    return src, {p.name: p.read_bytes() for p in Path(src).iterdir()
                 if p.is_file() and not p.name.endswith(".part")}


def read_wav(path: Path):
    """The 16 kHz mono 16-bit WAV that media.extract_audio writes, as float32 samples in [-1, 1]: the form
    faster-whisper takes directly. Handing it the samples keeps its own decoder out of the way, which calls PyAV
    with an argument newer PyAV no longer accepts ("open() got an unexpected keyword argument 'metadata_errors'")."""
    import numpy as np

    with wave.open(str(path), "rb") as w:
        channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        data = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"expected 16-bit audio in {Path(path).name}, got {8 * width}-bit")
    if rate != 16000:
        raise ValueError(f"expected 16 kHz audio in {Path(path).name}, got {rate} Hz")
    audio = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio
