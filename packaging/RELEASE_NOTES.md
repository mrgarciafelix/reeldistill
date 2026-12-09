### What's new in 0.2.5

- **An AI that gets stuck on a reel is stopped right away.** A model on your computer can get stuck repeating itself (or padding its answer with blank space) until it runs out of room, then gets asked again with twice the room, which could take hours on one reel. Now the app notices the loop as it happens and stops it. It keeps the claims written before things went wrong, or asks once more with settings that discourage repeating, and otherwise skips the reel for the next run. A model on your computer also gets one bigger budget for a long answer, not four.
- Claims repeated word for word in one reel are kept once.

### What's new in 0.2.4

- **Speech recognition on your NVIDIA graphics card.** Settings → Speech has a new **Use the graphics card** option when the app finds an NVIDIA card. It downloads the one library from NVIDIA that the driver doesn't include (cuBLAS, 550 MB, from NVIDIA's own package, checked against its published checksum), and speech then runs several times faster, which matters most with the Most accurate model. If the card can't be used, speech runs on the processor as before, and **Check everything** says why.
- **Check everything** now suggests this when your NVIDIA card is sitting idle.

### What's new in 0.2.3

- **Check everything before a run.** The Run screen has a new **Check everything** button. In a minute or two, without starting the run, it really tests what a run needs: the built-in tools, free disk space, your graphics card, the Instagram login (it asks Instagram for the collection's newest post), speech recognition (it loads the model and transcribes part of a downloaded reel, and says whether it uses the graphics card) and the AI (a real request with a test image). For an AI on your computer (Ollama) it also says how much of the model fits on the graphics card and about how long a reel will take. Every problem comes with a button that fixes it.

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
