"""Stage 1 — ingest: collection URL / data export / URL list / local folder → items/<id>/item.json."""

from __future__ import annotations

import datetime as _dt
import io
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable

from . import control
from .config import Config
from .store import Workspace, read_json, safe_id, write_json

log = logging.getLogger("reeldistill")

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
AUDIO_EXT = {".m4a", ".mp3", ".aac", ".ogg", ".wav"}
TRANSCRIPT_EXT = (".srt", ".vtt")

POST_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?(p|reel|reels|tv)/([A-Za-z0-9_-]+)"
)
HASHTAG_RE = re.compile(r"#(\w+)", re.UNICODE)


class IngestError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Source detection
# ---------------------------------------------------------------------------

def detect_source(source: str) -> str:
    """Return one of: url, export, urls, local."""
    s = source.strip().strip('"')
    if re.match(r"^https?://", s, re.I):
        return "url"
    p = Path(s).expanduser()
    if p.is_dir():
        # An unzipped Instagram export is a folder too: look for saved_collections.json inside.
        if any(p.rglob("saved_collections.json")) or any(p.rglob("saved_posts.json")):
            return "export"
        return "local"
    if p.is_file():
        if p.suffix.lower() in {".zip", ".json"}:
            return "export"
        if p.suffix.lower() in {".txt", ".lst", ".csv"}:
            return "urls"
    raise IngestError(f"Don't know how to read {source!r}: give a URL, an Instagram export (.zip/.json), "
                      "a .txt file with one URL per line, or a folder of videos/images.")


# ---------------------------------------------------------------------------
# gallery-dl
# ---------------------------------------------------------------------------

def _gallery_dl_cmd(ws: Workspace, cfg: Config, urls: list[str]) -> list[str]:
    f = cfg.fetch
    cmd = [
        # reeldistill._gdl runs gallery-dl itself; it only adds the Windows no-console fix first.
        sys.executable, "-m", "reeldistill._gdl",
        "-D", str(ws.downloads),
        "--write-metadata",
        "--download-archive", str(ws.state_dir / "gallery-dl-archive.sqlite3"),
        # One file name per post/slide so we can group carousels back together.
        "-o", "extractor.instagram.filename={post_shortcode}_{num:>02}.{extension}",
        # Videos: gallery-dl's default fetches the best-quality DASH streams (merged by yt-dlp + ffmpeg, so on-screen
        # code stays legible) and falls back to the progressive MP4 if that fails.
        "-o", "extractor.instagram.previews=false",
        "-o", "extractor.instagram.audio=false",
    ]
    if f.sleep:
        cmd += ["--sleep", f.sleep]
    if f.sleep_request:
        cmd += ["--sleep-request", f.sleep_request]
    if f.max_items and f.max_items > 0:
        cmd += ["-o", f"extractor.instagram.max-posts={int(f.max_items)}"]
    if f.user_agent:
        cmd += ["--user-agent", f.user_agent]
    if f.cookies_file:
        cmd += ["--cookies", str(Path(f.cookies_file).expanduser())]
    elif f.browser:
        cmd += ["--cookies-from-browser", f.browser]
    if len(urls) == 1:
        cmd.append(urls[0])
    else:
        list_file = ws.state_dir / "urls-to-fetch.txt"
        list_file.write_text("\n".join(urls) + "\n", encoding="utf-8")
        cmd += ["-i", str(list_file)]
    return cmd


_HINTS = [
    (re.compile(r"Unable to find .*cookies|cookies database|could not find .*(firefox|profile)", re.I),
     "gallery-dl couldn't find that browser's cookies. Install Firefox, log in to instagram.com there once, "
     "and close it before fetching; or export a cookies.txt and set [fetch] cookies_file."),
    (re.compile(r"DPAPI|app.bound|Failed to decrypt|decrypt.*cookie|Unable to (read|get) .*cookie", re.I),
     "Couldn't read the browser's cookies. On Windows, Chrome/Edge cookies are encrypted (app-bound "
     "encryption) and can't be read by any external tool. Log in to instagram.com in Firefox and set "
     "[fetch] browser = \"firefox\", or export a cookies.txt with a browser extension and set "
     "[fetch] cookies_file."),
    (re.compile(r"login|LoginRequired|AuthorizationError|AuthRequired|\b401\b", re.I),
     "Instagram wants you logged in. Open instagram.com in the browser named in [fetch] browser, log in, "
     "then run fetch again (or refresh your cookies.txt)."),
    (re.compile(r"\b429\b|Too Many Requests|rate.?limit|feedback_required|challenge", re.I),
     "Instagram is rate-limiting this session. Stop for a few hours, then rerun: already-downloaded posts "
     "are skipped. Consider a larger [fetch] sleep / sleep_request."),
    (re.compile(r"Unsupported URL", re.I),
     "gallery-dl didn't recognise the URL. A collection URL looks like "
     "https://www.instagram.com/<you>/saved/<collection-name>/<collection-id>/"),
    (re.compile(r"No module named gallery_dl", re.I),
     "gallery-dl isn't installed: pip install \"reeldistill[fetch]\" (or pip install gallery-dl)."),
]


MEDIA_LINE = re.compile(r"\.(mp4|mov|m4v|webm|mkv|jpe?g|png|webp|heic)\s*$", re.I)


def _watch_stop(proc: subprocess.Popen) -> None:
    """Terminate gallery-dl when the user asks the run to stop (it may be sleeping between requests)."""
    while proc.poll() is None:
        if control.stop_requested():
            proc.terminate()
            return
        time.sleep(0.5)


def run_gallery_dl(ws: Workspace, cfg: Config, urls: list[str]) -> int:
    ws.ensure()
    cmd = _gallery_dl_cmd(ws, cfg, urls)
    log.info("Running gallery-dl for %d URL(s)…", len(urls))
    log.debug("Command: %s", " ".join(cmd))
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    tail: list[str] = []
    downloaded = skipped = 0
    control.emit("fetch_start", urls=len(urls))
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    except FileNotFoundError as exc:  # pragma: no cover
        raise IngestError(f"Couldn't start gallery-dl: {exc}") from exc
    assert proc.stdout is not None
    threading.Thread(target=_watch_stop, args=(proc,), daemon=True).start()
    for raw in proc.stdout:
        line = raw.decode("utf-8", errors="replace").rstrip()
        if not line:
            continue
        tail.append(line)
        del tail[:-300]
        print("  " + line, flush=True)
        if MEDIA_LINE.search(line) and not line.startswith("["):
            if line.startswith("# "):
                skipped += 1
            else:
                downloaded += 1
            control.emit("fetch_file", downloaded=downloaded, skipped=skipped, name=Path(line.lstrip("# ")).name)
    code = proc.wait()
    control.check_stop()
    if code != 0:
        text = "\n".join(tail)
        hints = [hint for rx, hint in _HINTS if rx.search(text)]
        log.warning("gallery-dl exited with code %s.", code)
        for hint in hints[:2]:
            log.warning("Hint: %s", hint)
    control.emit("fetch_end", code=code, downloaded=downloaded, skipped=skipped)
    return code


# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------

def _kind_for(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    return None


def _as_iso(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        try:
            return _dt.datetime.fromtimestamp(float(value), tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            return ""
    s = str(value).strip()
    return s.replace(" ", "T", 1) if re.match(r"^\d{4}-\d{2}-\d{2} \d", s) else s


def _hashtags(text: str) -> list[str]:
    return sorted({t.lower() for t in HASHTAG_RE.findall(text or "")})


def _author(meta: dict) -> str:
    if meta.get("username"):
        return str(meta["username"])
    author = meta.get("author")
    if isinstance(author, dict):
        return str(author.get("name") or author.get("username") or "")
    return str(author or meta.get("uploader") or meta.get("user") or "")


def _upsert_item(ws: Workspace, item: dict) -> bool:
    """Create or update items/<id>/item.json, keeping the original order and added date. Returns True if new."""
    path = ws.item_dir(item["id"]) / "item.json"
    old = read_json(path)
    if old:
        item["order"] = old.get("order", item.get("order", 0))
        item["added_at"] = old.get("added_at", item.get("added_at"))
        # Don't let a later import without a caption wipe an earlier caption.
        for key in ("caption", "author", "url", "posted_at", "collection"):
            if not item.get(key) and old.get(key):
                item[key] = old[key]
    else:
        existing = [it.get("order", 0) for it in ws.items()]
        item["order"] = (max(existing) + 1) if existing else 0
        item["added_at"] = _dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    write_json(path, item)
    return old is None


# ---------------------------------------------------------------------------
# gallery-dl download folder → items
# ---------------------------------------------------------------------------

def import_gallery_dl_dir(ws: Workspace, folder: Path, default_collection: str = "",
                          only_ids: set[str] | None = None) -> tuple[int, int]:
    """Group gallery-dl files (+ their .json metadata) by post into items. Returns (new, updated)."""
    posts: "OrderedDict[str, dict]" = OrderedDict()
    metas = [p for p in folder.glob("*.json") if not p.name.startswith(".")]
    metas.sort(key=lambda p: (p.stat().st_mtime, p.name))
    for meta_path in metas:
        meta = read_json(meta_path)
        if not isinstance(meta, dict):
            continue
        media_path = meta_path.with_suffix("")  # "ABC_01.mp4.json" → "ABC_01.mp4"
        if not media_path.exists():
            fn, ext = meta.get("filename"), meta.get("extension")
            cand = folder / f"{fn}.{ext}" if fn and ext else None
            if cand is None or not cand.exists():
                continue
            media_path = cand
        kind = _kind_for(media_path)
        if kind is None:  # audio track, subtitles, etc.
            continue
        post_id = str(meta.get("post_shortcode") or meta.get("sidecar_shortcode") or meta.get("shortcode")
                      or meta.get("id") or media_path.stem.rsplit("_", 1)[0])
        post_id = safe_id(post_id)
        if only_ids is not None and post_id not in only_ids:
            continue
        post = posts.get(post_id)
        if post is None:
            caption = meta.get("description") or meta.get("caption") or meta.get("content") or meta.get("title") or ""
            coauthors = [c.get("username") for c in (meta.get("coauthors") or []) if isinstance(c, dict) and c.get("username")]
            category = meta.get("category") or "instagram"
            url = meta.get("post_url") or (
                f"https://www.instagram.com/p/{meta.get('post_shortcode')}/" if meta.get("post_shortcode") else "")
            post = posts[post_id] = {
                "id": post_id,
                "platform": category,
                "url": url,
                "author": _author(meta),
                "author_name": meta.get("fullname") or "",
                "coauthors": coauthors,
                "caption": caption,
                "hashtags": sorted({t.lstrip("#").lower() for t in (meta.get("tags") or [])} | set(_hashtags(caption))),
                "posted_at": _as_iso(meta.get("post_date") or meta.get("date")),
                "likes": meta.get("likes"),
                "post_type": meta.get("type") or "",
                "collection": meta.get("collection_name") or default_collection,
                "media": [],
                "source": "gallery-dl",
            }
        post["media"].append({"path": ws.rel(media_path), "kind": kind, "num": int(meta.get("num") or len(post["media"]) + 1)})

    new = updated = 0
    for post in posts.values():
        post["media"].sort(key=lambda m: m["num"])
        kinds = {m["kind"] for m in post["media"]}
        if len(post["media"]) > 1:
            post["type"] = "carousel"
        elif "video" in kinds:
            post["type"] = "reel" if post.get("post_type") == "reel" or "/reel/" in post.get("url", "") else "video"
        else:
            post["type"] = "image"
        post.pop("post_type", None)
        transcript = _find_sidecar(ws.abs(post["media"][0]["path"]), TRANSCRIPT_EXT)
        post["transcript_sidecar"] = ws.rel(transcript) if transcript else ""
        if _upsert_item(ws, post):
            new += 1
        else:
            updated += 1
    return new, updated


# ---------------------------------------------------------------------------
# Instagram data export (saved_collections.json / saved_posts.json)
# ---------------------------------------------------------------------------

def _load_export_blobs(path: Path) -> list[tuple[str, Any]]:
    blobs: list[tuple[str, Any]] = []
    wanted = ("saved_collections.json", "saved_posts.json")
    if path.is_dir():
        for name in wanted:
            for p in path.rglob(name):
                data = read_json(p)
                if data is not None:
                    blobs.append((p.name, data))
    elif path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                base = info.filename.rsplit("/", 1)[-1]
                if base in wanted:
                    with zf.open(info) as fh:
                        try:
                            blobs.append((base, json.load(io.TextIOWrapper(fh, encoding="utf-8"))))
                        except json.JSONDecodeError:
                            log.warning("Couldn't parse %s inside the export.", info.filename)
    else:
        data = read_json(path)
        if data is None:
            raise IngestError(f"{path} isn't valid JSON.")
        blobs.append((path.name, data))
    if not blobs:
        raise IngestError(f"No saved_collections.json or saved_posts.json found in {path}. "
                          "Request the export in JSON format (Accounts Center → Your information and "
                          "permissions → Export your information).")
    return blobs


def _strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _first_int(obj: Any, key: str = "timestamp") -> int | None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key and isinstance(v, (int, float)):
                return int(v)
            found = _first_int(v, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _first_int(v, key)
            if found is not None:
                return found
    return None


def _named_value(entry: dict, names: tuple[str, ...] = ("Name", "Nombre", "name")) -> str:
    smd = entry.get("string_map_data")
    if isinstance(smd, dict):
        for n in names:
            v = smd.get(n)
            if isinstance(v, dict) and isinstance(v.get("value"), str):
                return v["value"]
    lv = entry.get("label_values")
    if isinstance(lv, list):
        for row in lv:
            if isinstance(row, dict) and row.get("label") in names and isinstance(row.get("value"), str):
                return row["value"]
    return ""


def _entries(data: Any) -> list[dict]:
    """The export wraps entries in a top-level key (e.g. saved_saved_collections); find the entry list(s)."""
    if isinstance(data, list):
        return [e for e in data if isinstance(e, dict)]
    if isinstance(data, dict):
        out: list[dict] = []
        for v in data.values():
            if isinstance(v, list):
                out.extend(e for e in v if isinstance(e, dict))
        return out
    return []


HEADER_TITLES = {"collection", "colección", "coleccion", "coleção", "collezione", "sammlung", "collectie"}


def parse_export(path: Path) -> list[dict]:
    """Return saved posts as [{url, shortcode, owner, collection, saved_at}] in file order."""
    results: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for name, data in _load_export_blobs(path):
        in_collections = "collection" in name
        current = ""
        for entry in _entries(data):
            links = []
            for s in _strings(entry):
                m = POST_RE.search(s)
                if m:
                    links.append((m.group(0).rstrip("/") + "/", m.group(2)))
            title = str(entry.get("title") or "")
            value = _named_value(entry)
            if not links:
                if in_collections and (title.strip().lower() in HEADER_TITLES or value):
                    current = value or title
                continue
            owner = value or title
            if owner.strip().lower() in HEADER_TITLES:
                owner = ""
            ts = _first_int(entry)
            for url, code in links:
                coll = current if in_collections else ""
                key = (coll, code)
                if key in seen:
                    continue
                seen.add(key)
                results.append({"url": url.replace("/reels/", "/reel/"), "shortcode": code, "owner": owner,
                                "collection": coll, "saved_at": _as_iso(ts) if ts else ""})
    return results


def list_collections(entries: list[dict]) -> "OrderedDict[str, int]":
    counts: "OrderedDict[str, int]" = OrderedDict()
    for e in entries:
        name = e.get("collection") or "(all saved posts)"
        counts[name] = counts.get(name, 0) + 1
    return counts


def read_url_list(path: Path) -> list[str]:
    urls = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.search(r"https?://\S+", line)
        if m:
            urls.append(m.group(0).rstrip(",;"))
    return urls


# ---------------------------------------------------------------------------
# Local folder
# ---------------------------------------------------------------------------

def _find_sidecar(media: Path, exts: tuple[str, ...]) -> Path | None:
    for ext in exts:
        for cand in (media.with_suffix(ext), media.parent / (media.name + ext)):
            if cand.exists():
                return cand
    return None


def _read_caption_sidecar(media: Path) -> dict:
    meta: dict = {}
    js = _find_sidecar(media, (".json",))
    if js:
        data = read_json(js)
        if isinstance(data, dict):
            meta["caption"] = data.get("caption") or data.get("description") or data.get("text") or ""
            meta["author"] = data.get("author") or data.get("username") or ""
            meta["url"] = data.get("url") or data.get("post_url") or ""
            meta["posted_at"] = _as_iso(data.get("posted_at") or data.get("post_date") or data.get("date"))
    txt = _find_sidecar(media, (".txt", ".caption"))
    if txt and not meta.get("caption"):
        meta["caption"] = txt.read_text(encoding="utf-8", errors="replace").strip()
    return meta


def import_local_dir(ws: Workspace, folder: Path, collection: str = "") -> tuple[int, int]:
    folder = folder.resolve()
    new = updated = 0
    entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
    for entry in entries:
        media_files: list[Path] = []
        if entry.is_dir():
            media_files = sorted((p for p in entry.iterdir() if _kind_for(p)), key=lambda p: p.name.lower())
            ident = entry.name
            meta_anchor = next((entry / n for n in ("caption.json", "meta.json", "info.json", "caption.txt")
                                if (entry / n).exists()), None)
            meta = {}
            if meta_anchor is not None:
                if meta_anchor.suffix == ".json":
                    data = read_json(meta_anchor) or {}
                    meta = {"caption": data.get("caption") or data.get("description") or "",
                            "author": data.get("author") or data.get("username") or "",
                            "url": data.get("url") or "", "posted_at": _as_iso(data.get("posted_at") or data.get("date"))}
                else:
                    meta = {"caption": meta_anchor.read_text(encoding="utf-8", errors="replace").strip()}
            elif media_files:
                meta = _read_caption_sidecar(media_files[0])
        elif _kind_for(entry):
            media_files = [entry]
            ident = entry.stem
            meta = _read_caption_sidecar(entry)
        else:
            continue
        if not media_files:
            continue
        item_id = safe_id(ident)
        kinds = [_kind_for(p) for p in media_files]
        transcript = None
        for p in media_files:
            transcript = transcript or _find_sidecar(p, TRANSCRIPT_EXT)
        if entry.is_dir() and transcript is None:
            subs = sorted(list(entry.glob("*.srt")) + list(entry.glob("*.vtt")))
            transcript = subs[0] if subs else None
        caption = meta.get("caption", "")
        item = {
            "id": item_id,
            "platform": "local",
            "url": meta.get("url", ""),
            "author": meta.get("author", ""),
            "author_name": "",
            "coauthors": [],
            "caption": caption,
            "hashtags": _hashtags(caption),
            "posted_at": meta.get("posted_at", ""),
            "likes": None,
            "collection": collection,
            "type": "carousel" if len(media_files) > 1 else ("video" if kinds[0] == "video" else "image"),
            "media": [{"path": ws.rel(p), "kind": k, "num": i + 1} for i, (p, k) in enumerate(zip(media_files, kinds))],
            "transcript_sidecar": ws.rel(transcript) if transcript else "",
            "source": "local",
        }
        if _upsert_item(ws, item):
            new += 1
        else:
            updated += 1
    return new, updated


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def fetch(ws: Workspace, cfg: Config, source: str, collection: str = "") -> dict:
    """Ingest any supported source. Returns a small report dict."""
    ws.ensure()
    kind = detect_source(source)
    report: dict[str, Any] = {"source": source, "kind": kind}
    if kind == "local":
        new, updated = import_local_dir(ws, Path(source).expanduser(), collection or cfg.collection.name)
    elif kind == "url":
        code = run_gallery_dl(ws, cfg, [source])
        report["gallery_dl_exit"] = code
        name = collection or _collection_name_from_url(source)
        new, updated = import_gallery_dl_dir(ws, ws.downloads, name)
    else:
        if kind == "export":
            entries = parse_export(Path(source).expanduser())
            if collection:
                entries = [e for e in entries if (e.get("collection") or "").lower() == collection.lower()]
                if not entries:
                    raise IngestError(f"No collection named {collection!r} in the export. "
                                      "Run `reeldistill collections <export>` to list them.")
            else:
                names = list_collections(entries)
                if len([n for n in names if n != "(all saved posts)"]) > 1:
                    log.warning("The export has %d collections; importing all of them. "
                                "Use --collection NAME to pick one.", len(names))
            urls = [e["url"] for e in entries]
        else:
            urls = read_url_list(Path(source).expanduser())
        if cfg.fetch.max_items and cfg.fetch.max_items > 0:
            urls = urls[: cfg.fetch.max_items]
        if not urls:
            raise IngestError("No URLs to fetch.")
        report["urls"] = len(urls)
        code = run_gallery_dl(ws, cfg, urls)
        report["gallery_dl_exit"] = code
        new, updated = import_gallery_dl_dir(ws, ws.downloads, collection or cfg.collection.name)
    report.update(new=new, updated=updated, total=len(ws.items()))
    return report


def _collection_name_from_url(url: str) -> str:
    m = re.search(r"/saved/([^/?#]+)/", url)
    if m and m.group(1) != "all-posts":
        from urllib.parse import unquote
        return unquote(m.group(1)).replace("-", " ").replace("_", " ").strip()
    return ""
