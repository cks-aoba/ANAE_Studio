/**
 * Form model for the model-settings panel.
 *
 * The backend is authoritative: every rule here exists so the user sees an
 * error before a round-trip, and the server repeats the same checks. Keep the
 * two in sync when a rule changes (services/anae-api/anae_agent/config.py and
 * urls.py).
 */

import type {
  AgentProfile,
  AgentProfileInput,
  AgentProviderKind,
  AgentProviderPreset,
} from "../../../../../packages/anae-api-client/src/index.ts";
import type { AgentWorkMode } from "./chat-model.ts";

export interface ProfileDraft {
  readonly id?: string;
  readonly name: string;
  readonly kind: AgentProviderKind;
  readonly preset: string;
  readonly baseUrl: string;
  readonly modelId: string;
  /** Empty means "keep the stored key" (edit) or "no key" (create/local). */
  readonly apiKey: string;
  readonly temperature: string;
  readonly topP: string;
  readonly maxOutputTokens: string;
  readonly timeoutMs: string;
  /** Send the service's thinking switch (Qwen enable_thinking / DeepSeek thinking / OpenRouter reasoning). */
  readonly thinking: boolean;
}

export type DraftErrors = Partial<Record<keyof ProfileDraft | "options", string>>;

export function emptyDraft(kind: AgentProviderKind = "cloud"): ProfileDraft {
  return {
    name: "",
    kind,
    preset: "custom",
    baseUrl: "",
    modelId: "",
    apiKey: "",
    temperature: "",
    topP: "",
    maxOutputTokens: "",
    timeoutMs: "",
    thinking: false,
  };
}

export function draftFromPreset(preset: AgentProviderPreset, sequence: number): ProfileDraft {
  return {
    ...emptyDraft(preset.kind),
    name: `${preset.label} ${sequence}`,
    preset: preset.id,
    baseUrl: preset.defaultBaseUrl,
    modelId: preset.defaultModel,
  };
}

export function draftFromProfile(profile: AgentProfile): ProfileDraft {
  const options = profile.options;
  return {
    id: profile.id,
    name: profile.name,
    kind: profile.kind,
    preset: profile.preset,
    baseUrl: profile.baseUrl,
    modelId: profile.modelId,
    apiKey: "",
    temperature: options.temperature === null || options.temperature === undefined ? "" : String(options.temperature),
    topP: options.top_p === null || options.top_p === undefined ? "" : String(options.top_p),
    maxOutputTokens: options.max_output_tokens === null || options.max_output_tokens === undefined ? "" : String(options.max_output_tokens),
    timeoutMs: options.timeout_ms === null || options.timeout_ms === undefined ? "" : String(options.timeout_ms),
    thinking: options.thinking === true,
  };
}

/** Drop blank advanced fields so the backend stores "unset", not zero. */
export function draftToInput(draft: ProfileDraft): AgentProfileInput {
  const options: Record<string, number | boolean> = {};
  if (draft.temperature.trim() !== "") options["temperature"] = Number(draft.temperature);
  if (draft.topP.trim() !== "") options["topP"] = Number(draft.topP);
  if (draft.maxOutputTokens.trim() !== "") options["maxOutputTokens"] = Number(draft.maxOutputTokens);
  if (draft.timeoutMs.trim() !== "") options["timeoutMs"] = Number(draft.timeoutMs);
  if (draft.thinking) options["thinking"] = true;
  return {
    name: draft.name.trim(),
    kind: draft.kind,
    preset: draft.preset,
    baseUrl: draft.baseUrl.trim(),
    modelId: draft.modelId.trim(),
    ...(draft.apiKey === "" ? {} : { apiKey: draft.apiKey }),
    ...(Object.keys(options).length === 0 ? {} : { options }),
  };
}

const MODEL_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$/;
const KEY_PATTERN = /^[!-~]{1,4096}$/;

export function hostIsPrivate(hostname: string): boolean {
  const host = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  if (host === "localhost" || host === "::1" || host === "0:0:0:0:0:0:0:1") return true;
  if (host.endsWith(".localhost") || host.endsWith(".local") || host.endsWith(".internal")
    || host.endsWith(".lan")) return true;
  if (/^127\./.test(host)) return true;
  if (/^10\./.test(host)) return true;
  if (/^192\.168\./.test(host)) return true;
  const match = /^172\.(\d{1,3})\./.exec(host);
  if (match !== null) {
    const second = Number(match[1]);
    if (second >= 16 && second <= 31) return true;
  }
  if (/^169\.254\./.test(host)) return true;
  return false;
}

export function normalizeBaseUrlClient(raw: string): string {
  const text = raw.trim();
  if (text === "") return "";
  try {
    const url = new URL(text);
    let path = url.pathname.replace(/\/+$/, "");
    if (path.toLowerCase().endsWith("/chat/completions")) {
      path = path.slice(0, -"/chat/completions".length).replace(/\/+$/, "");
    }
    if (path === "") path = "/v1";
    return `${url.protocol.toLowerCase()}//${url.host.toLowerCase()}${path}`;
  } catch {
    return text;
  }
}

function parseNumber(value: string): number | null {
  if (value.trim() === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : Number.NaN;
}

/** Client-side mirror of the backend validation; returns i18n-ready keys. */
export function validateDraft(draft: ProfileDraft): DraftErrors {
  const errors: DraftErrors = {};
  if (draft.name.trim().length > 60) errors.name = "nameTooLong";
  if (draft.kind !== "mock") {
    const base = draft.baseUrl.trim();
    if (base === "") {
      errors.baseUrl = "baseUrlRequired";
    } else {
      try {
        const url = new URL(base);
        if (url.protocol !== "http:" && url.protocol !== "https:") {
          errors.baseUrl = "baseUrlScheme";
        } else if (url.username !== "" || url.password !== "") {
          errors.baseUrl = "baseUrlCredentials";
        } else if (url.search !== "" || url.hash !== "") {
          errors.baseUrl = "baseUrlQuery";
        } else if (draft.kind === "local" && !hostIsPrivate(url.hostname)) {
          errors.baseUrl = "localHostRequired";
        } else if (draft.kind === "cloud" && url.protocol !== "https:" && !hostIsPrivate(url.hostname)) {
          errors.baseUrl = "cloudHttpsRequired";
        }
      } catch {
        errors.baseUrl = "baseUrlInvalid";
      }
    }
  }
  const model = draft.modelId.trim();
  if (model === "") errors.modelId = "modelRequired";
  else if (!MODEL_PATTERN.test(model)) errors.modelId = "modelPattern";
  if (draft.apiKey !== "" && !KEY_PATTERN.test(draft.apiKey)) errors.apiKey = "apiKeyChars";
  const temperature = parseNumber(draft.temperature);
  if (temperature !== null && (Number.isNaN(temperature) || temperature < 0 || temperature > 2)) {
    errors.options = "temperatureRange";
  }
  const topP = parseNumber(draft.topP);
  if (topP !== null && (Number.isNaN(topP) || topP < 0 || topP > 1)) {
    errors.options = errors.options ?? "topPRange";
  }
  const maxTokens = parseNumber(draft.maxOutputTokens);
  if (maxTokens !== null && (Number.isNaN(maxTokens) || maxTokens < 1 || maxTokens > 32768 || !Number.isInteger(maxTokens))) {
    errors.options = errors.options ?? "maxTokensRange";
  }
  const timeout = parseNumber(draft.timeoutMs);
  if (timeout !== null && (Number.isNaN(timeout) || timeout < 1000 || timeout > 600000 || !Number.isInteger(timeout))) {
    errors.options = errors.options ?? "timeoutRange";
  }
  return errors;
}

export function hasErrors(errors: DraftErrors): boolean {
  return Object.keys(errors).length > 0;
}

/** True when the key field must be filled for the draft to be usable. */
export function draftNeedsKey(draft: ProfileDraft, existing: AgentProfile | undefined): boolean {
  if (draft.kind !== "cloud") return false;
  if (draft.apiKey !== "") return false;
  return existing?.hasApiKey !== true;
}

export function profileStatusLabelKey(profile: AgentProfile, activeId: string | null): string {
  if (profile.readOnly) return "model.profile.envReadOnly";
  if (profile.kind === "mock") return "model.profile.mockMode";
  if (profile.id === activeId) return "model.profile.active";
  return "model.profile.saved";
}

export function describeEndpoint(profile: AgentProfile): string {
  if (profile.kind === "mock") return "mock";
  try {
    return new URL(profile.baseUrl).host;
  } catch {
    return profile.baseUrl;
  }
}

/**
 * Built-in copy of the provider presets. The server list is authoritative and
 * carries the verification notes; this copy keeps the template selector usable
 * when the provider request has not arrived yet, so the menu is never empty.
 */
export const FALLBACK_PROVIDER_PRESETS: readonly AgentProviderPreset[] = [
  { id: "openai", label: "OpenAI", kind: "cloud", defaultBaseUrl: "https://api.openai.com/v1", defaultModel: "", requiresApiKey: true, verified: false, note: "OpenAI Chat Completions 兼容协议。" },
  { id: "gemini", label: "Google Gemini", kind: "cloud", defaultBaseUrl: "https://generativelanguage.googleapis.com/v1beta/openai", defaultModel: "", requiresApiKey: true, verified: false, note: "Google Gemini OpenAI 兼容协议（/v1beta/openai）。" },
  { id: "deepseek", label: "DeepSeek", kind: "cloud", defaultBaseUrl: "https://api.deepseek.com/v1", defaultModel: "", requiresApiKey: true, verified: false, note: "DeepSeek 兼容协议。" },
  { id: "qwen", label: "Qwen / DashScope", kind: "cloud", defaultBaseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1", defaultModel: "", requiresApiKey: true, verified: false, note: "DashScope 兼容模式。" },
  { id: "qwen-beijing", label: "Qwen / Model Studio (Beijing)", kind: "cloud", defaultBaseUrl: "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1", defaultModel: "qwen3.8-omni-flash", requiresApiKey: true, verified: false, note: "阿里云百炼北京地域兼容模式；文本模式自动发送 modalities=[\"text\"]。" },
  { id: "openrouter", label: "OpenRouter", kind: "cloud", defaultBaseUrl: "https://openrouter.ai/api/v1", defaultModel: "", requiresApiKey: true, verified: false, note: "OpenRouter 兼容协议。" },
  { id: "ollama", label: "Ollama (Local)", kind: "local", defaultBaseUrl: "http://127.0.0.1:11434/v1", defaultModel: "", requiresApiKey: false, verified: false, note: "Ollama OpenAI 兼容接口。" },
  { id: "lmstudio", label: "LM Studio (Local)", kind: "local", defaultBaseUrl: "http://127.0.0.1:1234/v1", defaultModel: "", requiresApiKey: false, verified: false, note: "LM Studio OpenAI 兼容接口。" },
  { id: "custom", label: "Custom (Cloud)", kind: "cloud", defaultBaseUrl: "", defaultModel: "", requiresApiKey: true, verified: false, note: "任意云端 OpenAI-compatible Endpoint，必须使用 https。" },
  { id: "custom-local", label: "Custom (Local / LAN)", kind: "local", defaultBaseUrl: "", defaultModel: "", requiresApiKey: false, verified: false, note: "回环或局域网兼容服务，可无密钥。" },
  { id: "mock", label: "Mock (Test Mode)", kind: "mock", defaultBaseUrl: "", defaultModel: "mock-echo", requiresApiKey: false, verified: true, note: "仅用于测试与界面开发。" },
];

export function providerPresets(loaded: readonly AgentProviderPreset[]): readonly AgentProviderPreset[] {
  return loaded.length > 0 ? loaded : FALLBACK_PROVIDER_PRESETS;
}

/** What the form will actually POST, so a wrong path is visible before saving. */
export function endpointPreview(draft: ProfileDraft): string {
  if (draft.kind === "mock") return "mock://local";
  const base = normalizeBaseUrlClient(draft.baseUrl);
  if (base === "") return "";
  return `POST ${base}/chat/completions`;
}

export interface WorkModeOption {
  readonly id: AgentWorkMode;
  readonly titleKey: string;
  readonly descKey: string;
}

export const WORK_MODE_OPTIONS: readonly WorkModeOption[] = [
  { id: "manual", titleKey: "model.mode.manual", descKey: "model.mode.manualDesc" },
  { id: "agent", titleKey: "model.mode.agent", descKey: "model.mode.agentDesc" },
  { id: "advanced", titleKey: "model.mode.advanced", descKey: "model.mode.advancedDesc" },
];
