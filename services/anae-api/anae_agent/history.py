"""Project-side creative history storage (M3-02b).

The SoundGraph project file is the authoritative source of the sound program.
This module stores the *creative process* beside it, under

    <project-directory>/.anae/history/<project-key>/project-history.v1.json

The project file itself never learns about history: it can be opened by the
Core, Python SDK, Runtime or another host without this directory, and removing
``.anae`` never stops a project from opening.

Identity is derived from the canonical absolute project path. Two projects in
the same directory therefore get different keys; a renamed, moved or hand-copied
project file is treated as a new project (its history stays behind), while an
explicit Studio "save as" writes a fresh bundle under the new key. A binding
mismatch is always reported as "no history" — never as another project's
history.

The store is deliberately plain JSON with a strict writer and a tolerant
reader: a corrupt, unknown-version or mismatched file is reported as invalid
and leaves the project itself untouched. Writes are atomic (same-directory temp
file + ``os.replace``) so a failed save keeps the previous bundle.

Privacy: the schema rejects provider reasoning, API keys, headers and raw
network logs. Callers must strip reasoning before persisting; the writer rejects
unknown fields rather than silently storing them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

FORMAT = "anae-project-history"
VERSION = 1
HISTORY_ROOT = ".anae/history"
FILE_NAME = "project-history.v1.json"

# Persisted write version. ``savedAt`` stays the human-readable clock, but the
# new/old decision never depends on it: every accepted write bumps an integer
# ``revision`` and replaces an opaque ``writeId`` that is unique per write.
# Both fields are additive to format v1; old files without them still load and
# old clients that only send ``expectedSavedAt`` keep their previous semantics
# (with a strictly increasing millisecond ``savedAt`` to disambiguate writes
# inside the same second).
REVISION_KEY = "revision"
WRITE_ID_KEY = "writeId"
WRITE_ID_PREFIX = "hw-"
_WRITE_ID = re.compile(r"^hw-[0-9a-f]{16,40}$")
_LOCK_FILE = ".history.lock"
_LOCK_TIMEOUT_SECONDS = 10.0

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_CONVERSATIONS = 50
MAX_MESSAGES = 200
MAX_MESSAGE_CHARS = 8_000
MAX_RUNS = 200
MAX_DRAFTS = 50
# M3-04: sound design plans ride along with the creative history. They are
# capped separately from drafts because each one carries a full plan body.
MAX_PLANS = 24
MAX_PLAN_RECORD_BYTES = 64 * 1024
MAX_EDITS = 50
MAX_EDIT_RECORD_BYTES = 64 * 1024
MAX_ATTACHMENTS = 4
MAX_CODE_BYTES = 128 * 1024
MAX_TITLE_CHARS = 120

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,191}$")
_SAFE_KEY = re.compile(r"^ph-[0-9a-f]{16}$")
_ROLES = ("user", "assistant")
_MESSAGE_STATUS = ("pending", "streaming", "sent", "created", "completed",
                   "cancelled", "failed")
_RUN_STATUS = ("running", "completed", "cancelled", "failed")
_DRAFT_STATUS = ("created", "applied", "discarded", "expired")
_ATTACHMENT_KINDS = ("image", "audio")

_MESSAGE_KEYS = {
    "id", "role", "text", "createdAt", "status", "model", "provider",
    "usage", "attachments", "runId", "draft",
}
_DRAFT_SUMMARY_KEYS = {"draftId", "summary", "operationCount",
                       "baseGraphRevision", "status"}
_USAGE_KEYS = {"inputTokens", "outputTokens", "totalTokens", "reasoningTokens"}
_RUN_KEYS = {
    "runId", "conversationId", "status", "providerId", "model", "startedAt",
    "finishedAt", "latencyMs", "firstTokenMs", "usage", "errorCode",
}
_DRAFT_KEYS = {
    "draftId", "conversationId", "baseGraphRevision", "status", "createdAt",
    "summary", "operationCount", "code", "diagnostics", "instruction",
    "operations", "draftGraphRevision", "model", "provider", "usage", "latencyMs",
    "execution", "planId", "plan", "mapping",
    # M3-05: iterative-edit drafts. The edit plan/diff/scope live in ``edits[]``;
    # the draft keeps the link (editId) and the mode.
    "mode", "editId", "editPlan", "editDiff", "editScope",
}
_DRAFT_MODES = ("create", "edit")

# M3-03: the execution summary is host-generated and public. It is bounded and
# whitelisted at the top level; nested attempts/resources stay small (the whole
# file is already capped) and are scanned for credential-like keys.
_EXECUTION_KEYS = {
    "status", "taskId", "mode", "isolation", "hostVerified", "graphId",
    "baseGraphRevision", "baseDefinitionRevision", "attempts", "repair",
    "resources", "startedAt", "finishedAt", "durationMs", "stopReason",
    "codeSha256", "graphSha256", "modelCalls", "isolationVerified", "timings",
    "diagnostics", "operationCount", "usage",
    # M3-04: the planning call, the generation call and the catalog defaults the
    # host filled in are all part of the honest budget record.
    "planning", "generation", "defaultsApplied",
}
_EXECUTION_MAX_BYTES = 64 * 1024
_SENSITIVE_KEY_NAMES = {
    "reasoning", "apikey", "api_key", "authorization", "cookie", "password",
    "secret", "headers", "credential", "credentials", "access_token",
    "refresh_token",
}
_CONVERSATION_KEYS = {"id", "title", "createdAt", "updatedAt", "messages"}
_PROJECT_KEYS = {"key", "path", "fileName", "graphId", "createdAt", "fileSha256"}
_BUNDLE_KEYS = {
    "format", "version", "project", "savedAt", "revision", "writeId",
    "conversations", "runs", "drafts", "plans", "edits", "checkpoints",
}

#: One saved plan: the host-canonical plan object plus the mapping that ties it
#: to the candidate graph it produced.
_PLAN_RECORD_KEYS = {
    "planId", "plan", "mapping", "draftId", "status", "createdAt", "updatedAt",
    "appliedRevision", "appliedAt", "conversationId",
}
_PLAN_STATUS = ("validated", "applied", "discarded", "expired",
                "unsupported-version")

#: One saved iterative-edit record (M3-05): this turn's intent, the validated
#: edit plan, its base/applied revisions, and the host's real scope verdict.
#: It references the draft (operations/code/execution) instead of copying it.
_EDIT_KEYS = {
    "editId", "conversationId", "draftId", "status", "createdAt", "updatedAt",
    "baseGraphRevision", "appliedRevision", "appliedAt", "instruction",
    "summary", "editType", "planId", "editPlan", "scopeCheck", "model",
    "provider", "usage", "latencyMs",
}
_EDIT_STATUS = ("validated", "applied", "discarded", "expired", "rejected",
                "cancelled")


def _edit_record(value: Any) -> Dict[str, Any]:
    """Validate one saved iterative-edit record.

    The edit plan and the scope verdict are stored as the host wrote them; a
    reader never re-runs a model. Unknown plan versions are kept read-only (the
    same rule as plans) and private keys are refused.
    """

    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "edit record must be an object.")
    _ensure_keys(value, _EDIT_KEYS, "edit")
    edit_id = value.get("editId")
    if not isinstance(edit_id, str) or _SAFE_ID.match(edit_id) is None:
        raise HistoryError("HISTORY_INVALID", "edit.editId must be an identifier.")
    status = value.get("status", "validated")
    if status not in _EDIT_STATUS:
        raise HistoryError("HISTORY_INVALID", "edit.status is not supported.")
    edit_plan = value.get("editPlan")
    if not isinstance(edit_plan, Mapping):
        raise HistoryError("HISTORY_INVALID", "edit.editPlan must be an object.")
    _reject_sensitive_keys(edit_plan, "edit.editPlan")
    version = edit_plan.get("schemaVersion")
    if not isinstance(version, str) or version == "":
        raise HistoryError("HISTORY_INVALID",
                           "edit.editPlan.schemaVersion must be a non-empty string.")
    for field in ("targets", "preserve"):
        if field in edit_plan and not isinstance(edit_plan.get(field), Mapping):
            raise HistoryError("HISTORY_INVALID", f"edit.editPlan.{field} must be an object.")
    scope = value.get("scopeCheck")
    if scope is not None:
        if not isinstance(scope, Mapping):
            raise HistoryError("HISTORY_INVALID", "edit.scopeCheck must be an object.")
        _reject_sensitive_keys(scope, "edit.scopeCheck")
        for field in ("violations", "preserve", "sharedImpact"):
            if field in scope and not isinstance(scope.get(field), Sequence):
                raise HistoryError("HISTORY_INVALID",
                                   f"edit.scopeCheck.{field} must be an array.")
    base_revision = value.get("baseGraphRevision")
    if base_revision is not None and (
            not isinstance(base_revision, int) or isinstance(base_revision, bool)
            or base_revision < 0):
        raise HistoryError("HISTORY_INVALID",
                           "edit.baseGraphRevision must be a non-negative integer.")
    applied = value.get("appliedRevision")
    if applied is not None and (
            not isinstance(applied, int) or isinstance(applied, bool) or applied < 0):
        raise HistoryError("HISTORY_INVALID",
                           "edit.appliedRevision must be a non-negative integer.")
    draft_id = value.get("draftId")
    if draft_id is not None and (not isinstance(draft_id, str)
                                 or _SAFE_ID.match(draft_id) is None):
        raise HistoryError("HISTORY_INVALID", "edit.draftId must be an identifier.")
    model = value.get("model")
    if model is not None and not isinstance(model, Mapping):
        raise HistoryError("HISTORY_INVALID", "edit.model must be an object.")
    if isinstance(model, Mapping):
        _reject_sensitive_keys(model, "edit.model")
    usage = value.get("usage")
    if usage is not None and not isinstance(usage, Mapping):
        raise HistoryError("HISTORY_INVALID", "edit.usage must be an object.")
    latency = value.get("latencyMs")
    if latency is not None and (
            not isinstance(latency, (int, float)) or isinstance(latency, bool)
            or latency < 0):
        raise HistoryError("HISTORY_INVALID",
                           "edit.latencyMs must be a non-negative number.")
    record = {
        "editId": edit_id,
        "conversationId": None if value.get("conversationId") is None
        else _safe_id(value.get("conversationId"), "edit.conversationId"),
        "draftId": draft_id,
        "status": status,
        "createdAt": _optional_iso(value.get("createdAt"), "edit.createdAt") or _now_iso(),
        "updatedAt": _optional_iso(value.get("updatedAt"), "edit.updatedAt") or _now_iso(),
        "baseGraphRevision": base_revision,
        "appliedRevision": applied,
        "appliedAt": _optional_iso(value.get("appliedAt"), "edit.appliedAt"),
        "instruction": _text(value.get("instruction"), "edit.instruction", 4000)
        if value.get("instruction") is not None else None,
        "summary": _text(value.get("summary"), "edit.summary", 400)
        if value.get("summary") is not None else None,
        "editType": _text(value.get("editType"), "edit.editType", 32)
        if value.get("editType") is not None else None,
        "planId": None if value.get("planId") is None
        else _safe_id(value.get("planId"), "edit.planId"),
        "editPlan": dict(edit_plan),
        "scopeCheck": None if scope is None else dict(scope),
        "model": None if model is None else dict(model),
        "provider": None if value.get("provider") is None
        else _text(value.get("provider"), "edit.provider", 200),
        "usage": None if usage is None else dict(usage),
        "latencyMs": None if latency is None else float(latency),
    }
    encoded = json.dumps(record, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_EDIT_RECORD_BYTES:
        raise HistoryError(
            "HISTORY_TOO_LARGE",
            f"one edit record is larger than {MAX_EDIT_RECORD_BYTES} bytes.",
            status=413)
    return record

_LOCK = threading.RLock()
_UNSET = object()


class HistoryError(Exception):
    """A history failure with a stable public code and HTTP status."""

    def __init__(self, code: str, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def to_dict(self) -> Dict[str, str]:
        return {"code": self.code, "message": self.message}


def canonical_project_path(path: str | os.PathLike[str]) -> str:
    """The one path spelling used for keys and bindings."""

    resolved = Path(path).expanduser()
    try:
        resolved = resolved.resolve(strict=False)
    except OSError:  # pragma: no cover - exotic broken volumes
        resolved = Path(os.path.abspath(str(resolved)))
    text = os.path.normcase(str(resolved))
    return text


def project_key(project_path: str | os.PathLike[str]) -> str:
    canonical = canonical_project_path(project_path)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return "ph-" + digest[:16]


def history_directory(project_path: str | os.PathLike[str]) -> Path:
    canonical = Path(canonical_project_path(project_path))
    return canonical.parent / ".anae" / "history" / project_key(canonical)


def history_file(project_path: str | os.PathLike[str]) -> Path:
    return history_directory(project_path) / FILE_NAME


def _now_iso() -> str:
    return _utc_text(_utc_now())


def _utc_now() -> datetime:
    """The one clock used for persisted timestamps (patchable in tests)."""

    return datetime.now(timezone.utc)


def _utc_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


_ISO_PARTS = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?Z$")


def _parse_iso(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    match = _ISO_PARTS.match(value)
    if match is None:
        return None
    fraction = (match.group(7) or "0").ljust(9, "0")[:6]
    try:
        return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)),
                        int(match.group(4)), int(match.group(5)), int(match.group(6)),
                        int(fraction), tzinfo=timezone.utc)
    except ValueError:
        return None


def _next_saved_at(previous: Optional[str]) -> str:
    """A display timestamp that strictly increases even with a frozen clock."""

    moment = _utc_now()
    prior = _parse_iso(previous)
    if prior is not None and moment <= prior:
        moment = prior + timedelta(milliseconds=1)
    return _utc_text(moment)


def _new_write_id() -> str:
    """An opaque identifier that differs on every accepted write."""

    stamp = format(time.time_ns() & 0xFFFFFFFFFFFF, "012x")
    return WRITE_ID_PREFIX + stamp + secrets.token_hex(8)


def _read_metadata(target: Path, expected_key: str) -> Dict[str, Any]:
    """Tolerant read of the current persisted version (never raises).

    A missing, corrupt, unknown-version or differently bound file counts as "no
    current version" so an explicit first write can repair it; only a file
    carrying *this* project's binding becomes the CAS baseline.
    """

    info: Dict[str, Any] = {"savedAt": None, "revision": 0, "writeId": None}
    try:
        raw = target.read_bytes()
    except (FileNotFoundError, OSError):
        return info
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return info
    if not isinstance(parsed, Mapping):
        return info
    if parsed.get("format") != FORMAT or parsed.get("version") != VERSION:
        return info
    project = parsed.get("project")
    if not isinstance(project, Mapping) or project.get("key") != expected_key:
        return info
    saved_at = parsed.get("savedAt")
    if isinstance(saved_at, str) and _is_iso(saved_at):
        info["savedAt"] = saved_at
    revision = parsed.get("revision")
    if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0:
        info["revision"] = revision
    write_id = parsed.get("writeId")
    if isinstance(write_id, str) and _WRITE_ID.match(write_id):
        info["writeId"] = write_id
    return info


def _history_write_lock(target: Path) -> "_HistoryFileLock":
    return _HistoryFileLock(target.parent.parent / _LOCK_FILE)


class _HistoryFileLock:
    """Cross-process advisory lock around the read/CAS/write critical section.

    The in-process ``threading.RLock`` already serialises request threads; this
    lock additionally prevents two service processes from racing on the same
    project directory. It is released by the OS if the process dies.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: Optional[int] = None
        self._locked = False

    def __enter__(self) -> "_HistoryFileLock":
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            self._fd = None
            return self
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
            while True:
                try:
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                    self._locked = True
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise HistoryError(
                            "HISTORY_BUSY",
                            "history is being written by another process; retry.",
                            status=503) from None
                    time.sleep(0.02)
        else:  # pragma: no cover - exercised on POSIX CI only
            import fcntl

            fcntl.flock(self._fd, fcntl.LOCK_EX)
            self._locked = True
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self._fd is None:
            return
        if self._locked:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                else:  # pragma: no cover - exercised on POSIX CI only
                    import fcntl

                    fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            os.close(self._fd)
        except OSError:
            pass
        self._fd = None
        self._locked = False


def _is_iso(value: Any) -> bool:
    return isinstance(value, str) and re.match(
        r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$", value) is not None


def _safe_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID.match(value):
        raise HistoryError("HISTORY_INVALID", f"{field} must be a simple identifier.")
    return value


def _text(value: Any, field: str, limit: int = MAX_MESSAGE_CHARS) -> str:
    if not isinstance(value, str):
        raise HistoryError("HISTORY_INVALID", f"{field} must be a string.")
    if len(value) > limit:
        raise HistoryError("HISTORY_INVALID", f"{field} is longer than {limit} characters.")
    return value


def _optional_iso(value: Any, field: str) -> Optional[str]:
    if value is None:
        return None
    if not _is_iso(value):
        raise HistoryError("HISTORY_INVALID", f"{field} must be an ISO-8601 UTC timestamp.")
    return value


def _ensure_keys(record: Mapping[str, Any], allowed: Iterable[str], field: str) -> None:
    extra = set(record) - set(allowed)
    if extra:
        raise HistoryError(
            "HISTORY_INVALID",
            f"{field} has unsupported fields: {', '.join(sorted(extra))}.",
        )


def _usage(value: Any) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "usage must be an object.")
    _ensure_keys(value, _USAGE_KEYS, "usage")
    result: Dict[str, Any] = {}
    for key, item in value.items():
        if item is not None and (not isinstance(item, int) or isinstance(item, bool) or item < 0):
            raise HistoryError("HISTORY_INVALID", f"usage.{key} must be a non-negative integer.")
        result[key] = item
    return result


def _attachments(value: Any) -> List[Dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise HistoryError("HISTORY_INVALID", "attachments must be an array.")
    if len(value) > MAX_ATTACHMENTS:
        raise HistoryError("HISTORY_INVALID",
                           f"a message carries more than {MAX_ATTACHMENTS} attachments.")
    result: List[Dict[str, str]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise HistoryError("HISTORY_INVALID", "attachment must be an object.")
        _ensure_keys(item, ("kind", "name"), "attachment")
        kind = item.get("kind")
        if kind not in _ATTACHMENT_KINDS:
            raise HistoryError("HISTORY_INVALID", "attachment.kind is not image/audio.")
        result.append({"kind": kind, "name": _text(item.get("name"), "attachment.name", 200)})
    return result


def _message(value: Any) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "message must be an object.")
    _ensure_keys(value, _MESSAGE_KEYS, "message")
    role = value.get("role")
    if role not in _ROLES:
        raise HistoryError("HISTORY_INVALID", "message.role must be user or assistant.")
    status = value.get("status", "completed")
    if status not in ("completed", "cancelled", "failed"):
        # M3-01 user messages use "sent"; only settled exchanges are persisted.
        if status not in _MESSAGE_STATUS:
            raise HistoryError("HISTORY_INVALID", "message.status is not supported.")
        status = "completed"
    draft = value.get("draft")
    if draft is not None:
        if not isinstance(draft, Mapping):
            raise HistoryError("HISTORY_INVALID", "message.draft must be an object.")
        _ensure_keys(draft, _DRAFT_SUMMARY_KEYS, "message.draft")
        status = draft.get("status", "created")
        if status not in _DRAFT_STATUS:
            raise HistoryError("HISTORY_INVALID", "message.draft.status is not supported.")
        base = draft.get("baseGraphRevision")
        if base is not None and (not isinstance(base, int) or isinstance(base, bool) or base < 0):
            raise HistoryError("HISTORY_INVALID",
                               "message.draft.baseGraphRevision must be an integer.")
        draft = {
            "draftId": _safe_id(draft.get("draftId"), "message.draft.draftId"),
            "summary": _text(draft.get("summary", ""), "message.draft.summary", 2_000),
            "operationCount": draft.get("operationCount", 0),
            "baseGraphRevision": base,
            "status": status,
        }
        if not isinstance(draft["operationCount"], int) or isinstance(draft["operationCount"], bool) \
                or draft["operationCount"] < 0 or draft["operationCount"] > 128:
            raise HistoryError("HISTORY_INVALID",
                               "message.draft.operationCount is out of range.")
    result = {
        "id": _safe_id(value.get("id"), "message.id"),
        "role": role,
        "text": _text(value.get("text"), "message.text"),
        "createdAt": _optional_iso(value.get("createdAt"), "message.createdAt") or _now_iso(),
        "status": status,
        "runId": None if value.get("runId") is None
        else _safe_id(value.get("runId"), "message.runId"),
        "model": None if value.get("model") is None
        else _text(value.get("model"), "message.model", 200),
        "provider": None if value.get("provider") is None
        else _text(value.get("provider"), "message.provider", 200),
        "usage": _usage(value.get("usage")),
        "attachments": _attachments(value.get("attachments")),
        "draft": draft,
    }
    return result


def _conversation(value: Any) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "conversation must be an object.")
    _ensure_keys(value, _CONVERSATION_KEYS, "conversation")
    messages = value.get("messages")
    if not isinstance(messages, Sequence) or isinstance(messages, (str, bytes)):
        raise HistoryError("HISTORY_INVALID", "conversation.messages must be an array.")
    if len(messages) > MAX_MESSAGES:
        raise HistoryError("HISTORY_INVALID",
                           f"a conversation carries more than {MAX_MESSAGES} messages.")
    return {
        "id": _safe_id(value.get("id"), "conversation.id"),
        "title": _text(value.get("title", ""), "conversation.title", MAX_TITLE_CHARS),
        "createdAt": _optional_iso(value.get("createdAt"), "conversation.createdAt") or _now_iso(),
        "updatedAt": _optional_iso(value.get("updatedAt"), "conversation.updatedAt") or _now_iso(),
        "messages": [_message(item) for item in messages],
    }


def _run(value: Any) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "run must be an object.")
    _ensure_keys(value, _RUN_KEYS, "run")
    status = value.get("status")
    if status not in _RUN_STATUS:
        raise HistoryError("HISTORY_INVALID", "run.status is not supported.")
    result: Dict[str, Any] = {
        "runId": _safe_id(value.get("runId"), "run.runId"),
        "conversationId": _safe_id(value.get("conversationId"), "run.conversationId"),
        "status": status,
        "providerId": _text(value.get("providerId", ""), "run.providerId", 200),
        "model": _text(value.get("model", ""), "run.model", 200),
        "startedAt": _optional_iso(value.get("startedAt"), "run.startedAt") or _now_iso(),
        "finishedAt": _optional_iso(value.get("finishedAt"), "run.finishedAt"),
        "latencyMs": value.get("latencyMs"),
        "firstTokenMs": value.get("firstTokenMs"),
        "usage": _usage(value.get("usage")),
        "errorCode": None if value.get("errorCode") is None
        else _text(value.get("errorCode"), "run.errorCode", 120),
    }
    for key in ("latencyMs", "firstTokenMs"):
        item = result[key]
        if item is not None and (not isinstance(item, int) or isinstance(item, bool) or item < 0):
            raise HistoryError("HISTORY_INVALID", f"run.{key} must be a non-negative integer.")
    return result


# M3-04 added the two operations ``graph.apply`` already supported, so a saved
# draft may carry time behaviour and scheduled triggers. Older files never do.
_OPERATION_TYPES = ("node.add", "connection.add", "parameter.set",
                    "envelope.set", "timeline.add", "output.set")
# M3-05: iterative edits may remove structures the user explicitly asked to
# remove. These two operation types only ever appear in edit drafts.
_EDIT_OPERATION_TYPES = ("node.remove", "connection.remove")
_ALL_OPERATION_TYPES = _OPERATION_TYPES + _EDIT_OPERATION_TYPES


def _operations(value: Any, draft_id: str) -> List[Dict[str, Any]]:
    if not isinstance(value, list) or len(value) > 128:
        raise HistoryError("HISTORY_INVALID",
                           "draft.operations must be an array of at most 128 items.")
    result: List[Dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise HistoryError("HISTORY_INVALID", f"draft operation {index + 1} is not an object.")
        kind = item.get("type")
        if kind not in _ALL_OPERATION_TYPES:
            raise HistoryError("HISTORY_INVALID",
                               f"draft operation {index + 1} type is not allowed.")
        result.append(dict(item))
    encoded = json.dumps(result, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_CODE_BYTES:
        raise HistoryError("HISTORY_TOO_LARGE",
                           "draft.operations are larger than the allowed limit.", status=413)
    return result


def _reject_sensitive_keys(value: Any, path: str = "draft.execution") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            name = str(key).lower()
            if name in _SENSITIVE_KEY_NAMES:
                raise HistoryError(
                    "HISTORY_INVALID",
                    f"{path} must not persist the private field {key!r}.")
            _reject_sensitive_keys(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_sensitive_keys(item, f"{path}[{index}]")


def _execution(value: Any) -> Optional[Dict[str, Any]]:
    """Validate the optional M3-03 execution summary of a draft."""

    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "draft.execution must be an object.")
    _ensure_keys(value, _EXECUTION_KEYS, "draft.execution")
    _reject_sensitive_keys(value)
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _EXECUTION_MAX_BYTES:
        raise HistoryError("HISTORY_TOO_LARGE",
                           "draft.execution is larger than the allowed limit.",
                           status=413)
    mode = value.get("mode", "")
    if mode is not None and not isinstance(mode, str):
        raise HistoryError("HISTORY_INVALID", "draft.execution.mode must be a string.")
    isolation = value.get("isolation")
    if isolation is not None:
        if not isinstance(isolation, Mapping):
            raise HistoryError("HISTORY_INVALID",
                               "draft.execution.isolation must be an object.")
        if not isinstance(isolation.get("mode", ""), str):
            raise HistoryError("HISTORY_INVALID",
                               "draft.execution.isolation.mode must be a string.")
    attempts = value.get("attempts", [])
    if not isinstance(attempts, list) or len(attempts) > 4:
        raise HistoryError("HISTORY_INVALID",
                           "draft.execution.attempts must be a list of at most 4 items.")
    for index, item in enumerate(attempts):
        if not isinstance(item, Mapping):
            raise HistoryError("HISTORY_INVALID",
                               f"draft.execution.attempts[{index}] must be an object.")
    return dict(value)


def _draft(value: Any) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "draft must be an object.")
    _ensure_keys(value, _DRAFT_KEYS, "draft")
    status = value.get("status", "created")
    if status not in _DRAFT_STATUS:
        raise HistoryError("HISTORY_INVALID", "draft.status is not supported.")
    code = value.get("code")
    if code is not None:
        code = _text(code, "draft.code", MAX_CODE_BYTES)
    diagnostics = value.get("diagnostics") or []
    if not isinstance(diagnostics, list):
        raise HistoryError("HISTORY_INVALID", "draft.diagnostics must be an array.")
    for item in diagnostics:
        if not isinstance(item, Mapping):
            raise HistoryError("HISTORY_INVALID", "draft diagnostics must be objects.")
    base = value.get("baseGraphRevision")
    if base is not None and (not isinstance(base, int) or isinstance(base, bool) or base < 0):
        raise HistoryError("HISTORY_INVALID", "draft.baseGraphRevision must be an integer.")
    count = value.get("operationCount", 0)
    if not isinstance(count, int) or isinstance(count, bool) or count < 0 or count > 128:
        raise HistoryError("HISTORY_INVALID", "draft.operationCount is out of range.")
    instruction = value.get("instruction", "")
    if not isinstance(instruction, str):
        raise HistoryError("HISTORY_INVALID", "draft.instruction must be a string.")
    instruction = _text(instruction, "draft.instruction", 4_000)
    operations = _operations(value.get("operations", []),
                             str(value.get("draftId") or "draft"))
    draft_revision = value.get("draftGraphRevision")
    if draft_revision is not None and (
            not isinstance(draft_revision, int) or isinstance(draft_revision, bool)
            or draft_revision < 0):
        raise HistoryError("HISTORY_INVALID",
                           "draft.draftGraphRevision must be an integer.")
    model = value.get("model")
    provider = value.get("provider")
    if model is not None and not isinstance(model, str):
        raise HistoryError("HISTORY_INVALID", "draft.model must be a string.")
    if provider is not None and not isinstance(provider, str):
        raise HistoryError("HISTORY_INVALID", "draft.provider must be a string.")
    latency = value.get("latencyMs")
    if latency is not None and (
            not isinstance(latency, int) or isinstance(latency, bool) or latency < 0):
        raise HistoryError("HISTORY_INVALID", "draft.latencyMs must be a non-negative integer.")
    # M3-04: a client may hand back the whole server draft record, which carries
    # the plan and its mapping. Those live in ``plans[]``; the draft only keeps
    # the identifier so the two records can be joined without duplicating the
    # plan body in the same file.
    plan_id = value.get("planId")
    embedded_plan = value.get("plan")
    if isinstance(embedded_plan, Mapping) and isinstance(embedded_plan.get("planId"), str):
        plan_id = embedded_plan["planId"]
    if plan_id is not None and (not isinstance(plan_id, str)
                                or _SAFE_ID.match(plan_id) is None):
        raise HistoryError("HISTORY_INVALID", "draft.planId must be an identifier.")
    mode = value.get("mode", "create")
    if mode not in _DRAFT_MODES:
        raise HistoryError("HISTORY_INVALID", "draft.mode is not supported.")
    edit_id = value.get("editId")
    if edit_id is not None and (not isinstance(edit_id, str)
                                or _SAFE_ID.match(edit_id) is None):
        raise HistoryError("HISTORY_INVALID", "draft.editId must be an identifier.")
    return {
        "draftId": _safe_id(value.get("draftId"), "draft.draftId"),
        "conversationId": _safe_id(value.get("conversationId"), "draft.conversationId"),
        "baseGraphRevision": base,
        "status": status,
        "createdAt": _optional_iso(value.get("createdAt"), "draft.createdAt") or _now_iso(),
        "summary": _text(value.get("summary", ""), "draft.summary", 2_000),
        "operationCount": count,
        "code": code,
        "diagnostics": [dict(item) for item in diagnostics],
        "instruction": instruction,
        "operations": operations,
        "draftGraphRevision": draft_revision,
        "model": model,
        "provider": provider,
        "usage": _usage(value.get("usage")),
        "latencyMs": latency,
        "execution": _execution(value.get("execution")),
        "planId": plan_id,
        "mode": mode,
        "editId": edit_id,
    }


def _plan_record(value: Any) -> Dict[str, Any]:
    """Validate one saved SoundPlan record (M3-04).

    The plan body itself is stored as authored by the host; a *reader* must never
    re-run the model, so this only checks identity, the lifecycle status, and
    that nothing private is persisted. A plan whose ``schemaVersion`` we do not
    know is kept read-only (``unsupported-version``) instead of being dropped, so
    an old project still opens and the UI can show why it cannot be applied.
    """

    if not isinstance(value, Mapping):
        raise HistoryError("HISTORY_INVALID", "plan record must be an object.")
    _ensure_keys(value, _PLAN_RECORD_KEYS, "plan")
    plan = value.get("plan")
    if not isinstance(plan, Mapping):
        raise HistoryError("HISTORY_INVALID", "plan.plan must be an object.")
    _reject_sensitive_keys(plan, "plan.plan")
    plan_id = plan.get("planId")
    if not isinstance(plan_id, str) or _SAFE_ID.match(plan_id) is None:
        raise HistoryError("HISTORY_INVALID", "plan.planId must be an identifier.")
    version = plan.get("schemaVersion")
    if not isinstance(version, str) or version == "":
        raise HistoryError("HISTORY_INVALID",
                           "plan.schemaVersion must be a non-empty string.")
    layers = plan.get("layers")
    if not isinstance(layers, Sequence) or isinstance(layers, (str, bytes)):
        raise HistoryError("HISTORY_INVALID", "plan.layers must be an array.")
    if len(layers) > 8:
        raise HistoryError("HISTORY_INVALID", "plan.layers exceeds 8 entries.")
    status = value.get("status", plan.get("status", "validated"))
    if status not in _PLAN_STATUS:
        raise HistoryError("HISTORY_INVALID", "plan.status is not supported.")
    mapping = value.get("mapping")
    if mapping is not None:
        if not isinstance(mapping, Mapping):
            raise HistoryError("HISTORY_INVALID", "plan.mapping must be an object.")
        _reject_sensitive_keys(mapping, "plan.mapping")
    draft_id = value.get("draftId")
    if draft_id is not None and (not isinstance(draft_id, str)
                                 or _SAFE_ID.match(draft_id) is None):
        raise HistoryError("HISTORY_INVALID", "plan.draftId must be an identifier.")
    applied = value.get("appliedRevision")
    if applied is not None and (not isinstance(applied, int)
                                or isinstance(applied, bool) or applied < 0):
        raise HistoryError("HISTORY_INVALID",
                           "plan.appliedRevision must be a non-negative integer.")
    record = {
        "planId": plan_id,
        "plan": dict(plan),
        "mapping": None if mapping is None else dict(mapping),
        "draftId": draft_id,
        "status": status,
        "createdAt": _optional_iso(value.get("createdAt"), "plan.createdAt")
        or _optional_iso(plan.get("createdAt"), "plan.plan.createdAt") or _now_iso(),
        "updatedAt": _optional_iso(value.get("updatedAt"), "plan.updatedAt") or _now_iso(),
        "appliedRevision": applied,
        "appliedAt": _optional_iso(value.get("appliedAt"), "plan.appliedAt"),
        "conversationId": None if value.get("conversationId") is None
        else _safe_id(value.get("conversationId"), "plan.conversationId"),
    }
    encoded = json.dumps(record, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_PLAN_RECORD_BYTES:
        raise HistoryError(
            "HISTORY_TOO_LARGE",
            f"one plan record is larger than {MAX_PLAN_RECORD_BYTES} bytes.",
            status=413)
    return record


def validate_bundle(bundle: Any, *, project_path: str,
                    graph_id: Optional[str] = None,
                    file_sha256: Optional[str] = None) -> Dict[str, Any]:
    """Return the canonical, validated bundle or raise ``HistoryError``.

    The binding is always rebuilt from ``project_path``: a client cannot point a
    session's history at another project by editing ``project.key``/``path``.
    """

    if not isinstance(bundle, Mapping):
        raise HistoryError("HISTORY_INVALID", "history bundle must be an object.")
    _ensure_keys(bundle, _BUNDLE_KEYS, "history")
    if bundle.get("format") != FORMAT:
        raise HistoryError("HISTORY_INVALID", "history.format is not anae-project-history.")
    if bundle.get("version") != VERSION:
        raise HistoryError("HISTORY_UNSUPPORTED_VERSION",
                           f"history.version must be {VERSION}.", status=409)

    canonical = canonical_project_path(project_path)
    key = project_key(canonical)
    project = bundle.get("project")
    if not isinstance(project, Mapping):
        raise HistoryError("HISTORY_INVALID", "history.project must be an object.")
    _ensure_keys(project, _PROJECT_KEYS, "project")
    supplied_key = project.get("key")
    if supplied_key is not None and not isinstance(supplied_key, str):
        raise HistoryError("HISTORY_INVALID", "project.key must be a string.")
    if isinstance(supplied_key, str) and supplied_key and supplied_key != key:
        raise HistoryError("HISTORY_MISMATCH",
                           "history bundle belongs to a different project key.", status=409)
    supplied_path = project.get("path")
    if supplied_path is not None and not isinstance(supplied_path, str):
        raise HistoryError("HISTORY_INVALID", "project.path must be a string.")
    if isinstance(supplied_path, str) and supplied_path:
        # Absolute paths are the real binding: a stale bundle from project A must
        # never be written to project B's session. Relative paths are advisory
        # (the server always resolves against this session's directory).
        try:
            absolute = Path(supplied_path).is_absolute()
        except OSError:
            absolute = False
        if absolute and canonical_project_path(supplied_path) != canonical:
            raise HistoryError("HISTORY_MISMATCH",
                               "history bundle belongs to a different project path.",
                               status=409)
    supplied_graph = project.get("graphId")
    if graph_id is not None and supplied_graph not in (None, graph_id):
        raise HistoryError("HISTORY_MISMATCH",
                           "history belongs to a different SoundGraph.", status=409)

    conversations = bundle.get("conversations", [])
    runs = bundle.get("runs", [])
    drafts = bundle.get("drafts", [])
    plans = bundle.get("plans", [])
    edits = bundle.get("edits", [])
    checkpoints = bundle.get("checkpoints", [])
    for name, items, limit in (
        ("conversations", conversations, MAX_CONVERSATIONS),
        ("runs", runs, MAX_RUNS),
        ("drafts", drafts, MAX_DRAFTS),
        ("plans", plans, MAX_PLANS),
        ("edits", edits, MAX_EDITS),
        ("checkpoints", checkpoints, 100),
    ):
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            raise HistoryError("HISTORY_INVALID", f"history.{name} must be an array.")
        if len(items) > limit:
            raise HistoryError("HISTORY_INVALID",
                               f"history.{name} exceeds {limit} entries.")
    for checkpoint in checkpoints:
        if not isinstance(checkpoint, Mapping):
            raise HistoryError("HISTORY_INVALID", "checkpoints must be objects.")

    revision = bundle.get(REVISION_KEY, 0)
    if revision is None:
        revision = 0
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise HistoryError("HISTORY_INVALID",
                           "history.revision must be a non-negative integer.")
    write_id = bundle.get(WRITE_ID_KEY)
    if write_id is not None:
        if not isinstance(write_id, str) or _WRITE_ID.match(write_id) is None:
            raise HistoryError("HISTORY_INVALID", "history.writeId is not a valid write id.")

    result = {
        "format": FORMAT,
        "version": VERSION,
        "project": {
            "key": key,
            "path": canonical,
            "fileName": Path(canonical).name,
            "graphId": graph_id if graph_id is not None else (
                None if project.get("graphId") is None
                else _text(project.get("graphId"), "project.graphId", 128)),
            "createdAt": _optional_iso(project.get("createdAt"), "project.createdAt")
            or _now_iso(),
            "fileSha256": file_sha256,
        },
        "savedAt": _optional_iso(bundle.get("savedAt"), "history.savedAt") or _now_iso(),
        REVISION_KEY: revision,
        WRITE_ID_KEY: write_id,
        "conversations": [_conversation(item) for item in conversations],
        "runs": [_run(item) for item in runs],
        "drafts": [_draft(item) for item in drafts],
        "plans": [_plan_record(item) for item in plans],
        "edits": [_edit_record(item) for item in edits],
        "checkpoints": [dict(item) for item in checkpoints],
    }
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_FILE_BYTES:
        raise HistoryError("HISTORY_TOO_LARGE",
                           f"history is larger than {MAX_FILE_BYTES} bytes.", status=413)
    return result


def empty_bundle(project_path: str, graph_id: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical_project_path(project_path)
    return {
        "format": FORMAT,
        "version": VERSION,
        "project": {
            "key": project_key(canonical),
            "path": canonical,
            "fileName": Path(canonical).name,
            "graphId": graph_id,
            "createdAt": _now_iso(),
            "fileSha256": None,
        },
        "savedAt": _now_iso(),
        REVISION_KEY: 0,
        WRITE_ID_KEY: None,
        "conversations": [],
        "runs": [],
        "drafts": [],
        "plans": [],
        "edits": [],
        "checkpoints": [],
    }


def _status(state: str, message: str, bundle: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    return {
        "state": state,
        "message": message,
        "savedAt": None if bundle is None else bundle.get("savedAt"),
        "versionId": None if bundle is None else bundle.get(WRITE_ID_KEY),
        "revision": 0 if bundle is None else bundle.get(REVISION_KEY, 0),
    }


def load_history(project_path: str,
                 graph_id: Optional[str] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Read a project's history.

    Returns ``(bundle, status)`` where status is ``{"state": "ok"|"missing"|
    "invalid"|"mismatch", "message": str, "savedAt": str|None}``. Any problem is
    reported as an empty history so a project always opens; the history file is
    never modified here.
    """

    canonical = canonical_project_path(project_path)
    empty = empty_bundle(canonical, graph_id)
    target = history_file(canonical)
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return empty, _status("missing", "no saved history")
    except OSError as error:
        return empty, _status("invalid", f"history could not be read: {error}")
    if len(raw) > MAX_FILE_BYTES:
        return empty, _status("invalid", "history file is too large")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return empty, _status("invalid", "history file is not valid JSON")
    if not isinstance(parsed, Mapping):
        return empty, _status("invalid", "history file is not an object")
    if parsed.get("version") != VERSION:
        return empty, _status(
            "invalid", f"history version {parsed.get('version')!r} is not supported")
    project = parsed.get("project")
    if not isinstance(project, Mapping):
        return empty, _status("invalid", "history has no project binding")
    stored_key = project.get("key")
    stored_path = project.get("path")
    if stored_key != project_key(canonical) or (
            stored_path is not None
            and canonical_project_path(stored_path) != canonical):
        return empty, _status("mismatch", "history belongs to a different project")
    if graph_id is not None and project.get("graphId") not in (None, graph_id):
        return empty, _status("mismatch", "history belongs to a different SoundGraph")
    stored_sha = project.get("fileSha256")
    current_sha = _file_sha256(canonical)
    if isinstance(stored_sha, str) and current_sha is not None and stored_sha != current_sha:
        return empty, _status(
            "mismatch", "the project file changed outside Studio")
    try:
        bundle = validate_bundle(parsed, project_path=canonical, graph_id=graph_id,
                                 file_sha256=current_sha)
    except HistoryError as error:
        return empty, _status("invalid", error.message)
    return bundle, _status(
        "ok", f"restored {len(bundle['conversations'])} conversation(s)", bundle)


def _atomic_write(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=".history-", suffix=".tmp",
                                         dir=str(target.parent))
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _file_sha256(path: str) -> Optional[str]:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def write_history(project_path: str, graph_id: str, bundle: Mapping[str, Any],
                  *, expected_saved_at: Any = _UNSET,
                  expected_version_id: Any = _UNSET) -> Dict[str, Any]:
    """Validate and atomically write a bundle. The project file is never touched.

    Concurrency is decided by a persisted write version, not by ``savedAt``:

    * ``expected_version_id`` is the ``writeId`` returned by the last read or
      write. ``None`` means "expect no history yet"; any other value must equal
      the file's current ``writeId``.
    * ``expected_saved_at`` is the legacy CAS used by old clients. An explicit
      ``None`` means "expect no history"; a timestamp must equal the current
      one exactly.
    * Passing neither is the server-side explicit rebind path (first write,
      history repair, save-as copy). It is never what the Studio save flow uses
      once it has a version.

    The version is computed, compared, validated and written inside one
    critical section (in-process lock + cross-process advisory file lock), so
    two saves can never both pass the check and one cannot overwrite the other.
    """

    canonical = canonical_project_path(project_path)
    try:
        canonical_path = Path(canonical)
        if not canonical_path.parent.exists():
            raise HistoryError("HISTORY_UNAVAILABLE",
                               "the project directory does not exist.", status=503)
    except OSError as error:
        raise HistoryError("HISTORY_UNAVAILABLE",
                           f"the project directory is unavailable: {error}", status=503) from None
    file_sha = _file_sha256(canonical)
    if file_sha is None:
        raise HistoryError("HISTORY_UNAVAILABLE",
                           "the project file is not readable.", status=503)
    target = history_file(canonical)
    with _LOCK, _history_write_lock(target):
        current = _read_metadata(target, project_key(canonical))
        current_saved_at: Optional[str] = current["savedAt"]
        current_version_id: Optional[str] = current["writeId"]
        if expected_version_id is not _UNSET:
            if expected_version_id is not None and not isinstance(expected_version_id, str):
                raise HistoryError("HISTORY_INVALID",
                                   "expectedVersionId must be a string or null.")
            if (expected_version_id or None) != (current_version_id or None):
                raise HistoryError(
                    "HISTORY_CONFLICT",
                    "history changed since it was loaded; reload before saving again.",
                    status=409)
        elif expected_saved_at is not _UNSET:
            if expected_saved_at is not None and not isinstance(expected_saved_at, str):
                raise HistoryError("HISTORY_INVALID",
                                   "expectedSavedAt must be a string or null.")
            if (expected_saved_at or None) != (current_saved_at or None):
                raise HistoryError(
                    "HISTORY_CONFLICT",
                    "history changed since it was loaded; reload before saving again.",
                    status=409)
        revision = int(current["revision"] or 0) + 1
        write_id = _new_write_id()
        saved_at = _next_saved_at(current_saved_at)
        candidate = dict(bundle)
        candidate["savedAt"] = saved_at
        candidate[REVISION_KEY] = revision
        candidate[WRITE_ID_KEY] = write_id
        validated = validate_bundle(candidate, project_path=canonical, graph_id=graph_id,
                                    file_sha256=file_sha)
        payload = json.dumps(validated, ensure_ascii=False, indent=2,
                             sort_keys=False).encode("utf-8")
        try:
            _atomic_write(target, payload)
        except OSError as error:
            raise HistoryError("HISTORY_WRITE_FAILED",
                               f"history could not be written: {error}", status=503) from None
    return {"savedAt": validated["savedAt"], "versionId": write_id,
            "revision": revision, "path": str(target),
            "projectKey": validated["project"]["key"],
            "bytes": len(payload),
            "conversations": len(validated["conversations"]),
            "drafts": len(validated["drafts"]),
            "plans": len(validated["plans"]),
            "edits": len(validated["edits"]),
            "runs": len(validated["runs"])}


def clear_history(project_path: str) -> Dict[str, Any]:
    """Remove only this project's history file/directory. Never recurses beyond it."""

    canonical = canonical_project_path(project_path)
    target = history_file(canonical)
    removed = False
    cleared: Dict[str, Any] = {"removed": False, "clearedVersionId": None,
                               "clearedRevision": 0, "clearedAt": _now_iso()}
    with _LOCK, _history_write_lock(target):
        current = _read_metadata(target, project_key(canonical))
        cleared["clearedVersionId"] = current["writeId"]
        cleared["clearedRevision"] = current["revision"]
        try:
            target.unlink()
            removed = True
        except FileNotFoundError:
            removed = False
        except OSError as error:
            raise HistoryError("HISTORY_WRITE_FAILED",
                               f"history could not be cleared: {error}", status=503) from None
        directory = target.parent
        try:
            for candidate in (directory, directory.parent):
                candidate.rmdir()
        except OSError:
            pass
    cleared["removed"] = removed
    return cleared


def copy_history(source_path: str, target_path: str, graph_id: Optional[str] = None
                 ) -> Dict[str, Any]:
    """Copy one project's history to a new project identity (save as)."""

    source = canonical_project_path(source_path)
    target = canonical_project_path(target_path)
    if source == target:
        return {"copied": False, "reason": "same path"}
    # Read with the source's own binding; the target may legitimately carry a
    # different graph id after a save-as.
    bundle, status = load_history(source)
    if status["state"] != "ok":
        return {"copied": False, "reason": status["state"]}
    if graph_id is None:
        graph_id = bundle["project"].get("graphId") or ""
    rebound = dict(bundle)
    rebound["project"] = {
        "key": project_key(target),
        "path": target,
        "fileName": Path(target).name,
        "graphId": graph_id or None,
        "createdAt": bundle["project"].get("createdAt") or _now_iso(),
    }
    return {"copied": True, **write_history(target, graph_id or "", rebound)}


def snapshot_for_api(project_path: str, graph_id: Optional[str] = None) -> Dict[str, Any]:
    """The JSON shape returned by ``GET /projects/{id}/history``."""

    bundle, status = load_history(project_path, graph_id)
    return {"bundle": bundle, "status": status}


def history_metadata(project_path: str) -> Dict[str, Any]:
    """Version metadata for a project history, tolerant like ``load_history``.

    Used by the project save response so Studio can immediately address the
    history of the *new* project identity (first save, save-as) without a second
    round trip and without guessing a version.
    """

    canonical = canonical_project_path(project_path)
    target = history_file(canonical)
    key = project_key(canonical)
    result: Dict[str, Any] = {
        "state": "missing",
        "projectKey": key,
        "path": str(target),
        "savedAt": None,
        "versionId": None,
        "revision": 0,
    }
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return result
    except OSError:
        result["state"] = "invalid"
        return result
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        result["state"] = "invalid"
        return result
    if not isinstance(parsed, Mapping) or parsed.get("version") != VERSION:
        result["state"] = "invalid"
        return result
    project = parsed.get("project")
    if not isinstance(project, Mapping) or project.get("key") != key:
        result["state"] = "mismatch"
        return result
    saved_at = parsed.get("savedAt")
    revision = parsed.get("revision")
    write_id = parsed.get("writeId")
    result.update({
        "state": "ok",
        "savedAt": saved_at if isinstance(saved_at, str) else None,
        "versionId": write_id if isinstance(write_id, str) and _WRITE_ID.match(write_id) else None,
        "revision": revision if isinstance(revision, int) and not isinstance(revision, bool)
        and revision >= 0 else 0,
    })
    return result


def file_sha256(project_path: str) -> Optional[str]:
    """Public read of the project file fingerprint used by the history binding."""

    return _file_sha256(canonical_project_path(project_path))


def history_binding(project_path: str,
                    graph_id: Optional[str] = None) -> Dict[str, Any]:
    """Cheap binding metadata, including the file SHA stored in history.

    Unlike ``snapshot_for_api`` this never validates the whole bundle and never
    reports a mismatch just because the project file changed: it returns the
    *stored* fingerprint so the save endpoint can decide whether a project write
    was its own trusted save (old SHA matches) or an external replacement.
    """

    canonical = canonical_project_path(project_path)
    target = history_file(canonical)
    key = project_key(canonical)
    result: Dict[str, Any] = {
        "state": "missing",
        "projectKey": key,
        "path": str(target),
        "savedAt": None,
        "versionId": None,
        "revision": 0,
        "fileSha256": None,
        "graphId": None,
    }
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return result
    except OSError:
        result["state"] = "invalid"
        return result
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        result["state"] = "invalid"
        return result
    if not isinstance(parsed, Mapping) or parsed.get("version") != VERSION:
        result["state"] = "invalid"
        return result
    project = parsed.get("project")
    if not isinstance(project, Mapping) or project.get("key") != key:
        result["state"] = "mismatch"
        return result
    stored_path = project.get("path")
    if isinstance(stored_path, str) and stored_path:
        try:
            if canonical_project_path(stored_path) != canonical:
                result["state"] = "mismatch"
                return result
        except OSError:
            result["state"] = "mismatch"
            return result
    stored_graph = project.get("graphId")
    if graph_id is not None and stored_graph not in (None, graph_id):
        result["state"] = "mismatch"
        return result
    saved_at = parsed.get("savedAt")
    revision = parsed.get("revision")
    write_id = parsed.get("writeId")
    stored_sha = project.get("fileSha256")
    result.update({
        "state": "ok",
        "savedAt": saved_at if isinstance(saved_at, str) else None,
        "versionId": write_id if isinstance(write_id, str) and _WRITE_ID.match(write_id) else None,
        "revision": revision if isinstance(revision, int) and not isinstance(revision, bool)
        and revision >= 0 else 0,
        "fileSha256": stored_sha if isinstance(stored_sha, str) else None,
        "graphId": stored_graph if isinstance(stored_graph, str) else None,
    })
    return result
