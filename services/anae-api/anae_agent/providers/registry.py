"""Provider presets for the settings UI and the one provider factory.

Presets describe the protocol each service speaks, not a claim that every model
of that service was verified: ``verified`` stays false until a real authorised
key has been used, and the note says so. The Studio shows the note.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..contracts import ModelCapabilities, ResolvedProfile
from .base import ModelProvider
from .mock import MOCK_MODEL, MockProvider
from .openai_compatible import (DEFAULT_TIMEOUT_MS, JSON_MODE_PRESETS,
                                OpenAICompatibleProvider)

#: Ordered as the settings panel renders them: cloud, local, custom, mock.
PRESETS: List[Dict[str, Any]] = [
    {
        "id": "openai", "label": "OpenAI", "kind": "cloud",
        "defaultBaseUrl": "https://api.openai.com/v1", "defaultModel": "",
        "requiresApiKey": True, "verified": False,
        "note": "OpenAI Chat Completions 兼容协议。本环境未用真实密钥验证；模型列表与能力以服务端返回为准。",
    },
    {
        "id": "gemini", "label": "Google Gemini", "kind": "cloud",
        "defaultBaseUrl": "https://generativelanguage.googleapis.com/v1beta/openai", "defaultModel": "",
        "requiresApiKey": True, "verified": False,
        "note": "Google Gemini OpenAI 兼容协议（/v1beta/openai）。本环境未用真实密钥验证；模型列表与能力以服务端返回为准。",
    },
    {
        "id": "deepseek", "label": "DeepSeek", "kind": "cloud",
        "defaultBaseUrl": "https://api.deepseek.com/v1", "defaultModel": "",
        "requiresApiKey": True, "verified": False,
        "note": "DeepSeek 兼容协议。未在本环境用真实密钥验证。",
    },
    {
        "id": "qwen", "label": "Qwen / DashScope", "kind": "cloud",
        "defaultBaseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "defaultModel": "", "requiresApiKey": True, "verified": False,
        "note": "DashScope 兼容模式。未在本环境用真实密钥验证。",
    },
    {
        "id": "qwen-beijing", "label": "Qwen / Model Studio (Beijing)", "kind": "cloud",
        "defaultBaseUrl": "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1",
        "defaultModel": "qwen3.8-omni-flash", "requiresApiKey": True, "verified": False,
        "note": "阿里云百炼北京地域兼容模式（与 DASHSCOPE_API_KEY 示例一致）。文本模式会自动发送 modalities=[\"text\"]；未在本环境用真实密钥验证。",
    },
    {
        "id": "openrouter", "label": "OpenRouter", "kind": "cloud",
        "defaultBaseUrl": "https://openrouter.ai/api/v1", "defaultModel": "",
        "requiresApiKey": True, "verified": False,
        "note": "OpenRouter 兼容协议。未在本环境用真实密钥验证。",
    },
    {
        "id": "ollama", "label": "Ollama (Local)", "kind": "local",
        "defaultBaseUrl": "http://127.0.0.1:11434/v1", "defaultModel": "",
        "requiresApiKey": False, "verified": False,
        "note": "通过 Ollama 的 OpenAI 兼容接口接入；本环境未检测到运行中的 Ollama，不会自动下载模型。",
    },
    {
        "id": "lmstudio", "label": "LM Studio (Local)", "kind": "local",
        "defaultBaseUrl": "http://127.0.0.1:1234/v1", "defaultModel": "",
        "requiresApiKey": False, "verified": False,
        "note": "通过 LM Studio 的 OpenAI 兼容接口接入；需要用户在 LM Studio 内自行启动服务。",
    },
    {
        "id": "custom", "label": "Custom (Cloud)", "kind": "cloud",
        "defaultBaseUrl": "", "defaultModel": "",
        "requiresApiKey": True, "verified": False,
        "note": "任意云端 OpenAI-compatible Endpoint，必须使用 https。",
    },
    {
        "id": "custom-local", "label": "Custom (Local / LAN)", "kind": "local",
        "defaultBaseUrl": "", "defaultModel": "",
        "requiresApiKey": False, "verified": False,
        "note": "回环或已授权的局域网 OpenAI-compatible 服务，可无密钥。",
    },
    {
        "id": "mock", "label": "Mock (Test Mode)", "kind": "mock",
        "defaultBaseUrl": "", "defaultModel": MOCK_MODEL,
        "requiresApiKey": False, "verified": True,
        "note": "仅用于自动化测试与界面开发，不连接任何真实模型，用量为模拟值。",
    },
]

_BY_ID = {preset["id"]: preset for preset in PRESETS}


def preset(identifier: str) -> Optional[Dict[str, Any]]:
    return _BY_ID.get(identifier)


def preset_catalog() -> List[Dict[str, Any]]:
    """A copy safe to serialise to the browser (no secret fields exist here)."""

    return [dict(item) for item in PRESETS]


def preset_capabilities(item: Dict[str, Any]) -> Dict[str, Any]:
    """Static capability description for one preset (before a connection test)."""

    if item.get("kind") == "mock":
        capabilities = ModelCapabilities(streaming=True, tools=False, json_mode=False,
                                         usage_reporting=True, model_listing=False)
        capabilities = capabilities.to_dict()
        capabilities["syntheticUsage"] = True
        return capabilities
    json_mode = str(item.get("id") or "") in JSON_MODE_PRESETS
    capabilities = ModelCapabilities(streaming=True, tools=False, json_mode=json_mode,
                                     usage_reporting=True, model_listing=True).to_dict()
    capabilities["requiresApiKey"] = bool(item.get("requiresApiKey"))
    capabilities["verified"] = bool(item.get("verified"))
    return capabilities


def create_provider(profile: ResolvedProfile,
                    timeout_ms: Optional[int] = None) -> ModelProvider:
    config = profile.config
    # An explicit profile timeout stays the upper bound; otherwise a structured
    # task may request its own (longer) stage timeout.
    timeout = config.options.timeout_ms or timeout_ms or DEFAULT_TIMEOUT_MS
    if config.kind == "mock":
        return MockProvider(model=config.model_id or MOCK_MODEL)
    return OpenAICompatibleProvider(
        base_url=config.base_url,
        api_key=profile.api_key,
        kind=config.kind,
        model=config.model_id,
        timeout_ms=timeout,
        preset=config.preset,
        thinking=config.options.thinking,
    )
