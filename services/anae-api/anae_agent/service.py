"""High-level agent facade used by the HTTP router (and by tests directly).

The service owns exactly three collaborators:

- ``SettingsStore`` — BYOK profiles and their redacted status;
- ``ConversationRuns`` — conversations, runs, event logs and cancellation;
- provider adapters — created lazily for one explicit call (list/test/list
  models) or for one run.

There is no background model polling, no automatic connection test and no
silent mock fallback: every model call starts from an explicit user action.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import model_params
from .config import SettingsStore
from .contracts import ModelRequest, ChatMessage, ProfileConfig
from .conversations import ConversationRuns
from .errors import AgentError
from .providers import create_provider, preset, preset_catalog, preset_capabilities
from .providers.base import ModelProvider


class AgentService:
    def __init__(self, settings_file: Optional[Path] = None,
                 settings: Optional[SettingsStore] = None,
                 system_prompt: Optional[str] = None) -> None:
        self.settings = settings or SettingsStore(path=settings_file)
        self.runs = ConversationRuns(self.settings, system_prompt=system_prompt)
        self._model_lock = threading.Lock()
        self._model_cache: Dict[str, Dict[str, Any]] = {}

    # -- provider catalog and settings ----------------------------------

    def providers(self) -> Dict[str, Any]:
        return {"providers": preset_catalog(),
                "capabilityNote": "本轮只接入真实模型的流式对话；模型不能修改 SoundGraph，也不能渲染音频。"}

    def settings_status(self) -> Dict[str, Any]:
        return self.settings.status()

    def save_profile(self, body: Mapping[str, Any],
                     profile_id: Optional[str] = None) -> Dict[str, Any]:
        config = self.settings.save(body, profile_id)
        return {"profile": config.to_dict(), **self.settings.status()}

    def delete_profile(self, profile_id: str) -> Dict[str, Any]:
        self.settings.delete(profile_id)
        return self.settings.status()

    def activate_profile(self, profile_id: str) -> Dict[str, Any]:
        self.settings.activate(profile_id)
        return self.settings.status()

    def clear_active_secret(self) -> Dict[str, Any]:
        return self.settings.clear_active_secret()

    _CANDIDATE_KEYS = frozenset({"kind", "preset", "baseUrl", "modelId", "apiKey", "options"})

    def test_connection(self, body: Mapping[str, Any]) -> Dict[str, Any]:
        """One explicit round-trip for a saved profile or unsaved candidate fields."""

        if not isinstance(body, Mapping):
            raise AgentError("INVALID_REQUEST", "请提供要测试的配置。")
        profile_id = body.get("profileId")
        if profile_id is not None:
            if not isinstance(profile_id, str):
                raise AgentError("INVALID_REQUEST", "profileId 必须是字符串。")
            resolved = self.settings.resolve(profile_id)
            provider = create_provider(resolved)
            result = provider.test_connection()
            return {
                "ok": result.ok,
                "message": result.message,
                "model": result.model,
                "latencyMs": result.latency_ms,
                "detail": result.detail,
                "profileId": profile_id,
                "capabilities": _candidate_capabilities(resolved.config.kind,
                                                       resolved.config.model_id),
            }
        # Candidate fields are tested without being saved (and without touching
        # an existing stored key unless the caller supplied this very endpoint).
        saved_id = None
        saved = None
        if body.get("baseUrl") is None and body.get("modelId") is None:
            saved_id = self.settings.status().get("activeProfileId")
            if saved_id:
                saved = self.settings.resolve(saved_id)
        candidate: Dict[str, Any] = {
            "kind": body.get("kind") or (saved.config.kind if saved else "cloud"),
            "preset": body.get("preset") or (saved.config.preset if saved else "custom"),
            "baseUrl": body.get("baseUrl") if body.get("baseUrl") is not None else (
                saved.config.base_url if saved else ""),
            "modelId": body.get("modelId") if body.get("modelId") is not None else (
                saved.config.model_id if saved else ""),
        }
        if body.get("apiKey") is not None:
            candidate["apiKey"] = body.get("apiKey")
        elif saved is not None:
            candidate["apiKey"] = saved.api_key
        if body.get("options") is not None:
            candidate["options"] = body.get("options")
        temp = self.settings.candidate(candidate)
        provider = create_provider(temp)
        result = provider.test_connection()
        return {
            "ok": result.ok,
            "message": result.message,
            "model": result.model,
            "latencyMs": result.latency_ms,
            "detail": result.detail,
            "profileId": saved_id,
            "capabilities": _candidate_capabilities(temp.config.kind, temp.config.model_id),
        }

    def list_models(self, profile_id: Optional[str] = None) -> Dict[str, Any]:
        resolved = self.settings.resolve(profile_id)
        provider = create_provider(resolved)
        try:
            models = provider.list_models()
        except AgentError as error:
            if error.code == "UNSUPPORTED_CAPABILITY":
                return {"models": [], "supported": False, "message": error.message}
            raise
        return {
            "models": [model.to_dict() for model in models],
            "supported": True,
            "message": "",
            "profileId": resolved.id,
        }

    def list_models_for_candidate(self, body: Mapping[str, Any]) -> Dict[str, Any]:
        """List models for unsaved form fields (no profile write required).

        When the caller passes ``profileId`` and leaves the endpoint/model
        unchanged, the stored key is reused for this explicit request only.
        """

        resolved = self._candidate_resolved(body, require_model=False)
        provider = create_provider(resolved)
        try:
            models = provider.list_models()
        except AgentError as error:
            if error.code == "UNSUPPORTED_CAPABILITY":
                return {"models": [], "supported": False, "message": error.message}
            raise
        return {"models": [model.to_dict() for model in models],
                "supported": True, "message": "", "profileId": resolved.id}

    def _candidate_resolved(self, body: Mapping[str, Any], *,
                            require_model: bool = True):
        from .urls import canonical_base_url

        profile_id = body.get("profileId")
        if profile_id is None:
            return self.settings.candidate(body, require_model=require_model)
        if not isinstance(profile_id, str):
            raise AgentError("INVALID_REQUEST", "profileId 必须是字符串。")
        saved = self.settings.resolve(profile_id)
        merged: Dict[str, Any] = {
            "kind": body.get("kind", saved.config.kind),
            "preset": body.get("preset", saved.config.preset),
            "baseUrl": body.get("baseUrl", saved.config.base_url),
            "modelId": body.get("modelId", saved.config.model_id),
            "options": body.get("options", saved.config.options.to_dict()),
        }
        if body.get("apiKey") is not None:
            merged["apiKey"] = body.get("apiKey")
        elif saved.api_key and canonical_base_url(merged["baseUrl"]) == saved.config.base_url:
            merged["apiKey"] = saved.api_key
        return self.settings.candidate(merged, require_model=require_model)

    def capabilities(self, profile_id: Optional[str] = None) -> Dict[str, Any]:
        resolved = self.settings.resolve(profile_id)
        provider = create_provider(resolved)
        capabilities = provider.get_capabilities().to_dict()
        capabilities["providerId"] = provider.provider_id
        capabilities["kind"] = resolved.config.kind
        capabilities["model"] = resolved.config.model_id
        return capabilities

    # -- conversations and runs -----------------------------------------

    def create_conversation(self, title: str = "") -> Dict[str, Any]:
        return self.runs.create_conversation(title)

    def list_conversations(self) -> List[Dict[str, Any]]:
        return self.runs.list_conversations()

    def conversation(self, conversation_id: str) -> Dict[str, Any]:
        return self.runs.conversation(conversation_id)

    def import_conversation(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        return self.runs.import_conversation(payload)

    def record_exchange(self, conversation_id: str, user_text: str,
                        assistant_text: str, **options: Any) -> Dict[str, Any]:
        return self.runs.record_exchange(conversation_id, user_text,
                                         assistant_text, **options)

    def send_message(self, conversation_id: str, body: Mapping[str, Any]) -> Dict[str, Any]:
        text = body.get("text")
        if not isinstance(text, str):
            raise AgentError("INVALID_REQUEST", "text 必须是字符串。")
        attachments = body.get("attachments")
        if attachments is not None and not isinstance(attachments, list):
            raise AgentError("INVALID_REQUEST", "attachments 必须是数组。")
        profile_id = body.get("profileId")
        if profile_id is not None and not isinstance(profile_id, str):
            raise AgentError("INVALID_REQUEST", "profileId 必须是字符串。")
        thinking = body.get("thinking")
        if thinking is not None and not isinstance(thinking, bool):
            raise AgentError("INVALID_REQUEST", "thinking 必须是布尔值。")
        context = body.get("context")
        if context is not None:
            if not isinstance(context, str):
                raise AgentError("INVALID_REQUEST", "context 必须是字符串。")
            if len(context) > 12_000:
                raise AgentError("INVALID_REQUEST", "context 不能超过 12000 个字符。")
        return self.runs.start_run(conversation_id, text, attachments, profile_id,
                                   thinking=thinking, context=context)

    def cancel_run(self, run_id: str) -> Dict[str, Any]:
        return self.runs.cancel(run_id)

    def run_snapshot(self, run_id: str) -> Dict[str, Any]:
        return self.runs.snapshot(run_id)

    def stats(self) -> Dict[str, Any]:
        return self.runs.stats()

    # -- one-shot structured generation (M3-02c) ------------------------

    def generate_once(self, messages: Sequence[Mapping[str, Any]], *,
                      preview_wav: Optional[bytes] = None, comparison_only: bool = False,
                      profile_id: Optional[str] = None,
                      stage: Optional[str] = None,
                      max_tokens: Optional[int] = None,
                      temperature: Optional[float] = None,
                      timeout_ms: int = 90_000,
                      cancel_event: Optional[threading.Event] = None,
                      provider_ref: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Exactly one non-streaming completion for a structured host task.

        The caller (the SDK-programming route) owns parsing and validation; this
        method only resolves the active profile, sends one request and reports
        genuine usage/latency. No retry happens here.
        """

        if not isinstance(messages, list) and not isinstance(messages, tuple):
            raise AgentError("INVALID_REQUEST", "messages 必须是数组。")
        if cancel_event is not None and cancel_event.is_set():
            raise AgentError("CANCELLED", "草稿生成已取消。")
        resolved = self.settings.resolve(profile_id)
        system: Optional[str] = None
        chat: list[ChatMessage] = []
        for item in messages:
            if not isinstance(item, Mapping):
                raise AgentError("INVALID_REQUEST", "每条 message 必须是对象。")
            role = item.get("role")
            content = item.get("content")
            if role not in ("system", "user", "assistant") or not isinstance(content, str):
                raise AgentError("INVALID_REQUEST", "message 需要 role 与 content。")
            if role == "system" and system is None:
                system = content
            else:
                chat.append(ChatMessage(role=role, content=content))
        options = resolved.config.options
        # M3-05a/05b: one precedence chain for every structured task. Explicit
        # arguments stay supported for callers that are not stage-based; the
        # preferred path is `stage=` so the user's profile settings win over
        # task defaults and the server's per-stage safety bounds are applied.
        params: Optional[Dict[str, Any]] = None
        if stage is not None:
            params = model_params.resolve_model_parameters(options, stage)
            effective_max_tokens = params["maxTokens"]
            effective_temperature = params["temperature"]
            effective_thinking = params["thinking"]
            effective_timeout = params["timeoutMs"]
            response_format = ({"type": "json_object"}
                               if params.get("jsonMode") else None)
        else:
            effective_max_tokens = (max_tokens if max_tokens is not None
                                    else options.max_output_tokens)
            effective_temperature = (temperature if temperature is not None
                                     else options.temperature)
            effective_thinking = options.thinking
            if comparison_only and effective_thinking is None and resolved.config.preset in ("qwen", "qwen-beijing"):
                effective_thinking = False
            effective_timeout = options.timeout_ms or timeout_ms
            response_format = None
        # A profile timeout is the user's explicit upper bound; a stage timeout
        # applies only when the profile did not set one.
        if options.timeout_ms is not None:
            effective_timeout = min(int(options.timeout_ms), int(effective_timeout))
        provider = create_provider(resolved, timeout_ms=effective_timeout)
        from . import omni
        config = resolved.config
        listen = (bool(preview_wav) and (stage == "edit-plan" or comparison_only)
                  and omni.supports(config))
        if preview_wav and not listen and comparison_only:
            raise AgentError("INVALID_REQUEST", "听音模型配置已变化。")
        if listen and not comparison_only:
            system = (system or "") + omni.GUIDE
        request = ModelRequest(
            model=resolved.config.model_id,
            messages=chat,
            system=system,
            temperature=effective_temperature,
            max_tokens=effective_max_tokens,
            top_p=(None if params is None else params.get("topP")),
            stream=False,
            timeout_ms=effective_timeout,
            thinking=effective_thinking,
            response_format=response_format,
        )
        if provider_ref is not None:
            # A draft worker runs calls sequentially. Charge attempts, including
            # failed requests, before entering the transport.
            if provider_ref.get("remaining", 1) <= 0:
                raise AgentError("INVALID_REQUEST", "本次草稿已用完模型请求预算。")
            provider_ref["cancel"] = provider.cancel
        try:
            if cancel_event is not None and cancel_event.is_set():
                raise AgentError("CANCELLED", "草稿生成已取消。")
            if provider_ref is not None and "remaining" in provider_ref:
                provider_ref["remaining"] -= 1
            response = (provider.generate(request, preview_wav=preview_wav) if listen
                        else provider.generate(request))
        except AgentError as error:
            if cancel_event is not None and cancel_event.is_set():
                raise AgentError("CANCELLED", "草稿生成已取消。") from None
            raise
        except Exception as error:  # noqa: BLE001 - provider adapters raise their own errors
            if cancel_event is not None and cancel_event.is_set():
                raise AgentError("CANCELLED", "草稿生成已取消。") from None
            raise AgentError("PROVIDER_ERROR",
                             f"模型调用失败：{type(error).__name__}: {error}") from None
        finally:
            if provider_ref is not None:
                provider_ref.pop("cancel", None)
        if cancel_event is not None and cancel_event.is_set():
            raise AgentError("CANCELLED", "草稿生成已取消。")
        return {
            **({"audioAttached": True} if listen else {}),
            "content": response.content,
            "model": response.model or resolved.config.model_id,
            "provider": response.provider or resolved.provider_label,
            "finishReason": response.finish_reason,
            "usage": None if response.usage is None else response.usage.to_dict(),
            "latencyMs": response.latency_ms,
            "firstTokenMs": response.first_token_ms,
            "profileId": resolved.id,
            # M3-05a: the parameters the provider really received.
            "params": params,
            # M3-05b: sanitized response facts used by task diagnostics and the
            # plan-repair decision (never the hidden reasoning text itself).
            "reasoningChars": len(response.reasoning or ""),
        }


def _candidate_capabilities(kind: str, model: str) -> Dict[str, Any]:
    if kind == "mock":
        capabilities = preset_capabilities(preset("mock") or {})
        capabilities["model"] = model
        return capabilities
    capabilities = preset_capabilities({})
    capabilities["model"] = model
    capabilities["kind"] = kind
    return capabilities
