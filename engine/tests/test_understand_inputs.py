"""What the understand step sends: every frame to a cloud model; a few smaller ones to a model on this computer."""

import io

from PIL import Image

from reeldistill.config import Config
from reeldistill.store import Workspace
from reeldistill.understand import Understander, spread


class StubProvider:
    def __init__(self, local):
        self.local, self.name, self.model = local, "stub", "stub"


def reel_with_frames(tmp_path, n=16):
    ws = Workspace(tmp_path / "ws")
    ws.ensure()
    frames = []
    for i in range(n):
        path = ws.root / "items" / "r1" / f"frame_{i:02d}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (720, 1280), (i * 10, 50, 90)).save(path, "JPEG")
        frames.append({"media": 1, "t": float(i), "path": ws.rel(path), "ocr": f"line on frame {i}"})
    return ws, {"visual": {"frames": frames}, "transcript": {"segments": []}}


def test_spread_keeps_first_and_last():
    assert spread(16, 6) == [0, 3, 6, 9, 12, 15]
    assert spread(4, 6) == [0, 1, 2, 3]
    assert spread(5, 1) == [0]
    assert spread(5, 0) == [0, 1, 2, 3, 4]


def test_a_local_model_gets_six_smaller_frames_and_all_the_text(tmp_path):
    ws, ex = reel_with_frames(tmp_path)
    cfg = Config()
    local = Understander(ws, cfg, provider=StubProvider(local=True)).inputs({"id": "r1", "media": []}, ex)
    assert [label.split("@")[1].strip() for label in local["labels"]] == ["0.0s", "3.0s", "6.0s", "9.0s", "12.0s", "15.0s"]
    assert local["labels"][1].startswith("Frame 4 ")  # labels still count every frame of the video
    sizes = {Image.open(io.BytesIO(img.data)).size for img in local["images"]}
    assert sizes == {(432, 768)}
    assert len(local["ocr_lines"]) == 16  # the text of every frame still goes in

    cloud = Understander(ws, cfg, provider=StubProvider(local=False)).inputs({"id": "r1", "media": []}, ex)
    assert len(cloud["images"]) == 16
    assert {Image.open(io.BytesIO(img.data)).size for img in cloud["images"]} == {(720, 1280)}
