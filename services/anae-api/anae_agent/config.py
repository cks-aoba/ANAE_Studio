"""BYOK profile store.

One settings file holds every saved configuration (cloud A, cloud B, local
Ollama, custom compatible endpoint...). The file never contains a plaintext key:
with Windows DPAPI the key is an opaque base64 blob; without protection the key
is held in memory only and reported as session-scoped.

The store is deliberately small and synchronous: the service is single-process
and settings writes are rare. Every read that leaves the process returns
``ProfileConfig`` (redacted); ``resolve()`` is the only way to obtain a secret.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from . import CONTRACT_VERSION
from .contracts import ProfileConfig, ProfileOptions, ResolvedProfile
from .credentials import CredentialProtector, default_protector
from .errors import AgentError
from .urls import canonical_base_url, is_private_host, host_of, validate_target

SETTINGS_ENV = "ANAE_AGENT_SETTINGS_FILE"
FILE_VERSION = 1
ENV_PROFILE_ID = "env"

_NAME_MAX = 60
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$")
_KEY_RE = re.compile(r"^[!-~]{1,4096}$")

_OPTION_NAMES = {
    "temperature": "temperature",
    "topP": "top_p",
    "top_p": "top_p",
    "maxOutputTokens": "max_output_tokens",
    "max_output_tokens": "max_output_tokens",
    "timeoutMs": "timeout_ms",
    "timeout_ms": "timeout_ms",
    "thinking": "thinking",
}


def default_settings_file() -> Path:
    override = os.environ.get(SETTINGS_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "ANAE" / "agent-profiles-v1.json"
    return Path.home() / ".config" / "anae" / "agent-profiles-v1.json"


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def mask_key(secret: str) -> str:
    """A stable hint that lets a user recognise a key without exposing it."""

    if not secret:
        return ""
    tail = secret[-4:] if len(secret) >= 8 else secret[-2:]
    return "…" + tail


def _validate_model_id(value: Any) -> str:
    if not isinstance(value, str):
        raise AgentError("INVALID_REQUEST", "请填写模型 ID。")
    text = value.strip()
    if not _MODEL_RE.match(text):
        raise AgentError(
            "INVALID_REQUEST",
            "模型 ID 只能包含字母、数字和 . _ : / @ + -，且以字母或数字开头。",
        )
    return text


def _validate_name(value: Any, fallback: str) -> str:
    if value is None:
        return fallback
    if not isinstance(value, str):
        raise AgentError("INVALID_REQUEST", "配置名称必须是文本。")
    text = value.strip()
    if not text:
        return fallback
    if len(text) > _NAME_MAX:
        raise AgentError("INVALID_REQUEST", f"配置名称不能超过 {_NAME_MAX} 个字符。")
    return text


def _number(value: Any, field: str, minimum: float, maximum: float,
            *, integer: bool = False) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AgentError("INVALID_REQUEST", f"{field} 必须是数字。")
    number = float(value)
    if integer and int(number) != number:
        raise AgentError("INVALID_REQUEST", f"{field} 必须是整数。")
    if not (minimum <= number <= maximum):
        raise AgentError("INVALID_REQUEST", f"{field} 必须在 {minimum} 到 {maximum} 之间。")
    return int(number) if integer else number


def _boolean(value: Any, field: str) -> Optional[bool]:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise AgentError("INVALID_REQUEST", f"{field} 必须是布尔值。")
    return value


def parse_options(raw: Any) -> ProfileOptions:
    if raw is None:
        return ProfileOptions()
    if not isinstance(raw, Mapping):
        raise AgentError("INVALID_REQUEST", "options 必须是对象。")
    unknown = set(raw) - set(_OPTION_NAMES)
    if unknown:
        raise AgentError("INVALID_REQUEST", f"未知的高级参数：{', '.join(sorted(unknown))}。")

    def pick(*names: str) -> Any:
        for name in names:
            if name in raw:
                return raw[name]
        return None

    return ProfileOptions(
        temperature=_number(pick("temperature"), "temperature", 0.0, 2.0),
        top_p=_number(pick("topP", "top_p"), "topP", 0.0, 1.0),
        max_output_tokens=_number(pick("maxOutputTokens", "max_output_tokens"),
                                  "maxOutputTokens", 1, 32768, integer=True),
        timeout_ms=_number(pick("timeoutMs", "timeout_ms"), "timeoutMs",
                           1000, 600000, integer=True),
        thinking=_boolean(pick("thinking"), "thinking"),
    )


@dataclass
class _Stored:
    config: ProfileConfig
    secret: str = ""
    protected: Optional[str] = None


class SettingsStore:
    def __init__(self, path: Optional[Path] = None,
                 protector: Optional[CredentialProtector] = None,
                 environment: Optional[Mapping[str, str]] = None) -> None:
        self.path = Path(path) if path is not None else default_settings_file()
        self.protector = protector if protector is not None else default_protector()
        self._protection_available = bool(
            self.protector is not None and getattr(self.protector, "available", True))
        self._env = dict(os.environ if environment is None else environment)
        self._lock = threading.RLock()
        self._profiles: Dict[str, _Stored] = {}
        self._active_id: Optional[str] = None
        self._persistent = True
        self._load_failed = False
        self._notice: Optional[str] = None
        self._load()
        self._install_env_profile()

    # -- load / save -----------------------------------------------------

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self._apply_document(raw)
        except (OSError, ValueError, TypeError, AgentError) as error:
            self._load_failed = True
            self._notice = "已保存的模型配置无法读取，本次运行从空配置开始；原文件保留未覆盖。"
            self._profiles = {}
            self._active_id = None
            self._load_failed_detail = f"{type(error).__name__}: {error}"

    def _unwrap(self, protected: Optional[str]) -> str:
        if not protected:
            return ""
        if not self._protection_available:
            return ""
        unwrapped = self.protector.unprotect(protected) if self.protector else None
        if unwrapped is None:
            self._notice = "已保存的 API Key 无法用当前 Windows 用户解密，请重新填写密钥。"
            return ""
        return unwrapped if _KEY_RE.match(unwrapped) else ""

    def _apply_document(self, raw: Any) -> None:
        if not isinstance(raw, Mapping) or raw.get("version") != FILE_VERSION:
            raise AgentError("INVALID_REQUEST", "unknown settings file version")
        profiles = raw.get("profiles")
        if not isinstance(profiles, list):
            raise AgentError("INVALID_REQUEST", "settings profiles must be a list")
        loaded: Dict[str, _Stored] = {}
        for entry in profiles:
            if not isinstance(entry, Mapping):
                raise AgentError("INVALID_REQUEST", "profile entry must be an object")
            profile_id = entry.get("id")
            if not isinstance(profile_id, str) or not profile_id:
                raise AgentError("INVALID_REQUEST", "profile id missing")
            kind = entry.get("kind")
            if kind not in ("cloud", "local", "mock"):
                raise AgentError("INVALID_REQUEST", "profile kind invalid")
            base = entry.get("baseUrl", "")
            model = _validate_model_id(entry.get("modelId"))
            if kind != "mock":
                base = canonical_base_url(base)
                validate_target(kind, base)
            else:
                base = ""
            options = parse_options(entry.get("options"))
            secret = self._unwrap(entry.get("protectedKey"))
            config = ProfileConfig(
                id=profile_id,
                name=_validate_name(entry.get("name"), str(entry.get("preset") or "Profile")),
                kind=kind, preset=str(entry.get("preset") or "custom"),
                base_url=base, model_id=model,
                has_api_key=bool(secret), masked_key=mask_key(secret) or None,
                options=options, read_only=False,
                created_at=str(entry.get("createdAt") or _now()),
            )
            loaded[profile_id] = _Stored(config=config, secret=secret,
                                         protected=entry.get("protectedKey")
                                         if isinstance(entry.get("protectedKey"), str) else None)
        active = raw.get("activeProfileId")
        self._profiles = loaded
        self._active_id = active if isinstance(active, str) and active in loaded else (
            next(iter(loaded), None))
        if not self._protection_available and any(item.protected for item in loaded.values()):
            self._notice = "当前平台没有可用的密钥保护，已保存的密钥不会在重启后恢复。"

    def _install_env_profile(self) -> None:
        base = (self._env.get("ANAE_AGENT_BASE_URL") or "").strip()
        model = (self._env.get("ANAE_AGENT_MODEL") or "").strip()
        if not base or not model:
            return
        try:
            canonical = canonical_base_url(base)
            kind = "local" if is_private_host(host_of(canonical)) else "cloud"
            validate_target(kind, canonical)
            model_id = _validate_model_id(model)
        except AgentError:
            self._notice = "环境变量中的模型配置不合法，已忽略。"
            return
        secret = (self._env.get("ANAE_AGENT_API_KEY") or "").strip()
        timeout = None
        raw_timeout = (self._env.get("ANAE_AGENT_TIMEOUT_MS") or "").strip()
        if raw_timeout.isdigit():
            timeout = max(1000, min(600000, int(raw_timeout)))
        config = ProfileConfig(
            id=ENV_PROFILE_ID, name="Environment", kind=kind, preset="env",
            base_url=canonical, model_id=model_id,
            has_api_key=bool(secret), masked_key=mask_key(secret) or None,
            options=ProfileOptions(timeout_ms=timeout), read_only=True,
            created_at=_now(),
        )
        self._profiles[ENV_PROFILE_ID] = _Stored(config=config, secret=secret)
        if self._active_id is None:
            self._active_id = ENV_PROFILE_ID

    def _write(self) -> None:
        profiles = []
        for profile_id, stored in self._profiles.items():
            if stored.config.read_only:
                continue
            entry: Dict[str, Any] = {
                "id": profile_id,
                "name": stored.config.name,
                "kind": stored.config.kind,
                "preset": stored.config.preset,
                "baseUrl": stored.config.base_url,
                "modelId": stored.config.model_id,
                "options": stored.config.options.to_dict(),
                "createdAt": stored.config.created_at,
            }
            if stored.secret and stored.protected:
                entry["protectedKey"] = stored.protected
            profiles.append(entry)
        document = {"version": FILE_VERSION, "activeProfileId": self._active_id,
                    "profiles": profiles}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(prefix=self.path.name + ".",
                                                 suffix=".tmp", dir=str(self.path.parent))
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(document, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                os.chmod(temporary, 0o600)
                os.replace(temporary, self.path)
            finally:
                if os.path.exists(temporary):
                    try:
                        os.unlink(temporary)
                    except OSError:
                        pass
            self._persistent = True
        except OSError:
            self._persistent = False
            self._notice = "模型配置未能写入磁盘，本次运行内有效；请检查目录权限后重试。"

    # -- public reads ----------------------------------------------------

    def status(self) -> Dict[str, Any]:
        with self._lock:
            profiles = [stored.config.to_dict() for stored in self._profiles.values()]
            active = self._profiles.get(self._active_id) if self._active_id else None
            configured = bool(active is not None and (
                active.config.kind == "mock"
                or bool(active.secret)
                or (active.config.kind == "local" and not active.secret)
            ))
            if active is not None and active.config.kind == "cloud" and not active.secret:
                configured = False
            return {
                "contractVersion": CONTRACT_VERSION,
                "activeProfileId": self._active_id,
                "profiles": profiles,
                "configured": configured,
                "keyStorage": "protected" if self._protection_available else "session",
                "settingsPersistent": self._persistent,
                "settingsPath": str(self.path),
                "loadFailed": self._load_failed,
                "notice": self._notice,
            }

    def profiles(self) -> List[ProfileConfig]:
        with self._lock:
            return [stored.config for stored in self._profiles.values()]

    def profile(self, profile_id: str) -> ProfileConfig:
        with self._lock:
            stored = self._profiles.get(profile_id)
            if stored is None:
                raise AgentError("PROFILE_NOT_FOUND", f"找不到模型配置 {profile_id}。")
            return stored.config

    def resolve(self, profile_id: Optional[str] = None) -> ResolvedProfile:
        with self._lock:
            target = profile_id or self._active_id
            if target is None:
                raise AgentError(
                    "PROVIDER_NOT_CONFIGURED",
                    "尚未配置模型。请在「模型设置」中新建配置、填写模型并测试连接。",
                )
            stored = self._profiles.get(target)
            if stored is None:
                raise AgentError("PROFILE_NOT_FOUND", f"找不到模型配置 {target}。")
            if stored.config.kind == "cloud" and not stored.secret:
                raise AgentError("API_KEY_MISSING",
                                 "当前云模型配置没有 API Key，请填写后重试。")
            return ResolvedProfile(config=stored.config, api_key=stored.secret)

    def key_storage(self) -> str:
        return "protected" if self._protection_available else "session"

    # -- mutations -------------------------------------------------------

    def _validate_common(self, body: Mapping[str, Any], existing: Optional[_Stored]):
        kind = body.get("kind")
        if kind is None and existing is not None:
            kind = existing.config.kind
        if kind not in ("cloud", "local", "mock"):
            raise AgentError("INVALID_REQUEST", "provider kind 必须是 cloud、local 或 mock。")
        preset = body.get("preset") or (existing.config.preset if existing else "custom")
        if not isinstance(preset, str) or len(preset) > 60:
            raise AgentError("INVALID_REQUEST", "preset 不合法。")
        if kind == "mock":
            base = ""
        else:
            raw_base = body.get("baseUrl")
            if raw_base is None:
                raw_base = existing.config.base_url if existing is not None else ""
            base = canonical_base_url(raw_base)
            validate_target(kind, base)
        raw_model = body.get("modelId")
        if raw_model is None and existing is not None:
            model_id = existing.config.model_id
        elif kind == "mock" and (raw_model is None or raw_model == ""):
            model_id = "mock-echo"
        else:
            model_id = _validate_model_id(raw_model)
        options = parse_options(body.get("options")) if "options" in body else (
            existing.config.options if existing else ProfileOptions())
        fallback_name = existing.config.name if existing else f"{preset or kind} {len(self._profiles) + 1}"
        name = _validate_name(body.get("name"), fallback_name)
        return kind, preset, base, model_id, options, name

    def save(self, body: Mapping[str, Any], profile_id: Optional[str] = None) -> ProfileConfig:
        with self._lock:
            existing = None
            if profile_id is not None:
                existing = self._profiles.get(profile_id)
                if existing is None:
                    raise AgentError("PROFILE_NOT_FOUND", f"找不到模型配置 {profile_id}。")
                if existing.config.read_only:
                    raise AgentError("UNSUPPORTED_CAPABILITY",
                                     "环境变量提供的配置是只读的，请新建配置后再修改。")
            kind, preset, base, model_id, options, name = self._validate_common(body, existing)
            secret = existing.secret if existing is not None else ""
            protected = existing.protected if existing is not None else None
            base_changed = existing is not None and base != existing.config.base_url
            if "apiKey" in body:
                raw_key = body.get("apiKey")
                if raw_key is None:
                    pass
                elif not isinstance(raw_key, str):
                    raise AgentError("INVALID_REQUEST", "apiKey 必须是文本。")
                elif raw_key.strip() == "":
                    secret, protected = "", None
                else:
                    candidate = raw_key.strip()
                    if not _KEY_RE.match(candidate):
                        raise AgentError("INVALID_REQUEST",
                                         "API Key 含有无法发送的字符（只接受可见 ASCII）。")
                    secret = candidate
                    protected = self.protector.protect(candidate) if self._protection_available else None
            elif base_changed:
                # Never re-send an existing credential to a newly typed endpoint.
                secret, protected = "", None
            if secret and protected is None:
                self._notice = "当前平台没有可用的安全密钥存储，API Key 只在本次运行内有效。"
            if not secret:
                protected = None
            changed_id = profile_id or f"profile-{uuid.uuid4().hex[:10]}"
            config = ProfileConfig(
                id=changed_id, name=name, kind=kind, preset=preset,
                base_url=base, model_id=model_id,
                has_api_key=bool(secret), masked_key=mask_key(secret) or None,
                options=options, read_only=False,
                created_at=existing.config.created_at if existing else _now(),
            )
            self._profiles[changed_id] = _Stored(config=config, secret=secret,
                                                 protected=protected)
            if self._active_id is None or existing is None:
                self._active_id = changed_id
            self._write()
            return config

    def delete(self, profile_id: str) -> None:
        with self._lock:
            stored = self._profiles.get(profile_id)
            if stored is None:
                raise AgentError("PROFILE_NOT_FOUND", f"找不到模型配置 {profile_id}。")
            if stored.config.read_only:
                raise AgentError("UNSUPPORTED_CAPABILITY", "环境变量提供的配置不能删除。")
            del self._profiles[profile_id]
            if self._active_id == profile_id:
                self._active_id = next(iter(self._profiles), None)
            self._write()

    def activate(self, profile_id: str) -> ProfileConfig:
        with self._lock:
            stored = self._profiles.get(profile_id)
            if stored is None:
                raise AgentError("PROFILE_NOT_FOUND", f"找不到模型配置 {profile_id}。")
            self._active_id = profile_id
            self._write()
            return stored.config

    def clear_active_secret(self) -> Dict[str, Any]:
        with self._lock:
            if self._active_id is None:
                raise AgentError("PROVIDER_NOT_CONFIGURED", "尚未配置模型。")
            stored = self._profiles[self._active_id]
            if stored.config.read_only:
                raise AgentError("UNSUPPORTED_CAPABILITY", "环境变量提供的配置不能修改。")
            stored.secret, stored.protected = "", None
            stored.config = ProfileConfig(
                id=stored.config.id, name=stored.config.name,
                kind=stored.config.kind, preset=stored.config.preset,
                base_url=stored.config.base_url, model_id=stored.config.model_id,
                has_api_key=False, masked_key=None, options=stored.config.options,
                read_only=False, created_at=stored.config.created_at)
            self._write()
            return self.status()

    # -- unsaved candidate -------------------------------------------------

    def candidate(self, body: Mapping[str, Any], *,
                  require_model: bool = True) -> ResolvedProfile:
        """Validate an unsaved configuration for an explicit connection test.

        Never writes the settings file and never reuses a stored key for a
        different endpoint: the caller passes the key it wants tested.
        ``require_model=False`` is used by ``POST /models`` so users can fetch
        the model list before typing a model ID.
        """

        kind = body.get("kind")
        if kind not in ("cloud", "local", "mock"):
            raise AgentError("INVALID_REQUEST", "provider kind 必须是 cloud、local 或 mock。")
        preset_id = body.get("preset") or "custom"
        if not isinstance(preset_id, str) or len(preset_id) > 60:
            raise AgentError("INVALID_REQUEST", "preset 不合法。")
        if kind == "mock":
            base = ""
            model_id = _validate_model_id(body.get("modelId") or "mock-echo")
        else:
            base = canonical_base_url(body.get("baseUrl"))
            validate_target(kind, base)
            raw_model = body.get("modelId")
            if not require_model and (raw_model is None or (isinstance(raw_model, str) and raw_model.strip() == "")):
                model_id = ""
            else:
                model_id = _validate_model_id(raw_model)
        raw_key = body.get("apiKey")
        secret = ""
        if raw_key is not None:
            if not isinstance(raw_key, str):
                raise AgentError("INVALID_REQUEST", "apiKey 必须是文本。")
            secret = raw_key.strip()
            if secret and not _KEY_RE.match(secret):
                raise AgentError("INVALID_REQUEST",
                                 "API Key 含有无法发送的字符（只接受可见 ASCII）。")
        if kind == "cloud" and not secret:
            raise AgentError("API_KEY_MISSING", "测试云模型需要填写 API Key。")
        options = parse_options(body.get("options"))
        config = ProfileConfig(
            id="candidate", name="candidate", kind=kind, preset=preset_id,
            base_url=base, model_id=model_id, has_api_key=bool(secret),
            masked_key=mask_key(secret) or None, options=options,
            read_only=True, created_at=_now(),
        )
        return ResolvedProfile(config=config, api_key=secret)
