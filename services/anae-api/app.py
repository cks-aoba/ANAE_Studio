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
    "PLAN_EMPTY_CONTENT": 502,
    "PLAN_JSON_INVALID": 422,
    "PLAN_JSON_MISSING": 422,
    "PLAN_NOT_OBJECT": 422,
    "PLAN_WRONG_KIND": 422,
    "PLAN_REPAIR_BUDGET_EXHAUSTED": 422,
    "EDIT_PLAN_EMPTY_CONTENT": 502,
    "EDIT_PLAN_JSON_INVALID": 422,
    "EDIT_PLAN_JSON_MISSING": 422,
    "EDIT_PLAN_NOT_OBJECT": 422,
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
    from anae_agent import recordings
    from anae_agent import programming as sdk_programming
    from anae_agent import acoustic_review, plan_preflight
    from anae_agent import planning as sound_planning
    from anae_agent import soundplan
    from anae_agent import editplan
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
    # M3-05: iterative-edit records (one per edit run). The draft keeps the
    # operations/code/execution; the edit record keeps intent, plan, revisions
    # and the host's real scope verdict. Persistence is ``edits[]`` in the
    # project history bundle, merged on save so the frozen M3-04 frontend does
    # not have to send it.
    project_edits: Dict[str, Dict[str, Any]] = {}
    edits_lock = threading.RLock()
    # M3-05a (I-027): every project identity has a history *generation*. An
    # explicit history clear bumps it, so no in-memory record, in-flight task or
    # stale browser bundle from the previous generation can resurrect a cleared
    # record into queries, model prompts or disk.
    history_generations: Dict[str, int] = {}
    # Record ids that belonged to a cleared history, per project identity. A
    # stale window that still holds the old bundle must not write them back.
    cleared_record_ids: Dict[str, Dict[str, set]] = {}
    history_lock = threading.RLock()
    # M3-05: the router classifies create vs edit. The Studio's frozen frontend
    # only forwards the instruction, so the route decision is remembered briefly
    # and matched by (session, instruction) when the draft task starts.
    pending_routes: Dict[tuple, Dict[str, Any]] = {}
    routes_lock = threading.RLock()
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

    # -- M3-05a: history generations ------------------------------------
    # A *project identity* is the canonical file path. Unsaved projects get a
    # session-scoped identity so their in-memory records still obey the same
    # rules (a clear of an unsaved project is a no-op, but a save re-keys them).

    def project_key_for(entry: Optional[dict]) -> Optional[str]:
        if entry is None:
            return None
        key = entry.get("pathKey")
        if isinstance(key, str) and key:
            return key
        session = entry.get("session")
        session_id = getattr(session, "session_id", None)
        return f"session:{session_id}" if isinstance(session_id, str) else None

    def current_generation(key: Optional[str]) -> int:
        if not isinstance(key, str) or not key:
            return 0
        with history_lock:
            return int(history_generations.get(key, 0))

    def bump_generation(key: str) -> int:
        with history_lock:
            value = int(history_generations.get(key, 0)) + 1
            history_generations[key] = value
            return value

    def note_cleared_ids(key: str, *, edits: Any = (), plans: Any = (),
                         drafts: Any = (), conversations: Any = (),
                         runs: Any = ()) -> None:
        with history_lock:
            bucket = cleared_record_ids.setdefault(key, {
                "edits": set(), "plans": set(), "drafts": set(),
                "conversations": set(), "runs": set()})
            for name, values in (("edits", edits), ("plans", plans),
                                 ("drafts", drafts), ("conversations", conversations),
                                 ("runs", runs)):
                for value in values:
                    if isinstance(value, str) and value:
                        bucket[name].add(value)
                # Keep the tombstone set bounded; the oldest ids fall out first.
                if len(bucket[name]) > 400:
                    bucket[name] = set(list(bucket[name])[-400:])

    def cleared_ids(key: Optional[str]) -> Dict[str, set]:
        if not isinstance(key, str) or not key:
            return {name: set() for name in
                    ("edits", "plans", "drafts", "conversations", "runs")}
        with history_lock:
            bucket = cleared_record_ids.get(key)
            return {name: set(bucket.get(name, set())) for name in
                    ("edits", "plans", "drafts", "conversations", "runs")} \
                if bucket else {name: set() for name in
                                ("edits", "plans", "drafts", "conversations", "runs")}

    def tag_memory_record(record: Dict[str, Any], entry: Optional[dict]) -> bool:
        """Stamp an in-memory record with its generation; false if stale."""

        key = project_key_for(entry)
        if key is None:
            return False
        record["historyKey"] = key
        record["historyGeneration"] = current_generation(key)
        return True

    def record_visible(record: Mapping[str, Any], entry: Optional[dict]) -> bool:
        """A memory record belongs to the current generation of this project."""

        key = project_key_for(entry)
        if key is None:
            return False
        if record.get("historyKey") != key:
            return False
        return record.get("historyGeneration") == current_generation(key)

    def entry_for_session(session_id: Any) -> Optional[dict]:
        if not isinstance(session_id, str) or not session_id:
            return None
        return session_for(session_id)

    def rekey_session_records(session_id: str, entry: dict) -> None:
        """After a save/save-as the session's records follow the new identity."""

        key = project_key_for(entry)
        generation = current_generation(key)
        with edits_lock:
            for record in project_edits.values():
                if record.get("sessionId") == session_id:
                    record["historyKey"] = key
                    record["historyGeneration"] = generation
        with plans_lock:
            for record in project_plans.values():
                if record.get("sessionId") == session_id:
                    record["historyKey"] = key
                    record["historyGeneration"] = generation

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
        # M3-05a: records created while the project was unsaved (or under the
        # previous identity during save-as) follow the session to the new
        # project identity instead of disappearing from the edit history.
        rekey_session_records(session.session_id, entry)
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
        # M3-05: persist iterative-edit records (and stamp the draft links) even
        # though the frozen M3-04 frontend does not send ``edits`` itself.
        bundle = merge_history_edits(entry, bundle)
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

    def _invalidate_history_generation(entry: dict, *,
                                       captured: Mapping[str, Any]) -> dict:
        """Bump the project's history generation and drop its live records.

        Used by an explicit clear (saved project) and by a clear on an unsaved
        project, so no in-memory record, in-flight task or stale browser bundle
        can resurrect cleared history (I-027).
        """

        key = project_key_for(entry)
        if key is None:
            return {"generation": 0, "clearedEditIds": 0}
        disk = captured if isinstance(captured, Mapping) else {}
        with edits_lock:
            memory_edits = [record for record in project_edits.values()
                            if record.get("historyKey") == key]
        with plans_lock:
            memory_plans = [record for record in project_plans.values()
                            if record.get("historyKey") == key]
        note_cleared_ids(
            key,
            edits=list(disk.get("edits") or [])
            + [str(record.get("editId")) for record in memory_edits
               if record.get("editId")],
            plans=list(disk.get("plans") or [])
            + [str((record.get("plan") or {}).get("planId"))
               for record in memory_plans if (record.get("plan") or {}).get("planId")],
            drafts=list(disk.get("drafts") or [])
            + [str(record.get("draftId"))
               for record in memory_edits if record.get("draftId")],
            conversations=disk.get("conversations") or [],
            runs=disk.get("runs") or [])
        generation = bump_generation(key)
        # Drop the live records of *every* session of this project identity
        # (two windows on the same file share the generation).
        with edits_lock:
            for edit_id in [edit_id for edit_id, record in project_edits.items()
                            if record.get("historyKey") == key]:
                project_edits.pop(edit_id, None)
        with plans_lock:
            for plan_id in [plan_id for plan_id, record in project_plans.items()
                            if record.get("historyKey") == key]:
                project_plans.pop(plan_id, None)
        # Pending drafts of the cleared generation stay usable for the project,
        # but they may no longer add history records.
        with drafts_lock:
            for record in project_drafts.values():
                if record.get("historyKey") == key:
                    record["historyGeneration"] = generation
                    record["historyCleared"] = True
        return {"generation": generation,
                "clearedEditIds": len(cleared_ids(key)["edits"])}

    @app.delete("/api/anae/v1/projects/{session_id}/project-history")
    def clear_project_history(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        session = entry["session"]
        path = session.path
        key = project_key_for(entry)
        if not isinstance(path, str) or not path:
            # No history file yet, but the session may hold in-memory records
            # (unsaved project). Clearing still invalidates them so the Studio's
            # history view, the model context and later saves stay consistent.
            removed = _invalidate_history_generation(entry, captured={})
            return value_response({"removed": False,
                                   "historyGeneration": removed["generation"],
                                   "clearedEditIds": removed["clearedEditIds"]})
        # Remember exactly what is being cleared (disk + live memory) *before*
        # deleting it, so a stale window or a late task cannot write it back.
        disk_ids: Dict[str, Dict[str, list]] = {}
        try:
            snapshot = project_history.snapshot_for_api(
                path, session.revision().get("graphId"))
            bundle = snapshot.get("bundle") or {}
            disk_ids = {
                "edits": [str(item.get("editId")) for item in bundle.get("edits") or []
                          if isinstance(item, Mapping) and item.get("editId")],
                "plans": [str(item.get("planId")) for item in bundle.get("plans") or []
                          if isinstance(item, Mapping) and item.get("planId")],
                "drafts": [str(item.get("draftId")) for item in bundle.get("drafts") or []
                           if isinstance(item, Mapping) and item.get("draftId")],
                "conversations": [str(item.get("id"))
                                  for item in bundle.get("conversations") or []
                                  if isinstance(item, Mapping) and item.get("id")],
                "runs": [str(item.get("runId")) for item in bundle.get("runs") or []
                         if isinstance(item, Mapping) and item.get("runId")],
            }
        except Exception:  # noqa: BLE001 - a broken history is still clearable
            disk_ids = {}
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
        invalidated = _invalidate_history_generation(entry, captured=disk_ids)
        cleared = dict(cleared)
        cleared["historyGeneration"] = invalidated["generation"]
        cleared["clearedEditIds"] = invalidated["clearedEditIds"]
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

    def remember_plan(record: Dict[str, Any], *,
                      expected_generation: Optional[int] = None) -> bool:
        entry = entry_for_session(record.get("sessionId"))
        key = project_key_for(entry)
        if key is None:
            return False
        if expected_generation is not None and current_generation(key) != expected_generation:
            return False
        record["historyKey"] = key
        record["historyGeneration"] = current_generation(key)
        with plans_lock:
            project_plans[record["plan"]["planId"]] = record
        trim_plans()
        return True

    def update_plan_status(plan_id: Any, status: str, **fields: Any) -> Optional[dict]:
        """Advance a plan's lifecycle. Only the host ever writes these fields."""

        if not isinstance(plan_id, str) or not plan_id:
            return None
        with plans_lock:
            record = project_plans.get(plan_id)
            if record is None:
                return None
            if not record_visible(record, entry_for_session(record.get("sessionId"))):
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
        entry = entry_for_session(session_id)
        with plans_lock:
            records = [record for record in project_plans.values()
                       if record.get("sessionId") == session_id
                       and record_visible(record, entry)]
        records.sort(key=lambda item: str(item.get("createdAt") or ""))
        return [record["plan"] for record in records]

    def plan_for_session(session_id: str, plan_id: str) -> Optional[dict]:
        with plans_lock:
            record = project_plans.get(plan_id)
        if record is None or record.get("sessionId") != session_id:
            return None
        return record["plan"]

    # -- M3-05: iterative edit records and create/edit routing -----------

    _EDIT_HISTORY_KEYS = (
        "editId", "conversationId", "draftId", "status", "createdAt", "updatedAt",
        "baseGraphRevision", "appliedRevision", "appliedAt", "instruction",
        "summary", "editType", "planId", "editPlan", "scopeCheck", "model",
        "provider", "usage", "latencyMs",
    )

    def trim_edits() -> None:
        with edits_lock:
            if len(project_edits) <= 60:
                return
            for edit_id in list(project_edits)[:len(project_edits) - 60]:
                project_edits.pop(edit_id, None)

    def remember_edit(record: Dict[str, Any], *,
                      expected_generation: Optional[int] = None) -> bool:
        """Store an edit record for the *current* history generation only.

        ``expected_generation`` is captured when an edit task starts: a task that
        began before the user cleared the project history must never re-inject
        its record afterwards.
        """

        entry = entry_for_session(record.get("sessionId"))
        key = project_key_for(entry)
        if key is None:
            return False
        if expected_generation is not None and current_generation(key) != expected_generation:
            return False
        record["historyKey"] = key
        record["historyGeneration"] = current_generation(key)
        with edits_lock:
            project_edits[record["editId"]] = record
        trim_edits()
        return True

    def update_edit_status(edit_id: Any, status: str, **fields: Any) -> Optional[dict]:
        """Advance an edit's lifecycle. Only the host ever writes these fields."""

        if not isinstance(edit_id, str) or not edit_id:
            return None
        with edits_lock:
            record = project_edits.get(edit_id)
            if record is None:
                return None
            entry = entry_for_session(record.get("sessionId"))
            if not record_visible(record, entry):
                return None
            if record.get("status") in ("applied", "discarded", "expired") \
                    and status == "validated":
                return record
            record["status"] = status
            for key in ("appliedRevision", "appliedAt", "draftId"):
                if key in fields:
                    record[key] = fields[key]
            record["updatedAt"] = _iso_now()
            plan = record.get("editPlan")
            if isinstance(plan, dict):
                plan["status"] = status
                if "appliedRevision" in fields:
                    plan["appliedRevision"] = fields["appliedRevision"]
                if "appliedAt" in fields:
                    plan["appliedAt"] = fields["appliedAt"]
            return record

    def edit_history_records(session_id: str) -> list:
        """In-memory edit records of one session, in history-record shape.

        Only records from the current history generation survive: an explicit
        clear invalidates everything created before it (I-027).
        """

        entry = entry_for_session(session_id)
        with edits_lock:
            records = [{key: record.get(key) for key in _EDIT_HISTORY_KEYS}
                       for record in project_edits.values()
                       if record.get("sessionId") == session_id
                       and record_visible(record, entry)]
        records.sort(key=lambda item: str(item.get("createdAt") or ""))
        return records

    def edit_records_for_session(session: Any, session_id: str) -> list:
        """Every edit record the current generation may show or reference.

        Display history = saved bundle + live memory, both filtered by the
        history generation and the cleared-id tombstones. Order is by createdAt.
        """

        entry = entry_for_session(session_id)
        cleared = cleared_ids(project_key_for(entry))
        merged: Dict[str, dict] = {}
        for record in saved_edits(session):
            edit_id = record.get("editId")
            if isinstance(edit_id, str) and edit_id and edit_id not in cleared["edits"]:
                merged[edit_id] = record
        for record in edit_history_records(session_id):
            edit_id = record.get("editId")
            if isinstance(edit_id, str) and edit_id:
                merged[edit_id] = record
        return sorted(merged.values(),
                      key=lambda item: str(item.get("createdAt") or ""))

    def saved_edits(session: Any) -> list:
        """Edits stored in this project's history bundle (survive a restart)."""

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
        entry = entry_for_session(getattr(session, "session_id", None))
        cleared = cleared_ids(project_key_for(entry))
        return [item for item in ((snapshot.get("bundle") or {}).get("edits") or [])
                if isinstance(item, dict)
                and str(item.get("editId") or "") not in cleared["edits"]]

    def merge_history_edits(entry: dict, bundle: dict) -> dict:
        """Merge this project's edit records into a history bundle before write.

        The frozen M3-04 frontend builds the bundle from what it knows; it sends
        drafts and plans but not ``edits``. To persist iterative edits without
        touching the frontend, the server unions (a) edits the client sent,
        (b) edits already on disk, and (c) this session's live edit records
        (newest wins), attaches ``editId`` to the matching drafts, and appends
        the edit drafts the client did not send. No model data is invented: all
        records were produced by the host on this project.
        """

        session = entry["session"]
        session_id = session.session_id
        key = project_key_for(entry)
        cleared = cleared_ids(key)
        # A stale window still holding the pre-clear bundle must not write the
        # cleared records back (I-027).
        merged: Dict[str, dict] = {}
        for item in (bundle.get("edits") if isinstance(bundle.get("edits"), list)
                     else []) or []:
            if isinstance(item, dict) and isinstance(item.get("editId"), str) \
                    and item["editId"] not in cleared["edits"]:
                merged[item["editId"]] = item
        for item in saved_edits(session):
            if isinstance(item.get("editId"), str) and item["editId"] not in cleared["edits"]:
                merged[item["editId"]] = item
        for record in edit_history_records(session_id):
            if isinstance(record.get("editId"), str):
                merged[record["editId"]] = record
        records = sorted(merged.values(),
                         key=lambda item: str(item.get("createdAt") or ""))
        if len(records) > project_history.MAX_EDITS:
            records = records[-project_history.MAX_EDITS:]
        result = dict(bundle)
        result["edits"] = records
        raw_conversations = bundle.get("conversations")
        if isinstance(raw_conversations, list):
            result["conversations"] = [
                item for item in raw_conversations
                if not (isinstance(item, dict)
                        and str(item.get("id") or "") in cleared["conversations"])]
        raw_runs = bundle.get("runs")
        if isinstance(raw_runs, list):
            result["runs"] = [
                item for item in raw_runs
                if not (isinstance(item, dict)
                        and str(item.get("runId") or "") in cleared["runs"])]
        # The frozen M3-04 frontend ties the plan card's lifecycle to the live
        # plan, so applying/discarding an *edit* draft rewrites the original
        # plan record's status/draftId/appliedRevision. Restore the original
        # plan's own lifecycle from the host's in-memory record while keeping the
        # client's re-evaluated mapping (which describes the current graph). The
        # edit records carry the edit lifecycle; the plan body stays immutable.
        plan_entry = entry_for_session(session_id)
        with plans_lock:
            memory_plans = {
                plan_id: record for plan_id, record in project_plans.items()
                if record.get("sessionId") == session_id
                and record_visible(record, plan_entry)}
        raw_plans = bundle.get("plans")
        if isinstance(raw_plans, list):
            raw_plans = [item for item in raw_plans
                         if not (isinstance(item, dict)
                                 and str(item.get("planId") or "") in cleared["plans"])]
        if isinstance(raw_plans, list) and memory_plans:
            normalized_plans = []
            for item in raw_plans:
                if not isinstance(item, dict):
                    normalized_plans.append(item)
                    continue
                plan_id = item.get("planId")
                memory = memory_plans.get(plan_id) if isinstance(plan_id, str) else None
                if memory is None:
                    normalized_plans.append(item)
                    continue
                memory_plan = memory.get("plan") or {}
                fixed = dict(item)
                for key in ("draftId", "status", "appliedRevision", "appliedAt"):
                    if key in memory_plan:
                        fixed[key] = memory_plan[key]
                if fixed.get("mapping") is None and memory_plan.get("mapping") is not None:
                    fixed["mapping"] = memory_plan["mapping"]
                normalized_plans.append(fixed)
            result["plans"] = normalized_plans
        raw_drafts = bundle.get("drafts")
        drafts = list(raw_drafts) if isinstance(raw_drafts, list) else []
        # Drop drafts that belonged to the cleared history, or whose edit record
        # was cleared (the edit draft is part of that history).
        drafts = [draft for draft in drafts
                  if not (isinstance(draft, dict)
                          and (str(draft.get("draftId") or "") in cleared["drafts"]
                               or str(draft.get("editId") or "") in cleared["edits"]))]
        known = {draft.get("draftId") for draft in drafts if isinstance(draft, dict)}
        with drafts_lock:
            memory_drafts = {
                draft_id: record for draft_id, record in project_drafts.items()
                if record.get("sessionId") == session_id
                and record.get("mode") == "edit"
                and not record.get("historyCleared")}
        for edit in records:
            draft_id = edit.get("draftId")
            if not isinstance(draft_id, str) or not draft_id:
                continue
            stamped = False
            for draft in drafts:
                if isinstance(draft, dict) and draft.get("draftId") == draft_id:
                    draft["editId"] = edit["editId"]
                    draft["mode"] = "edit"
                    stamped = True
            if stamped or draft_id in known:
                continue
            record = memory_drafts.get(draft_id)
            if record is None:
                continue
            drafts.append({
                "draftId": record["draftId"],
                "conversationId": record.get("conversationId"),
                "baseGraphRevision": record.get("baseGraphRevision"),
                "status": record.get("status"),
                "createdAt": record.get("createdAt"),
                "summary": record.get("summary") or "",
                "operationCount": record.get("operationCount") or 0,
                "code": record.get("code"),
                "diagnostics": [],
                "instruction": record.get("instruction") or "",
                "operations": record.get("operations") or [],
                "draftGraphRevision": record.get("draftGraphRevision"),
                "model": record.get("model"),
                "provider": record.get("provider"),
                "usage": record.get("usage"),
                "latencyMs": record.get("latencyMs"),
                "execution": record.get("execution"),
                "planId": (record.get("plan") or {}).get("planId"),
                "mode": "edit",
                "editId": edit["editId"],
            })
            known.add(draft_id)
        if isinstance(raw_drafts, list):
            result["drafts"] = drafts
        return result

    def remember_pending_route(session_id: str, instruction: str,
                               mode: Any) -> None:
        if mode not in ("create", "edit"):
            return
        key = (session_id, instruction.strip())
        with routes_lock:
            pending_routes[key] = {"mode": mode, "at": time.time()}
            while len(pending_routes) > 100:
                pending_routes.pop(next(iter(pending_routes)))

    def resolve_route_mode(session_id: str, instruction: str) -> Optional[str]:
        key = (session_id, instruction.strip())
        with routes_lock:
            item = pending_routes.get(key)
            if item is None:
                return None
            if time.time() - float(item.get("at") or 0) > 120.0:
                pending_routes.pop(key, None)
                return None
            return item.get("mode")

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

    def _edit_display(edit_plan: Optional[Mapping[str, Any]],
                      applied_plan: Optional[Mapping[str, Any]],
                      base_graph: Mapping[str, Any],
                      catalog: Sequence[Mapping[str, Any]],
                      scope: Optional[Mapping[str, Any]]) -> dict:
        """Factual display data for an edit draft (targets with units, layers).

        The Studio must show "0.35 s → 0.60 s" without guessing units from
        parameter names: units and module ids come from the real catalog and
        values from the real graph. Nothing here is invented.
        """

        index: Dict[str, Mapping[str, Any]] = {}
        for entry in catalog or []:
            if isinstance(entry, Mapping):
                index[f"{entry.get('id')}@{entry.get('version')}"] = entry
        nodes = {str(node.get("id")): node for node in base_graph.get("nodes") or []
                 if isinstance(node, Mapping)}
        plan = edit_plan if isinstance(edit_plan, Mapping) else {}
        targets = plan.get("targets") if isinstance(plan.get("targets"), Mapping) else {}

        def spec(node_id: str, parameter_id: str) -> Mapping[str, Any]:
            node = nodes.get(node_id) or {}
            module = index.get(f"{node.get('moduleId')}@{node.get('moduleVersion')}") or {}
            for parameter in module.get("parameters") or []:
                if isinstance(parameter, Mapping) and parameter.get("id") == parameter_id:
                    return parameter
            return {}

        parameter_targets: List[dict] = []
        for item in targets.get("parameters") or []:
            if not isinstance(item, Mapping):
                continue
            node_id = str(item.get("nodeId"))
            parameter_id = str(item.get("parameterId"))
            parameter = spec(node_id, parameter_id)
            node = nodes.get(node_id) or {}
            parameter_targets.append({
                "nodeId": node_id,
                "parameterId": parameter_id,
                "moduleId": node.get("moduleId"),
                "moduleVersion": node.get("moduleVersion"),
                "unit": parameter.get("unit", ""),
                "change": item.get("change"),
                "before": (node.get("parameters") or {}).get(parameter_id),
                "expectedValue": item.get("expectedValue"),
                "minimum": parameter.get("minimum"),
                "maximum": parameter.get("maximum"),
                "reason": item.get("reason", ""),
            })
        envelope_targets: List[dict] = []
        for item in targets.get("envelopes") or []:
            if not isinstance(item, Mapping):
                continue
            node_id = str(item.get("nodeId"))
            parameter_id = str(item.get("parameterId"))
            parameter = spec(node_id, parameter_id)
            node = nodes.get(node_id) or {}
            envelope_targets.append({
                "nodeId": node_id,
                "parameterId": parameter_id,
                "moduleId": node.get("moduleId"),
                "unit": parameter.get("unit", ""),
                "before": (node.get("envelopes") or {}).get(parameter_id),
                "expectedPoints": item.get("expectedPoints"),
                "reason": item.get("reason", ""),
            })
        # Enrich the semantic diff with the same facts the table needs.
        if isinstance(scope, Mapping):
            diff = scope.get("diff")
            if isinstance(diff, dict):
                for node_entry in ((diff.get("nodes") or {}).get("changed") or []):
                    if not isinstance(node_entry, Mapping):
                        continue
                    node_id = str(node_entry.get("nodeId"))
                    node = nodes.get(node_id) or {}
                    for change in node_entry.get("changes") or []:
                        if not isinstance(change, dict):
                            continue
                        change.setdefault("moduleId", node.get("moduleId"))
                        if change.get("field") == "parameters":
                            parameter = spec(node_id, str(change.get("parameterId")))
                            change.setdefault("unit", parameter.get("unit", ""))
        layers: List[dict] = []
        layer_names: Dict[str, str] = {}
        if isinstance(applied_plan, Mapping):
            for layer in applied_plan.get("layers") or []:
                if isinstance(layer, Mapping) and isinstance(layer.get("layerId"), str):
                    layer_names[str(layer["layerId"])] = str(layer.get("name") or "")
        mapping = (applied_plan or {}).get("mapping") if isinstance(applied_plan, Mapping) else None
        layer_nodes: Dict[str, List[str]] = {}
        if isinstance(mapping, Mapping):
            for layer in mapping.get("layers") or []:
                if isinstance(layer, Mapping) and isinstance(layer.get("layerId"), str):
                    layer_nodes[str(layer["layerId"])] = [
                        str(item) for item in layer.get("nodeIds") or []]
        for layer in targets.get("layers") or []:
            if isinstance(layer, Mapping) and isinstance(layer.get("layerId"), str):
                layers.append({
                    "layerId": layer["layerId"],
                    "name": layer_names.get(layer["layerId"], ""),
                    "nodeIds": layer.get("nodeIds") or layer_nodes.get(layer["layerId"], []),
                    "reason": layer.get("reason", ""),
                })
        return {
            "intent": {
                "summary": (plan.get("intent") or {}).get("summary"),
                "editType": (plan.get("intent") or {}).get("editType"),
                "requestText": (plan.get("intent") or {}).get("requestText"),
            },
            "targets": {"parameters": parameter_targets,
                        "envelopes": envelope_targets,
                        "layers": layers,
                        "nodes": [{"nodeId": item.get("nodeId"),
                                   "moduleId": (nodes.get(str(item.get("nodeId"))) or {}).get("moduleId")}
                                  for item in targets.get("nodes") or []
                                  if isinstance(item, Mapping)],
                        "newNodes": [{"nodeId": item.get("nodeId"),
                                      "moduleId": item.get("moduleId"),
                                      "moduleVersion": item.get("moduleVersion"),
                                      "layerId": item.get("layerId"),
                                      "purpose": item.get("purpose", "")}
                                     for item in targets.get("newNodes") or []
                                     if isinstance(item, Mapping)],
                        "removeNodes": [{"nodeId": item.get("nodeId"),
                                         "reason": item.get("reason", "")}
                                        for item in targets.get("removeNodes") or []
                                        if isinstance(item, Mapping)],
                        "newConnections": list(targets.get("newConnections") or []),
                        "removeConnections": list(targets.get("removeConnections") or []),
                        "output": targets.get("output")},
            "preserve": list((plan.get("preserve") or {}).get("layers") or [])
            + list((plan.get("preserve") or {}).get("nodes") or []),
            "sharedImpact": list(scope.get("sharedImpact") or [])
            if isinstance(scope, Mapping) else [],
            "scopePassed": None if not isinstance(scope, Mapping) else bool(scope.get("passed")),
        }

    def _candidate_render_probe(document: Any) -> Optional[dict]:
        """M3-05: an edit candidate must be renderable before it becomes a draft.

        The isolated build validates the graph; the native engine additionally
        requires every audio node to have a real source (for example a
        resonator cannot be left with an unconnected audio input). A draft that
        cannot be auditioned is not a finished local edit, so the host probes a
        throw-away render (never the project) and feeds the failure back into the
        repair budget. Returns ``{"code","message"}`` when the candidate cannot
        render, else ``None``.
        """

        if not isinstance(document, Mapping):
            return {"code": "EDIT_RENDER_FAILED", "message": "候选工程文档不可用，无法试听。"}
        try:
            created = sdk.create_session(document)
        except Exception as error:  # noqa: BLE001 - reported, never fatal
            return {"code": "EDIT_RENDER_FAILED",
                    "message": f"候选工程无法加载：{error}"}
        if not created.get("ok"):
            error = created.get("error") or {}
            return {"code": "EDIT_RENDER_FAILED",
                    "message": str(error.get("message") or "候选工程无法加载，不能试听。")}
        probe = created["value"]
        try:
            rendered = probe.preview(duration_seconds=0.05, sample_rate=8000,
                                     channels=1)
        except Exception as error:  # noqa: BLE001 - reported, never fatal
            return {"code": "EDIT_RENDER_FAILED",
                    "message": f"候选工程渲染失败：{error}"}
        finally:
            try:
                sdk.close_session(probe.session_id)
            except Exception:  # pragma: no cover - close must never mask the result
                pass
        if not rendered.get("ok"):
            error = rendered.get("error") or {}
            return {"code": "EDIT_RENDER_FAILED",
                    "message": str(error.get("message") or "候选工程无法渲染出声音。")}
        return None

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

        wiring_changes = []
        library = recordings.library() if ctx.get("task_id") else None
        targets = {}

        def adopt(body: Any, *, route: str,
                  generated: Optional[Mapping[str, Any]] = None) -> dict:
            if generated is not None:
                targets.clear()
                targets.update(recordings.extract(body, library))
                body = sound_planning.prepare_model_plan(body, graph)
                wiring_changes.clear()
                canonical = plan_preflight.validate_generated(body, catalog=catalog, graph=graph, changes=wiring_changes)
            else:
                canonical = soundplan.validate_plan(body, catalog=catalog, graph=graph)
            bound = soundplan.bind_host_identity(
                canonical, identity=identity(),
                model={"model": (generated or {}).get("model"),
                       "provider": (generated or {}).get("provider"),
                       "route": route,
                       "latencyMs": (generated or {}).get("latencyMs"),
                       "usage": (generated or {}).get("usage"),
                       # M3-05a: the effective generation parameters (user
                       # settings > task defaults, clamped by server bounds).
                       "params": (generated or {}).get("params"),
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
            recent = []
            if ctx.get("conversation_id"):
                try:
                    recent = agent.conversation(ctx["conversation_id"]).get("messages") or []
                except Exception:
                    pass
            messages = sound_planning.build_plan_prompt(
                instruction, catalog, graph, revision=revision, recent_messages=recent,
                recording_guide=recordings.GUIDE if library else "")
            send("model.requested", {
                "stage": "model", "phase": "plan",
                "label": "请求模型制定声音设计计划", "attempt": 1,
                "durationMs": int((time.monotonic() - prompt_started) * 1000)})
            def accumulate_usage(generated_call: Mapping[str, Any]) -> None:
                call_usage = generated_call.get("usage") or {}
                for key in usage_total:
                    value = call_usage.get(key, call_usage.get(key.replace("Tokens", "_tokens")))
                    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                        usage_total[key] += value

            def plan_failure(error: Any, *, label: str) -> None:
                payload = error.to_dict() if callable(getattr(error, "to_dict", None)) \
                    else {"code": "PLAN_INVALID", "message": str(error)}
                detail = payload.get("detail") if isinstance(payload, Mapping) else None
                send("plan.failed", {
                    "stage": "plan", "label": label,
                    "error": {"code": payload.get("code", "PLAN_INVALID"),
                              "message": payload.get("message") or "计划无效。",
                              "retryable": bool(payload.get("retryable")),
                              "detail": detail},
                    "diagnostics": payload.get("diagnostics") or [],
                    "durationMs": int((time.monotonic() - started) * 1000)})
                raise sdk_programming.ProgrammingError(
                    payload.get("code") or "PLAN_INVALID",
                    payload.get("message") or "声音设计计划没有通过宿主校验。",
                    diagnostics=list(payload.get("diagnostics") or []),
                    retryable=bool(payload.get("retryable")),
                    detail=detail) from None

            model_started = time.monotonic()
            plan_error: Optional[Any] = None
            try:
                generated = agent.generate_once(
                    messages, profile_id=ctx.get("profile_id"), stage="plan",
                    cancel_event=cancel_event,
                    provider_ref=ctx.get("provider_ref"))
            except Exception as error:  # noqa: BLE001 - public error envelope
                if cancel_event is not None and cancel_event.is_set():
                    raise sdk_programming.ProgrammingError(
                        "CANCELLED", "声音计划已取消。") from None
                payload = error.to_dict() if callable(getattr(error, "to_dict", None)) \
                    else {"code": "PLAN_INVALID", "message": str(error)}
                calls += 1
                # M3-05b: a provider that completed with no usable assistant
                # content (reasoning-only / null / truncated before content) gets
                # the same single bounded repair attempt as an invalid plan body.
                if payload.get("code") in ("EMPTY_CONTENT", "INVALID_RESPONSE"):
                    plan_error = error
                    generated = {"content": "", "usage": {}, "model": None,
                                 "provider": None, "latencyMs": None, "params": None}
                else:
                    plan_failure(error, label="模型没有返回可用的声音设计计划")
            if plan_error is None:
                calls += 1
                usage = generated.get("usage") or {}
                accumulate_usage(generated)
                send("model.completed", {
                    "stage": "model", "phase": "plan", "label": "计划模型已返回",
                    "attempt": 1, "model": generated.get("model"),
                    "provider": generated.get("provider"),
                    "finishReason": generated.get("finishReason"),
                    "reasoningChars": generated.get("reasoningChars"),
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
                    plan_error = error
            else:
                validation_started = model_started
            # M3-05b: one bounded correction attempt. The host still validates
            # the corrected body; a second failure is final (no infinite retry).
            if plan is None and plan_error is not None:
                payload = plan_error.to_dict()
                diagnostics = list(payload.get("diagnostics") or [])
                send("plan.repair.started", {
                    "stage": "plan", "label": "自动修正声音设计计划", "attempt": 2,
                    "reason": payload.get("message"),
                    "detail": payload.get("detail"),
                    "finishReason": generated.get("finishReason"),
                    "reasoningChars": generated.get("reasoningChars"),
                    "diagnostics": diagnostics,
                    "durationMs": int((time.monotonic() - validation_started) * 1000)})
                repair_started = time.monotonic()
                repair_messages = sound_planning.build_plan_repair_prompt(
                    messages, generated.get("content") or "",
                    reason=str(payload.get("message") or "计划输出不可用。"),
                    diagnostics=diagnostics)
                try:
                    repaired = agent.generate_once(
                        repair_messages, profile_id=ctx.get("profile_id"),
                        stage="plan-repair", cancel_event=cancel_event,
                        provider_ref=ctx.get("provider_ref"))
                except Exception as error:  # noqa: BLE001
                    if cancel_event is not None and cancel_event.is_set():
                        raise sdk_programming.ProgrammingError(
                            "CANCELLED", "声音计划已取消。") from None
                    plan_failure(error, label="模型没有返回可用的声音设计计划（修正失败）")
                calls += 1
                repair_usage = repaired.get("usage") or {}
                accumulate_usage(repaired)
                send("model.completed", {
                    "stage": "model", "phase": "plan", "label": "修正计划模型已返回",
                    "attempt": 2, "model": repaired.get("model"),
                    "provider": repaired.get("provider"),
                    "finishReason": repaired.get("finishReason"),
                    "reasoningChars": repaired.get("reasoningChars"),
                    "latencyMs": repaired.get("latencyMs"), "usage": repair_usage,
                    "durationMs": int((time.monotonic() - repair_started) * 1000)})
                if cancel_event is not None and cancel_event.is_set():
                    send("plan.cancelled", {"stage": "plan", "label": "计划已取消"})
                    raise sdk_programming.ProgrammingError("CANCELLED", "声音计划已取消。")
                try:
                    reply = sound_planning.parse_plan_reply(repaired["content"])
                    plan = adopt(reply["plan"], route="plan", generated=repaired)
                except (sound_planning.PlanningError, soundplan.SoundPlanError) as error:
                    payload = error.to_dict()
                    plan_failure(error, label="声音设计计划修正后仍未通过校验")
                generated = repaired
                send("plan.repaired", {
                    "stage": "plan", "label": "声音设计计划已自动修正", "attempt": 2,
                    "durationMs": int((time.monotonic() - repair_started) * 1000)})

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
                "targets": targets, "library": library,
                "normalized": bool(wiring_changes or targets),
                "usage": usage_total, "requestId": request_id,
                "createdAt": created_at, "latencyMs": elapsed,
                "validationMs": elapsed}

    def _edit_stage(ctx: Mapping[str, Any], *, emit: Any = None,
                    cancel_event: Any = None) -> Dict[str, Any]:
        """M3-05: the single local-edit planning step on an existing project.

        The live graph is the source of truth. The latest *applied* SoundPlan is
        only a targeting hint and its mapping is re-evaluated against the live
        graph, so a manual edit made in between is never overwritten by a stale
        plan. The model returns a SoundEditPlan; the host validates it, blocks
        on locked targets / preserved-layer conflicts, or reports a clarification
        request instead of writing anything. At most one dedicated model call.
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
        session_id = ctx["session_id"]
        started = time.monotonic()
        edit_id = "edit-" + uuid.uuid4().hex[:16]
        request_id = "req-" + uuid.uuid4().hex[:16]
        created_at = _iso_now()

        # -- current design context: latest applied plan, re-mapped live -----
        applied_plan = None
        mapping = None
        stale_plan = False
        plans: Dict[str, dict] = {}
        for plan in saved_plans(session) + session_plans(session_id):
            plan_id = plan.get("planId")
            if isinstance(plan_id, str) and plan_id:
                plans[plan_id] = plan
        applied = [plan for plan in plans.values() if plan.get("status") == "applied"]
        applied.sort(key=lambda item: str(item.get("appliedAt")
                                          or item.get("createdAt") or ""))
        if applied:
            applied_plan = applied[-1]
            try:
                mapping = soundplan.map_plan_to_graph(
                    applied_plan, graph, catalog=catalog, checked_at=_iso_now())
            except Exception:  # noqa: BLE001 - a hint never breaks the edit
                mapping = None
            stored = applied_plan.get("mapping")
            stored_stale = bool(
                isinstance(stored, Mapping)
                and stored.get("graphRevision") is not None
                and stored.get("graphRevision") != revision.get("graphRevision"))
            # A manual edit since the plan was applied shows up as a real
            # difference between the re-evaluated mapping and the plan; the
            # model must see that the plan is only a hint, never the baseline.
            live_differences = (soundplan.mapping_differences(mapping)
                                if mapping is not None else [])
            stale_plan = stored_stale or bool(live_differences)
        # -- reference resolution (M3-05a / I-028) ---------------------------
        # The display history stays complete (`GET /agent/edits`), but only one
        # *applied*, same-conversation record whose targets still exist may act
        # as the "that layer" hint. A discarded / failed / expired / pending
        # candidate never becomes the baseline or the reference.
        conversation_id = ctx.get("conversation_id")
        visible_edits = edit_records_for_session(session, session_id)
        reference_edit = editplan.select_reference_edit(
            visible_edits, graph, conversation_id=conversation_id,
            current_revision=revision.get("graphRevision"))
        last_edit = reference_edit
        recent: list = []
        if isinstance(conversation_id, str) and conversation_id:
            try:
                recent = list(agent.conversation(conversation_id).get("messages") or [])
            except Exception:  # noqa: BLE001 - stale conversation has no history
                recent = []
        send("edit.started", {
            "stage": "edit", "label": "读取当前工程并理解本轮修改意图",
            "attempt": 1, "editId": edit_id,
            "requestText": instruction,
            "graphRevision": revision.get("graphRevision"),
            "baseGraphRevision": base_revision.get("graphRevision"),
            "nodeCount": len(graph.get("nodes") or []),
            "hasAppliedPlan": applied_plan is not None,
            "appliedPlanId": (applied_plan or {}).get("planId"),
            "planStale": stale_plan, "hasPreviousEdit": last_edit is not None,
            "referenceEdit": None if last_edit is None else {
                "editId": last_edit.get("editId"),
                "state": last_edit.get("state"),
                "appliedRevision": last_edit.get("appliedRevision"),
                "targetNodes": last_edit.get("targetNodes"),
                "missingTargetNodes": last_edit.get("missingTargetNodes"),
            },
            "editHistoryCount": len(visible_edits),
            "planDifferences": [item.get("id") for item in
                                (soundplan.mapping_differences(mapping)
                                 if mapping is not None else [])],
            "durationMs": int((time.monotonic() - started) * 1000)})

        prompt_started = time.monotonic()
        preview = ctx.get("audio_clips")
        baseline_review = acoustic_review.review(
            sdk, ctx.get("review_document"), None if stale_plan else applied_plan,
            cancel_event, branches=True, preview=preview)
        if cancel_event is not None and cancel_event.is_set():
            raise sdk_programming.ProgrammingError("CANCELLED", "已取消工程复测。")
        messages = sound_planning.build_edit_plan_prompt(
            instruction, catalog, graph, revision=revision,
            context_note=acoustic_review.describe(baseline_review, detailed=True),
            applied_plan=applied_plan, mapping=mapping, last_edit=last_edit,
            recent_messages=recent, plan_stale=stale_plan)
        send("model.requested", {
            "stage": "model", "phase": "edit-plan",
            "label": "请求模型制定局部编辑计划", "attempt": 1,
            "durationMs": int((time.monotonic() - prompt_started) * 1000)})
        model_started = time.monotonic()
        # M3-05a: no hard-coded overrides — the shared stage resolver applies
        # the user's profile settings first and the server's safety bounds.
        try:
            generated = agent.generate_once(
                messages, profile_id=ctx.get("profile_id"), stage="edit-plan",
                **({"preview_wav": preview[0]} if preview else {}),
                cancel_event=cancel_event,
                provider_ref=ctx.get("provider_ref"))
        except Exception as error:  # noqa: BLE001 - public error envelope
            if cancel_event is not None and cancel_event.is_set():
                raise sdk_programming.ProgrammingError(
                    "CANCELLED", "局部编辑已取消。") from None
            payload = error.to_dict() if callable(getattr(error, "to_dict", None)) \
                else {"code": "EDIT_PLAN_INVALID", "message": str(error)}
            send("edit.plan.failed", {
                "stage": "edit", "label": "模型没有返回可用的局部编辑计划",
                "error": {"code": payload.get("code", "EDIT_PLAN_INVALID"),
                          "message": payload.get("message") or "局部编辑计划无效。",
                          "retryable": bool(payload.get("retryable")),
                          "detail": payload.get("detail")},
                "diagnostics": payload.get("diagnostics") or [],
                "durationMs": int((time.monotonic() - model_started) * 1000)})
            raise sdk_programming.ProgrammingError(
                payload.get("code") or "EDIT_PLAN_INVALID",
                payload.get("message") or "局部编辑计划无效。",
                diagnostics=list(payload.get("diagnostics") or []),
                retryable=bool(payload.get("retryable")),
                detail=payload.get("detail")) from None
        if cancel_event is not None and cancel_event.is_set():
            raise sdk_programming.ProgrammingError("CANCELLED", "局部编辑已取消。")
        usage = generated.get("usage") or {}
        usage_total = {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}
        for key in usage_total:
            value = usage.get(key, usage.get(key.replace("Tokens", "_tokens")))
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                usage_total[key] = value
        send("model.completed", {
            "stage": "model", "phase": "edit-plan",
            "label": ("已提交音频预览，模型已返回局部编辑计划"
                      if generated.get("audioAttached") else "模型已返回局部编辑计划"),
            "attempt": 1, "editId": edit_id,
            "model": generated.get("model"), "provider": generated.get("provider"),
            "finishReason": generated.get("finishReason"),
            "reasoningChars": generated.get("reasoningChars"),
            "latencyMs": generated.get("latencyMs"), "usage": usage,
            "durationMs": int((time.monotonic() - model_started) * 1000)})

        edit_plan_error: Optional[Any] = None
        reply: Dict[str, Any] = {}
        canonical: Dict[str, Any] = {}

        def validate_edit_plan_body(body: Mapping[str, Any]) -> Dict[str, Any]:
            validated = editplan.validate_edit_plan(
                body, catalog=catalog, graph=graph, applied_plan=applied_plan)
            # M3-05b: a missing sharedImpact declaration is a model-plan omission
            # (not a locked/preserve refusal): surface it BEFORE generation so
            # the single bounded edit-plan repair can add the declaration.
            preview = editplan.preview_impact(
                graph, validated, applied_plan=applied_plan)
            blockers = preview.get("blockers") or []
            codes = [str(item.get("code")) for item in blockers]
            # Only a pure missing-sharedImpact declaration is auto-repaired.
            # A preserve/locked refusal keeps the original pre-generation
            # dependency event and is never handed back to the model as a retry.
            if blockers and all(code == "EDIT_SHARED_IMPACT_UNDECLARED"
                                for code in codes):
                requirements = sound_planning.shared_impact_requirements(
                    graph, applied_plan)
                diagnostics = []
                for item in blockers:
                    code = str(item.get("code"))
                    suggestion = ("把被修改的共享路径节点写入 sharedImpact，effect 用 modifies，"
                                  "affectsLayerIds 按共享影响提示如实填写。"
                                  if code == "EDIT_SHARED_IMPACT_UNDECLARED"
                                  else "改用不属于该保留声层路径的节点，或输出 clarify。")
                    if code == "EDIT_SHARED_IMPACT_UNDECLARED":
                        required = []
                        for node_id in str(item.get("target") or "").split(","):
                            node_id = node_id.strip()
                            if not node_id:
                                continue
                            layers = requirements.get(node_id) or list(
                                sorted(set(preview.get("affectedPlanLayers") or [])))
                            required.append({
                                "nodeId": node_id, "effect": "modifies",
                                "affectsLayerIds": layers,
                                "reason": "修改该节点会改变相关声层到输出的路径"})
                        if required:
                            suggestion = ("在 sharedImpact 中逐条补上这些对象（不要省略任一节点）："
                                          + json.dumps(required, ensure_ascii=False))
                    diagnostics.append({
                        "severity": "error", "code": code,
                        "path": ("$.sharedImpact"
                                 if code == "EDIT_SHARED_IMPACT_UNDECLARED"
                                 else "$.preserve"),
                        "message": str(item.get("message") or ""),
                        "target": str(item.get("target") or ""),
                        "suggestion": suggestion,
                        "repairable": code == "EDIT_SHARED_IMPACT_UNDECLARED"})
                first = blockers[0]
                raise editplan.EditPlanError(
                    str(first.get("code") or "EDIT_SCOPE_BLOCKED"),
                    str(first.get("message") or "本次修改会影响要求保留的声层。"),
                    diagnostics)
            return validated

        try:
            reply = sound_planning.parse_edit_plan_reply(generated.get("content") or "")
            canonical = validate_edit_plan_body(reply["editPlan"])
        except (sound_planning.PlanningError, editplan.EditPlanError) as error:
            edit_plan_error = error

        # M3-05b: one bounded correction attempt for the edit plan, matching the
        # creation-plan budget. Shape errors are repairable; semantic refusals
        # (locked targets, unsupported version, scope/preserve violations) are
        # never handed back to the model as a retry.
        if edit_plan_error is not None:
            payload = edit_plan_error.to_dict()
            diagnostics = list(payload.get("diagnostics") or [])
            repairable = not diagnostics or all(
                item.get("repairable") is not False
                for item in diagnostics if isinstance(item, Mapping))
            if not repairable:
                send("edit.plan.failed", {
                    "stage": "edit", "label": "编辑计划未通过宿主校验",
                    "error": {"code": payload.get("code", "EDIT_PLAN_INVALID"),
                              "message": payload.get("message") or "局部编辑计划无效。",
                              "retryable": bool(payload.get("retryable")),
                              "detail": payload.get("detail")},
                    "diagnostics": diagnostics,
                    "durationMs": int((time.monotonic() - model_started) * 1000)})
                raise sdk_programming.ProgrammingError(
                    payload.get("code") or "EDIT_PLAN_INVALID",
                    payload.get("message") or "局部编辑计划无效。",
                    diagnostics=diagnostics,
                    retryable=bool(payload.get("retryable")),
                    detail=payload.get("detail")) from None
            repair_started = time.monotonic()
            send("edit.plan.repair.started", {
                "stage": "edit", "label": "自动修正局部编辑计划", "attempt": 2,
                "editId": edit_id,
                "reason": payload.get("message"),
                "detail": payload.get("detail"),
                "finishReason": generated.get("finishReason"),
                "reasoningChars": generated.get("reasoningChars"),
                "diagnostics": diagnostics,
                "durationMs": int((time.monotonic() - model_started) * 1000)})
            repair_messages = sound_planning.build_edit_plan_repair_prompt(
                messages, generated.get("content") or "",
                reason=str(payload.get("message") or "局部编辑计划不可用。"),
                diagnostics=diagnostics)
            try:
                repaired = agent.generate_once(
                    repair_messages, profile_id=ctx.get("profile_id"),
                    stage="plan-repair", cancel_event=cancel_event,
                    provider_ref=ctx.get("provider_ref"))
            except Exception as error:  # noqa: BLE001 - public error envelope
                if cancel_event is not None and cancel_event.is_set():
                    raise sdk_programming.ProgrammingError(
                        "CANCELLED", "局部编辑已取消。") from None
                error_payload = error.to_dict() \
                    if callable(getattr(error, "to_dict", None)) \
                    else {"code": "EDIT_PLAN_INVALID", "message": str(error)}
                send("edit.plan.failed", {
                    "stage": "edit", "label": "模型没有返回可用的局部编辑计划（修正失败）",
                    "error": {"code": error_payload.get("code", "EDIT_PLAN_INVALID"),
                              "message": error_payload.get("message") or "局部编辑计划无效。",
                              "retryable": bool(error_payload.get("retryable")),
                              "detail": error_payload.get("detail")},
                    "diagnostics": error_payload.get("diagnostics") or [],
                    "durationMs": int((time.monotonic() - repair_started) * 1000)})
                raise sdk_programming.ProgrammingError(
                    error_payload.get("code") or "EDIT_PLAN_INVALID",
                    error_payload.get("message") or "局部编辑计划无效。",
                    diagnostics=list(error_payload.get("diagnostics") or []),
                    retryable=bool(error_payload.get("retryable")),
                    detail=error_payload.get("detail")) from None
            if cancel_event is not None and cancel_event.is_set():
                raise sdk_programming.ProgrammingError("CANCELLED", "局部编辑已取消。")
            repair_usage = repaired.get("usage") or {}
            for key in usage_total:
                value = repair_usage.get(key, repair_usage.get(key.replace("Tokens", "_tokens")))
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    usage_total[key] += value
            send("model.completed", {
                "stage": "model", "phase": "edit-plan",
                "label": "修正编辑计划模型已返回", "attempt": 2,
                "editId": edit_id, "model": repaired.get("model"),
                "provider": repaired.get("provider"),
                "finishReason": repaired.get("finishReason"),
                "reasoningChars": repaired.get("reasoningChars"),
                "latencyMs": repaired.get("latencyMs"), "usage": repair_usage,
                "durationMs": int((time.monotonic() - repair_started) * 1000)})
            try:
                reply = sound_planning.parse_edit_plan_reply(repaired.get("content") or "")
                canonical = validate_edit_plan_body(reply["editPlan"])
            except (sound_planning.PlanningError, editplan.EditPlanError) as error:
                payload = error.to_dict()
                send("edit.plan.failed", {
                    "stage": "edit", "label": "局部编辑计划修正后仍未通过校验",
                    "error": {"code": payload.get("code", "EDIT_PLAN_INVALID"),
                              "message": payload.get("message") or "局部编辑计划无效。",
                              "retryable": bool(payload.get("retryable")),
                              "detail": payload.get("detail")},
                    "diagnostics": payload.get("diagnostics") or [],
                    "durationMs": int((time.monotonic() - repair_started) * 1000)})
                raise sdk_programming.ProgrammingError(
                    payload.get("code") or "EDIT_PLAN_INVALID",
                    payload.get("message") or "局部编辑计划无效。",
                    diagnostics=list(payload.get("diagnostics") or []),
                    retryable=bool(payload.get("retryable")),
                    detail=payload.get("detail")) from None
            generated = repaired
            usage = {"inputTokens": usage_total["inputTokens"],
                     "outputTokens": usage_total["outputTokens"],
                     "totalTokens": usage_total["totalTokens"],
                     "reported": True, "synthetic": False}
            send("edit.plan.repaired", {
                "stage": "edit", "label": "局部编辑计划已自动修正", "attempt": 2,
                "editId": edit_id,
                "durationMs": int((time.monotonic() - repair_started) * 1000)})

        clarification = canonical.get("clarification")
        if isinstance(clarification, Mapping) and clarification.get("needed"):
            question = str(clarification.get("question") or "请说明要修改哪个声音对象。")
            send("edit.clarification", {
                "stage": "edit", "label": "需要澄清修改目标", "editId": edit_id,
                "question": question,
                "candidates": clarification.get("candidates") or [],
                "summary": (canonical.get("intent") or {}).get("summary"),
                "graphRevision": revision.get("graphRevision"),
                "written": False})
            raise sdk_programming.ProgrammingError(
                "EDIT_CLARIFICATION", question,
                diagnostics=[{
                    "severity": "info", "code": "EDIT_CLARIFICATION",
                    "path": "$.clarification", "message": question,
                    "suggestion": "请说明要修改的声层或节点；本次没有写入工程。",
                    "repairable": False}])

        plan = editplan.bind_edit_identity(
            canonical,
            identity={
                "editId": edit_id, "createdAt": created_at, "status": "validated",
                "sessionId": session_id, "graphId": base_revision.get("graphId"),
                "fileName": (Path(session.path).name
                             if isinstance(getattr(session, "path", None), str)
                             and session.path else None),
                "conversationId": conversation_id, "requestId": request_id,
                "taskId": ctx.get("task_id"), "runId": None,
                "baseGraphRevision": base_revision.get("graphRevision"),
                "baseDefinitionRevision": base_revision.get("definitionRevision"),
                "draftId": None, "appliedRevision": None, "appliedAt": None,
            },
            model={"model": generated.get("model"),
                   "provider": generated.get("provider"),
                   "route": "edit-plan",
                   "latencyMs": int((time.monotonic() - model_started) * 1000),
                   "usage": usage, "synthetic": usage.get("synthetic"),
                   "params": generated.get("params")},
            applied_plan_id=(applied_plan or {}).get("planId"))
        plan["intent"]["requestText"] = sound_planning.edit_request_text(instruction)
        # Non-blocking honesty notes: a static parameter that is currently driven
        # by an envelope may not change the audible result.
        target_envelopes = {(str(item.get("nodeId")), str(item.get("parameterId")))
                            for item in (plan.get("targets") or {}).get("envelopes") or []}
        notes = []
        for item in (plan.get("targets") or {}).get("parameters") or []:
            node_id = str(item.get("nodeId"))
            parameter_id = str(item.get("parameterId"))
            node = next((candidate for candidate in graph.get("nodes") or []
                         if isinstance(candidate, Mapping)
                         and candidate.get("id") == node_id), None)
            if node is None:
                continue
            if (node.get("envelopes") or {}).get(parameter_id) is None:
                continue
            if (node_id, parameter_id) in target_envelopes:
                continue
            notes.append({
                "code": "EDIT_PARAMETER_UNDER_ENVELOPE",
                "nodeId": node_id, "parameterId": parameter_id,
                "message": (f"参数 {node_id}.{parameter_id} 当前由包络自动化控制；"
                            f"只改静态值可能不会改变听感，如需改变请同时调整包络。"),
            })

        send("edit.targets.located", {
            "stage": "edit", "label": "已定位修改目标", "editId": edit_id,
            "targets": editplan.targets_summary(plan),
            "intent": {"summary": plan["intent"].get("summary"),
                       "editType": plan["intent"].get("editType")},
            "preserve": plan.get("preserve"),
            "sharedImpact": plan.get("sharedImpact")})
        preview = editplan.preview_impact(graph, plan, applied_plan=applied_plan)
        send("edit.dependencies.checked", {
            "stage": "edit", "label": "已核对锁定与共享依赖",
            "editId": edit_id, "blocked": bool(preview.get("blocked")),
            "blockers": preview.get("blockers") or [],
            "affectedPlanLayers": preview.get("affectedPlanLayers") or [],
            "affectedGraphLayers": preview.get("affectedGraphLayers") or [],
            "otherAffectedPlanLayers": preview.get("otherAffectedPlanLayers") or [],
            "sharedCandidates": preview.get("sharedCandidates") or [],
            "additiveSharedNodes": preview.get("additiveSharedNodes") or []})
        blockers = preview.get("blockers") or []
        if blockers:
            first = blockers[0]
            diagnostics = [{
                "severity": "error", "code": str(item.get("code")),
                "path": "$.targets", "message": str(item.get("message")),
                "suggestion": ("改用只属于目标声层的节点，或新增独立节点/总线；"
                               "不要改动用户要求保留的共享路径。"
                               if item.get("code") == "EDIT_SHARED_IMPACT_ON_PRESERVED"
                               else "把被修改的共享节点写入 sharedImpact 并说明影响，"
                                    "或改用只属于目标声层的节点。"),
                "target": str(item.get("target") or ""), "repairable": True,
            } for item in blockers]
            raise sdk_programming.ProgrammingError(
                str(first.get("code") or "EDIT_SCOPE_BLOCKED"),
                str(first.get("message") or "本次修改会影响要求保留的声层。"),
                diagnostics=diagnostics)

        send("edit.plan.created", {
            "stage": "edit", "label": "局部编辑计划已通过校验", "editId": edit_id,
            "editPlan": plan, "summary": plan["intent"].get("summary"),
            "editType": plan["intent"].get("editType"),
            "targets": editplan.targets_summary(plan),
            "preserve": plan.get("preserve"),
            "sharedImpact": plan.get("sharedImpact"),
            "notes": notes,
            "durationMs": int((time.monotonic() - started) * 1000)})
        elapsed = int((time.monotonic() - started) * 1000)
        return {
            "editId": edit_id, "editPlan": plan, "appliedPlan": applied_plan,
            "appliedPlanMapping": mapping, "planStale": stale_plan,
            "notes": notes,
            "source": "model", "calls": 1, "usage": usage_total,
            "params": generated.get("params"),
            "requestId": request_id, "createdAt": created_at,
            "latencyMs": elapsed, "validationMs": 0,
            "preview": preview,
        }

    def _run_draft_pipeline(entry: dict, body: dict, *, task_id: str,
                            emit: Any, cancel_event: Any) -> dict:
        """Model -> validation -> isolated execution, with bounded auto-repair.

        Every stage reported to Studio is emitted only after it really happened;
        timings come from the host clock. The project is never modified here.
        """
        session = entry["session"]
        session_id = session.session_id
        # M3-05a (I-027): the generation this task belongs to. A history clear
        # during the task invalidates its records: they must not be stored.
        history_key = project_key_for(entry)
        task_generation = current_generation(history_key)
        instruction = body["instruction"].strip()
        profile_id = body.get("profileId")
        mode = body.get("mode")
        if mode not in ("create", "edit"):
            mode = "create"
        is_edit = mode == "edit"
        started = time.monotonic()
        started_iso = _iso_now()
        emit("draft.started", {
            "stage": "started", "label": "准备工程上下文", "attempt": 1,
            "taskId": task_id, "startedAt": started_iso, "mode": mode})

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
        # M3-05: an edit on an existing project is planned as a *local*
        # SoundEditPlan instead; the applied SoundPlan is only a targeting hint.
        planning_started = time.monotonic()
        edit_stage: Optional[dict] = None
        plan: Optional[dict] = None
        edit_plan: Optional[dict] = None
        applied_plan: Optional[dict] = None
        pre_edit_mapping: Optional[dict] = None
        plan_source = "edit"
        planning_calls = 0
        planning_usage = {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}
        plan_validation_ms = 0
        plan_request_id = None
        plan_created_at = _iso_now()
        from anae_agent import omni
        config = agent.settings.resolve(profile_id).config
        listening = omni.supports(config)
        if listening:
            profile_id = config.id
        audio_clips = [] if listening and is_edit and omni.permitted(document) else None
        if is_edit:
            edit_stage = _edit_stage({
                "audio_clips": audio_clips,
                "review_document": document,
                "instruction": instruction, "catalog": catalog, "graph": graph,
                "revision": revision, "base_revision": base_revision,
                "session": session, "session_id": session_id,
                "conversation_id": body.get("conversationId"),
                "task_id": task_id, "profile_id": profile_id,
                "provider_ref": body.get("_providerRef"),
            }, emit=emit, cancel_event=cancel_event)
            edit_plan = edit_stage["editPlan"]
            applied_plan = edit_stage["appliedPlan"]
            pre_edit_mapping = edit_stage["appliedPlanMapping"]
            plan = applied_plan
            planning_calls = edit_stage["calls"]
            planning_usage = edit_stage["usage"]
            plan_request_id = edit_stage["requestId"]
            plan_created_at = edit_stage["createdAt"]
            plan_validation_ms = edit_stage["validationMs"]
        else:
            plan_stage = _plan_stage({
                "instruction": instruction, "catalog": catalog, "graph": graph,
                "revision": revision, "base_revision": base_revision,
                "session": session, "session_id": session_id,
                "conversation_id": body.get("conversationId"),
                "task_id": task_id, "profile_id": profile_id,
                "provider_ref": body.get("_providerRef"),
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
        usage_totals = {key: int(planning_usage.get(key) or 0)
                        for key in ("inputTokens", "outputTokens", "totalTokens")}
        # M3-04: real catalog-default fills per attempt, reported not hidden.
        defaults_applied: list = []
        last_outcome = None
        summary = ""
        operations: list = []
        generated: dict = {}
        edit_id = (edit_plan or {}).get("editId")
        plan_id_ref = (plan or {}).get("planId") or edit_id
        allowed_ops = (sdk_programming.EDIT_OPERATIONS if is_edit
                       else sdk_programming.ALLOWED_OPERATIONS)
        edit_scope: Optional[dict] = None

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
            if not is_edit and attempt == 1 and plan_stage.get("normalized"):
                # The host has resolved the model's fan-in. Project the validated
                # plan directly, keeping operation checks and isolation below.
                emit("validation.started", {"stage": "validation", "attempt": attempt,
                                            "label": "按已校验的混音与触发路径生成操作"})
                generated = dict(plan.get("model") or {})
                generated["content"] = json.dumps({
                    "summary": "按声音设计计划整理混音与触发路径，生成工程草稿。",
                    "operations": soundplan.plan_operations(plan, catalog)})
                usage = {}
                model_duration = 0
            else:
                # The generation prompt carries the *validated* plan: the design is
                # an input of the build, not a description written after it.
                if is_edit:
                    messages = sound_planning.build_edit_generation_prompt(
                        instruction, catalog, graph, edit_plan,
                        diagnostics=previous_diagnostics,
                        previous_operations=previous_operations,
                        applied_plan=applied_plan)
                else:
                    messages = sound_planning.build_generation_prompt(
                        instruction, catalog, graph, plan,
                        diagnostics=previous_diagnostics,
                        previous_operations=previous_operations)
                emit("model.requested", {
                    "stage": "model", "phase": "generate",
                    "label": ("请求模型按编辑计划生成局部图操作" if is_edit
                              else "请求模型按计划生成受限图操作"),
                    "attempt": attempt, "repair": attempt > 1,
                    "planId": plan_id_ref, "editId": edit_id,
                    "durationMs": int((time.monotonic() - prompt_started) * 1000)})
                model_started = time.monotonic()
                generated = agent.generate_once(
                    messages, profile_id=profile_id, stage="generate",
                    cancel_event=cancel_event,
                    provider_ref=body.get("_providerRef"))
                model_calls += 1
                usage = generated.get("usage") or {}
                for key in usage_totals:
                    value = usage.get(key, usage.get(key.replace("Tokens", "_tokens")))
                    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                        usage_totals[key] += value
                model_duration = int((time.monotonic() - model_started) * 1000)
                emit("model.completed", {
                    "stage": "model", "phase": "generate", "label": "模型已返回",
                    "attempt": attempt, "planId": plan_id_ref, "editId": edit_id,
                    "model": generated.get("model"), "provider": generated.get("provider"),
                    "finishReason": generated.get("finishReason"),
                    "reasoningChars": generated.get("reasoningChars"),
                    "latencyMs": generated.get("latencyMs"), "usage": usage,
                    "durationMs": model_duration})
            if cancel_event is not None and cancel_event.is_set():
                raise sdk_programming.ProgrammingError("CANCELLED", "草稿生成已取消。")

            emit("validation.started", {
                "stage": "validation", "label": "校验操作、参数与端口",
                "attempt": attempt})
            validation_started = time.monotonic()
            try:
                summary, operations = sdk_programming.parse_envelope(
                    generated["content"], allowed=allowed_ops)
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
                                                              operations,
                                                              allowed=allowed_ops,
                                                              enforce_locks=is_edit)
            conformance: list = []
            planned_present, planned_total = 0, 0
            if not is_edit:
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
                        "stage": "repair",
                        "label": ("根据范围/保留诊断修正并重新生成" if is_edit
                                  else "根据诊断修正并重新生成"),
                        "attempt": attempt, "nextAttempt": attempt + 1,
                        "budget": repair_budget,
                        "reason": "edit_scope" if is_edit else "validation",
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
                cancel_event=cancel_event, allowed=allowed_ops)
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
                if is_edit:
                    # -- M3-05: the candidate must be auditionable ---------------
                    # The isolated build proves the graph is valid; the native
                    # engine can still refuse it (e.g. a resonator with no audio
                    # source). Probe a throw-away render and repair if needed.
                    render_started = time.monotonic()
                    render_failure = _candidate_render_probe(outcome.document)
                    if render_failure is not None:
                        render_diagnostics = [{
                            "severity": "error", "code": "EDIT_CANDIDATE_UNRENDERABLE",
                            "path": "$", "target": "candidate",
                            "message": f"候选工程无法渲染出声音：{render_failure['message']}",
                            "suggestion": "新增或修改的结构必须能由原生引擎渲染：给共振器/滤波器等"
                                          "节点接入音频输入，或改用自带声源的模块（如 anae.sine）；"
                                          "也可以删除承载该结构的节点。",
                            "repairable": True,
                            "operationIndex": None, "operationType": None,
                            "nodeId": None, "parameterId": None, "value": None,
                            "allowedRange": None, "unit": "",
                        }]
                        attempts[-1]["render"] = render_failure
                        emit("edit.render.checked", {
                            "stage": "diff", "label": "核对候选工程可试听",
                            "editId": edit_id, "attempt": attempt, "passed": False,
                            "error": render_failure,
                            "durationMs": int((time.monotonic() - render_started) * 1000)})
                        if (attempt <= repair_budget
                                and not (cancel_event is not None
                                         and cancel_event.is_set())):
                            previous_diagnostics = render_diagnostics
                            previous_operations = list(operations)
                            emit("repair.started", {
                                "stage": "repair",
                                "label": "候选工程无法试听，按诊断修正",
                                "attempt": attempt, "nextAttempt": attempt + 1,
                                "budget": repair_budget, "reason": "edit_render",
                                "diagnosticCount": len(render_diagnostics)})
                            continue
                        raise sdk_programming.ProgrammingError(
                            "EDIT_CANDIDATE_UNRENDERABLE",
                            "候选工程无法渲染出声音，自动修正预算已用完，没有生成草稿。",
                            diagnostics=render_diagnostics)
                    emit("edit.render.checked", {
                        "stage": "diff", "label": "核对候选工程可试听",
                        "editId": edit_id, "attempt": attempt, "passed": True,
                        "durationMs": int((time.monotonic() - render_started) * 1000)})
                    # -- M3-05: verify the REAL local difference ----------------
                    # The candidate is compared with the live graph (semantic
                    # diff, not serialisation): every change must be authorised
                    # by the edit plan, preserved layers/nodes/parameters must
                    # be untouched, and shared impact must be declared. A
                    # violation goes back into the same repair budget; if it
                    # persists, no draft is produced at all.
                    scope = editplan.check_edit_scope(
                        graph, outcome.graph, edit_plan,
                        applied_plan=applied_plan)
                    edit_scope = scope
                    attempts[-1]["scope"] = {
                        "passed": scope["passed"],
                        "violations": [item["code"] for item in scope["violations"]],
                        "summary": {key: scope["summary"].get(key) for key in
                                    ("addedNodes", "removedNodes", "changedNodes",
                                     "changedParameters", "changedEnvelopes",
                                     "addedConnections", "removedConnections",
                                     "outputChanged")},
                    }
                    emit("edit.diff.computed", {
                        "stage": "diff", "label": "对比候选工程与当前工程的真实差异",
                        "editId": edit_id, "attempt": attempt,
                        "summary": {key: scope["summary"].get(key) for key in
                                    ("addedNodes", "removedNodes", "changedNodes",
                                     "changedParameters", "changedEnvelopes",
                                     "addedConnections", "removedConnections",
                                     "addedLayers", "outputChanged",
                                     "changedTimelineEvents")},
                        "addedNodes": [
                            {"nodeId": item["nodeId"], "moduleId": item["moduleId"],
                             "layerId": item["layerId"]}
                            for item in scope["diff"]["nodes"]["added"]],
                        "removedNodes": [
                            {"nodeId": item["nodeId"], "moduleId": item["moduleId"]}
                            for item in scope["diff"]["nodes"]["removed"]],
                        "changedParameters": [
                            {"nodeId": node["nodeId"],
                             "parameterId": change["parameterId"],
                             "before": change["before"], "after": change["after"]}
                            for node in scope["diff"]["nodes"]["changed"]
                            for change in node["changes"]
                            if change["field"] == "parameters"],
                        "changedEnvelopes": [
                            {"nodeId": node["nodeId"],
                             "parameterId": change["parameterId"],
                             "before": change["before"], "after": change["after"]}
                            for node in scope["diff"]["nodes"]["changed"]
                            for change in node["changes"]
                            if change["field"] == "envelopes"],
                        "addedConnections": scope["diff"]["connections"]["added"],
                        "removedConnections": scope["diff"]["connections"]["removed"],
                        "outputChanged": scope["diff"]["output"]["changed"],
                        "durationMs": 0})
                    emit("edit.constraints.checked", {
                        "stage": "constraints",
                        "label": "核对允许范围与保留约束",
                        "editId": edit_id, "attempt": attempt,
                        "passed": scope["passed"],
                        "violations": scope["violations"],
                        "preserve": scope["preserve"],
                        "sharedImpact": scope["sharedImpact"],
                        "summary": scope["summary"]})
                    if not scope["passed"]:
                        repair_diagnostics = editplan.scope_diagnostics(scope)
                        if (attempt <= repair_budget
                                and not (cancel_event is not None
                                         and cancel_event.is_set())):
                            previous_diagnostics = repair_diagnostics
                            previous_operations = list(operations)
                            emit("repair.started", {
                                "stage": "repair",
                                "label": "候选超出局部编辑范围，按诊断修正",
                                "attempt": attempt, "nextAttempt": attempt + 1,
                                "budget": repair_budget,
                                "reason": "edit_scope",
                                "diagnosticCount": len(repair_diagnostics)})
                            continue
                        raise sdk_programming.ProgrammingError(
                            "EDIT_SCOPE_VIOLATION",
                            "候选工程超出了本轮局部编辑的授权范围或破坏了保留约束，"
                            "自动修正预算已用完，没有生成草稿。",
                            diagnostics=repair_diagnostics)
                    if attempt > 1:
                        emit("repair.completed", {
                            "stage": "repair", "label": "修正成功",
                            "attempt": attempt, "outcome": "repaired",
                            "durationMs": 0})
                    break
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
                if attempt > 1 and not attempt_differences:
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

        bundle = None
        targets = {} if is_edit else plan_stage["targets"]
        players = {op["node"]["id"] for op in operations if op["type"] == "node.add"
                   and op["node"]["moduleId"] == "anae.sample-player"}
        if players != set(targets):
            raise sdk_programming.ProgrammingError("DRAFT_FAILED", "新增播放器缺少对应的选材目标。")
        if targets:
            emit("validation.started", {"stage": "validation", "attempt": attempt,
                                        "label": "按听觉特征检索并绑定本地录音"})
            bundle = recordings.resolve(plan_stage["library"], targets)
            candidate = sdk.create_session(document)
            if not candidate.get("ok"):
                raise sdk_programming.ProgrammingError("DRAFT_FAILED", "无法创建采样草稿。")
            temp = candidate["value"]
            try:
                applied = recordings.commit(temp, operations, bundle)
                if not applied.get("ok") or temp.read_graph() != last_outcome.graph:
                    raise sdk_programming.ProgrammingError("DRAFT_FAILED", "采样绑定未通过工程复核。")
                last_outcome.document = temp.read_document()
            finally:
                sdk.close_session(temp.session_id)
        compare_calls = 0
        comparison_note = ""
        provider_ref = body.get("_providerRef") or {}
        can_compare = provider_ref.get("remaining", 2) >= 2
        if listening and not is_edit and not can_compare and omni.permitted(last_outcome.document):
            comparison_note = "剩余请求预算不足以完成修订和复听，保留初稿。"
        if listening and not is_edit and can_compare and omni.permitted(last_outcome.document):
            clips = []
            initial_audio = acoustic_review.review(sdk, last_outcome.document, plan, cancel_event,
                                                   branches=True, preview=clips)
            ids = {op["node"]["id"] for op in operations if op["type"] == "node.add"}
            if clips and ids and not cancel_event.is_set():
                def listen_call(label, callback):
                    nonlocal compare_calls
                    compare_calls += 1
                    emit("model.requested", {"stage": "model", "phase": "audio-review",
                                             "label": label})
                    reply = callback()
                    for key, source in zip(("inputTokens", "outputTokens", "totalTokens"),
                                           ("input_tokens", "output_tokens", "total_tokens")):
                        usage_totals[key] += int((reply.get("usage") or {}).get(source) or 0)
                    emit("model.completed", {"stage": "model", "phase": "audio-review",
                                             "label": "模型已返回听评", "usage": reply.get("usage")})
                    if not reply.get("audioAttached") or reply.get("finishReason") == "length":
                        raise ValueError("Incomplete review")
                    return reply

                try:
                    from anae_agent.phase_review import feedback_context
                    context = feedback_context(last_outcome.graph, ids, catalog, plan, initial_audio)
                    feedback = listen_call("正在听取初稿并检查声音设计", lambda: omni.propose(
                        agent, profile_id, instruction, clips[0], last_outcome.graph, ids,
                        cancel_event, body.get("_providerRef"), context=context))
                    revised = omni.revision(feedback, ids, list(operations))
                    comparison_note = "保留初稿。"
                    if revised is None:
                        import json as review_json
                        comparison_note += str(review_json.loads(feedback["content"]).get("summary", ""))[:240]
                    elif not cancel_event.is_set():
                        if sdk_programming.validate_operations(None, catalog, graph, revised,
                                                               allowed=allowed_ops, enforce_locks=True):
                            raise ValueError("Invalid revision")
                        second = execution.run_build(
                            base_document=document, base_revision=revision, operations=revised,
                            task_id=task_id + "-feedback", cancel_event=cancel_event, allowed=allowed_ops)
                        if not second.ok or not omni.permitted(second.document):
                            raise ValueError("Rejected revision")
                        after = []
                        measured = acoustic_review.review(sdk, second.document, plan, cancel_event,
                                                          preview=after)
                        if (not measured or not measured["peak"] or measured["full_scale"]
                                or acoustic_review.loses_stage(initial_audio, measured)):
                            raise ValueError("Unsafe or missing preview")
                        verdict = listen_call("正在比较初稿与修订版", lambda: omni.judge(
                            agent, profile_id, instruction, clips[0], after[0], cancel_event,
                            body.get("_providerRef"), match_level=True))
                        opinion = verdict["content"].strip()[:350]
                        if not verdict.get("coveredChanges") or acoustic_review.duration(plan) > 10:
                            comparison_note += "复听未覆盖完整时长或全部改动，请试听完整草稿。"
                        elif opinion.startswith("推荐新版"):
                            last_outcome, operations = second, revised
                            comparison_note = "采用修订版。" + opinion
                        else:
                            comparison_note += opinion
                except Exception as exc:
                    code = getattr(exc, "code", None)
                    if code in ("READ_TIMEOUT", "CONNECT_TIMEOUT"):
                        comparison_note = "听评请求超时，保留已校验的初稿。"
                    else:
                        comparison_note = "听评或修订未通过，保留已校验的初稿。"
                if cancel_event.is_set():
                    raise sdk_programming.ProgrammingError("CANCELLED", "听音已取消。")

        draft_id = "draft-" + uuid.uuid4().hex[:16]
        mapping: Optional[dict] = None
        mapping_started = time.monotonic()
        if is_edit:
            # -- M3-05: the original plan is immutable; re-evaluate ITS mapping
            # against the edit candidate so the "current mapping" always
            # describes the new graph (an intentionally changed parameter shows
            # up as a difference, instead of pretending the old plan still fits).
            incomplete: list = []
            plan_differences: list = []
            if applied_plan is not None:
                mapping = soundplan.map_plan_to_graph(
                    applied_plan, last_outcome.graph, catalog=catalog,
                    checked_at=_iso_now(), draft_id=draft_id)
                emit("plan.mapping", {
                    "stage": "mapping", "label": "按编辑后的候选工程重新核对原计划",
                    "planId": applied_plan["planId"], "editId": edit_id,
                    "evaluatedFor": "edit-candidate",
                    "checkedAt": mapping["checkedAt"],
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
                        "stage": "mapping",
                        "label": "原计划在编辑后的工程上有意产生了差异",
                        "planId": applied_plan["planId"], "editId": edit_id,
                        "summary": mapping["summary"],
                        "shared": mapping["shared"],
                        "incomplete": [{"layerId": layer["layerId"],
                                        "status": layer["status"],
                                        "reason": layer["reason"]}
                                       for layer in incomplete]})
                plan_differences = soundplan.mapping_differences(mapping)
        else:
            # -- M3-04: verify the plan against the *real* candidate graph -------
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
        candidate_clips = [] if is_edit and audio_clips and omni.permitted(last_outcome.document) else None
        review = acoustic_review.review(sdk, last_outcome.document, plan, cancel_event,
                                        branches=bool(bundle), preview=candidate_clips)
        if is_edit and audio_clips:
            comparison_note = "复听未完成，可手动试听两个版本。"
            if candidate_clips and provider_ref.get("remaining", 1) > 0 and not (cancel_event and cancel_event.is_set()):
                emit("model.requested", {"stage": "model", "phase": "audio-review",
                                         "label": "Qwen 正在复听原版与新版"})
                compare_calls = 1
                try:
                    verdict = omni.judge(agent, profile_id, instruction, audio_clips[0],
                                         candidate_clips[0], cancel_event, body.get("_providerRef"))
                    for key, source in zip(("inputTokens", "outputTokens", "totalTokens"),
                                           ("input_tokens", "output_tokens", "total_tokens")):
                        usage_totals[key] += int((verdict.get("usage") or {}).get(source) or 0)
                    if verdict.get("audioAttached") and verdict.get("finishReason") != "length":
                        comparison_note = verdict["content"].strip()[:350]
                    emit("model.completed", {"stage": "model", "phase": "audio-review",
                                             "label": "模型已返回复听结果", "usage": verdict.get("usage")})
                except Exception:
                    # A failed optional review must not discard a validated draft.
                    comparison_note = "模型复听失败，已保留草稿，请手动比较。"

        if cancel_event is not None and cancel_event.is_set():
            raise sdk_programming.ProgrammingError("CANCELLED", "已取消草稿复测。")
        if bundle:
            if not review or not review["energy"]:
                raise sdk_programming.ProgrammingError("DRAFT_FAILED", "采样草稿未能渲染出有效声音，请检查声层和触发时间。")
            summary = (f"已从本地音库选取 {len(targets)} 段录音，确认后随工程保存。"
                       "本次仅做本地测量，未向模型发送音频。")
        evidence = acoustic_review.describe(review)
        if bundle and review["differences"]:
            evidence += "。混音支路静音差分（相对全混音 RMS，dB）" + str(review["differences"])
        if comparison_note:
            evidence += "\n\n听音反馈 · " + comparison_note
        if evidence:
            summary = summary[:sdk_programming.MAX_SUMMARY_CHARS - len(evidence) - 2] + "\n\n" + evidence
        finished_iso = _iso_now()
        execution_summary = last_outcome.to_dict()
        repair_summary = {
            "budget": repair_budget,
            "used": max(0, len(attempts) - 1),
            # Honest stop reason: the build finished, but the design may
            # still be only partly implemented.
            "stopReason": ("completed" if (is_edit or not plan_differences)
                           else "mapping_incomplete"),
            "differences": plan_differences,
        }
        planning_params = None
        if isinstance(plan, Mapping):
            planning_params = ((plan.get("model") or {}).get("params")
                               if isinstance(plan.get("model"), Mapping) else None)
        if planning_params is None and edit_stage is not None:
            planning_params = (edit_stage.get("params")
                               or (edit_stage.get("editPlan") or {}).get("params"))
        if is_edit:
            repair_summary["mode"] = "edit"
            repair_summary["scope"] = {
                "passed": bool((edit_scope or {}).get("passed")),
                "violations": [item.get("code") for item in
                               (edit_scope or {}).get("violations") or []],
                "preserveFailed": sum(
                    1 for item in (edit_scope or {}).get("preserve") or []
                    if not item.get("ok")),
            }
            if edit_stage is not None:
                planning_summary = {
                    "calls": planning_calls, "source": "edit-plan",
                    "editId": edit_id,
                    "planId": (applied_plan or {}).get("planId"),
                    "latencyMs": int((time.monotonic() - planning_started) * 1000),
                    "validationMs": plan_validation_ms,
                    "usage": planning_usage,
                    "budget": 1,
                    "params": planning_params,
                }
            else:  # pragma: no cover - edit_stage is always set in edit mode
                planning_summary = {"params": planning_params}
        else:
            planning_summary = {
                "calls": planning_calls, "source": plan_source,
                "planId": plan["planId"],
                "latencyMs": int((time.monotonic() - planning_started) * 1000),
                "validationMs": plan_validation_ms,
                "usage": planning_usage,
                "budget": 1,
                "params": planning_params,
            }
        total_calls = (draft_call_limit - provider_ref["remaining"] if "remaining" in provider_ref
                       else model_calls + planning_calls + compare_calls)
        execution_summary.update({
            "baseGraphRevision": base_revision["graphRevision"],
            "baseDefinitionRevision": base_revision["definitionRevision"],
            "graphId": base_revision["graphId"],
            "attempts": attempts,
            "repair": repair_summary,
            "modelCalls": total_calls,
            "planning": planning_summary,
            "generation": {"calls": model_calls, "budget": 2,
                           "repairCalls": max(0, len(attempts) - 1),
                           # M3-05a: parameters the provider really received
                           # for the last generation attempt.
                           "params": generated.get("params")},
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
            "mode": mode,
            # M3-05a: internal history generation; never returned by the API but
            # used by clear/merge so a cleared draft cannot re-add history.
            "historyKey": project_key_for(entry),
            "historyGeneration": task_generation,
        }
        if is_edit:
            display = _edit_display(edit_plan, applied_plan, graph, catalog,
                                    edit_scope)
            scope_payload = {key: (edit_scope or {}).get(key) for key in
                             ("passed", "violations", "preserve", "sharedImpact",
                              "summary", "affectedLayerIds", "affectedGraphLayers")}
            scope_payload["display"] = display
            record.update({
                "editId": edit_id,
                "editPlan": edit_plan,
                "editDiff": (edit_scope or {}).get("diff"),
                "editScope": scope_payload,
                "editDisplay": display,
                "planId": (applied_plan or {}).get("planId"),
                "editNotes": (edit_stage or {}).get("notes") or [],
            })
            if edit_plan is not None:
                edit_plan["scopeCheck"] = {
                    "passed": scope_payload["passed"],
                    "violations": scope_payload["violations"],
                    "preserve": scope_payload["preserve"],
                    "summary": scope_payload["summary"],
                }
                edit_plan["planMapping"] = mapping
                edit_plan["draftId"] = draft_id
        with drafts_lock:
            project_drafts[draft_id] = dict(record, _samples=bundle) if bundle else record
        trim_drafts()
        edit_record = None
        if is_edit:
            edit_record = {
                "editId": edit_id, "sessionId": session_id,
                "conversationId": body.get("conversationId"),
                "draftId": draft_id, "status": "validated",
                "createdAt": edit_stage["createdAt"],
                "updatedAt": _iso_now(),
                "baseGraphRevision": base_revision["graphRevision"],
                "appliedRevision": None, "appliedAt": None,
                "instruction": instruction,
                "summary": summary,
                "editType": (edit_plan or {}).get("intent", {}).get("editType"),
                "planId": (applied_plan or {}).get("planId"),
                "editPlan": edit_plan,
                "scopeCheck": (edit_scope or {}),
                "model": {"model": edit_stage["editPlan"].get("model", {}).get("model"),
                          "provider": edit_stage["editPlan"].get("model", {}).get("provider"),
                          "route": "edit-plan",
                          "latencyMs": edit_stage["editPlan"].get("model", {}).get("latencyMs"),
                          "usage": edit_stage["editPlan"].get("model", {}).get("usage"),
                          "synthetic": edit_stage["editPlan"].get("model", {}).get("synthetic")},
                "provider": edit_stage["editPlan"].get("model", {}).get("provider"),
                "usage": planning_usage,
                "latencyMs": edit_stage["editPlan"].get("model", {}).get("latencyMs"),
            }
            remember_edit(edit_record, expected_generation=task_generation)
        else:
            remember_plan({"plan": plan, "sessionId": session_id,
                           "conversationId": body.get("conversationId"),
                           "createdAt": plan_created_at,
                           "updatedAt": _iso_now()},
                          expected_generation=task_generation)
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
            "modelCalls": total_calls,
            "attempts": attempts,
            "execution": execution_summary,
            "plan": plan,
            "mapping": mapping,
            "mode": mode,
            "editId": edit_id,
            "editPlan": edit_plan,
            "editNotes": (edit_stage or {}).get("notes") or [],
            "editScope": ({key: (edit_scope or {}).get(key) for key in
                           ("passed", "violations", "preserve", "sharedImpact",
                            "summary", "affectedLayerIds", "affectedGraphLayers")}
                          if is_edit else None),
            "editDisplay": record.get("editDisplay"),
            "editDiff": (edit_scope or {}).get("diff") if is_edit else None,
            "planning": execution_summary["planning"],
            "durationMs": int((time.monotonic() - started) * 1000),
            "buildDurationMs": int((time.monotonic() - build_started) * 1000),
        }

    def run_draft_task(task: dict, entry: dict, body: dict) -> None:
        task["startedAtEpoch"] = time.time()

        def emit(event_type: str, payload: dict) -> None:
            if (event_type in ("model.requested", "plan.repair.started", "edit.plan.repair.started")
                    and task["providerRef"]["remaining"] <= 0):
                raise sdk_programming.ProgrammingError("INVALID_REQUEST", "本次草稿已用完模型请求预算。")
            draft_task_event(task, event_type, payload)

        body = {**body, "_providerRef": task["providerRef"]}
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
                "mode": result.get("mode", "create"),
                "editId": result.get("editId"),
                "editPlan": result.get("editPlan"),
                "editScope": result.get("editScope"),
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
            generated = agent.generate_once(messages, stage="router")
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
                        "reason": f"router fallback: {error.message}",
                        "mode": None}
        instruction = decision["instruction"] or text.strip()
        mode = decision.get("mode")
        if decision["action"] == "draft":
            # The frozen M3-04 frontend forwards only the instruction; remember
            # the classification so the draft task can pick create vs edit.
            remember_pending_route(session_id, instruction, mode)
        context = ""
        if decision["action"] != "draft":
            try:
                context = sdk_programming.context_for_action(session, decision["action"])
            except Exception:  # noqa: BLE001 - context is best effort
                context = ""
        return value_response({
            "action": decision["action"],
            "mode": mode,
            "instruction": instruction,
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
        entry = entry_for_session(getattr(session, "session_id", None))
        cleared = cleared_ids(project_key_for(entry))
        result = []
        for record in (snapshot.get("bundle") or {}).get("plans") or []:
            if not isinstance(record, Mapping) or not isinstance(record.get("plan"), Mapping):
                continue
            if str(record.get("planId") or "") in cleared["plans"]:
                continue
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

    # -- M3-05: iterative edit records ---------------------------------

    @app.get("/api/anae/v1/projects/{session_id}/agent/edits")
    def list_agent_edits(session_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        edits = edit_records_for_session(entry["session"], session_id)
        return value_response({
            "edits": edits,
            "historyGeneration": current_generation(project_key_for(entry)),
        })

    @app.get("/api/anae/v1/projects/{session_id}/agent/edits/{edit_id}")
    def get_agent_edit(session_id: str, edit_id: str) -> JSONResponse:
        entry = session_for(session_id)
        if entry is None:
            return _not_found(f"session {session_id} is not open.")
        record = None
        for candidate in edit_records_for_session(entry["session"], session_id):
            if candidate.get("editId") == edit_id:
                record = candidate
                break
        if record is None:
            return _not_found(f"edit {edit_id} is not available in this project.")
        return value_response({"edit": record})

    # Plan + repair, build + repair, optional feedback + comparison.
    try:
        draft_call_limit = max(0, min(6, int(os.environ.get("ANAE_DRAFT_MODEL_CALL_LIMIT", "6"))))
    except ValueError:
        draft_call_limit = 0  # Invalid configuration must not expand the allowance.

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
        mode = body.get("mode")
        if mode not in ("create", "edit"):
            mode = resolve_route_mode(session_id, instruction)
        if mode not in ("create", "edit"):
            mode = "create"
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
            "cancel": threading.Event(), "providerRef": {"remaining": draft_call_limit},
            "createdAt": time.time(),
        }
        with draft_tasks_lock:
            draft_tasks[task_id] = task
            while len(draft_tasks) > 30:
                draft_tasks.pop(next(iter(draft_tasks)))
        body_copy = {**body, "instruction": instruction,
                     "conversationId": conversation_id, "mode": mode}
        threading.Thread(target=run_draft_task, args=(task, entry, body_copy),
                         daemon=True, name=f"draft-{task_id}").start()
        return value_response({"taskId": task_id,
                               "conversationId": conversation_id,
                               "sessionId": session_id, "mode": mode})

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
        sync_generation = current_generation(project_key_for(entry))
        instruction = body.get("instruction")
        if not isinstance(instruction, str) or instruction.strip() == "":
            return _bad_request("agent draft needs a non-empty instruction.")
        sync_mode = body.get("mode")
        if sync_mode not in ("create", "edit"):
            sync_mode = resolve_route_mode(session_id, instruction)
        if sync_mode not in ("create", "edit"):
            sync_mode = "create"
        conversation_id = body.get("conversationId")
        if conversation_id is not None and not isinstance(conversation_id, str):
            return _bad_request("conversationId must be a string.")
        profile_id = body.get("profileId")
        if profile_id is not None and not isinstance(profile_id, str):
            return _bad_request("profileId must be a string.")
        expected = body.get("expectedGraphRevision")
        if sync_mode == "edit":
            # M3-05: local edits reuse the one task pipeline (edit planning,
            # restricted operations, isolated build, scope/preserve verdict,
            # edit record); the synchronous route just returns its result.
            try:
                result = _run_draft_pipeline(
                    entry,
                    {**body, "instruction": instruction.strip(),
                     "conversationId": conversation_id, "mode": "edit",
                     "_providerRef": {}},
                    task_id=None, emit=lambda *args, **kwargs: None,
                    cancel_event=None)
            except sdk_programming.ProgrammingError as error:
                return programming_failure(error)
            except Exception as error:  # noqa: BLE001 - provider errors carry the code
                failure = getattr(error, "to_dict", None)
                if callable(failure):
                    return result_response({"ok": False, "error": failure()})
                return result_response({"ok": False, "error": {
                    "code": "PROVIDER_ERROR", "message": str(error)}})
            record = result["draft"]
            created_at = record.get("createdAt")
            events = [
                {"type": "agent.started", "at": created_at,
                 "payload": {"sessionId": session_id,
                             "conversationId": record.get("conversationId"),
                             "mode": "edit", "editId": result.get("editId")}},
                {"type": "edit.plan.created", "at": created_at,
                 "payload": {"editPlan": result.get("editPlan"),
                             "editId": result.get("editId")}},
                {"type": "draft.created", "at": created_at,
                 "payload": {"draftId": record["draftId"],
                             "operationCount": len(record.get("operations") or []),
                             "baseGraphRevision": record.get("baseGraphRevision"),
                             "mode": "edit", "editId": result.get("editId"),
                             "editPlan": result.get("editPlan"),
                             "editScope": result.get("editScope")}},
            ]
            return value_response({
                "mode": "edit",
                "draft": record,
                "diff": result["diff"],
                "conversation": result["conversation"],
                "events": events,
                "plan": result["plan"],
                "mapping": result["mapping"],
                "planning": result["planning"],
                "editId": result.get("editId"),
                "editPlan": result.get("editPlan"),
                "editScope": result.get("editScope"),
                "editDiff": result.get("editDiff"),
                "operations": result["operations"],
                "summary": result["summary"],
            }, revision_headers(session.revision()))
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
            generated = agent.generate_once(messages, profile_id=profile_id,
                                             stage="generate")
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
                       "updatedAt": _iso_now()},
                      expected_generation=sync_generation)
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
                         "params": (sync_plan.get("model") or {}).get("params"),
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
            if record.get("mode") != "edit":
                update_plan_status((record.get("plan") or {}).get("planId"), "expired")
            update_edit_status(record.get("editId"), "expired")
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
                if record.get("mode") != "edit":
                    update_plan_status((record.get("plan") or {}).get("planId"), "expired")
                update_edit_status(record.get("editId"), "expired")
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
            is_edit_draft = record.get("mode") == "edit"
            recheck = sdk_programming.validate_operations(
                None, live_catalog, live_graph, record.get("operations") or [],
                allowed=(sdk_programming.EDIT_OPERATIONS if is_edit_draft
                         else sdk_programming.ALLOWED_OPERATIONS),
                enforce_locks=is_edit_draft)
            if recheck:
                return result_response({"ok": False, "error": {
                    "code": "DRAFT_VALIDATION_FAILED",
                    "message": "草稿在当前工程状态下不再有效，请重新生成。",
                    "diagnostics": recheck}})
            if record.get("_samples"):
                applied = recordings.commit(
                    session, record["operations"], record["_samples"],
                    edit_id=f"agent-draft-{draft_id}",
                    expected_graph_revision=current.get("graphRevision"),
                    expected_definition_revision=current.get("definitionRevision"))
            else:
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
        plan_record = None
        edit_record = None
        if record.get("mode") == "edit":
            # M3-05: the original SoundPlan record stays immutable (the edit
            # record carries this turn's intent + the re-evaluated mapping);
            # only the edit's own lifecycle advances.
            edit_record = update_edit_status(
                record.get("editId"), "applied",
                appliedRevision=revision.get("graphRevision"),
                appliedAt=record.get("appliedAt"))
            if edit_record is not None:
                edit_plan = edit_record.get("editPlan")
                if isinstance(edit_plan, dict):
                    edit_plan["status"] = "applied"
                    edit_plan["appliedRevision"] = revision.get("graphRevision")
                    edit_plan["appliedAt"] = record.get("appliedAt")
                    edit_plan["planMapping"] = record.get("mapping")
            # The original plan body stays immutable, but its mapping now
            # describes the current graph (what the applied edit produced).
            plan_reference = (record.get("plan") or {}).get("planId")
            if isinstance(plan_reference, str) and record.get("mapping") is not None:
                with plans_lock:
                    plan_memory = project_plans.get(plan_reference)
                    if plan_memory is not None and plan_memory.get("sessionId") == session_id:
                        plan_memory["plan"]["mapping"] = record.get("mapping")
                        plan_memory["mapping"] = record.get("mapping")
                        plan_memory["updatedAt"] = _iso_now()
        else:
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
            "mode": record.get("mode", "create"),
            "editId": record.get("editId"),
            "edit": None if edit_record is None else {
                "editId": edit_record.get("editId"),
                "status": edit_record.get("status"),
                "appliedRevision": edit_record.get("appliedRevision"),
                "appliedAt": edit_record.get("appliedAt"),
                "editType": edit_record.get("editType"),
                "editPlan": edit_record.get("editPlan"),
                "scopeCheck": edit_record.get("scopeCheck"),
            },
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
                or not (0 < duration <= 60):
            return _bad_request("durationSeconds must be in (0, 60].")
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) \
                or sample_rate <= 0:
            return _bad_request("sampleRate must be a positive integer.")
        if isinstance(channels, bool) or not isinstance(channels, int) \
                or channels not in (1, 2):
            return _bad_request("channels must be 1 or 2.")
        side = body.get("side", "candidate")
        if side not in ("candidate", "base"):
            return _bad_request("side must be 'candidate' or 'base'.")
        base_definition = record.get("baseDefinitionRevision")
        with session_lock(entry):
            current = session.revision()
            expired = current.get("graphRevision") != record.get("baseGraphRevision") \
                or (base_definition is not None
                    and current.get("definitionRevision") != base_definition)
            if expired:
                with drafts_lock:
                    record["status"] = "expired"
                if record.get("mode") != "edit":
                    update_plan_status((record.get("plan") or {}).get("planId"), "expired")
                update_edit_status(record.get("editId"), "expired")
                return result_response({"ok": False, "error": {
                    "code": "REVISION_CONFLICT",
                    "message": "工程在草稿生成后已更新，本次草稿已过期，不能试听。"}})
            document = session.read_document()
        created = sdk.create_session(document)
        if not created.get("ok"):
            return result_response(created)
        draft_session = created["value"]
        try:
            if side == "candidate":
                applied = (recordings.commit(draft_session, record["operations"], record["_samples"])
                           if record.get("_samples") else draft_session.apply_operations(record["operations"]))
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
            # M3-05 A/B: both sides use the same duration/sample-rate/channels
            # and the same project seeds; the side is explicit so a handoff UI
            # can label "before" and "candidate" without guessing.
            "X-ANAE-Preview-Side": side,
            "X-ANAE-Preview-Sample-Rate": str(sample_rate),
            "X-ANAE-Preview-Channels": str(channels),
            "X-ANAE-Preview-Duration-Seconds": str(float(duration)),
            "Content-Disposition": (
                f'attachment; filename="anae-{side}-{draft_id}.wav"'),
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
        if record.get("mode") != "edit":
            update_plan_status((record.get("plan") or {}).get("planId"), "discarded")
        edit_record = update_edit_status(record.get("editId"), "discarded")
        return value_response({
            "draftId": draft_id, "status": record["status"],
            "mode": record.get("mode", "create"),
            "editId": record.get("editId"),
            "edit": None if edit_record is None else {
                "editId": edit_record.get("editId"),
                "status": edit_record.get("status"),
            }})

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
