"""Speech recognition the way the app sets it up: the model downloaded into its models folder, reels without
subtitle files. faster-whisper itself is replaced by a stand-in, so no model download is needed."""

import shutil
from pathlib import Path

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
    wav.write_bytes(b"RIFF")
    transcriber = asr.Transcriber(cfg)

    out = transcriber.transcribe(wav)
    assert fake_whisper.loads[0][0] == str(model)
    assert out["engine"] == "faster-whisper" and out["model"] == "small" and out["language"] == "en"
    assert out["segments"] == [{"start": 0.0, "end": 1.5, "text": "Use keys, not array indexes."}]

    transcriber.transcribe(wav)
    assert len(fake_whisper.loads) == 1 and len(fake_whisper.calls) == 2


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
