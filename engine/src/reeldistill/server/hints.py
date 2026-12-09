"""Turn the pipeline's error and warning lines into plain-language problems with a fix the UI can offer.

`action` names a button the interface shows next to the problem:
connect_instagram · setup_ai · choose_model · setup_speech · start_ollama · edit_source · retry_item · none
"""

from __future__ import annotations

import re
from typing import Any

# (pattern, title, message, action, level). The first match wins. level: error | warning | info
RULES: list[tuple[re.Pattern, str, str, str, str]] = [
    (re.compile(r"ffmpeg not found|ffprobe not found|ffmpeg isn't available|\bffmpeg\b.*not found", re.I),
     "ffmpeg is missing",
     "The video tools that come with the app couldn't be found. Reinstalling the app fixes this.", "none", "error"),
    (re.compile(r"couldn't find that browser's cookies|Unable to find .*cookies|cookies database", re.I),
     "Instagram isn't connected",
     "Connect your Instagram account so the app can download your saved posts.", "connect_instagram", "error"),
    (re.compile(r"DPAPI|app.bound|Failed to decrypt", re.I),
     "Couldn't read your browser's Instagram login",
     "Connect Instagram inside the app instead: it opens a login window and keeps the session for you.",
     "connect_instagram", "error"),
    (re.compile(r"login required|LoginRequired|AuthorizationError|AuthRequired|wants you logged in|\b401\b.*instagram|"
                r"redirect(ed)? to login", re.I),
     "Your Instagram session expired",
     "Log in to Instagram again. Posts that were already downloaded are kept.", "connect_instagram", "error"),
    (re.compile(r"feedback_required|challenge_required|checkpoint|rate-limiting this session|Too Many Requests|"
                r"\[instagram\].*\b429\b", re.I),
     "Instagram is limiting downloads for now",
     "Stop for a few hours, then run again. Already-downloaded posts are skipped, so nothing is lost.", "none",
     "error"),
    (re.compile(r"Unsupported URL|didn't recognise the URL", re.I),
     "That link isn't a saved collection",
     "Open the collection on instagram.com and copy the address. It looks like "
     "instagram.com/you/saved/collection-name/1234567890/.", "edit_source", "error"),
    (re.compile(r"Nothing was downloaded", re.I),
     "Nothing was downloaded",
     "Instagram didn't return any posts. Check the problem shown above, or that the collection isn't empty.",
     "connect_instagram", "error"),
    (re.compile(r"daily quota exhausted|quota.*per day|PerDay", re.I),
     "Today's free AI limit is used up",
     "Everything done so far is saved. Run again after the limit resets (midnight Pacific time), or switch to a "
     "different AI model in Settings.", "resume_later", "error"),
    (re.compile(r"set the \w+ environment variable|authentication failed|rejected the API key|API key not valid|"
                r"API_KEY_INVALID", re.I),
     "The AI key isn't working",
     "Enter your API key again. If you just created it, wait a minute and try again.", "setup_ai", "error"),
    (re.compile(r"model .*not found|isn't installed: run `ollama pull|Set \[ai\] model", re.I),
     "The AI model isn't available",
     "Pick another model from the list in Settings.", "choose_model", "error"),
    (re.compile(r"Can't reach Ollama", re.I),
     "Ollama isn't running",
     "Start Ollama (it's in your Start menu), then run again.", "start_ollama", "error"),
    (re.compile(r"Couldn't load the faster-whisper model|speech model unavailable", re.I),
     "The speech model couldn't load",
     "This run skips audio and retries it next time. Check that the speech model finished downloading in Settings.",
     "setup_speech", "warning"),
    (re.compile(r"isn't valid JSON even after repair", re.I),
     "The AI gave a broken answer for a reel",
     "This happens occasionally. Redo that reel, or try a different model.", "retry_item", "warning"),
    (re.compile(r"on the processor only", re.I),
     "Your computer's AI is running without a graphics card",
     "Each reel can take several minutes. The run keeps going by itself. For much faster runs, switch to Gemini "
     "(free) in Settings → AI.", "setup_ai", "warning"),
    (re.compile(r"fits in the graphics card's memory", re.I),
     "Your computer's AI only partly fits on the graphics card",
     "The part that doesn't fit runs on the processor, so each reel takes minutes. The run keeps going by itself. "
     "A smaller model fits better, and Gemini (free) is much faster: Settings → AI.", "setup_ai", "warning"),
    (re.compile(r"got stuck repeating itself twice|cut off at \d+ tokens, even after", re.I),
     "The AI got stuck on a reel",
     "It kept repeating itself (or wouldn't stop writing), so that reel is skipped for now and tried again on the "
     "next run. If it keeps happening, a bigger model or Gemini (free) handles it better.", "retry_item", "warning"),
    (re.compile(r"answer went wrong .*kept the complete part", re.I),
     "The AI's answer went wrong part-way on a reel",
     "The app stopped it and kept the claims written before that. Redo the reel later to ask again.", "retry_item",
     "info"),
    (re.compile(r"started repeating itself", re.I),
     "The AI started repeating itself",
     "Nothing to do: the app stopped it and is asking once more with settings that discourage it.", "none", "info"),
    (re.compile(r"giving up after \d+ attempts: timeout", re.I),
     "The AI stopped answering on a reel",
     "That reel is skipped for now and tried again on the next run. A smaller model, fewer frames per video "
     "(collection Settings), or Gemini makes this faster.", "retry_item", "warning"),
    (re.compile(r"HTTP 429.*retrying in", re.I),
     "Waiting for the AI's per-minute limit",
     "Nothing to do: the app waits and continues by itself.", "none", "info"),
    (re.compile(r"timeout.*retrying in", re.I),
     "The AI is taking a long time",
     "Nothing to do: the app tries again by itself. An AI running on your own computer without a graphics card "
     "can take several minutes per reel.", "none", "info"),
    (re.compile(r"retrying in \d+s", re.I),
     "The AI had a hiccup",
     "Nothing to do: the app tries again by itself.", "none", "info"),
    (re.compile(r"gallery-dl exited with code", re.I),
     "The download had problems",
     "Some posts may be missing. The lines below say why.", "none", "warning"),
]


def hint_for(text: str) -> dict[str, Any] | None:
    for rx, title, message, action, level in RULES:
        if rx.search(text or ""):
            return {"title": title, "message": message, "action": action, "level": level}
    return None
