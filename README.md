# ReelDistill

Turn a saved Instagram collection into **one handbook**: every idea once, with the reels that said it, a
fact-check, and the places where creators disagree. It's a desktop app for Windows with a screen for everything,
setup included. There's no Python, ffmpeg or terminal to install.

- Reads what's **said** (speech recognition on your computer), what's **shown** (frames, slides, code on screen)
  and the **caption** of every reel.
- Merges duplicates: each point appears once, with every reel that made it as a source, down to the second.
- **Fact-checks** each point and always says how: AI from its own knowledge, AI with a Google search, or you.
- Shows **disagreements**, myths and corrections, single-source claims, promotional reels and reposts, and a
  per-creator table.
- Free to run: Google Gemini's free tier, or fully on your computer with Ollama.

## Install (Windows 10 or 11)

1. Download `ReelDistill-Setup-<version>.exe` and run it. It installs for your Windows account only, with no
   administrator rights.
2. The app isn't code-signed yet, so Windows SmartScreen may say "Windows protected your PC". Click
   **More info → Run anyway**.
3. Open ReelDistill from the Start menu or the desktop.

The portable `ReelDistill-<version>-win-x64.zip` is the same app without an installer: unzip it anywhere and run
`ReelDistill.exe`.

### Updates

The installed app looks for a new version when it starts and every few hours, downloads it in the background and
shows **Restart and update** at the top of the window (also in Settings → About). Updating takes about a minute: the
app closes, the new version installs with a progress bar, and the app opens again. An update replaces only the
program folder, so your Instagram login, AI keys, settings, speech model and collections stay as they are. A
portable copy can't update itself; it links to the download page instead.

## First start

A setup assistant walks you through four steps:

1. **Built-in tools.** A check that everything that comes with the app works.
2. **Connect an AI.** Gemini is free: the app opens Google AI Studio, you create a key, and the app pastes it from
   your clipboard and tests it. Ollama (on your computer) and paid providers work too.
3. **Speech recognition.** A one-time download (about 1.6 GB for the recommended Most accurate model, 485 MB for
   Standard). If it's interrupted, it continues where it stopped. With an NVIDIA graphics card, **Use the graphics
   card** downloads NVIDIA's cuBLAS library (550 MB, from NVIDIA's package on PyPI, checked against its published
   checksum) so speech runs several times faster.
4. **Log in to Instagram.** Instagram's own login page opens in a window of its own. The app never sees your
   password, and only keeps the session on your computer. Use the account that owns the collection.

Then create a collection: click **Choose a collection on Instagram**, open the collection in the window that
appears, and click **Use this collection**. Or try the seven sample reels first, no Instagram needed.

## Using it

- **Check everything.** Before a run, the Run screen's **Check everything** really tests what the run needs, in a
  minute or two: the built-in tools, disk space, the graphics card, the Instagram login (it asks Instagram for the
  collection's newest post), speech recognition (it loads the model and transcribes part of a downloaded reel) and
  the AI (a real request with an image). For Ollama it also says how much of the model fits on the graphics card
  and about how long a reel takes. Every problem has a button that fixes it. (`reeldistill preflight` does the
  same from the command line.)
- **Run.** Start with "Try 5 reels first": you see a real handbook in a few minutes before spending time and AI
  quota on the whole collection. A run shows each step live, can be stopped at any time, and continues where it
  stopped. If Gemini's free daily quota runs out, the run stops cleanly and tells you when to continue.
- **Handbook.** Chapters, then where sources disagree, myths and corrections, unverified points and the creators.
  Click a point to see its fact-check, sources (with a player that jumps to the right second) and code.
- **Review.** Go through the points one by one and set your own verdict (keys 1 to 6). Your verdict wins over the
  AI's, and the handbook files are rewritten.
- **Reels.** Every reel with what was heard, seen and understood, and a button to redo just that one.
- **Settings.** Per collection (language, chapters, what's included) and for the app (AI, speech, Instagram,
  folders).

The handbook is also saved as Markdown and JSON in the collection's folder (`Documents\ReelDistill\<collection>\out`).
Rerunning a collection after saving more reels only processes the new ones.

## Privacy and safety

- API keys are kept in Windows Credential Manager, never in a collection's files.
- Downloads from Instagram wait between posts on purpose, so your account isn't flagged. The app has no setting to
  make them faster.
- On Gemini's free tier, Google may use what you send to improve its products. Choose Ollama if your collection is
  private.
- The fact-check is an AI review, calibrated to say "unverified" rather than guess. Treat it as a strong second
  opinion; your own review is the final word.

## Where things are

| What | Where |
|---|---|
| Collections and handbooks | `Documents\ReelDistill` (changeable in Settings → Library) |
| Settings, Instagram session, logs | `%APPDATA%\ReelDistill` |
| Speech models | `%LOCALAPPDATA%\ReelDistill\models` |
| The app | `%LOCALAPPDATA%\Programs\ReelDistill` |

Uninstall from Windows Settings → Apps. It asks whether to delete the settings and speech model too; your
collections are always kept.

## Troubleshooting

| What you see | What to do |
|---|---|
| "Windows protected your PC" | More info → Run anyway (the app isn't code-signed yet). |
| The engine doesn't start | The start screen has **Try again**, **Open the logs folder** and **Copy the details**. |
| Instagram says the login expired | Settings → Instagram → Log in again. |
| Instagram is rate-limiting | Stop, wait a few hours, run again: finished reels are kept. |
| Speech runs on the processor although you have an NVIDIA card | Settings → Speech → **Use the graphics card** (one download). If it still can't, **Check everything** says why; updating the NVIDIA driver usually fixes it. |
| Speech recognition fails on the graphics card | Collection → Settings → "Use the graphics card for speech" → Never. |
| Ollama takes many minutes per reel | Run **Check everything**: it says how much of the model fits on the graphics card. Pick the smaller model it names, or Gemini. |
| "The AI got stuck on a reel" | The model kept repeating itself. The app stopped it and skips the reel until the next run; a bigger model or Gemini usually handles it. |

## Building from source

The repository has four parts:

| Folder | What it is |
|---|---|
| `engine/` | The Python pipeline and the local API server the app talks to. Also a command-line tool: see [engine/README.md](engine/README.md). |
| `ui/` | The interface (React + TypeScript + Vite). |
| `desktop/` | The Electron shell: starts the engine, the start-up screen, the Instagram windows. |
| `packaging/` | `build.py` (app folder, portable zip and installer), the NSIS script, the icon. |

```bash
# engine + interface, in a browser (no desktop features)
pip install -e "engine[all,dev]"
(cd ui && npm ci && npm run build)
reeldistill ui

# engine tests
pytest engine/tests

# the Windows app: dist/ReelDistill/, the portable zip and the installer
python packaging/build.py          # works on Windows and Linux (cross-build); needs Python 3.13 and Node.js
```

`build.py` downloads Electron, Python for Windows, ffmpeg (LGPL build), the Microsoft C++ runtime and, when no
`makensis` is installed, NSIS. It installs the engine's dependencies as Windows packages and fails if any DLL the
app needs is missing.

```bash
# desktop tests (the updater)
(cd desktop && npm test)
```

The GitHub Actions workflow (`.github/workflows/windows.yml`) builds the installer on Windows, installs it,
runs the installed app end to end on the sample reels, then updates it in place the way **Restart and update**
does (a local stand-in for GitHub offers the new build) and checks that an Instagram login, an AI key and the
settings survive. Then it uninstalls it and attaches screenshots. When all of that passes on a push to `main` and
the app's version (`v` plus the version in `desktop/package.json`) has no release yet, the installer is published
as that release, and installed apps offer it within a few hours. To publish, bump the version in
`desktop/package.json`, `ui/package.json`, `engine/pyproject.toml` and `engine/src/reeldistill/__init__.py`.

## License

MIT. ffmpeg is LGPL (its source is linked in `resources/runtime/ffmpeg/SOURCE.txt`), and the Microsoft C++ runtime
files are redistributed under Microsoft's terms (`resources/runtime/python/VC_REDIST_LICENSE.txt`).
