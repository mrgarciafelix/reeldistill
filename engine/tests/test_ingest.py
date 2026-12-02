import json
import zipfile

from reeldistill.ingest import (_gallery_dl_cmd, detect_source, import_gallery_dl_dir, list_collections, parse_export,
                                read_url_list)

COLLECTIONS = {
    "saved_saved_collections": [
        {"title": "Collection", "string_map_data": {"Name": {"value": "Dev tips"}, "Creation Time": {"timestamp": 1700000000}}},
        {"title": "", "string_map_data": {"Name": {"href": "https://www.instagram.com/reel/AAA111/", "value": "anna.codes"},
                                          "Added Time": {"timestamp": 1700000100}}},
        {"title": "", "string_map_data": {"Name": {"href": "https://www.instagram.com/p/BBB222/", "value": "gitguru"},
                                          "Added Time": {"timestamp": 1700000200}}},
        {"title": "Collection", "string_map_data": {"Name": {"value": "Recipes"}}},
        {"title": "", "string_map_data": {"Name": {"href": "https://www.instagram.com/reel/CCC333/", "value": "chef"}}},
        # newer label_values style
        {"label_values": [{"label": "Name", "value": "Recipes"}], "title": "Collection"},
        {"label_values": [{"label": "Name", "value": "baker", "href": "https://www.instagram.com/reels/DDD444/"}]},
    ]
}
SAVED_POSTS = {"saved_saved_media": [
    {"title": "some.baker", "string_map_data": {"Saved on": {"href": "https://www.instagram.com/p/EEE555/", "timestamp": 1760140800}}},
]}


def test_parse_export_json(tmp_path):
    p = tmp_path / "saved_collections.json"
    p.write_text(json.dumps(COLLECTIONS), encoding="utf-8")
    entries = parse_export(p)
    assert [(e["collection"], e["shortcode"], e["owner"]) for e in entries] == [
        ("Dev tips", "AAA111", "anna.codes"), ("Dev tips", "BBB222", "gitguru"),
        ("Recipes", "CCC333", "chef"), ("Recipes", "DDD444", "baker")]
    assert entries[3]["url"] == "https://www.instagram.com/reel/DDD444/"
    assert entries[0]["saved_at"].startswith("2023-11-14")
    assert list(list_collections(entries).items()) == [("Dev tips", 2), ("Recipes", 2)]


def test_parse_export_zip_and_dir(tmp_path):
    z = tmp_path / "instagram-export.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("your_instagram_activity/saved/saved_collections.json", json.dumps(COLLECTIONS))
        zf.writestr("your_instagram_activity/saved/saved_posts.json", json.dumps(SAVED_POSTS))
    entries = parse_export(z)
    assert {e["shortcode"] for e in entries} == {"AAA111", "BBB222", "CCC333", "DDD444", "EEE555"}
    assert next(e for e in entries if e["shortcode"] == "EEE555")["collection"] == ""
    d = tmp_path / "unzipped" / "your_instagram_activity" / "saved"
    d.mkdir(parents=True)
    (d / "saved_collections.json").write_text(json.dumps(COLLECTIONS))
    assert detect_source(str(tmp_path / "unzipped")) == "export"
    assert len(parse_export(tmp_path / "unzipped")) == 4


def test_detect_source_and_url_list(tmp_path):
    assert detect_source("https://www.instagram.com/me/saved/dev/123/") == "url"
    folder = tmp_path / "vids"
    folder.mkdir()
    assert detect_source(str(folder)) == "local"
    lst = tmp_path / "urls.txt"
    lst.write_text("# my reels\nhttps://www.instagram.com/reel/AAA/\n\n  - https://www.instagram.com/p/BBB/, \n")
    assert detect_source(str(lst)) == "urls"
    assert read_url_list(lst) == ["https://www.instagram.com/reel/AAA/", "https://www.instagram.com/p/BBB/"]


def _gdl(folder, name, meta):
    (folder / name).write_bytes(b"\x00" * 2000)
    (folder / (name + ".json")).write_text(json.dumps(meta), encoding="utf-8")


def test_import_gallery_dl_dir(ws):
    dl = ws.downloads
    base = {"category": "instagram", "username": "anna.codes", "fullname": "Anna", "post_date": "2025-03-01 10:00:00",
            "collection_name": "Dev tips"}
    _gdl(dl, "REEL1_01.mp4", {**base, "post_shortcode": "REEL1", "post_url": "https://www.instagram.com/reel/REEL1/",
                               "type": "reel", "description": "Use const #javascript", "tags": ["#javascript"], "num": 1,
                               "filename": "REEL1_01", "extension": "mp4"})
    _gdl(dl, "CAR1_01.jpg", {**base, "post_shortcode": "CAR1", "type": "post", "description": "Git tips #git", "num": 1,
                              "coauthors": [{"username": "gitguru"}]})
    _gdl(dl, "CAR1_02.jpg", {**base, "post_shortcode": "CAR1", "type": "post", "description": "Git tips #git", "num": 2})
    _gdl(dl, "CAR1_03.m4a", {**base, "post_shortcode": "CAR1", "num": 3})  # audio track: ignored
    new, updated = import_gallery_dl_dir(ws, dl, "fallback")
    assert (new, updated) == (2, 0)
    items = {it["id"]: it for it in ws.items()}
    reel, car = items["REEL1"], items["CAR1"]
    assert reel["type"] == "reel" and reel["caption"] == "Use const #javascript" and reel["hashtags"] == ["javascript"]
    assert reel["posted_at"] == "2025-03-01T10:00:00" and reel["collection"] == "Dev tips"
    assert car["type"] == "carousel" and [m["num"] for m in car["media"]] == [1, 2]
    assert car["coauthors"] == ["gitguru"] and car["url"] == "https://www.instagram.com/p/CAR1/"
    # re-import keeps order and doesn't duplicate
    order = reel["order"]
    assert import_gallery_dl_dir(ws, dl, "") == (0, 2)
    assert {it["id"]: it for it in ws.items()}["REEL1"]["order"] == order


def test_gallery_dl_command(ws, cfg):
    cmd = _gallery_dl_cmd(ws, cfg, ["https://www.instagram.com/me/saved/dev/1/"])
    assert "--cookies-from-browser" in cmd and cmd[cmd.index("--cookies-from-browser") + 1] == "firefox"
    assert "--write-metadata" in cmd and any(a.startswith("extractor.instagram.filename=") for a in cmd)
    cfg.fetch.cookies_file = "cookies.txt"
    cfg.fetch.max_items = 5
    cmd = _gallery_dl_cmd(ws, cfg, ["a", "b"])
    assert "--cookies" in cmd and "--cookies-from-browser" not in cmd
    assert "extractor.instagram.max-posts=5" in cmd and "-i" in cmd
