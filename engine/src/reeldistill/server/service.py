"""What the API does, apart from HTTP: collections, runs, items, the handbook, setup status."""

from __future__ import annotations

import copy
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .. import __version__, checks, gpu, models
from ..config import CONFIG_NAME, Config
from ..store import Workspace, read_json, write_json
from . import ai, collection_settings, ollama
from .appdata import AppData
from .instagram import InstagramSession, parse_collection_url
from .jobs import EventBus, Job, JobError, JobManager, last_run, run_commands, save_run_record
from .keystore import KeyStore, mask

log = logging.getLogger("reeldistill.server")

TEST_RUN_SIZE = 5
SOURCE_KINDS = ("instagram", "folder", "export", "urls", "samples")


class ServiceError(RuntimeError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Service:
    def __init__(self, appdata: AppData, desktop: bool = False):
        self.app = appdata
        self.desktop = desktop
        self.keys = KeyStore(appdata.dir / "keys.json")
        self.instagram = InstagramSession(appdata.instagram_dir)
        self.bus = EventBus()
        self.jobs = JobManager(self.bus)
        self._cards: list[dict] | None = None

    # ------------------------------------------------------------------
    # configuration handed to every run
    # ------------------------------------------------------------------
    def overrides(self) -> list[str]:
        s = self.app.settings()
        pairs = ai.config_overrides(s)
        pairs += [f"extract.asr_model={s.get('speech', {}).get('model') or models.DEFAULT_SPEECH_MODEL}",
                  f"extract.asr_models_dir={self.app.models_dir}",
                  f"extract.asr_cuda_dir={gpu.pack_dir(self.app.models_dir)}"]
        ig = s.get("instagram", {})
        mode = ig.get("mode") or "app"
        if mode == "app":
            st = self.instagram.status()
            if st["cookies_file"]:
                pairs.append(f"fetch.cookies_file={st['cookies_file']}")
            if st["user_agent"]:
                pairs.append(f"fetch.user_agent={st['user_agent']}")
        elif mode == "file" and ig.get("cookies_file"):
            pairs.append(f"fetch.cookies_file={ig['cookies_file']}")
        elif mode == "firefox":
            pairs += ["fetch.cookies_file=", f"fetch.browser={ig.get('browser') or 'firefox'}"]
        return pairs

    def run_env(self) -> dict[str, str]:
        return self.keys.env_for_runs()

    def config_for(self, root: Path) -> Config:
        cfg = Config.load(root)
        cfg.apply_overrides(self.overrides(), source="app settings")
        return cfg

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------
    def ai_status(self) -> dict:
        s = self.app.settings()["ai"]
        provider = s.get("provider") or "gemini"
        keys = {}
        for p in ("gemini", "anthropic", "openai"):
            key, source = self.keys.resolve(p)
            keys[p] = {"configured": bool(key), "source": source, "masked": mask(key) if key else ""}
        needs_key = provider in ("gemini", "anthropic")
        ready = (not needs_key or keys.get(provider, {}).get("configured", False)) and provider in ai.PROVIDER_IDS
        model = s.get("model") or ai.PROVIDER_DEFAULTS.get(provider, {}).get("model", "")
        return {"provider": provider, "model": model, "synth_model": s.get("synth_model", ""),
                "video_mode": s.get("video_mode", "frames"),
                "grounded_verification": bool(s.get("grounded_verification")),
                "ollama_url": s.get("ollama_url", ""), "openai_base_url": s.get("openai_base_url", ""),
                "keys": keys, "ready": ready, "providers": ai.PROVIDERS, "keystore": self.keys.backend_name,
                "vision": ai.is_vision_model(provider, model)}

    def speech_status(self) -> dict:
        current = self.app.settings().get("speech", {}).get("model") or models.DEFAULT_SPEECH_MODEL
        catalog = []
        for m in models.SPEECH_MODELS:
            catalog.append(dict(m, **models.status(self.app.models_dir, m["id"])))
        st = models.status(self.app.models_dir, current)
        return {"model": current, "downloaded": st["downloaded"], "catalog": catalog,
                "models_dir": str(self.app.models_dir),
                "gpu": dict(gpu.status(self.app.models_dir), cards=self.nvidia_cards())}

    def nvidia_cards(self) -> list[dict]:
        """NVIDIA graphics cards (nvidia-smi), looked up once: they don't change while the app runs."""
        if self._cards is None:
            from ..preflight import nvidia_cards

            self._cards = nvidia_cards()
        return self._cards

    def instagram_status(self) -> dict:
        ig = self.app.settings().get("instagram", {})
        st = self.instagram.status()
        st["mode"] = ig.get("mode") or "app"
        st["browser"] = ig.get("browser") or "firefox"
        st["file"] = ig.get("cookies_file") or ""
        if st["mode"] == "firefox":
            st["connected"] = True
        elif st["mode"] == "file":
            st["connected"] = bool(st["file"]) and Path(st["file"]).expanduser().exists()
        return st

    def setup_status(self) -> dict:
        s = self.app.settings()
        cfg = Config()
        tools = checks.tool_checks(cfg)
        a, sp, ig = self.ai_status(), self.speech_status(), self.instagram_status()
        return {
            "version": __version__,
            "desktop": self.desktop,
            "environment": checks.environment(),
            "tools": tools,
            "tools_ok": all(t["ok"] is not False for t in tools),
            "ai": a,
            "speech": sp,
            "instagram": ig,
            "library_dir": str(self.app.library_dir),
            "data_dir": str(self.app.dir),
            "setup_done": bool(s.get("setup_done")),
            "default_language": s.get("default_language", "English"),
            "ready": a["ready"] and all(t["ok"] is not False for t in tools),
        }

    # ------------------------------------------------------------------
    # AI
    # ------------------------------------------------------------------
    def ai_check(self, provider: str, key: str = "") -> dict:
        settings_ai = self.app.settings()["ai"]
        if not key and provider in ("gemini", "anthropic", "openai"):
            key, _ = self.keys.resolve(provider)
        try:
            found = ai.list_models(provider, key.strip(), settings_ai)
        except ai.KeyCheckError as exc:
            return {"ok": False, "error": str(exc), "models": []}
        current = settings_ai.get("model") if settings_ai.get("provider") == provider else ""
        return {"ok": True, "models": sorted(found), "suggested": ai.pick_model(provider, found, current or "")}

    def ai_save_key(self, provider: str, key: str, force: bool = False) -> dict:
        key = (key or "").strip()
        if provider not in ("gemini", "anthropic", "openai"):
            raise ServiceError("This provider doesn't use a key.")
        if not key:
            raise ServiceError("Paste the key first.")
        result = self.ai_check(provider, key)
        if not result["ok"] and not force:
            return result
        self.keys.set(provider, key)
        patch: dict[str, Any] = {"provider": provider}
        if result.get("suggested"):
            patch["model"] = result["suggested"]
        self.app.update_settings({"ai": patch})
        result["status"] = self.ai_status()
        return result

    def ai_update(self, patch: dict) -> dict:
        allowed = {"provider", "model", "synth_model", "video_mode", "grounded_verification", "ollama_url",
                   "openai_base_url"}
        clean = {k: v for k, v in patch.items() if k in allowed}
        if "provider" in clean and clean["provider"] not in ai.PROVIDER_IDS:
            raise ServiceError("Unknown AI provider.")
        self.app.update_settings({"ai": clean})
        return self.ai_status()

    # ------------------------------------------------------------------
    # speech model / ollama jobs
    # ------------------------------------------------------------------
    def start_speech_download(self, name: str) -> Job:
        if name not in {m["id"] for m in models.SPEECH_MODELS} and name not in models.REPOS:
            raise ServiceError("Unknown speech model.")
        job = Job("speech_download", f"Downloading the speech model ({name})", meta={"model": name})

        def target(mgr: JobManager, job: Job) -> None:
            def progress(done: int, total: int) -> None:
                job.progress.update(label="Downloading the speech model", done=done, total=total,
                                    percent=round(100 * done / total, 1) if total else None)
                mgr.touch(job)

            try:
                models.download(self.app.models_dir, name, progress, job.stop_event.is_set)
            except models.Cancelled:
                job.status = "stopped"
                return
            except models.DownloadError as exc:
                job.status = "failed"
                job.message = str(exc)
                return
            self.app.update_settings({"speech": {"model": name}})
            job.message = "Speech model ready."

        return self.jobs.start(job, target)

    def start_gpu_download(self) -> Job:
        """NVIDIA's cuBLAS, so speech runs on the graphics card (see reeldistill.gpu)."""
        job = Job("gpu_download", "Downloading NVIDIA's graphics card library")

        def target(mgr: JobManager, job: Job) -> None:
            def progress(done: int, total: int) -> None:
                job.progress.update(label="Downloading NVIDIA's cuBLAS", done=done, total=total,
                                    percent=round(100 * done / total, 1) if total else None)
                mgr.touch(job)

            try:
                gpu.download(self.app.models_dir, progress, job.stop_event.is_set)
            except gpu.Cancelled:
                job.status = "stopped"
                return
            except gpu.DownloadError as exc:
                job.status = "failed"
                job.message = str(exc)
                return
            job.message = "Speech will use the graphics card from the next run."

        return self.jobs.start(job, target)

    def remove_gpu_pack(self) -> dict:
        if self.jobs.active(kind="gpu_download"):
            raise ServiceError("Wait for the download to finish, or stop it first.", 409)
        gpu.remove(self.app.models_dir)
        return self.speech_status()

    def start_ollama_install(self) -> Job:
        job = Job("ollama_install", "Installing Ollama")

        def target(mgr: JobManager, job: Job) -> None:
            def progress(label: str, done: int, total: int) -> None:
                job.progress.update(label=label, done=done, total=total,
                                    percent=round(100 * done / total, 1) if total else None)
                mgr.touch(job)

            ollama.install_windows(progress, job.stop_event.is_set)
            url = self.app.settings()["ai"].get("ollama_url")
            job.progress.update(label="Starting Ollama", percent=None)
            mgr.touch(job)
            if not ollama.start(url, wait=60):
                job.status = "failed"
                job.message = "Ollama was installed but didn't start. Open it from the Start menu."
                return
            job.message = "Ollama is installed and running."

        return self.jobs.start(job, target)

    def start_ollama_pull(self, model: str) -> Job:
        model = (model or "").strip()
        if not model:
            raise ServiceError("Choose a model.")
        job = Job("ollama_pull", f"Downloading {model} for Ollama", meta={"model": model})

        def target(mgr: JobManager, job: Job) -> None:
            url = self.app.settings()["ai"].get("ollama_url")
            if not ollama.start(url, wait=20):
                job.status = "failed"
                job.message = "Ollama isn't running."
                return

            def progress(label: str, done: int, total: int) -> None:
                job.progress.update(label=label.capitalize(), done=done, total=total,
                                    percent=round(100 * done / total, 1) if total else None)
                mgr.touch(job)

            ollama.pull(url, model, progress, job.stop_event.is_set)
            self.app.update_settings({"ai": {"provider": "ollama", "model": model}})
            job.message = f"{model} is ready."

        return self.jobs.start(job, target)

    # ------------------------------------------------------------------
    # Instagram check
    # ------------------------------------------------------------------
    def start_instagram_check(self, url: str) -> Job:
        info = parse_collection_url(url)
        if not info:
            raise ServiceError("That doesn't look like a saved-collection link.")
        job = Job("instagram_check", "Checking that the app can see your collection", meta={"url": info["url"]})
        overrides = self.overrides()

        def target(mgr: JobManager, job: Job) -> None:
            cfg = Config()
            cfg.apply_overrides(overrides)
            cmd = [sys.executable, "-m", "reeldistill._gdl", "--simulate", "--range", "1",
                   "-o", "extractor.instagram.max-posts=1"]
            if cfg.fetch.user_agent:
                cmd += ["--user-agent", cfg.fetch.user_agent]
            if cfg.fetch.cookies_file:
                cmd += ["--cookies", cfg.fetch.cookies_file]
            elif cfg.fetch.browser:
                cmd += ["--cookies-from-browser", cfg.fetch.browser]
            cmd.append(info["url"])
            from .jobs import child_env, popen_kwargs

            job.progress.update(label="Asking Instagram for the first post…", percent=None)
            mgr.touch(job)
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    env=child_env(), **popen_kwargs())
            job.proc = proc
            found = []
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip()
                if not line:
                    continue
                mgr.add_log(job, line, "error" if "[error]" in line else "warning" if "[warning]" in line else "info")
                if not line.startswith("["):
                    found.append(line)
            code = proc.wait()
            if job.stop_event.is_set():
                job.status = "stopped"
                return
            if code == 0 and found:
                job.result = {"ok": True, "sample": Path(found[0].lstrip("# ")).name}
                job.message = "The app can see your collection."
            else:
                job.status = "failed"
                job.result = {"ok": False}
                job.message = (job.problems[0]["title"] if job.problems
                               else "Instagram didn't return any post from that collection.")

        return self.jobs.start(job, target)

    # ------------------------------------------------------------------
    # collections
    # ------------------------------------------------------------------
    def _entry(self, cid: str) -> dict:
        entry = self.app.collection(cid)
        if not entry:
            raise ServiceError("Collection not found.", 404)
        return entry

    def workspace(self, cid: str) -> Workspace:
        return Workspace(Path(self._entry(cid)["path"]))

    def summary(self, entry: dict) -> dict:
        root = Path(entry["path"])
        out = dict(entry)
        out["exists"] = (root / CONFIG_NAME).exists() or (root / "items").exists()
        counts = {"items": 0, "extracted": 0, "understood": 0, "with_knowledge": 0}
        handbook = None
        if out["exists"]:
            ws = Workspace(root)
            items_dir = ws.items_dir
            if items_dir.exists():
                for d in items_dir.iterdir():
                    if (d / "item.json").exists():
                        counts["items"] += 1
                        if (d / "extraction.json").exists():
                            counts["extracted"] += 1
                        if (d / "card.json").exists():
                            counts["understood"] += 1
            kb = read_json(ws.synth_dir / "kb.json")
            if kb:
                st = kb.get("stats", {})
                handbook = {"points": st.get("points"), "sections": len(kb.get("sections", [])),
                            "raw_claims": st.get("raw_claims"), "authors": st.get("authors"),
                            "generated_at": kb.get("generated_at"), "model": kb.get("model"),
                            "title": kb.get("collection"),
                            "contradictions": len(kb.get("contradictions", []))}
            outs = sorted(ws.out_dir.glob("*.md")) if ws.out_dir.exists() else []
            out["outputs"] = {"markdown": str(outs[0]) if outs else "",
                              "json": str(outs[0].with_suffix(".json")) if outs else ""}
        out["counts"] = counts
        out["handbook"] = handbook
        out["last_run"] = last_run(root) if out["exists"] else {}
        active = self.jobs.active(collection_id=entry["id"])
        out["active_job"] = active[0].snapshot() if active else None
        return out

    def list_collections(self) -> list[dict]:
        rows = [self.summary(e) for e in self.app.collections()]
        rows.sort(key=lambda r: (r.get("last_run", {}).get("ended_at") or r.get("created_at") or ""), reverse=True)
        return rows

    def _validate_source(self, source: dict) -> dict:
        kind = source.get("kind")
        value = str(source.get("value") or "").strip()
        if kind not in SOURCE_KINDS:
            raise ServiceError("Choose where the reels come from.")
        if kind == "instagram":
            info = parse_collection_url(value)
            if not info:
                raise ServiceError("That doesn't look like a saved-collection link. It should look like "
                                   "instagram.com/you/saved/collection-name/1234567890/")
            return {"kind": kind, "value": info["url"], "title": info["title"], "username": info["username"]}
        if kind == "samples":
            return {"kind": kind, "value": ""}
        p = Path(value).expanduser()
        if not p.exists():
            raise ServiceError(f"Couldn't find {value}.")
        if kind == "folder" and not p.is_dir():
            raise ServiceError("Choose a folder.")
        out = {"kind": kind, "value": str(p.resolve())}
        if kind == "export":
            out["collection"] = str(source.get("collection") or "")
        return out

    def create_collection(self, name: str, language: str, source: dict, start: str | None = None) -> dict:
        src = self._validate_source(source)
        name = (name or "").strip() or src.get("title") or src.get("collection") or (
            "Sample reels" if src["kind"] == "samples" else Path(src.get("value") or "Collection").stem)
        language = (language or self.app.settings().get("default_language") or "English").strip()
        root = self.app.new_workspace_path(name)
        Workspace(root).ensure()
        collection_settings.ensure_config(root, name=name, language=language)
        if src["kind"] == "samples":
            src["value"] = str(root / "sample-reels")
        entry = self.app.add_collection(name, root, src, language)
        if src["kind"] == "instagram" and src.get("username"):
            self.instagram.set_username(src["username"])
        result: dict[str, Any] = {"collection": self.summary(entry)}
        if start in ("test", "full"):
            result["job"] = self.start_run(entry["id"], mode=start).snapshot()
        return result

    def import_collection(self, path: str) -> dict:
        root = Path(path).expanduser().resolve()
        if not (root / CONFIG_NAME).exists() and not (root / "items").exists():
            raise ServiceError("That folder isn't a reeldistill workspace (no reeldistill.toml).")
        if any(Path(c["path"]).resolve() == root for c in self.app.collections()):
            raise ServiceError("That collection is already in the list.")
        cfg = Config.load(root)
        entry = self.app.add_collection(cfg.collection.name or root.name, root, {"kind": "none", "value": ""},
                                        cfg.collection.output_language)
        return self.summary(entry)

    def update_collection(self, cid: str, patch: dict) -> dict:
        entry = self._entry(cid)
        clean: dict[str, Any] = {}
        if "name" in patch and str(patch["name"]).strip():
            clean["name"] = str(patch["name"]).strip()
            collection_settings.update(Path(entry["path"]), {"collection.name": clean["name"]})
        if "language" in patch and str(patch["language"]).strip():
            clean["language"] = str(patch["language"]).strip()
            collection_settings.update(Path(entry["path"]), {"collection.output_language": clean["language"]})
        if "source" in patch and patch["source"]:
            clean["source"] = self._validate_source(patch["source"])
        updated = self.app.update_collection(cid, clean) or entry
        return self.summary(updated)

    def delete_collection(self, cid: str, delete_files: bool = False) -> None:
        entry = self._entry(cid)
        if self.jobs.active(collection_id=cid):
            raise ServiceError("Stop the running task first.")
        self.app.remove_collection(cid)
        if delete_files:
            root = Path(entry["path"]).resolve()
            if (root / CONFIG_NAME).exists() and root != Path(root.anchor) and len(root.parts) > 2:
                shutil.rmtree(root, onerror=_force_remove)

    # ------------------------------------------------------------------
    # runs
    # ------------------------------------------------------------------
    def commands_for(self, entry: dict, mode: str, stage: str = "", only: list[str] | None = None,
                     force: bool = False, retaxonomy: bool = False) -> list[list[str]]:
        src = entry.get("source") or {}
        kind, value = src.get("kind"), src.get("value") or ""
        fetchable = kind in SOURCE_KINDS and bool(value)

        def source_args() -> list[str]:
            args = [value]
            if kind == "export" and src.get("collection"):
                args += ["--collection", src["collection"]]
            return args

        if mode in ("test", "full"):
            cmd = ["run"] + (source_args() if fetchable else [])
            if mode == "test":
                cmd += ["--limit", str(TEST_RUN_SIZE)]
            if retaxonomy:
                cmd.append("--retaxonomy")
            return [cmd]
        if mode == "process":  # everything already downloaded, no fetch
            return [["run"] + (["--retaxonomy"] if retaxonomy else [])]
        if mode == "redo_item":
            ids = only or []
            return [["extract", "--only", *ids], ["understand", "--only", *ids, "--force"], ["synthesize"], ["render"]]
        if mode == "stage":
            if stage == "fetch":
                if not fetchable:
                    raise ServiceError("This collection has no source to download from.")
                return [["fetch"] + source_args()]
            if stage in ("extract", "understand"):
                cmd = [stage] + (["--only", *only] if only else []) + (["--force"] if force else [])
                return [cmd]
            if stage == "synthesize":
                return [["synthesize"] + (["--retaxonomy"] if retaxonomy else []), ["render"]]
            if stage == "render":
                return [["render"]]
        raise ServiceError("Unknown run type.")

    def start_run(self, cid: str, mode: str = "full", stage: str = "", only: list[str] | None = None,
                  force: bool = False, retaxonomy: bool = False) -> Job:
        entry = self._entry(cid)
        root = Path(entry["path"])
        needs_ai = mode != "stage" or stage in ("understand", "synthesize")
        if needs_ai and not self.ai_status()["ready"]:
            raise ServiceError("Set up the AI first (Settings → AI).")
        commands = self.commands_for(entry, mode, stage, only, force, retaxonomy)
        titles = {"test": f"Test run on {TEST_RUN_SIZE} reels", "full": "Full run", "process": "Process downloaded reels",
                  "redo_item": "Redo one reel", "stage": f"Run step: {stage}"}
        job = Job("run", titles.get(mode, "Run"), collection_id=cid,
                  meta={"mode": mode, "stage": stage, "only": only or [], "collection": entry["name"]})
        overrides, env = self.overrides(), self.run_env()
        src = entry.get("source") or {}

        speech = self.speech_status()
        if not speech["downloaded"] and src.get("kind") != "samples" and mode not in ("stage",):
            job.problems.append({"title": "Speech recognition isn't downloaded yet",
                                 "message": "This run reads frames, on-screen text and captions, but not what's said "
                                            "out loud. Reels are transcribed on the next run after the download.",
                                 "action": "setup_speech", "level": "info", "text": "", "stage": ""})

        def target(mgr: JobManager, job: Job) -> None:
            if src.get("kind") == "samples" and not Path(src["value"]).exists():
                from ..samples import make_local_collection

                job.progress.update(label="Making the sample reels…", percent=None)
                mgr.touch(job)
                make_local_collection(Path(src["value"]))
            run_commands(mgr, job, root, commands, overrides, env)

        def finish(job: Job) -> None:
            save_run_record(root, job)

        try:
            return self.jobs.start(job, target, on_finish=finish)
        except JobError as exc:
            raise ServiceError(str(exc), 409) from exc

    def start_preflight(self, cid: str) -> Job:
        """Check everything a run of this collection needs, with real tests (see reeldistill.preflight)."""
        entry = self._entry(cid)
        root = Path(entry["path"])
        src = entry.get("source") or {}
        args = ["preflight"]
        if src.get("kind") == "instagram" and src.get("value"):
            args += ["--instagram", src["value"]]
        job = Job("preflight", "Checking everything", collection_id=cid, meta={"collection": entry["name"]})
        overrides, env = self.overrides(), self.run_env()

        def target(mgr: JobManager, job: Job) -> None:
            job.progress.update(label="Starting the checks…", percent=None)
            mgr.touch(job)
            code = run_commands(mgr, job, root, [args], overrides, env)
            checks = job.result.get("checks") or []
            if job.status == "stopped" or not checks:
                return
            # A check that crashed the process (a native library, say) still gets an answer, and so do the rest.
            unfinished = [c for c in checks if c.get("status") in ("pending", "running")]
            for c in checks:
                if c.get("status") == "running":
                    c.update(status="error", action="none",
                             detail=f"This check stopped the checking process (exit code {code}), so it has no answer.",
                             fix="Check again. If it happens again, the run would stop here too: the log has details.")
                elif c.get("status") == "pending":
                    c.update(status="skipped", detail="Not checked, because an earlier check stopped the process.")
            errors = [c for c in checks if c.get("status") == "error"]
            warnings = [c for c in checks if c.get("status") == "warning"]
            job.status = "done" if not unfinished else "failed"
            job.problems = []  # the checks say it better than log hints
            if unfinished:
                job.message = "The checks stopped early. See the details below."
            elif errors:
                job.message = (f"{len(errors)} thing{'s' if len(errors) != 1 else ''} to fix before running: "
                               + ", ".join(c['label'] for c in errors) + ".")
            elif warnings:
                job.message = "Ready to run, with " + (f"{len(warnings)} suggestions." if len(warnings) > 1
                                                       else "one suggestion.")
            else:
                job.message = "Everything works. Ready to run."
            job.result["ok"] = not errors and not unfinished

        try:
            return self.jobs.start(job, target)
        except JobError as exc:
            raise ServiceError(str(exc), 409) from exc

    def stop_run(self, cid: str) -> None:
        entry = self._entry(cid)
        for job in self.jobs.active(collection_id=cid):
            self.jobs.stop(job, Path(entry["path"]))

    def runs(self, cid: str) -> list[dict]:
        root = Path(self._entry(cid)["path"]) / "state" / "runs"
        out = []
        for p in sorted(root.glob("*.json"), reverse=True) if root.exists() else []:
            data = read_json(p, {}) or {}
            data.pop("log", None)
            data["file"] = p.name
            out.append(data)
        return out

    def run_record(self, cid: str, name: str) -> dict:
        root = Path(self._entry(cid)["path"]) / "state" / "runs"
        p = (root / name).resolve()
        if p.parent != root.resolve() or not p.exists():
            raise ServiceError("Run not found.", 404)
        return read_json(p, {}) or {}

    # ------------------------------------------------------------------
    # items
    # ------------------------------------------------------------------
    def _failed_ids(self, root: Path) -> dict[str, str]:
        lr = last_run(root)
        return {f.get("item"): f"{f.get('stage')}: {f.get('detail', '')}" for f in lr.get("failed_items", [])
                if f.get("item")}

    def items(self, cid: str) -> list[dict]:
        ws = self.workspace(cid)
        failed = self._failed_ids(ws.root)
        rows = []
        for it in ws.items():
            d = ws.item_dir(it["id"])
            ex = read_json(d / "extraction.json") or {}
            card = read_json(d / "card.json") or {}
            frames = (ex.get("visual") or {}).get("frames") or []
            thumb = frames[0]["path"] if frames else next(
                (m["path"] for m in it.get("media", []) if m.get("kind") == "image"), "")
            status = "understood" if card else "extracted" if ex else "downloaded"
            problem = failed.get(it["id"], "")
            if problem and not card:
                status = "failed"
            rows.append({
                "id": it["id"], "url": it.get("url", ""), "author": it.get("author", ""), "type": it.get("type", ""),
                "caption": (it.get("caption") or "")[:300], "posted_at": it.get("posted_at", ""),
                "status": status, "problem": problem, "thumb": thumb,
                "duration": ex.get("duration"), "claims": len(card.get("claims", [])) if card else None,
                "summary": card.get("summary", "") if card else "",
                "promo": bool((card.get("promo") or {}).get("is_promotional")) if card else False,
                "warnings": ex.get("warnings", [])[:3],
            })
        return rows

    def item_detail(self, cid: str, iid: str) -> dict:
        ws = self.workspace(cid)
        it = ws.load(iid, "item.json")
        if not it:
            raise ServiceError("Reel not found.", 404)
        return {"item": it, "extraction": ws.load(iid, "extraction.json") or None,
                "card": ws.load(iid, "card.json") or None}

    # ------------------------------------------------------------------
    # handbook & reviews
    # ------------------------------------------------------------------
    def handbook(self, cid: str) -> dict:
        from ..render import apply_reviews

        ws = self.workspace(cid)
        kb = read_json(ws.synth_dir / "kb.json")
        if not kb:
            raise ServiceError("No handbook yet: run the collection first.", 404)
        kb = copy.deepcopy(kb)
        reviews = read_json(ws.root / "reviews.json", {}) or {}
        ai_verdicts = {pid: copy.deepcopy(p.get("verification") or {}) for pid, p in kb["points"].items()}
        apply_reviews(kb, reviews)
        for pid, p in kb["points"].items():
            if pid in reviews:
                p["ai_verification"] = ai_verdicts.get(pid)
        kb.pop("_scoring", None)
        summary = self.summary(self._entry(cid))
        kb["reviews"] = reviews
        kb["outputs"] = summary.get("outputs", {})
        return kb

    def reviews(self, cid: str) -> dict:
        return read_json(self.workspace(cid).root / "reviews.json", {}) or {}

    def set_review(self, cid: str, pid: str, review: dict | None) -> dict:
        ws = self.workspace(cid)
        path = ws.root / "reviews.json"
        data = read_json(path, {}) or {}
        if review and (review.get("status") or review.get("note") or review.get("correction")):
            data[pid] = {k: str(review.get(k) or "") for k in ("status", "note", "correction") if review.get(k)}
        else:
            data.pop(pid, None)
        write_json(path, data)
        return data

    def render(self, cid: str) -> dict:
        from ..render import render

        ws = self.workspace(cid)
        try:
            md_path, json_path = render(ws, self.config_for(ws.root))
        except FileNotFoundError as exc:
            raise ServiceError(str(exc), 404) from exc
        return {"markdown": str(md_path), "json": str(json_path)}

    # ------------------------------------------------------------------
    # files
    # ------------------------------------------------------------------
    def file_path(self, cid: str, rel: str) -> Path:
        ws = self.workspace(cid)
        root = ws.root.resolve()
        p = (root / rel).resolve()
        if root not in p.parents and p != root:
            raise ServiceError("Not allowed.", 403)
        if not p.is_file():
            raise ServiceError("File not found.", 404)
        return p

    def open_target(self, cid: str, target: str) -> str:
        ws = self.workspace(cid)
        summary = self.summary(self._entry(cid))
        if target == "folder":
            path = ws.root
        elif target in ("markdown", "json"):
            value = (summary.get("outputs") or {}).get(target) or ""
            path = Path(value)
            if not value or not path.is_file():
                raise ServiceError("Run the collection first: there's no handbook file yet.", 404)
        else:
            raise ServiceError("Unknown target.")
        open_path(path)
        return str(path)


def open_path(path: Path) -> None:
    """Open a folder, or a file in its default app. A file type with no app (often .md on Windows) is shown
    selected in its folder instead, so the person can pick an app."""
    path = Path(path)
    try:
        if sys.platform == "win32":
            try:
                os.startfile(str(path))  # type: ignore[attr-defined]
            except OSError:
                if not path.is_file():
                    raise
                subprocess.Popen(f'explorer /select,"{path}"')  # explorer wants exactly this quoting
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise ServiceError(f"Couldn't open {path}: {exc}") from exc


def _force_remove(func, path, _exc_info) -> None:
    """rmtree helper: clear the read-only flag (common on Windows for downloaded files) and try again."""
    try:
        os.chmod(path, 0o700)
        func(path)
    except OSError:
        pass
