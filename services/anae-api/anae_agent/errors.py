"""Public agent error codes and their HTTP mapping.

The agent API reuses the service envelope (``{"ok": false, "error": {...}}``)
but has its own error vocabulary: provider failures are not SoundGraph failures,
and mapping a 429 to ``INVALID_SCHEMA`` would lose the only fact the UI needs.
Codes are stable; the JSON shape is frozen in
``docs/contracts/agent-model-provider.md``.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

#: Public code -> (HTTP status, default retryable flag).
ERROR_STATUS: Dict[str, int] = {
    "INVALID_REQUEST": 422,
    "URL_NOT_ALLOWED": 422,
    "PROVIDER_NOT_CONFIGURED": 422,
    "API_KEY_MISSING": 422,
    "API_KEY_INVALID": 401,
    "MODEL_NOT_FOUND": 404,
    "PROFILE_NOT_FOUND": 404,
    "CONVERSATION_NOT_FOUND": 404,
    "RUN_NOT_FOUND": 404,
    "RUN_ACTIVE": 409,
    "CREDENTIAL_STORAGE_UNAVAILABLE": 409,
    "PROVIDER_UNREACHABLE": 502,
    "CONNECT_TIMEOUT": 504,
    "READ_TIMEOUT": 504,
    "RATE_LIMITED": 429,
    "PROVIDER_ERROR": 502,
    # M3-05b: the provider completed but produced no usable assistant text
    # (reasoning-only or truncated before any content).
    "EMPTY_CONTENT": 502,
    "CONTEXT_LENGTH_EXCEEDED": 422,
    "UNSUPPORTED_CAPABILITY": 422,
    "INVALID_RESPONSE": 502,
    "STREAM_INTERRUPTED": 502,
    "CANCELLED": 408,
    "INTERNAL": 500,
}

#: Codes a caller may retry without changing the request.
RETRYABLE = frozenset({
    "PROVIDER_UNREACHABLE", "CONNECT_TIMEOUT", "READ_TIMEOUT", "RATE_LIMITED",
    "PROVIDER_ERROR", "STREAM_INTERRUPTED", "EMPTY_CONTENT",
})


class AgentError(Exception):
    """One public agent failure.

    ``message`` is user-facing and must not contain a key or a provider echo of
    one. ``detail`` is a short sanitised diagnostic for logs and developers; it
    never carries headers, request bodies or credentials.
    """

    def __init__(self, code: str, message: str, *, detail: Optional[str] = None,
                 retryable: Optional[bool] = None,
                 status: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code if code in ERROR_STATUS else "INTERNAL"
        self.message = message
        self.detail = detail
        self.retryable = (self.code in RETRYABLE) if retryable is None else bool(retryable)
        self.status = status if status is not None else ERROR_STATUS[self.code]

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.detail:
            payload["detail"] = self.detail
        return payload


def agent_error(code: str, message: str, **kwargs: Any) -> AgentError:
    return AgentError(code, message, **kwargs)
