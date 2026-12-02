"""Stage 5 — render the knowledge base as one Markdown handbook (+ JSON)."""

from __future__ import annotations

import copy
import logging
import re
from pathlib import Path

from .config import Config
from .media import fmt_time
from .scoring import BADGES, STATUS_LABEL, norm_status, score_all
from .store import Workspace, read_json, write_json, write_text
from .synthesize import slug

log = logging.getLogger("reeldistill")

KIND_HEADINGS = [
    ("do", "👍 Do"),
    ("dont", "👎 Don't"),
    ("warning", "⚠️ Pitfalls"),
    ("fact", "💡 How it works"),
    ("tip", "🛠️ Tips & tricks"),
    ("tool", "🧰 Tools & resources"),
    ("opinion", "💬 Opinions"),
]
MODALITY_ICON = {"audio": "🔊", "visual": "👁️", "caption": "📝"}
FLAG_TEXT = {
    "single_source": "single source",
    "promotional_sources": "from promotional reels",
    "overgeneralized": "stated too absolutely",
    "contested": "contested",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def md(text: str) -> str:
    """Escape HTML-ish angle brackets outside `code spans` so <div> etc. survive Markdown renderers."""
    if not text:
        return ""
    parts = re.split(r"(`[^`]*`)", str(text))
    out = []
    for part in parts:
        if part.startswith("`") and part.endswith("`") and len(part) >= 2:
            out.append(part)
        else:
            out.append(part.replace("<", "&lt;").replace(">", "&gt;"))
    return "".join(out).replace("\n", " ").strip()


def cell(text: str) -> str:
    return md(text).replace("|", "\\|")


def gh_slug(heading: str) -> str:
    """Anchor the way GitHub / VS Code generate it for a heading."""
    s = heading.strip().lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def guess_lang(code: str) -> str:
    c = code or ""
    if re.search(r"^\s*(def |import |from \w+ import|print\()", c, re.M):
        return "python"
    if re.search(r"^\s*(git|npm|npx|pnpm|yarn|pip|docker|kubectl|curl|cd|ls|sudo)\b", c, re.M):
        return "bash"
    if re.search(r"\b(SELECT|INSERT|UPDATE|DELETE)\b.*\b(FROM|INTO|SET|WHERE)\b", c, re.I | re.S):
        return "sql"
    if re.search(r"(=>|\bconst\b|\blet\b|\bfunction\b|console\.log|import .* from|useState|useEffect)", c):
        return "jsx" if re.search(r"<[A-Z][A-Za-z]*|</\w+>", c) else "js"
    if re.search(r"^\s*[.#]?[\w-]+\s*\{[^}]*:[^}]*\}", c, re.M):
        return "css"
    return ""


def _sources(point: dict, items: dict[str, dict], limit: int) -> str:
    by_item: dict[str, list[str]] = {}
    order: list[str] = []
    for e in point.get("evidence", []):
        iid = e.get("item")
        if iid not in by_item:
            by_item[iid] = []
            order.append(iid)
        icon = MODALITY_ICON.get(e.get("modality") or "", "")
        if e.get("t") is not None:
            where = f"{fmt_time(e['t'])} {icon}"
        elif e.get("slide"):
            where = f"slide {e['slide']} {icon}"
        else:
            where = f"caption {icon}" if e.get("modality") == "caption" else icon
        where = where.strip()
        if where and where not in by_item[iid]:
            by_item[iid].append(where)
    for iid in point.get("items", []):
        if iid not in by_item:
            by_item[iid] = []
            order.append(iid)
    parts = []
    for iid in order[:limit]:
        it = items.get(iid, {})
        who = "@" + it["author"] if it.get("author") else iid
        link = f"[{who}]({it['url']})" if it.get("url") else who
        parts.append(link + (" " + ", ".join(by_item[iid][:3]) if by_item[iid] else ""))
    more = len(order) - limit
    return " · ".join(parts) + (f" · +{more} more" if more > 0 else "")


def _meta(point: dict) -> str:
    v = point.get("verification") or {}
    status = v.get("status", "unverified")
    human = " 👤" if v.get("method") == "human" else ""
    conf = (point.get("confidence") or {}).get("label", "low")
    voices = point.get("voices", 1)
    n_items = len(point.get("items", []))
    who = f"{voices} creator{'s' if voices != 1 else ''}"
    if n_items != voices:
        who += f" / {n_items} reels"
    flags = [FLAG_TEXT[f] for f in point.get("flags", []) if f in FLAG_TEXT and f != "single_source"]
    tail = f" · {', '.join(flags)}" if flags else ""
    return f"{STATUS_LABEL.get(status, status)}{human} · {conf} confidence · {who}{tail}"


def _point_block(point: dict, points: dict, items: dict, cfg: Config, *, show_correction: bool = True) -> list[str]:
    v = point.get("verification") or {}
    status = v.get("status", "unverified")
    lines = [f'- <a id="{point["id"]}"></a>{BADGES.get(status, "❓")} **{md(point["statement"])}**  ',
             f"  <sub>{_meta(point)}</sub>"]
    if point.get("conditions"):
        lines.append(f"  - **When:** {md(point['conditions'])}")
    if point.get("rationale"):
        lines.append(f"  - **Why:** {md(point['rationale'])}")
    if point.get("nuance"):
        lines.append(f"  - **Sources differ:** {md(point['nuance'])}")
    if show_correction and v.get("correction") and status in ("context_dependent", "outdated", "disputed"):
        lines.append(f"  - **Fact-check:** {md(v['correction'])}")
    elif v.get("rationale") and status in ("opinion",):
        lines.append(f"  - **Fact-check:** {md(v['rationale'])}")
    for c in point.get("contradicts", []):
        other = points.get(c["point"])
        if other:
            expl = f" — {md(c['explanation'])}" if c.get("explanation") else ""
            lines.append(f"  - ⚖️ **Conflicts with:** [{md(other['statement'])}](#{other['id']}){expl}")
    if cfg.render.include_code:
        for code in point.get("code", [])[:2]:
            lang = guess_lang(code["code"])
            lines.append(f"  ```{lang}")
            lines += ["  " + ln for ln in code["code"].splitlines()]
            lines.append("  ```")
    lines.append(f"  - <sub>Sources: {_sources(point, items, cfg.render.max_sources_per_point)}</sub>")
    return lines


def _rank(point: dict) -> tuple:
    return (-(point.get("confidence") or {}).get("score", 0), -point.get("voices", 1), point["statement"].lower())


# ---------------------------------------------------------------------------
# reviews
# ---------------------------------------------------------------------------

def apply_reviews(kb: dict, reviews: dict) -> int:
    n = 0
    for pid, review in (reviews or {}).items():
        p = kb["points"].get(pid)
        if not p or not isinstance(review, dict):
            continue
        v = p.setdefault("verification", {})
        if review.get("status"):
            v["status"] = norm_status(review["status"])
        v["method"] = "human"
        v["confidence"] = 1.0
        if review.get("note"):
            v["rationale"] = str(review["note"])
        if review.get("correction"):
            v["correction"] = str(review["correction"])
        n += 1
    if n:
        score_all(kb["points"], kb.get("_scoring", {}))
    return n


# ---------------------------------------------------------------------------
# markdown
# ---------------------------------------------------------------------------

def render_markdown(kb: dict, cfg: Config) -> str:
    points: dict[str, dict] = kb["points"]
    items = {it["id"]: it for it in kb.get("items", [])}
    st = kb.get("stats", {})
    title = kb.get("collection") or "Saved reels"
    split = cfg.render.split_low_confidence

    def demoted(p: dict) -> str | None:
        if not split:
            return None
        status = (p.get("verification") or {}).get("status")
        if status in ("disputed", "outdated"):
            return "myths"
        if status == "unverified" and p.get("voices", 1) <= 1:
            return "unverified"
        return None

    out: list[str] = [f"# {md(title)}: the distilled collection", ""]
    out.append(f"{st.get('items_understood', len(items))} reels · {st.get('authors', 0)} creators · "
               f"**{st.get('points', len(points))} unique points** from {st.get('raw_claims', 0)} raw claims "
               f"({st.get('merged_duplicates', 0)} duplicates merged) · generated {kb.get('generated_at', '')} "
               f"with `{kb.get('model', '')}`")
    out.append("")
    out.append("> **How to read this.** Every point appears once, with all the reels that said it. "
               "✅ verified · 🟨 true with conditions · 💬 opinion · ❓ unverified · 🕰️ outdated · ❌ incorrect. "
               "The fact-check is done by AI (👤 = reviewed by you). *Confidence* combines the fact-check, how many "
               "**independent** creators said it (reposts and the same creator count once) and bias signals. "
               "Sources: 🔊 said in the audio · 👁️ shown on screen · 📝 in the caption.")
    out.append("")

    ov = kb.get("overview") or {}
    if ov.get("tldr"):
        out += ["## TL;DR", ""] + [f"- {md(x)}" for x in ov["tldr"]] + [""]
    if ov.get("themes"):
        out += ["**What this collection is about.** " + md(ov["themes"]), ""]
    if ov.get("cautions"):
        out += ["**Watch out for:**", ""] + [f"- {md(x)}" for x in ov["cautions"]] + [""]

    sections = kb.get("sections", [])
    body_sections = []
    for sec in sections:
        ps = [points[pid] for pid in sec.get("points", []) if pid in points and not demoted(points[pid])]
        if ps:
            body_sections.append((sec, ps))
    myths = sorted((p for p in points.values() if demoted(p) == "myths"), key=_rank)
    unverified = sorted((p for p in points.values() if demoted(p) == "unverified"), key=_rank)
    contradictions = [c for c in kb.get("contradictions", []) if c["a"] in points and c["b"] in points]

    # contents
    out += ["## Contents", ""]
    for n, (sec, ps) in enumerate(body_sections, 1):
        out.append(f"{n}. [{md(sec['title'])}](#{gh_slug(f'{n} ' + sec['title'])}) ({len(ps)})")
    extra = []
    if contradictions:
        extra.append(("Where sources disagree", len(contradictions)))
    if myths:
        extra.append(("Myths and corrections", len(myths)))
    if unverified:
        extra.append(("Unverified, single-source points", len(unverified)))
    extra.append(("Sources and bias", None))
    if cfg.render.include_appendix:
        extra.append(("Appendix: every reel", None))
    for name, count in extra:
        out.append(f"- [{name}](#{gh_slug(name)})" + (f" ({count})" if count else ""))
    out.append("")

    # chapters
    for n, (sec, ps) in enumerate(body_sections, 1):
        out += [f"## {n} {md(sec['title'])}", ""]
        if sec.get("summary"):
            out += [f"*{md(sec['summary'])}*", ""]
        for kind, heading in KIND_HEADINGS:
            group = sorted((p for p in ps if p.get("kind") == kind), key=_rank)
            if not group:
                continue
            out += [f"### {heading}", ""]
            for p in group:
                out += _point_block(p, points, items, cfg)
            out.append("")

    if contradictions:
        out += ["## Where sources disagree", "",
                "Points that contradict each other. Neither side is hidden: check the fact-check and the context.", ""]
        for c in contradictions:
            a, b = points[c["a"]], points[c["b"]]
            ba = BADGES.get(a["verification"].get("status"), "❓")
            bb = BADGES.get(b["verification"].get("status"), "❓")
            out.append(f"- {ba} [{md(a['statement'])}](#{a['id']}) ⟷ {bb} [{md(b['statement'])}](#{b['id']})")
            if c.get("explanation"):
                out.append(f"  - {md(c['explanation'])}")
        out.append("")

    if myths:
        out += ["## Myths and corrections", "",
                "What some reels say, and what the fact-check found instead.", ""]
        for p in myths:
            v = p["verification"]
            badge = BADGES.get(v.get("status"), "❌")
            out.append(f'- <a id="{p["id"]}"></a>{badge} ~~{md(p["statement"])}~~  ')
            out.append(f"  <sub>{_meta(p)}</sub>")
            if v.get("correction"):
                out.append(f"  - ✔️ **Instead:** {md(v['correction'])}")
            if v.get("rationale"):
                out.append(f"  - **Why:** {md(v['rationale'])}")
            if v.get("references"):
                out.append(f"  - **References:** {'; '.join(md(r) for r in v['references'])}")
            out.append(f"  - <sub>Said by: {_sources(p, items, cfg.render.max_sources_per_point)}</sub>")
        out.append("")

    if unverified:
        out += ["## Unverified, single-source points", "",
                "Only one creator said these and the fact-check couldn't confirm them. They may be fine, niche or "
                "too vague to check; treat them as leads, not facts.", ""]
        for p in unverified:
            out += _point_block(p, points, items, cfg)
        out.append("")

    out += _bias_section(kb, items)
    if cfg.render.include_appendix:
        out += _appendix(kb)
    return "\n".join(out).rstrip() + "\n"


def _bias_section(kb: dict, items: dict) -> list[str]:
    out = ["## Sources and bias", ""]
    creators = kb.get("creators", [])
    if creators:
        out += ["| Creator | Reels | Points | Verified | Wrong/outdated | Promo reels | Absolute claims | Shows evidence |",
                "|---|---:|---:|---:|---:|---:|---:|---:|"]
        for c in creators:
            out.append(f"| {cell('@' + c['author'] if c['author'] != '(unknown)' else c['author'])} | {c['items']} | "
                       f"{c['points']} | {c['verified_share']:.0%} | {c['wrong_share']:.0%} | {c['promo_items']} | "
                       f"{c['absolutist_share']:.0%} | {c['evidence_share']:.0%} |")
        out.append("")
        out.append("<sub>Verified / wrong = share of that creator's points the fact-check marked verified / "
                   "incorrect or outdated. Absolute claims = \"always/never\" statements without conditions. "
                   "Shows evidence = reels that show real code, output or docs.</sub>")
        out.append("")
    promo = [it for it in kb.get("items", []) if it.get("promo")]
    if promo:
        out += [f"**Promotional reels ({len(promo)}).** Their points are still included but flagged when most of "
                "the support comes from them.", ""]
        for it in promo:
            who = "@" + it["author"] if it.get("author") else it["id"]
            link = f"[{who}]({it['url']})" if it.get("url") else who
            sig = ", ".join(it.get("promo_signals", [])[:3])
            out.append(f"- {link}: {md(it.get('summary', ''))}" + (f" <sub>({md(sig)})</sub>" if sig else ""))
        out.append("")
    reposts = kb.get("reposts", [])
    if reposts:
        out += ["**Reposts detected.** These reels share near-identical content and count as one voice:", ""]
        for group in reposts:
            links = []
            for iid in group:
                it = items.get(iid, {})
                who = "@" + it["author"] if it.get("author") else iid
                links.append(f"[{who}]({it['url']})" if it.get("url") else who)
            out.append("- " + " = ".join(links))
        out.append("")
    flags: dict[str, int] = {}
    for p in kb["points"].values():
        for f in p.get("flags", []):
            flags[f] = flags.get(f, 0) + 1
    if flags:
        out.append("**Flags across all points:** " + " · ".join(
            f"{FLAG_TEXT.get(k, k)}: {v}" for k, v in sorted(flags.items(), key=lambda kv: -kv[1])))
        out.append("")
    return out


def _appendix(kb: dict) -> list[str]:
    out = ["## Appendix: every reel", "", "| # | Reel | Creator | What it teaches | Points |", "|---:|---|---|---|---:|"]
    for n, it in enumerate(kb.get("items", []), 1):
        reel = f"[{it['id']}]({it['url']})" if it.get("url") else it["id"]
        who = cell("@" + it["author"]) if it.get("author") else ""
        summary = cell(it.get("summary") or "") if it.get("has_knowledge") else "<sub>no technical content</sub>"
        out.append(f"| {n} | {reel} | {who} | {summary} | {it.get('claims', 0)} |")
    out.append("")
    return out


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def render(ws: Workspace, cfg: Config) -> tuple[Path, Path]:
    kb = read_json(ws.synth_dir / "kb.json")
    if not kb:
        raise FileNotFoundError("No knowledge base yet: run `reeldistill synthesize` first.")
    kb = copy.deepcopy(kb)
    reviews = read_json(ws.root / "reviews.json") or {}
    n = apply_reviews(kb, reviews)
    if n:
        log.info("Applied %d human review(s) from reviews.json", n)
    name = slug(kb.get("collection") or "collection", "collection")
    md_path = ws.out_dir / f"{name}.md"
    json_path = ws.out_dir / f"{name}.json"
    write_text(md_path, render_markdown(kb, cfg))
    public = {k: v for k, v in kb.items() if not k.startswith("_")}
    write_json(json_path, public)
    return md_path, json_path
