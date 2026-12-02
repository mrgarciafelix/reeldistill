"""The local API behind the desktop app: auth, setup, a full run on the sample reels (mock AI), handbook, reviews."""

import shutil
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from reeldistill.server.app import create_app  # noqa: E402
from reeldistill.server.appdata import AppData  # noqa: E402
from reeldistill.server.service import Service  # noqa: E402

TOKEN = "test-token"
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("REELDISTILL_KEYSTORE", "file")
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    appdata = AppData(tmp_path / "data", models_dir=tmp_path / "models", library_dir=tmp_path / "library")
    service = Service(appdata)
    app = create_app(service, TOKEN)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        c.service = service
        yield c


def wait_job(client, job_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.3)
    raise AssertionError(f"job {job_id} didn't finish: {job}")


def test_auth_and_host(client):
    assert client.get("/api/health").json()["ok"] is True
    assert client.get("/api/setup", headers={"Authorization": ""}).status_code == 401
    assert client.get("/api/setup", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get(f"/api/setup?token={TOKEN}", headers={"Authorization": ""}).status_code == 200
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 403


def test_setup_status_and_ai_settings(client):
    st = client.get("/api/setup").json()
    assert st["ai"]["provider"] == "gemini" and st["ai"]["ready"] is False
    assert {t["id"] for t in st["tools"]} >= {"ffmpeg", "ffprobe", "gallery-dl", "faster-whisper", "ocr"}
    assert st["speech"]["model"] == "small" and st["speech"]["downloaded"] is False
    assert client.put("/api/ai", json={"provider": "mock"}).json()["ready"] is True
    assert client.put("/api/ai", json={"provider": "nope"}).status_code == 400
    bad = client.post("/api/ai/key", json={"provider": "gemini", "key": ""})
    assert bad.status_code == 400


def test_instagram_session(client):
    cookies = [
        {"name": "sessionid", "value": "abc", "domain": ".instagram.com", "path": "/", "secure": True,
         "httpOnly": True, "expirationDate": time.time() + 86400},
        {"name": "ds_user_id", "value": "42", "domain": ".instagram.com", "path": "/", "secure": True,
         "expirationDate": time.time() + 86400},
        {"name": "other", "value": "x", "domain": ".example.com"},
    ]
    st = client.post("/api/instagram/session", json={"cookies": cookies, "user_agent": "UA/1"}).json()
    assert st["connected"] and st["user_id"] == "42" and st["user_agent"] == "UA/1"
    text = Path(st["cookies_file"]).read_text()
    assert "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE" in text and "example.com" not in text
    overrides = client.service.overrides()
    assert f"fetch.cookies_file={st['cookies_file']}" in overrides and "fetch.user_agent=UA/1" in overrides
    ok = client.post("/api/instagram/parse-url",
                     json={"url": "instagram.com/me.dev/saved/dev-tips/17912345678901234?igsh=x"}).json()
    assert ok["ok"] and ok["username"] == "me.dev" and ok["title"] == "Dev tips"
    assert ok["url"] == "https://www.instagram.com/me.dev/saved/dev-tips/17912345678901234/"
    assert client.post("/api/instagram/parse-url", json={"url": "https://www.instagram.com/reel/ABC/"}).json()["ok"] is False
    assert client.delete("/api/instagram").json()["connected"] is False


def test_bad_sources(client):
    r = client.post("/api/collections", json={"source": {"kind": "instagram", "value": "https://example.com"}})
    assert r.status_code == 400 and "saved-collection" in r.json()["detail"]
    r = client.post("/api/collections", json={"source": {"kind": "folder", "value": "/does/not/exist"}})
    assert r.status_code == 400


@needs_ffmpeg
def test_full_run_on_samples(client, tmp_path):
    client.put("/api/ai", json={"provider": "mock"})
    created = client.post("/api/collections", json={"name": "Dev tips", "language": "English",
                                                    "source": {"kind": "samples"}, "start": "full"}).json()
    cid = created["collection"]["id"]
    assert Path(created["collection"]["path"]).parent == tmp_path / "library"
    job = wait_job(client, created["job"]["id"], timeout=300)
    assert job["status"] == "done", job["log"][-20:]
    states = job["progress"]["stage_states"]
    assert all(states[s] == "done" for s in ("fetch", "extract", "understand", "synthesize", "render"))
    assert job["progress"]["percent"] == 100.0
    assert job["counters"]["points"] > 0

    summary = client.get(f"/api/collections/{cid}").json()
    assert summary["counts"]["items"] == 7 and summary["counts"]["understood"] == 7
    assert summary["handbook"]["points"] > 0 and summary["last_run"]["status"] == "done"
    assert summary["outputs"]["markdown"].endswith(".md")

    items = client.get(f"/api/collections/{cid}/items").json()
    assert len(items) == 7 and all(i["status"] == "understood" for i in items)
    thumb = next(i["thumb"] for i in items if i["thumb"])
    assert client.get(f"/api/collections/{cid}/file", params={"path": thumb}).status_code == 200
    assert client.get(f"/api/collections/{cid}/file", params={"path": "../../data/settings.json"}).status_code in (403, 404)
    detail = client.get(f"/api/collections/{cid}/items/react-keys").json()
    assert detail["card"]["claims"] and detail["extraction"]["visual"]["frames"]

    kb = client.get(f"/api/collections/{cid}/handbook").json()
    pid = next(iter(kb["points"]))
    assert "_scoring" not in kb and kb["outputs"]["markdown"]
    client.put(f"/api/collections/{cid}/reviews/{pid}", json={"status": "verified", "note": "checked"})
    kb2 = client.get(f"/api/collections/{cid}/handbook").json()
    assert kb2["points"][pid]["verification"]["method"] == "human"
    assert kb2["points"][pid]["ai_verification"]["method"] != "human"
    assert client.post(f"/api/collections/{cid}/render").status_code == 200
    md = Path(summary["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert "👤" in md

    s = client.get(f"/api/collections/{cid}/settings").json()
    assert s["values"]["collection.output_language"] == "English"
    out = client.put(f"/api/collections/{cid}/settings", json={"changes": {"render.max_sources_per_point": 3,
                                                                              "collection.name": "Renamed"}}).json()
    assert out["values"]["render.max_sources_per_point"] == 3
    toml = (Path(summary["path"]) / "reeldistill.toml").read_text(encoding="utf-8")
    assert 'name = "Renamed"' in toml and "# handbook title" in toml
    assert client.get(f"/api/collections/{cid}").json()["name"] == "Renamed"

    runs = client.get(f"/api/collections/{cid}/runs").json()
    assert runs and runs[0]["status"] == "done"

    redo = client.post(f"/api/collections/{cid}/items/react-keys/redo").json()
    assert wait_job(client, redo["id"])["status"] == "done"


@needs_ffmpeg
def test_stop_a_run(client):
    client.put("/api/ai", json={"provider": "mock"})
    created = client.post("/api/collections", json={"source": {"kind": "samples"}, "start": "full"}).json()
    cid = created["collection"]["id"]
    # wait until the pipeline is actually running, then stop it
    end = time.time() + 60
    while time.time() < end:
        job = client.get(f"/api/jobs/{created['job']['id']}").json()
        if job["progress"].get("stage") in ("extract", "understand"):
            break
        time.sleep(0.2)
    client.post(f"/api/collections/{cid}/stop")
    job = wait_job(client, created["job"]["id"])
    assert job["status"] in ("stopped", "done")
    assert client.post(f"/api/collections/{cid}/run", json={"mode": "process"}).status_code == 200
