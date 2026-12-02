# reeldistill

Turn an Instagram **saved collection** (reels, videos, carousels) into **one handbook**:
the content of the whole collection, not "reel 1 + reel 2 + reel 3".

- reads **audio** (local speech-to-text), **images** (distinct frames and carousel slides: code, slides,
  diagrams) and the **caption**
- merges duplicates: every idea appears **once**, with every reel that said it as a source
  (and the timestamp where it was said 🔊 or shown 👁️)
- **fact-checks** each point: ✅ verified · 🟨 true with conditions · 💬 opinion · ❓ unverified ·
  🕰️ outdated · ❌ incorrect, with the correction
- surfaces **bias**: promotional reels, "always/never" overgeneralisations, single-source claims, reposts,
  and a per-creator credibility table
- shows **disagreements** between sources instead of averaging them away
- free: runs locally + the Gemini free tier (or 100% local with Ollama). No ads, no accounts besides your own.

How it works, stage by stage: [ARCHITECTURE.md](ARCHITECTURE.md).

---

## Install (Windows)

Open **PowerShell**:

```powershell
# 1. Prerequisites (skip what you already have), then open a NEW PowerShell window
winget install -e --id Python.Python.3.12
winget install -e --id Gyan.FFmpeg
winget install -e --id Mozilla.Firefox

# 2. Install reeldistill (from this folder, the one with pyproject.toml)
cd path\to\reeldistill
py -m venv .venv
.venv\Scripts\Activate.ps1      # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -e ".[all]"

# 3. Free Gemini API key: https://aistudio.google.com/apikey → "Create API key"
setx GEMINI_API_KEY "paste-your-key"
#    setx only affects NEW terminals; for this one also run:
$env:GEMINI_API_KEY = "paste-your-key"
```

macOS/Linux: same steps with `python3 -m venv .venv && source .venv/bin/activate` and ffmpeg from
brew/apt; any browser's cookies work there.

**Instagram login.** Open instagram.com **in Firefox**, log in once, then close Firefox. reeldistill reads
that session (it never sees your password). Chrome/Edge won't work on Windows: since Chrome 127 their
cookies are encrypted so that no external program can read them. The alternative is exporting a
`cookies.txt` with a browser extension and setting `[fetch] cookies_file`.

## Use

1. Get the collection URL: on a computer, go to instagram.com → your profile → **Saved** → open the
   collection → copy the address bar. It looks like
   `https://www.instagram.com/<you>/saved/<collection-name>/<collection-id>/`.
2. Run:

```powershell
reeldistill init dev-reels        # creates a workspace folder with a commented reeldistill.toml
cd dev-reels
reeldistill doctor                # checks ffmpeg, downloader, speech model, OCR, Gemini key + model
reeldistill run "https://www.instagram.com/<you>/saved/<collection>/<id>/" --limit 5   # try 5 first
reeldistill run "https://www.instagram.com/<you>/saved/<collection>/<id>/"             # then everything
```

The handbook is `out\<collection>.md` (open it in VS Code with Markdown preview, Obsidian, or GitHub),
plus `out\<collection>.json` with everything structured.

Everything is cached and resumable. Rerun the same command after adding reels to the collection: only the
new reels are downloaded, transcribed and analysed, and points that were already fact-checked aren't checked
again. If you hit the free daily quota, the run stops cleanly: rerun tomorrow.

### Other sources

```powershell
reeldistill run C:\path\to\videos                       # a folder of .mp4/.jpg (sub-folder = carousel)
reeldistill run urls.txt                                # one reel/post URL per line
reeldistill collections instagram-export.zip            # list the collections in Instagram's data export
reeldistill run instagram-export.zip --collection "Dev tips"
```

In a local folder, `name.txt` or `name.json` next to `name.mp4` is used as the caption
(`{"caption": "...", "author": "...", "url": "..."}`), and `name.srt` / `name.vtt` as the transcript.

### Step by step

`run` = `fetch` → `extract` → `understand` → `synthesize` → `render`. Each can be run alone, e.g.
`reeldistill understand --only DAbc123 --force` to redo one reel, `reeldistill synthesize --retaxonomy` to
rebuild the table of contents, `reeldistill status` to see progress.

## The output

Example (shortened):

```
# Dev tips: the distilled collection
142 reels · 37 creators · 311 unique points from 590 raw claims (279 duplicates merged)

## TL;DR …
## Contents …
## 3 React rendering and state
### 👎 Don't
- ✅ In React, don't use the array index as `key` for lists that can reorder; use a stable id.
  verified · high confidence · 4 creators / 5 reels
  - Why: React matches elements by key, so reordering reuses the wrong state.
  - Sources differ: one creator says "never"; the others limit it to dynamic lists.
  - Sources: @anna 0:04 🔊, 0:09 👁️ · @ben slide 2 👁️ · …
## Where sources disagree …
## Myths and corrections …     (what some reels say, and what's actually right)
## Unverified, single-source points …
## Sources and bias …          (per-creator table, promotional reels, reposts)
## Appendix: every reel …
```

**Your own review wins.** Create `reviews.json` in the workspace to override any verdict, then run
`reeldistill render`:

```json
{ "p-1a2b3c4d": { "status": "verified", "note": "Checked the React docs" } }
```

Point ids are the `<a id="p-…">` anchors in the Markdown; they stay the same across reruns.

## Configuration (`reeldistill.toml`)

The most useful keys (all are documented in the generated file):

| Key | Default | |
|---|---|---|
| `collection.output_language` | `"English"` | e.g. `"Spanish"`: Spanish and English reels merge into one language |
| `fetch.browser` / `fetch.cookies_file` | `"firefox"` / `""` | where your Instagram login comes from |
| `fetch.sleep` | `"2-5"` | seconds between downloads; be gentle with your account |
| `extract.asr_model` | `"small"` | `base` is faster, `medium`/`large-v3`/`turbo` are more accurate |
| `extract.max_frames` | `16` | frames per video sent to the vision model |
| `extract.ocr_engine` | `"auto"` | RapidOCR (installed with `[all]`) or Tesseract; `none` to skip |
| `ai.provider` | `"gemini"` | `gemini`, `ollama`, `openai` (any OpenAI-compatible server), `anthropic` |
| `ai.model` | `gemini-3.6-flash` | run `reeldistill doctor --models` to see what your key can use |
| `ai.synth_model` | `""` | optionally a stronger model just for merging and fact-checking |
| `ai.video_mode` | `"frames"` | `native` also sends the whole MP4 to Gemini |
| `synthesize.grounded_verification` | `false` | Gemini only: fact-check with Google Search and list the pages used |

### 100% local (no API at all)

```powershell
winget install -e --id Ollama.Ollama
ollama pull qwen3-vl:8b          # vision model; ~6 GB, fits a 12 GB GPU (qwen3-vl:4b for 8 GB)
```

then in `reeldistill.toml`: `[ai] provider = "ollama"` (and optionally `model = "..."`).

## Notes

- **Speech model.** faster-whisper downloads the model the first time (`small` ≈ 0.5 GB) and runs on CPU;
  with an NVIDIA GPU and CUDA libraries installed it uses the GPU, otherwise it falls back to CPU by itself.
- **Free tier and privacy.** On Gemini's free tier Google may use what you send to improve its products.
  For public reels that's usually fine; use Ollama if it isn't.
- **The fact-check is an AI review**, calibrated to say "unverified" rather than guess, and labelled with
  its method. Treat it as a strong second opinion, and use `reviews.json` for the final word.
- **Instagram.** Downloading with your session is for your personal use. The defaults go slowly (gallery-dl
  waits 6–12 s between requests plus 2–5 s between downloads). If Instagram complains, stop for a few hours
  and rerun: already-downloaded posts are skipped.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `ffmpeg not found` | `winget install Gyan.FFmpeg`, then open a new terminal |
| "couldn't find that browser's cookies" / "DPAPI" / "app-bound" | log in to instagram.com in Firefox and close it, or use `cookies_file` |
| `login required` / 401 | refresh the login in Firefox (sessions expire) |
| 429 / `feedback_required` while fetching | Instagram rate limit: wait a few hours, rerun |
| `Gemini model ... not found` | `reeldistill doctor --models`, pick one, set `[ai] model` |
| "daily quota exhausted" | rerun after midnight Pacific time; finished work is cached |
| speech model fails on GPU | set `[extract] asr_device = "cpu"` |

## Development

```bash
pip install -e ".[all,dev]"
pytest            # 50+ tests: parsers, frame selection, providers against a fake HTTP server, synthesis, end-to-end
```

`--provider mock` runs the whole pipeline offline with a deterministic fake model (for testing only).
