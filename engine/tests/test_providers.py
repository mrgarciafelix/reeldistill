"""Provider request/response handling against a local fake HTTP server (no real API is contacted)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from reeldistill.config import AICfg
from reeldistill.providers import (AnthropicProvider, GeminiProvider, ImagePart, OllamaProvider, OpenAIProvider,
                                   ProviderError, QuotaExhausted)


class Fake:
    def __init__(self):
        self.queue: list[tuple[int, dict, dict]] = []
        self.requests: list[dict] = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                fake.requests.append({"path": self.path, "body": body, "headers": dict(self.headers)})
                status, payload, headers = fake.queue.pop(0)
                data = json.dumps(payload).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = _reply
            do_GET = _reply

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def push(self, status, payload, headers=None):
        self.queue.append((status, payload, headers or {}))


@pytest.fixture
def fake():
    f = Fake()
    yield f
    f.server.shutdown()


@pytest.fixture
def ai(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    monkeypatch.setattr("time.sleep", lambda s: None)  # no real backoff waits in tests
    c = AICfg()
    c.rpm = 0
    c.max_retries = 3
    return c


IMG = ImagePart(b"\xff\xd8fakejpeg", "image/jpeg", "Frame 1 @ 2.0s")


def gem_ok(text, finish="STOP"):
    return {"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}, {"text": text}]},
                            "finishReason": finish}], "usageMetadata": {"totalTokenCount": 10}}


def test_gemini_request_shape_retries_and_fallbacks(fake, ai, tmp_path):
    ai.gemini_base_url = fake.url + "/v1beta"
    p = GeminiProvider(ai, "gemini-test", tmp_path)
    fake.push(429, {"error": {"status": "RESOURCE_EXHAUSTED", "details": [{"retryDelay": "2s"}],
                              "message": "GenerateRequestsPerMinutePerProjectPerModel"}})
    fake.push(400, {"error": {"message": "Unknown name \"responseMimeType\": JSON mode is not supported"}})
    fake.push(200, gem_ok('{"claims": [1]}'))
    data, meta = p.generate_json(task="understand", system="SYS", prompt="PROMPT", images=[IMG])
    assert data == {"claims": [1]}
    first = fake.requests[0]
    assert first["path"] == "/v1beta/models/gemini-test:generateContent"
    assert first["headers"]["x-goog-api-key"] == "g-key"
    parts = first["body"]["contents"][0]["parts"]
    assert parts[0] == {"text": "[Frame 1 @ 2.0s]"} and "inlineData" in parts[1] and parts[-1] == {"text": "PROMPT"}
    assert first["body"]["systemInstruction"]["parts"][0]["text"] == "SYS"
    gen = first["body"]["generationConfig"]
    assert gen["responseMimeType"] == "application/json" and "temperature" not in gen
    assert "responseMimeType" not in fake.requests[2]["body"]["generationConfig"]  # dropped after the 400
    # cached: no new request
    n = len(fake.requests)
    assert p.generate_json(task="understand", system="SYS", prompt="PROMPT", images=[IMG])[0] == {"claims": [1]}
    assert len(fake.requests) == n and p.cache_hits == 1


def test_gemini_daily_quota_and_truncation(fake, ai, tmp_path):
    ai.gemini_base_url = fake.url
    p = GeminiProvider(ai, "m", tmp_path)
    fake.push(429, {"error": {"message": "Quota exceeded for metric GenerateRequestsPerDayPerProjectPerModel-FreeTier"}})
    with pytest.raises(QuotaExhausted):
        p.generate_json(task="t", system="s", prompt="p1")
    fake.push(200, gem_ok('{"a": ', finish="MAX_TOKENS"))
    fake.push(200, gem_ok('{"a": 1}'))
    data, _ = p.generate_json(task="t", system="s", prompt="p2")
    assert data == {"a": 1}
    assert fake.requests[-1]["body"]["generationConfig"]["maxOutputTokens"] == 2 * ai.max_output_tokens


def test_gemini_grounding_sources_and_json_repair(fake, ai, tmp_path):
    ai.gemini_base_url = fake.url
    p = GeminiProvider(ai, "m", tmp_path)
    resp = gem_ok("Here: {\"verdicts\": [}")  # broken JSON → repair round-trip
    resp["candidates"][0]["groundingMetadata"] = {"groundingChunks": [{"web": {"uri": "https://x", "title": "x.dev"}}]}
    fake.push(200, resp)
    fake.push(200, gem_ok('{"verdicts": []}'))
    data, meta = p.generate_json(task="verify", system="s", prompt="p", tools="google_search")
    assert data == {"verdicts": []} and meta["sources"] == [{"title": "x.dev", "uri": "https://x"}]
    assert fake.requests[0]["body"]["tools"] == [{"google_search": {}}]
    assert "responseMimeType" not in fake.requests[0]["body"]["generationConfig"]  # JSON mode off with tools


def test_openai_compatible_param_fallbacks(fake, ai, tmp_path):
    ai.openai_base_url = fake.url + "/v1"
    p = OpenAIProvider(ai, "gpt-x", tmp_path)
    fake.push(400, {"error": {"message": "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."}})
    fake.push(400, {"error": {"message": "response_format json_object is not supported for this model"}})
    fake.push(200, {"choices": [{"message": {"content": "```json\n{\"ok\": true}\n```"}, "finish_reason": "stop"}]})
    data, _ = p.generate_json(task="t", system="s", prompt="p", images=[IMG])
    assert data == {"ok": True}
    last = fake.requests[-1]["body"]
    assert "max_completion_tokens" in last and "max_tokens" not in last and "response_format" not in last
    content = last["messages"][1]["content"]
    assert content[0] == {"type": "text", "text": "[Frame 1 @ 2.0s]"}
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert fake.requests[0]["headers"]["Authorization"] == "Bearer o-key"


def test_ollama_shape_and_think_fallback(fake, ai, tmp_path):
    ai.ollama_url = fake.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    fake.push(400, {"error": "\"qwen3-vl:8b\" does not support thinking"})
    fake.push(200, {"message": {"content": "{\"x\": 2}"}, "done": True, "done_reason": "stop"})
    data, _ = p.generate_json(task="t", system="s", prompt="PROMPT", images=[IMG])
    assert data == {"x": 2}
    first, second = fake.requests[0]["body"], fake.requests[1]["body"]
    assert first["think"] is False and "think" not in second and second["format"] == "json"
    user = second["messages"][1]
    assert user["images"] and "Frame 1 @ 2.0s" in user["content"] and user["content"].endswith("PROMPT")
    assert second["options"]["num_ctx"] == ai.ollama_num_ctx
    fake.push(404, {"error": "model 'nope' not found"})
    with pytest.raises(ProviderError, match="ollama pull"):
        OllamaProvider(ai, "nope", tmp_path).generate_json(task="t", system="s", prompt="other")


def test_anthropic_shape(fake, ai, tmp_path, monkeypatch):
    monkeypatch.setattr(AnthropicProvider, "url", fake.url + "/v1/messages")
    p = AnthropicProvider(ai, "claude-x", tmp_path)
    fake.push(200, {"content": [{"type": "text", "text": "{\"y\": 3}"}], "stop_reason": "end_turn"})
    data, _ = p.generate_json(task="t", system="SYS", prompt="P", images=[IMG])
    assert data == {"y": 3}
    req = fake.requests[0]
    assert req["headers"]["x-api-key"] == "a-key" and req["headers"]["anthropic-version"] == "2023-06-01"
    body = req["body"]
    assert body["system"] == "SYS" and body["messages"][0]["content"][1]["type"] == "image"


def test_missing_key_message(ai, tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        GeminiProvider(ai, "m", tmp_path).generate_json(task="t", system="s", prompt="p")


def test_auth_failure_is_fatal(fake, ai, tmp_path):
    from reeldistill.providers import FatalProviderError
    ai.gemini_base_url = fake.url
    fake.push(403, {"error": {"message": "PERMISSION_DENIED"}})
    with pytest.raises(FatalProviderError):
        GeminiProvider(ai, "m", tmp_path).generate_json(task="t", system="s", prompt="p")
    fake.push(404, {"error": {"message": "models/zzz is not found"}})
    with pytest.raises(FatalProviderError, match="doctor --models"):
        GeminiProvider(ai, "zzz", tmp_path).generate_json(task="t", system="s", prompt="p")
    assert len(fake.requests) == 2  # no retries on fatal errors
