"""ANAE HTTP service (M2.5-08).

Thin FastAPI adapter over the formal Python SDK: one process-wide ``Sdk`` owns
the native library and registered module catalog; every open project is exactly
one ``ProjectSession``. The service adds HTTP status/error mapping, JSON
projections (never raw PCM objects) and audio responses on top of the SDK; all
editing, revision, event and rendering rules stay in the SDK/Core.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from fastapi import Body, FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parents[2]
CORE_PYTHON = ROOT / "packages" / "anae-core" / "python"
SERVICE_DIR = Path(__file__).resolve().parent
SDK = None  # set lazily by create_app


STATUS = {
    "NOT_FOUND": 404,
    "REVISION_CONFLICT": 409,
    "LOCKED_SCOPE": 423,
    "UNSUPPORTED_CAPABILITY": 422,
    "INVALID_SCHEMA": 422,
    "INVALID_GRAPH": 422,
    "UNKNOWN_MODULE": 422,
    "CANCELLED": 408,
    "INTERNAL": 500,
    # M3-04 SoundPlan failures. A plan is rejected before any graph write, so
    # these never leave the project half-edited.
    "PLAN_INVALID": 422,
    "PLAN_OVER_BUDGET": 422,
    "PLAN_UNKNOWN_MODULE": 422,
    "PLAN_UNSUPPORTED_VERSION": 409,
    "PLAN_LOCKED": 423,
}


def _failure_status(error: Mapping[str, Any]) -> int:
    return STATUS.get(str(error.get("code")), 422)


def value_response(value: Any, headers: Optional[Mapping[str, str]] = None) -> JSONResponse:
    return JSONResponse({"ok": True, "value": value},
                        headers={"Cache-Control": "no-store", **(headers or {})})


def result_response(result: Mapping[str, Any], headers: Optional[Mapping[str, str]] = None) -> JSONResponse:
    if result.get("ok"):
        return value_response(result.get("value"), headers)
    error = result.get("error") or {"code": "INTERNAL", "message": "unknown service failure"}
    return JSONResponse({"ok": False, "error": error},
                        status_code=_failure_status(error),
                        headers={"Cache-Control": "no-store", **(headers or {})})


def audio_response(wav: bytes, revision: Mapping[str, Any],
                   filename: Optional[str] = None,
                   frames: Optional[int] = None) -> Response:
    headers = {
        "Cache-Control": "no-store",
        **revision_headers(revision),
    }
    headers["X-ANAE-Wav-Sha256"] = hashlib.sha256(wav).hexdigest()
    headers["X-ANAE-Frames"] = str(int(frames) if frames is not None
                                   else max(0, (len(wav) - 44) // 2))
    if filename:
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return Response(wav, media_type="audio/wav", headers=headers)


def revision_headers(revision: Optional[Mapping[str, Any]]) -> dict:
    if not isinstance(revision, Mapping):
        return {}
    return {
        "X-ANAE-Graph-Revision": str(revision.get("graphRevision")),
        "X-ANAE-Definition-Revision": str(revision.get("definitionRevision")),
        "X-ANAE-Graph-Id": str(revision.get("graphId")),
    }


def project_summary(session: Any) -> dict:
    return {
        "sessionId": session.session_id,
        "revision": session.revision(),
        "graphId": session.revision().get("graphId"),
        "path": session.path,
    }


def graph_payload(session: Any) -> dict:
    return {
        "revision": session.revision(),
        "graph": session.read_graph(),
        "modules": session.modules(),
    }


def render_payload(rendered: Mapping[str, Any]) -> dict:
    """JSON projection of a render value (no PCM array / bytes / plan dict)."""

    value = rendered["value"]
    return {
        "revision": value.get("revision"),
        "revisionAfter": value.get("revisionAfter"),
        "sampleRate": value.get("sampleRate"),
        "channels": value.get("channels"),
        "frames": value.get("frames"),
        "durationSeconds": value.get("durationSeconds"),
        "wavBytes": value.get("wavBytes"),
        "wavSha256": value.get("wavSha256"),
        "stats": value.get("stats"),
        "renderAllocations": value.get("renderAllocations"),
        "blocks": value.get("blocks"),
        "elapsedMicroseconds": value.get("elapsedMicroseconds"),
    }


def analysis_payload(analyzed: Mapping[str, Any]) -> dict:
    value = analyzed["value"]
    return {
        "revision": value.get("revision"),
        "frames": value.get("frames"),
        "channels": value.get("channels"),
        "sampleRate": value.get("sampleRate"),
        "durationSeconds": value.get("durationSeconds"),
        "peak": value.get("peak"),
        "peakDbfs": value.get("peakDbfs"),
        "rms": value.get("rms"),
        "rmsDbfs": value.get("rmsDbfs"),
        "frequencyEstimateHz": value.get("frequencyEstimateHz"),
        "zeroCrossings": value.get("zeroCrossings"),
        "wavSha256": value.get("wavSha256"),
        "wavBytes": value.get("wavBytes"),
        "renderAllocations": value.get("renderAllocations"),
    }


def create_app(*, module_catalog_path: Optional[str] = None,
               library_path: Optional[str] = None,
               sessions_root: Optional[str] = None) -> FastAPI:
    import sys

    if str(CORE_PYTHON) not in sys.path:
        sys.path.insert(0, str(CORE_PYTHON))
    if str(SERVICE_DIR) not in sys.path:
        sys.path.insert(0, str(SERVICE_DIR))
    from anae_agent.routes import create_agent_router
    from anae_agent.service import AgentService
    from anae_agent import history as project_history
    from anae_agent import execution as execution_module
    from anae_agent import programming as sdk_programming
    from anae_agent import planning as sound_planning
    from anae_agent import soundplan
    from anae_agent.history import HistoryError
    from anae_sdk import create_sdk
    from anae_sdk.module_catalog import DEFAULT_CATALOG, load_module_catalog

    catalog_path = module_catalog_path or os.environ.get("ANAE_MODULE_CATALOG")
    catalog = load_module_catalog(catalog_path)
    catalog_file = Path(catalog_path) if catalog_path else DEFAULT_CATALOG
    # Studio locks are a product capability: node/layer locks must reach Core
    # instead of failing as UNSUPPORTED_CAPABILITY.
    sdk = create_sdk(catalog, library_path=library_path or os.environ.get("ANAE_NATIVE_LIBRARY"),
                     allow_node_lock=True, allow_layer_lock=True)
    # M3-03: one isolated execution service per process. Its capability probe
    # (AppContainer lowbox child) runs lazily on the first Agent draft, so
    # ordinary API usage never pays for it.
    execution_work_root = os.environ.get("ANAE_EXECUTION_WORK_ROOT", "").strip()
    execution_service = execution_module.ExecutionService(
        workspace_root=ROOT,
        core_python=CORE_PYTHON,
        catalog_path=Path(catalog_file),
        runner_path=SERVICE_DIR / "anae_agent" / "execution_runner.py",
        catalog=catalog,
        sdk=sdk,
        work_root=Path(execution_work_root).expanduser() if execution_work_root else None,
    )
    import atexit

    atexit.register(execution_service.close)
    root = Path(sessions_root or os.environ.get("ANAE_SESSIONS_DIR", "")).expanduser() if (
        sessions_root or os.environ.get("ANAE_SESSIONS_DIR")) else None
    sessions: dict = {}
    # M3-02c: confirmed-only drafts produced by the SDK programming skill.
    project_drafts: Dict[str, Dict[str, Any]] = {}
    drafts_lock = threading.RLock()
    # M3-04: validated sound design plans, one per draft task, kept per session.
    # Persistence lives in the project history bundle (``plans``), never in the
    # project file.
    project_plans: Dict[str, Dict[str, Any]] = {}
    plans_lock = threading.RLock()
    draft_tasks: Dict[str, Dict[str, Any]] = {}
    draft_tasks_lock = threading.RLock()
    # M2.5-08a: one authoritative open/save session per canonical project path.
    path_owners: Dict[str, str] = {}
    path_locks: Dict[str, threading.RLock] = {}
    app = FastAPI(title="ANAE HTTP API", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    # Loopback Studio dev servers (Vite) may use the documented `?api=` base
    # without a proxy; browsers preflight because of the JSON content type.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type"],
        expose_headers=["X-ANAE-Graph-Revision", "X-ANAE-Definition-Revision",
                        "X-ANAE-Graph-Id", "X-ANAE-Wav-Sha256", "X-ANAE-Frames",
                        "X-ANAE-Run-Id"],
    )
    app.state.sdk = sdk
    app.state.catalog = catalog
    app.state.execution = execution_service
    execution_service.warmup()
    app.state.sessions = sessions
    # M3-01: one model-provider service per process; settings live outside the
    # project documents and the API key never reaches the browser.
    agent_settings = os.environ.get("ANAE_AGENT_SETTINGS_FILE")
    agent = AgentService(settings_file=Path(agent_settings).expanduser()
                         if agent_settings else None)
    app.state.agent = agent
    app.include_router(create_agent_router(agent))

    # Optional sanitised request log for the agent family. Only method, path,
    # status code and duration are written; bodies, headers and keys never are.
    audit_path = os.environ.get("ANAE_AGENT_AUDIT_LOG", "").strip()
    if audit_path:
        audit_lock = threading.Lock()

        def write_audit(line: dict) -> None:
            try:
                with audit_lock, open(audit_path, "a", encoding="utf-8") as stream:
                    stream.write(json.dumps(line, ensure_ascii=False) + "\n")
            except OSError:
                pass

        @app.middleware("http")
        async def agent_audit(request, call_next):
            if not request.url.path.startswith("/api/anae/v1/agent"):
                return await call_next(request)
            started = time.monotonic()
            try:
                response = await call_next(request)
            except Exception:
                write_audit({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "method": request.method,
                             "path": request.url.path, "status": 500,
                             "ms": int((time.monotonic() - started) * 1000)})
                raise
            write_audit({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "method": request.method,
                         "path": request.url.path, "status": response.status_code,
                         "ms": int((time.monotonic() - started) * 1000)})
            return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _error):
        return result_response({"ok": False, "error": {
            "code": "INVALID_SCHEMA",
            "message": "Malformed request; expected the documented JSON envelope."
            + f" [{_error.errors()}]",
        }})

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request, error: StarletteHTTPException):
        code = "NOT_FOUND" if error.status_code == 404 else "INVALID_SCHEMA"
        status = 404 if error.status_code == 404 else 422
        return JSONResponse({"ok": False, "error": {
            "code": code,
            "message": str(error.detail) if error.detail else "Request failed.",
        }}, status_code=status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(Exception)
    async def unhandled_error(_request, error: Exception):
        return result_response({"ok": False, "error": {
            "code": "INTERNAL",
            "message": f"{type(error).__name__}: {error}",
        }})

    lock = threading.RLock()

    def canonical_path(path: str) -> str:
        """The process-wide identity of one project file (aliases collapse)."""

        try:
            return os.path.normcase(os.path.realpath(os.fspath(path)))
        except (OSError, ValueError):
            return os.path.normcase(os.path.abspath(os.fspath(path)))

    def path_lock_for(key: str) -> "threading.RLock":
        with lock:
            return path_locks.setdefault(key, threading.RLock())

    def path_owner(key: str) -> Optional[str]:
        with lock:
            return path_owners.get(key)

    def set_path_owner(key: str, session_id: str) -> None:
        with lock:
            path_owners[key] = session_id

    def release_path_owner(key: Optional[str], session_id: str) -> None:
        if not key:
            return
        with lock:
            if path_owners.get(key) == session_id:
                del path_owners[key]

    def locked_scope(message: str) -> JSONResponse:
        return JSONResponse({"ok": False, "error": {
            "code": "LOCKED_SCOPE", "message": message,
        }}, status_code=423, headers={"Cache-Control": "no-store"})

    def session_for(session_id: str):
        with lock:
            entry = sessions.get(session_id)
        return entry

    def remember(session: Any, path: Optional[str] = None,
                 path_key: Optional[str] = None) -> dict:
        trusted_shas: set = set()
        if isinstance(path, str) and path:
            current_sha = project_history.file_sha256(path)
            if current_sha:
                # The file this session opened is the trusted baseline; a file
                # replaced behind the session's back never enters this set.
                trusted_shas.add(current_sha)
        with lock:
            sessions[session.session_id] = {"session": session,
                                            "lock": threading.RLock(),
                                            "mutations": {},
                                            "pathKey": path_key,
                                            "trustedFileShas": trusted_shas,
                                            "historyDistrusted": False}
        summary = project_summary(session)
        summary["path"] = path
        return summary

    def session_lock(entry: dict) -> "threading.RLock":
        return entry.get("lock") or lock

    def mutation_id(body: Mapping[str, Any], key: str,
                    operations: list) -> tuple[Optional[str], str]:
        identifier = body.get(key)
        if not isinstance(identifier, str) or not identifier:
            return None, ""
        digest = hashlib.sha256(json.dumps(
            {"operations": operations,
             "expectedRevision": body.get("expectedRevision"),
             "expectedGraphRevision": body.get("expectedGraphRevision"),
             "expectedDefinitionRevision": body.get("expectedDefinitionRevision")},
            sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        return identifier, digest

    def replay_cached(entry: dict, identifier: Optional[str], digest: str) -> Optional[JSONResponse]:
        """Return the stored result for an identical retry, or a conflict."""

        if identifier is None:
            return None
        cached = entry["mutations"].get(identifier)
        if cached is None:
            return None
        if cached["digest"] != digest:
            return result_response({"ok": False, "error": {
                "code": "INVALID_GRAPH",
                "message": f"command/edit id {identifier} was already used with a different payload.",
            }})
        session = entry["session"]
        return value_response({**cached["value"], "replayed": True},
                              revision_headers(cached["value"].get("revision")))

    def remember_mutation(entry: dict, identifier: Optional[str],
                          digest: str, value: Mapping[str, Any]) -> None:
        if identifier is not None:
            entry["mutations"][identifier] = {"digest": digest, "value": dict(value)}

    @app.get("/api/anae/v1/healthz")
    def healthz() -> JSONResponse:
        described = sdk.native_library()
        native: dict = {"loaded": bool(described.get("ok"))}
        if described.get("ok"):
            native.update(described["value"])
            actual = described["value"].get("sha256")
            build_path = ROOT / "work" / "m2-5-native-engine" / "build" / "build.json"
            build_sha = None
            if build_path.exists():
                try:
                    build = json.loads(build_path.read_text(encoding="utf-8-sig"))
                    entry = next((item for item in build.get("artifacts", [])
                                  if item.get("name") == "anae-native.dll"), {})
                    build_sha = entry.get("sha256")
                except (OSError, json.JSONDecodeError):
                    build_sha = None
            native["buildJsonSha256"] = build_sha
            native["matchesBuildFingerprint"] = actual == build_sha
        else:
            native["error"] = described.get("error")
        catalog_sha = None
        try:
            import hashlib
            catalog_sha = hashlib.sha256(catalog_file.read_bytes()).hexdigest()
        except OSError:
            pass
        return value_response({
            "service": "anae-api/1",
            "native": native,
            "moduleCatalog": {"count": len(catalog), "sha256": catalog_sha},
            "sessions": [project_summary(entry["session"])
                         for entry in list(sessions.values())],
        })

    @app.get("/api/anae/v1/modules")
    def list_modules() -> JSONResponse:
        return value_response({"modules": sdk.list_modules()["value"]})

    @app.post("/api/anae/v1/projects")
    def create_project(body: dict = Body(default={})) -> JSONResponse:
        graph_id = body.get("graphId", "http-project")
        seed = body.get("seed", 42)
        if not isinstance(graph_id, str) or not re.match(
                r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", graph_id):
            return _bad_request("graphId must match the SoundGraph Id pattern.")
        if isinstance(seed, bool) or not isinstance(seed, int):
            return _bad_request("seed must be an integer.")
        try:
            created = sdk.create_project(graph_id, seed=seed)
        except Exception as error:  # noqa: BLE001 - contract envelope, not a 500 body
            return result_response({"ok": False, "error": {
                "code": "INTERNAL", "message": f"{type(error).__name__}: {error}"}})
        if not created.get("ok"):
            return result_response(created)
        session = created["value"]
        return value_response(remember(session), revision_headers(session.revision()))

    def resolve_path(path: str) -> tuple[Optional[str], Optional[JSONResponse]]:
        """Resolve a caller path against the configured sessions root."""

        if root is None:
            return path, None
        target = (root / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
        if root.resolve() not in target.parents and target != root.resolve():
            return None, _bad_request("path escapes the configured sessions directory.")
        return str(target), None

    @app.post("/api/anae/v1/projects/open")
    def open_project(body: dict = Body(default={})) -> JSONResponse:
        path = body.get("path")
        if not isinstance(path, str) or not path:
            return result_response({"ok": False, "error": {
                "code": "INVALID_SCHEMA", "message": "open needs a project path."}})
        resolved, path_error = resolve_path(path)
        if path_error is not None:
            return path_error
        key = canonical_path(resolved)
        with path_lock_for(key):
            owner_id = path_owner(key)
            if owner_id is not None:
                owner = session_for(owner_id)
                if owner is not None:
                    session = owner["session"]
                    report = project_summary(session)
                    report["path"] = session.path
                    report["reused"] = True
                    report["diagnostics"] = unwrap_ok(session.diagnostics())
                    return value_response(report,
                                          revision_headers(session.revision()))
                release_path_owner(key, owner_id)
            opened = sdk.open_project(resolved)
            if not opened.get("ok"):
                return result_response(opened)
            session = opened["value"]
            report = remember(session, resolved, key)
            report["reused"] = False
            report["diagnostics"] = unwrap_ok(session.diagnostics())
            set_path_owner(key, session.session_id)
            return value_response(report, revision_headers(session.revision()))

    @app.get("/api/anae/v1/projects")
    def list_projects() -> JSONResponse:
        return value_response({"sessions": [
            {**project_summary(entry["session"]), "closed": entry["session"].closed}
            for entry in list(sessions.values())]})

    @app.get("/api/anae/v1/projects/{session_id}")
    def project_info(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        return value_response({
            **project_summary(session),
            "snapshot": session.snapshot(),
            "diagnostics": unwrap_ok(session.diagnostics()),
            "samples": unwrap_ok(session.samples()),
        }, revision_headers(session.revision()))

    @app.get("/api/anae/v1/projects/{session_id}/graph")
    def project_graph(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        return value_response(graph_payload(session), revision_headers(session.revision()))

    # -- Python code editor (M2.5-14 candidate) -----------------------------
    # The graph stays authoritative; these routes are the editor backend for
    # generated/user Python over the same ProjectSession.
    from anae import Catalog as FacadeCatalog
    from anae import Project as FacadeProject
    from anae import editor as facade_editor
    from anae.errors import AneError as FacadeError

    def facade_for(session: Any) -> Any:
        return FacadeProject.from_session(session, catalog=FacadeCatalog(catalog))

    def editor_failure(error: BaseException) -> JSONResponse:
        code = getattr(error, "code", "INTERNAL")
        message = getattr(error, "message", str(error)) or str(error)
        path = getattr(error, "path", None)
        return result_response({"ok": False, "error": {
            "code": code, "message": message, **({"path": path} if path else {})}})

    @app.get("/api/anae/v1/projects/{session_id}/code")
    def project_code(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        try:
            payload = facade_editor.code_payload(facade_for(session))
        except FacadeError as error:
            return editor_failure(error)
        return value_response(payload, revision_headers(session.revision()))

    @app.post("/api/anae/v1/projects/{session_id}/code/validate")
    def validate_project_code(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        source = body.get("source")
        if not isinstance(source, str):
            return _bad_request("code validate needs a `source` string.")
        try:
            payload = facade_editor.diagnose(facade_for(entry["session"]), source)
        except FacadeError as error:
            return editor_failure(error)
        return value_response(payload)

    @app.post("/api/anae/v1/projects/{session_id}/code/complete")
    def complete_project_code(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        source = body.get("source")
        offset = body.get("offset")
        if not isinstance(source, str) or isinstance(offset, bool) or not isinstance(offset, int):
            return _bad_request("code completion needs `source` and an integer `offset`.")
        try:
            payload = facade_editor.complete(facade_for(entry["session"]), source, offset)
        except FacadeError as error:
            return editor_failure(error)
        return value_response(payload)

    @app.post("/api/anae/v1/projects/{session_id}/code/preview")
    def preview_project_code(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        source = body.get("source")
        if not isinstance(source, str):
            return _bad_request("code preview needs a `source` string.")
        try:
            payload = facade_editor.preview(facade_for(entry["session"]), source)
        except FacadeError as error:
            return editor_failure(error)
        return value_response(payload, revision_headers(entry["session"].revision()))

    @app.post("/api/anae/v1/projects/{session_id}/code/apply")
    def apply_project_code(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        source = body.get("source")
        if not isinstance(source, str):
            return _bad_request("code apply needs a `source` string.")
        expected = body.get("expectedRevision")
        if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)):
            return _bad_request("expectedRevision must be an integer when present.")
        command_id = body.get("commandId")
        if command_id is not None and not isinstance(command_id, str):
            return _bad_request("commandId must be a string when present.")
        session = entry["session"]
        with session_lock(entry):
            try:
                payload = facade_editor.apply_code(
                    facade_for(session), source,
                    expected_revision=expected, command_id=command_id)
            except FacadeError as error:
                return editor_failure(error)
        return value_response(payload, revision_headers(session.revision()))

    @app.get("/api/anae/v1/projects/{session_id}/events")
    def project_events(session_id: str, after: int = Query(default=0)) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        result = entry["session"].events(after)
        return result_response(result, revision_headers(entry["session"].revision()))

    @app.post("/api/anae/v1/projects/{session_id}/commands")
    def apply_command(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        operations = body.get("operations")
        if not isinstance(operations, list) or not operations:
            return _bad_request("commands needs a non-empty operations array.")
        record_history = body.get("recordHistory", True)
        if not isinstance(record_history, bool):
            return _bad_request("recordHistory must be a boolean.")
        session = entry["session"]
        identifier, digest = mutation_id(body, "commandId", operations)
        with session_lock(entry):
            replay = replay_cached(entry, identifier, digest)
            if replay is not None:
                return replay
            applied = session.apply_operations(
                operations,
                command_id=body.get("commandId"),
                expected_revision=body.get("expectedRevision"),
                record_history=record_history,
            )
            if not applied.get("ok"):
                return result_response(applied)
            value = {
                "revision": session.revision(),
                "graph": applied["value"],
                "replayed": False,
                "history": session.history().get("value"),
            }
            remember_mutation(entry, identifier, digest, value)
        return value_response(value, revision_headers(session.revision()))

    @app.post("/api/anae/v1/projects/{session_id}/edits")
    def commit_edit(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        operations = body.get("operations")
        if not isinstance(operations, list) or not operations:
            return _bad_request("edits needs a non-empty operations array.")
        record_history = body.get("recordHistory", True)
        if not isinstance(record_history, bool):
            return _bad_request("recordHistory must be a boolean.")
        session = entry["session"]
        identifier, digest = mutation_id(body, "editId", operations)
        with session_lock(entry):
            replay = replay_cached(entry, identifier, digest)
            if replay is not None:
                return replay
            committed = session.commit_operations(
                operations,
                edit_id=body.get("editId"),
                expected_graph_revision=body.get("expectedGraphRevision"),
                expected_definition_revision=body.get("expectedDefinitionRevision"),
                record_history=record_history,
            )
            if not committed.get("ok"):
                return result_response(committed)
            value = committed["value"]
            result = {
                "revision": value["revision"],
                "graph": value["graph"],
                "definitions": value["definitions"],
                "receipt": value.get("receipt"),
                "replayed": value.get("replayed", False),
                "history": value.get("history"),
            }
            remember_mutation(entry, identifier, digest, result)
        return value_response(result, revision_headers(value["revision"]))

    @app.post("/api/anae/v1/projects/{session_id}/undo")
    def undo(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        with session_lock(entry):
            entry["mutations"].clear()
            undone = session.undo(
                expected_graph_revision=body.get("expectedGraphRevision"),
                expected_definition_revision=body.get("expectedDefinitionRevision"),
            )
            if not undone.get("ok"):
                return result_response(undone)
            value = undone["value"]
            return value_response({"revision": value["revision"], "graph": value["graph"],
                                   "receipt": value.get("receipt"),
                                   "history": value.get("history")},
                                  revision_headers(value["revision"]))

    @app.post("/api/anae/v1/projects/{session_id}/redo")
    def redo(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        """Re-apply the last undone operation (M2.5-10f-02)."""

        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        with session_lock(entry):
            entry["mutations"].clear()
            redone = session.redo(
                expected_graph_revision=body.get("expectedGraphRevision"),
                expected_definition_revision=body.get("expectedDefinitionRevision"),
            )
            if not redone.get("ok"):
                return result_response(redone)
            value = redone["value"]
            return value_response({"revision": value["revision"], "graph": value["graph"],
                                   "receipt": value.get("receipt"),
                                   "history": value.get("history")},
                                  revision_headers(value["revision"]))

    @app.get("/api/anae/v1/projects/{session_id}/history")
    def history(session_id: str) -> JSONResponse:
        """How many undo and redo steps this session can take right now."""

        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        with session_lock(entry):
            result = session.history()
        return result_response(result, revision_headers(session.revision()))

    @app.post("/api/anae/v1/projects/{session_id}/save")
    def save_project(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        path = body.get("path")
        if not isinstance(path, str) or not path:
            return _bad_request("save needs a path.")
        resolved, path_error = resolve_path(path)
        if path_error is not None:
            return path_error
        key = canonical_path(resolved)
        session = entry["session"]
        previous_path = session.path
        # Capture the binding *before* writing the project file: this is what
        # lets the save endpoint distinguish its own trusted write from an
        # external replacement (stored history SHA vs pre-save file SHA).
        graph_id_before = session.revision().get("graphId")
        pre_save_sha = project_history.file_sha256(resolved)
        history_before = project_history.history_binding(resolved, graph_id_before)
        trusted_shas = entry.setdefault("trustedFileShas", set())
        with path_lock_for(key):
            owner_id = path_owner(key)
            if owner_id is not None and owner_id != session.session_id:
                return locked_scope(
                    f"project path is already owned by another open session ({owner_id}).")
            with session_lock(entry):
                saved = session.save(resolved)
            if not saved.get("ok"):
                return result_response(saved)
            old_key = entry.get("pathKey")
            raw_path = saved["value"].get("path")
            saved_key = canonical_path(raw_path) if isinstance(raw_path, str) else key
            with lock:
                if old_key and old_key != saved_key and path_owners.get(old_key) == session.session_id:
                    del path_owners[old_key]
                path_owners[saved_key] = session.session_id
                entry["pathKey"] = saved_key
        post_save_sha = saved["value"].get("sha256")
        if isinstance(post_save_sha, str) and post_save_sha:
            trusted_shas.add(post_save_sha)
        value = dict(saved["value"])
        history_info: dict = {}
        save_as = (isinstance(previous_path, str) and bool(previous_path)
                   and isinstance(raw_path, str)
                   and canonical_path(previous_path) != saved_key)
        # M3-02b: a save-as starts a new project identity; copy the creative
        # history beside the new file too. A failure never rolls back the save.
        if save_as:
            graph_id = session.revision().get("graphId")
            try:
                copied = project_history.copy_history(previous_path, raw_path, graph_id)
                value["historyCopied"] = bool(copied.get("copied"))
                value["historyCopyReason"] = copied.get("reason")
                if copied.get("copied"):
                    history_info = {
                        "state": "ok",
                        "copied": True,
                        "savedAt": copied.get("savedAt"),
                        "versionId": copied.get("versionId"),
                        "revision": copied.get("revision", 0),
                        "projectKey": copied.get("projectKey"),
                        "previousFileShaMatched": True,
                        "needsRelink": False,
                        "fileSha256": post_save_sha,
                    }
                else:
                    target_binding = project_history.history_binding(raw_path, graph_id)
                    if target_binding.get("state") == "ok":
                        # A save-as over an existing unrelated history must not
                        # silently replace it.
                        history_info = {
                            "state": "mismatch",
                            "copied": False,
                            "savedAt": None,
                            "versionId": None,
                            "revision": 0,
                            "projectKey": target_binding.get("projectKey"),
                            "previousFileShaMatched": False,
                            "needsRelink": False,
                            "fileSha256": post_save_sha,
                        }
                    else:
                        history_info = {
                            "state": "missing" if target_binding.get("state") == "missing"
                            else target_binding.get("state", "missing"),
                            "copied": False,
                            "savedAt": None,
                            "versionId": None,
                            "revision": 0,
                            "projectKey": target_binding.get("projectKey"),
                            "previousFileShaMatched": True,
                            "needsRelink": False,
                            "fileSha256": post_save_sha,
                        }
            except (HistoryError, OSError) as error:
                value["historyCopied"] = False
                value["historyCopyReason"] = str(getattr(error, "message", error))
        if not history_info and isinstance(raw_path, str) and raw_path:
            # Plain save of an already-bound project identity. The stored file
            # SHA is compared with the pre-save SHA captured above:
            # - equal (or legacy missing SHA, or both SHAs belong to this
            #   session's own trusted save chain): the project write is trusted;
            #   the history version stays the same until Studio writes the
            #   relinked bundle, so retries can keep using the same CAS token;
            # - different while not part of the trusted chain: the file was
            #   replaced outside Studio and the history must stay isolated.
            state = history_before.get("state", "missing")
            stored_sha = history_before.get("fileSha256")
            # If the freshly saved file equals the file the history is bound to,
            # the binding is valid again even when a pre-save replacement was
            # detected (Studio restored the same content). Otherwise the save is
            # trusted only when both SHAs belong to this session's own chain.
            post_matches_stored = (
                state == "ok" and isinstance(post_save_sha, str)
                and stored_sha == post_save_sha)
            chain_trusted = (
                state == "ok" and (post_matches_stored or (
                    not entry.get("historyDistrusted") and (
                        stored_sha is None
                        or (isinstance(pre_save_sha, str)
                            and stored_sha == pre_save_sha)
                        or (stored_sha in trusted_shas
                            and isinstance(pre_save_sha, str)
                            and pre_save_sha in trusted_shas)))))
            if state == "ok" and chain_trusted:
                if post_matches_stored:
                    entry["historyDistrusted"] = False
                if isinstance(pre_save_sha, str):
                    trusted_shas.add(pre_save_sha)
                history_info = {
                    "state": "ok",
                    "copied": False,
                    "savedAt": history_before.get("savedAt"),
                    "versionId": history_before.get("versionId"),
                    "revision": history_before.get("revision", 0),
                    "projectKey": history_before.get("projectKey"),
                    "previousFileShaMatched": True,
                    "needsRelink": (stored_sha is not None
                                    and stored_sha != post_save_sha),
                    "fileSha256": post_save_sha,
                }
            elif state == "ok":
                entry["historyDistrusted"] = True
                history_info = {
                    "state": "mismatch",
                    "copied": False,
                    "savedAt": None,
                    "versionId": None,
                    "revision": 0,
                    "projectKey": history_before.get("projectKey"),
                    "previousFileShaMatched": False,
                    "needsRelink": False,
                    "fileSha256": post_save_sha,
                }
            elif state == "missing":
                history_info = {
                    "state": "missing",
                    "copied": False,
                    "savedAt": None,
                    "versionId": None,
                    "revision": 0,
                    "projectKey": history_before.get("projectKey"),
                    "previousFileShaMatched": True,
                    "needsRelink": False,
                    "fileSha256": post_save_sha,
                }
            else:
                history_info = {
                    "state": state,
                    "copied": False,
                    "savedAt": None,
                    "versionId": None,
                    "revision": 0,
                    "projectKey": history_before.get("projectKey"),
                    "previousFileShaMatched": False,
                    "needsRelink": False,
                    "fileSha256": post_save_sha,
                }
        value["history"] = history_info
        return value_response(value, revision_headers(saved["value"]["revision"]))

    # -- M3-02b: project-side creative history ---------------------------

    def history_failure(error: HistoryError) -> JSONResponse:
        # HistoryError carries its own public status (409 conflict, 413 too
        # large, 503 unavailable); keep it instead of collapsing everything to
        # the generic 422 so clients can distinguish stale writes.
        return JSONResponse({"ok": False, "error": error.to_dict()},
                            status_code=error.status)

    @app.get("/api/anae/v1/projects/{session_id}/project-history")
    def get_project_history(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        graph_id = session.revision().get("graphId")
        path = session.path
        if not isinstance(path, str) or not path:
            return value_response({
                "bundle": project_history.empty_bundle(str(ROOT / "untitled.soundgraph"),
                                                       graph_id),
                "status": {"state": "unsaved",
                           "message": "this project has not been saved yet",
                           "savedAt": None,
                           "versionId": None,
                           "revision": 0},
            })
        return value_response(project_history.snapshot_for_api(path, graph_id))

    @app.put("/api/anae/v1/projects/{session_id}/project-history")
    def save_project_history(session_id: str,
                             body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        path = session.path
        if not isinstance(path, str) or not path:
            return history_failure(HistoryError(
                "HISTORY_UNSAVED", "Save the project before saving its history."))
        bundle = body.get("bundle")
        if not isinstance(bundle, dict):
            return _bad_request("history needs a bundle object.")
        expected_saved_at = body.get("expectedSavedAt")
        if expected_saved_at is not None and not isinstance(expected_saved_at, str):
            return _bad_request("expectedSavedAt must be a string or null.")
        expected_version_id = body.get("expectedVersionId")
        if expected_version_id is not None and not isinstance(expected_version_id, str):
            return _bad_request("expectedVersionId must be a string or null.")
        if entry.get("historyDistrusted"):
            # The project file was replaced outside Studio since this session
            # opened it; writing the old creative history onto it would adopt
            # foreign content. The safe recovery is an explicit clear first.
            return history_failure(HistoryError(
                "HISTORY_MISMATCH",
                "the project file was replaced outside Studio; clear the history "
                "before saving a new one.",
                status=409))
        graph_id = session.revision().get("graphId")
        try:
            with session_lock(entry):
                if "expectedVersionId" in body:
                    written = project_history.write_history(
                        path, graph_id, bundle,
                        expected_version_id=expected_version_id)
                else:
                    written = project_history.write_history(
                        path, graph_id, bundle, expected_saved_at=expected_saved_at)
        except HistoryError as error:
            return history_failure(error)
        entry["historyDistrusted"] = False
        current_sha = project_history.file_sha256(path)
        if isinstance(current_sha, str):
            entry.setdefault("trustedFileShas", set()).add(current_sha)
        return value_response(written)

    @app.delete("/api/anae/v1/projects/{session_id}/project-history")
    def clear_project_history(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        path = session.path
        if not isinstance(path, str) or not path:
            return value_response({"removed": False})
        try:
            cleared = project_history.clear_history(path)
        except HistoryError as error:
            return history_failure(error)
        # An explicit clear also ends any external-replacement distrust: a new
        # history may be created from the current, user-confirmed project file.
        entry["historyDistrusted"] = False
        current_sha = project_history.file_sha256(path)
        if isinstance(current_sha, str):
            entry.setdefault("trustedFileShas", set()).add(current_sha)
        return value_response(cleared)

    # -- M3-02c: SDK-programming drafts --------------------------------

    def programming_failure(error: "sdk_programming.ProgrammingError") -> JSONResponse:
        return result_response({"ok": False, "error": error.to_dict()})

    def trim_drafts() -> None:
        with drafts_lock:
            if len(project_drafts) <= 50:
                return
            for draft_id in list(project_drafts)[:len(project_drafts) - 50]:
                project_drafts.pop(draft_id, None)

    # -- progressive draft tasks (real stages, elapsed time, cancellation) --

    def draft_task_event(task: dict, event_type: str, payload: dict) -> None:
        with task["condition"]:
            sequence = len(task["events"]) + 1
            task["events"].append({
                "sequence": sequence,
                "type": event_type,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "payload": payload,
            })
            if event_type in ("draft.completed", "draft.failed", "draft.cancelled"):
                task["status"] = event_type.split(".", 1)[1]
            task["condition"].notify_all()

    def draft_task_failure(task: dict, error: Any) -> None:
        payload = error.to_dict() if callable(getattr(error, "to_dict", None)) else {
            "code": "INTERNAL", "message": str(error)}
        draft_task_event(task, "draft.failed", {
            "error": payload,
            "diagnostics": payload.get("diagnostics") or [],
        })

    # -- M3-03: one shared draft pipeline (real model + isolated execution) --

    def _iso_now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def trim_plans() -> None:
        with plans_lock:
            if len(project_plans) <= 60:
                return
            for plan_id in list(project_plans)[:len(project_plans) - 60]:
                project_plans.pop(plan_id, None)

    def remember_plan(record: Dict[str, Any]) -> None:
        with plans_lock:
            project_plans[record["plan"]["planId"]] = record
        trim_plans()

    def update_plan_status(plan_id: Any, status: str, **fields: Any) -> Optional[dict]:
        """Advance a plan's lifecycle. Only the host ever writes these fields."""

        if not isinstance(plan_id, str) or not plan_id:
            return None
        with plans_lock:
            record = project_plans.get(plan_id)
            if record is None:
                return None
            plan = record["plan"]
            if plan.get("status") in ("applied",) and status != "applied":
                return record
            plan["status"] = status
            for key, value in fields.items():
                if key in ("appliedRevision", "appliedAt", "draftId", "mapping"):
                    plan[key] = value
                    if key in ("appliedRevision", "appliedAt"):
                        record[key] = value
                else:
                    record[key] = value
            record["updatedAt"] = _iso_now()
            return record

    def session_plans(session_id: str) -> list:
        with plans_lock:
            records = [record for record in project_plans.values()
                       if record.get("sessionId") == session_id]
        records.sort(key=lambda item: str(item.get("createdAt") or ""))
        return [record["plan"] for record in records]

    def plan_for_session(session_id: str, plan_id: str) -> Optional[dict]:
        with plans_lock:
            record = project_plans.get(plan_id)
        if record is None or record.get("sessionId") != session_id:
            return None
        return record["plan"]

    def _failure_code_for(outcome: Any) -> str:
        stop = getattr(outcome, "stop_reason", "")
        diagnostics = list(getattr(outcome, "diagnostics", []) or [])
        if diagnostics:
            return str(diagnostics[0].get("code") or "DRAFT_FAILED")
        return {
            "cancelled": "CANCELLED",
            "timeout": "DRAFT_TIMEOUT",
            "limit_exceeded": "EXECUTION_LIMIT_EXCEEDED",
            "isolation_unavailable": "EXECUTION_ISOLATION_UNAVAILABLE",
            "crash": "EXECUTION_CRASHED",
            "result_mismatch": "EXECUTION_RESULT_MISMATCH",
        }.get(stop, "DRAFT_FAILED")

    def _plan_stage(ctx: Mapping[str, Any], *, emit: Any = None,
                    cancel_event: Any = None) -> Dict[str, Any]:
        """The single planning step, shared by every creation entry point.

        Budget: at most one dedicated model call. A candidate plan supplied by
        the caller is adopted only when it passes full host validation against
        the current catalog, graph and revision; otherwise it is discarded and
        the dedicated call runs. There is no retry and no fallback plan.

        Every emitted event is tied to something that really happened: nothing is
        emitted for the planning stage before the model reply is parsed, and
        ``plan.created`` only appears after host validation succeeded.
        """

        def send(event_type: str, payload: dict) -> None:
            if callable(emit):
                emit(event_type, payload)

        instruction = ctx["instruction"]
        catalog = ctx["catalog"]
        graph = ctx["graph"]
        revision = ctx["revision"]
        base_revision = ctx["base_revision"]
        session = ctx["session"]
        started = time.monotonic()
        plan_id = "plan-" + uuid.uuid4().hex[:16]
        request_id = "req-" + uuid.uuid4().hex[:16]
        created_at = _iso_now()
        usage_total = {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}
        calls = 0
        source = "reused"

        def identity() -> dict:
            return {
                "planId": plan_id, "createdAt": created_at,
                "status": "validated",
                "sessionId": ctx["session_id"],
                "graphId": base_revision.get("graphId"),
                "fileName": (Path(session.path).name
                             if isinstance(getattr(session, "path", None), str)
                             and session.path else None),
                "conversationId": ctx.get("conversation_id"),
                "requestId": request_id, "taskId": ctx.get("task_id"),
                "runId": None,
                "baseGraphRevision": base_revision.get("graphRevision"),
                "baseDefinitionRevision": base_revision.get("definitionRevision"),
                "draftId": None, "appliedRevision": None, "appliedAt": None,
            }

        def adopt(body: Any, *, route: str,
                  generated: Optional[Mapping[str, Any]] = None) -> dict:
            canonical = soundplan.validate_plan(body, catalog=catalog, graph=graph)
            bound = soundplan.bind_host_identity(
                canonical, identity=identity(),
                model={"model": (generated or {}).get("model"),
                       "provider": (generated or {}).get("provider"),
                       "route": route,
                       "latencyMs": (generated or {}).get("latencyMs"),
                       "usage": (generated or {}).get("usage"),
                       # Providers mark deterministic mock numbers; the plan
                       # keeps that flag so no UI can present them as a bill.
                       "synthetic": ((generated or {}).get("usage") or {})
                       .get("synthetic")})
            bound["intent"]["requestText"] = sound_planning.plan_request_text(
                instruction, bound)
            bound = soundplan.apply_support_to_layers(bound)
            bound["mapping"] = None
            bound["diagnostics"] = []
            return bound

        candidate = ctx.get("candidate_plan")
        send("plan.started", {
            "stage": "plan", "label": "制定声音设计计划", "attempt": 1,
            "taskId": ctx.get("task_id"), "requestId": request_id,
            "candidate": isinstance(candidate, Mapping)})

        plan: Optional[dict] = None
        if isinstance(candidate, Mapping):
            try:
                plan = adopt(candidate, route="route")
            except soundplan.SoundPlanError:
                plan = None
                source = "model"
        if plan is None:
            if cancel_event is not None and cancel_event.is_set():
                raise sdk_programming.ProgrammingError("CANCELLED", "声音计划已取消。")
            prompt_started = time.monotonic()
            messages = sound_planning.build_plan_prompt(
                instruction, catalog, graph, revision=revision)
            send("model.requested", {
                "stage": "model", "phase": "plan",
                "label": "请求模型制定声音设计计划", "attempt": 1,
                "durationMs": int((time.monotonic() - prompt_started) * 1000)})
            model_started = time.monotonic()
            generated = agent.generate_once(
                messages, profile_id=ctx.get("profile_id"),
                cancel_event=cancel_event,
                provider_ref=ctx.get("provider_ref") or {})
            calls += 1
            usage = generated.get("usage") or {}
            for key in usage_total:
                value = usage.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    usage_total[key] += value
            send("model.completed", {
                "stage": "model", "phase": "plan", "label": "计划模型已返回",
                "attempt": 1, "model": generated.get("model"),
                "provider": generated.get("provider"),
                "latencyMs": generated.get("latencyMs"), "usage": usage,
                "durationMs": int((time.monotonic() - model_started) * 1000)})
            if cancel_event is not None and cancel_event.is_set():
                send("plan.cancelled", {"stage": "plan", "label": "计划已取消"})
                raise sdk_programming.ProgrammingError("CANCELLED", "声音计划已取消。")
            validation_started = time.monotonic()
            try:
                reply = sound_planning.parse_plan_reply(generated["content"])
                plan = adopt(reply["plan"], route="plan", generated=generated)
            except (sound_planning.PlanningError, soundplan.SoundPlanError) as error:
                payload = error.to_dict()
                send("plan.failed", {
                    "stage": "plan", "label": "声音设计计划未通过校验",
                    "error": {"code": payload.get("code", "PLAN_INVALID"),
                              "message": payload.get("message") or "计划无效。",
                              "retryable": False},
                    "diagnostics": payload.get("diagnostics") or [],
                    "durationMs": int((time.monotonic()
                                       - validation_started) * 1000)})
                raise sdk_programming.ProgrammingError(
                    payload.get("code") or "PLAN_INVALID",
                    payload.get("message") or "声音设计计划没有通过宿主校验。",
                    diagnostics=list(payload.get("diagnostics") or [])) from None

        elapsed = int((time.monotonic() - started) * 1000)
        send("plan.validated", {
            "stage": "plan", "label": "校验声音设计计划",
            "planId": plan["planId"], "planRevision": plan["planRevision"],
            "layerCount": len(plan.get("layers") or []),
            "controlCount": len(plan.get("controls") or []),
            "designType": (plan.get("intent") or {}).get("designType"),
            "source": source, "diagnostics": [], "durationMs": elapsed})
        # ``plan.created`` may only be emitted at this point: the plan is valid
        # and no graph work has started yet.
        send("plan.created", {
            "stage": "plan", "label": "设计计划已通过校验", "plan": plan,
            "layerCount": len(plan.get("layers") or []),
            "designType": (plan.get("intent") or {}).get("designType"),
            "planId": plan["planId"], "planRevision": plan["planRevision"],
            "source": source, "durationMs": elapsed})
        return {"plan": plan, "source": source, "calls": calls,
                "usage": usage_total, "requestId": request_id,
                "createdAt": created_at, "latencyMs": elapsed,
                "validationMs": elapsed}

    def _run_draft_pipeline(entry: dict, body: dict, *, task_id: str,
                            emit: Any, cancel_event: Any) -> dict:
        """Model -> validation -> isolated execution, with bounded auto-repair.

        Every stage reported to Studio is emitted only after it really happened;
        timings come from the host clock. The project is never modified here.
        """
        session = entry["session"]
        session_id = session.session_id
        instruction = body["instruction"].strip()
        profile_id = body.get("profileId")
        started = time.monotonic()
        started_iso = _iso_now()
        emit("draft.started", {
            "stage": "started", "label": "准备工程上下文", "attempt": 1,
            "taskId": task_id, "startedAt": started_iso})

        context_started = time.monotonic()
        with session_lock(entry):
            revision = session.revision()
            graph = session.read_graph()
            document = session.read_document()
            catalog = sdk_programming.module_catalog(session)
        base_revision = {
            "graphId": revision.get("graphId"),
            "graphRevision": revision.get("graphRevision"),
            "definitionRevision": revision.get("definitionRevision"),
        }
        emit("context.prepared", {
            "stage": "context", "label": "已读取真实模块目录与工程", "attempt": 1,
            "modules": len(catalog), "nodes": len(graph.get("nodes") or []),
            "graphRevision": revision.get("graphRevision"),
            "definitionRevision": revision.get("definitionRevision"),
            "durationMs": int((time.monotonic() - context_started) * 1000)})

        execution = app.state.execution
        capability = execution.capability()
        repair_budget = execution.repair_budget

        # -- M3-04: one validated SoundPlan before any graph operation -----
        # The plan is an input of the build, not a description written after it.
        planning_started = time.monotonic()
        plan_stage = _plan_stage({
            "instruction": instruction, "catalog": catalog, "graph": graph,
            "revision": revision, "base_revision": base_revision,
            "session": session, "session_id": session_id,
            "conversation_id": body.get("conversationId"),
            "task_id": task_id, "profile_id": profile_id,
            "provider_ref": body.get("_providerRef") or {},
            "candidate_plan": body.get("candidatePlan"),
        }, emit=emit, cancel_event=cancel_event)
        plan = plan_stage["plan"]
        plan_source = plan_stage["source"]
        planning_calls = plan_stage["calls"]
        planning_usage = plan_stage["usage"]
        plan_validation_ms = plan_stage["validationMs"]
        plan_request_id = plan_stage["requestId"]
        plan_created_at = plan_stage["createdAt"]


        previous_diagnostics: Any = body.get("repairDiagnostics")
        previous_operations: Any = body.get("repairOperations")
        if not isinstance(previous_diagnostics, list):
            previous_diagnostics = None
        if not isinstance(previous_operations, list):
            previous_operations = None

        attempts: list = []
        model_calls = 0
        usage_totals = {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}
        # M3-04: real catalog-default fills per attempt, reported not hidden.
        defaults_applied: list = []
        last_outcome = None
        summary = ""
        operations: list = []
        generated: dict = {}

        for attempt in range(1, repair_budget + 2):
            if cancel_event is not None and cancel_event.is_set():
                raise sdk_programming.ProgrammingError("CANCELLED", "草稿生成已取消。")
            with session_lock(entry):
                current = session.revision()
            if (current.get("graphRevision") != base_revision["graphRevision"]
                    or current.get("definitionRevision")
                    != base_revision["definitionRevision"]):
                raise sdk_programming.ProgrammingError(
                    "REVISION_CONFLICT",
                    "工程在草稿生成过程中已更新，本次草稿已过期。")
            prompt_started = time.monotonic()
            # The generation prompt carries the *validated* plan: the design is
            # an input of the build, not a description written after it.
            messages = sound_planning.build_generation_prompt(
                instruction, catalog, graph, plan,
                diagnostics=previous_diagnostics,
                previous_operations=previous_operations)
            emit("model.requested", {
                "stage": "model", "phase": "generate",
                "label": "请求模型按计划生成受限图操作",
                "attempt": attempt, "repair": attempt > 1,
                "planId": plan["planId"],
                "durationMs": int((time.monotonic() - prompt_started) * 1000)})
            model_started = time.monotonic()
            generated = agent.generate_once(
                messages, profile_id=profile_id,
                cancel_event=cancel_event,
                provider_ref=body.get("_providerRef") or {})
            model_calls += 1
            usage = generated.get("usage") or {}
            for key in usage_totals:
                value = usage.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    usage_totals[key] += value
            model_duration = int((time.monotonic() - model_started) * 1000)
            emit("model.completed", {
                "stage": "model", "phase": "generate", "label": "模型已返回",
                "attempt": attempt, "planId": plan["planId"],
                "model": generated.get("model"), "provider": generated.get("provider"),
                "latencyMs": generated.get("latencyMs"), "usage": usage,
                "durationMs": model_duration})
            if cancel_event is not None and cancel_event.is_set():
                raise sdk_programming.ProgrammingError("CANCELLED", "草稿生成已取消。")

            emit("validation.started", {
                "stage": "validation", "label": "校验操作、参数与端口",
                "attempt": attempt})
            validation_started = time.monotonic()
            try:
                summary, operations = sdk_programming.parse_envelope(generated["content"])
            except sdk_programming.ProgrammingError as error:
                diagnostic_payload = error.diagnostics or [{
                    "severity": "error", "code": error.code,
                    "operationIndex": None, "operationType": None,
                    "nodeId": None, "parameterId": None, "value": None,
                    "allowedRange": None, "unit": "", "message": error.message,
                    "suggestion": "按 Skill 只输出 {summary, operations} 的 JSON。",
                    "repairable": True,
                }]
                attempts.append({
                    "attempt": attempt, "repair": attempt > 1,
                    "outcome": "rejected", "stage": "parse",
                    "diagnostics": diagnostic_payload,
                    "durationMs": int((time.monotonic() - validation_started) * 1000),
                    "modelLatencyMs": generated.get("latencyMs"),
                    "usage": usage})
                emit("validation.failed", {
                    "stage": "validation", "label": "模型输出无法解析", "attempt": attempt,
                    "error": error.to_dict(), "diagnostics": diagnostic_payload,
                    "operations": [], "summary": "",
                    "durationMs": int((time.monotonic() - validation_started) * 1000)})
                if (attempt <= repair_budget
                        and execution_module.diagnostics_repairable(diagnostic_payload)):
                    previous_diagnostics = diagnostic_payload
                    previous_operations = []
                    emit("repair.started", {
                        "stage": "repair", "label": "根据诊断修正并重新生成",
                        "attempt": attempt, "nextAttempt": attempt + 1,
                        "budget": repair_budget,
                        "diagnosticCount": len(diagnostic_payload)})
                    continue
                raise sdk_programming.ProgrammingError(
                    "DRAFT_REPAIR_BUDGET_EXHAUSTED" if attempt > repair_budget
                    else error.code,
                    error.message, diagnostics=diagnostic_payload) from None

            # The engine needs every declared parameter, so missing ones take
            # the catalog default before validation; the fills are reported.
            operations, defaults_filled = sdk_programming.fill_module_defaults(
                catalog, operations)
            if defaults_filled:
                defaults_applied.extend(defaults_filled)
            diagnostics = sdk_programming.validate_operations(None, catalog, graph,
                                                              operations)
            # The plan must actually drive the build: anything the plan declared
            # but the batch does not implement fails validation here, so it goes
            # through the same (single) repair path as a parameter error.
            conformance = soundplan.check_operation_conformance(plan, operations)
            planned_present, planned_total = soundplan.planned_node_coverage(
                plan, operations)
            # A batch that implements *none* of the planned nodes is not this
            # sound at all: it is rejected and repaired like any other invalid
            # batch. A batch that implements only part of the plan is a genuine
            # partial attempt — it is allowed through and the mapping event plus
            # ``plan.partial`` report exactly which layers are missing, instead
            # of silently claiming the design was built. The gate applies to the
            # first attempt only: a repair is told to fix named diagnostics and
            # may legitimately move node ids, so re-gating it would deadlock;
            # the mapping check judges the repaired build instead.
            # First attempt: any real mismatch with the plan is worth one repair
            # before paying for an isolated build that would not match the
            # design. Later attempts are not re-gated — a repair is told to fix
            # named diagnostics and may legitimately move node ids — so the
            # post-build mapping check is what judges the repaired candidate.
            if conformance and attempt == 1:
                diagnostics = diagnostics + conformance
            validation_duration = int(
                (time.monotonic() - validation_started) * 1000)
            if diagnostics:
                attempts.append({
                    "attempt": attempt, "repair": attempt > 1,
                    "outcome": "rejected", "stage": "validation",
                    "diagnostics": diagnostics, "durationMs": validation_duration,
                    "modelLatencyMs": generated.get("latencyMs"),
                    "usage": usage})
                emit("validation.failed", {
                    "stage": "validation", "label": "校验未通过", "attempt": attempt,
                    "error": {"code": "DRAFT_VALIDATION_FAILED",
                              "message": "草稿操作没有通过宿主校验，请按诊断修正。",
                              "retryable": True},
                    "diagnostics": diagnostics, "operations": list(operations),
                    "summary": summary, "durationMs": validation_duration})
                if (attempt <= repair_budget
                        and execution_module.diagnostics_repairable(diagnostics)):
                    previous_diagnostics = diagnostics
                    previous_operations = list(operations)
                    emit("repair.started", {
                        "stage": "repair", "label": "根据诊断修正并重新生成",
                        "attempt": attempt, "nextAttempt": attempt + 1,
                        "budget": repair_budget,
                        "diagnosticCount": len(diagnostics)})
                    continue
                raise sdk_programming.ProgrammingError(
                    "DRAFT_REPAIR_BUDGET_EXHAUSTED" if attempt > repair_budget
                    else "DRAFT_VALIDATION_FAILED",
                    "草稿操作没有通过宿主校验，自动修正预算已用完，请手动修正或重新生成。"
                    if attempt > repair_budget
                    else "草稿操作没有通过宿主校验，请按诊断修正。",
                    diagnostics=diagnostics) from None

            # Never light the execution stage when there is no verified
            # isolation: no child process is started at all in that case.
            capability = execution.capability()
            isolation_ready = (capability.mode == "appcontainer"
                               and capability.verified)
            if isolation_ready:
                emit("execution.started", {
                    "stage": "execution", "label": "在隔离执行进程构建候选工程",
                    "attempt": attempt, "mode": capability.mode,
                    "isolation": capability.to_dict(),
                    "limits": execution.limits.to_dict()})
            execution_started = time.monotonic()
            task_exec_id = f"{task_id}-{attempt}"
            outcome = execution.run_build(
                base_document=document, base_revision=revision,
                operations=operations, task_id=task_exec_id,
                cancel_event=cancel_event)
            last_outcome = outcome
            execution_duration = int((time.monotonic() - execution_started) * 1000)
            attempts.append({
                "attempt": attempt, "repair": attempt > 1,
                "outcome": "accepted" if outcome.ok else "rejected",
                "stage": "execution", "diagnostics": list(outcome.diagnostics),
                "resources": dict(outcome.resources),
                "durationMs": execution_duration,
                "modelLatencyMs": generated.get("latencyMs"),
                "usage": usage,
                "stopReason": outcome.stop_reason})
            if outcome.ok:
                emit("execution.completed", {
                    "stage": "execution", "label": "隔离构建完成，宿主已复核",
                    "attempt": attempt, "mode": outcome.mode,
                    "isolation": outcome.isolation,
                    "resources": outcome.resources,
                    "hostVerified": outcome.host_verified,
                    "durationMs": execution_duration})
                # -- M3-04a: verify the *built* structure, not the ids ------
                # The mapping checks the real candidate graph (nodes, module
                # versions, parameter values, envelope points, connection
                # endpoints, output and audio path). A real difference is fed
                # back into the same bounded repair budget; when the budget is
                # exhausted the draft is still produced, but the mapping and
                # plan.partial say exactly what is missing.
                attempt_mapping = soundplan.map_plan_to_graph(
                    plan, outcome.graph, catalog=catalog, checked_at=_iso_now())
                attempt_differences = soundplan.mapping_differences(attempt_mapping)
                attempts[-1]["mapping"] = {
                    "summary": attempt_mapping["summary"],
                    "shared": attempt_mapping["shared"]["status"],
                    "differences": [item["id"] for item in attempt_differences],
                }
                if attempt_differences:
                    emit("plan.mapping", {
                        "stage": "mapping", "label": "核对计划与候选工程",
                        "planId": plan["planId"],
                        "checkedAt": attempt_mapping["checkedAt"],
                        "graphRevision": attempt_mapping["graphRevision"],
                        "summary": attempt_mapping["summary"],
                        "layers": attempt_mapping["layers"],
                        "controls": attempt_mapping["controls"],
                        "shared": attempt_mapping["shared"],
                        "attempt": attempt})
                if (attempt_differences and attempt <= repair_budget
                        and not (cancel_event is not None and cancel_event.is_set())):
                    repair_diagnostics = soundplan.mapping_diagnostics(attempt_mapping)
                    previous_diagnostics = repair_diagnostics
                    previous_operations = list(operations)
                    emit("repair.started", {
                        "stage": "repair", "label": "计划与候选工程不一致，按差异修正",
                        "attempt": attempt, "nextAttempt": attempt + 1,
                        "budget": repair_budget,
                        "reason": "plan_mapping",
                        "diagnosticCount": len(repair_diagnostics)})
                    continue
                if attempt > 1:
                    emit("repair.completed", {
                        "stage": "repair", "label": "修正成功",
                        "attempt": attempt, "outcome": "repaired",
                        "durationMs": 0})
                break
            emit("execution.failed", {
                "stage": "execution",
                "label": ("隔离不可用，未启动执行进程" if not isolation_ready
                          else "隔离构建未通过"),
                "attempt": attempt, "mode": outcome.mode,
                "isolation": outcome.isolation,
                "started": isolation_ready,
                "error": {"code": _failure_code_for(outcome),
                          "message": (outcome.diagnostics[0].get("message")
                                      if outcome.diagnostics else "执行失败。"),
                          "retryable": execution_module.diagnostics_repairable(
                              outcome.diagnostics)},
                "diagnostics": list(outcome.diagnostics),
                "resources": outcome.resources,
                "durationMs": execution_duration})
            if cancel_event is not None and cancel_event.is_set():
                raise sdk_programming.ProgrammingError("CANCELLED", "草稿生成已取消。")
            if (attempt <= repair_budget
                    and execution_module.diagnostics_repairable(outcome.diagnostics)):
                previous_diagnostics = list(outcome.diagnostics)
                previous_operations = list(operations)
                emit("repair.started", {
                    "stage": "repair", "label": "根据诊断修正并重新生成",
                    "attempt": attempt, "nextAttempt": attempt + 1,
                    "budget": repair_budget,
                    "diagnosticCount": len(outcome.diagnostics)})
                continue
            raise sdk_programming.ProgrammingError(
                "DRAFT_REPAIR_BUDGET_EXHAUSTED"
                if attempt > repair_budget else _failure_code_for(outcome),
                "草稿没有通过隔离执行校验，自动修正预算已用完，请手动修正或重新生成。"
                if attempt > repair_budget else
                (outcome.diagnostics[0].get("message") if outcome.diagnostics
                 else "草稿没有通过隔离执行校验。"),
                diagnostics=list(outcome.diagnostics))

        if last_outcome is None or not last_outcome.ok:
            raise sdk_programming.ProgrammingError(
                "DRAFT_FAILED", "草稿生成没有完成。")

        draft_id = "draft-" + uuid.uuid4().hex[:16]
        # -- M3-04: verify the plan against the *real* candidate graph -------
        mapping_started = time.monotonic()
        mapping = soundplan.map_plan_to_graph(
            plan, last_outcome.graph, catalog=catalog,
            checked_at=_iso_now(), draft_id=draft_id)
        emit("plan.mapping", {
            "stage": "mapping", "label": "核对计划与候选工程",
            "planId": plan["planId"], "checkedAt": mapping["checkedAt"],
            "graphRevision": mapping["graphRevision"],
            "summary": mapping["summary"], "layers": mapping["layers"],
            "controls": mapping["controls"],
            "shared": mapping["shared"], "output": mapping["output"],
            "differences": soundplan.mapping_differences(mapping),
            "durationMs": int((time.monotonic() - mapping_started) * 1000)})
        incomplete = [layer for layer in mapping["layers"]
                      if layer["status"] not in ("implemented", "unsupported")]
        if incomplete:
            emit("plan.partial", {
                "stage": "mapping", "label": "部分声层未完全落实",
                "planId": plan["planId"], "summary": mapping["summary"],
                "shared": mapping["shared"],
                "incomplete": [{"layerId": layer["layerId"],
                                "status": layer["status"],
                                "reason": layer["reason"]}
                               for layer in incomplete]})
        plan_differences = soundplan.mapping_differences(mapping)
        plan["mapping"] = mapping
        plan["draftId"] = draft_id

        build_started = time.monotonic()
        emit("draft.building", {
            "stage": "building", "label": "生成差异与可读 Python", "attempt": len(attempts)})
        diff = sdk_programming.graph_diff(graph, last_outcome.graph)
        finished_iso = _iso_now()
        execution_summary = last_outcome.to_dict()
        execution_summary.update({
            "baseGraphRevision": base_revision["graphRevision"],
            "baseDefinitionRevision": base_revision["definitionRevision"],
            "graphId": base_revision["graphId"],
            "attempts": attempts,
            "repair": {
                "budget": repair_budget,
                "used": max(0, len(attempts) - 1),
                # Honest stop reason: the build finished, but the design may
                # still be only partly implemented.
                "stopReason": ("completed" if not plan_differences
                               else "mapping_incomplete"),
                "differences": plan_differences,
            },
            "modelCalls": model_calls + planning_calls,
            "planning": {
                "calls": planning_calls, "source": plan_source,
                "planId": plan["planId"],
                "latencyMs": int((time.monotonic() - planning_started) * 1000),
                "validationMs": plan_validation_ms,
                "usage": planning_usage,
                "budget": 1,
            },
            "generation": {"calls": model_calls, "budget": 2,
                           "repairCalls": max(0, len(attempts) - 1)},
            "defaultsApplied": defaults_applied,
            "usage": usage_totals,
            "startedAt": started_iso,
            "finishedAt": finished_iso,
            "durationMs": int((time.monotonic() - started) * 1000),
            "isolationVerified": bool(last_outcome.isolation.get("verified")),
        })
        record = {
            "draftId": draft_id,
            "sessionId": session_id,
            "conversationId": body.get("conversationId"),
            "instruction": instruction,
            "summary": summary,
            "operations": list(operations),
            "operationCount": len(operations),
            "code": last_outcome.code,
            "diff": diff,
            "baseGraphRevision": base_revision["graphRevision"],
            "baseDefinitionRevision": base_revision["definitionRevision"],
            "draftGraphRevision": (last_outcome.revision or {}).get("graphRevision"),
            "model": generated.get("model"),
            "provider": generated.get("provider"),
            "usage": usage_totals,
            "latencyMs": generated.get("latencyMs"),
            "createdAt": finished_iso,
            "status": "created",
            "execution": execution_summary,
            "plan": plan,
            "mapping": mapping,
            "diagnostics": [],
        }
        with drafts_lock:
            project_drafts[draft_id] = record
        trim_drafts()
        remember_plan({"plan": plan, "sessionId": session_id,
                       "conversationId": body.get("conversationId"),
                       "createdAt": plan_created_at,
                       "updatedAt": _iso_now()})
        conversation = None
        try:
            conversation_id = body.get("conversationId")
            if not isinstance(conversation_id, str) or not conversation_id:
                conversation_id = agent.create_conversation(instruction[:60])["id"]
                record["conversationId"] = conversation_id
            conversation = agent.record_exchange(
                conversation_id, instruction, summary,
                draft={"draftId": draft_id, "summary": summary,
                       "operationCount": len(operations),
                       "baseGraphRevision": record["baseGraphRevision"],
                       "status": "created"},
                model=generated.get("model"), provider=generated.get("provider"),
                usage=usage_totals)
        except Exception:  # noqa: BLE001 - history linkage must not lose the draft
            conversation = None
        return {
            "draft": record,
            "diff": diff,
            "conversation": conversation,
            "summary": summary,
            "operations": list(operations),
            "generated": generated,
            "usage": usage_totals,
            "modelCalls": model_calls + planning_calls,
            "attempts": attempts,
            "execution": execution_summary,
            "plan": plan,
            "mapping": mapping,
            "planning": execution_summary["planning"],
            "durationMs": int((time.monotonic() - started) * 1000),
            "buildDurationMs": int((time.monotonic() - build_started) * 1000),
        }

    def run_draft_task(task: dict, entry: dict, body: dict) -> None:
        task["startedAtEpoch"] = time.time()

        def emit(event_type: str, payload: dict) -> None:
            draft_task_event(task, event_type, payload)

        body = {**body, "_providerRef": task.get("providerRef") or {}}
        try:
            result = _run_draft_pipeline(
                entry, body, task_id=task["id"], emit=emit,
                cancel_event=task["cancel"])
            elapsed = int((time.time() - task["startedAtEpoch"]) * 1000)
            draft_task_event(task, "draft.created", {
                "stage": "created", "label": "草稿已生成",
                "draft": result["draft"], "diff": result["diff"],
                "conversation": result["conversation"],
                "attempts": result["attempts"], "execution": result["execution"],
                "plan": result["plan"], "mapping": result["mapping"],
                "elapsedMs": elapsed})
            draft_task_event(task, "draft.completed", {
                "stage": "completed", "draftId": result["draft"]["draftId"],
                "conversationId": result["draft"].get("conversationId"),
                "elapsedMs": elapsed})
        except sdk_programming.ProgrammingError as error:
            if error.code == "CANCELLED" or task["cancel"].is_set():
                draft_task_event(task, "draft.cancelled", {
                    "stage": "cancelled", "label": "已取消",
                    "elapsedMs": int((time.time() - task["startedAtEpoch"]) * 1000)})
            else:
                draft_task_failure(task, error)
        except Exception as error:  # noqa: BLE001 - public task envelope
            failure = getattr(error, "to_dict", None)
            payload = failure() if callable(failure) else {
                "code": "INTERNAL", "message": f"{type(error).__name__}: {error}"}
            if payload.get("code") == "CANCELLED" or task["cancel"].is_set():
                draft_task_event(task, "draft.cancelled", {
                    "stage": "cancelled", "label": "已取消",
                    "elapsedMs": int((time.time() - task["startedAtEpoch"]) * 1000)})
            else:
                draft_task_event(task, "draft.failed", {
                    "stage": "failed", "error": payload,
                    "diagnostics": payload.get("diagnostics") or []})

    @app.post("/api/anae/v1/projects/{session_id}/agent/route")
    def route_agent_message(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        text = body.get("text")
        if not isinstance(text, str) or text.strip() == "":
            return _bad_request("route needs a non-empty text.")
        if len(text) > 8_000:
            return _bad_request("text is too long.")
        conversation_id = body.get("conversationId")
        recent: list = []
        if isinstance(conversation_id, str) and conversation_id:
            try:
                recent = list(agent.conversation(conversation_id).get("messages") or [])
            except Exception:  # noqa: BLE001 - a stale conversation simply has no history
                recent = []
        session = entry["session"]
        try:
            with session_lock(entry):
                summary = sdk_programming.router_project_summary(session)
                messages = sdk_programming.build_router_prompt(text, recent, summary)
        except sdk_programming.ProgrammingError as error:
            return programming_failure(error)
        started = time.monotonic()
        try:
            generated = agent.generate_once(messages)
        except Exception as error:  # noqa: BLE001 - AgentError carries the public code
            failure = getattr(error, "to_dict", None)
            if callable(failure):
                return result_response({"ok": False, "error": failure()})
            return result_response({"ok": False, "error": {
                "code": "PROVIDER_ERROR", "message": str(error)}})
        try:
            decision = sdk_programming.parse_router(generated["content"])
        except sdk_programming.ProgrammingError as error:
            # A broken router reply must never trigger an unrequested draft.
            decision = {"action": "chat", "instruction": "",
                        "reason": f"router fallback: {error.message}"}
        context = ""
        if decision["action"] != "draft":
            try:
                context = sdk_programming.context_for_action(session, decision["action"])
            except Exception:  # noqa: BLE001 - context is best effort
                context = ""
        return value_response({
            "action": decision["action"],
            "instruction": decision["instruction"] or text.strip(),
            "reason": decision["reason"],
            "context": context,
            "model": generated.get("model"),
            "provider": generated.get("provider"),
            "usage": generated.get("usage"),
            "latencyMs": generated.get("latencyMs") if generated.get("latencyMs") is not None
            else int((time.monotonic() - started) * 1000),
        })

    # -- M3-04: sound design plans -------------------------------------

    def saved_plans(session: Any) -> list:
        """Plans stored in this project's history bundle (survive a restart)."""

        path = getattr(session, "path", None)
        if not isinstance(path, str) or not path:
            return []
        try:
            snapshot = project_history.snapshot_for_api(
                path, session.revision().get("graphId"))
        except Exception:  # noqa: BLE001 - a broken history never breaks the API
            return []
        if (snapshot.get("status") or {}).get("state") != "ok":
            return []
        result = []
        for record in (snapshot.get("bundle") or {}).get("plans") or []:
            if isinstance(record, Mapping) and isinstance(record.get("plan"), Mapping):
                result.append(dict(record["plan"]))
        return result

    @app.get("/api/anae/v1/projects/{session_id}/agent/plans")
    def list_agent_plans(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        merged: Dict[str, dict] = {}
        # Order matters: the in-memory plan of this session is newer than the
        # saved copy, so it wins on the same planId.
        for plan in saved_plans(entry["session"]) + session_plans(session_id):
            plan_id = plan.get("planId")
            if isinstance(plan_id, str) and plan_id:
                merged[plan_id] = plan
        plans = sorted(merged.values(),
                       key=lambda item: str(item.get("createdAt") or ""))
        return value_response({"plans": plans})

    @app.get("/api/anae/v1/projects/{session_id}/agent/plans/{plan_id}")
    def get_agent_plan(session_id: str, plan_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        plan = plan_for_session(session_id, plan_id)
        if plan is None:
            for saved in saved_plans(entry["session"]):
                if saved.get("planId") == plan_id:
                    plan = saved
                    break
        if plan is None:
            return _not_found(f"plan {plan_id} is not available in this project.")
        return value_response({"plan": plan})

    @app.post("/api/anae/v1/projects/{session_id}/agent/draft/tasks")
    def start_draft_task(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        instruction = body.get("instruction")
        if not isinstance(instruction, str) or not instruction.strip():
            return _bad_request("agent draft needs a non-empty instruction.")
        if len(instruction) > sdk_programming.MAX_INSTRUCTION_CHARS:
            return _bad_request("instruction is too long.")
        expected = body.get("expectedGraphRevision")
        session = entry["session"]
        with session_lock(entry):
            revision = session.revision()
            if expected is not None and expected != revision.get("graphRevision"):
                return result_response({"ok": False, "error": {
                    "code": "REVISION_CONFLICT",
                    "message": "工程已更新，请基于最新修订重新生成草稿。"}})
        if agent.settings_status().get("configured") is not True:
            return result_response({"ok": False, "error": {
                "code": "PROVIDER_NOT_CONFIGURED",
                "message": "尚未配置模型。"}})
        conversation_id = body.get("conversationId")
        if not isinstance(conversation_id, str) or not conversation_id:
            conversation_id = agent.create_conversation(instruction.strip()[:60])["id"]
        else:
            try:
                agent.conversation(conversation_id)
            except Exception:  # noqa: BLE001 - stale conversation is recreated
                conversation_id = agent.create_conversation(instruction.strip()[:60])["id"]
        task_id = "draft-task-" + uuid.uuid4().hex[:16]
        task = {
            "id": task_id, "sessionId": session_id,
            "conversationId": conversation_id, "status": "running",
            "events": [], "condition": threading.Condition(threading.RLock()),
            "cancel": threading.Event(), "providerRef": {},
            "createdAt": time.time(),
        }
        with draft_tasks_lock:
            draft_tasks[task_id] = task
            while len(draft_tasks) > 30:
                draft_tasks.pop(next(iter(draft_tasks)))
        body_copy = {**body, "instruction": instruction,
                     "conversationId": conversation_id}
        threading.Thread(target=run_draft_task, args=(task, entry, body_copy),
                         daemon=True, name=f"draft-{task_id}").start()
        return value_response({"taskId": task_id,
                               "conversationId": conversation_id,
                               "sessionId": session_id})

    @app.get("/api/anae/v1/projects/{session_id}/agent/draft/tasks/{task_id}/events")
    def draft_task_events(session_id: str, task_id: str,
                          after: int = Query(default=0)) -> Any:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        with draft_tasks_lock:
            task = draft_tasks.get(task_id)
        if task is None or task["sessionId"] != session_id:
            return _not_found(f"draft task {task_id} is not open in this project.")

        def stream() -> Any:
            index = max(0, after)
            while True:
                with task["condition"]:
                    if index >= len(task["events"]):
                        task["condition"].wait(timeout=10)
                    pending = task["events"][index:]
                    terminal = task["status"] != "running"
                for event in pending:
                    index += 1
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                if terminal and index >= len(task["events"]):
                    break

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store",
                                          "Connection": "keep-alive"})

    @app.post("/api/anae/v1/projects/{session_id}/agent/draft/tasks/{task_id}/cancel")
    def cancel_draft_task(session_id: str, task_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        with draft_tasks_lock:
            task = draft_tasks.get(task_id)
        if task is None or task["sessionId"] != session_id:
            return _not_found(f"draft task {task_id} is not open in this project.")
        task["cancel"].set()
        cancel_provider = task["providerRef"].get("cancel")
        if callable(cancel_provider):
            try:
                cancel_provider()
            except Exception:  # noqa: BLE001 - best effort cancellation
                pass
        return value_response({"taskId": task_id, "cancelled": True})

    @app.post("/api/anae/v1/projects/{session_id}/agent/draft")
    def create_sound_draft(session_id: str,
                           body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        instruction = body.get("instruction")
        if not isinstance(instruction, str) or instruction.strip() == "":
            return _bad_request("agent draft needs a non-empty instruction.")
        conversation_id = body.get("conversationId")
        if conversation_id is not None and not isinstance(conversation_id, str):
            return _bad_request("conversationId must be a string.")
        profile_id = body.get("profileId")
        if profile_id is not None and not isinstance(profile_id, str):
            return _bad_request("profileId must be a string.")
        expected = body.get("expectedGraphRevision")
        with session_lock(entry):
            revision = session.revision()
            if expected is not None and expected != revision.get("graphRevision"):
                return result_response({"ok": False, "error": {
                    "code": "REVISION_CONFLICT",
                    "message": "工程已更新，请基于最新修订重新生成草稿。"}})
            sync_catalog = sdk_programming.module_catalog(session)
            sync_graph = session.read_graph()
            try:
                # M3-04: the synchronous entry point runs the same planning stage
                # as the task route — one plan, host validated, driving the build.
                sync_plan_stage = _plan_stage({
                    "instruction": instruction, "catalog": sync_catalog,
                    "graph": sync_graph, "revision": revision,
                    "base_revision": revision, "session": session,
                    "session_id": session_id,
                    "conversation_id": conversation_id, "task_id": None,
                    "profile_id": profile_id, "provider_ref": {},
                    "candidate_plan": body.get("candidatePlan"),
                })
                messages = sound_planning.build_generation_prompt(
                    instruction, sync_catalog, sync_graph,
                    sync_plan_stage["plan"],
                    diagnostics=body.get("repairDiagnostics")
                    if isinstance(body.get("repairDiagnostics"), list) else None,
                    previous_operations=body.get("repairOperations")
                    if isinstance(body.get("repairOperations"), list) else None,
                )
            except sdk_programming.ProgrammingError as error:
                return programming_failure(error)
            except Exception as error:  # noqa: BLE001 - provider errors carry the code
                failure = getattr(error, "to_dict", None)
                if callable(failure):
                    return result_response({"ok": False, "error": failure()})
                return result_response({"ok": False, "error": {
                    "code": "PROVIDER_ERROR", "message": str(error)}})
            sync_plan = sync_plan_stage["plan"]
        started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            generated = agent.generate_once(messages, profile_id=profile_id)
        except Exception as error:  # noqa: BLE001 - AgentError carries the public code
            failure = getattr(error, "to_dict", None)
            if callable(failure):
                return result_response({"ok": False, "error": failure()})
            return result_response({"ok": False, "error": {
                "code": "PROVIDER_ERROR", "message": str(error)}})
        requested_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            summary, operations = sdk_programming.parse_envelope(generated["content"])
        except sdk_programming.ProgrammingError as error:
            return programming_failure(error)
        operations, sync_defaults = sdk_programming.fill_module_defaults(
            sync_catalog, operations)
        diagnostics = sdk_programming.validate_operations(
            session, sync_catalog, sync_graph, operations)
        sync_present, sync_total = soundplan.planned_node_coverage(
            sync_plan, operations)
        if sync_total and sync_present == 0:
            diagnostics = diagnostics + soundplan.check_operation_conformance(
                sync_plan, operations)
        if diagnostics:
            return programming_failure(sdk_programming.ProgrammingError(
                "DRAFT_VALIDATION_FAILED",
                "草稿操作没有通过宿主校验，请按诊断修正。",
                diagnostics=diagnostics))
        with session_lock(entry):
            document = session.read_document()
            base_revision = session.revision()
            base_graph = session.read_graph()
        # M3-03: the legacy synchronous route uses the same isolated execution
        # and host revalidation as the task route; it never builds in-process.
        outcome = execution_service.run_build(
            base_document=document, base_revision=base_revision,
            operations=operations)
        if not outcome.ok:
            failure_code = _failure_code_for(outcome)
            return programming_failure(sdk_programming.ProgrammingError(
                failure_code,
                (outcome.diagnostics[0].get("message")
                 if outcome.diagnostics else "没有可验证的执行隔离，拒绝执行声音程序。"),
                diagnostics=list(outcome.diagnostics)))
        built = {"code": outcome.code, "graph": outcome.graph,
                 "revision": outcome.revision}
        execution_summary = outcome.to_dict()
        execution_summary.update({
            "baseGraphRevision": base_revision.get("graphRevision"),
            "baseDefinitionRevision": base_revision.get("definitionRevision"),
            "graphId": base_revision.get("graphId"),
            "defaultsApplied": sync_defaults,
        })
        diff = sdk_programming.graph_diff(base_graph, built["graph"])
        draft_id = "draft-" + uuid.uuid4().hex[:16]
        sync_mapping = soundplan.map_plan_to_graph(
            sync_plan, built["graph"], catalog=sync_catalog,
            checked_at=_iso_now(), draft_id=draft_id)
        sync_plan["mapping"] = sync_mapping
        sync_plan["draftId"] = draft_id
        created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        record = {
            "draftId": draft_id,
            "sessionId": session_id,
            "conversationId": conversation_id,
            "instruction": instruction,
            "summary": summary,
            "operations": list(operations),
            "operationCount": len(operations),
            "code": built.get("code"),
            "diff": diff,
            "baseGraphRevision": revision.get("graphRevision"),
            "baseDefinitionRevision": revision.get("definitionRevision"),
            "draftGraphRevision": (built.get("revision") or {}).get("graphRevision"),
            "model": generated.get("model"),
            "provider": generated.get("provider"),
            "usage": generated.get("usage"),
            "latencyMs": generated.get("latencyMs"),
            "createdAt": created_at,
            "status": "created",
            "execution": execution_summary,
            "plan": sync_plan,
            "mapping": sync_mapping,
            "diagnostics": [],
        }
        with drafts_lock:
            project_drafts[draft_id] = record
        trim_drafts()
        remember_plan({"plan": sync_plan, "sessionId": session_id,
                       "conversationId": record.get("conversationId"),
                       "createdAt": sync_plan_stage["createdAt"],
                       "updatedAt": _iso_now()})
        conversation = None
        try:
            if isinstance(conversation_id, str) and conversation_id:
                conversation = agent.record_exchange(
                    conversation_id, instruction.strip(), summary,
                    draft={"draftId": draft_id, "summary": summary,
                           "operationCount": len(operations),
                           "baseGraphRevision": record["baseGraphRevision"],
                           "status": "created"},
                    model=generated.get("model"), provider=generated.get("provider"),
                    usage=generated.get("usage"))
            else:
                created = agent.create_conversation(instruction.strip()[:60])
                conversation = agent.record_exchange(
                    created["id"], instruction.strip(), summary,
                    draft={"draftId": draft_id, "summary": summary,
                           "operationCount": len(operations),
                           "baseGraphRevision": record["baseGraphRevision"],
                           "status": "created"},
                    model=generated.get("model"), provider=generated.get("provider"),
                    usage=generated.get("usage"))
                record["conversationId"] = conversation["id"]
        except Exception:  # noqa: BLE001 - history linkage must not lose the draft
            conversation = None
        events = [
            {"type": "agent.started", "at": started_at,
             "payload": {"sessionId": session_id, "conversationId": record["conversationId"]}},
            {"type": "plan.created", "at": started_at,
             "payload": {"plan": sync_plan, "planId": sync_plan["planId"],
                         "source": sync_plan_stage["source"],
                         "layerCount": len(sync_plan.get("layers") or []),
                         "designType": (sync_plan.get("intent") or {}).get("designType")}},
            {"type": "model.requested", "at": started_at,
             "payload": {"model": generated.get("model"),
                         "provider": generated.get("provider")}},
            {"type": "model.completed", "at": requested_at,
             "payload": {"latencyMs": generated.get("latencyMs"),
                         "usage": generated.get("usage")}},
            {"type": "draft.created", "at": created_at,
             "payload": {"draftId": draft_id, "operationCount": len(operations),
                         "baseGraphRevision": record["baseGraphRevision"],
                         "plan": sync_plan, "mapping": sync_mapping}},
        ]
        return value_response({
            "draft": record,
            "conversation": conversation,
            "events": events,
            "plan": sync_plan,
            "mapping": sync_mapping,
            "planning": {"calls": sync_plan_stage["calls"],
                         "source": sync_plan_stage["source"],
                         "usage": sync_plan_stage["usage"],
                         "latencyMs": sync_plan_stage["latencyMs"]},
            "model": generated.get("model"),
            "provider": generated.get("provider"),
            "usage": generated.get("usage"),
            "latencyMs": generated.get("latencyMs"),
            "eventsAt": {"requested": requested_at, "created": created_at},
        })

    @app.post("/api/anae/v1/projects/{session_id}/agent/drafts/{draft_id}/apply")
    def apply_sound_draft(session_id: str, draft_id: str,
                          body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        with drafts_lock:
            record = project_drafts.get(draft_id)
        if record is None or record.get("sessionId") != session_id:
            return _not_found(f"draft {draft_id} is not open in this project.")
        if record.get("status") == "expired":
            update_plan_status((record.get("plan") or {}).get("planId"), "expired")
            return result_response({"ok": False, "error": {
                "code": "REVISION_CONFLICT",
                "message": "工程在草稿生成后已更新，本次草稿已过期，不能应用。"}})
        if record.get("status") != "created":
            return result_response({"ok": False, "error": {
                "code": "DRAFT_NOT_PENDING",
                "message": "草稿已经应用或已丢弃。"}})
        expected = body.get("expectedGraphRevision")
        with session_lock(entry):
            current = session.revision()
            base_definition = record.get("baseDefinitionRevision")
            definition_changed = (base_definition is not None
                                  and current.get("definitionRevision") != base_definition)
            if current.get("graphRevision") != record.get("baseGraphRevision") \
                    or definition_changed:
                with drafts_lock:
                    record["status"] = "expired"
                update_plan_status((record.get("plan") or {}).get("planId"), "expired")
                return result_response({"ok": False, "error": {
                    "code": "REVISION_CONFLICT",
                    "message": "工程在草稿生成后已更新，本次草稿已过期，不能覆盖最新工程。"}})
            if expected is not None and expected != current.get("graphRevision"):
                return result_response({"ok": False, "error": {
                    "code": "REVISION_CONFLICT",
                    "message": "客户端修订已过期，请刷新后重试。"}})
            # M3-03 apply-time revalidation: whitelist/parameters/ports and the
            # recorded isolation result are checked again against the live graph.
            execution_record = record.get("execution") or {}
            if execution_record and execution_record.get("hostVerified") is not True:
                return result_response({"ok": False, "error": {
                    "code": "EXECUTION_RESULT_NOT_VERIFIED",
                    "message": "草稿的执行结果未通过宿主复核，不能应用。"}})
            live_catalog = sdk_programming.module_catalog(session)
            live_graph = session.read_graph()
            recheck = sdk_programming.validate_operations(
                None, live_catalog, live_graph, record.get("operations") or [])
            if recheck:
                return result_response({"ok": False, "error": {
                    "code": "DRAFT_VALIDATION_FAILED",
                    "message": "草稿在当前工程状态下不再有效，请重新生成。",
                    "diagnostics": recheck}})
            applied = session.apply_operations(
                record["operations"],
                command_id=f"agent-draft-{draft_id}",
                expected_revision=current.get("graphRevision"),
                record_history=True,
            )
            if not applied.get("ok"):
                error = applied.get("error") or {}
                diagnostics = sdk_programming.diagnostics_for_sdk_error(
                    error, record.get("operations") or [])
                return result_response({"ok": False, "error": {
                    "code": error.get("code", "INVALID_GRAPH"),
                    "message": error.get("message", "草稿没有通过工程校验。"),
                    "diagnostics": diagnostics}})
            value = applied.get("value") or {}
            revision = session.revision()
            graph = value.get("graph") if isinstance(value, Mapping) and "graph" in value \
                else value
            if not isinstance(graph, Mapping) or "nodes" not in graph:
                graph = session.read_graph()
            undo_history = session.history()
        with drafts_lock:
            record["status"] = "applied"
            record["appliedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            record["appliedGraphRevision"] = revision.get("graphRevision")
        # The plan records the real applied revision — the host is the only
        # writer of that fact.
        plan_record = update_plan_status(
            (record.get("plan") or {}).get("planId"), "applied",
            appliedRevision=revision.get("graphRevision"),
            appliedAt=record.get("appliedAt"))
        if plan_record is not None:
            with drafts_lock:
                record["plan"] = plan_record["plan"]
        return value_response({
            "draftId": draft_id,
            "status": "applied",
            "revision": revision,
            "graph": graph,
            "receipt": value.get("receipt") if isinstance(value, Mapping) else None,
            "history": (undo_history.get("value")
                        if isinstance(undo_history, Mapping)
                        and undo_history.get("ok") else None),
            "appliedAt": record.get("appliedAt"),
            "plan": record.get("plan"),
            "mapping": record.get("mapping"),
        }, revision_headers(revision))

    @app.post("/api/anae/v1/projects/{session_id}/agent/drafts/{draft_id}/preview")
    def preview_sound_draft(session_id: str, draft_id: str,
                            body: dict = Body(default={})) -> Response:
        """Render the unapplied candidate with the native engine, never saving it.

        The draft is rebuilt in a throw-away host session from the current
        document (same base revision); the authoritative project is untouched.
        """

        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        with drafts_lock:
            record = project_drafts.get(draft_id)
        if record is None or record.get("sessionId") != session_id:
            return _not_found(f"draft {draft_id} is not open in this project.")
        if record.get("status") != "created":
            return result_response({"ok": False, "error": {
                "code": "DRAFT_NOT_PENDING",
                "message": "草稿已经应用或已丢弃。"}})
        duration = body.get("durationSeconds", 1.0)
        sample_rate = body.get("sampleRate", 48000)
        channels = body.get("channels", 1)
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) \
                or not (0 < duration <= 10):
            return _bad_request("durationSeconds must be in (0, 10].")
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) \
                or sample_rate <= 0:
            return _bad_request("sampleRate must be a positive integer.")
        if isinstance(channels, bool) or not isinstance(channels, int) \
                or channels not in (1, 2):
            return _bad_request("channels must be 1 or 2.")
        base_definition = record.get("baseDefinitionRevision")
        with session_lock(entry):
            current = session.revision()
            expired = current.get("graphRevision") != record.get("baseGraphRevision") \
                or (base_definition is not None
                    and current.get("definitionRevision") != base_definition)
            if expired:
                with drafts_lock:
                    record["status"] = "expired"
                update_plan_status((record.get("plan") or {}).get("planId"), "expired")
                return result_response({"ok": False, "error": {
                    "code": "REVISION_CONFLICT",
                    "message": "工程在草稿生成后已更新，本次草稿已过期，不能试听。"}})
            document = session.read_document()
        created = sdk.create_session(document)
        if not created.get("ok"):
            return result_response(created)
        draft_session = created["value"]
        try:
            applied = draft_session.apply_operations(record["operations"])
            if not applied.get("ok"):
                error = applied.get("error") or {}
                diagnostics = sdk_programming.diagnostics_for_sdk_error(
                    error, record.get("operations") or [])
                return result_response({"ok": False, "error": {
                    "code": error.get("code", "INVALID_GRAPH"),
                    "message": error.get("message", "草稿没有通过工程校验。"),
                    "diagnostics": diagnostics}})
            rendered = draft_session.preview(
                duration_seconds=duration, sample_rate=sample_rate,
                channels=channels)
        finally:
            try:
                sdk.close_session(draft_session.session_id)
            except Exception:  # pragma: no cover - close must never mask the result
                pass
        if not rendered.get("ok"):
            return result_response(rendered)
        value = rendered["value"]
        import hashlib as _hashlib

        wav = value["wav"]
        headers = {
            "Cache-Control": "no-store",
            **revision_headers(value["revision"]),
            "X-ANAE-Wav-Sha256": _hashlib.sha256(wav).hexdigest(),
            "X-ANAE-Frames": str(int(value.get("frames") or 0)),
            "X-ANAE-Draft-Id": draft_id,
            "Content-Disposition": f'attachment; filename="anae-draft-{draft_id}.wav"',
        }
        return Response(wav, media_type="audio/wav", headers=headers)

    @app.delete("/api/anae/v1/projects/{session_id}/agent/drafts/{draft_id}")
    def discard_sound_draft(session_id: str, draft_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        with drafts_lock:
            record = project_drafts.get(draft_id)
            if record is None or record.get("sessionId") != session_id:
                return _not_found(f"draft {draft_id} is not open in this project.")
            if record.get("status") == "created":
                record["status"] = "discarded"
        update_plan_status((record.get("plan") or {}).get("planId"), "discarded")
        return value_response({"draftId": draft_id, "status": record["status"]})

    def _native_dialog(kind: str, suggested: str | None = None) -> tuple[str | None, dict | None]:
        """Ask the local desktop for a path. The service runs on the user's machine."""
        try:
            import tkinter as tk
            from tkinter import filedialog
        except Exception:  # pragma: no cover - depends on the host Python build
            return None, {"code": "UNSUPPORTED_CAPABILITY",
                          "message": "The local Python build has no tkinter; pass a path instead."}

        def run() -> str:
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            try:
                filetypes = [
                    ("ANAE SoundGraph", "*.soundgraph *.soundgraph.json"),
                    ("ANAE project JSON", "*.json"),
                    ("All files", "*.*"),
                ]
                if kind == "open":
                    return filedialog.askopenfilename(title="打开 ANAE 工程", filetypes=filetypes)
                return filedialog.asksaveasfilename(
                    title="保存 ANAE 工程",
                    initialfile=suggested or "untitled.soundgraph",
                    defaultextension=".soundgraph",
                    filetypes=filetypes,
                )
            finally:
                root.destroy()

        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as FutureTimeout
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(run)
            try:
                selected = future.result(timeout=300)
            except FutureTimeout:  # pragma: no cover - user left the dialog open
                return None, {"code": "TIMEOUT", "message": "the file dialog timed out."}
            except Exception as error:  # pragma: no cover - host GUI failure
                return None, {"code": "INTERNAL", "message": f"the file dialog failed: {error}"}
        return (selected or None), None

    @app.post("/api/anae/v1/dialogs/open")
    def dialog_open() -> JSONResponse:
        path, error = _native_dialog("open")
        if error is not None:
            return result_response({"ok": False, "error": error})
        return value_response({"path": path, "cancelled": path is None})

    @app.post("/api/anae/v1/dialogs/save")
    def dialog_save(body: dict = Body(default={})) -> JSONResponse:
        suggested = body.get("suggestedName")
        if not isinstance(suggested, str) or suggested.strip() == "":
            suggested = "untitled.soundgraph"
        path, error = _native_dialog("save", suggested)
        if error is not None:
            return result_response({"ok": False, "error": error})
        return value_response({"path": path, "cancelled": path is None})

    @app.post("/api/anae/v1/projects/{session_id}/render")
    def render_project(session_id: str, body: dict = Body(default={})) -> Response:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        try:
            options = _render_options(body)
        except ValueError as error:
            return _bad_request(str(error))
        rendered = session.render(**options)
        if not rendered.get("ok"):
            return result_response(rendered)
        value = rendered["value"]
        return audio_response(value["wav"], value["revision"],
                              f'anae-{value["revision"]["graphRevision"]}.wav',
                              value["frames"])

    @app.post("/api/anae/v1/projects/{session_id}/render/metadata")
    def render_metadata(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        """JSON projection of a render (for pages that need hashes/readings)."""

        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        try:
            options = _render_options(body)
        except ValueError as error:
            return _bad_request(str(error))
        rendered = entry["session"].render(**options)
        if not rendered.get("ok"):
            return result_response(rendered)
        return value_response(render_payload(rendered), revision_headers(rendered["value"]["revision"]))

    @app.post("/api/anae/v1/projects/{session_id}/preview")
    def preview_project(session_id: str, body: dict = Body(default={})) -> Response:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        duration = body.get("durationSeconds", 0.5)
        sample_rate = body.get("sampleRate", 48000)
        channels = body.get("channels", 1)
        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            return _bad_request("durationSeconds must be a number.")
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
            return _bad_request("sampleRate must be a positive integer.")
        if isinstance(channels, bool) or not isinstance(channels, int) or channels not in (1, 2):
            return _bad_request("channels must be 1 or 2.")
        if not (0 < duration <= 60):
            return _bad_request("durationSeconds must be in (0, 60].")
        rendered = entry["session"].preview(
            duration_seconds=duration,
            sample_rate=sample_rate,
            channels=channels,
        )
        if not rendered.get("ok"):
            return result_response(rendered)
        value = rendered["value"]
        return audio_response(value["wav"], value["revision"], frames=value["frames"])

    @app.post("/api/anae/v1/projects/{session_id}/analyze")
    def analyze_project(session_id: str, body: dict = Body(default={})) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        try:
            options = _render_options(body)
        except ValueError as error:
            return _bad_request(str(error))
        rendered = entry["session"].render(**options)
        if not rendered.get("ok"):
            return result_response(rendered)
        analyzed = entry["session"].analyze(render_result=rendered)
        if not analyzed.get("ok"):
            return result_response(analyzed)
        return value_response(analysis_payload(analyzed),
                              revision_headers(analyzed["value"]["revision"]))

    @app.post("/api/anae/v1/projects/{session_id}/close")
    def close_project(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        revision = session.revision()
        path_key = entry.get("pathKey")
        with path_lock_for(path_key or ""):
            with lock:
                sessions.pop(session_id, None)
            release_path_owner(path_key, session_id)
            session.close()
        return value_response({"sessionId": session_id, "closed": True},
                              revision_headers(revision))

    @app.get("/api/anae/v1/projects/{session_id}/download")
    def download_wav(session_id: str, durationSeconds: float = 1.0,
                     sampleRate: int = 48000, channels: int = 1) -> Response:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        if not (0 < durationSeconds <= 600) or sampleRate <= 0 or channels not in (1, 2):
            return _bad_request("download needs durationSeconds in (0, 600], "
                                "a positive sampleRate and channels 1 or 2.")
        rendered = entry["session"].render(duration_seconds=durationSeconds,
                                           sample_rate=sampleRate, channels=channels)
        if not rendered.get("ok"):
            return result_response(rendered)
        value = rendered["value"]
        return audio_response(value["wav"], value["revision"],
                              f'anae-{value["revision"]["graphRevision"]}.wav',
                              value["frames"])

    ui_dir = os.environ.get("ANAE_API_UI_DIR")
    if ui_dir and Path(ui_dir).is_dir():
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles

        @app.get("/migration.html", include_in_schema=False)
        def migration_alias():
            """Alias for the earlier 08 evidence page; same Python Studio app."""

            return FileResponse(Path(ui_dir) / "index.html",
                                headers={"Cache-Control": "no-store"})

        @app.get("/", include_in_schema=False)
        def studio_index():
            """Always hand out the current build, so a stale tab cannot keep an
            old bundle (and old error text) after a rebuild."""

            return FileResponse(Path(ui_dir) / "index.html",
                                headers={"Cache-Control": "no-store"})

        app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")
    return app


def unwrap_ok(result: Mapping[str, Any]) -> Any:
    return result.get("value") if result.get("ok") else None


def _render_options(body: Mapping[str, Any]) -> dict:
    """Map/validate the public render options; raises ValueError on misuse."""

    options: dict = {}
    allowed = {"durationSeconds", "sampleRate", "blockFrames", "channels", "seed",
               "expectedRevision"}
    unknown = set(body) - allowed
    if "frames" in body:
        raise ValueError("frames is not a public render option; use durationSeconds.")
    if unknown:
        raise ValueError(f"unknown render option(s): {', '.join(sorted(unknown))}")

    def numeric(key: str, *, integer: bool = False, minimum: float | None = None,
                maximum: float | None = None) -> Any:
        if key not in body:
            return None
        value = body[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a {'integer' if integer else 'number'}.")
        if integer and int(value) != value:
            raise ValueError(f"{key} must be an integer.")
        if minimum is not None and value < minimum:
            raise ValueError(f"{key} must be >= {minimum}.")
        if maximum is not None and value > maximum:
            raise ValueError(f"{key} must be <= {maximum}.")
        return int(value) if integer else value

    if "durationSeconds" in body:
        options["duration_seconds"] = numeric("durationSeconds", minimum=0.000001,
                                              maximum=600.0)
    if "sampleRate" in body:
        options["sample_rate"] = numeric("sampleRate", integer=True, minimum=8000,
                                         maximum=192000)
    if "blockFrames" in body:
        options["block_frames"] = numeric("blockFrames", integer=True, minimum=1,
                                          maximum=8192)
    if "channels" in body:
        channels = numeric("channels", integer=True, minimum=1, maximum=2)
        options["channels"] = channels
    if "seed" in body:
        options["seed"] = numeric("seed", integer=True)
    if "expectedRevision" in body:
        options["expected_revision"] = numeric("expectedRevision", integer=True,
                                               minimum=0)
    return options


def _not_found(message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": {"code": "NOT_FOUND", "message": message}},
                        status_code=404, headers={"Cache-Control": "no-store"})


def _bad_request(message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": {"code": "INVALID_SCHEMA", "message": message}},
                        status_code=422, headers={"Cache-Control": "no-store"})


app = create_app() if os.environ.get("ANAE_API_EAGER") else None
