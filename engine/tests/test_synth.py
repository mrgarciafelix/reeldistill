import json
from collections import Counter

from reeldistill.providers import Provider
from reeldistill.render import render_markdown
from reeldistill.scoring import score_point
from reeldistill.store import write_json
from reeldistill.synthesize import Synthesizer

LONG = ("react lists need stable keys because the reconciler matches elements by key and when you use the array index "
        "as the key reordering or filtering the list makes react reuse the wrong component state and inputs")


class Scripted(Provider):
    name = "scripted"

    def __init__(self, cfg, cache_dir):
        super().__init__(cfg, "scripted-1", cache_dir)
        self.tasks = Counter()

    def _call(self, *, system, prompt, images, video, tools, payload, task, max_tokens):
        self.tasks[task] += 1
        return json.dumps(getattr(self, task)(payload or {}, prompt)), {}

    def taxonomy(self, p, prompt):
        return {"sections": [{"id": "react", "title": "React", "description": "React"},
                             {"id": "js", "title": "JavaScript", "description": "JS"},
                             {"id": "git", "title": "Git", "description": "Git"}]}

    def assign(self, p, prompt):
        table = {"A#1": "react", "A#2": "react", "B#1": "react", "D#1": "react", "B#2": "js", "E#1": "js",
                 "C#1": "git", "E#2": "js"}
        return {"assignments": {c["id"]: table[c["id"]] for c in p["claims"]}}

    def consolidate(self, p, prompt):
        if p["section"]["id"] == "react":
            return {"summary": "Keys.", "groups": [
                {"key": "g1", "canonical": "In React, don't use the array index as key.", "kind": "dont",
                 "member_ids": ["A#1", "B#1", "D#1", "BOGUS"], "nuance": "B says never."},
                {"key": "g2", "canonical": "Use stable ids.", "kind": "do", "member_ids": ["[A#2]", "A#1"]},
            ], "contradictions": [{"a": "g1", "b": "g2", "explanation": "test conflict"}, {"a": "g1", "b": "zzz"}]}
        return {"groups": []}  # the model "forgot" everything: each claim must survive on its own

    def crosscheck(self, p, prompt):
        rows = []
        for n, (a, b) in enumerate(p["pairs"], 1):
            same = "force-with-lease" in a["statement"] and "force-with-lease" in b["statement"]
            rows.append({"pair": f"p{n}", "relation": "same" if same else "different"})
        return {"pairs": rows}

    def verify(self, p, prompt):
        out = []
        for pt in p["points"]:
            status = "context_dependent" if "Always" in pt["statement"] else "verified"
            out.append({"id": pt["id"], "status": status, "confidence": 0.9, "rationale": "ok", "correction": "",
                        "references": []})
        return {"verdicts": out}

    def overview(self, p, prompt):
        return {"tldr": ["one", "two"], "themes": "t", "cautions": []}


def _item(ws, iid, author, order, caption="", transcript=""):
    write_json(ws.item_dir(iid) / "item.json", {"id": iid, "author": author, "order": order, "caption": caption,
                                                "url": f"https://www.instagram.com/reel/{iid}/", "media": []})
    write_json(ws.item_dir(iid) / "extraction.json", {"transcript": {"segments": [{"start": 0, "end": 1, "text": transcript}]},
                                                      "visual": {"frames": []}, "caption": {"promo_cues": []}})


def _card(ws, iid, claims, promo=False):
    write_json(ws.item_dir(iid) / "card.json", {
        "summary": iid, "topics": [], "has_knowledge": True, "promo": {"is_promotional": promo, "signals": []},
        "style": {}, "claims": [{"id": f"{iid}#{n}", "kind": k, "statement": s, "conditions": "", "rationale": "",
                                 "evidence": [{"modality": "audio", "t": 1.0, "quote": s[:20]}],
                                 "absolutist": s.startswith(("Always", "Never")), "code": ""}
                                for n, (k, s) in enumerate(claims, 1)]})


def build(ws):
    _item(ws, "A", "anna", 0, transcript=LONG)
    _item(ws, "B", "ben", 1, transcript="equality in javascript coerces types sometimes " * 4)
    _item(ws, "C", "anna", 2, transcript="force with lease protects your teammates work " * 4)
    _item(ws, "D", "dan", 3, transcript=LONG)  # repost of A
    _item(ws, "E", "eve", 4, caption="Buy my course", transcript="strict equality all the time trust me " * 4)
    _card(ws, "A", [("dont", "Don't use index as key in React lists"), ("do", "Use stable ids as keys")])
    _card(ws, "B", [("dont", "Never use the array index as a React key"), ("fact", "== coerces types")])
    _card(ws, "C", [("do", "Use git push --force-with-lease")])
    _card(ws, "D", [("dont", "Don't use index as key in React lists")])
    _card(ws, "E", [("do", "Always use ==="), ("fact", "Use git push --force-with-lease to avoid overwriting")], promo=True)


def test_synthesis_invariants(ws, cfg):
    build(ws)
    prov = Scripted(cfg.ai, ws.cache_dir / "llm")
    kb = Synthesizer(ws, cfg, provider=prov).run()
    points = kb["points"]
    members = [m for p in points.values() for m in p["members"]]
    assert sorted(members) == sorted(["A#1", "A#2", "B#1", "B#2", "C#1", "D#1", "E#1", "E#2"])  # each exactly once
    assert len(members) == len(set(members))

    keys = next(p for p in points.values() if "A#1" in p["members"])
    assert set(keys["members"]) == {"A#1", "B#1", "D#1"}
    assert keys["voices"] == 2          # D is a repost of A, so anna+dan count once
    assert kb["reposts"] == [["A", "D"]]
    stable = next(p for p in points.values() if "A#2" in p["members"])
    assert any(c["point"] == stable["id"] for c in keys["contradicts"])
    assert any(c["point"] == keys["id"] for c in stable["contradicts"])

    lease = next(p for p in points.values() if "C#1" in p["members"])
    assert set(lease["members"]) == {"C#1", "E#2"} and lease["section"] == "git"   # merged across sections

    strict = next(p for p in points.values() if "E#1" in p["members"])
    assert strict["verification"]["status"] == "context_dependent"
    assert {"overgeneralized", "promotional_sources", "single_source"} <= set(strict["flags"])
    for p in points.values():
        assert all(c["point"] in points and c["point"] != p["id"] for c in p["contradicts"])
    assert kb["stats"]["raw_claims"] == 8 and kb["stats"]["points"] == len(points)

    md = render_markdown(kb, cfg)
    assert "In React, don't use the array index as key." in md and "Where sources disagree" in md

    # second run: everything comes from caches, the fact-check isn't redone
    prov2 = Scripted(cfg.ai, ws.cache_dir / "llm")
    kb2 = Synthesizer(ws, cfg, provider=prov2).run()
    assert prov2.calls == 0 and prov2.cache_hits > 0
    assert set(kb2["points"]) == set(points)


def test_score_point_formula():
    p = {"items": ["a", "b", "c"], "members": ["a#1"], "verification": {"status": "verified", "confidence": 1.0},
         "contradicts": []}
    score_point(p, voice_of={"a": "v1", "b": "v2", "c": "v2"}, promo_items=set(), absolutist_claims=set())
    assert p["voices"] == 2 and p["confidence"]["score"] == round(0.85 + 0.05, 3) and p["confidence"]["label"] == "high"
    q = {"items": ["a", "b", "c", "d"], "members": ["a#1"], "verification": {"status": "disputed", "confidence": 1.0},
         "contradicts": [{"point": "x"}]}
    score_point(q, voice_of={}, promo_items={"a", "b"}, absolutist_claims={"a#1"})
    assert q["confidence"]["label"] == "low"          # many creators can't rescue a myth
    assert {"promotional_sources", "overgeneralized", "contested"} <= set(q["flags"])
