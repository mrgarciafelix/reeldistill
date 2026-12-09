"""Provider request/response handling against a local fake HTTP server (no real API is contacted)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from reeldistill.config import AICfg
from reeldistill.providers import (AnthropicProvider, GeminiProvider, ImagePart, OllamaProvider, OpenAIProvider,
                                   ProviderError, QuotaExhausted, looping, ollama_placement, salvage_json, smaller_model)
from reeldistill.understand import normalize_card, usable_card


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
    # A small request asks for a small context (memory on the graphics card) and a reel-sized answer budget.
    assert second["options"] == {"num_ctx": 8192, "num_predict": 4096}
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


class StreamingOllama:
    """Enough of Ollama for the streaming chat: replies are lists of (delay_seconds, chunk) lines, or (status, body)."""

    def __init__(self):
        self.replies: list = []
        self.requests: list[dict] = []
        self.ps: dict = {"models": []}
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                data = json.dumps(fake.ps).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                fake.requests.append(json.loads(self.rfile.read(n) or b"{}"))
                reply = fake.replies.pop(0)
                if isinstance(reply, tuple):
                    status, body = reply
                    data = json.dumps(body).encode()
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    for delay, chunk in reply:
                        threading.Event().wait(delay)  # a real pause: the ai fixture turns time.sleep off
                        line = json.dumps(chunk).encode() + b"\n"
                        self.wfile.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def piece(text):
    return {"message": {"role": "assistant", "content": text}, "done": False}


DONE = {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop",
        "prompt_eval_count": 1200, "eval_count": 40}


@pytest.fixture
def ollama():
    o = StreamingOllama()
    yield o
    o.server.shutdown()


def test_ollama_streams_a_slow_answer_without_timing_out(ollama, ai, tmp_path):
    """A slow computer: the whole answer takes longer than the silence limit, but pieces keep coming."""
    ai.ollama_url = ollama.url
    ai.ollama_timeout = 1.2  # each pause is well under it (a busy CI runner adds its own delays), all of them are over
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    p._device_checked = True
    ollama.replies.append([(0.35, piece('{"x"')), (0.35, piece(": ")), (0.35, piece("1")), (0.35, piece("}")),
                           (0.35, DONE)])
    data, meta = p.generate_json(task="t", system="s", prompt="P", images=[IMG])
    assert data == {"x": 1} and meta["usage"] == {"prompt": 1200, "output": 40}
    body = ollama.requests[0]
    assert body["stream"] is True and body["think"] is False
    assert body["messages"][1]["images"] and body["messages"][1]["content"].endswith("P")


def test_ollama_silence_is_retried_once_then_reported(ollama, ai, tmp_path):
    ai.ollama_url = ollama.url
    ai.ollama_timeout = 0.5
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    p._device_checked = True
    ollama.replies.append([(1.5, piece("{}")), (0, DONE)])
    ollama.replies.append([(1.5, piece("{}")), (0, DONE)])
    with pytest.raises(ProviderError, match=r"giving up after 2 attempts: timeout: the local AI model sent nothing"):
        p.generate_json(task="t", system="s", prompt="P2")
    assert len(ollama.requests) == 2  # not the usual max_retries + 1


def test_ollama_errors_while_streaming_and_missing_model(ollama, ai, tmp_path):
    ai.ollama_url = ollama.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    p._device_checked = True
    ollama.replies.append([(0, piece("{")), (0, {"error": "out of memory"})])
    ollama.replies.append([(0, piece('{"ok": true}')), (0, DONE)])
    data, _ = p.generate_json(task="t", system="s", prompt="P3")
    assert data == {"ok": True} and len(ollama.requests) == 2
    ollama.replies.append((400, {"error": "\"qwen3-vl:8b\" does not support thinking"}))
    ollama.replies.append([(0, piece('{"y": 2}')), (0, DONE)])
    data, _ = p.generate_json(task="t", system="s", prompt="P4")
    assert data == {"y": 2} and "think" not in ollama.requests[-1]
    ollama.replies.append((404, {"error": "model 'nope' not found"}))
    with pytest.raises(ProviderError, match="ollama pull"):
        OllamaProvider(ai, "nope", tmp_path).generate_json(task="t", system="s", prompt="P5")


def test_ollama_asks_for_the_context_each_request_needs(ollama, ai, tmp_path):
    ai.ollama_url = ollama.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    # A reel with lots of text and 6 frames: more context, in steps of 4096, never more than ollama_num_ctx.
    ollama.replies.append([(0, piece('{"a": 1}')), (0, DONE)])
    p.generate_json(task="understand", system="s" * 300, prompt="word " * 6000, images=[IMG] * 6)
    ctx = ollama.requests[-1]["options"]["num_ctx"]
    assert ctx % 4096 == 0 and 16384 <= ctx <= 24576
    # A smaller request keeps the context (Ollama would reload the model for a different size)...
    ollama.replies.append([(0, piece('{"s": 1}')), (0, DONE)])
    p.generate_json(task="understand", system="s", prompt="short")
    assert ollama.requests[-1]["options"]["num_ctx"] == ctx
    # ...and a larger one grows it, up to ollama_num_ctx.
    ollama.replies.append([(0, piece('{"b": 2}')), (0, DONE)])
    p.generate_json(task="synthesize", system="s", prompt="word " * 60000)
    assert ollama.requests[-1]["options"]["num_ctx"] == ai.ollama_num_ctx == 32768
    # An answer cut off at its budget is asked again with twice the budget, and the context grows with it.
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    cut = dict(DONE, done_reason="length")
    ollama.replies.append([(0, piece('{"c": ')), (0, cut)])
    ollama.replies.append([(0, piece('{"c": 3}')), (0, DONE)])
    data, _ = p.generate_json(task="understand", system="s", prompt="brief")
    assert data == {"c": 3}
    first, second = ollama.requests[-2]["options"], ollama.requests[-1]["options"]
    assert (first["num_predict"], second["num_predict"]) == (4096, 8192)
    assert second["num_ctx"] > first["num_ctx"]


def test_smaller_model_suggestions():
    assert smaller_model("qwen3-vl:8b") == "qwen3-vl:4b"
    assert smaller_model("qwen3-vl:30b") == "qwen3-vl:8b"
    assert smaller_model("gemma3:27b") == "gemma3:12b"
    assert smaller_model("qwen3-vl:8b-instruct-q4_K_M") == "qwen3-vl:4b-instruct-q4_K_M"
    assert smaller_model("qwen3-vl:2b") == ""
    assert smaller_model("some-model:7b") == ""
    assert smaller_model("llava") == ""


def test_ollama_warns_when_the_model_only_partly_fits_the_graphics_card(ollama, ai, tmp_path, caplog):
    ai.ollama_url = ollama.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    ollama.ps = {"models": [{"name": "qwen3-vl:8b", "size": 10_000_000_000, "size_vram": 4_500_000_000,
                             "context_length": 32768}]}
    assert ollama_placement(ollama.url, "qwen3-vl:8b") == {"size": 10_000_000_000, "size_vram": 4_500_000_000,
                                                           "gpu_share": 0.45, "context": 32768}
    assert ollama_placement(ollama.url, "other:1b") is None
    with caplog.at_level("WARNING", logger="reeldistill"):
        p._warn_if_on_processor()
    assert "Only 45% of qwen3-vl:8b fits" in caplog.text and "qwen3-vl:4b" in caplog.text


def test_ollama_warns_once_when_running_on_the_processor(ollama, ai, tmp_path, caplog):
    ai.ollama_url = ollama.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    ollama.ps = {"models": [{"name": "qwen3-vl:8b", "model": "qwen3-vl:8b", "size": 9_000_000_000, "size_vram": 0}]}
    with caplog.at_level("WARNING", logger="reeldistill"):
        p._warn_if_on_processor()
    assert "on the processor only" in caplog.text
    caplog.clear()
    ollama.ps = {"models": [{"name": "qwen3-vl:8b", "size": 9_000_000_000, "size_vram": 9_000_000_000}]}
    with caplog.at_level("WARNING", logger="reeldistill"):
        p._warn_if_on_processor()
    assert "processor" not in caplog.text


# ---------------------------------------------------------------------------
# a model stuck in a loop
# ---------------------------------------------------------------------------

GOOD_CARD = json.dumps({
    "language": "en", "summary": "Make web apps feel fast.", "topics": ["ux", "performance"], "has_knowledge": True,
    "claims": [{"kind": "do", "statement": f"In web apps, do thing number {i} to feel faster", "conditions": "",
                "rationale": "", "evidence": [{"modality": "audio", "t": 1.5 * i, "quote": "do it"}],
                "absolutist": False, "code": ".a { color: red; }\n.b { color: red; }\n.c { color: red; }"}
               for i in range(13)],
    "code_snippets": [{"language": "css", "label": "good", "code": "div {\n  margin: 0;\n}\n" * 3, "t": 3.0}],
    "tools_mentioned": [], "promo": {"is_promotional": False, "signals": []},
    "style": {"clickbait_hook": False, "shows_evidence": True}, "notes": ""}, indent=2)


def test_looping_spots_stuck_models_but_not_normal_answers():
    for cut in range(400, len(GOOD_CARD) + 1, 400):  # checked as it streams in
        assert looping(GOOD_CARD[:cut]) == "", cut
    assert "blank space" in looping(GOOD_CARD[:900] + "\n" * 150 + " " * 100)
    assert "in a row" in looping(GOOD_CARD[:900] + '{"kind": "do"}, ' * 60)
    assert "in a row" in looping('{"code": "' + "!" * 700)
    same = '{"kind": "do", "statement": "In CSS, use concentric radii for nested corners", "evidence": []}, '
    assert "same claim 3 times" in looping('{"claims": [' + same + '{"kind": "dont"}, ' + same + same)


def test_salvage_keeps_the_complete_claims_of_a_broken_answer():
    broken = GOOD_CARD[: GOOD_CARD.index("thing number 7")]
    data = salvage_json(broken)
    assert [c["statement"][-25:] for c in data["claims"]][-1].endswith("number 6 to feel faster")
    assert len(data["claims"]) == 7 and data["summary"] == "Make web apps feel fast."
    assert salvage_json(GOOD_CARD + "\n" * 400)["claims"][12]["statement"].endswith("12 to feel faster")
    assert salvage_json('{"summary": "only a summary so f') is None or not usable_card(salvage_json('{"summary": "s", "x'))
    assert not usable_card({"summary": "s"}) and usable_card({"claims": ["x"]}) and usable_card({"has_knowledge": False})
    repeated = {"claims": [{"statement": "Use keys"}, {"statement": "use keys"}, {"statement": "Use ids"}]}
    assert [c["statement"] for c in normalize_card(repeated, "r")["claims"]] == ["Use keys", "Use ids"]


def stuck(piece_text, n=400):
    return [(0, piece(GOOD_CARD[:700]))] + [(0, piece(piece_text))] * n + [(0, DONE)]


def test_ollama_stops_a_looping_answer_early_and_keeps_its_complete_part(ollama, ai, tmp_path):
    ai.ollama_url = ollama.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    p._device_checked = True
    ollama.replies.append(stuck('{"kind": "do"}, '))
    data, meta = p.generate_json(task="understand", system="s", prompt="loop-1", partial_ok=usable_card)
    assert meta["partial"].startswith("the same") and data["summary"] == "Make web apps feel fast."
    assert len(data["claims"]) >= 1 and len(ollama.requests) == 1  # no bigger budget, no second request
    # Not cached: redoing the reel asks again.
    ollama.replies.append([(0, piece('{"claims": [{"statement": "fine"}]}')), (0, DONE)])
    assert p.generate_json(task="understand", system="s", prompt="loop-1")[0] == {"claims": [{"statement": "fine"}]}


def test_ollama_asks_once_more_with_anti_repeat_settings_then_gives_up(ollama, ai, tmp_path):
    ai.ollama_url = ollama.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    p._device_checked = True
    # Blank space before any claim: nothing worth keeping, so ask again, in plain-text mode with repeat penalties.
    ollama.replies.append([(0, piece('{"summary": "s", ')), *[(0, piece("\n"))] * 400, (0, DONE)])
    ollama.replies.append([(0, piece('{"claims": [{"statement": "ok now"}]}')), (0, DONE)])
    data, _ = p.generate_json(task="understand", system="s", prompt="loop-2", partial_ok=usable_card)
    assert data == {"claims": [{"statement": "ok now"}]}
    retry = ollama.requests[-1]
    assert "format" not in retry and retry["options"]["repeat_penalty"] > 1 and retry["options"]["num_predict"] == 4096
    # The next request is back to normal settings.
    ollama.replies.append([(0, piece('{"a": 1}')), (0, DONE)])
    p.generate_json(task="understand", system="s", prompt="next")
    assert ollama.requests[-1]["format"] == "json" and "repeat_penalty" not in ollama.requests[-1]["options"]
    # Stuck twice: skipped for now, with a plain reason.
    ollama.replies.append(stuck('{"kind": "do"}, '))
    ollama.replies.append(stuck('{"kind": "dont"}, '))
    with pytest.raises(ProviderError, match="stuck repeating itself twice"):
        p.generate_json(task="assign", system="s", prompt="loop-3")


def test_a_local_model_gets_one_bigger_budget_not_four(ollama, ai, tmp_path):
    ai.ollama_url = ollama.url
    p = OllamaProvider(ai, "qwen3-vl:8b", tmp_path)
    p._device_checked = True
    cut = dict(DONE, done_reason="length")
    long_start = GOOD_CARD[: GOOD_CARD.index("thing number 9")]
    ollama.replies.append([(0, piece(long_start)), (0, cut)])
    ollama.replies.append([(0, piece(long_start)), (0, cut)])
    data, meta = p.generate_json(task="understand", system="s", prompt="long", partial_ok=usable_card)
    assert [r["options"]["num_predict"] for r in ollama.requests] == [4096, 8192]
    assert meta["partial"] == "cut off at 8192 tokens" and len(data["claims"]) == 9
    ollama.replies.append([(0, piece('{"x": ')), (0, cut)])
    ollama.replies.append([(0, piece('{"x": ')), (0, cut)])
    with pytest.raises(ProviderError, match="even after a bigger try"):
        p.generate_json(task="consolidate", system="s", prompt="long-2")
    assert len(ollama.requests) == 4
