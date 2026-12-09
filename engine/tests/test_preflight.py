"""The "Check everything" step: each check on its own, and the whole thing as a job of the app."""

import sys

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


def test_nvidia_smi_output_is_read(monkeypatch):
    import subprocess
    from types import SimpleNamespace

    monkeypatch.setattr(preflight.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    out = "NVIDIA GeForce RTX 4060 Laptop GPU, 8188, [N/A], 572.16\nNVIDIA GeForce RTX 3060, 12288, 1024, 566.36\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=out, returncode=0))
    cards = preflight.nvidia_cards()
    assert cards == [{"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "memory_gb": 8.0, "used_gb": 0.0, "driver": "572.16"},
                     {"name": "NVIDIA GeForce RTX 3060", "memory_gb": 12.0, "used_gb": 1.0, "driver": "566.36"}]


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

    # An NVIDIA card on Windows without NVIDIA's cuBLAS: say what the card would gain, and where to get it.
    from types import SimpleNamespace

    from reeldistill import asr

    cfg.extract.asr_device = "auto"
    cfg.extract.asr_cuda_dir = str(tmp_path / "models" / "cuda")
    monkeypatch.setattr(asr, "gpu_ready", lambda: (False, asr.NEEDS_CUBLAS))
    monkeypatch.setattr(preflight, "nvidia_cards", lambda: [{"name": "NVIDIA GeForce RTX 3060", "memory_gb": 12.0,
                                                             "used_gb": 1.0, "driver": "566.36"}])
    monkeypatch.setattr(preflight, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    card = preflight.check_speech(cfg, ws)
    assert card["status"] == "warning" and card["action"] == "setup_speech"
    assert "cuBLAS" in card["detail"] and "RTX 3060 can run speech several times faster" in card["fix"]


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


def test_a_check_that_crashes_the_process_still_gets_an_answer(client, monkeypatch):  # noqa: F811
    from reeldistill.server import jobs, service

    def crashing(mgr, job, root, commands, overrides, env):
        plan = [{"id": i, "label": i.title()} for i in ("tools", "speech", "ai")]
        jobs.handle_event(mgr, job, {"type": "preflight_start", "checks": plan})
        jobs.handle_event(mgr, job, {"type": "check", "check": {"id": "tools", "label": "Tools", "status": "ok",
                                                                "detail": "fine", "fix": "", "action": "none"}})
        jobs.handle_event(mgr, job, {"type": "check", "check": {"id": "speech", "label": "Speech", "status": "running",
                                                                "detail": "", "fix": "", "action": "none"}})
        job.status = "failed"
        return 3221225477  # what Windows reports for a crash in a native library

    monkeypatch.setattr(service, "run_commands", crashing)
    created = client.post("/api/collections", json={"name": "Crash", "source": {"kind": "samples"}}).json()
    job = client.post(f"/api/collections/{created['collection']['id']}/preflight").json()
    job = wait_job(client, job["id"])
    checks = {c["id"]: c for c in job["result"]["checks"]}
    assert checks["tools"]["status"] == "ok"
    assert checks["speech"]["status"] == "error" and "3221225477" in checks["speech"]["detail"]
    assert checks["ai"]["status"] == "skipped"
    assert job["status"] == "failed" and job["message"].startswith("The checks stopped early")
