### What's new in 0.2.2

- **Much less work per reel for an AI on your own computer (Ollama).** Each reel now gets 6 frames at 768 px instead of 16 full-size ones (the on-screen text of every frame is still included), and the app asks Ollama for only the memory that reel needs instead of a fixed 32k context. That memory sits next to the model on the graphics card, so the model fits on the card instead of spilling onto the processor, which is what made reels take 20+ minutes. If a model still only partly fits, the run says so and names a smaller one.
- **Most accurate speech recognition is now the recommended choice.** Pick it in **Settings → Speech** (a 1.6 GB download). New setups use it from the start. Reels are transcribed again with it on the next run.
- **Speech no longer tries the graphics card when NVIDIA's CUDA libraries aren't installed.** It goes straight to the processor instead of failing first.

## ReelDistill for Windows

Turn a saved Instagram collection into one handbook: every idea once, with its sources, a fact-check, and the places where creators disagree.

**Download `ReelDistill-Setup-<version>.exe` below and run it.** It installs for your Windows account only (no administrator rights) and includes everything it needs: there's no Python, ffmpeg or command line to install.

The app isn't code-signed yet, so Windows SmartScreen may say "Windows protected your PC". Click **More info → Run anyway**.

### First start

A setup assistant walks you through it:

1. **Built-in tools**: a check that everything came with the app.
2. **Connect an AI**: Google Gemini is free. The app opens AI Studio, you create a key, and it's pasted and tested for you. Ollama (runs on your computer) and paid providers work too.
3. **Speech recognition**: a one-time download (about 1.6 GB) so the app can read what's said in reels.
4. **Log in to Instagram**: on Instagram's own page, in a window of its own. The app never sees your password.

Then pick a collection by opening it on Instagram, or try the seven sample reels first.

### Good to know

- Downloads from Instagram pause between posts on purpose, so your account isn't flagged.
- Start with "Try 5 reels first": you'll see the handbook before using your daily AI quota on everything.
- Stop a run whenever you like. Finished reels are kept, and the next run continues where it stopped.
- Every fact-check says how it was made (AI from its own knowledge, AI with a Google search, or you).
- Your keys are kept in Windows Credential Manager, never in a collection's files.

The portable `.zip` is the same app without an installer: unzip it anywhere and run `ReelDistill.exe`.
