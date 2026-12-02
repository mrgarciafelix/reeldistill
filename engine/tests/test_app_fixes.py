"""Desktop-app details: resumable speech model downloads, Windows-safe folder names, guarded endpoints."""

import http.server
import json
import threading

import pytest

from reeldistill import models
from reeldistill.server.appdata import slugify

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from reeldistill.server.app import create_app  # noqa: E402
from reeldistill.server.appdata import AppData  # noqa: E402
from reeldistill.server.service import Service  # noqa: E402

TOKEN = "t"
FILES = {"config.json": b'{"a": 1}', "tokenizer.json": b"{}", "vocabulary.json": b"[]",
         "model.bin": bytes(range(256)) * 400}


class FakeHub(http.server.BaseHTTPRequestHandler):
    """Enough of huggingface.co for models.download: the file list, sizes, and downloads with Range support."""

    honour_range = True
    requests: list = []

    def log_message(self, *args):  # keep test output quiet
        pass

    def _file(self):
        name = self.path.rsplit("/", 1)[-1]
        return FILES.get(name)

    def do_HEAD(self):
        data = self._file()
        self.send_response(200 if data is not None else 404)
        self.send_header("Content-Length", str(len(data or b"")))
        self.end_headers()

    def do_GET(self):
        FakeHub.requests.append((self.path, self.headers.get("Range")))
        if self.path.startswith("/api/models/"):
            body = json.dumps({"siblings": [{"rfilename": n} for n in FILES] + [{"rfilename": "README.md"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        data = self._file()
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        rng = self.headers.get("Range")
        if rng and self.honour_range:
            start = int(rng.split("=")[1].split("-")[0])
            chunk = data[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        else:
            chunk = data
            self.send_response(200)
        self.send_header("Content-Length", str(len(chunk)))
        self.end_headers()
        self.wfile.write(chunk)


@pytest.fixture
def hub(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeHub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models, "HF", f"http://127.0.0.1:{server.server_address[1]}")
    FakeHub.requests = []
    FakeHub.honour_range = True
    yield FakeHub
    server.shutdown()


@pytest.mark.parametrize("honour_range", [True, False])
def test_speech_download_resumes(tmp_path, hub, honour_range):
    hub.honour_range = honour_range
    dest = tmp_path / "small"
    dest.mkdir()
    half = len(FILES["model.bin"]) // 2
    (dest / "model.bin.part").write_bytes(FILES["model.bin"][:half])  # an interrupted earlier download
    seen = []
    models.download(tmp_path, "small", progress=lambda d, t: seen.append((d, t)))
    assert models.is_downloaded(tmp_path, "small")
    for name, data in FILES.items():
        assert (dest / name).read_bytes() == data
    assert not list(dest.glob("*.part"))
    ranges = [r for path, r in hub.requests if path.endswith("/model.bin")]
    assert ranges == [f"bytes={half}-"]
    total = sum(len(d) for d in FILES.values())
    assert seen[-1] == (total, total) and all(d <= t for d, t in seen)


def test_speech_download_reports_unreachable_hub(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "HF", "http://127.0.0.1:9")  # nothing listens there
    with pytest.raises(models.DownloadError, match="Couldn't reach Hugging Face"):
        models.download(tmp_path, "small")


def test_folder_names_are_windows_safe():
    assert slugify("Dev tips 🔥") == "Dev-tips"
    assert slugify("CON") == "CON-collection" and slugify("lpt1") == "lpt1-collection"
    assert slugify("   ") == "collection"
    assert len(slugify("x" * 200)) <= 60


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("REELDISTILL_KEYSTORE", "file")
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    service = Service(AppData(tmp_path / "data", models_dir=tmp_path / "models", library_dir=tmp_path / "library"))
    with TestClient(create_app(service, TOKEN), base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        yield c


def test_guarded_endpoints(client, monkeypatch):
    opened = []
    monkeypatch.setattr("reeldistill.server.service.open_path", lambda p: opened.append(p))
    cid = client.post("/api/collections", json={"source": {"kind": "samples"}}).json()["collection"]["id"]
    # No handbook yet: nothing is opened (an empty path used to open the engine's working folder).
    r = client.post(f"/api/collections/{cid}/open", json={"target": "markdown"})
    assert r.status_code == 404 and opened == []
    # Steps that call the AI need it set up; the others don't.
    r = client.post(f"/api/collections/{cid}/run", json={"mode": "stage", "stage": "understand"})
    assert r.status_code == 400 and "AI" in r.json()["detail"]
    assert client.get("/api/health", headers={"Host": "testserver"}).status_code == 403
