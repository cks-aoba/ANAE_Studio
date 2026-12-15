"""Host side of Agent script execution (M3-03).

The host builds a versioned task from the model's restricted operations, runs the
trusted runner in an isolated process (``sandbox.py``), then **revalidates**
everything the child returned: the operation whitelist against the live module
catalog, and a fresh host-side SDK rebuild of the candidate document. The host
result is authoritative; the child result is only a candidate.

Nothing in this module executes model source. All failures are reported as data
(``ExecutionOutcome``) so the Agent pipeline can emit real events, retry the
model within a bounded repair budget, or fail with diagnostics without touching
the project.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from .programming import (ALLOWED_OPERATIONS, check_code_size,
                          validate_operations)
from .sandbox import (
    MODE_APPCONTAINER,
    MODE_JOB_ONLY,
    MODE_UNAVAILABLE,
    ExecutionLimits,
    ExecutionSandbox,
    IsolationInfo,
    limits_from_env,
)

DEFAULT_REPAIR_BUDGET = 1
# "One extra model call by default" and a hard ceiling of two model calls in
# total (initial + one repair); the contract and the UI budget marker match.
HARD_REPAIR_CAP = 1


def repair_budget_from_env() -> int:
    raw = os.environ.get("ANAE_EXECUTION_REPAIR_BUDGET", "")
    if raw.strip() == "":
        return DEFAULT_REPAIR_BUDGET
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_REPAIR_BUDGET
    return max(0, min(HARD_REPAIR_CAP, value))


def _canonical(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def payload_sha256(payload: Any) -> str:
    return hashlib.sha256(_canonical(payload)).hexdigest()


STOP_COMPLETED = "completed"
STOP_CANCELLED = "cancelled"
STOP_TIMEOUT = "timeout"
STOP_CRASHED = "crash"
STOP_LIMIT = "limit_exceeded"
STOP_ISOLATION = "isolation_unavailable"
STOP_VALIDATION = "validation_failed"
STOP_MISMATCH = "result_mismatch"
STOP_REVISION = "revision_expired"
STOP_INTERNAL = "internal_error"

_FATAL_CODES = {
    "CANCELLED",
    "LIMIT_MEMORY_EXCEEDED",
    "LIMIT_CPU_EXCEEDED",
    "LIMIT_WALL_CLOCK_EXCEEDED",
    "LIMIT_OUTPUT_EXCEEDED",
    "LIMIT_PROCESS_COUNT_EXCEEDED",
    "ISOLATION_APPCONTAINER_UNAVAILABLE",
    "EXECUTION_ISOLATION_UNVERIFIED",
    "ISOLATION_TEST_FORCED_UNAVAILABLE",
    "ISOLATION_UNAVAILABLE",
    "ISOLATION_LAUNCH_FAILED",
    "EXECUTION_ISOLATION_UNAVAILABLE",
    "EXECUTION_TASK_TOO_LARGE",
    "EXECUTION_RESULT_TOO_LARGE",
    "EXECUTION_RESULT_INVALID",
    "EXECUTION_RESULT_MISSING",
    "EXECUTION_RESULT_MISMATCH",
    "EXECUTION_CRASHED",
    "EXECUTION_INTERNAL",
    "EXECUTION_SESSION_FAILED",
    "EXECUTION_CODE_FAILED",
    "REVISION_CONFLICT",
    "PROVIDER_NOT_CONFIGURED",
    "UNAUTHORIZED",
    "FORBIDDEN",
    "PERMISSION_DENIED",
    "CREDENTIALS_INVALID",
}


@dataclass
class ExecutionOutcome:
    status: str  # "ok" | "failed"
    task_id: str
    mode: str
    isolation: dict
    diagnostics: list = field(default_factory=list)
    operations: list = field(default_factory=list)
    graph: Optional[dict] = None
    document: Optional[dict] = None
    revision: Optional[dict] = None
    code: Optional[str] = None
    graph_sha256: Optional[str] = None
    code_sha256: Optional[str] = None
    resources: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)
    stop_reason: str = STOP_COMPLETED
    host_verified: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "taskId": self.task_id,
            "mode": self.mode,
            "isolation": self.isolation,
            "diagnostics": list(self.diagnostics),
            "operationCount": len(self.operations),
            "graphSha256": self.graph_sha256,
            "codeSha256": self.code_sha256,
            "resources": dict(self.resources),
            "timings": dict(self.timings),
            "stopReason": self.stop_reason,
            "hostVerified": self.host_verified,
        }


def _resource_dict(run: Any) -> dict:
    return {
        "wallMs": int(getattr(run, "wall_ms", 0) or 0),
        "cpuMs": int(getattr(run, "cpu_ms", 0) or 0),
        "peakMemoryBytes": int(getattr(run, "peak_memory_bytes", 0) or 0),
        "outputBytes": len(getattr(run, "stdout", "") or "")
        + len(getattr(run, "stderr", "") or ""),
    }


def _stop_reason_for(run: Any) -> str:
    limit = getattr(run, "limit_hit", None)
    if limit == "cancelled":
        return STOP_CANCELLED
    if limit == "wall_clock":
        return STOP_TIMEOUT
    if limit in ("cpu", "memory", "output", "process_count"):
        return STOP_LIMIT
    if getattr(run, "diagnostic", None):
        code = str((run.diagnostic or {}).get("code", ""))
        if code.startswith("LIMIT_"):
            return STOP_LIMIT
        if "ISOLATION" in code:
            return STOP_ISOLATION
        return STOP_CRASHED
    return STOP_CRASHED


def diagnostics_repairable(diagnostics: Sequence[Mapping[str, Any]]) -> bool:
    if not diagnostics:
        return False
    for item in diagnostics:
        code = str(item.get("code", ""))
        if code in _FATAL_CODES:
            return False
        if item.get("repairable") is False:
            return False
    return True


def _normalize_child_diagnostics(raw: Any) -> list:
    result: list = []
    if not isinstance(raw, list):
        return result
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        result.append({
            "severity": str(item.get("severity") or "error"),
            "code": str(item.get("code") or "EXECUTION_FAILED"),
            "operationIndex": item.get("operationIndex"),
            "operationType": item.get("operationType"),
            "nodeId": item.get("nodeId"),
            "moduleId": item.get("moduleId"),
            "parameterId": item.get("parameterId"),
            "value": item.get("value"),
            "expectedType": item.get("expectedType"),
            "allowedRange": item.get("allowedRange"),
            "unit": item.get("unit", ""),
            "message": str(item.get("message") or "执行进程没有给出可读的诊断。"),
            "path": item.get("path"),
            "suggestion": item.get("suggestion") or "对照模块目录检查节点、端口和参数。",
            "repairable": item.get("repairable"),
        })
    return result


class ExecutionService:
    """One sandbox + host revalidation for the whole API process."""

    def __init__(self, *, workspace_root: Path, core_python: Path,
                 catalog_path: Path, runner_path: Path, catalog: Sequence[Mapping[str, Any]],
                 sdk: Any, work_root: Optional[Path] = None,
                 limits: Optional[ExecutionLimits] = None,
                 require_isolation: bool = True) -> None:
        self.catalog = list(catalog)
        self.sdk = sdk
        self.limits = limits or limits_from_env()
        self.sandbox = ExecutionSandbox(
            workspace_root=workspace_root,
            core_python=core_python,
            catalog_path=catalog_path,
            runner_path=runner_path,
            work_root=work_root,
            limits=self.limits,
            # Production always requires verified OS isolation. Only tests may
            # construct the service with False to exercise the weaker mode; such
            # a service still refuses to produce an appliable draft (run_build).
            require_isolation=require_isolation,
        )
        self.repair_budget = repair_budget_from_env()
        self._warmup_thread: Optional[threading.Thread] = None

    # -- capability warmup ----------------------------------------------

    def warmup(self) -> None:
        """Probe the isolation capability in the background at service start.

        The first probe on a machine may provision the AppContainer profile and
        read-only runtime grants (a one-off cost on large Python installations),
        so it must not block the first user request.
        """

        if os.environ.get("ANAE_EXECUTION_WARMUP", "1").strip().lower() in (
                "0", "false", "no", "off"):
            return
        if self._warmup_thread is not None and self._warmup_thread.is_alive():
            return
        thread = threading.Thread(target=self._warmup, name="anae-isolation-warmup",
                                  daemon=True)
        self._warmup_thread = thread
        thread.start()

    def _warmup(self) -> None:
        try:
            self.sandbox.capability()
        except Exception:  # noqa: BLE001 - the first draft reports the real error
            pass

    def capability(self) -> IsolationInfo:
        thread = self._warmup_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=180)
        return self.sandbox.capability()

    def close(self) -> None:
        self.sandbox.close()

    # -- task construction / execution ----------------------------------

    def _task(self, *, base_document: Mapping[str, Any], base_revision: Mapping[str, Any],
              operations: Sequence[Mapping[str, Any]], task_id: str) -> dict:
        return {
            "schema": "anae-execution/1",
            "taskId": task_id,
            "mode": "build",
            "baseRevision": {
                "graphId": base_revision.get("graphId"),
                "graphRevision": base_revision.get("graphRevision"),
                "definitionRevision": base_revision.get("definitionRevision"),
            },
            "baseDocument": base_document,
            "operations": list(operations),
            "limits": {
                "maxOperations": 128,
                "maxResultBytes": self.limits.max_result_bytes,
            },
        }

    def run_build(self, *, base_document: Mapping[str, Any],
                  base_revision: Mapping[str, Any],
                  operations: Sequence[Mapping[str, Any]],
                  task_id: Optional[str] = None,
                  cancel_event: Optional[Any] = None,
                  allowed: Optional[Sequence[str]] = None) -> ExecutionOutcome:
        task_id = task_id or "exec-" + uuid.uuid4().hex[:16]
        started = time.monotonic()
        base_graph = (base_document or {}).get("graph") if isinstance(base_document, Mapping) \
            else None
        if not isinstance(base_graph, Mapping):
            return ExecutionOutcome(
                status="failed", task_id=task_id, mode=MODE_UNAVAILABLE,
                isolation=self.capability().to_dict(), stop_reason=STOP_INTERNAL,
                diagnostics=[{
                    "severity": "error", "code": "EXECUTION_TASK_INVALID",
                    "message": "当前工程文档没有可执行的 SoundGraph。",
                    "repairable": False, "suggestion": "重新打开工程后再试。",
                }])
        # 1) host pre-validation runs on the authoritative catalog, before any
        #    process is started. Unknown/out-of-range operations never reach it.
        # M3-05: iterative edits may remove structures; the caller passes the
        # edit whitelist. The default stays the creation whitelist.
        whitelist = tuple(allowed) if allowed is not None else ALLOWED_OPERATIONS
        pre = validate_operations(None, self.catalog, base_graph, operations,
                                  allowed=whitelist)
        if pre:
            return ExecutionOutcome(
                status="failed", task_id=task_id, mode=self.capability().mode,
                isolation=self.capability().to_dict(), operations=list(operations),
                diagnostics=pre, stop_reason=STOP_VALIDATION,
                timings={"wallMs": int((time.monotonic() - started) * 1000)})
        for index, operation in enumerate(operations):
            kind = operation.get("type") if isinstance(operation, Mapping) else None
            if kind not in whitelist:
                return ExecutionOutcome(
                    status="failed", task_id=task_id, mode=self.capability().mode,
                    isolation=self.capability().to_dict(), operations=list(operations),
                    diagnostics=[{
                        "severity": "error", "code": "UNKNOWN_OPERATION",
                        "operationIndex": index + 1, "operationType": str(kind),
                        "message": f"不支持的操作类型 {kind!r}。",
                        "suggestion": "使用白名单中的操作：" + " / ".join(whitelist) + "。",
                        "repairable": False,
                    }], stop_reason=STOP_VALIDATION)
        capability = self.capability()
        if capability.mode != MODE_APPCONTAINER or not capability.verified:
            # No appliable draft without a *verified* AppContainer. The
            # job_limited mode exists only for explicit tests of resource
            # limits/diagnostics; it is never a product fallback.
            error = getattr(self.sandbox, "_capability", None)
            detail = (error.error if error is not None else None) or {
                "code": "EXECUTION_ISOLATION_UNVERIFIED",
                "message": "执行隔离未通过验证（job_limited 仅资源限制，不是安全隔离），"
                           "拒绝执行声音程序。",
            }
            code = str(detail.get("code") or "EXECUTION_ISOLATION_UNVERIFIED")
            if capability.mode == MODE_JOB_ONLY and code == "ISOLATION_UNAVAILABLE":
                code = "EXECUTION_ISOLATION_UNVERIFIED"
            if capability.mode == MODE_UNAVAILABLE:
                code = str(detail.get("code") or "ISOLATION_APPCONTAINER_UNAVAILABLE")
            return ExecutionOutcome(
                status="failed", task_id=task_id,
                mode=capability.mode,
                isolation=capability.to_dict(),
                diagnostics=[{
                    "severity": "error",
                    "code": code,
                    "message": str(detail.get("message")
                                   or "没有可验证的执行隔离，拒绝执行声音程序。"),
                    "repairable": False,
                    "suggestion": "确认本机 Windows AppContainer 可建立并验证隔离后重试；"
                                  "本次没有修改工程，也没有启动不受隔离的执行进程。",
                }], stop_reason=STOP_ISOLATION)
        task = self._task(base_document=base_document, base_revision=base_revision,
                          operations=operations, task_id=task_id)
        run, parsed = self.sandbox.run_task(task, cancel_event=cancel_event)
        wall_ms = int((time.monotonic() - started) * 1000)
        resources = _resource_dict(run)
        timings = {"wallMs": wall_ms, "sandboxWallMs": run.wall_ms}
        if not run.ok or not isinstance(parsed, Mapping):
            diagnostics = _normalize_child_diagnostics(
                (parsed or {}).get("diagnostics")) if isinstance(parsed, Mapping) else []
            if not diagnostics:
                diagnostic = getattr(run, "diagnostic", None) or {
                    "code": "EXECUTION_CRASHED",
                    "message": "执行进程没有返回结果。",
                }
                diagnostics = [{
                    "severity": "error",
                    "code": str(diagnostic.get("code") or "EXECUTION_CRASHED"),
                    "message": str(diagnostic.get("message") or "执行进程失败。"),
                    "repairable": str(diagnostic.get("code", "")).startswith("DRAFT_"),
                    "suggestion": "可以按诊断手动修正，或重新生成。",
                }]
            return ExecutionOutcome(
                status="failed", task_id=task_id, mode=run.mode,
                isolation=getattr(run, "isolation", capability).to_dict(),
                diagnostics=diagnostics, operations=list(operations),
                resources=resources, timings=timings,
                stop_reason=_stop_reason_for(run))
        # 2) host revalidation of the untrusted child output.
        checked = self._revalidate(parsed=parsed, base_document=base_document,
                                   operations=operations, task_id=task_id,
                                   base_revision=base_revision)
        checked.mode = run.mode
        checked.isolation = getattr(run, "isolation", capability).to_dict()
        checked.resources = {**resources, **checked.resources}
        checked.timings = timings
        if checked.ok:
            checked.host_verified = True
        return checked

    def _revalidate(self, *, parsed: Mapping[str, Any],
                    base_document: Mapping[str, Any],
                    operations: Sequence[Mapping[str, Any]], task_id: str,
                    base_revision: Mapping[str, Any]) -> ExecutionOutcome:
        def fail(code: str, message: str, *, repairable: bool = False,
                 stop_reason: str = STOP_MISMATCH) -> ExecutionOutcome:
            return ExecutionOutcome(
                status="failed", task_id=task_id, mode=self.capability().mode,
                isolation=self.capability().to_dict(), operations=list(operations),
                diagnostics=[{
                    "severity": "error", "code": code, "message": message,
                    "repairable": repairable,
                    "suggestion": "重新生成声音草稿。" if not repairable
                    else "按诊断修正后重新生成。",
                }], stop_reason=stop_reason)

        if parsed.get("schema") != "anae-execution/1" or parsed.get("taskId") != task_id:
            return fail("EXECUTION_RESULT_INVALID", "执行结果与任务不匹配。")
        # Reproduce a failed transaction on the host to recover trusted diagnostics.
        child_failed = parsed.get("status") == "failed"
        if not child_failed and parsed.get("status") != "ok":
            return fail("EXECUTION_RESULT_INVALID", "执行状态无效。")
        revision = parsed.get("revision")
        graph = parsed.get("graph")
        document = parsed.get("document")
        if not child_failed and not all(isinstance(item, Mapping) for item in (revision, graph, document)):
            return fail("EXECUTION_RESULT_INVALID", "执行结果缺少图或修订信息。")
        # Re-run the allowed operations through the host SDK: this is the
        # authoritative build. The child graph must be byte-identical (canonical
        # JSON) to it; anything else means the child is not trusted.
        created = self.sdk.create_session(base_document)
        if not created.get("ok"):
            error = created.get("error") or {}
            return fail("EXECUTION_SESSION_FAILED",
                        str(error.get("message") or "宿主无法从基础文档创建草稿会话。"))
        session = created["value"]
        try:
            applied = session.apply_operations(list(operations))
            if not applied.get("ok"):
                error = applied.get("error") or {}
                diagnostics = _normalize_child_diagnostics(error.get("diagnostics"))
                if not diagnostics:
                    diagnostics = [{
                        "severity": "error",
                        "code": str(error.get("code") or "DRAFT_INVALID"),
                        "message": str(error.get("message") or "宿主 SDK 校验失败。"),
                        "repairable": True,
                        "suggestion": "按诊断修正节点、端口或参数后重试。",
                    }]
                outcome = ExecutionOutcome(
                    status="failed", task_id=task_id, mode=self.capability().mode,
                    isolation=self.capability().to_dict(), operations=list(operations),
                    diagnostics=diagnostics, stop_reason=STOP_VALIDATION)
                return outcome
            if child_failed:
                return fail("EXECUTION_RESULT_INVALID", "隔离进程失败，宿主未复现该错误。")
            host_graph = session.read_graph()
            host_document = session.read_document()
            host_revision = session.revision()
            code = None
            try:
                from anae import Catalog as FacadeCatalog
                from anae import Project as FacadeProject
                code = check_code_size(
                    FacadeProject.from_session(
                        session, catalog=FacadeCatalog(self.catalog)).to_code())
            except Exception as error:  # noqa: BLE001 - host projection failure
                return fail("EXECUTION_CODE_FAILED",
                            f"宿主无法把候选工程转换为可读 Python："
                            f"{type(error).__name__}: {error}")
        finally:
            try:
                self.sdk.close_session(session.session_id)
            except Exception:  # pragma: no cover - close must never mask the result
                pass
        child_graph_sha = payload_sha256(graph)
        host_graph_sha = payload_sha256(host_graph)
        if child_graph_sha != host_graph_sha:
            return fail("EXECUTION_RESULT_MISMATCH",
                        "执行进程返回的候选图与宿主重建结果不一致。")
        child_rev = {key: revision.get(key) for key in
                     ("graphId", "graphRevision", "definitionRevision")}
        host_rev = {key: host_revision.get(key) for key in
                    ("graphId", "graphRevision", "definitionRevision")}
        if child_rev.get("graphRevision") != host_rev.get("graphRevision"):
            return fail("EXECUTION_RESULT_MISMATCH",
                        "执行进程返回的修订与宿主重建结果不一致。")
        if parsed.get("code") is not None and parsed.get("code") != code:
            return fail("EXECUTION_RESULT_MISMATCH",
                        "执行进程返回的 Python 与宿主生成结果不一致。")
        return ExecutionOutcome(
            status="ok", task_id=task_id, mode=self.capability().mode,
            isolation=self.capability().to_dict(), operations=list(operations),
            graph=host_graph, document=host_document, revision=host_revision,
            code=code, graph_sha256=host_graph_sha,
            code_sha256=hashlib.sha256((code or "").encode("utf-8")).hexdigest(),
            stop_reason=STOP_COMPLETED)
