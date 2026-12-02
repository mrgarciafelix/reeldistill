"""ffmpeg/ffprobe helpers and frame selection (near-duplicate removal)."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

log = logging.getLogger("reeldistill")


class MediaError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: float = 600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise MediaError(f"{cmd[0]} not found. Install ffmpeg and make sure it's on PATH "
                         "(Windows: winget install Gyan.FFmpeg), or set [extract] ffmpeg/ffprobe.") from exc


def probe(path: Path, ffprobe: str = "ffprobe") -> dict:
    proc = _run([ffprobe, "-v", "error", "-show_entries",
                 "format=duration:stream=codec_type,width,height,duration", "-of", "json", str(path)], 120)
    if proc.returncode != 0:
        raise MediaError(f"ffprobe failed on {path.name}: {proc.stderr.decode(errors='replace')[-300:]}")
    data = json.loads(proc.stdout.decode("utf-8", errors="replace") or "{}")
    streams = data.get("streams", [])
    duration = 0.0
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        pass
    if not duration:
        for s in streams:
            try:
                duration = max(duration, float(s.get("duration") or 0))
            except (TypeError, ValueError):
                pass
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    return {
        "duration": duration,
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "has_video": video is not None,
        "width": (video or {}).get("width"),
        "height": (video or {}).get("height"),
    }


def extract_audio(video: Path, wav: Path, ffmpeg: str = "ffmpeg") -> bool:
    wav.parent.mkdir(parents=True, exist_ok=True)
    proc = _run([ffmpeg, "-y", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
                 "-f", "wav", str(wav)], 900)
    if proc.returncode != 0 or not wav.exists() or wav.stat().st_size < 1000:
        log.debug("No audio extracted from %s: %s", video.name, proc.stderr.decode(errors="replace")[-200:])
        return False
    return True


@dataclass
class Frame:
    path: Path
    t: float | None        # seconds into the video (None for carousel images)
    media: int              # 1-based index of the media file within the item
    slide: int | None = None


def _gray(path: Path, long_side: int = 768) -> np.ndarray:
    """Grayscale uint8 copy with the long side scaled to `long_side` (aspect kept so thin text survives)."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("L")
        w, h = im.size
        scale = long_side / max(w, h)
        if scale < 1:
            im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.BILINEAR)
        return np.asarray(im, dtype=np.uint8)


def changed_pixels(a: np.ndarray, b: np.ndarray, pixel_delta: float) -> int:
    """Number of pixels whose gray level moved more than `pixel_delta` (0-1). A couple of edited characters count."""
    if a.shape != b.shape:
        return 1 << 30
    return int(np.count_nonzero(np.abs(a.astype(np.int16) - b.astype(np.int16)) > int(pixel_delta * 255)))


def select_distinct(paths: list[Path], pixel_delta: float = 0.15, min_pixels: int = 60) -> list[int]:
    """Indices of frames to keep: the *last* frame of each run of near-identical frames.

    A run is anchored at its first frame (not the previous one), so slow pans/zooms eventually start a new run.
    Keeping the last frame matters for typing animations: it has the complete code. Changes are counted in
    absolute pixels on a 768 px copy, so one or two edited characters in a code block make a frame distinct.
    Only the anchor and the kept frames are held in memory.
    """
    if not paths:
        return []
    keep: list[int] = []
    kept_grays: dict[int, np.ndarray] = {}
    anchor = _gray(paths[0])
    prev = anchor
    for i in range(1, len(paths)):
        cur = _gray(paths[i])
        if changed_pixels(anchor, cur, pixel_delta) >= min_pixels:
            keep.append(i - 1)  # close the previous run with its last frame
            kept_grays[i - 1] = prev
            anchor = cur
        prev = cur
    keep.append(len(paths) - 1)
    kept_grays[len(paths) - 1] = prev
    # Drop exact repeats of an earlier kept frame (e.g. a slide shown twice).
    final: list[int] = []
    for idx in keep:
        if any(changed_pixels(kept_grays[j], kept_grays[idx], pixel_delta) < max(1, min_pixels // 4) for j in final):
            continue
        final.append(idx)
    return final


def evenly(indices: list[int], k: int) -> list[int]:
    if k <= 0 or len(indices) <= k:
        return list(indices)
    picks = np.linspace(0, len(indices) - 1, k)
    out = sorted({indices[int(round(x))] for x in picks})
    return out


def _save_resized(src: Path, dst: Path, max_side: int) -> None:
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side), Image.LANCZOS)
        dst.parent.mkdir(parents=True, exist_ok=True)
        im.save(dst, "JPEG", quality=85, optimize=True)


def video_frames(video: Path, out_dir: Path, *, media_index: int, duration: float, interval: float,
                 max_frames: int, max_side: int, pixel_delta: float, min_pixels: int,
                 ffmpeg: str = "ffmpeg") -> list[Frame]:
    """Sample candidate frames with ffmpeg, drop near-duplicates, keep ≤ max_frames evenly spread."""
    interval = max(float(interval), (duration / 240.0) if duration else 0.0, 0.2)
    tmp = Path(tempfile.mkdtemp(prefix="rd-frames-"))
    try:
        proc = _run([ffmpeg, "-y", "-v", "error", "-i", str(video), "-vf", f"fps=1/{interval:.3f}",
                     "-q:v", "3", str(tmp / "c_%05d.jpg")], 900)
        cands = sorted(tmp.glob("c_*.jpg"))
        if proc.returncode != 0 and not cands:
            raise MediaError(f"ffmpeg couldn't read frames from {video.name}: "
                             f"{proc.stderr.decode(errors='replace')[-300:]}")
        if not cands:
            return []
        keep = select_distinct(cands, pixel_delta, min_pixels)
        keep = evenly(keep, max_frames)
        frames: list[Frame] = []
        for idx in keep:
            t = round(idx * interval, 2)
            dst = out_dir / f"m{media_index:02d}_{int(t * 10):06d}.jpg"
            _save_resized(cands[idx], dst, max_side)
            frames.append(Frame(path=dst, t=t, media=media_index))
        return frames
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def image_frame(image: Path, out_dir: Path, *, media_index: int, max_side: int) -> Frame:
    dst = out_dir / f"m{media_index:02d}_slide.jpg"
    _save_resized(image, dst, max_side)
    return Frame(path=dst, t=None, media=media_index, slide=media_index)


def fmt_time(t: float | None) -> str:
    if t is None:
        return ""
    t = max(0.0, float(t))
    m, s = divmod(int(round(t)), 60)
    return f"{m}:{s:02d}"
