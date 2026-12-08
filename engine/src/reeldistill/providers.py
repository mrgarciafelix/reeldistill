"""AI provider layer: Gemini, Ollama, OpenAI-compatible, Anthropic (+ mock for tests).

Every provider exposes `generate_json(...)`, which adds a content-addressed response cache, rate limiting,
retries with backoff, tolerant JSON parsing and a one-shot JSON repair round-trip.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import random
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from . import control
from .config import PROVIDER_DEFAULTS, AICfg, Config
from .store import Workspace, read_json, write_json

log = logging.getLogger("reeldistill")

CACHE_SALT = "v1"
MAX_INLINE_VIDEO = 18 * 1024 * 1024


@dataclass
class ImagePart:
    data: bytes
    mime: str = "image/jpeg"
    label: str = ""

    @classmethod
    def from_file(cls, path: Path, label: str = "") -> "ImagePart":
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        return cls(path.read_bytes(), mime, label)

    @property
    def sha1(self) -> str:
        return hashlib.sha1(self.data).hexdigest()

    @property
    def b64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")


class ProviderError(RuntimeError):
    pass


class StopRun(ProviderError):
    """Errors that make every further call pointless: stop the run (finished work is cached)."""


class QuotaExhausted(StopRun):
    """Daily quota is gone: stop now, everything done so far is cached."""


class FatalProviderError(StopRun):
    """Bad or missing API key, unknown model, unreachable local server."""


class RetryableError(ProviderError):
    def __init__(self, msg: str, retry_after: float | None = None, max_attempts: int | None = None):
        super().__init__(msg)
        self.retry_after = retry_after
        self.max_attempts = max_attempts  # fewer attempts than usual for this kind of failure


class HTTPError(ProviderError):
    def __init__(self, status: int, text: str):
        super().__init__(f"HTTP {status}: {text[:600]}")
        self.status, self.text = status, text


class Truncated(ProviderError):
    pass


# ---------------------------------------------------------------------------
# JSON parsing
# ---------------------------------------------------------------------------

def parse_json_loose(text: str | None) -> Any:
    if not text or not text.strip():
        raise ValueError("empty response")
    s = text.strip().lstrip("﻿")
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S).strip()
    fence = re.search(r"```(?:json|JSON)?\s*(.*?)```", s, re.S)
    if fence:
        s = fence.group(1).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (s.find("{"), s.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON object in the response")
    start = min(starts)
    end = max(s.rfind("}"), s.rfind("]"))
    candidate = s[start : end + 1]
    last: Exception | None = None
    for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
        try:
            return json.loads(attempt)
        except json.JSONDecodeError as exc:
            last = exc
    raise ValueError(f"invalid JSON ({last})")


REPAIR_PROMPT = """The text below was supposed to be one valid JSON value but it failed to parse ({error}).
Return ONLY the corrected JSON, with the same content and structure. No comments, no code fences.

<<<
{text}
>>>"""


def _retry_after(resp: requests.Response, body_text: str) -> float | None:
    ra = resp.headers.get("Retry-After")
    if ra:
        try:
            return float(ra)
        except ValueError:
            pass
    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body_text)
    if m:
        return float(m.group(1)) + 1.0
    return None


def _is_daily_quota(text: str) -> bool:
    return bool(re.search(r"PerDay|per day|daily (limit|quota)|RequestsPerDay", text, re.I))


# ---------------------------------------------------------------------------
# Base provider
# ---------------------------------------------------------------------------

class Provider:
    name = "base"
    interleave_images = True
    supports_video = False

    def __init__(self, cfg: AICfg, model: str, cache_dir: Path):
        self.cfg = cfg
        self.model = model
        self.cache_dir = cache_dir
        rpm = cfg.rpm if cfg.rpm >= 0 else PROVIDER_DEFAULTS.get(self.name, {}).get("rpm", 0)
        self.min_interval = 60.0 / rpm if rpm and rpm > 0 else 0.0
        self._last = 0.0
        self.session = requests.Session()
        self.calls = 0
        self.cache_hits = 0
        self.dropped_params: set[str] = set()

    # -- public ---------------------------------------------------------------
    def generate_json(self, *, task: str, system: str, prompt: str, images: list[ImagePart] | tuple = (),
                      video: Path | None = None, tools: str | None = None, payload: Any = None,
                      use_cache: bool = True) -> tuple[Any, dict]:
        key = self._cache_key(task, system, prompt, images, video, tools)
        path = self.cache_dir / key[:2] / f"{key}.json"
        if use_cache:
            cached = read_json(path)
            if isinstance(cached, dict) and "json" in cached:
                self.cache_hits += 1
                return cached["json"], cached.get("meta", {})
        max_tokens = self.cfg.max_output_tokens
        while True:
            try:
                text, meta = self._with_retries(system, prompt, images, video, tools, payload, task, max_tokens)
                break
            except Truncated:
                if max_tokens >= 65536:
                    raise ProviderError(f"{task}: the model's answer was cut off even at the maximum output length.") from None
                max_tokens = min(65536, max_tokens * 2)
                log.warning("%s: answer truncated, retrying with max_output_tokens=%d", task, max_tokens)
        control.emit("ai_call", task=task, calls=self.calls, cache_hits=self.cache_hits)
        try:
            data = parse_json_loose(text)
        except ValueError as exc:
            log.warning("%s: model returned invalid JSON (%s); asking it to repair.", task, exc)
            fixed, _ = self._with_retries("You repair malformed JSON. Output JSON only.",
                                          REPAIR_PROMPT.format(error=exc, text=(text or "")[:60000]),
                                          (), None, None, None, task + ":repair", max_tokens)
            try:
                data = parse_json_loose(fixed)
            except ValueError as exc2:
                raise ProviderError(f"{task}: the model's output isn't valid JSON even after repair ({exc2}).") from None
        write_json(path, {"task": task, "provider": self.name, "model": self.model, "json": data, "meta": meta})
        return data, meta

    def list_models(self) -> list[str]:
        return []

    # -- internals ------------------------------------------------------------
    def _cache_key(self, task, system, prompt, images, video, tools) -> str:
        h = hashlib.sha256()
        for part in (CACHE_SALT, self.name, self.model, task, system, prompt, tools or ""):
            h.update(str(part).encode("utf-8"))
            h.update(b"\x00")
        for img in images:
            h.update(img.sha1.encode())
            h.update(img.label.encode("utf-8"))
        if video is not None:
            h.update(_file_hash(video).encode())
        return h.hexdigest()

    def _throttle(self) -> None:
        if self.min_interval:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                control.sleep(wait)
        self._last = time.monotonic()

    def _with_retries(self, system, prompt, images, video, tools, payload, task, max_tokens) -> tuple[str, dict]:
        attempts = max(0, int(self.cfg.max_retries)) + 1
        for attempt in range(attempts):
            control.check_stop()
            self._throttle()
            try:
                self.calls += 1
                return self._call(system=system, prompt=prompt, images=list(images), video=video, tools=tools,
                                  payload=payload, task=task, max_tokens=max_tokens)
            except RetryableError as exc:
                limit = min(attempts, exc.max_attempts or attempts)
                if attempt >= limit - 1:
                    raise ProviderError(f"{task}: giving up after {attempt + 1} attempts: {exc}") from exc
                delay = exc.retry_after if exc.retry_after else min(120.0, 2.0 * (2 ** attempt))
                delay += random.uniform(0, 1.5)
                log.warning("%s: %s — retrying in %.0fs", task, str(exc)[:160], delay)
                control.emit("retry", task=task, delay=round(delay), reason=str(exc)[:160])
                control.sleep(delay)
        raise ProviderError("unreachable")  # pragma: no cover

    def _post(self, url: str, *, headers: dict, body: dict) -> dict:
        try:
            resp = self.session.post(url, headers=headers, json=body, timeout=self.cfg.timeout)
        except requests.Timeout as exc:
            raise RetryableError(f"timeout: {exc}") from exc
        except requests.ConnectionError as exc:
            raise RetryableError(f"network error: {exc}") from exc
        text = resp.text or ""
        if resp.status_code in (408, 409, 429, 500, 502, 503, 504):
            if resp.status_code == 429 and _is_daily_quota(text):
                raise QuotaExhausted(
                    f"{self.name}: daily quota exhausted for {self.model}. Everything done so far is cached — "
                    "rerun the same command after the quota resets (Gemini: midnight Pacific time) "
                    "or switch model/provider in reeldistill.toml.")
            raise RetryableError(f"HTTP {resp.status_code}: {text[:300]}", _retry_after(resp, text))
        if resp.status_code in (401, 403):
            raise FatalProviderError(f"{self.name}: authentication failed (HTTP {resp.status_code}). Check your API key. "
                                     f"{text[:300]}")
        if resp.status_code >= 400:
            raise HTTPError(resp.status_code, text)
        try:
            return resp.json()
        except ValueError as exc:
            raise RetryableError(f"non-JSON response: {text[:200]}") from exc

    def _get(self, url: str, headers: dict | None = None) -> dict:
        resp = self.session.get(url, headers=headers or {}, timeout=30)
        if resp.status_code >= 400:
            raise HTTPError(resp.status_code, resp.text)
        return resp.json()

    def _call(self, **kw) -> tuple[str, dict]:  # pragma: no cover - abstract
        raise NotImplementedError

    @staticmethod
    def _label_list(images: list[ImagePart]) -> str:
        labels = [f"{i + 1}. {img.label or 'image'}" for i, img in enumerate(images)]
        return "Images attached, in this order:\n" + "\n".join(labels) + "\n\n" if labels else ""


def _file_hash(path: Path) -> str:
    st = path.stat()
    return f"{path.name}:{st.st_size}:{int(st.st_mtime)}"


def _key(env_name: str, provider: str) -> str:
    value = os.environ.get(env_name, "").strip()
    if not value:
        raise FatalProviderError(f"{provider}: set the {env_name} environment variable to your API key "
                            f"(or change [ai] provider in reeldistill.toml).")
    return value


# ---------------------------------------------------------------------------
# Gemini (REST, no SDK)
# ---------------------------------------------------------------------------

class GeminiProvider(Provider):
    name = "gemini"
    supports_video = True

    def __init__(self, cfg: AICfg, model: str, cache_dir: Path):
        super().__init__(cfg, model, cache_dir)
        self.base = cfg.gemini_base_url.rstrip("/")

    @property
    def headers(self) -> dict:
        key = os.environ.get(self.cfg.gemini_api_key_env, "").strip() or os.environ.get("GOOGLE_API_KEY", "").strip()
        if not key:
            key = _key(self.cfg.gemini_api_key_env, "Gemini")  # raises with a helpful message
        return {"x-goog-api-key": key, "Content-Type": "application/json"}

    def _call(self, *, system, prompt, images, video, tools, payload, task, max_tokens) -> tuple[str, dict]:
        parts: list[dict] = []
        for img in images:
            if img.label:
                parts.append({"text": f"[{img.label}]"})
            parts.append({"inlineData": {"mimeType": img.mime, "data": img.b64}})
        if video is not None:
            data = video.read_bytes()
            if len(data) <= MAX_INLINE_VIDEO:
                parts.append({"text": "[The full video]"})
                parts.append({"inlineData": {"mimeType": "video/mp4", "data": base64.b64encode(data).decode()}})
        parts.append({"text": prompt})
        gen: dict[str, Any] = {"maxOutputTokens": int(max_tokens)}
        if "responseMimeType" not in self.dropped_params and not tools:
            gen["responseMimeType"] = "application/json"
        if self.cfg.gemini_thinking_level and "thinkingConfig" not in self.dropped_params:
            gen["thinkingConfig"] = {"thinkingLevel": self.cfg.gemini_thinking_level}
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "systemInstruction": {"parts": [{"text": system}]},
            "generationConfig": gen,
        }
        if tools == "google_search":
            body["tools"] = [{"google_search": {}}]
        url = f"{self.base}/models/{self.model}:generateContent"
        try:
            data = self._post(url, headers=self.headers, body=body)
        except HTTPError as exc:
            msg = exc.text
            if exc.status == 404:
                raise FatalProviderError(f"Gemini model {self.model!r} not found. Run `reeldistill doctor --models` to "
                                         "list the models your key can use and set [ai] model.") from exc
            if exc.status == 400 and re.search(r"API_KEY_INVALID|API key not valid", msg):
                raise FatalProviderError(f"Gemini rejected the API key in {self.cfg.gemini_api_key_env}.") from exc
            if exc.status == 400 and re.search(r"response_?mime_?type|responseMimeType|JSON mode", msg, re.I) \
                    and "responseMimeType" not in self.dropped_params:
                self.dropped_params.add("responseMimeType")
                return self._call(system=system, prompt=prompt, images=images, video=video, tools=tools,
                                  payload=payload, task=task, max_tokens=max_tokens)
            if exc.status == 400 and re.search(r"thinking", msg, re.I) and "thinkingConfig" not in self.dropped_params:
                self.dropped_params.add("thinkingConfig")
                return self._call(system=system, prompt=prompt, images=images, video=video, tools=tools,
                                  payload=payload, task=task, max_tokens=max_tokens)
            raise
        feedback = data.get("promptFeedback") or {}
        cands = data.get("candidates") or []
        if not cands:
            raise ProviderError(f"Gemini returned no answer (blockReason={feedback.get('blockReason')}).")
        cand = cands[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", [])
                       if not p.get("thought"))
        finish = cand.get("finishReason", "")
        if finish == "MAX_TOKENS":
            raise Truncated(task)
        meta: dict[str, Any] = {"finish": finish, "usage": data.get("usageMetadata", {})}
        grounding = cand.get("groundingMetadata") or {}
        sources = []
        for ch in grounding.get("groundingChunks", []) or []:
            web = ch.get("web") or {}
            if web.get("uri"):
                sources.append({"title": web.get("title", ""), "uri": web["uri"]})
        if sources:
            meta["sources"] = sources
            meta["queries"] = grounding.get("webSearchQueries", [])
        return text, meta

    def list_models(self) -> list[str]:
        data = self._get(f"{self.base}/models?pageSize=1000", headers=self.headers)
        out = []
        for m in data.get("models", []):
            if "generateContent" in (m.get("supportedGenerationMethods") or []):
                out.append(m.get("name", "").removeprefix("models/"))
        return out


# ---------------------------------------------------------------------------
# Ollama (local)
# ---------------------------------------------------------------------------

class OllamaProvider(Provider):
    name = "ollama"
    interleave_images = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._device_checked = False

    def _call(self, *, system, prompt, images, video, tools, payload, task, max_tokens) -> tuple[str, dict]:
        user: dict[str, Any] = {"role": "user", "content": self._label_list(images) + prompt}
        if images:
            user["images"] = [img.b64 for img in images]
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, user],
            "stream": True,
            "options": {"num_ctx": int(self.cfg.ollama_num_ctx), "num_predict": int(max_tokens)},
        }
        if "format" not in self.dropped_params:
            body["format"] = "json"
        if "think" not in self.dropped_params:
            body["think"] = bool(self.cfg.ollama_think)
        if not self._device_checked:
            self._device_checked = True
            timer = threading.Timer(45.0, self._warn_if_on_processor)
            timer.daemon = True
            timer.start()
        url = self.cfg.ollama_url.rstrip("/") + "/api/chat"
        try:
            content, final = self._stream(url, body)
        except HTTPError as exc:
            if exc.status == 404 or re.search(r"model .*not found", exc.text, re.I):
                raise FatalProviderError(f"Ollama model {self.model!r} isn't installed: run `ollama pull {self.model}`.") from exc
            fallbacks = (("think", r"\bthink(ing)?\b"), ("format", r"\bformat\b.*(not supported|unsupported|invalid)"))
            for param, rx in fallbacks:
                if exc.status == 400 and re.search(rx, exc.text, re.I) and param not in self.dropped_params:
                    self.dropped_params.add(param)
                    return self._call(system=system, prompt=prompt, images=images, video=video, tools=tools,
                                      payload=payload, task=task, max_tokens=max_tokens)
            raise
        if final.get("done_reason") == "length":
            raise Truncated(task)
        return content, {"usage": {"prompt": final.get("prompt_eval_count"), "output": final.get("eval_count")}}

    def _stream(self, url: str, body: dict) -> tuple[str, dict]:
        """Ollama sends its answer piece by piece, so a slow computer is fine as long as pieces keep coming. Only a
        silence longer than ollama_timeout counts as a timeout (reading many frames on a processor can take minutes
        before the first piece). A model that went silent once usually does again, so that's retried only once."""
        wait = float(self.cfg.ollama_timeout)
        quiet = f"timeout: the local AI model sent nothing for {wait / 60:.0f} minutes"
        try:
            resp = self.session.post(url, json=body, stream=True, timeout=(15, wait))
        except requests.Timeout as exc:
            raise RetryableError(quiet, max_attempts=2) from exc
        except requests.ConnectionError as exc:
            raise FatalProviderError(f"Can't reach Ollama at {self.cfg.ollama_url}. Is it running (`ollama serve`)?") from exc
        with resp:
            if resp.status_code >= 400:
                text = resp.text or ""
                if resp.status_code in (408, 429, 500, 502, 503, 504):
                    raise RetryableError(f"HTTP {resp.status_code}: {text[:300]}")
                raise HTTPError(resp.status_code, text)
            parts: list[str] = []
            final: dict = {}
            try:
                for raw in resp.iter_lines():
                    control.check_stop()
                    if not raw:
                        continue
                    try:
                        chunk = json.loads(raw)
                    except ValueError:
                        continue
                    if chunk.get("error"):
                        raise RetryableError(f"Ollama: {str(chunk['error'])[:300]}")
                    piece = (chunk.get("message") or {}).get("content")
                    if piece:
                        parts.append(piece)
                    if chunk.get("done"):
                        final = chunk
                        break
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
                raise RetryableError(quiet, max_attempts=2) from exc
        if not final:
            raise RetryableError("Ollama stopped before finishing its answer")
        return "".join(parts), final

    def _warn_if_on_processor(self) -> None:
        """Without a graphics card, Ollama is several times slower: say so once, with what to do about it."""
        try:
            resp = requests.get(self.cfg.ollama_url.rstrip("/") + "/api/ps", timeout=10)
            models = resp.json().get("models", [])
        except Exception:
            return
        names = {self.model, self.model + ":latest"}
        for m in models:
            if m.get("name") in names or m.get("model") in names:
                if not m.get("size_vram"):
                    log.warning("Ollama is running %s on the processor only (no graphics card memory), so each reel "
                                "can take several minutes. Gemini (free) is much faster: Settings → AI.", self.model)
                return

    def list_models(self) -> list[str]:
        data = self._get(self.cfg.ollama_url.rstrip("/") + "/api/tags")
        return [m.get("name", "") for m in data.get("models", [])]


# ---------------------------------------------------------------------------
# OpenAI-compatible (OpenAI, Groq, OpenRouter, LM Studio, vLLM…)
# ---------------------------------------------------------------------------

class OpenAIProvider(Provider):
    name = "openai"

    @property
    def headers(self) -> dict:
        key = os.environ.get(self.cfg.openai_api_key_env, "").strip()
        local = re.search(r"localhost|127\.0\.0\.1|0\.0\.0\.0", self.cfg.openai_base_url)
        if not key and not local:
            key = _key(self.cfg.openai_api_key_env, "OpenAI-compatible server")
        h = {"Content-Type": "application/json"}
        if key:
            h["Authorization"] = f"Bearer {key}"
        return h

    def _call(self, *, system, prompt, images, video, tools, payload, task, max_tokens) -> tuple[str, dict]:
        if images:
            content: Any = []
            for img in images:
                if img.label:
                    content.append({"type": "text", "text": f"[{img.label}]"})
                content.append({"type": "image_url", "image_url": {"url": f"data:{img.mime};base64,{img.b64}"}})
            content.append({"type": "text", "text": prompt})
        else:
            content = prompt
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
        }
        tok_key = "max_completion_tokens" if "max_tokens" in self.dropped_params else "max_tokens"
        body[tok_key] = int(max_tokens)
        if "response_format" not in self.dropped_params:
            body["response_format"] = {"type": "json_object"}
        url = self.cfg.openai_base_url.rstrip("/") + "/chat/completions"
        try:
            data = self._post(url, headers=self.headers, body=body)
        except HTTPError as exc:
            if exc.status == 404:
                raise FatalProviderError(f"Model {self.model!r} not found at {self.cfg.openai_base_url}.") from exc
            if exc.status == 400:
                for param in ("response_format", "max_tokens"):
                    if param in exc.text and param not in self.dropped_params:
                        self.dropped_params.add(param)
                        return self._call(system=system, prompt=prompt, images=images, video=video, tools=tools,
                                          payload=payload, task=task, max_tokens=max_tokens)
            raise
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            raise Truncated(task)
        return (choice.get("message") or {}).get("content") or "", {"usage": data.get("usage", {})}

    def list_models(self) -> list[str]:
        data = self._get(self.cfg.openai_base_url.rstrip("/") + "/models", headers=self.headers)
        return [m.get("id", "") for m in data.get("data", [])]


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------

class AnthropicProvider(Provider):
    name = "anthropic"
    url = "https://api.anthropic.com/v1/messages"

    def _call(self, *, system, prompt, images, video, tools, payload, task, max_tokens) -> tuple[str, dict]:
        content: list[dict] = []
        for img in images:
            if img.label:
                content.append({"type": "text", "text": f"[{img.label}]"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": img.mime, "data": img.b64}})
        content.append({"type": "text", "text": prompt})
        limit = int(max_tokens) if "max_tokens_big" not in self.dropped_params else min(int(max_tokens), 8192)
        body = {"model": self.model, "max_tokens": limit, "system": system,
                "messages": [{"role": "user", "content": content}]}
        headers = {"x-api-key": _key(self.cfg.anthropic_api_key_env, "Anthropic"),
                   "anthropic-version": "2023-06-01", "content-type": "application/json"}
        try:
            data = self._post(self.url, headers=headers, body=body)
        except HTTPError as exc:
            if exc.status == 400 and "max_tokens" in exc.text and "max_tokens_big" not in self.dropped_params:
                self.dropped_params.add("max_tokens_big")
                return self._call(system=system, prompt=prompt, images=images, video=video, tools=tools,
                                  payload=payload, task=task, max_tokens=max_tokens)
            if exc.status == 529:
                raise RetryableError("Anthropic overloaded") from exc
            if exc.status == 404:
                raise FatalProviderError(f"Anthropic model {self.model!r} not found.") from exc
            raise
        if data.get("stop_reason") == "max_tokens":
            raise Truncated(task)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        return text, {"usage": data.get("usage", {})}

    def list_models(self) -> list[str]:
        headers = {"x-api-key": _key(self.cfg.anthropic_api_key_env, "Anthropic"), "anthropic-version": "2023-06-01"}
        data = self._get(self.url.rsplit("/messages", 1)[0] + "/models?limit=1000", headers=headers)
        return [m.get("id", "") for m in data.get("data", [])]


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def make_provider(cfg: Config, ws: Workspace, purpose: str = "understand") -> Provider:
    name = (cfg.ai.provider or "gemini").lower()
    if name == "mock":
        from .mock import MockProvider
        cls: type[Provider] = MockProvider
    else:
        classes = {"gemini": GeminiProvider, "ollama": OllamaProvider, "openai": OpenAIProvider,
                   "anthropic": AnthropicProvider}
        if name not in classes:
            raise ProviderError(f"Unknown provider {name!r}. Use gemini, ollama, openai, anthropic or mock.")
        cls = classes[name]
    model = cfg.ai.model
    if purpose == "synth" and cfg.ai.synth_model:
        model = cfg.ai.synth_model
    model = model or PROVIDER_DEFAULTS.get(name, {}).get("model", "")
    if not model:
        raise ProviderError(f"Set [ai] model for provider {name!r} in reeldistill.toml.")
    return cls(cfg.ai, model, ws.cache_dir / "llm")
