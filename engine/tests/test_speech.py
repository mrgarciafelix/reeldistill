"""Speech recognition the way the app sets it up: the model downloaded into its models folder, reels without
subtitle files. faster-whisper itself is replaced by a stand-in, so no model download is needed."""

import shutil
import wave
from pathlib import Path

import numpy as np
import pytest

from fixtures import make_local_collection
from reeldistill import asr
from reeldistill.cli import main
from reeldistill.config import TEMPLATE, ExtractCfg
from reeldistill.store import Workspace

faster_whisper = pytest.importorskip("faster_whisper")


class Seg:
    def __init__(self, start, end, text, no_speech=0.01, logprob=-0.2):
        self.start, self.end, self.text = start, end, text
        self.no_speech_prob, self.avg_logprob = no_speech, logprob


class Info:
    language = "en"
    language_probability = 0.97


class FakeWhisper:
    """Stands in for faster_whisper.WhisperModel and records what it loaded and what it was asked to transcribe."""

    loads: list = []
    calls: list = []

    def __init__(self, src, **kwargs):
        FakeWhisper.loads.append((src, kwargs))

    def transcribe(self, audio, **kwargs):
        # The samples, never a file path: faster-whisper's own file decoder breaks with current PyAV.
        assert isinstance(audio, np.ndarray) and audio.dtype == np.float32 and audio.ndim == 1, type(audio)
        FakeWhisper.calls.append((audio, kwargs))
        return iter([Seg(0.0, 1.5, "Use keys, not array indexes."),
                     Seg(1.5, 2.0, "  "),                                             # empty: dropped
                     Seg(2.0, 3.0, "la la la", no_speech=0.9, logprob=-1.5)]), Info()  # music: dropped


@pytest.fixture
def fake_whisper(monkeypatch):
    FakeWhisper.loads, FakeWhisper.calls = [], []
    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    return FakeWhisper


def downloaded_model(models: Path, name: str = "small") -> Path:
    folder = models / name
    folder.mkdir(parents=True)
    for file, data in {"model.bin": b"\0" * 64, "config.json": b"{}", "tokenizer.json": b"{}",
                       "vocabulary.json": b"[]"}.items():
        (folder / file).write_bytes(data)
    return folder


def test_transcriber_loads_once_and_cleans_segments(tmp_path, fake_whisper):
    model = downloaded_model(tmp_path / "models")
    cfg = ExtractCfg()
    cfg.asr_models_dir = str(tmp_path / "models")
    cfg.asr_device = "cpu"
    wav = tmp_path / "audio.wav"
    with wave.open(str(wav), "wb") as w:  # what media.extract_audio writes: 16 kHz, mono, 16-bit
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.sin(np.arange(16000) / 5) * 16000).astype("<i2").tobytes())
    transcriber = asr.Transcriber(cfg)

    out = transcriber.transcribe(wav)
    assert fake_whisper.loads[0][0] == str(model)
    assert out["engine"] == "faster-whisper" and out["model"] == "small" and out["language"] == "en"
    assert out["segments"] == [{"start": 0.0, "end": 1.5, "text": "Use keys, not array indexes."}]

    transcriber.transcribe(wav)
    assert len(fake_whisper.loads) == 1 and len(fake_whisper.calls) == 2
    audio = fake_whisper.calls[0][0]
    assert audio.shape == (16000,) and 0.45 < float(np.abs(audio).max()) < 0.5


def test_read_wav_matches_what_ffmpeg_writes(tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    import subprocess

    from reeldistill.media import extract_audio

    video = tmp_path / "tone.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-ac", "2",
                    "-c:a", "aac", str(video)], check=True)
    wav = tmp_path / "tone.wav"
    assert extract_audio(video, wav, "ffmpeg")
    audio = asr.read_wav(wav)
    assert audio.dtype == np.float32 and audio.ndim == 1
    assert abs(len(audio) / 16000 - 2.0) < 0.1 and 0.01 < float(np.abs(audio).max()) <= 1.0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_run_transcribes_every_reel_with_the_downloaded_model(tmp_path, fake_whisper):
    reels = make_local_collection(tmp_path / "reels")
    for subtitles in reels.glob("*.srt"):
        subtitles.unlink()
    models = tmp_path / "models"
    downloaded_model(models)
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    cfg = (TEMPLATE.replace('provider = "gemini"', 'provider = "mock"')
           .replace('asr_engine = "auto"', f"asr_engine = \"auto\"\nasr_models_dir = '{models}'")
           .replace('name = ""', 'name = "Speech"', 1))
    (ws_dir / "reeldistill.toml").write_text(cfg, encoding="utf-8")

    assert main(["-w", str(ws_dir), "run", str(reels)]) == 0

    ws = Workspace(ws_dir)
    with_video = 0
    for item in ws.items():
        ex = ws.load(item["id"], "extraction.json")
        assert not [w for w in ex["warnings"] if "transcri" in w or "audio" in w], (item["id"], ex["warnings"])
        if any(m["kind"] == "video" for m in item["media"]):
            with_video += 1
            transcript = ex["transcript"]
            assert transcript["engine"] == "faster-whisper" and transcript["_fp"], (item["id"], transcript)
            assert [s["text"] for s in transcript["segments"]][:1] == ["Use keys, not array indexes."]
    assert with_video >= 1
    assert len(fake_whisper.loads) == 1 and len(fake_whisper.calls) >= with_video


def test_auto_uses_the_processor_without_trying_a_card_that_lacks_cuda(tmp_path, fake_whisper, monkeypatch, caplog):
    downloaded_model(tmp_path / "models")
    cfg = ExtractCfg()
    cfg.asr_models_dir = str(tmp_path / "models")
    assert cfg.asr_device == "auto"
    wav = tmp_path / "audio.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(np.zeros(1600, dtype="<i2").tobytes())

    monkeypatch.setattr(asr, "gpu_ready", lambda: (False, "the graphics card would need NVIDIA's CUDA libraries"))
    caplog.set_level("INFO", logger="reeldistill")
    asr.Transcriber(cfg).transcribe(wav)
    assert [kw["device"] for _, kw in fake_whisper.loads] == ["cpu"]
    assert fake_whisper.loads[0][1]["compute_type"] == "int8"
    assert "Speech runs on the processor" in caplog.text and "WARNING" not in caplog.text

    fake_whisper.loads.clear()
    monkeypatch.setattr(asr, "gpu_ready", lambda: (True, ""))
    asr.Transcriber(cfg).transcribe(wav)
    assert [kw["device"] for _, kw in fake_whisper.loads] == ["auto"]


def test_gpu_ready_checks_the_cuda_libraries_on_windows(monkeypatch):
    import sys
    import types

    import ctypes

    fake_ct2 = types.SimpleNamespace(get_cuda_device_count=lambda: 1)
    monkeypatch.setitem(sys.modules, "ctranslate2", fake_ct2)
    monkeypatch.setattr(asr, "sys", types.SimpleNamespace(platform="win32"))
    loaded = []

    def win_dll(name, winmode=None):
        loaded.append((name, winmode))
        if name.startswith("cublas"):
            raise OSError(f"{name} not found")
        return object()

    monkeypatch.setattr(ctypes, "WinDLL", win_dll, raising=False)
    ready, why = asr.gpu_ready()
    assert not ready and "cuBLAS" in why
    assert all(mode == 0 for _, mode in loaded)  # PATH is searched, like CTranslate2 does
    assert {name for name, _ in loaded} <= {"cublas64_12.dll", "cublasLt64_12.dll"}  # CTranslate2 doesn't use cuDNN

    monkeypatch.setattr(ctypes, "WinDLL", lambda name, winmode=None: object(), raising=False)
    assert asr.gpu_ready() == (True, "")

    fake_ct2.get_cuda_device_count = lambda: 0  # no NVIDIA card: nothing to explain
    assert asr.gpu_ready() == (False, "")
