# reeldistill — architecture & data flow

**Goal:** turn an Instagram saved collection (reels, videos, carousels) into one
knowledge base that reads as *the content of the collection*, not
"reel 1 + reel 2 + reel 3". That means:

- every idea appears **once**, with all the reels that said it attached as sources
- each idea is **fact-checked** (verified / true with conditions / opinion /
  outdated / incorrect / unverified)
- **bias** is visible: promotional reels, absolute "never do X" claims,
  single-source claims, and creators who often get things wrong
- **disagreements** between sources are surfaced, not averaged away
- nothing is lost: audio, on-screen visuals (code, slides, diagrams) and the
  caption are all read

---

## 1. Pipeline at a glance

```mermaid
flowchart TD
    subgraph IN[1 · Ingest]
        A1[Collection URL<br/>instagram.com/you/saved/name/id] -->|gallery-dl + browser cookies| D[(downloads/<br/>media + metadata JSON)]
        A2[Instagram data export<br/>saved_collections.json] -->|links| A1b[URL list] -->|gallery-dl| D
        A3[Local folder of videos/images<br/>+ optional .txt/.srt sidecars] --> D
        D --> I[(items/ID/item.json)]
    end

    subgraph EX[2 · Extract — local, deterministic, free]
        I --> AU[ffmpeg → 16 kHz mono audio] --> ASR[faster-whisper<br/>timestamped transcript]
        I --> FR[ffmpeg frames @1 fps] --> DD[near-duplicate removal<br/>keep the *last* frame of each still shot] --> OCR[optional OCR<br/>RapidOCR / Tesseract]
        I --> CAP[caption parser<br/>hashtags · mentions · links · promo cues]
        ASR & OCR & CAP & DD --> E[(items/ID/extraction.json<br/>+ frames/*.jpg)]
    end

    subgraph UN[3 · Understand — 1 AI call per reel]
        E --> C[vision model reads frames + transcript + OCR + caption] --> K[(items/ID/card.json<br/>atomic claims with evidence)]
    end

    subgraph SY[4 · Synthesize — whole collection]
        K --> T[taxonomy: table of contents]
        T --> AS[assign every claim to a section]
        AS --> CO[consolidate per section<br/>merge duplicates · keep conflicts apart]
        CO --> XC[cross-section duplicate check]
        XC --> V[fact-check each point]
        V --> S[score: independent voices · bias flags · confidence]
        S --> O[overview: TL;DR · themes · cautions]
    end

    subgraph RE[5 · Render]
        O --> MD[out/collection.md<br/>the handbook]
        O --> JS[out/collection.json]
    end
```

Every arrow that calls an AI model goes through the **provider layer**
(Gemini free tier, Ollama local, any OpenAI-compatible server, Anthropic, or a
deterministic mock for tests) and through a **response cache**, so rerunning
after adding ten reels only spends AI calls on what changed.

---

## 2. Stages

### 2.1 Ingest → `items/<id>/item.json`

| Source | How | Notes |
|---|---|---|
| Collection URL | `gallery-dl` with `--cookies-from-browser firefox` (or a `cookies.txt`) | videos come from the best-quality DASH streams (merged by yt-dlp + ffmpeg, falling back to the progressive MP4) so on-screen code stays legible; `--download-archive` makes refetches incremental; gallery-dl already waits 6–12 s between Instagram API calls and we add 2–5 s between downloads. |
| Data export | parse `saved_collections.json` / `saved_posts.json` (or the whole ZIP) → links → gallery-dl | Official and slow (Instagram can take a while to prepare it), but it lists collections without scraping the Saved page. |
| URL list | `.txt` with one link per line → gallery-dl | |
| Local folder | each file (or sub-folder = carousel) becomes an item | `name.txt`/`name.json` = caption, `name.srt`/`.vtt` = transcript. |

Why gallery-dl: it understands collection URLs
(`instagram.com/USER/saved/NAME/ID`), carousels and captions, and writes one
metadata JSON per file (`post_shortcode`, `username`, `description`, `tags`,
`date`, `coauthors`…).

Chrome on Windows: Chrome 127+ encrypts cookies with app-bound encryption, so
no external tool can read them. Use Firefox (cookies are readable) or export a
`cookies.txt` with a browser extension.

### 2.2 Extract → `items/<id>/extraction.json`

Three independent sub-steps, each with its own fingerprint so changing, say,
the OCR engine doesn't redo the transcript.

**Audio.** `ffmpeg -vn -ac 1 -ar 16000` → faster-whisper (`small`,
multilingual, VAD on). Segments with high no-speech probability *and* low
log-probability are dropped: that's how Whisper hallucinates lyrics over
background music, and dev reels often have music only.

**Image.** Frames at 1 fps (adaptive for long videos, ≤240 candidates).
Near-duplicate removal compares 768 px grayscale copies by the *number of
changed pixels* (not a global average), so a frame where a single token of
code changed still counts as new. Within a run of near-identical frames we keep the
**last** one: in typing animations the last frame has the full code. If OCR is
on, a frame whose words are a strict subset of the next frame's words is also
dropped (typing again), but a frame where words *changed* (❌ `var` → ✅
`const`) is kept. Then at most `max_frames` evenly spaced frames, resized to
`frame_max_side`. Carousel slides are used as-is.

**Caption.** Text, hashtags, mentions, links and **promo cues** ("link in
bio", "comment X", discount codes, `#ad`, course/ebook mentions). These feed
the bias model next to the AI's own judgement.

### 2.3 Understand → `items/<id>/card.json`

One multimodal call per item. The prompt contains the caption, the transcript
with timestamps, deduplicated OCR lines, and the frames *interleaved with
their labels* ("Frame 3 @ 0:12"), so the model can say where each claim was
seen.

The model only **extracts**; it is told not to fact-check, so extraction and
judgement don't contaminate each other. Output:

```jsonc
{
  "summary": "Why array index keys break React lists",
  "topics": ["react", "lists"],
  "has_knowledge": true,
  "claims": [{
    "id": "DAbc123#1",                 // assigned by us, not the model
    "kind": "dont",                    // do | dont | fact | tip | warning | opinion | tool
    "statement": "In React, don't use the array index as key for lists that can reorder.",
    "conditions": "lists that can be reordered, filtered or prepended",
    "rationale": "React reuses the wrong component state",
    "evidence": [{"modality": "audio", "t": 4.2, "quote": "never use the index as a key"},
                 {"modality": "visual", "t": 9.0, "quote": "❌ key={i}"}],
    "absolutist": true,
    "code": "items.map((item, i) => <Row key={i} />)"
  }],
  "code_snippets": [...], "tools_mentioned": [...],
  "promo": {"is_promotional": true, "signals": ["sells a course"]},
  "style": {"clickbait_hook": false, "shows_evidence": true}
}
```

Claims are **atomic** (one idea each) and **self-contained** ("In React, …")
so they can be compared across reels. Statements are written in the configured
output language while quotes stay verbatim, so Spanish and English reels merge.

### 2.4 Synthesize → `synth/kb.json`

This is what makes the result one handbook rather than a list of summaries.

1. **Taxonomy.** From every item's summary and topics the model designs a table
   of contents (`min_sections`–`max_sections` sections + `misc`).
2. **Assignment.** Claims go to sections in batches of ~150. Unknown or missing
   answers fall back to `misc`; nothing is dropped.
3. **Consolidation (map-reduce).** Per section, the model groups claims that
   state the same advice or fact and writes one canonical statement, the
   union of conditions, the best rationale, and **nuance** (how the sources
   differ). Rules: never merge conflicting claims (do vs don't); they become
   separate points linked as a **contradiction**. Each input claim must land in
   exactly one group. We validate that: unknown ids are dropped, missing ids
   become their own point, duplicate ids keep their first group. Large sections
   are pre-clustered with TF-IDF, consolidated in chunks, then the chunk
   results are consolidated again.
4. **Cross-section check.** Points in different sections with similar wording
   (TF-IDF cosine ≥ threshold) are sent in pairs to the model: `same` → merge,
   `contradicts` → link, `different` → leave.
5. **Fact-check.** Each point gets `status`, `confidence`, `rationale`,
   `correction` (the accurate version for context-dependent, outdated or
   incorrect points) and `references` (official docs named, URLs only when
   certain). Optional **grounded** mode (Gemini + Google Search) attaches the
   pages the model consulted. Verdicts are cached per statement, so new reels
   don't re-check old points.
6. **Independent voices.** Corroboration only counts independent sources:
   items by the same creator, co-authored posts and **reposts** (near-identical
   transcript + on-screen text + caption) collapse into one *voice* via
   union-find.
7. **Bias flags & confidence.**

   | Flag | Rule |
   |---|---|
   | `single_source` | only one independent voice |
   | `promotional_sources` | ≥ half the supporting reels are promotional |
   | `overgeneralized` | stated as absolute, but the fact-check says it depends / is opinion / is wrong |
   | `contested` | another point contradicts it |

   ```
   base      = verified .85 · context_dependent .65 · opinion .50 · unverified .40 · outdated .20 · disputed .10
   score     = base × (0.6 + 0.4 × fact-check confidence)
             + 0.05 × min(voices − 1, 3)
             − 0.10 × promo share − 0.10 × contested
   label     = high ≥ .70 · medium ≥ .45 · low otherwise
   ```
   Corroboration nudges, it never rescues: three creators repeating a myth stay
   *low*.
8. **Overview.** TL;DR of the best-supported points, the collection's themes and
   blind spots, and the most important cautions.

### 2.5 Render → `out/<collection>.md` + `.json`

- TL;DR, themes, contents
- one chapter per section: summary, then **Do / Don't / Pitfalls / How it
  works / Tips / Tools / Opinions**, each point with its badge, confidence,
  number of creators, conditions, rationale, nuance, code (deduplicated) and
  sources (`@creator` link + timestamp + modality)
- **Where sources disagree**
- **Myths & corrections**: incorrect/outdated points next to the correct version
- **Unverified**: single-source points the fact-check couldn't confirm
- **Sources & bias**: per-creator table (reels, points, % verified, % wrong,
  promo reels, absolute claims, shows evidence)
- **Appendix**: every reel with its one-line summary

Human review: `reviews.json` (`{"p-1a2b3c4d": {"status": "verified", "note": "checked docs"}}`)
overrides the AI verdict on the next `render`. Point ids are anchored on the
earliest member claim, so they survive reruns.

---

## 3. Workspace layout

```
my-collection/
  reeldistill.toml         config
  downloads/               raw media + gallery-dl metadata (+ archive db)
  items/<id>/
    item.json              ingest
    extraction.json        transcript, frame list, OCR, caption analysis
    frames/*.jpg           selected frames
    card.json              per-reel claims
  synth/                   claims.json, taxonomy.json, assignments.json,
                           points.json, verdicts.json, kb.json
  cache/llm/               every AI response, keyed by a hash of its inputs
  out/                     the handbook (.md) and its JSON
  reviews.json             optional human overrides
```

## 4. Provider layer

`generate_json(task, system, prompt, images, video)` with:

- interleaved image labels where the API allows it (Gemini, Anthropic,
  OpenAI-compatible); a label list in the prompt for Ollama
- JSON mode where supported, tolerant parsing (code fences, trailing commas)
  and one *repair* round-trip if the output still isn't valid JSON
- rate limiting (`rpm`), exponential backoff honoring `Retry-After` /
  `retryDelay`, and a hard stop on *daily* quota errors so you can resume
  tomorrow without losing work
- automatic fallbacks for parameters some servers reject (`response_format`,
  `max_tokens`, `think`)
- a content-addressed cache: same inputs → same answer, zero calls

## 5. Honest limits

- The fact-check is an AI review against its training knowledge (or against
  search results in grounded mode). It's labelled as such, it's calibrated to
  prefer "unverified" over guessing, and `reviews.json` lets a human override it.
- Repost detection is textual; a re-edited repost with a new voice-over will
  count as a separate voice.
- Downloading from Instagram with your session is for personal use; go slow.
  The defaults already do.
