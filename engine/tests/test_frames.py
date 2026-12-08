from PIL import Image, ImageDraw

from reeldistill.media import evenly, select_distinct
from reeldistill.ocr import dedupe_lines, is_strict_prefix_state
from reeldistill.samples import _MONO, _font


def frame(path, lines, bg=(20, 20, 20)):
    im = Image.new("RGB", (540, 960), bg)
    d = ImageDraw.Draw(im)
    # A real monospace font at reel size on every system (DejaVu on Linux, Consolas on Windows, Menlo on macOS):
    # Pillow's tiny built-in font changes too few pixels between "slide one" and "slide two" to tell them apart.
    font = _font(_MONO, 26)
    for n, line in enumerate(lines):
        d.text((40, 300 + n * 44), line, font=font, fill=(235, 235, 235))
    im.save(path)
    return path


def test_typing_keeps_last_and_small_edits_survive(tmp_path):
    seq = [
        ["title"], ["title"],                                   # still shot
        ["a = items.map((item, i) =>"],                          # typing...
        ["a = items.map((item, i) =>", "  <Row key={i} />"],
        ["a = items.map((item, i) =>", "  <Row key={i} />"],     # bad version complete
        ["a = items.map((item, i) =>", "  <Row key={item.id} />"],  # one token changes
        ["a = items.map((item, i) =>", "  <Row key={item.id} />"],
    ]
    paths = [frame(tmp_path / f"{n}.png", lines) for n, lines in enumerate(seq)]
    keep = select_distinct(paths)
    assert 1 in keep          # last frame of the still shot
    assert 4 in keep          # the complete BAD frame
    assert 6 in keep          # the GOOD frame (small text edit is NOT a duplicate)
    assert 0 not in keep and 5 not in keep


def test_repeated_slide_dropped(tmp_path):
    a = frame(tmp_path / "a.png", ["slide one"])
    b = frame(tmp_path / "b.png", ["slide two"])
    c = frame(tmp_path / "c.png", ["slide one"])
    assert select_distinct([a, b, c]) == [0, 1]


def test_evenly():
    assert evenly(list(range(10)), 3) == [0, 4, 9] or evenly(list(range(10)), 3) == [0, 5, 9]
    assert evenly([1, 2], 5) == [1, 2]


def test_prefix_state():
    assert is_strict_prefix_state("const a = 1", "const a = 1\nconst b = 2")
    assert not is_strict_prefix_state("var a = 1", "const a = 1")        # changed word → keep both
    assert not is_strict_prefix_state("const a = 1", "const a = 1")      # identical → not "more"
    assert not is_strict_prefix_state("", "anything")


def test_dedupe_lines():
    out = dedupe_lines([(1.0, "Hello\nWorld"), (2.0, "hello\nNew line"), (3.0, "  ")])
    assert out == [(1.0, "Hello\nWorld"), (2.0, "New line")]
