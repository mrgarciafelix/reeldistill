"""Check everything a run needs before starting one: the built-in tools, disk space, the graphics card, Instagram,
speech recognition and the AI, each with a test that really uses it.

`reeldistill --events preflight` emits `preflight_start` (the list of checks), then one `check` event when each check
starts (status "running") and one when it ends, then `preflight_done`. A check is a dict:

    {"id", "label", "status": running | ok | warning | error | info | skipped, "detail", "fix", "action", "seconds"}

`action` names the button the app shows next to a problem (the same names as server/hints.py).
"""

from __future__ import annotations

import io
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Callable

from . import control
from .config import Config
from .store import Workspace

log = logging.getLogger("reeldistill")

GB = 1024 ** 3
SPEECH_LABELS = {"tiny": "Tiny", "base": "Fast", "small": "Standard", "medium": "Medium", "large-v3": "Large",
                 "turbo": "Most accurate", "large-v3-turbo": "Most accurate"}
ACCURATE_SPEECH = {"turbo", "large-v3-turbo", "large-v3", "medium"}
TYPICAL_REEL_CHARS = 5000   # transcript, on-screen text and caption of a typical reel, besides the instructions
TYPICAL_ANSWER_TOKENS = 2000


def result(cid: str, label: str, status: str, detail: str = "", fix: str = "", action: str = "none",
           **extra: Any) -> dict:
    return {"id": cid, "label": label, "status": status, "detail": detail, "fix": fix, "action": action, **extra}


def _no_window() -> dict:
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def _secs(t0: float) -> float:
    return round(time.monotonic() - t0, 1)


# ---------------------------------------------------------------------------
# the checks
# ---------------------------------------------------------------------------

def check_tools(cfg: Config) -> dict:
    from .checks import tool_checks

    tools = tool_checks(cfg)
    broken = [t for t in tools if t["ok"] is False]
    if broken:
        return result("tools", "Built-in tools", "error",
                      "; ".join(f"{t['label']}: {t['detail']}" for t in broken),
                      "Something that comes with the app is missing. Reinstalling the app fixes this.")
    return result("tools", "Built-in tools", "ok", f"All {len(tools)} work ({', '.join(t['id'] for t in tools)}).")


def check_disk(ws: Workspace) -> dict:
    try:
        ws.state_dir.mkdir(parents=True, exist_ok=True)
        probe = ws.state_dir / ".preflight-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return result("disk", "Disk space", "error", f"The app can't write to the collection's folder ({exc}).",
                      "Move the collection to a folder you can write to.")
    free = shutil.disk_usage(ws.root).free
    detail = f"{free / GB:.0f} GB free on the drive that holds this collection."
    if free < 1 * GB:
        return result("disk", "Disk space", "error", detail,
                      "Free up space first: reels take about 20 MB each while they're read.")
    if free < 5 * GB:
        return result("disk", "Disk space", "warning", detail,
                      "Enough for a few hundred reels. Free up space before a large collection.")
    return result("disk", "Disk space", "ok", detail)


def nvidia_cards() -> list[dict]:
    """NVIDIA graphics cards from nvidia-smi (installed with NVIDIA's driver): name, memory in GB, driver."""
    exe = shutil.which("nvidia-smi")
    if not exe and sys.platform == "win32":
        for cand in (r"C:\Windows\System32\nvidia-smi.exe", r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
            if Path(cand).exists():
                exe = cand
                break
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,memory.used,driver_version",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=20,
                             **_no_window())
    except Exception:
        return []
    cards = []
    for line in (out.stdout or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        def gb(text: str) -> float:  # MiB, or "[N/A]" on some laptops
            try:
                return round(float(text) / 1024, 1)
            except ValueError:
                return 0.0

        cards.append({"name": parts[0], "memory_gb": gb(parts[1]), "used_gb": gb(parts[2]), "driver": parts[3]})
    return cards


def check_gpu() -> dict:
    cards = nvidia_cards()
    if not cards:
        return result("gpu", "Graphics card", "info",
                      "No NVIDIA graphics card found. Speech recognition and an AI on this computer (Ollama) run on "
                      "the processor, which is slower; Gemini runs in the cloud and isn't affected.", cards=[])
    c = max(cards, key=lambda c: c["memory_gb"])
    memory = (f" with {c['memory_gb']:g} GB of memory ({c['used_gb']:g} GB in use right now)" if c["memory_gb"]
              else "")
    detail = f"{c['name']}{memory}, driver {c['driver']}."
    return result("gpu", "Graphics card", "ok", detail, cards=cards)


def check_instagram(cfg: Config, url: str) -> dict:
    from .checks import cookie_check
    from .server.hints import hint_for

    label = "Instagram"
    if not url:
        return result("instagram", label, "skipped", "Not needed: this collection doesn't download from Instagram.")
    cookies = cookie_check(cfg)
    if cookies["ok"] is False:
        return result("instagram", label, "error", cookies["detail"],
                      cookies["fix"] or "Log in to Instagram in the app.", "connect_instagram")
    cmd = [sys.executable, "-m", "reeldistill._gdl", "--simulate", "--range", "1",
           "-o", "extractor.instagram.max-posts=1"]
    if cfg.fetch.user_agent:
        cmd += ["--user-agent", cfg.fetch.user_agent]
    if cfg.fetch.cookies_file:
        cmd += ["--cookies", cfg.fetch.cookies_file]
    elif cfg.fetch.browser:
        cmd += ["--cookies-from-browser", cfg.fetch.browser]
    cmd.append(url)
    t0 = time.monotonic()
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=180, stdin=subprocess.DEVNULL, **_no_window())
    except subprocess.TimeoutExpired:
        return result("instagram", label, "error", "Instagram didn't answer within 3 minutes.",
                      "Check your internet connection, then check again.", seconds=_secs(t0))
    text = (out.stdout or b"").decode("utf-8", "replace") + "\n" + (out.stderr or b"").decode("utf-8", "replace")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    posts = [ln for ln in lines if not ln.startswith("[")]
    if out.returncode == 0 and posts:
        return result("instagram", label, "ok",
                      f"Logged in, and the collection's newest post is visible ({_secs(t0):g} s).", seconds=_secs(t0))
    for ln in lines:
        if "[error]" in ln or "[warning]" in ln:
            hint = hint_for(ln)
            if hint:
                return result("instagram", label, "error", f"{hint['title']}. {hint['message']}", "",
                              hint["action"] if hint["action"] != "none" else "connect_instagram",
                              seconds=_secs(t0), text=ln[:400])
    last = next((ln for ln in reversed(lines) if "[error]" in ln), lines[-1] if lines else "")
    return result("instagram", label, "error", "Instagram didn't return any post from this collection.",
                  "Log in again with the account that owns the collection, and check the link.", "connect_instagram",
                  seconds=_secs(t0), text=last[:400])


def _sample_audio(ws: Workspace, ffmpeg: str, dest: Path) -> float:
    """Up to 30 s of a downloaded reel's audio as a 16 kHz WAV (seconds), or 3 s of silence when there's none."""
    for item in ws.items():
        for m in item.get("media", []):
            if m.get("kind") != "video":
                continue
            video = ws.abs(m["path"])
            if not video.exists():
                continue
            try:
                proc = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(video), "-t", "30", "-vn", "-ac", "1",
                                       "-ar", "16000", "-f", "wav", str(dest)], capture_output=True, timeout=120,
                                      **_no_window())
            except Exception:
                continue
            if proc.returncode == 0 and dest.exists() and dest.stat().st_size > 32000:
                with wave.open(str(dest), "rb") as w:
                    return w.getnframes() / float(w.getframerate() or 16000)
    with wave.open(str(dest), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000 * 3)
    return 0.0


def check_speech(cfg: Config, ws: Workspace) -> dict:
    from . import asr as asr_mod
    from . import models

    label = "Speech recognition"
    e = cfg.extract
    if (e.asr_engine or "auto").lower() == "none":
        return result("speech", label, "skipped", "Turned off in this collection's settings.")
    if not asr_mod.faster_whisper_available():
        return result("speech", label, "error", "The speech recognition library didn't load.",
                      "Reinstalling the app fixes this.")
    name = SPEECH_LABELS.get(e.asr_model, e.asr_model)
    if e.asr_models_dir and not models.is_downloaded(Path(e.asr_models_dir), e.asr_model):
        return result("speech", label, "error", f"The {name} speech model isn't downloaded yet, so what's said in "
                      "reels would be skipped.", "Download it in Settings → Speech.", "setup_speech")
    t0 = time.monotonic()
    transcriber = asr_mod.Transcriber(e)
    tmp = Path(tempfile.mkdtemp(prefix="rd-preflight-"))
    try:
        try:
            transcriber._ensure()
        except asr_mod.ASRUnavailable as exc:
            return result("speech", label, "error", f"The {name} model didn't load: {str(exc)[:300]}",
                          "Download the model again in Settings → Speech.", "setup_speech", seconds=_secs(t0))
        loaded = _secs(t0)
        wav = tmp / "sample.wav"
        audio_s = _sample_audio(ws, e.ffmpeg, wav)
        t1 = time.monotonic()
        try:
            out = transcriber.transcribe(wav)
        except Exception as exc:
            return result("speech", label, "error", f"The {name} model loaded but couldn't transcribe: "
                          f"{str(exc)[:300]}", "Download the model again in Settings → Speech.", "setup_speech",
                          seconds=_secs(t0))
        took = _secs(t1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    on_gpu = transcriber._device != "cpu"
    ready, why = asr_mod.gpu_ready() if not on_gpu else (True, "")
    where = "on the graphics card" if on_gpu else "on the processor"
    detail = f"{name} model, {where}. Loaded in {loaded:g} s"
    if audio_s:
        words = sum(len(s["text"].split()) for s in out.get("segments", []))
        detail += (f"; {audio_s:.0f} s of a downloaded reel transcribed in {took:g} s ({words} words"
                   f"{', ' + out['language'] if out.get('language') else ''}).")
    else:
        detail += "; a test clip transcribed fine (download reels to measure the speed)."
    if not on_gpu and transcriber.gpu_error:
        detail += f" The graphics card was tried and failed: {transcriber.gpu_error}"
    elif not on_gpu and why:
        detail += f" It can't use the graphics card: {why}."
    extra = {"seconds": _secs(t0), "device": "gpu" if on_gpu else "cpu", "model": e.asr_model}
    fixes = []
    if e.asr_model not in ACCURATE_SPEECH:
        fixes.append(f"{name} mishears more words, names and numbers. Most accurate is recommended.")
    cards = nvidia_cards() if not on_gpu and (e.asr_device or "auto") == "auto" else []
    if cards and sys.platform == "win32":
        from . import gpu

        if not (e.asr_cuda_dir and gpu.is_installed(Path(e.asr_cuda_dir))):
            fixes.append(f"Your {cards[0]['name']} can run speech several times faster: download NVIDIA's library "
                         f"({gpu.PACK['size'] / 1e6:.0f} MB) in Settings → Speech.")
        elif transcriber.gpu_error:
            fixes.append("Updating the NVIDIA driver usually fixes this.")
    if fixes:
        return result("speech", label, "warning", detail, " ".join(fixes), "setup_speech", **extra)
    return result("speech", label, "ok", detail, **extra)


def _test_image():
    from PIL import Image, ImageDraw

    from .providers import ImagePart

    im = Image.new("RGB", (432, 768), (220, 30, 30))
    draw = ImageDraw.Draw(im)
    draw.rectangle((96, 284, 336, 484), fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return ImagePart(buf.getvalue(), "image/jpeg", "Frame 1 @ 0.0s")


PROBE_SYSTEM = "You check that an image reaches you. Answer with JSON only."
PROBE_PROMPT = ('Look at the image. Answer exactly this JSON, filled in: {"ok": true, "background_color": "<one '
                'word>", "words": ["<five different words describing the image>"]}')


def check_ai(cfg: Config, ws: Workspace) -> list[dict]:
    """The AI provider: its key or server, the model, and a real (tiny) request with an image. For a model on this
    computer, also where it runs (graphics card or processor) and about how long a reel takes."""
    from . import checks
    from .providers import ProviderError, make_provider, ollama_context, ollama_placement, smaller_model
    from .prompts import UNDERSTAND_SYSTEM, UNDERSTAND_TEMPLATE

    label = "AI"
    base = checks.provider_check(cfg, ws, online=True, want_models=True)
    provider, model = base.get("provider", cfg.ai.provider), base.get("model", cfg.ai.model)
    who = f"{provider} / {model}"
    if base["ok"] is False:
        detail = base["detail"]
        if re.search(r"Can't reach Ollama|Connection refused|Failed to establish", detail, re.I):
            return [result("ai", label, "error", f"{who}: Ollama isn't running.", "Start Ollama, then check again.",
                           "start_ollama")]
        if "not available" in detail:
            return [result("ai", label, "error", f"{who}: this model isn't installed.", base.get("fix", ""),
                           "choose_model")]
        return [result("ai", label, "error", f"{who}: {detail}", base.get("fix") or "Check the key in Settings → AI.",
                       "setup_ai")]
    missing_synth = ""
    synth = cfg.ai.synth_model
    if synth and synth != model and base.get("models") and synth not in base["models"]:
        missing_synth = synth

    # A real request, as small as possible, with one image like a reel's frame. Not cached, and only retried once.
    cfg.ai.max_retries = 1
    cfg.ai.timeout = min(cfg.ai.timeout, 120.0)
    cfg.ai.ollama_timeout = min(cfg.ai.ollama_timeout, 600.0)
    try:
        prov = make_provider(cfg, ws, "understand")
    except ProviderError as exc:
        return [result("ai", label, "error", f"{who}: {exc}", "Check Settings → AI.", "setup_ai")]
    img = _test_image()
    typical_ctx = 0
    if prov.name == "ollama":
        # Load the model with the memory a real reel asks for, so where it lands (graphics card or processor) is
        # where it will run.
        typical_ctx = ollama_context(UNDERSTAND_SYSTEM, UNDERSTAND_TEMPLATE + "x" * TYPICAL_REEL_CHARS,
                                     [img] * int(cfg.ai.local_max_frames), prov.initial_max_tokens(),
                                     cfg.ai.ollama_num_ctx)
        prov._num_ctx = typical_ctx
    t0 = time.monotonic()
    try:
        data, meta = prov.generate_json(task="preflight", system=PROBE_SYSTEM, prompt=PROBE_PROMPT, images=[img],
                                        use_cache=False)
    except ProviderError as exc:
        from .server.hints import hint_for

        hint = hint_for(str(exc)) or {}
        action = hint.get("action") if hint.get("action") not in (None, "none", "retry_item") else "setup_ai"
        return [result("ai", label, "error", f"{who}: the test request failed. {hint.get('title', '')}".rstrip(),
                       hint.get("message") or "Check Settings → AI.", action, seconds=_secs(t0), text=str(exc)[:400])]
    took = _secs(t0)
    color = str((data or {}).get("background_color", "") if isinstance(data, dict) else "").lower()
    saw = bool(re.search(r"red|rojo|crimson|scarlet", color))
    quota = " It used 1 request of today's free quota." if provider == "gemini" else ""
    detail = f"{who} answered a test request in {took:g} s"
    detail += (", and saw the test image correctly." if saw else
               f", but didn't describe the test image right (it said {color or 'nothing'!r}).")
    detail += quota
    checks_out = []
    status, fix, action = "ok", "", "none"
    if not saw:
        status, fix, action = ("warning", "The handbook relies on what the AI sees in the frames. Pick a vision model "
                               "in Settings → AI.", "choose_model")
    if missing_synth:
        status = "warning" if status == "ok" else status
        detail += f" The handbook model {missing_synth} isn't available."
        fix = fix or f"Pick another handbook model in Settings → AI, or install {missing_synth}."
        action = "choose_model"
    checks_out.append(result("ai", label, status, detail, fix, action, seconds=took))

    if prov.name == "ollama":
        checks_out.append(_ollama_speed(cfg, prov, meta, typical_ctx, ollama_placement, smaller_model))
    return checks_out


def _ollama_speed(cfg: Config, prov, meta: dict, typical_ctx: int, placement_fn: Callable,
                  smaller_fn: Callable) -> dict:
    label = "AI speed on this computer"
    place = placement_fn(cfg.ai.ollama_url, prov.model)
    usage, secs = (meta or {}).get("usage") or {}, (meta or {}).get("seconds") or {}
    gen_rate = (usage.get("output") or 0) / secs["eval"] if secs.get("eval") else 0.0
    read_rate = (usage.get("prompt") or 0) / secs["prompt_eval"] if secs.get("prompt_eval") else 0.0
    parts, status, fix, action = [], "ok", "", "none"
    if place:
        size_gb = place["size"] / GB
        share = place["gpu_share"]
        if share >= 0.9:
            parts.append(f"{prov.model} ({size_gb:.1f} GB with a {typical_ctx // 1024}k context) runs entirely on "
                         "the graphics card.")
        else:
            lighter = smaller_fn(prov.model)
            where = "only on the processor" if share <= 0 else f"{round(share * 100)}% on the graphics card, the rest on the processor"
            parts.append(f"{prov.model} ({size_gb:.1f} GB with a {typical_ctx // 1024}k context) runs {where}, which "
                         "is several times slower.")
            status, action = "warning", "choose_model"
            fix = (f"The smaller {lighter} would fit the graphics card. " if lighter and share > 0 else "") + \
                  "Gemini (free) is much faster: Settings → AI."
    if gen_rate:
        parts.append(f"It writes about {gen_rate:.0f} tokens a second")
        per_reel = TYPICAL_ANSWER_TOKENS / gen_rate
        if read_rate:
            per_reel += (typical_ctx - prov.initial_max_tokens()) / read_rate
        parts[-1] += f", so a typical reel takes about {_human(per_reel)}."
        if per_reel > 600 and status == "ok":
            status, action = "warning", "setup_ai"
            fix = "That's slow for a large collection. Gemini (free) is much faster: Settings → AI."
    return result("ai_speed", label, status, " ".join(parts) or "Couldn't measure.", fix, action,
                  gpu_share=(place or {}).get("gpu_share"), tokens_per_second=round(gen_rate, 1))


def _human(seconds: float) -> str:
    if seconds < 90:
        return f"{max(5, round(seconds / 5) * 5):.0f} seconds"
    minutes = seconds / 60
    return f"{minutes:.0f} minutes" if minutes < 90 else f"{minutes / 60:.1f} hours"


# ---------------------------------------------------------------------------
# the command
# ---------------------------------------------------------------------------

def run(cfg: Config, ws: Workspace, instagram_url: str = "") -> list[dict]:
    plan: list[tuple[str, str, Callable[[], Any]]] = [
        ("tools", "Built-in tools", lambda: check_tools(cfg)),
        ("disk", "Disk space", lambda: check_disk(ws)),
        ("gpu", "Graphics card", check_gpu),
        ("instagram", "Instagram", lambda: check_instagram(cfg, instagram_url)),
        ("speech", "Speech recognition", lambda: check_speech(cfg, ws)),
        ("ai", "AI", lambda: check_ai(cfg, ws)),
    ]
    control.emit("preflight_start", checks=[{"id": cid, "label": label} for cid, label, _ in plan])
    results: list[dict] = []
    for cid, label, fn in plan:
        control.check_stop()
        control.emit("check", check=result(cid, label, "running"))
        t0 = time.monotonic()
        try:
            out = fn()
        except control.Stopped:
            raise
        except Exception as exc:  # one broken check mustn't hide the others
            log.debug("Check %s failed", cid, exc_info=True)
            out = result(cid, label, "error", f"The check itself failed: {str(exc)[:300]}")
        for chk in out if isinstance(out, list) else [out]:
            chk.setdefault("seconds", _secs(t0))
            results.append(chk)
            control.emit("check", check=chk)
            mark = {"ok": "✔", "error": "✘", "warning": "!", "info": "•", "skipped": "–"}.get(chk["status"], "•")
            log.info("%s %s: %s%s", mark, chk["label"], chk["detail"], f" → {chk['fix']}" if chk.get("fix") else "")
    errors = sum(1 for r in results if r["status"] == "error")
    warnings = sum(1 for r in results if r["status"] == "warning")
    control.emit("preflight_done", errors=errors, warnings=warnings)
    return results
