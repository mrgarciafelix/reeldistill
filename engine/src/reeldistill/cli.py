"""Command-line interface: reeldistill init | fetch | extract | understand | synthesize | render | run | status | doctor |
preflight."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__, _winfix, control
from .config import CONFIG_NAME, PROVIDER_DEFAULTS, TEMPLATE, Config
from .store import Workspace, read_json

log = logging.getLogger("reeldistill")


class _Fmt(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        if record.levelno >= logging.ERROR:
            return f"error: {msg}"
        if record.levelno >= logging.WARNING:
            return f"warning: {msg}"
        return msg


def _setup_logging(verbose: bool) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
        except (AttributeError, ValueError):
            pass
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_Fmt("%(message)s"))
    log.handlers[:] = [handler]
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    log.propagate = False


def _workspace(args) -> Workspace:
    root = Path(args.workspace).expanduser() if args.workspace else Path.cwd()
    return Workspace(root)


def _config(ws: Workspace, args) -> Config:
    cfg = Config.load(ws.root)
    if getattr(args, "set", None):
        cfg.apply_overrides(args.set)
    if getattr(args, "provider", None):
        cfg.ai.provider = args.provider
        if not getattr(args, "model", None):
            cfg.ai.model = ""  # don't reuse another provider's model name
    if getattr(args, "model", None):
        cfg.ai.model = args.model
    if getattr(args, "lang", None):
        cfg.collection.output_language = args.lang
    if getattr(args, "limit", None):
        cfg.fetch.max_items = args.limit
    return cfg


def _select(ws: Workspace, args) -> list[dict]:
    items = ws.items()
    only = set(getattr(args, "only", None) or [])
    if only:
        items = [it for it in items if it["id"] in only]
    limit = getattr(args, "limit", None)
    if limit:
        items = items[:limit]
    return items


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def cmd_init(args) -> int:
    root = Path(args.dir or args.workspace or ".").expanduser()
    ws = Workspace(root)
    ws.ensure()
    path = ws.root / CONFIG_NAME
    if path.exists():
        log.info("%s already exists; leaving it alone.", path)
    else:
        path.write_text(TEMPLATE, encoding="utf-8")
        log.info("Created %s", path)
    log.info("Workspace ready: %s\nNext: cd into it and run  reeldistill run \"<collection URL>\"", ws.root)
    return 0


def cmd_fetch(args) -> int:
    from .ingest import IngestError, fetch

    ws = _workspace(args)
    cfg = _config(ws, args)
    control.emit("stage_start", stage="fetch", source=args.source)
    try:
        report = fetch(ws, cfg, args.source, args.collection or "")
    except IngestError as exc:
        log.error("%s", exc)
        control.emit("stage_end", stage="fetch", ok=False, error=str(exc))
        return 2
    log.info("Fetched: %d new, %d updated, %d items in the workspace.", report["new"], report["updated"], report["total"])
    control.emit("stage_end", stage="fetch", new=report["new"], updated=report["updated"], total=report["total"],
                 gallery_dl_exit=report.get("gallery_dl_exit") or 0)
    if report.get("gallery_dl_exit") and report["new"] == 0 and report["updated"] == 0:
        log.error("Nothing was downloaded. Fix the problem above and rerun (already-downloaded posts are skipped). "
                  "To process the items you already have, run `reeldistill run` without a source.")
        return 2
    if report.get("gallery_dl_exit"):
        log.warning("gallery-dl reported problems (exit %s); the items it did download were imported.",
                    report["gallery_dl_exit"])
    return 0


def cmd_extract(args) -> int:
    from .pipeline import extract_items

    ws = _workspace(args)
    cfg = _config(ws, args)
    items = _select(ws, args)
    if not items:
        log.error("No items in %s. Run `reeldistill fetch <source>` first.", ws.root)
        return 2
    res = extract_items(ws, cfg, items, force=args.force)
    return 1 if res["failed"] == res["total"] else 0


def cmd_understand(args) -> int:
    from .pipeline import understand_items
    from .providers import ProviderError, StopRun

    ws = _workspace(args)
    cfg = _config(ws, args)
    items = _select(ws, args)
    if not items:
        log.error("No items. Run `reeldistill fetch` and `reeldistill extract` first.")
        return 2
    try:
        res = understand_items(ws, cfg, items, force=args.force)
    except StopRun as exc:
        log.error("%s", exc)
        return 3
    except ProviderError as exc:
        log.error("%s", exc)
        return 2
    return 1 if res["failed"] == res["total"] else 0


def cmd_synthesize(args) -> int:
    from .providers import ProviderError, StopRun
    from .synthesize import SynthError, Synthesizer

    ws = _workspace(args)
    cfg = _config(ws, args)
    control.emit("stage_start", stage="synthesize")
    try:
        kb = Synthesizer(ws, cfg).run(force_taxonomy=args.retaxonomy)
    except StopRun as exc:
        log.error("%s", exc)
        control.emit("stage_end", stage="synthesize", ok=False, error=str(exc))
        return 3
    except (SynthError, ProviderError) as exc:
        log.error("%s", exc)
        control.emit("stage_end", stage="synthesize", ok=False, error=str(exc))
        return 2
    st = kb["stats"]
    control.emit("stage_end", stage="synthesize", ok=True, points=st["points"], raw_claims=st["raw_claims"],
                 sections=len(kb["sections"]), contradictions=len(kb["contradictions"]), calls=st["ai_calls"],
                 cache_hits=st["ai_cache_hits"])
    log.info("Knowledge base: %d raw claims → %d unique points in %d sections (%d duplicates merged, "
             "%d contradictions, %d reposts). AI calls: %d, cache hits: %d.", st["raw_claims"], st["points"],
             len(kb["sections"]), st["merged_duplicates"], len(kb["contradictions"]), st["reposts"],
             st["ai_calls"], st["ai_cache_hits"])
    return 0


def cmd_render(args) -> int:
    from .render import render

    ws = _workspace(args)
    cfg = _config(ws, args)
    control.emit("stage_start", stage="render")
    try:
        md_path, json_path = render(ws, cfg)
    except FileNotFoundError as exc:
        log.error("%s", exc)
        control.emit("stage_end", stage="render", ok=False, error=str(exc))
        return 2
    log.info("Wrote %s\n      %s", md_path, json_path)
    control.emit("stage_end", stage="render", ok=True, markdown=str(md_path), json=str(json_path))
    return 0


def cmd_run(args) -> int:
    ws = _workspace(args)
    if not (ws.root / CONFIG_NAME).exists():
        ws.ensure()
        (ws.root / CONFIG_NAME).write_text(TEMPLATE, encoding="utf-8")
        log.info("Created %s with default settings.", ws.root / CONFIG_NAME)
    steps = []
    if args.source:
        steps.append(("fetch", cmd_fetch))
    steps += [("extract", cmd_extract), ("understand", cmd_understand), ("synthesize", cmd_synthesize),
              ("render", cmd_render)]
    args.force = getattr(args, "force", False)
    args.only = None
    control.emit("run_start", stages=[name for name, _ in steps])
    for name, fn in steps:
        log.info("\n== %s ==", name)
        control.emit("run_stage", stage=name)
        code = fn(args)
        if code not in (0, None):
            if name in ("extract", "understand") and code == 1:
                log.warning("%s had failures; continuing with what succeeded.", name)
                continue
            log.error("Stopped at %s. Fix the problem above and rerun the same command: finished work is reused.", name)
            return code
    return 0


def cmd_status(args) -> int:
    ws = _workspace(args)
    items = ws.items()
    extracted = sum(1 for it in items if (ws.item_dir(it["id"]) / "extraction.json").exists())
    cards = [ws.load(it["id"], "card.json") for it in items]
    understood = sum(1 for c in cards if c)
    claims = sum(len(c.get("claims", [])) for c in cards if c)
    kb = read_json(ws.synth_dir / "kb.json")
    log.info("Workspace: %s", ws.root)
    log.info("Items: %d · extracted: %d · understood: %d · claims: %d", len(items), extracted, understood, claims)
    if kb:
        st = kb["stats"]
        log.info("Knowledge base (%s): %d points, %d sections, built %s", kb.get("model"), st["points"],
                 len(kb["sections"]), kb.get("generated_at"))
    outs = sorted(ws.out_dir.glob("*.md")) if ws.out_dir.exists() else []
    for p in outs:
        log.info("Output: %s", p)
    return 0


def cmd_doctor(args) -> int:
    import json as _json

    from .checks import all_checks, environment

    ws = _workspace(args)
    cfg = _config(ws, args)
    checks = all_checks(cfg, ws, online=not args.offline, want_models=args.models)
    ok = all(c["ok"] is not False for c in checks)
    if getattr(args, "json", False):
        print(_json.dumps({"ok": ok, "environment": environment(), "checks": checks}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    env = environment()
    log.info("reeldistill %s · Python %s · %s", env["reeldistill"], env["python"], env["platform"])
    for c in checks:
        mark = "✔" if c["ok"] else ("✘" if c["ok"] is False else "•")
        detail = c["detail"] + (f" — {c['fix']}" if c["fix"] and c["ok"] is False else "")
        log.info("%s %s%s", mark, c["label"], f" — {detail}" if detail else "")
        for m in c.get("models", []):
            log.info("    %s", m)
    return 0 if ok else 1


def cmd_preflight(args) -> int:
    import json as _json

    from . import preflight

    ws = _workspace(args)
    cfg = _config(ws, args)
    results = preflight.run(cfg, ws, instagram_url=args.instagram or "")
    if getattr(args, "json", False):
        print(_json.dumps(results, ensure_ascii=False, indent=2))
    return 1 if any(r["status"] == "error" for r in results) else 0


def cmd_collections(args) -> int:
    from .ingest import IngestError, list_collections, parse_export

    try:
        entries = parse_export(Path(args.export).expanduser())
    except IngestError as exc:
        log.error("%s", exc)
        return 2
    for name, count in list_collections(entries).items():
        log.info("%5d  %s", count, name)
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="reeldistill",
        description="Turn an Instagram saved collection into one de-duplicated, fact-checked knowledge base.")
    p.add_argument("--version", action="version", version=f"reeldistill {__version__}")
    p.add_argument("-w", "--workspace", help="workspace folder (default: current folder)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--set", action="append", metavar="SECTION.KEY=VALUE", default=[],
                   help="override a reeldistill.toml setting for this command (repeatable)")
    p.add_argument("--events", action="store_true",
                   help="also print machine-readable progress events (for interfaces) and honour stop requests")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp, ai=False, select=False):
        if ai:
            sp.add_argument("--provider", choices=sorted(PROVIDER_DEFAULTS), help="override [ai] provider")
            sp.add_argument("--model", help="override [ai] model")
            sp.add_argument("--lang", help="override [collection] output_language, e.g. Spanish")
        if select:
            sp.add_argument("--only", nargs="+", metavar="ID", help="only these item ids")
            sp.add_argument("--limit", type=int, help="only the first N items")
            sp.add_argument("--force", action="store_true", help="redo even if cached")

    sp = sub.add_parser("init", help="create a workspace with a commented config")
    sp.add_argument("dir", nargs="?", help="folder to create (default: current folder)")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("fetch", help="download a collection URL / export / URL list, or import a local folder")
    sp.add_argument("source")
    sp.add_argument("--collection", help="collection name (export: which collection to import)")
    sp.add_argument("--limit", type=int, help="only the first N posts")
    sp.set_defaults(func=cmd_fetch)

    sp = sub.add_parser("extract", help="transcribe audio, pick distinct frames, OCR, parse captions")
    common(sp, select=True)
    sp.set_defaults(func=cmd_extract)

    sp = sub.add_parser("understand", help="one AI call per reel → atomic claims with evidence")
    common(sp, ai=True, select=True)
    sp.set_defaults(func=cmd_understand)

    sp = sub.add_parser("synthesize", help="merge, de-duplicate, fact-check and score the whole collection")
    common(sp, ai=True)
    sp.add_argument("--retaxonomy", action="store_true", help="rebuild the table of contents from scratch")
    sp.set_defaults(func=cmd_synthesize)

    sp = sub.add_parser("render", help="write the Markdown handbook and JSON")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("run", help="everything: [fetch] → extract → understand → synthesize → render")
    sp.add_argument("source", nargs="?", help="collection URL, export, URL list or folder (omit to reuse items)")
    sp.add_argument("--collection", help="collection name (export: which collection to import)")
    sp.add_argument("--limit", type=int, help="only the first N posts")
    sp.add_argument("--provider", choices=sorted(PROVIDER_DEFAULTS))
    sp.add_argument("--model")
    sp.add_argument("--lang")
    sp.add_argument("--retaxonomy", action="store_true")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("status", help="what's been done so far")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("doctor", help="check ffmpeg, downloaders, ASR/OCR engines and the AI provider")
    common(sp, ai=True)
    sp.add_argument("--models", action="store_true", help="list every model the provider offers")
    sp.add_argument("--offline", action="store_true", help="don't contact the provider")
    sp.add_argument("--json", action="store_true", help="print the checks as JSON")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("preflight", help="check everything a run needs, with real tests: tools, disk space, graphics "
                                          "card, Instagram, speech recognition and the AI")
    sp.add_argument("--instagram", metavar="URL", help="a saved-collection link to test the Instagram login with")
    sp.add_argument("--json", action="store_true", help="also print the results as JSON")
    sp.set_defaults(func=cmd_preflight)

    sp = sub.add_parser("collections", help="list the collections inside an Instagram data export")
    sp.add_argument("export")
    sp.set_defaults(func=cmd_collections)

    sp = sub.add_parser("samples", help="create a folder of 7 synthetic sample reels to try reeldistill offline")
    sp.add_argument("dir", help="folder to create")
    sp.set_defaults(func=cmd_samples)

    sp = sub.add_parser("ui", help="open the reeldistill interface in your browser")
    sp.add_argument("--port", type=int, default=0, help="port to listen on (default: any free port)")
    sp.add_argument("--data-dir", help="where the app keeps its settings (default: your user data folder)")
    sp.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    sp.set_defaults(func=cmd_ui)
    return p


def cmd_samples(args) -> int:
    from .samples import SampleError, make_local_collection

    dest = Path(args.dir).expanduser()
    try:
        make_local_collection(dest)
    except SampleError as exc:
        log.error("%s", exc)
        return 2
    log.info("Created 7 sample reels in %s\nTry:  reeldistill -w sample-ws run \"%s\"", dest, dest)
    return 0


def cmd_ui(args) -> int:
    from .server.main import serve

    return serve(port=args.port, data_dir=args.data_dir, open_browser=not args.no_browser)


def main(argv: list[str] | None = None) -> int:
    _winfix.apply()
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    if args.events:
        control.set_sink(control.print_sink)
        root = Path(args.workspace).expanduser() if args.workspace else Path.cwd()
        control.set_stop_file(control.stop_file_for(root.resolve()))
    try:
        code = int(args.func(args) or 0)
    except KeyboardInterrupt:
        log.error("Interrupted. Progress is saved: rerun the same command to continue.")
        code = 130
    except control.Stopped:
        log.warning("Stopped. Progress is saved: run again to continue where it left off.")
        code = 130
        control.emit("stopped")
    finally:
        control.set_stop_file(None)
    control.emit("exit", code=code)
    control.set_sink(None)
    return code
