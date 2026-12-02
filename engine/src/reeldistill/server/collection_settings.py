"""Per-collection settings (reeldistill.toml): what the Settings screen shows, and in-place edits that keep comments."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..config import CONFIG_NAME, TEMPLATE, Config

LANGUAGES = ["English", "Spanish", "Portuguese", "French", "German", "Italian", "Dutch", "Japanese", "Korean",
             "Chinese"]
SPOKEN = [("", "Detect for each reel"), ("en", "English"), ("es", "Spanish"), ("pt", "Portuguese"),
          ("fr", "French"), ("de", "German"), ("it", "Italian"), ("hi", "Hindi"), ("ja", "Japanese"),
          ("ko", "Korean"), ("zh", "Chinese")]

REDO = {
    "render": "Only rewrites the handbook: no AI, takes a second.",
    "synthesize": "Rebuilds the handbook from the reels already analysed. Fact-checks are reused.",
    "retaxonomy": "Applies the next time the table of contents is rebuilt (Run → Rebuild table of contents).",
    "extract": "Every reel is read again and re-analysed by the AI on the next run. This uses AI quota.",
    "understand": "Every reel is re-analysed by the AI on the next run, then the handbook is rebuilt. This uses AI quota.",
    "none": "Applies from the next run.",
}

SCHEMA: list[dict[str, Any]] = [
    {"key": "collection.name", "label": "Handbook title", "type": "text", "group": "Handbook",
     "help": "Shown at the top of the handbook. Leave empty to use the collection's name.", "redo": "render"},
    {"key": "collection.output_language", "label": "Handbook language", "type": "language", "group": "Handbook",
     "options": LANGUAGES, "help": "The handbook is written in this language. Quotes stay in their original language.",
     "redo": "understand"},
    {"key": "render.split_low_confidence", "label": "Separate chapters for doubtful points", "type": "bool",
     "group": "Handbook",
     "help": "Incorrect, outdated and single-source unverified points get their own chapters at the end.",
     "redo": "render"},
    {"key": "render.include_code", "label": "Show code examples", "type": "bool", "group": "Handbook",
     "help": "Code shown in the reels appears under each point.", "redo": "render"},
    {"key": "render.include_appendix", "label": "List every reel at the end", "type": "bool", "group": "Handbook",
     "help": "An appendix with one line per reel.", "redo": "render"},
    {"key": "render.max_sources_per_point", "label": "Sources listed per point", "type": "number", "min": 1, "max": 30,
     "group": "Handbook", "help": "More sources are summarised as \"+N more\".", "redo": "render"},
    {"key": "synthesize.min_sections", "label": "Fewest chapters", "type": "number", "min": 1, "max": 30,
     "group": "Table of contents", "help": "Lower bound for the number of chapters.", "redo": "retaxonomy"},
    {"key": "synthesize.max_sections", "label": "Most chapters", "type": "number", "min": 2, "max": 40,
     "group": "Table of contents", "help": "Upper bound for the number of chapters.", "redo": "retaxonomy"},
    {"key": "extract.asr_language", "label": "Spoken language", "type": "select", "group": "Reading the reels",
     "options": [{"value": v, "label": label} for v, label in SPOKEN],
     "help": "Detecting it per reel works for mixed collections. Fixing it helps with accents.", "redo": "extract"},
    {"key": "extract.max_frames", "label": "Frames per video sent to the AI", "type": "number", "min": 4, "max": 40,
     "group": "Reading the reels", "help": "More frames catch more on-screen text, but each AI call gets bigger.",
     "redo": "extract"},
    {"key": "extract.ocr_engine", "label": "Read on-screen text", "type": "select", "group": "Reading the reels",
     "options": [{"value": "auto", "label": "Yes (recommended)"}, {"value": "none", "label": "No"}],
     "help": "Reads text and code shown in the video, which helps the AI quote it exactly.", "redo": "extract"},
    {"key": "extract.asr_device", "label": "Use the graphics card for speech", "type": "select",
     "group": "Reading the reels",
     "options": [{"value": "auto", "label": "When possible"}, {"value": "cpu", "label": "Never (use the processor)"},
                 {"value": "cuda", "label": "Always (NVIDIA only)"}],
     "help": "Switch to \"Never\" if speech recognition fails on your graphics card.", "redo": "none"},
]
SCHEMA_KEYS = {s["key"]: s for s in SCHEMA}


def ensure_config(root: Path, name: str = "", language: str = "") -> Path:
    path = Path(root) / CONFIG_NAME
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE, encoding="utf-8")
    values: dict[str, dict[str, Any]] = {}
    if name:
        values.setdefault("collection", {})["name"] = name
    if language:
        values.setdefault("collection", {})["output_language"] = language
    if values:
        set_values(path, values)
    return path


def current_values(root: Path) -> dict[str, Any]:
    cfg = Config.load(Path(root))
    out = {}
    for spec in SCHEMA:
        section, key = spec["key"].split(".", 1)
        out[spec["key"]] = getattr(getattr(cfg, section), key)
    return out


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(str(value), ensure_ascii=False)


def _split_value(rest: str) -> tuple[str, str]:
    """Split 'value   # comment' into (value, '   # comment'), respecting quoted strings."""
    rest = rest.rstrip("\n")
    if rest.startswith('"'):
        i = 1
        while i < len(rest):
            if rest[i] == "\\":
                i += 2
                continue
            if rest[i] == '"':
                return rest[: i + 1], rest[i + 1:]
            i += 1
        return rest, ""
    m = re.match(r"([^#]*?)(\s*#.*)?$", rest)
    return (m.group(1), m.group(2) or "") if m else (rest, "")


def set_values(path: Path, values: dict[str, dict[str, Any]]) -> None:
    """Set keys in a TOML file in place, keeping comments and layout."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.split("\n")
    for section, kv in values.items():
        for key, value in kv.items():
            rendered = toml_value(value)
            header = next((i for i, ln in enumerate(lines) if ln.strip() == f"[{section}]"), None)
            if header is None:
                if lines and lines[-1].strip():
                    lines.append("")
                lines += [f"[{section}]", f"{key} = {rendered}"]
                continue
            end = next((i for i in range(header + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
            rx = re.compile(rf"^(\s*{re.escape(key)}\s*=\s*)(.*)$")
            for i in range(header + 1, end):
                m = rx.match(lines[i])
                if m:
                    _, comment = _split_value(m.group(2))
                    lines[i] = f"{m.group(1)}{rendered}{comment}"
                    break
            else:
                last = header
                for i in range(header + 1, end):
                    if lines[i].strip() and not lines[i].lstrip().startswith("#"):
                        last = i
                lines.insert(last + 1, f"{key} = {rendered}")
    path.write_text("\n".join(lines), encoding="utf-8")


def coerce(spec: dict, value: Any) -> Any:
    t = spec["type"]
    if t == "bool":
        return value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
    if t == "number":
        n = int(float(value))
        return max(spec.get("min", n), min(spec.get("max", n), n))
    return str(value or "")


def update(root: Path, changes: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, dict[str, Any]] = {}
    for key, value in changes.items():
        spec = SCHEMA_KEYS.get(key)
        if not spec:
            raise KeyError(key)
        section, name = key.split(".", 1)
        values.setdefault(section, {})[name] = coerce(spec, value)
    set_values(Path(root) / CONFIG_NAME, values)
    return current_values(root)
