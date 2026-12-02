"""Every prompt the pipeline sends, in one place. Change wording here, bump PROMPT_VERSION to invalidate caches."""

from __future__ import annotations

PROMPT_VERSION = "1"

KINDS_HELP = (
    "do – a recommended practice · dont – a practice to avoid · warning – a pitfall/gotcha and its consequence · "
    "fact – how something works, a definition or a behaviour · tip – a shortcut, trick, command or tool usage · "
    "tool – a recommended tool, library, extension or resource · opinion – a subjective preference presented as such"
)

# ---------------------------------------------------------------------------
# Stage 3 — understand one reel
# ---------------------------------------------------------------------------

UNDERSTAND_SYSTEM = (
    "You are a meticulous senior software engineer who turns short developer videos (Instagram reels and "
    "carousels) into precise, structured notes. You extract what the creator teaches — from speech, on-screen "
    "visuals and the caption — without adding your own knowledge and without judging correctness. "
    "You answer with JSON only."
)

UNDERSTAND_TEMPLATE = """Reel {item_id} by @{author}{date}
Link: {url}

## Caption
{caption}

## Transcript (automatic speech recognition: may misspell technical terms; times in seconds)
{transcript}

## On-screen text (OCR: noisy, deduplicated; times in seconds)
{ocr}

## Frames
{frames_note}

## Task
Extract the knowledge this reel teaches as atomic claims.

Rules
1. Use only what the creator says, shows or writes. Do NOT add outside facts, fix their mistakes or judge
   correctness: a separate step fact-checks everything.
2. Use the frames and caption to correct obvious speech-recognition errors in technical terms
   ("use effect" → useEffect, "get hub" → GitHub).
3. One idea per claim. Each statement must be self-contained: name the language, tool or context
   ("In React, …", "In Git, …"). Never rely on "it"/"this" from elsewhere.
4. kind is one of: {kinds}.
5. Phrase do/dont as imperatives ("Use X when Y", "Don't use X for Y"). Write statement, conditions and
   rationale in {lang}; keep code, identifiers and commands verbatim.
6. conditions: when/where it applies, only if the creator states it ("" otherwise).
   rationale: the reason the creator gives ("" if none).
7. ❌/✅, bad/good, before/after or red/green comparisons on screen become a dont claim (bad version) and a
   do claim (good version), unless they are the same idea, then one claim.
8. evidence: 1–3 pointers to where the claim appears: {{"modality": "audio", "t": <seconds>}} for speech,
   {{"modality": "visual", "t": <seconds>}} or {{"modality": "visual", "slide": <n>}} for frames/slides,
   {{"modality": "caption"}} for the caption. Add "quote": a verbatim snippet of at most 20 words in the
   original language.
9. absolutist: true if the creator presents it as universal ("always", "never", "stop using", "the only
   way") without conditions.
10. code: if frames show code for this claim, transcribe it exactly as shown (fix only obvious OCR noise).
    Also list every distinct code block in code_snippets with label "bad", "good" or "example".
11. If speech and visuals disagree, extract both and explain in notes.
12. promo.is_promotional: true if the reel or caption sells something or funnels viewers (course, ebook, paid
    community, "comment X to get…", affiliate or discount code, sponsor, the creator's own product).
    List the signals. Caption cues detected automatically: {promo_cues}.
13. style.clickbait_hook: the hook overpromises or is sensational. style.shows_evidence: the reel shows
    real code, output, docs or benchmarks rather than only asserting.
14. Calls to action (follow, like, comment, "link in bio", buy, join) are never claims; record them under promo.
15. has_knowledge: false (and claims: []) for memes, motivation or pure promotion with no technical content.

Return exactly this JSON shape:
{{
  "language": "<language of the reel, e.g. en, es>",
  "summary": "<1–2 sentences in {lang}: what this reel teaches>",
  "topics": ["<2–5 short lowercase tags, e.g. react, git, sql>"],
  "has_knowledge": true,
  "claims": [
    {{"kind": "dont", "statement": "...", "conditions": "", "rationale": "",
      "evidence": [{{"modality": "audio", "t": 4.5, "quote": "..."}}], "absolutist": false, "code": ""}}
  ],
  "code_snippets": [{{"language": "js", "label": "good", "code": "...", "t": 12.0, "slide": null, "description": "..."}}],
  "tools_mentioned": [{{"name": "...", "context": "..."}}],
  "promo": {{"is_promotional": false, "signals": []}},
  "style": {{"clickbait_hook": false, "shows_evidence": true}},
  "notes": ""
}}"""


def understand_prompt(*, item: dict, transcript_lines: list[str], ocr_lines: list[str], frame_labels: list[str],
                      native_video: bool, promo_cues: list[str], lang: str) -> tuple[str, str]:
    date = f" ({item['posted_at'][:10]})" if item.get("posted_at") else ""
    if frame_labels:
        frames_note = (f"{len(frame_labels)} images are attached, each preceded by its label "
                       f"({', '.join(frame_labels[:3])}{'…' if len(frame_labels) > 3 else ''}).")
    else:
        frames_note = "(no frames)"
    if native_video:
        frames_note += " The full video (with audio) is attached as well; use it for anything the frames miss."
    prompt = UNDERSTAND_TEMPLATE.format(
        item_id=item["id"],
        author=item.get("author") or "unknown",
        date=date,
        url=item.get("url") or "(local file)",
        caption=(item.get("caption") or "").strip() or "(none)",
        transcript="\n".join(transcript_lines) or "(no speech detected: the reel may be music only)",
        ocr="\n".join(ocr_lines) or "(not available)",
        frames_note=frames_note,
        kinds=KINDS_HELP,
        lang=lang,
        promo_cues=", ".join(promo_cues) if promo_cues else "none",
    )
    return UNDERSTAND_SYSTEM, prompt


# ---------------------------------------------------------------------------
# Stage 4 — synthesis
# ---------------------------------------------------------------------------

EDITOR_SYSTEM = (
    "You are the editor of a developer handbook distilled from many short videos. You organise, merge and "
    "de-duplicate notes from many sources into one coherent text without losing nuance or hiding "
    "disagreements. You answer with JSON only."
)

TAXONOMY_TEMPLATE = """These are the {n} reels of the collection "{name}". Each line: summary [topics].
{lines}

Design the table of contents of a handbook that covers ALL of this material: between {min_s} and {max_s}
sections, ordered from fundamentals to advanced topics. Sections must be specific enough to be useful
("Git branching & history", "React state and effects"), must not overlap, and must not mirror individual
reels. Write titles and descriptions in {lang}.

Return: {{"sections": [{{"id": "kebab-case-id", "title": "...", "description": "one sentence: what belongs here"}}]}}"""


def taxonomy_prompt(lines: list[str], name: str, min_s: int, max_s: int, lang: str) -> tuple[str, str]:
    return EDITOR_SYSTEM, TAXONOMY_TEMPLATE.format(n=len(lines), name=name or "saved reels", lines="\n".join(lines),
                                                   min_s=min_s, max_s=max_s, lang=lang)


ASSIGN_TEMPLATE = """Sections of the handbook:
{sections}

Claims (one per line: id | kind | statement | topics of its reel):
{lines}

Assign every claim to the single best section id. Use "misc" only when nothing fits.
Return: {{"assignments": {{"<claim id>": "<section id>"}}}}"""


def assign_prompt(section_lines: list[str], claim_lines: list[str]) -> tuple[str, str]:
    return EDITOR_SYSTEM, ASSIGN_TEMPLATE.format(sections="\n".join(section_lines), lines="\n".join(claim_lines))


CONSOLIDATE_TEMPLATE = """Section: {title} — {description}

Below are {n} {what} about this section, from different reels. Each line:
[id] kind | statement | conditions: … | why: … | sources
{lines}

Produce the de-duplicated content of this section:
1. Group items that state the same advice or fact, even if worded differently or at a different level of
   detail. Do not group items that merely share a topic.
2. Never put conflicting items in one group (e.g. "always use X" vs "avoid X"): keep them in separate groups and
   record the conflict in "contradictions". A "don't X" and its recommended alternative ("use Y instead") are
   complementary, not a conflict: merge them into one dont point that names the alternative.
3. Every id must appear in exactly one group. Groups may have a single member.
4. For each group write, in {lang}:
   - canonical: one precise, self-contained statement (imperative for do/dont) that every member supports.
     If members differ in scope, state the common core and put the differences in nuance.
   - kind: do, dont, warning, fact, tip, tool or opinion.
   - conditions: when it applies (union of the members' stated conditions; "" if none).
   - rationale: the best explanation the sources give ("" if none).
   - nuance: how the sources differ in detail, scope or strength ("" if they agree).
5. summary: 2–3 sentences in {lang} on what this section teaches as a whole.

Return: {{"summary": "...", "groups": [{{"key": "g1", "canonical": "...", "kind": "do", "member_ids": ["..."],
"conditions": "", "rationale": "", "nuance": ""}}], "contradictions": [{{"a": "g1", "b": "g2", "explanation": "..."}}]}}"""


def consolidate_prompt(title: str, description: str, lines: list[str], lang: str, merged: bool = False) -> tuple[str, str]:
    what = "already-merged points (each may summarise several reels)" if merged else "claims"
    return EDITOR_SYSTEM, CONSOLIDATE_TEMPLATE.format(title=title, description=description, n=len(lines), what=what,
                                                      lines="\n".join(lines), lang=lang)


CROSSCHECK_TEMPLATE = """These pairs of points come from different sections of the same handbook and look similar.
For each pair decide:
- "same": they state the same advice or fact (they should be merged)
- "contradicts": they give conflicting advice
- "different": related but distinct points

{lines}

Return: {{"pairs": [{{"pair": "p1", "relation": "same", "explanation": "one short sentence"}}]}}"""


def crosscheck_prompt(lines: list[str]) -> tuple[str, str]:
    return EDITOR_SYSTEM, CROSSCHECK_TEMPLATE.format(lines="\n".join(lines))


VERIFY_SYSTEM = (
    "You are a strict, calibrated technical fact-checker for software-engineering advice. You judge claims "
    "against official documentation, specifications and broad expert consensus. You answer with JSON only."
)

VERIFY_TEMPLATE = """Today is {today}. Fact-check each point below.{grounded}

Statuses:
- verified: correct and well established as stated (including its conditions).
- context_dependent: true only in contexts the statement doesn't make clear; give the precise conditions in "correction".
- opinion: style, preference or trade-off where competent engineers reasonably disagree.
- outdated: was true or recommended but has been superseded; say what replaced it in "correction".
- disputed: wrong or misleading as stated; give the accurate version in "correction".
- unverified: you can't assess it with confidence (too vague, too niche, depends on specifics, or newer than your knowledge).

Rules: be calibrated and prefer "unverified" to guessing. Judge the statement as written: an "always"/"never"
with well-known exceptions is context_dependent at best. confidence is 0–1 for your verdict. references: name
authoritative sources ("MDN: Array.prototype.sort", "PEP 8", "React docs: Rendering lists"); include a URL only if
you are certain it exists. Write rationale and correction in {lang}, at most 2 sentences each.

Points (id | kind | statement | conditions):
{lines}

Return: {{"verdicts": [{{"id": "...", "status": "verified", "confidence": 0.9, "rationale": "...", "correction": "",
"references": ["..."]}}]}}"""


def verify_prompt(lines: list[str], today: str, lang: str, grounded: bool) -> tuple[str, str]:
    g = " Use Google Search to check official documentation before deciding." if grounded else ""
    return VERIFY_SYSTEM, VERIFY_TEMPLATE.format(today=today, grounded=g, lang=lang, lines="\n".join(lines))


OVERVIEW_TEMPLATE = """You are writing the opening page of a developer handbook distilled from {n_items} reels by
{n_authors} creators (collection "{name}"). These are the handbook's sections and their main points
(status | confidence | independent creators | statement):
{content}

Write in {lang}:
- tldr: 5–10 bullets with the most important, best-supported takeaways of the WHOLE collection (merge related
  points, prefer verified/high-confidence ones, no per-reel summaries).
- themes: 2–4 sentences on what this collection focuses on as a whole, and its blind spots or biases.
- cautions: up to 5 bullets with the most important misleading, outdated or contested ideas found in the
  collection, each with the correct view. [] if there are none.

Return: {{"tldr": ["..."], "themes": "...", "cautions": ["..."]}}"""


def overview_prompt(content: list[str], n_items: int, n_authors: int, name: str, lang: str) -> tuple[str, str]:
    return EDITOR_SYSTEM, OVERVIEW_TEMPLATE.format(n_items=n_items, n_authors=n_authors, name=name or "saved reels",
                                                   content="\n".join(content), lang=lang)
