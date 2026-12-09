"""Deterministic offline provider used by the tests (and `--provider mock` dry runs).

It imitates each pipeline task with simple heuristics so every code path can run without an AI model.
Its output is NOT meant to be good — only well-formed.
"""

from __future__ import annotations

import json
import re
from collections import Counter

from .providers import Provider
from .similarity import UnionFind, cosine_matrix

_DONT = re.compile(r"\b(don'?t|do not|never|avoid|stop)\b|❌", re.I)
_DO = re.compile(r"\b(always|use|prefer|should|do)\b|✅", re.I)
_WARN = re.compile(r"\b(careful|beware|pitfall|gotcha|bug|breaks?)\b", re.I)
_TOOL = re.compile(r"\b(extension|library|tool|plugin)\b", re.I)
_CODEISH = re.compile(r"[={};<>]|=>|\bconst\b|\blet\b|\bvar\b")
_PURECODE = re.compile(r"^\s*([\w.]+\(.*\)|.*[={};<>].*)\s*$")
_CTA = re.compile(r"\b(comment|link in bio|follow|grab my|subscribe|had to share)\b", re.I)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [p.strip(" -•·\t") for p in parts if len(p.strip()) > 3]


def _kind(s: str) -> str | None:
    if _DONT.search(s):
        return "dont"
    if _WARN.search(s):
        return "warning"
    if _TOOL.search(s):
        return "tool"
    if _DO.search(s):
        return "do"
    if len(s.split()) >= 5:
        return "fact"
    return None


def _clean(s: str) -> str:
    s = re.sub(r"[❌✅✔️✖️]+", "", s).strip(" :-")
    return s[:1].upper() + s[1:] if s else s


class MockProvider(Provider):
    name = "mock"

    def _call(self, *, system, prompt, images, video, tools, payload, task, max_tokens):
        fn = getattr(self, "_" + task.split(":")[0], None)
        data = fn(payload or {}) if fn else {}
        return json.dumps(data, ensure_ascii=False), {"mock": True}

    # -- tasks ------------------------------------------------------------------
    def _preflight(self, p: dict) -> dict:  # the "Check everything" test request (a red test image)
        return {"ok": True, "background_color": "red", "words": ["red", "white", "square", "test", "image"]}

    def _understand(self, p: dict) -> dict:
        item = p.get("item", {})
        claims, seen = [], set()

        def add(sentence: str, modality: str, t=None):
            kind = _kind(sentence)
            if not kind or _CTA.search(sentence):
                return
            st = _clean(sentence)
            key = st.lower()
            if not st or key in seen or _CODEISH.search(st) and len(st.split()) < 4:
                return
            seen.add(key)
            claims.append({"kind": kind, "statement": st, "conditions": "", "rationale": "",
                           "evidence": [{"modality": modality, "t": t, "quote": sentence[:120]}],
                           "absolutist": bool(re.search(r"\b(always|never)\b", sentence, re.I)), "code": ""})

        for seg in p.get("segments", []):
            for s in _sentences(seg.get("text", "")):
                add(s, "audio", seg.get("start"))
        code_lines = []
        for line in p.get("ocr_lines", []):
            m = re.match(r"\[(?:(\d+(?:\.\d+)?)s|slide)\]\s*(.*)", line)
            t, text = ((float(m.group(1)) if m.group(1) else None), m.group(2)) if m else (None, line)
            if _PURECODE.match(text):
                code_lines.append(text)
            else:
                add(text, "visual", t)
        for s in _sentences(re.sub(r"#\w+", "", item.get("caption", ""))):
            add(s, "caption")
        if code_lines and claims:
            claims[0]["code"] = "\n".join(code_lines[:6])
        tags = [h for h in re.findall(r"#(\w+)", item.get("caption", "").lower())][:4] or ["general"]
        cues = p.get("promo_cues") or []
        return {
            "language": "en",
            "summary": claims[0]["statement"] if claims else "No technical content.",
            "topics": tags,
            "has_knowledge": bool(claims),
            "claims": claims,
            "code_snippets": [{"language": "", "label": "example", "code": c, "t": None} for c in code_lines[:3]],
            "tools_mentioned": [],
            "promo": {"is_promotional": bool(cues), "signals": cues},
            "style": {"clickbait_hook": False, "shows_evidence": bool(code_lines)},
            "notes": "",
        }

    def _taxonomy(self, p: dict) -> dict:
        counts: Counter = Counter()
        for card in (p.get("cards") or {}).values():
            counts.update(card.get("topics", [])[:2])
        top = [t for t, _ in counts.most_common(int(p.get("max", 8)))]
        return {"sections": [{"id": t, "title": t.replace("_", " ").title(), "description": f"Everything about {t}."}
                             for t in top]}

    def _assign(self, p: dict) -> dict:
        ids = [s["id"] for s in p.get("sections", []) if s["id"] != "misc"]
        out = {}
        for c in p.get("claims", []):
            words = set(re.findall(r"[a-z]+", c["statement"].lower()))
            sec = next((s for s in ids if s in words), None)
            sec = sec or next((t for t in c.get("topics", []) if t in ids), "misc")
            out[c["id"]] = sec
        return {"assignments": out}

    def _consolidate(self, p: dict) -> dict:
        units = p.get("units", [])
        if not units:
            return {"summary": "", "groups": [], "contradictions": []}
        sim = cosine_matrix([u["statement"] for u in units])
        polarity = {"do": 1, "dont": -1}
        uf = UnionFind(len(units))
        conflicts = []
        for a in range(len(units)):
            for b in range(a + 1, len(units)):
                pa, pb = polarity.get(units[a]["kind"], 0), polarity.get(units[b]["kind"], 0)
                if sim[a, b] >= 0.35 and pa * pb >= 0:
                    uf.union(a, b)
                elif sim[a, b] >= 0.3 and pa * pb < 0:
                    conflicts.append((a, b))
        groups, key_of = [], {}
        for n, g in enumerate(uf.groups(), 1):
            members = [units[i] for i in g]
            kinds = Counter(m["kind"] for m in members)
            groups.append({"key": f"g{n}", "canonical": max(members, key=lambda m: len(m["statement"]))["statement"],
                           "kind": kinds.most_common(1)[0][0], "member_ids": [m["id"] for m in members],
                           "conditions": "", "rationale": "",
                           "nuance": "Sources phrase this differently." if len(members) > 1 else ""})
            for i in g:
                key_of[i] = f"g{n}"
        contradictions = [{"a": key_of[a], "b": key_of[b], "explanation": "One source recommends it, another warns against it."}
                          for a, b in conflicts if key_of[a] != key_of[b]]
        title = (p.get("section") or {}).get("title", "this topic")
        return {"summary": f"{len(groups)} distinct points about {title}.", "groups": groups,
                "contradictions": contradictions}

    def _crosscheck(self, p: dict) -> dict:
        rows = []
        for n, (a, b) in enumerate(p.get("pairs", []), 1):
            s = float(cosine_matrix([a["statement"], b["statement"]])[0, 1])
            rows.append({"pair": f"p{n}", "relation": "same" if s >= 0.45 else "different", "explanation": "mock"})
        return {"pairs": rows}

    def _verify(self, p: dict) -> dict:
        out = []
        for pt in p.get("points", []):
            s = pt["statement"].lower()
            if "behave the same" in s or "is the same as" in s:
                v = ("disputed", 0.9, "These behave differently.", "They differ: one coerces types, the other doesn't.")
            elif re.search(r"\bvar\b", s) and pt["kind"] == "do":
                v = ("outdated", 0.8, "Superseded by let/const.", "Use const by default and let when reassigning.")
            elif re.search(r"\b(always|never)\b", s):
                v = ("context_dependent", 0.7, "There are exceptions.", "Usually right, but there are well-known exceptions.")
            elif pt["kind"] == "opinion":
                v = ("opinion", 0.6, "A matter of preference.", "")
            elif "niche" in s or "secret" in s:
                v = ("unverified", 0.3, "Can't confirm this.", "")
            else:
                v = ("verified", 0.85, "Matches common guidance.", "")
            out.append({"id": pt["id"], "status": v[0], "confidence": v[1], "rationale": v[2], "correction": v[3],
                        "references": ["Mock reference"]})
        return {"verdicts": out}

    def _overview(self, p: dict) -> dict:
        pts = sorted((p.get("points") or {}).values(), key=lambda x: (-x.get("voices", 1), x["statement"]))
        wrong = [x for x in pts if (x.get("verification") or {}).get("status") in ("disputed", "outdated")]
        return {"tldr": [x["statement"] for x in pts[:5]],
                "themes": "A mock overview: the most repeated points across the collection.",
                "cautions": [f"{x['statement']} → {x['verification'].get('correction', '')}" for x in wrong[:3]]}
