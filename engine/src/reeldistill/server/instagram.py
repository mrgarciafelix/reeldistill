"""Instagram session handling: the cookies the app's login window collected, written as a cookies.txt for gallery-dl."""

from __future__ import annotations

import datetime as dt
import os
import re
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..store import read_json, write_json, write_text

COLLECTION_RE = re.compile(
    r"^https?://(?:www\.)?instagram\.com/([A-Za-z0-9_.]+)/saved/([^/?#]+)/(\d+)/?$", re.I)
ALL_SAVED_RE = re.compile(r"^https?://(?:www\.)?instagram\.com/([A-Za-z0-9_.]+)/saved(?:/all-posts)?/?$", re.I)
RESERVED = {"p", "reel", "reels", "tv", "explore", "accounts", "stories", "direct"}


def normalize_url(url: str) -> str:
    url = (url or "").strip().strip('"').strip("'")
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.lstrip("/")
    parts = urlsplit(url)
    path = parts.path if parts.path.endswith("/") else parts.path + "/"
    host = parts.netloc.lower()
    if host == "instagram.com":
        host = "www.instagram.com"
    return f"https://{host}{path}"


def parse_collection_url(url: str) -> dict | None:
    """{"url", "username", "name", "collection_id", "title"} for a saved-collection URL, else None."""
    norm = normalize_url(url)
    m = COLLECTION_RE.match(norm)
    if m and m.group(1).lower() not in RESERVED:
        slug = unquote(m.group(2))
        title = slug.replace("-", " ").replace("_", " ").strip()
        title = title[:1].upper() + title[1:] if title else "Saved collection"
        if slug == "all-posts":
            title = "All saved posts"
        return {"url": norm, "username": m.group(1), "name": slug, "collection_id": m.group(3), "title": title}
    m = ALL_SAVED_RE.match(norm)
    if m and m.group(1).lower() not in RESERVED:
        return {"url": norm, "username": m.group(1), "name": "all-posts", "collection_id": "",
                "title": "All saved posts"}
    return None


class InstagramSession:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    @property
    def cookies_file(self) -> Path:
        return self.folder / "cookies.txt"

    @property
    def info_file(self) -> Path:
        return self.folder / "session.json"

    def info(self) -> dict:
        return read_json(self.info_file, {}) or {}

    def save(self, cookies: list[dict], user_agent: str = "", username: str = "") -> dict:
        """Write cookies (Electron's cookie objects) to a Netscape cookies.txt. Returns the session status."""
        lines = ["# Netscape HTTP Cookie File", "# Written by ReelDistill from its Instagram login window.", ""]
        session_expiry = None
        user_id = ""
        for c in cookies:
            name, value = str(c.get("name", "")), str(c.get("value", ""))
            domain = str(c.get("domain", "")) or ".instagram.com"
            if not name or "instagram.com" not in domain:
                continue
            host_only = bool(c.get("hostOnly")) and not domain.startswith(".")
            include_sub = "FALSE" if host_only else "TRUE"
            if not host_only and not domain.startswith("."):
                domain = "." + domain
            expiry = int(float(c.get("expirationDate") or 0)) if not c.get("session") else 0
            prefix = "#HttpOnly_" if c.get("httpOnly") else ""
            lines.append("\t".join([prefix + domain, include_sub, str(c.get("path") or "/"),
                                    "TRUE" if c.get("secure") else "FALSE", str(expiry), name, value]))
            if name == "sessionid":
                session_expiry = expiry or None
            if name == "ds_user_id":
                user_id = value
        write_text(self.cookies_file, "\n".join(lines) + "\n")
        try:
            os.chmod(self.cookies_file, 0o600)
        except OSError:
            pass
        old = self.info()
        info = {
            "user_id": user_id or old.get("user_id", ""),
            "username": username or (old.get("username") if old.get("user_id") == user_id else "") or "",
            "user_agent": user_agent or old.get("user_agent", ""),
            "session_expires": session_expiry,
            "has_session": any(c.get("name") == "sessionid" and c.get("value") for c in cookies),
            "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        }
        write_json(self.info_file, info)
        return self.status()

    def set_username(self, username: str) -> None:
        if username:
            info = self.info()
            info["username"] = username
            write_json(self.info_file, info)

    def status(self) -> dict:
        info = self.info()
        has_file = self.cookies_file.exists()
        expires = info.get("session_expires")
        expired = bool(expires) and expires < time.time()
        connected = has_file and bool(info.get("has_session")) and not expired
        return {
            "connected": connected,
            "expired": expired,
            "username": info.get("username", ""),
            "user_id": info.get("user_id", ""),
            "session_expires": expires,
            "user_agent": info.get("user_agent", ""),
            "cookies_file": str(self.cookies_file) if has_file else "",
            "updated_at": info.get("updated_at", ""),
        }

    def clear(self) -> None:
        for p in (self.cookies_file, self.info_file):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
