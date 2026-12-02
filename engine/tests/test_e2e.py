"""Full pipeline on synthetic reels: real ffmpeg + OCR, mock AI provider."""

import shutil

import pytest

from fixtures import make_local_collection
from reeldistill.cli import main
from reeldistill.config import TEMPLATE
from reeldistill.store import Workspace, read_json

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("e2e")
    reels = make_local_collection(root / "reels")
    ws_dir = root / "ws"
    ws_dir.mkdir()
    cfg = (TEMPLATE.replace('provider = "gemini"', 'provider = "mock"')
           .replace('asr_engine = "auto"', 'asr_engine = "sidecar"')
           .replace('name = ""', 'name = "Dev tips"', 1))
    (ws_dir / "reeldistill.toml").write_text(cfg, encoding="utf-8")
    code = main(["-w", str(ws_dir), "run", str(reels)])
    assert code == 0
    return Workspace(ws_dir)


def test_items_and_frames(built):
    items = {it["id"]: it for it in built.items()}
    assert set(items) == {"react-keys", "react-keys-repost", "js-equality", "git-force", "git-commits", "js-var",
                          "console-table"}
    assert items["git-commits"]["type"] == "carousel" and len(items["git-commits"]["media"]) == 3
    assert items["react-keys"]["author"] == "devtips.anna"
    ex = built.load("react-keys", "extraction.json")
    ts = [f["t"] for f in ex["visual"]["frames"]]
    # title (last frame of its shot), the complete BAD code, the GOOD code; typing intermediates dropped
    assert len(ts) == 3 and ts[0] < 2 and 4 <= ts[1] < 6 and ts[2] >= 6
    assert "GOOD" in ex["visual"]["frames"][2]["ocr"]
    assert ex["caption"]["promo_cues"] == ["comment-to-get funnel"]
    assert len(ex["transcript"]["segments"]) == 3


def test_knowledge_base(built):
    kb = read_json(built.synth_dir / "kb.json")
    st = kb["stats"]
    assert st["points"] < st["raw_claims"]                    # duplicates were merged
    assert kb["reposts"] == [["react-keys-repost", "react-keys"]] or kb["reposts"] == [["react-keys", "react-keys-repost"]]
    statuses = {p["verification"]["status"] for p in kb["points"].values()}
    assert {"disputed", "outdated", "verified"} <= statuses
    react = [p for p in kb["points"].values() if "array index" in p["statement"]]
    assert react and react[0]["voices"] == 1 and len(react[0]["items"]) == 2   # repost = one voice
    members = [m for p in kb["points"].values() for m in p["members"]]
    assert len(members) == len(set(members)) == st["raw_claims"]


def test_markdown(built):
    md = (built.out_dir / "dev-tips.md").read_text(encoding="utf-8")
    for heading in ("## TL;DR", "## Contents", "## Myths and corrections", "## Sources and bias", "## Appendix: every reel"):
        assert heading in md
    assert "&lt;Row key" not in md.split("## Sources and bias")[0] or "```" in md
    assert "1 creator / 2 reels" in md
    assert "Reposts detected" in md


def test_rerun_is_cached_and_reviews_apply(built):
    before = read_json(built.synth_dir / "kb.json")
    assert main(["-w", str(built.root), "run"]) == 0
    after = read_json(built.synth_dir / "kb.json")
    assert after["stats"]["ai_calls"] == 0 and set(after["points"]) == set(before["points"])
    myth = next(pid for pid, p in after["points"].items() if p["verification"]["status"] == "disputed")
    (built.root / "reviews.json").write_text('{"%s": {"status": "verified", "note": "I checked"}}' % myth)
    assert main(["-w", str(built.root), "render"]) == 0
    md = (built.out_dir / "dev-tips.md").read_text(encoding="utf-8")
    assert "verified 👤" in md
