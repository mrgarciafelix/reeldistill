### What's new in 0.2.1

- **Updates install themselves.** The app finds new versions on its own, downloads them in the background and shows **Restart and update**. Updating keeps your Instagram login, AI keys, settings and collections. (Coming from 0.2.0, install this version once by hand; after that it's one click.)
- **Speech recognition works again.** A library update had broken how it opened the audio, so every reel was read from its frames and captions only.
- **Ollama on your own computer no longer times out.** The app waits as long as the model keeps writing, tries a reel again once, and says so when Ollama runs without a graphics card (that's slow: Gemini is faster and free).
- **Clearer waiting messages.** A slow AI no longer shows up as "per-minute limit".

## ReelDistill for Windows

Turn a saved Instagram collection into one handbook: every idea once, with its sources, a fact-check, and the places where creators disagree.

**Download `ReelDistill-Setup-<version>.exe` below and run it.** It installs for your Windows account only (no administrator rights) and includes everything it needs: there's no Python, ffmpeg or command line to install.

The app isn't code-signed yet, so Windows SmartScreen may say "Windows protected your PC". Click **More info → Run anyway**.

### First start

A setup assistant walks you through it:

1. **Built-in tools**: a check that everything came with the app.
2. **Connect an AI**: Google Gemini is free. The app opens AI Studio, you create a key, and it's pasted and tested for you. Ollama (runs on your computer) and paid providers work too.
3. **Speech recognition**: a one-time download (about 500 MB) so the app can read what's said in reels.
4. **Log in to Instagram**: on Instagram's own page, in a window of its own. The app never sees your password.

Then pick a collection by opening it on Instagram, or try the seven sample reels first.

### Good to know

- Downloads from Instagram pause between posts on purpose, so your account isn't flagged.
- Start with "Try 5 reels first": you'll see the handbook before using your daily AI quota on everything.
- Stop a run whenever you like. Finished reels are kept, and the next run continues where it stopped.
- Every fact-check says how it was made (AI from its own knowledge, AI with a Google search, or you).
- Your keys are kept in Windows Credential Manager, never in a collection's files.

The portable `.zip` is the same app without an installer: unzip it anywhere and run `ReelDistill.exe`.
