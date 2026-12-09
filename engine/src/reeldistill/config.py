"""Configuration: dataclasses with defaults, loaded from reeldistill.toml in the workspace."""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore

log = logging.getLogger("reeldistill")

CONFIG_NAME = "reeldistill.toml"


@dataclass
class CollectionCfg:
    name: str = ""                      # shown as the handbook title; defaults to the collection name from Instagram
    output_language: str = "English"    # language of the handbook; quotes stay in their original language


@dataclass
class FetchCfg:
    browser: str = "firefox"            # browser to read Instagram cookies from (Chrome on Windows can't be read)
    cookies_file: str = ""              # Netscape cookies.txt; overrides `browser` when set
    sleep: str = "2-5"                  # seconds to wait before each download (range "a-b")
    sleep_request: str = ""             # seconds between API requests; empty = gallery-dl default (6-12 s on Instagram)
    max_items: int = 0                  # 0 = everything; useful for a first test run
    user_agent: str = ""                # User-Agent for downloads; the desktop app sets the one its login window used


@dataclass
class ExtractCfg:
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    frame_interval: float = 1.0         # seconds between candidate frames
    max_frames: int = 16                # frames sent to the vision model per video
    frame_max_side: int = 1280          # px; keep code legible
    dedupe_pixel_delta: float = 0.15    # a pixel "changed" if its gray level moved more than this (0-1)
    dedupe_min_pixels: int = 60         # frames with fewer changed pixels (on a 768 px copy) are near-duplicates
    asr_engine: str = "auto"            # auto | faster-whisper | sidecar | none
    asr_model: str = "small"            # tiny | base | small | medium | large-v3 | turbo
    asr_models_dir: str = ""            # folder with downloaded models (<dir>/<asr_model>/model.bin); "" = Hugging Face cache
    asr_language: str = ""              # "" = auto-detect per reel
    asr_device: str = "auto"            # auto | cpu | cuda
    asr_cuda_dir: str = ""              # folder with NVIDIA's cuBLAS for the graphics card (the app downloads it)
    asr_compute_type: str = "auto"
    ocr_engine: str = "auto"            # auto | rapidocr | tesseract | none
    tesseract_cmd: str = "tesseract"


@dataclass
class AICfg:
    provider: str = "gemini"            # gemini | ollama | openai | anthropic | mock
    model: str = ""                     # blank = provider default
    synth_model: str = ""               # optional different (e.g. stronger) model for the synthesis steps
    rpm: float = -1.0                   # requests per minute; -1 = provider default, 0 = unlimited
    timeout: float = 240.0
    max_retries: int = 6
    max_output_tokens: int = 16384
    video_mode: str = "frames"          # frames | native (Gemini only: send the whole MP4)
    gemini_api_key_env: str = "GEMINI_API_KEY"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_thinking_level: str = ""     # "" = model default, or low | medium | high
    ollama_url: str = "http://localhost:11434"
    ollama_num_ctx: int = 32768         # the largest context asked of Ollama; each request asks for what it needs
    ollama_think: bool = False
    ollama_timeout: float = 1200.0      # seconds the local model may stay silent (reading frames on a CPU is slow)
    local_max_frames: int = 6           # frames a model on this computer reads per reel (all frames' text still goes)
    local_frame_side: int = 768         # px, longest side of those frames
    local_max_output_tokens: int = 4096 # a local model's first answer budget (doubles when an answer is cut off)
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key_env: str = "OPENAI_API_KEY"
    anthropic_api_key_env: str = "ANTHROPIC_API_KEY"


@dataclass
class SynthCfg:
    min_sections: int = 4
    max_sections: int = 14
    assign_batch: int = 150
    consolidate_batch: int = 120
    verify_batch: int = 25
    grounded_verification: bool = False  # Gemini only: fact-check with Google Search grounding
    grounded_batch: int = 5
    crosscheck_threshold: float = 0.45   # TF-IDF cosine for cross-section duplicate candidates
    crosscheck_max_pairs: int = 150
    repost_threshold: float = 0.85       # TF-IDF cosine between reels' full text to call it a repost


@dataclass
class RenderCfg:
    split_low_confidence: bool = True    # move incorrect/outdated/unverified points to their own chapters
    max_sources_per_point: int = 6
    include_code: bool = True
    include_appendix: bool = True


@dataclass
class Config:
    collection: CollectionCfg = field(default_factory=CollectionCfg)
    fetch: FetchCfg = field(default_factory=FetchCfg)
    extract: ExtractCfg = field(default_factory=ExtractCfg)
    ai: AICfg = field(default_factory=AICfg)
    synthesize: SynthCfg = field(default_factory=SynthCfg)
    render: RenderCfg = field(default_factory=RenderCfg)

    @classmethod
    def load(cls, workspace: Path) -> "Config":
        cfg = cls()
        path = workspace / CONFIG_NAME
        if path.exists():
            with path.open("rb") as fh:
                data = tomllib.load(fh)
            cfg.update(data, source=str(path))
        return cfg

    def update(self, data: dict[str, Any], source: str = "") -> None:
        for section_name, values in data.items():
            section = getattr(self, section_name, None)
            if section is None or not dataclasses.is_dataclass(section) or not isinstance(values, dict):
                log.warning("Unknown config section [%s] in %s", section_name, source)
                continue
            known = {f.name: f for f in dataclasses.fields(section)}
            for key, value in values.items():
                if key not in known:
                    log.warning("Unknown config key %s.%s in %s", section_name, key, source)
                    continue
                current = getattr(section, key)
                try:
                    if isinstance(current, bool):
                        value = value if isinstance(value, bool) else str(value).lower() in {"1", "true", "yes", "on"}
                    elif isinstance(current, int) and not isinstance(current, bool):
                        value = int(value)
                    elif isinstance(current, float):
                        value = float(value)
                    else:
                        value = str(value)
                except (TypeError, ValueError):
                    log.warning("Bad value for %s.%s: %r (keeping %r)", section_name, key, value, current)
                    continue
                setattr(section, key, value)

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    def apply_overrides(self, pairs: list[str], source: str = "--set") -> None:
        """Apply "section.key=value" strings on top of the file (used by `--set` and the desktop app)."""
        data: dict[str, dict[str, Any]] = {}
        for pair in pairs or []:
            key, sep, value = str(pair).partition("=")
            section, dot, name = key.strip().partition(".")
            if not sep or not dot or not section or not name:
                log.warning("Ignoring %s %r: use section.key=value", source, pair)
                continue
            data.setdefault(section, {})[name] = value
        self.update(data, source=source)


PROVIDER_DEFAULTS: dict[str, dict[str, Any]] = {
    "gemini": {"model": "gemini-3.6-flash", "rpm": 8},
    "ollama": {"model": "qwen3-vl:8b", "rpm": 0},
    "openai": {"model": "", "rpm": 30},
    "anthropic": {"model": "claude-sonnet-5-5", "rpm": 30},
    "mock": {"model": "mock", "rpm": 0},
}


TEMPLATE = """\
# reeldistill configuration. Every key is optional; these are the defaults.

[collection]
name = ""                    # handbook title (defaults to the Instagram collection name)
output_language = "English"  # language of the handbook, e.g. "Spanish"; quotes stay verbatim

[fetch]
browser = "firefox"          # read your Instagram login from this browser (Chrome on Windows can't be read)
cookies_file = ""            # or a Netscape cookies.txt exported with a browser extension
sleep = "2-5"                # seconds between downloads: be gentle with your account
sleep_request = ""           # seconds between API requests ("" = gallery-dl's 6-12 s)
max_items = 0                # 0 = whole collection; try 5 for a first run

[extract]
frame_interval = 1.0         # seconds between candidate frames
max_frames = 16              # frames per video sent to the vision model
frame_max_side = 1280        # px
asr_engine = "auto"          # auto | faster-whisper | sidecar | none
asr_model = "small"          # tiny | base | small | medium | large-v3 | turbo
asr_language = ""            # "" = auto-detect
asr_device = "auto"          # auto | cpu | cuda
ocr_engine = "auto"          # auto | rapidocr | tesseract | none

[ai]
provider = "gemini"          # gemini | ollama | openai | anthropic | mock
model = ""                   # "" = default (gemini-3.6-flash / qwen3-vl:8b / claude-sonnet-5-5)
synth_model = ""             # optional stronger model for the collection-level steps
rpm = -1                     # requests per minute (-1 = provider default, 0 = unlimited)
video_mode = "frames"        # frames | native (Gemini: send the whole MP4 as well)
gemini_api_key_env = "GEMINI_API_KEY"
gemini_thinking_level = ""   # "" | low | medium | high
ollama_url = "http://localhost:11434"
local_max_frames = 6         # frames per reel for a model on this computer (Ollama); every frame's text is still sent
local_frame_side = 768       # px
openai_base_url = "https://api.openai.com/v1"   # any OpenAI-compatible server (Groq, OpenRouter, LM Studio...)
openai_api_key_env = "OPENAI_API_KEY"
anthropic_api_key_env = "ANTHROPIC_API_KEY"

[synthesize]
min_sections = 4
max_sections = 14
grounded_verification = false   # Gemini only: fact-check with Google Search grounding
repost_threshold = 0.85

[render]
split_low_confidence = true   # incorrect/outdated/unverified points get their own chapters
max_sources_per_point = 6
include_code = true
include_appendix = true
"""
