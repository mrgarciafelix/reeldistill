"""AI provider setup for the app: provider catalog, key validation, model lists and the default model choice."""

from __future__ import annotations

import re
from typing import Any

import requests

from ..config import PROVIDER_DEFAULTS, Config

PROVIDERS: list[dict[str, Any]] = [
    {"id": "gemini", "label": "Google Gemini", "needs_key": True, "free": True,
     "key_url": "https://aistudio.google.com/apikey", "key_hint": "Starts with AIza",
     "about": "Free tier, fast, understands video frames well. Recommended."},
    {"id": "ollama", "label": "Ollama (runs on this computer)", "needs_key": False, "free": True,
     "about": "Private and free, but needs a strong computer (8 GB+ graphics card) and a 3–6 GB download."},
    {"id": "anthropic", "label": "Anthropic Claude", "needs_key": True, "free": False,
     "key_url": "https://console.anthropic.com/settings/keys", "key_hint": "Starts with sk-ant-",
     "about": "Paid API. Very good at the fact-check and merging steps."},
    {"id": "openai", "label": "OpenAI or compatible", "needs_key": True, "free": False,
     "key_url": "https://platform.openai.com/api-keys", "key_hint": "Starts with sk-",
     "about": "OpenAI, or any OpenAI-compatible server (Groq, OpenRouter, LM Studio)."},
]
PROVIDER_IDS = {p["id"] for p in PROVIDERS} | {"mock"}

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
ANTHROPIC_BASE = "https://api.anthropic.com/v1"
VISION_HINTS = ("vl", "vision", "llava", "gemma3", "minicpm-v", "llama3.2-vision", "moondream", "bakllava")
OLLAMA_RECOMMENDED = [
    {"id": "qwen3-vl:8b", "label": "Qwen3-VL 8B", "size_gb": 6.1, "note": "Best quality. Needs a 12 GB graphics card."},
    {"id": "qwen3-vl:4b", "label": "Qwen3-VL 4B", "size_gb": 3.3, "note": "For 8 GB graphics cards."},
]


class KeyCheckError(RuntimeError):
    pass


def _get(url: str, headers: dict, timeout: float = 20) -> requests.Response:
    try:
        return requests.get(url, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise KeyCheckError(f"Couldn't reach the server ({exc.__class__.__name__}). Check your internet connection.") from exc


def list_models(provider: str, key: str = "", settings_ai: dict | None = None) -> list[str]:
    """Models the key (or local server) can use. Raises KeyCheckError with a plain-language message."""
    ai = settings_ai or {}
    if provider == "mock":
        return ["mock"]
    if provider == "gemini":
        if not key:
            raise KeyCheckError("Paste your Gemini API key first.")
        resp = _get(f"{GEMINI_BASE}/models?pageSize=1000", {"x-goog-api-key": key})
        if resp.status_code == 400 and re.search(r"API_KEY_INVALID|API key not valid", resp.text):
            raise KeyCheckError("Google says this key isn't valid. Copy it again from AI Studio (it starts with AIza).")
        if resp.status_code == 403:
            raise KeyCheckError("This key can't use the Gemini API. Create a new key in Google AI Studio.")
        if resp.status_code == 429:
            raise KeyCheckError("Google is rate-limiting this key right now. Wait a minute and try again.")
        if resp.status_code != 200:
            raise KeyCheckError(f"Google answered with an error (HTTP {resp.status_code}). Try again in a minute.")
        return [m.get("name", "").removeprefix("models/") for m in resp.json().get("models", [])
                if "generateContent" in (m.get("supportedGenerationMethods") or [])]
    if provider == "anthropic":
        if not key:
            raise KeyCheckError("Paste your Anthropic API key first.")
        resp = _get(f"{ANTHROPIC_BASE}/models?limit=1000", {"x-api-key": key, "anthropic-version": "2023-06-01"})
        if resp.status_code in (401, 403):
            raise KeyCheckError("Anthropic says this key isn't valid.")
        if resp.status_code != 200:
            raise KeyCheckError(f"Anthropic answered with an error (HTTP {resp.status_code}).")
        return [m.get("id", "") for m in resp.json().get("data", [])]
    if provider == "openai":
        base = (ai.get("openai_base_url") or "https://api.openai.com/v1").rstrip("/")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        resp = _get(f"{base}/models", headers)
        if resp.status_code in (401, 403):
            raise KeyCheckError("The server says this key isn't valid.")
        if resp.status_code != 200:
            raise KeyCheckError(f"The server answered with an error (HTTP {resp.status_code}).")
        return [m.get("id", "") for m in resp.json().get("data", [])]
    if provider == "ollama":
        url = (ai.get("ollama_url") or "http://localhost:11434").rstrip("/")
        try:
            resp = requests.get(f"{url}/api/tags", timeout=4)
            return [m.get("name", "") for m in resp.json().get("models", [])]
        except (requests.RequestException, ValueError, AttributeError) as exc:
            raise KeyCheckError("Ollama isn't running on this computer.") from exc
    raise KeyCheckError(f"Unknown provider {provider!r}.")


def _gemini_rank(name: str) -> tuple | None:
    n = name.lower()
    if not n.startswith("gemini"):
        return None
    if any(bad in n for bad in ("lite", "image", "tts", "audio", "live", "embedding", "native", "computer-use",
                                 "robotics", "thinking-exp", "learnlm")):
        return None
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
    version = float(m.group(1)) if m else 0.0
    preview = "preview" in n or "exp" in n
    return ("flash" in n, version, not preview, not n.endswith("latest"), -len(n))


def pick_model(provider: str, models: list[str], current: str = "") -> str:
    """The configured model if available, else the provider default if available, else the best guess."""
    models = [m for m in models if m]
    if current and current in models:
        return current
    default = PROVIDER_DEFAULTS.get(provider, {}).get("model", "")
    if default and default in models:
        return default
    if not models:
        return current or default
    if provider == "gemini":
        ranked = sorted((r, m) for m in models if (r := _gemini_rank(m)) is not None)
        return ranked[-1][1] if ranked else models[0]
    if provider == "anthropic":
        sonnets = sorted(m for m in models if "sonnet" in m)
        return sonnets[-1] if sonnets else models[0]
    if provider == "ollama":
        for rec in OLLAMA_RECOMMENDED:
            if rec["id"] in models:
                return rec["id"]
        vision = [m for m in models if any(h in m.lower() for h in VISION_HINTS)]
        return vision[0] if vision else models[0]
    return models[0]


def is_vision_model(provider: str, model: str) -> bool:
    if provider != "ollama":
        return True
    return any(h in (model or "").lower() for h in VISION_HINTS)


def config_overrides(settings: dict) -> list[str]:
    """--set pairs for the app-wide AI and speech settings (they win over each collection's file)."""
    ai = settings.get("ai", {})
    provider = ai.get("provider") or "gemini"
    pairs = [f"ai.provider={provider}", f"ai.model={ai.get('model') or ''}",
             f"ai.synth_model={ai.get('synth_model') or ''}", f"ai.video_mode={ai.get('video_mode') or 'frames'}",
             f"synthesize.grounded_verification={'true' if ai.get('grounded_verification') else 'false'}"]
    if ai.get("ollama_url"):
        pairs.append(f"ai.ollama_url={ai['ollama_url']}")
    if ai.get("openai_base_url"):
        pairs.append(f"ai.openai_base_url={ai['openai_base_url']}")
    return pairs


def effective_config(base: Config, settings: dict) -> Config:
    base.apply_overrides(config_overrides(settings), source="app settings")
    return base
