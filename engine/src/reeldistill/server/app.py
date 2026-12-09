"""HTTP API for the ReelDistill interface (FastAPI). Everything under /api needs the session token."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import __version__, models
from ..ingest import IngestError, list_collections, parse_export
from . import ai, collection_settings, ollama
from .instagram import parse_collection_url
from .jobs import JobError
from .service import Service, ServiceError, open_path

log = logging.getLogger("reeldistill.server")


class TokenGuard:
    """Pure ASGI middleware: localhost Host header only, and a bearer token (or ?token=) for /api."""

    HOSTS = ("127.0.0.1", "localhost", "::1")

    def __init__(self, app, token: str, extra_hosts: tuple[str, ...] = ()):
        self.app = app
        self.token = token
        self.hosts = self.HOSTS + tuple(extra_hosts)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        host = headers.get("host", "").rsplit(":", 1)[0].strip("[]")
        if host not in self.hosts:
            return await _deny(send, 403, "forbidden host")
        path = scope.get("path", "")
        if path.startswith("/api/") and path not in ("/api/health",):
            auth = headers.get("authorization", "")
            token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            if not token:
                from urllib.parse import parse_qs

                token = (parse_qs(scope.get("query_string", b"").decode()).get("token") or [""])[0]
            if not hmac.compare_digest(token.encode(), self.token.encode()):
                return await _deny(send, 401, "unauthorized")
        return await self.app(scope, receive, send)


async def _deny(send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class KeyBody(BaseModel):
    provider: str
    key: str = ""
    force: bool = False


class CheckBody(BaseModel):
    provider: str
    key: str = ""


class AIPatch(BaseModel):
    provider: str | None = None
    model: str | None = None
    synth_model: str | None = None
    video_mode: str | None = None
    grounded_verification: bool | None = None
    ollama_url: str | None = None
    openai_base_url: str | None = None


class NameBody(BaseModel):
    model: str = ""


class SessionBody(BaseModel):
    cookies: list[dict[str, Any]]
    user_agent: str = ""
    username: str = ""


class UrlBody(BaseModel):
    url: str


class UsernameBody(BaseModel):
    username: str


class InstagramMode(BaseModel):
    mode: str
    cookies_file: str = ""
    browser: str = "firefox"


class SourceBody(BaseModel):
    kind: str
    value: str = ""
    collection: str = ""


class CreateBody(BaseModel):
    name: str = ""
    language: str = ""
    source: SourceBody
    start: str | None = None


class PatchCollection(BaseModel):
    name: str | None = None
    language: str | None = None
    source: SourceBody | None = None


class RunBody(BaseModel):
    mode: str = "full"
    stage: str = ""
    only: list[str] = []
    force: bool = False
    retaxonomy: bool = False


class ReviewBody(BaseModel):
    status: str = ""
    note: str = ""
    correction: str = ""


class SettingsPatch(BaseModel):
    changes: dict[str, Any]


class AppSettingsPatch(BaseModel):
    library_dir: str | None = None
    default_language: str | None = None
    setup_done: bool | None = None


class PathBody(BaseModel):
    path: str


class TargetBody(BaseModel):
    target: str


# ---------------------------------------------------------------------------
# app
# ---------------------------------------------------------------------------

def create_app(service: Service, token: str, static_dir: Path | None = None, on_shutdown=None,
               on_ready=None, extra_hosts: tuple[str, ...] = ()) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        service.bus.bind(asyncio.get_running_loop())
        if on_ready:
            on_ready()
        yield
        service.bus.close()
        service.jobs.stop_all()

    app = FastAPI(title="ReelDistill", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def _service_error(_request: Request, exc: ServiceError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(JobError)
    async def _job_error(_request: Request, exc: JobError):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    # -- meta -------------------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__, "desktop": service.desktop}

    @app.post("/api/shutdown")
    def shutdown():
        service.jobs.stop_all()
        service.bus.close()
        if on_shutdown:
            on_shutdown()
        return {"ok": True}

    # -- setup ------------------------------------------------------------------------
    @app.get("/api/setup")
    def setup():
        return service.setup_status()

    @app.get("/api/settings")
    def get_settings():
        s = service.app.settings()
        return {"settings": s, "library_dir": str(service.app.library_dir), "data_dir": str(service.app.dir),
                "models_dir": str(service.app.models_dir), "logs_dir": str(service.app.logs_dir)}

    @app.put("/api/settings")
    def put_settings(body: AppSettingsPatch):
        patch = {k: v for k, v in body.model_dump().items() if v is not None}
        if "library_dir" in patch and patch["library_dir"]:
            p = Path(patch["library_dir"]).expanduser()
            try:
                p.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ServiceError(f"Can't use that folder: {exc}") from exc
        service.app.update_settings(patch)
        return get_settings()

    @app.post("/api/open-folder")
    def open_folder(body: TargetBody):
        targets = {"library": service.app.library_dir, "logs": service.app.logs_dir, "data": service.app.dir,
                   "models": service.app.models_dir}
        path = targets.get(body.target)
        if path is None:
            raise ServiceError("Unknown folder.")
        Path(path).mkdir(parents=True, exist_ok=True)
        open_path(Path(path))
        return {"path": str(path)}

    # -- AI ---------------------------------------------------------------------------
    @app.get("/api/ai")
    def ai_status():
        return service.ai_status()

    @app.post("/api/ai/check")
    def ai_check(body: CheckBody):
        return service.ai_check(body.provider, body.key)

    @app.post("/api/ai/key")
    def ai_key(body: KeyBody):
        return service.ai_save_key(body.provider, body.key, body.force)

    @app.delete("/api/ai/key/{provider}")
    def ai_key_delete(provider: str):
        service.keys.delete(provider)
        return service.ai_status()

    @app.put("/api/ai")
    def ai_put(body: AIPatch):
        return service.ai_update({k: v for k, v in body.model_dump().items() if v is not None})

    # -- speech model -----------------------------------------------------------------
    @app.get("/api/speech")
    def speech():
        return service.speech_status()

    @app.post("/api/speech/download")
    def speech_download(body: NameBody):
        return service.start_speech_download(body.model or models.DEFAULT_SPEECH_MODEL).snapshot()

    @app.post("/api/speech/gpu")
    def speech_gpu_download():
        return service.start_gpu_download().snapshot()

    @app.delete("/api/speech/gpu")
    def speech_gpu_remove():
        return service.remove_gpu_pack()

    @app.put("/api/speech")
    def speech_select(body: NameBody):
        service.app.update_settings({"speech": {"model": body.model}})
        return service.speech_status()

    # -- Ollama -----------------------------------------------------------------------
    @app.get("/api/ollama")
    def ollama_status():
        st = ollama.status(service.app.settings()["ai"].get("ollama_url"))
        st["recommended"] = ai.OLLAMA_RECOMMENDED
        return st

    @app.post("/api/ollama/start")
    def ollama_start():
        ok = ollama.start(service.app.settings()["ai"].get("ollama_url"))
        if not ok:
            raise ServiceError("Ollama didn't start. Is it installed?")
        return ollama_status()

    @app.post("/api/ollama/install")
    def ollama_install():
        return service.start_ollama_install().snapshot()

    @app.post("/api/ollama/pull")
    def ollama_pull(body: NameBody):
        return service.start_ollama_pull(body.model).snapshot()

    # -- Instagram --------------------------------------------------------------------
    @app.get("/api/instagram")
    def instagram():
        return service.instagram_status()

    @app.post("/api/instagram/session")
    def instagram_session(body: SessionBody):
        service.instagram.save(body.cookies, body.user_agent, body.username)
        if (service.app.settings().get("instagram") or {}).get("mode") != "app":
            service.app.update_settings({"instagram": {"mode": "app"}})
        return service.instagram_status()

    @app.post("/api/instagram/username")
    def instagram_username(body: UsernameBody):
        service.instagram.set_username(body.username.strip().lstrip("@"))
        return service.instagram_status()

    @app.delete("/api/instagram")
    def instagram_logout():
        service.instagram.clear()
        return service.instagram_status()

    @app.put("/api/instagram/mode")
    def instagram_mode(body: InstagramMode):
        if body.mode not in ("app", "firefox", "file"):
            raise ServiceError("Unknown login mode.")
        if body.mode == "file" and not Path(body.cookies_file).expanduser().exists():
            raise ServiceError("That cookies file doesn't exist.")
        service.app.update_settings({"instagram": {"mode": body.mode, "cookies_file": body.cookies_file,
                                                   "browser": body.browser}})
        return service.instagram_status()

    @app.post("/api/instagram/parse-url")
    def instagram_parse(body: UrlBody):
        info = parse_collection_url(body.url)
        return {"ok": bool(info), **(info or {})}

    @app.post("/api/instagram/check")
    def instagram_check(body: UrlBody):
        return service.start_instagram_check(body.url).snapshot()

    @app.post("/api/exports/inspect")
    def export_inspect(body: PathBody):
        try:
            entries = parse_export(Path(body.path).expanduser())
        except IngestError as exc:
            raise ServiceError(str(exc)) from exc
        return {"collections": [{"name": n, "count": c} for n, c in list_collections(entries).items()]}

    # -- collections ------------------------------------------------------------------
    @app.get("/api/collections")
    def collections():
        return service.list_collections()

    @app.post("/api/collections")
    def create_collection(body: CreateBody):
        return service.create_collection(body.name, body.language, body.source.model_dump(), body.start)

    @app.post("/api/collections/import")
    def import_collection(body: PathBody):
        return service.import_collection(body.path)

    @app.get("/api/collections/{cid}")
    def collection(cid: str):
        return service.summary(service._entry(cid))

    @app.patch("/api/collections/{cid}")
    def patch_collection(cid: str, body: PatchCollection):
        patch = body.model_dump(exclude_none=True)
        return service.update_collection(cid, patch)

    @app.delete("/api/collections/{cid}")
    def delete_collection(cid: str, delete_files: bool = False):
        service.delete_collection(cid, delete_files)
        return {"ok": True}

    @app.post("/api/collections/{cid}/run")
    def run(cid: str, body: RunBody):
        return service.start_run(cid, body.mode, body.stage, body.only, body.force, body.retaxonomy).snapshot()

    @app.post("/api/collections/{cid}/preflight")
    def preflight(cid: str):
        return service.start_preflight(cid).snapshot()

    @app.post("/api/collections/{cid}/stop")
    def stop(cid: str):
        service.stop_run(cid)
        return {"ok": True}

    @app.get("/api/collections/{cid}/runs")
    def runs(cid: str):
        return service.runs(cid)

    @app.get("/api/collections/{cid}/runs/{name}")
    def run_record(cid: str, name: str):
        return service.run_record(cid, name)

    @app.get("/api/collections/{cid}/items")
    def items(cid: str):
        return service.items(cid)

    @app.get("/api/collections/{cid}/items/{iid}")
    def item(cid: str, iid: str):
        return service.item_detail(cid, iid)

    @app.post("/api/collections/{cid}/items/{iid}/redo")
    def redo(cid: str, iid: str):
        return service.start_run(cid, "redo_item", only=[iid]).snapshot()

    @app.get("/api/collections/{cid}/handbook")
    def handbook(cid: str):
        return service.handbook(cid)

    @app.get("/api/collections/{cid}/reviews")
    def reviews(cid: str):
        return service.reviews(cid)

    @app.put("/api/collections/{cid}/reviews/{pid}")
    def set_review(cid: str, pid: str, body: ReviewBody):
        return service.set_review(cid, pid, body.model_dump())

    @app.delete("/api/collections/{cid}/reviews/{pid}")
    def delete_review(cid: str, pid: str):
        return service.set_review(cid, pid, None)

    @app.post("/api/collections/{cid}/render")
    def render(cid: str):
        return service.render(cid)

    @app.get("/api/collections/{cid}/settings")
    def collection_settings_get(cid: str):
        root = service.workspace(cid).root
        return {"schema": collection_settings.SCHEMA, "values": collection_settings.current_values(root),
                "redo": collection_settings.REDO}

    @app.put("/api/collections/{cid}/settings")
    def collection_settings_put(cid: str, body: SettingsPatch):
        root = service.workspace(cid).root
        try:
            values = collection_settings.update(root, body.changes)
        except KeyError as exc:
            raise ServiceError(f"Unknown setting {exc}") from exc
        except ValueError as exc:
            raise ServiceError(f"Bad value: {exc}") from exc
        entry = service._entry(cid)
        patch = {}
        if "collection.name" in body.changes and values.get("collection.name"):
            patch["name"] = values["collection.name"]
        if "collection.output_language" in body.changes:
            patch["language"] = values["collection.output_language"]
        if patch:
            service.app.update_collection(entry["id"], patch)
        return {"values": values}

    @app.get("/api/collections/{cid}/file")
    def file(cid: str, path: str):
        return FileResponse(service.file_path(cid, path))

    @app.post("/api/collections/{cid}/open")
    def open_target(cid: str, body: TargetBody):
        return {"path": service.open_target(cid, body.target)}

    # -- jobs & events ------------------------------------------------------------------
    @app.get("/api/jobs")
    def jobs():
        return [j.snapshot() for j in service.jobs.list()]

    @app.get("/api/jobs/{jid}")
    def job(jid: str):
        j = service.jobs.get(jid)
        if not j:
            raise ServiceError("Task not found.", 404)
        return j.snapshot(full=True)

    @app.post("/api/jobs/{jid}/stop")
    def stop_job(jid: str):
        j = service.jobs.get(jid)
        if not j:
            raise ServiceError("Task not found.", 404)
        root = None
        if j.kind == "run" and j.collection_id:
            entry = service.app.collection(j.collection_id)
            root = Path(entry["path"]) if entry else None
        service.jobs.stop(j, root)
        return j.snapshot()

    @app.get("/api/events")
    async def events(request: Request):
        q = service.bus.subscribe()

        async def stream():
            try:
                hello = {"type": "hello", "jobs": [j.snapshot() for j in service.jobs.list()]}
                yield f"data: {json.dumps(hello, default=str)}\n\n"
                while not service.bus.closed:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    if ev.get("type") == "bye":
                        break
                    yield f"data: {json.dumps(ev, default=str)}\n\n"
            finally:
                service.bus.unsubscribe(q)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # -- the interface itself ---------------------------------------------------------------
    if static_dir and Path(static_dir).is_dir():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="ui")
    else:
        @app.get("/")
        def no_ui():
            return JSONResponse({"detail": "The interface isn't built. Run `npm run build` in ui/."}, status_code=404)

    return TokenGuard(app, token, extra_hosts)  # type: ignore[return-value]
