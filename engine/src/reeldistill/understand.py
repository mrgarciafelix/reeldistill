"""Stage 3 — understand: one multimodal AI call per item → items/<id>/card.json (atomic claims with evidence)."""

from __future__ import annotations

import logging
from typing import Any

from .config import Config
from .ocr import dedupe_lines
from .prompts import PROMPT_VERSION, understand_prompt
from .providers import ImagePart, Provider, make_provider
from .store import Workspace, fingerprint

log = logging.getLogger("reeldistill")

KINDS = ("do", "dont", "warning", "fact", "tip", "tool", "opinion")
_KIND_SYNONYMS = {
    "don't": "dont", "do not": "dont", "avoid": "dont", "never": "dont", "anti-pattern": "dont", "antipattern": "dont",
    "bad": "dont", "pitfall": "warning", "gotcha": "warning", "caveat": "warning", "trap": "warning",
    "concept": "fact", "definition": "fact", "explanation": "fact", "info": "fact", "behavior": "fact",
    "behaviour": "fact", "how": "fact", "trick": "tip", "shortcut": "tip", "command": "tip", "hack": "tip",
    "recommendation": "do", "best practice": "do", "best-practice": "do", "good": "do", "practice": "do",
    "resource": "tool", "library": "tool", "extension": "tool", "preference": "opinion", "subjective": "opinion",
}


def norm_kind(value: Any) -> str:
    k = str(value or "").strip().lower().replace("_", " ")
    if k in KINDS:
        return k
    if k.replace(" ", "") in KINDS:
        return k.replace(" ", "")
    return _KIND_SYNONYMS.get(k, "fact")


def _s(v: Any, limit: int = 2000) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        v = "; ".join(str(x) for x in v if x)
    return str(v).strip()[:limit]


def _f(v: Any) -> float | None:
    try:
        return round(float(v), 2) if v is not None and v != "" else None
    except (TypeError, ValueError):
        if isinstance(v, str) and ":" in v:  # "0:12"
            try:
                parts = [float(p) for p in v.split(":")]
                total = 0.0
                for p in parts:
                    total = total * 60 + p
                return round(total, 2)
            except ValueError:
                return None
        return None


def _i(v: Any) -> int | None:
    try:
        return int(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _b(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"true", "1", "yes", "y"}


def _first(d: dict, *keys: str) -> Any:
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def _modality(e: dict) -> str:
    m = _s(_first(e, "modality", "source", "type")).lower()
    if m in ("audio", "speech", "transcript", "voice", "spoken"):
        return "audio"
    if m in ("visual", "frame", "frames", "video", "image", "slide", "screen", "ocr", "on-screen"):
        return "visual"
    if m in ("caption", "description", "text", "post"):
        return "caption"
    if e.get("slide") is not None:
        return "visual"
    return "audio" if _first(e, "t", "time", "timestamp") is not None else "caption"


def usable_card(raw: Any) -> bool:
    """Is the complete start of a cut-off answer worth keeping as the reel's card? Only with claims in it (or a clear
    "nothing technical here"): a summary alone would hide the reel's content."""
    if not isinstance(raw, dict):
        return False
    claims = [c for c in raw.get("claims") or [] if isinstance(c, (dict, str))]
    return bool(claims) or raw.get("has_knowledge") is False


def normalize_card(raw: Any, item_id: str) -> dict:
    """Coerce whatever the model returned into the card schema. Never raises on odd shapes."""
    if isinstance(raw, list):
        raw = {"claims": raw}
    if not isinstance(raw, dict):
        raw = {}
    claims = []
    seen: set[str] = set()
    for c in raw.get("claims") or []:
        if isinstance(c, str):
            c = {"statement": c}
        if not isinstance(c, dict):
            continue
        statement = _s(_first(c, "statement", "claim", "text"), 600)
        if not statement or statement.lower() in seen:  # a model stuck in a loop repeats claims word for word
            continue
        seen.add(statement.lower())
        evidence = []
        for e in (c.get("evidence") or [])[:5]:
            if isinstance(e, str):
                e = {"quote": e}
            if not isinstance(e, dict):
                continue
            evidence.append({
                "modality": _modality(e),
                "t": _f(_first(e, "t", "time", "timestamp", "start")),
                "slide": _i(e.get("slide")),
                "media": _i(e.get("media")),
                "quote": _s(e.get("quote"), 300),
            })
        claims.append({
            "id": f"{item_id}#{len(claims) + 1}",
            "kind": norm_kind(_first(c, "kind", "type", "category")),
            "statement": statement,
            "conditions": _s(c.get("conditions"), 600),
            "rationale": _s(_first(c, "rationale", "why", "reason"), 800),
            "evidence": evidence,
            "absolutist": _b(c.get("absolutist")),
            "code": _s(c.get("code"), 4000),
        })
    snippets = []
    for sn in raw.get("code_snippets") or []:
        if isinstance(sn, dict) and _s(sn.get("code")):
            snippets.append({"language": _s(sn.get("language"), 30), "label": _s(sn.get("label"), 20).lower(),
                             "code": _s(sn.get("code"), 4000), "t": _f(sn.get("t")), "slide": _i(sn.get("slide")),
                             "description": _s(sn.get("description"), 300)})
    tools = []
    for tl in raw.get("tools_mentioned") or []:
        if isinstance(tl, str):
            tl = {"name": tl}
        if isinstance(tl, dict) and _s(tl.get("name")):
            tools.append({"name": _s(tl.get("name"), 80), "context": _s(tl.get("context"), 300)})
    promo = raw.get("promo") if isinstance(raw.get("promo"), dict) else {}
    style = raw.get("style") if isinstance(raw.get("style"), dict) else {}
    topics = []
    for t in raw.get("topics") or []:
        t = _s(t, 40).lower().lstrip("#")
        if t and t not in topics:
            topics.append(t)
    has_knowledge = bool(claims) or _b(raw.get("has_knowledge", False))
    return {
        "language": _s(raw.get("language"), 10),
        "summary": _s(raw.get("summary"), 600),
        "topics": topics[:8],
        "has_knowledge": has_knowledge,
        "claims": claims,
        "code_snippets": snippets,
        "tools_mentioned": tools,
        "promo": {"is_promotional": _b(promo.get("is_promotional")),
                  "signals": [_s(x, 80) for x in (promo.get("signals") or []) if _s(x)]},
        "style": {"clickbait_hook": _b(style.get("clickbait_hook")), "shows_evidence": _b(style.get("shows_evidence"))},
        "notes": _s(raw.get("notes"), 800),
    }


def spread(n: int, k: int) -> list[int]:
    """k indexes spread evenly over range(n), first and last included (all of them when k >= n)."""
    if k <= 0 or n <= k:
        return list(range(n))
    if k == 1:
        return [0]
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def frame_label(frame: dict, n_videos: int, index_in_media: int) -> str:
    if frame.get("t") is None:
        return f"Slide {frame.get('slide') or frame.get('media')}"
    prefix = f"Video {frame['media']}, frame" if n_videos > 1 else "Frame"
    return f"{prefix} {index_in_media} @ {frame['t']:.1f}s"


class Understander:
    def __init__(self, ws: Workspace, cfg: Config, provider: Provider | None = None):
        self.ws, self.cfg = ws, cfg
        self.provider = provider or make_provider(cfg, ws, "understand")

    def inputs(self, item: dict, ex: dict) -> dict:
        segments = (ex.get("transcript") or {}).get("segments") or []
        videos = sorted({s.get("media", 1) for s in segments})
        multi = len(videos) > 1
        transcript_lines = []
        for s in segments:
            prefix = f"video {s.get('media', 1)} " if multi else ""
            transcript_lines.append(f"[{prefix}{s['start']:.1f}–{s['end']:.1f}s] {s['text']}")
        frames = (ex.get("visual") or {}).get("frames") or []
        n_videos = len({f["media"] for f in frames if f.get("t") is not None})
        # A model on this computer reads a few frames, smaller: 16 full-size frames can take a vision model half an
        # hour per reel without a big graphics card. The on-screen text of every frame still goes in as text.
        local = bool(getattr(self.provider, "local", False))
        keep = set(spread(len(frames), self.cfg.ai.local_max_frames)) if local else set(range(len(frames)))
        side = self.cfg.ai.local_frame_side if local else 0
        counters: dict[int, int] = {}
        labels, images = [], []
        for i, f in enumerate(frames):
            counters[f["media"]] = counters.get(f["media"], 0) + 1
            label = frame_label(f, n_videos, counters[f["media"]])
            path = self.ws.abs(f["path"])
            if i not in keep or not path.exists():
                continue
            labels.append(label)
            images.append(ImagePart.from_file(path, label, max_side=side))
        ocr_entries = dedupe_lines([(f.get("t"), f.get("ocr", "")) for f in frames if f.get("ocr")])
        ocr_lines = []
        for t, text in ocr_entries:
            where = f"{t:.1f}s" if t is not None else "slide"
            for line in text.splitlines():
                ocr_lines.append(f"[{where}] {line}")
        video = None
        if self.cfg.ai.video_mode == "native" and self.provider.supports_video:
            vids = [m for m in item.get("media", []) if m["kind"] == "video"]
            if len(vids) == 1:
                video = self.ws.abs(vids[0]["path"])
        return {"segments": segments, "transcript_lines": transcript_lines, "labels": labels, "images": images,
                "ocr_lines": ocr_lines, "video": video}

    def run(self, item: dict, force: bool = False) -> dict | None:
        ws, cfg = self.ws, self.cfg
        item_id = item["id"]
        ex = ws.load(item_id, "extraction.json")
        if not ex:
            log.warning("%s: not extracted yet (run `reeldistill extract`)", item_id)
            return None
        fp = fingerprint(PROMPT_VERSION, self.provider.name, self.provider.model, cfg.collection.output_language,
                         cfg.ai.video_mode, (ex.get("transcript") or {}).get("_fp"), (ex.get("visual") or {}).get("_fp"),
                         item.get("caption", ""))
        card = ws.load(item_id, "card.json")
        if card and card.get("_fp") == fp and not force:
            return card
        inp = self.inputs(item, ex)
        promo_cues = (ex.get("caption") or {}).get("promo_cues") or []
        system, prompt = understand_prompt(item=item, transcript_lines=inp["transcript_lines"],
                                           ocr_lines=inp["ocr_lines"], frame_labels=inp["labels"],
                                           native_video=inp["video"] is not None, promo_cues=promo_cues,
                                           lang=cfg.collection.output_language)
        payload = {"item": item, "segments": inp["segments"], "ocr_lines": inp["ocr_lines"], "promo_cues": promo_cues}
        raw, meta = self.provider.generate_json(task="understand", system=system, prompt=prompt, images=inp["images"],
                                                video=inp["video"], payload=payload, partial_ok=usable_card)
        card = normalize_card(raw, item_id)
        card["_fp"] = fp
        card["model"] = f"{self.provider.name}/{self.provider.model}"
        if meta.get("partial"):  # the AI's answer went wrong part-way: the claims before that are kept
            card["partial"] = meta["partial"]
            note = f"The AI's answer went wrong part-way ({meta['partial']}); only the claims before that are here."
            card["notes"] = (card["notes"] + " " + note).strip()
        card["inputs"] = {"frames": len(inp["images"]), "transcript_segments": len(inp["segments"]),
                          "ocr_lines": len(inp["ocr_lines"]), "native_video": inp["video"] is not None}
        ws.save(item_id, "card.json", card)
        return card
