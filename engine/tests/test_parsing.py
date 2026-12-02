import pytest

from reeldistill.asr import parse_subtitles
from reeldistill.extract import analyze_caption
from reeldistill.providers import parse_json_loose
from reeldistill.scoring import norm_status
from reeldistill.understand import norm_kind, normalize_card


@pytest.mark.parametrize("text,expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": [1, 2]}\n```', {"a": [1, 2]}),
    ('Sure! Here it is:\n{"a": {"b": 2}}\nHope that helps.', {"a": {"b": 2}}),
    ('{"a": [1, 2,], "b": 3,}', {"a": [1, 2], "b": 3}),
    ('<think>hmm {not json}</think>{"ok": true}', {"ok": True}),
    ('[{"id": 1}]', [{"id": 1}]),
])
def test_parse_json_loose(text, expected):
    assert parse_json_loose(text) == expected


@pytest.mark.parametrize("bad", ["", "   ", "no json here", '{"a": '])
def test_parse_json_loose_rejects(bad):
    with pytest.raises(ValueError):
        parse_json_loose(bad)


def test_parse_srt_and_vtt():
    srt = "1\n00:00:01,000 --> 00:00:03,500\nHello <b>world</b>\n\n2\n00:00:03,500 --> 00:00:05,000\nSecond line\n"
    segs = parse_subtitles(srt)
    assert segs == [{"start": 1.0, "end": 3.5, "text": "Hello world"}, {"start": 3.5, "end": 5.0, "text": "Second line"}]
    vtt = ("WEBVTT\n\n00:00.000 --> 00:02.000 align:start\nSame\n\n00:02.000 --> 00:04.000\nSame\n\n"
           "00:04.000 --> 00:05.000\nNew\n")
    segs = parse_subtitles(vtt)
    assert [s["text"] for s in segs] == ["Same", "New"]
    assert segs[0]["end"] == 4.0  # consecutive duplicates collapsed
    assert parse_subtitles("just some plain words\nmore") == [{"start": 0.0, "end": 0.0, "text": "just some plain words more"}]


def test_normalize_card_odd_shapes():
    raw = {
        "summary": "x",
        "topics": ["#React", "react", "Hooks"],
        "claims": [
            "In React, keys must be stable.",
            {"type": "Don't", "claim": "Don't mutate state", "evidence": ["said it", {"source": "frame", "time": "0:12"}],
             "absolutist": "yes"},
            {"kind": "pitfall", "statement": "  "},  # empty → dropped
            42,
        ],
        "promo": {"is_promotional": "true", "signals": ["course", ""]},
    }
    card = normalize_card(raw, "ABC")
    assert [c["id"] for c in card["claims"]] == ["ABC#1", "ABC#2"]
    assert card["claims"][1]["kind"] == "dont"
    assert card["claims"][1]["absolutist"] is True
    ev = card["claims"][1]["evidence"]
    assert ev[0]["modality"] == "caption" and ev[0]["quote"] == "said it"
    assert ev[1]["modality"] == "visual" and ev[1]["t"] == 12.0
    assert card["topics"] == ["react", "hooks"]
    assert card["promo"] == {"is_promotional": True, "signals": ["course"]}
    assert card["has_knowledge"] is True
    assert normalize_card("garbage", "X")["claims"] == []


@pytest.mark.parametrize("value,kind", [("do", "do"), ("Don't", "dont"), ("best practice", "do"), ("gotcha", "warning"),
                                        ("definition", "fact"), ("library", "tool"), ("???", "fact")])
def test_norm_kind(value, kind):
    assert norm_kind(value) == kind


@pytest.mark.parametrize("value,status", [("verified", "verified"), ("True", "verified"), ("partially true", "context_dependent"),
                                          ("context-dependent", "context_dependent"), ("misleading", "disputed"),
                                          ("deprecated", "outdated"), ("subjective", "opinion"), ("", "unverified"),
                                          (None, "unverified"), ("banana", "unverified")])
def test_norm_status(value, status):
    assert norm_status(value) == status


def test_caption_promo_cues():
    cap = analyze_caption("Comment \"GUIDE\" and I'll DM you my free PDF roadmap! Link in bio. #ad #coding @someone https://x.y/z")
    assert {"comment-to-get funnel", "link in bio", "sponsored", "lead magnet"} <= set(cap["promo_cues"])
    assert cap["hashtags"] == ["ad", "coding"] and cap["mentions"] == ["someone"] and cap["links"] == ["https://x.y/z"]
    es = analyze_caption("Comenta CURSO y te mando el link de mi curso, enlace en bio")
    assert {"comment-to-get funnel", "sells course/product", "link in bio"} <= set(es["promo_cues"])
    assert analyze_caption("Use const by default #javascript")["promo_cues"] == []
