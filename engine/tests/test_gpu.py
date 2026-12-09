"""NVIDIA's cuBLAS for speech on the graphics card: downloaded on request, checked, unpacked, loaded before speech."""

import hashlib
import io
import os
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from reeldistill import asr, gpu
from reeldistill.config import ExtractCfg


def fake_wheel() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("nvidia/cublas/bin/cublasLt64_12.dll", b"LT" * 5000)
        z.writestr("nvidia/cublas/bin/cublas64_12.dll", b"BL" * 3000)
        z.writestr("nvidia/cublas/bin/nvblas64_12.dll", b"NV")
        z.writestr("nvidia_cublas_cu12-12.9.2.10.dist-info/METADATA", b"Name: nvidia-cublas-cu12")
    return buf.getvalue()


class Server:
    """Serves one file, honouring Range requests like PyPI's CDN does."""

    def __init__(self, data: bytes):
        self.data, self.requests = data, []
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                srv.requests.append(rng)
                start = int(rng.split("=")[1].split("-")[0]) if rng else 0
                body = srv.data[start:]
                self.send_response(206 if rng else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/package.whl"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def wheel_server():
    data = fake_wheel()
    s = Server(data)
    s.pack = dict(gpu.PACK, url=s.url, size=len(data), sha256=hashlib.sha256(data).hexdigest())
    yield s
    s.close()


def test_downloads_checks_and_keeps_only_the_two_libraries(tmp_path, wheel_server):
    seen = []
    folder = gpu.download(tmp_path, progress=lambda d, t: seen.append((d, t)), pack=wheel_server.pack)
    assert folder == tmp_path / "cuda"
    assert sorted(p.name for p in folder.iterdir()) == ["cublas64_12.dll", "cublasLt64_12.dll", "pack.json"]
    assert (folder / "cublas64_12.dll").read_bytes() == b"BL" * 3000
    st = gpu.status(tmp_path)
    assert st["installed"] and st["version"] == "12.9.2.10" and st["bytes"] == 16000
    assert seen[-1] == (wheel_server.pack["size"], wheel_server.pack["size"])
    n = len(wheel_server.requests)
    gpu.download(tmp_path, pack=wheel_server.pack)  # already there: nothing downloaded
    assert len(wheel_server.requests) == n
    gpu.remove(tmp_path)
    assert not gpu.status(tmp_path)["installed"]


def test_an_interrupted_download_continues(tmp_path, wheel_server):
    folder = tmp_path / "cuda"
    folder.mkdir()
    (folder / "package.whl.part").write_bytes(wheel_server.data[:1000])
    gpu.download(tmp_path, pack=wheel_server.pack)
    assert wheel_server.requests == ["bytes=1000-"]
    assert gpu.is_installed(folder)


def test_a_file_that_does_not_match_the_checksum_is_deleted(tmp_path, wheel_server):
    bad = dict(wheel_server.pack, sha256="0" * 64)
    with pytest.raises(gpu.DownloadError, match="checksum"):
        gpu.download(tmp_path, pack=bad)
    assert not any((tmp_path / "cuda").glob("package.whl*")) and not gpu.is_installed(tmp_path / "cuda")


def test_cancelling_keeps_what_was_downloaded(tmp_path, wheel_server):
    with pytest.raises(gpu.Cancelled):
        gpu.download(tmp_path, should_stop=lambda: True, pack=wheel_server.pack)
    assert not gpu.is_installed(tmp_path / "cuda")


def test_speech_loads_the_library_before_trying_the_card(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(gpu, "activate", lambda folder: calls.append(folder) or True)
    monkeypatch.setattr(asr, "gpu_ready", lambda: (False, ""))

    class Model:
        def __init__(self, *a, **kw):
            pass

    monkeypatch.setattr(asr.Transcriber, "_load", lambda self, device, compute: Model())
    cfg = ExtractCfg()
    cfg.asr_cuda_dir = str(tmp_path / "cuda")
    asr.Transcriber(cfg)._ensure()
    assert calls == [tmp_path / "cuda"]
    cfg.asr_device = "cpu"  # told to use the processor: leave the card alone
    asr.Transcriber(cfg)._ensure()
    assert len(calls) == 1


def test_activate_does_nothing_without_the_library_or_off_windows(tmp_path):
    assert gpu.activate(tmp_path / "cuda") is False


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("CI"), reason="downloads 550 MB: Windows CI only")
def test_the_real_package_downloads_and_its_libraries_load_on_windows(tmp_path):
    folder = gpu.download(tmp_path)
    assert gpu.activate(folder) is True
    import ctypes

    ctypes.WinDLL("cublas64_12.dll", winmode=0)  # found by name too, the way CTranslate2 looks it up
