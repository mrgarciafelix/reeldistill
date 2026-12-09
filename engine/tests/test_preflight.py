"""The "Check everything" step: each check on its own, and the whole thing as a job of the app."""

import shutil
import wave
from pathlib import Path

import pytest

from reeldistill import preflight
from reeldistill.config import Config
from reeldistill.store import Workspace
from test_providers import DONE, StreamingOllama, piece
from test_server import client, wait_job  # noqa: F401  (the app fixture)

GB = 1024 ** 3


@pytest.fixture
def ws(tmp_path):
    w = Workspace(tmp_path / "ws")
    w.ensure()
    return w


def test_disk_and_graphics_card(ws, monkeypatch):
    disk = preflight.check_disk(ws)
    assert disk["status"] in ("ok", "warning") and "GB free" in disk["detail"]
    monkeypatch.setattr(preflight, "nvidia_cards", lambda: [])
    assert preflight.check_gpu()["status"] == "info"
    monkeypatch.setattr(preflight, "nvidia_cards",
                        lambda: [{"name": "NVIDIA GeForce RTX 3060", "memory_gb": 12.0, "used_gb": 0.8, "driver": "566.36"}])
    gpu = preflight.check_gpu()
    assert gpu["status"] == "ok" and "RTX 3060 with 12 GB" in gpu["detail"]


def test_instagram_is_skipped_when_the_collection_does_not_use_it():
    assert preflight.check_instagram(Config(), "")["status"] == "skipped"


def test_speech_says_what_to_do(ws, tmp_path, monkeypatch):
    faster_whisper = pytest.importorskip("faster_whisper")
    from test_speech import FakeWhisper, downloaded_model

    cfg = Config()
    cfg.extract.asr_models_dir = str(tmp_path / "models")
    cfg.extract.asr_model = "turbo"
    missing = preflight.check_speech(cfg, ws)
    assert missing["status"] == "error" and missing["action"] == "setup_speech" and "Most accurate" in missing["detail"]

    FakeWhisper.loads, FakeWhisper.calls = [], []
    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    downloaded_model(tmp_path / "models", "small")
    cfg.extract.asr_model = "small"
    cfg.extract.asr_device = "cpu"
    small = preflight.check_speech(cfg, ws)
    assert small["status"] == "warning" and small["action"] == "setup_speech" and "Most accurate" in small["fix"]
    assert "on the processor" in small["detail"] and small["device"] == "cpu"
    downloaded_model(tmp_path / "models", "turbo")
    cfg.extract.asr_model = "turbo"
    assert preflight.check_speech(cfg, ws)["status"] == "ok"


def test_ai_with_ollama_loads_like_a_reel_and_measures_fit_and_speed(ws, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    o = StreamingOllama()
    try:
        o.ps = {"models": [{"name": "qwen3-vl:8b", "model": "qwen3-vl:8b", "size": 8 * GB, "size_vram": 4 * GB}]}
        done = dict(DONE, eval_count=200, eval_duration=10 * 10**9, prompt_eval_count=600,
                    prompt_eval_duration=3 * 10**9, load_duration=5 * 10**9)
        answer = '{"ok": true, "background_color": "Red", "words": ["a", "b", "c", "d", "e"]}'
        o.replies.append([(0, piece(answer)), (0, done)])
        cfg = Config()
        cfg.ai.provider, cfg.ai.model, cfg.ai.ollama_url = "ollama", "qwen3-vl:8b", o.url
        ai, speed = preflight.check_ai(cfg, ws)
        assert ai["status"] == "ok" and "saw the test image correctly" in ai["detail"]
        req = o.requests[-1]
        assert req["options"]["num_ctx"] == 12288 and len(req["messages"][1]["images"]) == 1  # sized like a reel
        assert speed["status"] == "warning" and speed["action"] == "choose_model"
        assert "50% on the graphics card" in speed["detail"] and "qwen3-vl:4b" in speed["fix"]
        assert "20 tokens a second" in speed["detail"] and "about 2 minutes" in speed["detail"]

        # Not running: say so, with the button that starts it.
        o.server.shutdown()
        o.server.server_close()
        down = preflight.check_ai(cfg, ws)
        assert down[0]["status"] == "error" and down[0]["action"] == "start_ollama"
    finally:
        o.server.server_close()


def test_ai_that_does_not_see_the_image_is_a_warning(ws, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    o = StreamingOllama()
    try:
        o.ps = {"models": [{"name": "llama3:8b", "model": "llama3:8b", "size": 5 * GB, "size_vram": 5 * GB}]}
        o.replies.append([(0, piece('{"ok": true, "background_color": "unknown"}')), (0, DONE)])
        cfg = Config()
        cfg.ai.provider, cfg.ai.model, cfg.ai.ollama_url = "ollama", "llama3:8b", o.url
        ai, speed = preflight.check_ai(cfg, ws)
        assert ai["status"] == "warning" and ai["action"] == "choose_model" and "unknown" in ai["detail"]
        assert speed["status"] == "ok" and "entirely on the graphics card" in speed["detail"]
    finally:
        o.server.shutdown()
        o.server.server_close()


def test_the_app_runs_every_check_as_a_job(client):  # noqa: F811
    client.put("/api/ai", json={"provider": "mock"})
    created = client.post("/api/collections", json={"name": "Checks", "source": {"kind": "samples"}}).json()
    cid = created["collection"]["id"]
    job = client.post(f"/api/collections/{cid}/preflight").json()
    assert job["kind"] == "preflight"
    job = wait_job(client, job["id"], timeout=180)
    checks = {c["id"]: c for c in job["result"]["checks"]}
    assert list(checks) == ["tools", "disk", "gpu", "instagram", "speech", "ai"], job["log"][-20:]
    assert all(c["status"] not in ("pending", "running") for c in checks.values())
    assert checks["instagram"]["status"] == "skipped"
    assert checks["speech"]["status"] == "error" and checks["speech"]["action"] == "setup_speech"  # not downloaded
    assert checks["ai"]["status"] == "ok", checks["ai"]
    assert job["status"] == "done" and job["result"]["ok"] is False
    assert job["message"].startswith("1 thing to fix before running: Speech recognition")
