"""Shared fixtures for the M3-01 Model Provider test suite (P01-P22).

The provider tests do **not** mock provider internals: every protocol test talks
to a real HTTP server started in-process on a loopback port, so URL joining,
headers, SSE framing, status mapping, timeouts and stream interruption are
exercised as the product will meet them.

Run from the repository root::

    python -B -m unittest discover -s tests/agent-provider -v

The live-service tests start the real ``services/anae-api`` uvicorn process with
a temporary settings file and a temporary sessions directory. No real API key,
network model or user data is involved; the fake model server is local.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
CORE_PYTHON = REPO_ROOT / "packages" / "anae-core" / "python"
SERVICE_DIR = REPO_ROOT / "services" / "anae-api"
AGENT_BASE = "/api/anae/v1/agent"

for _path in (CORE_PYTHON, SERVICE_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from anae_agent.config import SettingsStore  # noqa: E402
from anae_agent.credentials import DpapiProtector, UnavailableProtector  # noqa: E402
from anae_agent.errors import AgentError  # noqa: E402
from anae_agent.providers.openai_compatible import OpenAICompatibleProvider  # noqa: E402

TEST_KEY = "test-key-0123456789abcdef"
TEST_KEY_TAIL = "cdef"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def closed_port() -> int:
    """A loopback port with nothing listening (connection refused)."""

    return free_port()


# ---------------------------------------------------------------------------
# Fake OpenAI-compatible model service
# ---------------------------------------------------------------------------


#: Machine markers the service puts in the system prompt of each structured
#: task, so a fake provider can answer the right request without guessing from
#: call order. They are stable and safe to assert on.
TASK_MARKERS = {
    "sound-plan": "ANAE-TASK:sound-plan",
    "sound-program": "ANAE-TASK:sound-program",
    # M3-05 iterative editing: separate markers so a scripted edit plan and an
    # edit operation batch never depend on call order.
    "sound-edit-plan": "ANAE-TASK:sound-edit-plan",
    "sound-edit-program": "ANAE-TASK:sound-edit-program",
}


def request_task(body: Any) -> str:
    """Which structured host task this request belongs to ("" when unknown)."""

    if not isinstance(body, dict):
        return ""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    text = "\n".join(str(item.get("content") or "") for item in messages
                     if isinstance(item, dict))
    for task, marker in TASK_MARKERS.items():
        if marker in text:
            return task
    return ""


_CATALOG_BY_KEY: Optional[Dict[str, Dict[str, Any]]] = None


def _catalog_by_key() -> Dict[str, Dict[str, Any]]:
    global _CATALOG_BY_KEY
    if _CATALOG_BY_KEY is None:
        catalog_path = CORE_PYTHON / "anae_sdk" / "module-catalog.json"
        raw = json.loads(catalog_path.read_text(encoding="utf-8"))
        entries = raw["modules"] if isinstance(raw, dict) and "modules" in raw else raw
        _CATALOG_BY_KEY = {f"{entry['id']}@{entry['version']}": entry
                           for entry in entries}
    return _CATALOG_BY_KEY


def derive_plan_reply(operations: Any) -> str:
    """A *stub* SoundPlan whose structure mirrors these graph operations.

    This exists only for the M3-02/M3-03 suites, which were written before the
    planning stage existed: they script the graph operations under test, and the
    provider double has to answer the planning request too or the run stops at
    the plan. The stub groups the scripted nodes into one layer per module id,
    mirrors connections/output/envelopes, and **clamps every parameter into the
    real catalog range** so a batch that is deliberately invalid is still caught
    by operation validation (the thing those tests really assert) rather than by
    the planner.

    It is not evidence about planning behaviour. The planning assertions live in
    ``tests/sound-plan`` and script their plans explicitly.
    """

    candidates = operations if isinstance(operations, (list, tuple)) else [operations]
    payload: Any = None
    raw_operations: List[Any] = []
    for candidate in candidates:
        try:
            parsed = json.loads(candidate) if isinstance(candidate, str) else None
        except (json.JSONDecodeError, TypeError):
            parsed = None
        if payload is None and isinstance(parsed, dict):
            payload = parsed
        if isinstance(parsed, dict) and isinstance(parsed.get("operations"), list):
            raw_operations.extend(parsed["operations"])
    merged: List[Any] = []
    seen_nodes = set()
    for operation in raw_operations:
        if not isinstance(operation, dict):
            continue
        node = operation.get("node") if operation.get("type") == "node.add" else None
        if isinstance(node, dict) and isinstance(node.get("id"), str):
            if node["id"] in seen_nodes:
                continue
            seen_nodes.add(node["id"])
        merged.append(operation)
    raw_operations = merged
    catalog = _catalog_by_key()
    by_module: Dict[str, List[dict]] = {}
    node_layer: Dict[str, str] = {}
    for operation in raw_operations:
        if not isinstance(operation, dict) or operation.get("type") != "node.add":
            continue
        node = operation.get("node") or {}
        if not isinstance(node.get("id"), str):
            continue
        key = f"{node.get('moduleId')}@{node.get('moduleVersion')}"
        index = len(by_module) + 1 if key not in by_module else list(by_module).index(key) + 1
        layer_id = f"auto-layer-{index}"
        by_module.setdefault(key, [])
        spec = catalog.get(key) or {}
        parameters = {}
        for parameter_id, value in (node.get("parameters") or {}).items():
            definition = next((item for item in spec.get("parameters") or []
                               if item.get("id") == parameter_id), None)
            if definition is None or not isinstance(value, (int, float)) \
                    or isinstance(value, bool):
                continue
            clamped = min(max(float(value), float(definition["minimum"])),
                          float(definition["maximum"]))
            parameters[parameter_id] = clamped
        by_module[key].append({"nodeId": node["id"], "moduleId": node.get("moduleId"),
                               "moduleVersion": node.get("moduleVersion"),
                               "parameters": parameters})
        node_layer[node["id"]] = layer_id
    layers = []
    for key, nodes in by_module.items():
        layer_id = node_layer[nodes[0]["nodeId"]]
        layers.append({
            "layerId": layer_id,
            "name": f"自动声层 {layer_id.rsplit('-', 1)[-1]}",
            "role": "测试桩自动推导的声层",
            "candidateModules": [key],
            "nodes": nodes,
        })
    if not layers:
        layers = [{"layerId": "auto-layer", "name": "自动声层",
                   "role": "测试桩：该批次没有可推导的节点"}]
    connections = []
    envelopes: Dict[str, Dict[str, List[dict]]] = {}
    output = None
    for operation in raw_operations:
        if not isinstance(operation, dict):
            continue
        if operation.get("type") == "connection.add":
            connection = operation.get("connection") or {}
            if isinstance(connection.get("id"), str):
                connections.append({"connectionId": connection["id"],
                                    "from": connection.get("from"),
                                    "to": connection.get("to")})
        elif operation.get("type") == "envelope.set":
            node_id = operation.get("nodeId")
            if isinstance(node_id, str) and isinstance(operation.get("parameterId"), str):
                envelopes.setdefault(node_id, {})[operation["parameterId"]] = [
                    {"timeSeconds": float(point.get("timeSeconds") or 0.0),
                     "value": float(point.get("value") or 0.0)}
                    for point in operation.get("points") or []
                    if isinstance(point, dict)]
        elif operation.get("type") == "output.set":
            candidate = operation.get("output")
            if isinstance(candidate, dict):
                output = {"nodeId": candidate.get("nodeId"),
                          "portId": candidate.get("portId")}
    for layer in layers:
        for node in layer.get("nodes") or []:
            if node["nodeId"] in envelopes:
                node["envelopes"] = envelopes[node["nodeId"]]
    plan = {
        "schemaVersion": "1.0",
        "intent": {
            "summary": (payload or {}).get("summary") or "测试桩自动推导的设计计划",
            "designType": "oneshot",
            "durationSeconds": 4.0,
        },
        "layers": layers,
        "connections": connections,
        "output": output,
    }
    return json.dumps({"summary": plan["intent"]["summary"], "plan": plan},
                      ensure_ascii=False)


class FakeModelServer:
    """A controllable OpenAI-compatible HTTP service on 127.0.0.1.

    ``scenario`` selects the response shape; ``requests`` records every request
    (method/path/headers/body) so tests can assert what the adapter actually sent
    without logging any secret.
    """

    def __init__(self) -> None:
        self.scenario = "ok"
        self.models = ["fake-chat", "fake-mini"]
        self.requests: List[Dict[str, Any]] = []
        self.expected_key: Optional[str] = None
        self.delay_seconds = 0.0
        self.content = "Hello from the fake model."
        # Sequential non-streaming replies (for auto-repair / retry tests).
        self.contents: List[str] = []
        # M3-04: the planning call and the generation call are separate requests
        # with different prompts. ``plans`` scripts the planning reply and
        # ``contents``/``content`` stays the generation reply, so a test never
        # depends on call order alone.
        self.plans: List[str] = []
        self.plan_content: Optional[str] = None
        # M3-05: the local-edit planning call and the edit generation call.
        self.edit_plans: List[str] = []
        self.edit_plan_content: Optional[str] = None
        self.edit_contents: List[str] = []
        self.edit_content: Optional[str] = None
        self.usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        #: When ``scenario == "raw_payload"`` this exact JSON body is returned.
        self.response_payload: Optional[Dict[str, Any]] = None
        self.redirect_target: Optional[str] = None
        self.stream_pieces = ["Hello", " from", " the", " fake", " model."]
        self.lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self._server.fake = self  # type: ignore[attr-defined]
        self.port = int(self._server.server_address[1])
        self.thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    # -- lifecycle -------------------------------------------------------

    def start(self) -> "FakeModelServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def provider(self, *, api_key: str = TEST_KEY, kind: str = "local",
                 model: str = "fake-chat", timeout_ms: int = 5_000,
                 **extra: Any) -> OpenAICompatibleProvider:
        return OpenAICompatibleProvider(base_url=self.base_url, api_key=api_key,
                                        kind=kind, model=model, timeout_ms=timeout_ms,
                                        **extra)

    def last_request(self) -> Dict[str, Any]:
        with self.lock:
            if not self.requests:
                raise AssertionError("the fake provider received no request")
            return self.requests[-1]

    def next_content(self, body: Any = None) -> str:
        task = request_task(body)
        with self.lock:
            if task == "sound-plan":
                if self.plans:
                    return self.plans.pop(0)
                if self.plan_content is not None:
                    return self.plan_content
                # Legacy suites script only the graph operations; derive a stub
                # plan from the batch they intend to return (see the docstring).
                # Every scripted batch is folded in so a retry with different
                # node ids still matches the plan's structure.
                upcoming = list(self.contents) or [self.content]
                return derive_plan_reply(upcoming)
            if task == "sound-edit-plan":
                if self.edit_plans:
                    return self.edit_plans.pop(0)
                if self.edit_plan_content is not None:
                    return self.edit_plan_content
                raise AssertionError(
                    "no edit plan scripted: set fake.edit_plans or edit_plan_content")
            if task == "sound-edit-program":
                if self.edit_contents:
                    return self.edit_contents.pop(0)
                if self.edit_content is not None:
                    return self.edit_content
                return self.content
            if self.contents:
                return self.contents.pop(0)
            return self.content

    # -- handler ---------------------------------------------------------

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:  # silence test output
                return

            def _record(self, body: Any) -> None:
                with fake.lock:
                    fake.requests.append({
                        "method": self.command,
                        "path": self.path,
                        "headers": {key.lower(): value for key, value in self.headers.items()},
                        "body": body,
                    })

            def _read_body(self) -> Any:
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    return json.loads(raw.decode("utf-8")) if raw else None
                except ValueError:
                    return raw

            def do_GET(self) -> None:  # noqa: N802 - http.server API
                self._record(None)
                if fake.scenario == "redirect":
                    self.send_response(302)
                    self.send_header("Location", fake.redirect_target or "http://127.0.0.1:1/v1/chat/completions")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if fake.scenario == "models":
                    payload = {"object": "list",
                               "data": [{"id": model, "owned_by": "fake"}
                                        for model in fake.models]}
                    self._json(200, payload)
                    return
                if fake.scenario == "models_unsupported":
                    self._json(501, {"error": {"message": "listing is not implemented"}})
                    return
                if fake.scenario == "models_auth":
                    if self.headers.get("authorization") != f"Bearer {TEST_KEY}":
                        self._json(401, {"error": {"message": "invalid api key"}})
                        return
                    payload = {"data": [{"id": model} for model in fake.models]}
                    self._json(200, payload)
                    return
                self._json(404, {"error": {"message": "not found"}})

            def do_POST(self) -> None:  # noqa: N802 - http.server API
                body = self._read_body()
                self._record(body)
                if fake.delay_seconds:
                    time.sleep(fake.delay_seconds)
                scenario = fake.scenario
                if scenario == "redirect":
                    self.send_response(302)
                    self.send_header("Location", fake.redirect_target or "http://127.0.0.1:1/v1/chat/completions")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if scenario == "invalid_key":
                    self._json(401, {"error": {"message": "Incorrect API key provided"}})
                    return
                if scenario == "rate_limit":
                    self._json(429, {"error": {"message": "rate limit exceeded"}})
                    return
                if scenario == "server_error":
                    self._json(500, {"error": {"message": "internal"}})
                    return
                if scenario == "method_not_allowed":
                    self._json(405, {"error": {"message": "Method Not Allowed"}})
                    return
                if scenario == "model_not_found":
                    self._json(404, {"error": {"message": "The model does not exist"}})
                    return
                if scenario == "context_exceeded":
                    self._json(400, {"error": {"message": "This model's maximum context length is 8192 tokens."}})
                    return
                if scenario == "invalid_json":
                    self._raw(200, b"this is not json", "application/json")
                    return
                if scenario == "no_choices":
                    self._json(200, {"model": "fake-chat", "choices": []})
                    return
                if scenario == "raw_payload":
                    if fake.response_payload is None:
                        self._json(500, {"error": {"message": "no raw payload scripted"}})
                        return
                    self._json(200, fake.response_payload)
                    return
                if scenario == "thinking_length_cutoff":
                    # Simulates reasoning models (e.g. Gemini thinking / o-series)
                    # whose hidden thought tokens exhaust a small max_tokens cap
                    # before any visible assistant content is emitted.
                    max_tokens = body.get("max_tokens") if isinstance(body, dict) else None
                    if isinstance(max_tokens, int) and max_tokens <= 32:
                        self._json(200, {
                            "model": body.get("model", "fake-chat") if isinstance(body, dict) else "fake-chat",
                            "choices": [{"message": {"role": "assistant"},
                                         "finish_reason": "length"}],
                            "usage": fake.usage,
                        })
                        return
                    self._json(200, {
                        "model": body.get("model", "fake-chat") if isinstance(body, dict) else "fake-chat",
                        "choices": [{"message": {"role": "assistant", "content": "OK"},
                                     "finish_reason": "stop"}],
                        "usage": fake.usage,
                    })
                    return
                if scenario == "stream":
                    self._stream(body, pieces=fake.stream_pieces, finish=True,
                                 usage=fake.usage)
                    return
                if scenario == "stream_no_usage":
                    self._stream(body, pieces=fake.stream_pieces, finish=True, usage=None)
                    return
                if scenario == "stream_reasoning":
                    self._stream_reasoning(body, reasoning=["想一想。", "再想一想。"],
                                           pieces=["答案", "如下。"], usage=fake.usage)
                    return
                if scenario == "stream_interrupt":
                    self._stream(body, pieces=fake.stream_pieces[:2], finish=False,
                                 usage=None)
                    return
                if scenario == "stream_slow":
                    self._stream(body, pieces=fake.stream_pieces, finish=True,
                                 usage=fake.usage, delay=0.25)
                    return
                if scenario == "echo":
                    messages = body.get("messages") if isinstance(body, dict) else []
                    self._json(200, {
                        "model": body.get("model", "fake-chat") if isinstance(body, dict) else "fake-chat",
                        "choices": [{"message": {"role": "assistant",
                                                 "content": json.dumps(messages, ensure_ascii=False)},
                                     "finish_reason": "stop"}],
                        "usage": fake.usage,
                    })
                    return
                if scenario == "stream_echo":
                    messages = body.get("messages") if isinstance(body, dict) else []
                    text = json.dumps(messages, ensure_ascii=False)
                    self._stream(body, pieces=[text[i:i + 10] for i in range(0, len(text), 10)],
                                 finish=True, usage=fake.usage)
                    return
                # default: a normal non-streaming completion
                self._json(200, {
                    "model": body.get("model", "fake-chat") if isinstance(body, dict) else "fake-chat",
                    "choices": [{"message": {"role": "assistant",
                                             "content": fake.next_content(body)},
                                 "finish_reason": "stop"}],
                    "usage": fake.usage,
                })

            # -- helpers -------------------------------------------------

            def _json(self, status: int, payload: Any) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self._raw(status, raw, "application/json")

            def _raw(self, status: int, raw: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(raw)
                    self.wfile.flush()
                except (ConnectionError, OSError):
                    pass  # the client timed out or cancelled first
                self.close_connection = True

            def _stream(self, body: Any, *, pieces: List[str], finish: bool,
                        usage: Optional[Dict[str, int]],
                        delay: float = 0.0) -> None:
                model = body.get("model", "fake-chat") if isinstance(body, dict) else "fake-chat"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

                def send(payload: Any) -> None:
                    frame = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    try:
                        self.wfile.write(frame.encode("utf-8"))
                        self.wfile.flush()
                    except (ConnectionError, OSError):
                        raise SystemExit

                send({"id": "chunk-0", "object": "chat.completion.chunk", "model": model,
                      "choices": [{"index": 0, "delta": {"role": "assistant"},
                                   "finish_reason": None}]})
                for piece in pieces:
                    if delay:
                        time.sleep(delay)
                    send({"id": "chunk", "object": "chat.completion.chunk", "model": model,
                          "choices": [{"index": 0, "delta": {"content": piece},
                                       "finish_reason": None}]})
                if not finish:
                    return  # abrupt EOF without [DONE] or finish reason
                if usage is not None:
                    send({"id": "chunk-u", "object": "chat.completion.chunk", "model": model,
                          "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                          "usage": usage})
                else:
                    send({"id": "chunk-f", "object": "chat.completion.chunk", "model": model,
                          "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                try:
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except (ConnectionError, OSError):
                    pass

            def _stream_reasoning(self, body: Any, *, reasoning: List[str],
                                  pieces: List[str],
                                  usage: Optional[Dict[str, int]]) -> None:
                model = body.get("model", "fake-chat") if isinstance(body, dict) else "fake-chat"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

                def send(payload: Any) -> None:
                    frame = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    try:
                        self.wfile.write(frame.encode("utf-8"))
                        self.wfile.flush()
                    except (ConnectionError, OSError):
                        raise SystemExit

                send({"model": model, "choices": [{"index": 0, "delta": {"role": "assistant"}}]})
                for piece in reasoning:
                    send({"model": model, "choices": [{"index": 0,
                          "delta": {"reasoning_content": piece}, "finish_reason": None}]})
                for piece in pieces:
                    send({"model": model, "choices": [{"index": 0,
                          "delta": {"content": piece}, "finish_reason": None}]})
                send({"model": model, "choices": [{"index": 0, "delta": {},
                      "finish_reason": "stop"}]})
                if usage is not None:
                    send({"model": model, "choices": [], "usage": usage})
                try:
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except (ConnectionError, OSError):
                    pass

        return Handler


# ---------------------------------------------------------------------------
# Settings/temp helpers
# ---------------------------------------------------------------------------


def temp_store(*, protect: Optional[bool] = None) -> Tuple[SettingsStore, Path]:
    """A settings store on a temporary file.

    ``protect=True`` forces DPAPI (Windows only); ``protect=False`` forces the
    session-only path; ``None`` uses the platform default.
    """

    directory = Path(tempfile.mkdtemp(prefix="anae-agent-settings-"))
    path = directory / "profiles.json"
    if protect is True:
        if sys.platform != "win32":
            raise unittest_skip("DPAPI is only available on Windows")
        store = SettingsStore(path=path, protector=DpapiProtector())
    elif protect is False:
        store = SettingsStore(path=path, protector=UnavailableProtector())
    else:
        store = SettingsStore(path=path)
    return store, path


def unittest_skip(message: str):
    import unittest

    raise unittest.SkipTest(message)


# ---------------------------------------------------------------------------
# Live service fixture (real uvicorn, temp settings)
# ---------------------------------------------------------------------------


class ApiResponse:
    def __init__(self, status: int, headers: Dict[str, str], body: bytes) -> None:
        self.status_code = int(status)
        self.headers = {key.lower(): value for key, value in headers.items()}
        self.body = bytes(body)

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    @property
    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class ApiClient:
    def __init__(self, base_url: str, timeout: float = 60.0) -> None:
        self.base_url = base_url
        self.timeout = timeout

    def request(self, method: str, path: str, body: Any = None) -> ApiResponse:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base_url + path, data=data,
                                         method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return ApiResponse(response.status, dict(response.headers.items()),
                                   response.read())
        except urllib.error.HTTPError as error:
            return ApiResponse(error.code, dict(error.headers.items()), error.read())

    def get(self, path: str) -> ApiResponse:
        return self.request("GET", path)

    def post(self, path: str, body: Any = None) -> ApiResponse:
        return self.request("POST", path, body)

    def patch(self, path: str, body: Any = None) -> ApiResponse:
        return self.request("PATCH", path, body)

    def delete(self, path: str) -> ApiResponse:
        return self.request("DELETE", path)

    # -- SSE -----------------------------------------------------------

    def stream(self, path: str, *, timeout: float = 30.0) -> List[Dict[str, Any]]:
        """Read one SSE run stream to its terminal event and return the events."""

        events: List[Dict[str, Any]] = []
        request = urllib.request.Request(self.base_url + path,
                                         headers={"Accept": "text/event-stream"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":") or line.startswith("id:"):
                    continue
                if line.startswith("data:"):
                    event = json.loads(line[5:])
                    events.append(event)
                    if event["type"] in TERMINAL_EVENTS:
                        break
        return events


TERMINAL_EVENTS = frozenset({"agent.completed", "agent.cancelled", "agent.failed"})


class LiveAgentService:
    def __init__(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="anae-agent-service-"))
        self.settings_file = self.temp_dir / "profiles.json"
        self.sessions_dir = self.temp_dir / "sessions"
        self.sessions_dir.mkdir()
        self.log_path = self.temp_dir / "server.log"
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.client = ApiClient(self.base_url)
        self.process: Optional[subprocess.Popen] = None
        self._log = None

    def start(self, **extra_env: str) -> "LiveAgentService":
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith("ANAE_")}
        env["PYTHONPATH"] = os.pathsep.join([str(CORE_PYTHON), str(SERVICE_DIR)])
        env["ANAE_AGENT_SETTINGS_FILE"] = str(self.settings_file)
        env["ANAE_SESSIONS_DIR"] = str(self.sessions_dir)
        env["ANAE_AGENT_DISABLE_CREDENTIAL_PROTECTION"] = "1"
        env.update(extra_env)
        self._log = open(self.log_path, "wb")
        self.process = subprocess.Popen(
            [sys.executable, "-B", "-m", "uvicorn", "app:create_app", "--factory",
             "--app-dir", "services/anae-api", "--host", "127.0.0.1",
             "--port", str(self.port), "--log-level", "warning"],
            cwd=str(REPO_ROOT), env=env, stdout=self._log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("the agent service exited before becoming healthy:\n"
                                   + self.log_text())
            try:
                response = self.client.get("/api/anae/v1/healthz")
            except (urllib.error.URLError, OSError):
                time.sleep(0.15)
                continue
            if response.status_code == 200 and response.json.get("ok"):
                return self
            time.sleep(0.15)
        raise RuntimeError("timed out waiting for the agent service\n" + self.log_text())

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.process.kill()
        if self._log is not None:
            self._log.close()
            self._log = None

    def log_text(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "<no log>"

    def reset(self) -> None:
        """Close all conversations by restarting? Not needed: tests use new ids."""

    # -- convenience ---------------------------------------------------

    def configure_profile(self, base_url: str, *, model: str = "fake-chat",
                          kind: str = "local", api_key: Optional[str] = None,
                          name: str = "Fake", activate: bool = True,
                          preset: str = "custom-local",
                          options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"kind": kind, "baseUrl": base_url,
                                "modelId": model, "name": name, "preset": preset}
        if api_key is not None:
            body["apiKey"] = api_key
        if options is not None:
            body["options"] = options
        response = self.client.post(AGENT_BASE + "/settings/profiles", body)
        assert response.status_code == 200, response.text
        value = response.json["value"]
        profile_id = value["activeProfileId"] or value["profiles"][-1]["id"]
        if activate:
            response = self.client.post(AGENT_BASE + "/settings/active",
                                        {"profileId": profile_id})
            assert response.status_code == 200, response.text
        return profile_id

    def conversation(self) -> str:
        response = self.client.post(AGENT_BASE + "/conversations", {})
        assert response.status_code == 200, response.text
        return response.json["value"]["id"]

    def send(self, conversation_id: str, text: str,
             attachments: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"text": text}
        if attachments is not None:
            body["attachments"] = attachments
        response = self.client.post(
            AGENT_BASE + f"/conversations/{conversation_id}/messages", body)
        assert response.status_code == 200, response.text
        return response.json["value"]

    def events(self, run_id: str, after: int = 0) -> List[Dict[str, Any]]:
        return self.client.stream(AGENT_BASE + f"/runs/{run_id}/events?after={after}")

    def snapshot(self, run_id: str) -> Dict[str, Any]:
        response = self.client.get(AGENT_BASE + f"/runs/{run_id}")
        assert response.status_code == 200, response.text
        return response.json["value"]


def provider_for(server: FakeModelServer, **kwargs: Any) -> OpenAICompatibleProvider:
    return server.provider(**kwargs)


def assert_agent_error(test: Any, response: ApiResponse, code: str) -> Dict[str, Any]:
    test.assertEqual(response.status_code, {
        "INVALID_REQUEST": 422, "URL_NOT_ALLOWED": 422, "PROVIDER_NOT_CONFIGURED": 422,
        "API_KEY_MISSING": 422, "API_KEY_INVALID": 401, "MODEL_NOT_FOUND": 404,
        "PROFILE_NOT_FOUND": 404, "CONVERSATION_NOT_FOUND": 404, "RUN_NOT_FOUND": 404,
        "RUN_ACTIVE": 409, "CREDENTIAL_STORAGE_UNAVAILABLE": 409,
        "PROVIDER_UNREACHABLE": 502, "CONNECT_TIMEOUT": 504, "READ_TIMEOUT": 504,
        "RATE_LIMITED": 429, "PROVIDER_ERROR": 502,
        "CONTEXT_LENGTH_EXCEEDED": 422, "UNSUPPORTED_CAPABILITY": 422,
        "INVALID_RESPONSE": 502, "STREAM_INTERRUPTED": 502, "CANCELLED": 408,
        "INTERNAL": 500,
    }[code], response.text)
    body = response.json
    test.assertIs(body.get("ok"), False)
    error = body["error"]
    test.assertEqual(error["code"], code)
    test.assertIsInstance(error["message"], str)
    test.assertNotIn(TEST_KEY, response.text, "the API key must never be echoed")
    return error
