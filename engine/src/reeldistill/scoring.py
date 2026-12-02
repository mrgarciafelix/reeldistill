"""Independent voices, bias flags, confidence score and per-creator credibility stats. Deterministic."""

from __future__ import annotations

from collections import defaultdict

STATUS_BASE = {
    "verified": 0.85,
    "context_dependent": 0.65,
    "opinion": 0.50,
    "unverified": 0.40,
    "outdated": 0.20,
    "disputed": 0.10,
}

STATUS_SYNONYMS = {
    "true": "verified", "correct": "verified", "accurate": "verified", "confirmed": "verified", "valid": "verified",
    "partially true": "context_dependent", "partially_true": "context_dependent", "partially correct": "context_dependent",
    "depends": "context_dependent", "context dependent": "context_dependent", "context-dependent": "context_dependent",
    "nuanced": "context_dependent", "mostly true": "context_dependent", "half true": "context_dependent",
    "false": "disputed", "incorrect": "disputed", "wrong": "disputed", "misleading": "disputed", "myth": "disputed",
    "inaccurate": "disputed", "deprecated": "outdated", "obsolete": "outdated", "legacy": "outdated",
    "subjective": "opinion", "preference": "opinion", "style": "opinion",
    "unknown": "unverified", "uncertain": "unverified", "unclear": "unverified", "cannot verify": "unverified",
    "unverifiable": "unverified",
}

BADGES = {
    "verified": "✅",
    "context_dependent": "🟨",
    "opinion": "💬",
    "unverified": "❓",
    "outdated": "🕰️",
    "disputed": "❌",
}

STATUS_LABEL = {
    "verified": "verified",
    "context_dependent": "true with conditions",
    "opinion": "opinion",
    "unverified": "unverified",
    "outdated": "outdated",
    "disputed": "incorrect",
}


def norm_status(value) -> str:
    s = str(value or "").strip().lower().replace("-", "_") if value else ""
    if s in STATUS_BASE:
        return s
    s2 = s.replace("_", " ")
    return STATUS_SYNONYMS.get(s2, STATUS_SYNONYMS.get(s, "unverified"))


def label_for(score: float) -> str:
    if score >= 0.70:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


def score_point(point: dict, *, voice_of: dict[str, str], promo_items: set[str], absolutist_claims: set[str]) -> None:
    items = point.get("items") or []
    voices = len({voice_of.get(i, i) for i in items}) or 1
    point["voices"] = voices
    v = point.get("verification") or {}
    status = norm_status(v.get("status"))
    v["status"] = status
    point["verification"] = v
    try:
        conf = float(v.get("confidence"))
        conf = min(1.0, max(0.0, conf))
    except (TypeError, ValueError):
        conf = 0.5
    promo_share = (sum(1 for i in items if i in promo_items) / len(items)) if items else 0.0
    contested = bool(point.get("contradicts"))
    score = STATUS_BASE[status] * (0.6 + 0.4 * conf)
    score += 0.05 * min(voices - 1, 3)
    score -= 0.10 * promo_share
    score -= 0.10 if contested else 0.0
    score = round(max(0.0, min(1.0, score)), 3)
    flags = []
    if voices == 1:
        flags.append("single_source")
    if items and promo_share >= 0.5:
        flags.append("promotional_sources")
    if any(m in absolutist_claims for m in point.get("members", [])) and status in ("context_dependent", "opinion", "disputed"):
        flags.append("overgeneralized")
    if contested:
        flags.append("contested")
    point["flags"] = flags
    point["confidence"] = {"score": score, "label": label_for(score)}


def score_all(points: dict[str, dict], scoring: dict) -> None:
    voice_of = scoring.get("voice_of", {})
    promo = set(scoring.get("promo_items", []))
    absolutist = set(scoring.get("absolutist_claims", []))
    for p in points.values():
        score_point(p, voice_of=voice_of, promo_items=promo, absolutist_claims=absolutist)


def creator_stats(points: dict[str, dict], items: list[dict], scoring: dict) -> list[dict]:
    by_author: dict[str, dict] = defaultdict(lambda: {"items": 0, "promo_items": 0, "points": set(), "verified": 0,
                                                       "wrong": 0, "claims": 0, "absolutist": 0, "evidence_items": 0})
    item_author = {}
    for it in items:
        a = it.get("author") or "(unknown)"
        item_author[it["id"]] = a
        st = by_author[a]
        st["items"] += 1
        st["promo_items"] += 1 if it.get("promo") else 0
        st["claims"] += it.get("claims", 0)
        st["absolutist"] += it.get("absolutist_claims", 0)
        st["evidence_items"] += 1 if it.get("shows_evidence") else 0
    for pid, p in points.items():
        status = (p.get("verification") or {}).get("status")
        for a in {item_author.get(i, "(unknown)") for i in p.get("items", [])}:
            st = by_author[a]
            st["points"].add(pid)
            if status == "verified":
                st["verified"] += 1
            elif status in ("disputed", "outdated"):
                st["wrong"] += 1
    rows = []
    for a, st in by_author.items():
        n_points = len(st["points"])
        rows.append({
            "author": a,
            "items": st["items"],
            "points": n_points,
            "verified_share": round(st["verified"] / n_points, 2) if n_points else 0.0,
            "wrong_share": round(st["wrong"] / n_points, 2) if n_points else 0.0,
            "promo_items": st["promo_items"],
            "absolutist_share": round(st["absolutist"] / st["claims"], 2) if st["claims"] else 0.0,
            "evidence_share": round(st["evidence_items"] / st["items"], 2) if st["items"] else 0.0,
        })
    rows.sort(key=lambda r: (-r["items"], r["author"].lower()))
    return rows
