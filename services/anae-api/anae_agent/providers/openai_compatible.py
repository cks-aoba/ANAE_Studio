"""OpenAI Chat Completions compatible adapter (cloud and local services).

One adapter covers OpenAI, DeepSeek, Qwen/DashScope compatible mode,
OpenRouter, Ollama, LM Studio and any other service that speaks the documented
``POST {base}/chat/completions`` protocol. The adapter never parses a vendor
specific shape outside ``choices``/``usage``; a service that answers something
else is reported as ``INVALID_RESPONSE`` instead of being guessed at.

Safety rules implemented here:

- the API key is attached only to the normalised target and only as an
  ``Authorization`` header; redirects are refused so a credential cannot be
  forwarded to another host;
- request parameters are sent only when the caller explicitly set them;
- provider-supplied reasoning is kept separate from the answer;
- a stream that ends without ``[DONE]`` or a finish reason is
  ``STREAM_INTERRUPTED``; there is no automatic retry that could bill twice;
- cancellation closes the in-flight HTTP response and raises ``CANCELLED``.
"""

from __future__ import annotations

import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from ..contracts import (
    ChatMessage,
    ConnectionTest,
    FinishReason,
    ModelCapabilities,
    ModelInfo,
    ModelRequest,
    ModelResponse,
    ModelUsage,
    StreamEvent,
)
from ..errors import AgentError
from ..urls import canonical_base_url, endpoint, validate_target
from .base import StreamCallback

DEFAULT_TIMEOUT_MS = 120_000
TEST_TIMEOUT_MS = 30_000
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_STREAM_BYTES = 16 * 1024 * 1024
USER_AGENT = "ANAE-Studio/1 (M3-01 model provider)"

_FINISH_REASONS = {
    "stop": "stop", "length": "length", "content_filter": "content_filter",
    "tool_calls": "tool_calls", "function_call": "tool_calls",
}

#: Presets whose Chat Completions endpoint documents ``response_format``.
#: The host only *asks* for JSON mode for structured stages; a preset that is
#: not listed here simply receives no such field (the prompt still demands JSON
#: and the host still validates the parsed body).
JSON_MODE_PRESETS = frozenset({"openai", "qwen", "qwen-beijing", "deepseek"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: the credential target must stay fixed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class OpenAICompatibleProvider:
    provider_id = "openai-compatible"

    def __init__(self, *, base_url: str, api_key: str = "", kind: str = "cloud",
                 model: str = "", timeout_ms: int = DEFAULT_TIMEOUT_MS,
                 preset: str = "", thinking: Optional[bool] = None) -> None:
        self.base_url = canonical_base_url(base_url)
        validate_target(kind, self.base_url)
        self.kind = kind
        self.preset = preset
        self.thinking = thinking
        self._json_mode = preset in JSON_MODE_PRESETS
        self._api_key = api_key or ""
        self.model = model or ""
        self._timeout_ms = max(1000, min(600_000, int(timeout_ms or DEFAULT_TIMEOUT_MS)))
        self._opener = urllib.request.build_opener(_NoRedirect())
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._active: Optional[Any] = None

    # -- interface -------------------------------------------------------

    def get_capabilities(self) -> ModelCapabilities:
        return ModelCapabilities(
            streaming=True,
            tools=False,
            json_mode=self._json_mode,
            usage_reporting=True,
            model_listing=True,
            reasoning=True,
            max_context_tokens=None,
            supported_parameters=("temperature", "top_p", "max_tokens"),
        )

    def list_models(self) -> List[ModelInfo]:
        started = time.monotonic()
        request = urllib.request.Request(endpoint(self.base_url, "models"), method="GET",
                                         headers=self._headers(require_key=self._api_key != ""))
        response = self._open(request, min(30.0, self._timeout_ms / 1000),
                              "GET /models")
        try:
            raw = self._read_limited(response, MAX_JSON_BYTES)
        finally:
            self._close(response)
        body = self._decode_json(raw)
        if not isinstance(body, dict):
            raise AgentError("INVALID_RESPONSE", "模型列表响应格式不正确。",
                             detail=f"elapsed={int((time.monotonic() - started) * 1000)}ms")
        data = body.get("data")
        if not isinstance(data, list):
            raise AgentError("INVALID_RESPONSE", "模型列表响应缺少 data 数组。")
        models: List[ModelInfo] = []
        seen = set()
        for item in data:
            if not isinstance(item, dict):
                continue
            model_id = item.get("id")
            if not isinstance(model_id, str) or not model_id or model_id in seen:
                continue
            seen.add(model_id)
            context = item.get("context_length") or item.get("context_window")
            models.append(ModelInfo(
                id=model_id,
                owned_by=item.get("owned_by") if isinstance(item.get("owned_by"), str) else None,
                context_tokens=int(context) if isinstance(context, (int, float)) else None,
            ))
        return models

    def test_connection(self) -> ConnectionTest:
        started = time.monotonic()
        try:
            # Do not force max_tokens or temperature on connection probes:
            # reasoning/thinking models (Gemini thinking, OpenAI o-series,
            # DeepSeek-R1, etc.) either consume a tiny max_tokens budget on
            # hidden thoughts before emitting any visible content or reject
            # temperature=0 / deprecated max_tokens outright.
            response = self.generate(ModelRequest(
                model=self.model,
                messages=[ChatMessage("user", "Reply with OK.")],
                timeout_ms=min(TEST_TIMEOUT_MS, self._timeout_ms),
            ))
        except AgentError as error:
            return ConnectionTest(
                ok=False,
                message=error.message,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail=error.detail,
            )
        return ConnectionTest(
            ok=True,
            message="连接成功，模型已返回响应。",
            model=response.model or self.model,
            latency_ms=response.latency_ms,
        )

    def generate(self, request: ModelRequest, *, preview_wav=None) -> ModelResponse:
        self._begin()
        if request.tools:
            raise AgentError("UNSUPPORTED_CAPABILITY",
                             "本阶段不支持工具调用（tool calling）。")
        payload = self._payload(request, stream=False)
        if preview_wav:
            from ..omni import attach
            attach(payload, preview_wav)
        started = time.monotonic()
        try:
            response = self._open(self._chat_request(payload),
                                  self._effective_timeout(request) / 1000,
                                  "POST /chat/completions")
            self._track(response)
            try:
                raw = self._read_limited(response, MAX_JSON_BYTES)
            finally:
                self._untrack(response)
                self._close(response)
            if self._cancel.is_set():
                raise AgentError("CANCELLED", "已停止生成。")
            body = self._decode_json(raw)
            if not isinstance(body, dict):
                raise AgentError("INVALID_RESPONSE", "模型响应不是 JSON 对象。")
            self._raise_body_error(body)
            choice = self._first_choice(body)
            message = choice.get("message") if isinstance(choice, dict) else None
            content = self._content_text(
                message.get("content") if isinstance(message, dict) else None)
            reasoning = self._reasoning_text(message) if isinstance(message, dict) else ""
            finish = self._finish_reason(choice.get("finish_reason") if isinstance(choice, dict) else None)
            if (content is None or content.strip() == "") and finish == "length":
                raise AgentError(
                    "EMPTY_CONTENT",
                    "模型在输出正文前达到输出长度上限（finish_reason=length），"
                    "token 可能消耗在内部思考过程；请关闭深度思考或增大输出上限。",
                    detail=("finish_reason=length;empty_content;"
                            f"reasoning_chars={len(reasoning)};"
                            f"completion_tokens={None if body.get('usage') is None else body['usage'].get('completion_tokens')}"),
                )
            if content is None or content.strip() == "":
                if reasoning:
                    raise AgentError(
                        "EMPTY_CONTENT",
                        "模型只返回了思考过程，没有可用于声音设计的正式回答正文。"
                        "重试时建议关闭深度思考，或检查该模型的服务端配置。",
                        detail=("finish_reason=" + str(finish) + ";content=empty;"
                                f"reasoning_chars={len(reasoning)}"),
                    )
                raise AgentError(
                    "INVALID_RESPONSE",
                    "模型响应没有 assistant content（正文为空）。",
                    detail=f"finish_reason={finish};content={type(content).__name__}",
                )
            usage = self._usage(body.get("usage"))
            return ModelResponse(
                model=str(body.get("model") or request.model),
                content=content or "",
                finish_reason=finish,
                usage=usage,
                latency_ms=int((time.monotonic() - started) * 1000),
                first_token_ms=None,
                provider=self.provider_id,
                reasoning=reasoning,
            )
        except AgentError:
            raise
        except (TimeoutError, socket.timeout):
            raise AgentError("READ_TIMEOUT", "读取模型响应超时，请检查网络或服务状态。")
        except (ConnectionError, OSError) as error:
            raise AgentError("PROVIDER_UNREACHABLE",
                             "读取模型响应时连接中断，请稍后重试。",
                             detail=type(error).__name__)
        finally:
            self._end()

    def stream(self, request: ModelRequest, on_event: StreamCallback) -> ModelResponse:
        self._begin()
        if request.tools:
            raise AgentError("UNSUPPORTED_CAPABILITY",
                             "本阶段不支持工具调用（tool calling）。")
        payload = self._payload(request, stream=True)
        started = time.monotonic()
        timeout = self._effective_timeout(request) / 1000
        response = self._open(self._chat_request(payload), timeout,
                              "POST /chat/completions")
        self._track(response)
        content_parts: List[str] = []
        reasoning_parts: List[str] = []
        usage: Optional[ModelUsage] = None
        model = request.model
        finish: Optional[FinishReason] = None
        done = False
        first_token_ms: Optional[int] = None
        bytes_read = 0
        try:
            content_type = (response.headers.get("content-type") or "").lower()
            if "text/event-stream" not in content_type:
                # A service that ignores stream=true still has to be usable.
                raw = self._read_limited(response, MAX_JSON_BYTES)
                body = self._decode_json(raw)
                self._raise_body_error(body)
                choice = self._first_choice(body) if isinstance(body, dict) else {}
                message = choice.get("message") if isinstance(choice, dict) else None
                text = self._content_text(
                    message.get("content") if isinstance(message, dict) else None)
                reasoning = self._reasoning_text(message) if isinstance(message, dict) else ""
                finish = self._finish_reason(choice.get("finish_reason") if isinstance(choice, dict) else None)
                if (text is None or text == "") and reasoning == "" and finish == "length":
                    raise AgentError(
                        "INVALID_RESPONSE",
                        "模型在输出正文前达到输出长度上限（finish_reason=length），可能将 token 消耗在内部思考过程，请调大输出上限或关闭深度思考。",
                        detail="finish_reason=length;empty_content",
                    )
                if text is None and reasoning == "":
                    raise AgentError("INVALID_RESPONSE", "模型响应缺少 assistant content。")
                on_event(StreamEvent("start", model=str(body.get("model") or request.model)
                                     if isinstance(body, dict) else request.model))
                if reasoning:
                    on_event(StreamEvent("reasoning", text=reasoning))
                on_event(StreamEvent("delta", text=text or ""))
                usage = self._usage(body.get("usage")) if isinstance(body, dict) else None
                if usage is not None:
                    on_event(StreamEvent("usage", usage=usage))
                first_token_ms = int((time.monotonic() - started) * 1000)
                on_event(StreamEvent("end", model=model, finish_reason=finish, usage=usage))
                return ModelResponse(model=model, content=text or "", finish_reason=finish,
                                     usage=usage,
                                     latency_ms=int((time.monotonic() - started) * 1000),
                                     first_token_ms=first_token_ms, provider=self.provider_id,
                                     reasoning=reasoning)

            on_event(StreamEvent("start", model=model))
            while True:
                if self._cancel.is_set():
                    raise AgentError("CANCELLED", "已停止生成。")
                try:
                    line = response.readline()
                except (TimeoutError, socket.timeout):
                    raise AgentError("READ_TIMEOUT",
                                     "等待模型流式响应的间隔超时，生成已中止。")
                except (ConnectionError, OSError, ValueError) as error:
                    if self._cancel.is_set():
                        # Cancelling closes the response from another thread; the
                        # resulting read error is the expected cancellation path.
                        raise AgentError("CANCELLED", "已停止生成。") from None
                    raise AgentError("STREAM_INTERRUPTED",
                                     "流式响应中断，请重新发送。",
                                     detail=type(error).__name__)
                if not line:
                    break
                bytes_read += len(line)
                if bytes_read > MAX_STREAM_BYTES:
                    raise AgentError("INVALID_RESPONSE", "流式响应超过大小上限。")
                text_line = line.decode("utf-8", errors="replace").strip()
                if not text_line or text_line.startswith(":"):
                    continue
                if not text_line.startswith("data:"):
                    continue
                data = text_line[5:].strip()
                if data == "[DONE]":
                    done = True
                    break
                chunk = self._decode_json(data.encode("utf-8"))
                if not isinstance(chunk, dict):
                    raise AgentError("INVALID_RESPONSE", "流式响应片段不是 JSON 对象。")
                self._raise_body_error(chunk)
                if isinstance(chunk.get("model"), str) and chunk["model"]:
                    model = chunk["model"]
                chunk_usage = self._usage(chunk.get("usage"))
                if chunk_usage is not None:
                    usage = chunk_usage
                # A usage-only chunk (OpenAI sends `"choices": []` with
                # stream_options.include_usage) carries no choice; it must not
                # be treated as a protocol error.
                choice = self._optional_choice(chunk)
                delta = choice.get("delta") if choice is not None else None
                reasoning_piece = self._reasoning_text(delta) if isinstance(delta, dict) else ""
                if reasoning_piece:
                    if first_token_ms is None:
                        first_token_ms = int((time.monotonic() - started) * 1000)
                    reasoning_parts.append(reasoning_piece)
                    on_event(StreamEvent("reasoning", text=reasoning_piece))
                piece = self._content_text(delta.get("content") if isinstance(delta, dict) else None)
                if piece:
                    if first_token_ms is None:
                        first_token_ms = int((time.monotonic() - started) * 1000)
                    content_parts.append(piece)
                    on_event(StreamEvent("delta", text=piece))
                raw_finish = choice.get("finish_reason") if choice is not None else None
                if raw_finish:
                    finish = self._finish_reason(raw_finish)
            if self._cancel.is_set():
                raise AgentError("CANCELLED", "已停止生成。")
            if not done and finish is None:
                raise AgentError(
                    "STREAM_INTERRUPTED",
                    "流式响应在完成前中断，请重新发送；本轮不会自动重试以免重复计费。",
                    detail=f"bytes={bytes_read};finish=None;done=False",
                )
            if usage is not None:
                on_event(StreamEvent("usage", usage=usage))
            text = "".join(content_parts)
            latency = int((time.monotonic() - started) * 1000)
            on_event(StreamEvent("end", model=model,
                                 finish_reason=finish or "stop", usage=usage))
            return ModelResponse(model=model, content=text,
                                 finish_reason=finish or "stop", usage=usage,
                                 latency_ms=latency, first_token_ms=first_token_ms,
                                 provider=self.provider_id,
                                 reasoning="".join(reasoning_parts))
        finally:
            self._untrack(response)
            self._close(response)
            self._end()

    def cancel(self) -> None:
        self._cancel.set()
        with self._lock:
            active = self._active
        if active is not None:
            self._close(active)

    def _effective_timeout(self, request: ModelRequest) -> int:
        """The profile timeout is the upper bound; a request may ask for less."""

        requested = request.timeout_ms if request.timeout_ms else self._timeout_ms
        return max(1000, min(int(requested), self._timeout_ms))

    # -- request construction -------------------------------------------

    def _headers(self, *, require_key: bool = True) -> Dict[str, str]:
        headers = {
            "content-type": "application/json",
            "accept": "text/event-stream, application/json",
            "user-agent": USER_AGENT,
        }
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers

    def _payload(self, request: ModelRequest, *, stream: bool) -> Dict[str, Any]:
        messages: List[Dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for message in request.messages:
            messages.append({"role": message.role, "content": message.content})
        payload: Dict[str, Any] = {"model": request.model, "messages": messages,
                                   "stream": bool(stream)}
        # Only parameters the caller explicitly asked for are sent; the adapter
        # does not guess what a model accepts.
        if request.temperature is not None:
            payload["temperature"] = float(request.temperature)
        if request.top_p is not None:
            payload["top_p"] = float(request.top_p)
        if request.max_tokens is not None:
            payload["max_tokens"] = int(request.max_tokens)
        if request.response_format is not None and self._json_mode:
            payload["response_format"] = request.response_format
        # Service-specific request fields are sent only for the presets that
        # document them, never guessed for arbitrary compatible endpoints.
        if self.preset in ("qwen", "qwen-beijing"):
            if "omni" in request.model.lower():
                # Qwen Omni models require an explicit text-only modality.
                payload["modalities"] = ["text"]
            if stream:
                # The Beijing compatible endpoint documents include_usage; it is
                # what lets the Studio show real token counts.
                payload["stream_options"] = {"include_usage": True}
        thinking = request.thinking if request.thinking is not None else self.thinking
        if thinking is not None:
            if self.preset in ("qwen", "qwen-beijing"):
                payload["enable_thinking"] = bool(thinking)
            elif self.preset == "deepseek":
                payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
            elif self.preset == "openrouter":
                payload["reasoning"] = {"enabled": bool(thinking)}
        return payload

    def _chat_request(self, payload: Dict[str, Any]) -> urllib.request.Request:
        return urllib.request.Request(
            endpoint(self.base_url, "chat/completions"),
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers=self._headers(),
        )

    # -- transport -------------------------------------------------------

    def _begin(self) -> None:
        with self._lock:
            self._cancel = threading.Event()
            self._active = None

    def _end(self) -> None:
        with self._lock:
            self._active = None

    def _track(self, response: Any) -> None:
        with self._lock:
            self._active = response
            cancelled = self._cancel.is_set()
        if cancelled:
            self._close(response)
            raise AgentError("CANCELLED", "已停止生成。")

    def _untrack(self, response: Any) -> None:
        with self._lock:
            if self._active is response:
                self._active = None

    @staticmethod
    def _close(response: Any) -> None:
        try:
            response.close()
        except Exception:  # noqa: BLE001 - closing a broken stream must not raise
            pass

    def _open(self, request: urllib.request.Request, timeout: float,
              context: str = "") -> Any:
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            raise self._http_error(error, context) from None
        except urllib.error.URLError as error:
            raise self._network_error(error.reason) from None
        except (TimeoutError, socket.timeout):
            seconds = max(1, int(round(timeout)))
            raise AgentError(
                "READ_TIMEOUT",
                f"等待模型响应超时（约 {seconds} 秒）：模型仍在思考或网络较慢。"
                "可重试；若启用了深度思考，请关闭或增大超时/输出上限。",
                detail=f"{context or 'request'};timeout_ms={int(timeout * 1000)}") from None
        except (ConnectionError, OSError) as error:
            raise AgentError("PROVIDER_UNREACHABLE",
                             "无法连接模型服务，请检查地址、端口和本地服务状态。",
                             detail=type(error).__name__) from None

    def _http_error(self, error: urllib.error.HTTPError,
                    context: str = "") -> AgentError:
        status = int(getattr(error, "code", 0) or 0)
        detail = self._read_error_body(error)
        message = self._provider_message(detail) or ""
        prefix = f"{context} → " if context else ""
        detail_text = self._sanitize(prefix + (f"HTTP {status}: {message}" if message
                                               else f"HTTP {status}"))
        if status in (301, 302, 303, 307, 308):
            return AgentError("URL_NOT_ALLOWED",
                              "模型服务返回了重定向；为了防止凭据被转发，请求已拒绝。",
                              detail=detail_text)
        if status in (401, 403):
            return AgentError("API_KEY_INVALID",
                              "API Key 无效或没有调用权限，请检查后在「模型设置」中重新保存。",
                              detail=detail_text)
        if status == 404:
            return AgentError("MODEL_NOT_FOUND",
                              "模型不存在，或 Base URL 路径不正确（HTTP 404）。",
                              detail=detail_text)
        if status == 429:
            return AgentError("RATE_LIMITED",
                              "模型服务正在限流（HTTP 429），请稍后重试。",
                              detail=detail_text)
        if status in (405, 501):
            return AgentError("UNSUPPORTED_CAPABILITY",
                              "模型服务不支持这个接口（HTTP 405/501）。请检查 Base URL "
                              "是否应到 /v1 或 /compatible-mode/v1 为止，不要带 /models "
                              "或 /chat/completions。",
                              detail=detail_text)
        if status in (400, 413, 422):
            lowered = message.lower()
            if any(word in lowered for word in ("context", "maximum length", "too many tokens",
                                                "context_length", "token limit")):
                return AgentError("CONTEXT_LENGTH_EXCEEDED",
                                  "对话上下文超过模型上限，请清空对话或缩短消息后重试。",
                                  detail=detail_text)
            return AgentError("INVALID_REQUEST",
                              "模型服务拒绝了请求参数，请检查模型名称和高级参数。",
                              detail=detail_text)
        if status >= 500:
            return AgentError("PROVIDER_ERROR",
                              f"模型服务返回服务端错误（HTTP {status}），请稍后重试。",
                              detail=detail_text)
        return AgentError("PROVIDER_ERROR", f"模型服务返回 HTTP {status}。",
                          detail=detail_text)

    def _network_error(self, reason: Any) -> AgentError:
        detail = self._sanitize(type(reason).__name__ + ": " + str(reason))
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return AgentError("CONNECT_TIMEOUT", "连接模型服务超时，请检查地址与网络。",
                              detail=detail)
        if isinstance(reason, ConnectionRefusedError):
            return AgentError("PROVIDER_UNREACHABLE",
                              "无法连接模型服务（连接被拒绝）。本地服务请确认已启动。",
                              detail=detail)
        if isinstance(reason, socket.gaierror):
            return AgentError("PROVIDER_UNREACHABLE",
                              "无法解析模型服务地址，请检查 Base URL。", detail=detail)
        if isinstance(reason, ssl.SSLError):
            return AgentError("PROVIDER_UNREACHABLE",
                              "与模型服务的 TLS 握手失败，请检查证书与地址。", detail=detail)
        return AgentError("PROVIDER_UNREACHABLE",
                          "无法连接模型服务，请检查地址、端口和本地服务状态。",
                          detail=detail)

    def _read_error_body(self, error: urllib.error.HTTPError) -> Any:
        try:
            raw = error.read(8192)
            error.close()
        except Exception:  # noqa: BLE001
            return None
        try:
            return json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            return None

    def _read_limited(self, response: Any, limit: int) -> bytes:
        chunks: List[bytes] = []
        total = 0
        while True:
            if self._cancel.is_set():
                raise AgentError("CANCELLED", "已停止生成。")
            try:
                block = response.read(65536)
            except (TimeoutError, socket.timeout):
                raise AgentError("READ_TIMEOUT", "读取模型响应超时。") from None
            if not block:
                break
            total += len(block)
            if total > limit:
                raise AgentError("INVALID_RESPONSE", "模型响应超过大小上限。")
            chunks.append(block)
        return b"".join(chunks)

    # -- parsing ---------------------------------------------------------

    def _decode_json(self, raw: bytes) -> Any:
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise AgentError("INVALID_RESPONSE",
                             "模型服务返回的内容不是合法 JSON。",
                             detail=f"bytes={len(raw)}") from None

    def _raise_body_error(self, body: Any) -> None:
        if not isinstance(body, dict):
            return
        error = body.get("error")
        if error is None:
            return
        message = ""
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("detail") or "")
        elif isinstance(error, str):
            message = error
        detail = self._sanitize(message)
        raise AgentError("PROVIDER_ERROR",
                         "模型服务返回了错误：" + (message.strip()[:200] or "未知错误"),
                         detail=detail or None)

    @staticmethod
    def _first_choice(body: Dict[str, Any]) -> Dict[str, Any]:
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise AgentError("INVALID_RESPONSE", "模型响应缺少 choices。")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise AgentError("INVALID_RESPONSE", "模型响应的 choice 格式不正确。")
        return choice

    @staticmethod
    def _optional_choice(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The first choice of a stream chunk, or ``None`` for usage-only frames."""

        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        choice = choices[0]
        return choice if isinstance(choice, dict) else None

    @staticmethod
    def _content_text(value: Any) -> Optional[str]:
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            parts: List[str] = []
            for part in value:
                if isinstance(part, dict) and isinstance(part.get("text"), str) and \
                        part.get("type") in ("text", "output_text", None):
                    parts.append(part["text"])
            return "".join(parts) if parts else None
        return None

    @staticmethod
    def _reasoning_text(value: Any) -> str:
        """Provider-supplied reasoning text from one message or stream delta.

        DeepSeek/Qwen use ``reasoning_content``; OpenRouter uses ``reasoning``
        (string or ``reasoning_details[]``). The text is returned separately so
        it can never be concatenated into the assistant answer.
        """

        if not isinstance(value, dict):
            return ""
        for key in ("reasoning_content", "reasoning"):
            text = value.get(key)
            if isinstance(text, str):
                return text
        details = value.get("reasoning_details")
        if isinstance(details, list):
            parts: List[str] = []
            for item in details:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            return "".join(parts)
        return ""

    @staticmethod
    def _finish_reason(value: Any) -> Optional[FinishReason]:
        if not isinstance(value, str):
            return None
        return _FINISH_REASONS.get(value, "unknown")

    @staticmethod
    def _usage(value: Any) -> Optional[ModelUsage]:
        if not isinstance(value, dict):
            return None
        prompt = value.get("prompt_tokens", value.get("input_tokens"))
        completion = value.get("completion_tokens", value.get("output_tokens"))
        total = value.get("total_tokens")

        def integer(item: Any) -> Optional[int]:
            return int(item) if isinstance(item, int) and not isinstance(item, bool) and item >= 0 else None

        prompt_i, completion_i, total_i = integer(prompt), integer(completion), integer(total)
        if prompt_i is None and completion_i is None and total_i is None:
            return None
        if total_i is None and (prompt_i is not None or completion_i is not None):
            total_i = (prompt_i or 0) + (completion_i or 0)
        return ModelUsage(input_tokens=prompt_i, output_tokens=completion_i,
                          total_tokens=total_i, reported=True, synthetic=False)

    def _provider_message(self, body: Any) -> Optional[str]:
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict):
                for key in ("message", "detail", "type"):
                    if isinstance(error.get(key), str):
                        return error[key]
            for key in ("message", "detail"):
                if isinstance(body.get(key), str):
                    return body[key]
        return None

    def _sanitize(self, text: str) -> str:
        if not text:
            return ""
        if "data:audio/" in text.lower() or "UklGR" in text:
            return "服务端返回了音频数据，已隐藏响应详情。"
        cleaned = text
        if self._api_key:
            cleaned = cleaned.replace(self._api_key, "***")
        cleaned = "".join(char for char in cleaned if char.isprintable() or char in "\n\t")
        cleaned = " ".join(cleaned.split())
        return cleaned[:300]
