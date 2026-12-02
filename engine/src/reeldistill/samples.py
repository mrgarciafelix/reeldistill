"""Seven synthetic "reels" (short MP4s with on-screen code, sidecar transcripts and captions, plus a carousel).

Used by the tests and by the desktop app's "Try it with sample reels" button, so the whole pipeline can be tried
without an Instagram account. The sidecar .srt files stand in for speech recognition, so no speech model is needed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 540, 960

_MONO = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "consola.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "cour.ttf"),
    "/System/Library/Fonts/Menlo.ttc",
    "/Library/Fonts/Courier New.ttf",
]
_SANS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arialbd.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "segoeuib.ttf"),
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


class SampleError(RuntimeError):
    pass


def _font(candidates: list[str], size: int):
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise SampleError("ffmpeg isn't available, so the sample videos can't be made.")
    return exe


def scene(path: Path, header: str = "", lines: list[str] | None = None, header_color=(255, 255, 255)) -> Path:
    im = Image.new("RGB", (W, H), (24, 24, 28))
    d = ImageDraw.Draw(im)
    if header:
        d.text((40, 120), header, font=_font(_SANS, 40), fill=header_color)
    y = 300
    for line in lines or []:
        d.text((40, y), line, font=_font(_MONO, 26), fill=(235, 235, 235))
        y += 44
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def video(out: Path, scenes: list[tuple[Path, float]], tone: int = 330) -> Path:
    work = out.parent / (out.stem + "_parts")
    work.mkdir(parents=True, exist_ok=True)
    concat = work / "concat.txt"
    total = sum(d for _, d in scenes)
    with concat.open("w", encoding="utf-8") as fh:
        for img, dur in scenes:
            fh.write(f"file '{img.resolve().as_posix()}'\nduration {dur}\n")
        fh.write(f"file '{scenes[-1][0].resolve().as_posix()}'\n")
    base = [_ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat),
            "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={total}", "-vf", "fps=15,format=yuv420p"]
    # libx264 when the ffmpeg build has it; the built-in mpeg4 encoder otherwise (LGPL builds).
    last = None
    for codec in (["-c:v", "libx264", "-preset", "veryfast"], ["-c:v", "mpeg4", "-q:v", "3"]):
        proc = subprocess.run(base + codec + ["-c:a", "aac", "-shortest", str(out)], capture_output=True)
        if proc.returncode == 0:
            break
        last = proc.stderr.decode(errors="replace")[-300:]
    else:
        raise SampleError(f"ffmpeg couldn't make the sample video {out.name}: {last}")
    shutil.rmtree(work)
    return out


def srt(path: Path, cues: list[tuple[float, float, str]]) -> None:
    def ts(t: float) -> str:
        ms = int(round(t * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    blocks = [f"{n}\n{ts(a)} --> {ts(b)}\n{text}\n" for n, (a, b, text) in enumerate(cues, 1)]
    path.write_text("\n".join(blocks), encoding="utf-8")


def meta(path: Path, **data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_local_collection(dest: Path) -> Path:
    """Seven items: duplicates, a repost, a myth, an outdated tip, a promo carousel and a music-only reel."""
    _ffmpeg()
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / "_scenes"
    red, green = (235, 80, 80), (90, 210, 120)

    # 1. React keys (typing animation, then a one-token BAD → GOOD change)
    s1 = scene(tmp / "rk0.png", "React lists: keys")
    s2 = scene(tmp / "rk1.png", "BAD", ["items.map((item, index) =>"], red)
    s3 = scene(tmp / "rk2.png", "BAD", ["items.map((item, index) =>", "  <Row key={index} />"], red)
    s4 = scene(tmp / "rk3.png", "BAD", ["items.map((item, index) =>", "  <Row key={index} />", ")"], red)
    s5 = scene(tmp / "rk4.png", "GOOD", ["items.map((item, index) =>", "  <Row key={item.id} />", ")"], green)
    video(dest / "react-keys.mp4", [(s1, 2), (s2, 1), (s3, 1), (s4, 2), (s5, 3)])
    srt(dest / "react-keys.srt", [(0, 3, "Stop using the array index as the key in React lists."),
                                  (3, 6, "When items get reordered, React mixes up their state."),
                                  (6, 9, "Always use a stable id from your data instead.")])
    meta(dest / "react-keys.json", author="devtips.anna", url="https://www.instagram.com/reel/RKEYS001/",
         posted_at="2025-05-02T10:00:00",
         caption="Stop using index as key! Comment KEYS to get my React cheat sheet #react #javascript #webdev")

    # 2. A repost of #1 by another account
    shutil.copy(dest / "react-keys.mp4", dest / "react-keys-repost.mp4")
    shutil.copy(dest / "react-keys.srt", dest / "react-keys-repost.srt")
    meta(dest / "react-keys-repost.json", author="code.memes.daily", url="https://www.instagram.com/reel/RKEYS002/",
         caption="Saw this tip and had to share #react #javascript")

    # 3. A myth
    e1 = scene(tmp / "eq0.png", "== vs ===")
    e2 = scene(tmp / "eq1.png", "Equality", ["1 == '1'   // true", "1 === '1'  // false"])
    video(dest / "js-equality.mp4", [(e1, 3), (e2, 4)], tone=440)
    srt(dest / "js-equality.srt", [(0, 4, "In JavaScript, == and === behave the same, they both compare values."),
                                   (4, 7, "But always use === to be safe.")])
    meta(dest / "js-equality.json", author="js.mentor", url="https://www.instagram.com/reel/JSEQ0001/",
         caption="Quick JS tip #javascript")

    # 4. Git force push (same creator as #1)
    g1 = scene(tmp / "gf0.png", "Force push safely", ["git push --force-with-lease"])
    video(dest / "git-force.mp4", [(g1, 6)], tone=260)
    srt(dest / "git-force.srt", [(0, 2, "Never run git push --force on a shared branch."),
                                 (2, 4, "Use git push --force-with-lease instead."),
                                 (4, 6, "It refuses to overwrite commits you haven't fetched.")])
    meta(dest / "git-force.json", author="devtips.anna", url="https://www.instagram.com/reel/GITF0001/",
         caption="Save your teammates #git #github")

    # 5. Promotional carousel (folder = one item with several slides)
    car = dest / "git-commits"
    scene(car / "1.png", "Commits", ["Write commit messages in the", "imperative mood"])
    scene(car / "2.png", "Commits", ["Keep commits small and focused"])
    scene(car / "3.png", "Security", ["Never commit secrets or .env files"])
    meta(car / "caption.json", author="gitguru", url="https://www.instagram.com/p/GITCOMMITS1/",
         caption="Grab my free Git cheat sheet PDF, link in bio! #git")

    # 6. Outdated advice + a duplicate of a point from another reel
    v1 = scene(tmp / "var0.png", "Variables", ["var x = 1", "const y = 2"])
    video(dest / "js-var.mp4", [(v1, 6)], tone=520)
    srt(dest / "js-var.srt", [(0, 3, "Use var to declare your variables, it works in every browser."),
                              (3, 6, "Don't use git push --force on shared branches, use force with lease.")])
    meta(dest / "js-var.json", author="oldschool.dev", url="https://www.instagram.com/reel/JSVAR001/",
         caption="Old but gold #javascript")

    # 7. Music-only reel: all knowledge is on screen
    c1 = scene(tmp / "ct0.png", "Debugging tip", ["Use console.table() to print", "arrays of objects"])
    c2 = scene(tmp / "ct1.png", "Example", ["console.table(users)"])
    video(dest / "console-table.mp4", [(c1, 3), (c2, 3)], tone=600)
    meta(dest / "console-table.json", author="debug.daily", url="https://www.instagram.com/reel/CTAB0001/",
         caption="#javascript #debugging")

    shutil.rmtree(tmp)
    return dest
