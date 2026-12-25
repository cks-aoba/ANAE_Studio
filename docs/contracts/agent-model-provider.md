# ANAE Agent Model Provider API · `anae-agent/1`

Status: candidate contract submitted by M3-01 (mock integration verified,
live providers pending). The sound-graph HTTP contract in
[`anae-http-api.md`](anae-http-api.md) is unchanged; this document only adds the
model-provider family under `/api/anae/v1/agent`.

Base path: `/api/anae/v1/agent`. JSON responses reuse the service envelope
`{"ok": true, "value": ...}` / `{"ok": false, "error": {...}}`. Every response is
`Cache-Control: no-store`. Run events are delivered as Server-Sent Events
(§6). Endpoints are served by `services/anae-api`; the provider implementation
lives in `services/anae-api/anae_agent` and is the only code that ever holds a
model credential.

The contract is **provider-neutral**: the browser never parses a vendor
response. One OpenAI-compatible adapter covers cloud services and local
compatible services; a mock adapter exists for tests and is always labelled.

## 1. Security and target rules

- A profile's API key is stored by the backend only. No endpoint returns it.
  Status carries `hasApiKey`, `maskedKey` (last four characters) and
  `keyStorage` (`protected` = Windows DPAPI, `session` = memory only).
- Windows uses DPAPI (`CryptProtectData`, current user). Other platforms and
  environments without protection degrade to session-only keys and report
  `keyStorage: "session"` plus a `notice`. Plaintext keys are never written.
- The browser never stores a key. The retired prototype's `anae.agentSettings`
  localStorage record is deleted on load; only the work mode survives.
- Base URLs are normalised (`.../`, `/v1`, `/v1/chat/completions` and
  `/v1/models` variants resolve to one canonical form) and validated:
  - `local` profiles accept loopback (`127.0.0.0/8`, `::1`, `localhost`) and
    private/mDNS hosts only;
  - `cloud` profiles require `https` unless the host is loopback;
  - URLs with userinfo, query strings or fragments are rejected.
- Credentials are attached only to the normalised target. Redirects are
  refused (`URL_NOT_ALLOWED`), so a key cannot be forwarded to another host.
- Changing a profile's `baseUrl` clears its stored key unless the same request
  also supplies a new `apiKey`. An existing key is never sent to a newly typed
  endpoint.
- No automatic retries on streaming responses (double billing). The
  `retryable` flag only tells the UI it may offer a manual retry.

## 2. Provider presets

`GET /providers` returns the protocol presets the settings panel offers:

```json
{
  "providers": [
    { "id": "openai", "label": "OpenAI", "kind": "cloud",
      "defaultBaseUrl": "https://api.openai.com/v1", "defaultModel": "",
      "requiresApiKey": true, "verified": false,
      "note": "OpenAI Chat Completions 兼容协议。本环境未用真实密钥验证；模型列表与能力以服务端返回为准。" }
  ],
  "capabilityNote": "本轮只接入真实模型的流式对话；模型不能修改 SoundGraph，也不能渲染音频。"
}
```

`verified` stays `false` until a real authorised key has verified that service
in this environment. The Studio displays the note; compatibility is not
claimed. Presets: `openai`, `deepseek`, `qwen`, `openrouter`, `ollama`,
`lmstudio`, `qwen-beijing` (Alibaba Cloud Model Studio Beijing, compatible
mode), `custom` (cloud), `custom-local`, `mock`.

Preset-specific request fields are sent only for the presets that document
them, never guessed for arbitrary endpoints:

| Preset | Extra request fields |
| --- | --- |
| `qwen`, `qwen-beijing` | model id containing `omni` → `modalities: ["text"]`; streaming → `stream_options: {include_usage: true}`; thinking option → `enable_thinking: true/false`; JSON mode → `response_format: {"type":"json_object"}` (M3-05b, only when the host requests it) |
| `openai` | JSON mode → `response_format: {"type":"json_object"}` when requested |
| `deepseek` | JSON mode → `response_format: {"type":"json_object"}` when requested |
| `deepseek` | thinking option → `thinking: {type: "enabled"|"disabled"}` |
| `openrouter` | thinking option → `reasoning: {enabled: true/false}` |
| others | none |

Reasoning text returned by a service (`reasoning_content`, `reasoning` or
`reasoning_details`) is parsed into a separate channel and never concatenated
into the assistant answer.

### 2.1 Structured stages, thinking and JSON mode (M3-05b)

Real-provider runs showed that hybrid models (e.g. Qwen 3.8 Omni Flash on
`qwen-beijing`) think by default: the default call spent ~194 s and hit the
output limit before a complete plan was visible. The host therefore resolves a
per-stage policy (`model_params.py`) and reports the facts in
`model.params` on every plan/draft:

| Stage | Default `maxTokens` | Thinking | JSON mode | Timeout |
| --- | --- | --- | --- | --- |
| `router` | 600 | off | yes | 30 s |
| `plan` | 4096 | off | yes | 180 s |
| `plan-repair` | 6000 | off | yes | 180 s |
| `edit-plan` | 3000 | off | yes | 120 s |
| `generate` | 6000 | off | yes | 240 s |

- A user profile setting wins: explicit `options.thinking: true` turns thinking
  on for structured stages (with larger budgets, e.g. plan 8192/300 s) and is
  reported as `thinkingSource: "profile"`; `false` is honoured too.
- `maxTokensSource`/`timeoutSource` can be `profile`, `default` or
  `default-thinking`; clamping is still reported in `clamped`.
- `response_format` is sent only for presets that document it (`openai`,
  `qwen`, `qwen-beijing`, `deepseek`); `jsonMode` in `model.params` records
  whether the host asked. A custom endpoint never receives a guessed field.
- Empty assistant content is a distinct, retryable failure: `EMPTY_CONTENT`
  (HTTP 502). `detail` carries only sanitized facts such as
  `finish_reason=length;empty_content;reasoning_chars=…`; reasoning text is
  never copied into `message`/`detail` or the Studio.
- A timeout while waiting for the response maps to `READ_TIMEOUT` with the
  configured seconds, not `CONNECT_TIMEOUT`.
- Real verification (2026-12-15, `preset=deepseek`, `baseUrl=https://api.deepseek.com/v1`,
  model `deepseek-flash`): the host's structured calls sent
  `thinking: {"type":"disabled"}` and `response_format: {"type":"json_object"}`; all
  accepted, `finish_reason=stop`, `reasoningChars=0`. Qwen `qwen3.8-omni-flash`
  accepted `enable_thinking=false` + JSON mode as well; its default thinking mode
  was the reproduced failure cause.

## 3. Settings

### Status — `GET /settings`

```json
{
  "contractVersion": "anae-agent/1",
  "activeProfileId": "profile-abc123",
  "profiles": [
    { "id": "profile-abc123", "name": "Cloud A", "kind": "cloud",
      "preset": "openai", "baseUrl": "https://api.openai.com/v1",
      "modelId": "gpt-test", "hasApiKey": true, "maskedKey": "…cdef",
      "options": {"temperature": 0.4}, "readOnly": false,
      "createdAt": "2026-12-13T10:00:00Z" }
  ],
  "configured": true,
  "keyStorage": "protected",
  "settingsPersistent": true,
  "settingsPath": "C:\\Users\\<user>\\AppData\\Local\\ANAE\\agent-profiles-v1.json",
  "loadFailed": false,
  "notice": null
}
```

An environment-provided profile (`ANAE_AGENT_BASE_URL`, `ANAE_AGENT_MODEL`,
optional `ANAE_AGENT_API_KEY`, `ANAE_AGENT_TIMEOUT_MS`) appears with
`readOnly: true` and is the default profile when no saved profile exists.

### Create / update

- `POST /settings/profiles` — create. A new profile becomes active.
- `PATCH /settings/profiles/{id}` — update.
- `DELETE /settings/profiles/{id}` — delete.
- `POST /settings/active` — `{"profileId": "..."}` switches the current model.
- `DELETE /settings/active/secret` — clears the stored key of the active
  profile.

Body (`AgentProfileInput`):

```json
{ "name": "Local Ollama", "kind": "local", "preset": "ollama",
  "baseUrl": "http://127.0.0.1:11434/v1", "modelId": "qwen2.5:7b",
  "apiKey": "sk-...",
  "options": { "temperature": 0.4, "topP": 0.9, "maxOutputTokens": 512,
               "timeoutMs": 120000, "thinking": false } }
```

`kind` ∈ `cloud | local | mock`. `apiKey` semantics on update: omitted = keep
(only while `baseUrl` is unchanged), `""` = clear, non-empty = replace.
`options` ranges: temperature 0–2, topP 0–1, maxOutputTokens 1–32768,
timeoutMs 1000–600000; `thinking` is a boolean that asks the service to enable
its thinking mode (§2 preset table).

`mock` profiles are a test mode: `baseUrl` is ignored, the reply is generated
locally and marked `synthetic`. The host never falls back to mock when a real
profile is missing.

### Connection test — `POST /settings/test`

Body is either `{"profileId": "..."}` (test the saved profile) or unsaved
candidate fields (`kind`, `baseUrl`, `modelId`, optional `apiKey`/`options`).
The call is always user-triggered; the host performs no background probing.
A failed test is still an HTTP 200 value:

```json
{ "ok": false, "message": "API Key 无效或没有调用权限…", "model": null,
  "latencyMs": 120, "detail": "HTTP 401: …", "profileId": "profile-abc123",
  "capabilities": { "streaming": true, "tools": false, "model_listing": true,
                    "usage_reporting": true, "supported_parameters": ["temperature","top_p","max_tokens"] } }
```

Cloud candidates without a key are rejected with `API_KEY_MISSING` (422) before
any network request.

### Models and capabilities

- `GET /models?profileId=` — `{"models": [{"id": "..."}], "supported": true}`.
  When the service has no listing endpoint, `supported` is `false` and the UI
  asks for a manual model ID (HTTP 200, not an error).
- `POST /models` — list models for **unsaved** form fields:
  `{"kind","preset","baseUrl","modelId","apiKey"?,"options"?,"profileId"?}`.
  Nothing is written. When `profileId` is supplied, the endpoint/model are
  unchanged and no `apiKey` is given, the stored key is reused for this one
  explicit request.
- `GET /capabilities?profileId=` — what the adapter will actually negotiate.
  `tools` is `false` in M3-01 and the adapter refuses tool definitions instead
  of silently ignoring them. `reasoning: true` means provider reasoning is
  surfaced separately when the service returns it.

## 4. Conversations

- `POST /conversations` — create; `{"title": ""}` optional.
- `GET /conversations` — `{"conversations": [{id,title,messageCount,lastStatus,...}]}`.
- `GET /conversations/{id}` — full conversation:

```json
{ "id": "conv-…", "title": "第一句用户消息", "createdAt": "…", "updatedAt": "…",
  "messages": [
    { "id": "msg-…", "role": "user", "text": "你好", "createdAt": "…",
      "runId": "run-…", "status": "sent", "model": null, "provider": null,
      "usage": null, "error": null, "attachments": [{"kind":"image","name":"a.png"}] },
    { "id": "msg-…", "role": "assistant", "text": "回复…", "createdAt": "…",
      "runId": "run-…", "status": "completed", "model": "fake-chat",
      "provider": "openai-compatible", "reasoning": "模型返回的思考内容",
      "usage": {...}, "error": null, "attachments": [] }
  ] }
```

Assistant `status` ∈ `completed | cancelled | failed`; `cancelled` keeps the
partial text, `failed` carries `error`. Conversations live in the service
process: a restart removes them and the Studio starts a new conversation after
a `CONVERSATION_NOT_FOUND`. The browser remembers only the conversation id.
`reasoning` is provider-supplied thinking text kept apart from `text`; UIs must
show it in a separate, clearly labelled block, never as the answer.

### Send — `POST /conversations/{id}/messages`

```json
{ "text": "请介绍当前能力", "attachments": [{"kind": "image", "name": "a.png"}],
  "profileId": "optional-profile", "thinking": true }
```

Response: `{"runId": "...", "conversationId": "...", "userMessageId": "...",
"providerId": "openai-compatible", "kind": "local", "model": "fake-chat"}`.

- `text` length 1–8000; at most 4 attachments; only `kind` and `name` are
  forwarded — never file content in M3-01.
- `thinking` (optional boolean) overrides the profile's thinking option for this
  one message. Omitted = use the profile setting. The Studio exposes it as a
  toggle beside the send button.
- One active run per conversation; a second send returns 409 `RUN_ACTIVE`
  before any user message is stored.
- Without a usable profile the call fails with `PROVIDER_NOT_CONFIGURED`
  (422) and stores nothing. There is no mock fallback.

Context: the host sends a truthful system prompt stating that this stage cannot
edit the project, render audio or read attachments, then at most the latest 20
messages and 24,000 characters of history (older turns are trimmed). The
`model.requested` event reports the exact figures.

## 5. Runs

- `GET /runs/{runId}` — full snapshot: `runId, conversationId, status,
  terminal, providerId, kind, profileId, model, createdAt, finishedAt, usage,
  finishReason, firstTokenMs, latencyMs, error, events[]`.
- `POST /runs/{runId}/cancel` — user cancellation. The endpoint appends
  `agent.cancelled` and persists the partial answer immediately; a second call
  is idempotent. The provider response is closed, so no further tokens are
  generated.
- `GET /stats` — counters since process start: total runs by status, per
  `provider:kind` run/completion/cancellation/failure counts, reported token
  totals, unknown-usage counts, first-token samples and latency totals. Values a
  provider did not report are counted as unknown, never as zero usage.

## 6. Event stream (SSE)

`GET /runs/{runId}/events?after=<sequence>` returns
`text/event-stream`. Frames:

```
id: 3
data: {"eventId":"run-…:3","runId":"run-…","conversationId":"conv-…",
       "sequence":3,"timestamp":"2026-12-13T10:00:00Z","type":"model.delta",
       "payload":{"text":"Hel"}}

```

`: ping` comment frames keep proxies alive and are not agent events. The stream
ends after a terminal event. `after` resumes from a sequence; events with a
sequence ≤ `after` are not replayed. Clients must additionally ignore duplicate
or out-of-order sequences and events whose `runId` differs from the run they
are following.

The event envelope, event types, payload definitions, terminal rules and the
reserved future event set are frozen in
[`agent-execution-events.md`](agent-execution-events.md).

## 7. Errors

`{"ok": false, "error": {"code", "message", "retryable", "detail"?}}`; messages
are user-facing, `detail` is a short sanitised diagnostic that never contains a
key. HTTP mapping:

| Code | HTTP | Meaning |
| --- | --- | --- |
| `INVALID_REQUEST` | 422 | Bad field, range or body shape |
| `URL_NOT_ALLOWED` | 422 | Target violates the URL/scope rules (including redirects) |
| `PROVIDER_NOT_CONFIGURED` | 422 | No usable profile; configure a model |
| `API_KEY_MISSING` | 422 | Cloud profile has no key |
| `API_KEY_INVALID` | 401 | Provider rejected the credential |
| `MODEL_NOT_FOUND` | 404 | Unknown model or wrong endpoint path |
| `PROFILE_NOT_FOUND` | 404 | Unknown profile id |
| `CONVERSATION_NOT_FOUND` | 404 | Unknown/removed conversation |
| `RUN_NOT_FOUND` | 404 | Unknown run id |
| `RUN_ACTIVE` | 409 | A run is still generating in this conversation |
| `CREDENTIAL_STORAGE_UNAVAILABLE` | 409 | Secure persistence unavailable |
| `PROVIDER_UNREACHABLE` | 502 | Connection failed (service down, DNS, TLS) |
| `CONNECT_TIMEOUT` | 504 | Connect timed out |
| `READ_TIMEOUT` | 504 | Timed out waiting for the model response/stream; generation aborted |
| `RATE_LIMITED` | 429 | Upstream 429 |
| `PROVIDER_ERROR` | 502 | Upstream 5xx or in-band stream error |
| `CONTEXT_LENGTH_EXCEEDED` | 422 | Context over the model limit |
| `UNSUPPORTED_CAPABILITY` | 422 | Tools/list/parameter the target cannot do |
| `INVALID_RESPONSE` | 502 | Malformed upstream JSON/SSE, or missing assistant content without a length/thinking explanation |
| `EMPTY_CONTENT` | 502 | Provider completed with no usable assistant text (reasoning-only or output limit reached before content); retryable, sanitized `detail` |
| `STREAM_INTERRUPTED` | 502 | Stream ended without completion; not auto-retried |
| `CANCELLED` | 408 | Cancelled |
| `INTERNAL` | 500 | Unclassified host failure |

## 8. Limits (M3-01)

- No tool calling and no multimodal content upload. JSON object mode is
  requested only for documented presets and only on the host's structured
  stages (M3-05b); it is not an arbitrary user-supplied `response_format`.
- No automatic retries at the transport layer; no background polling; no silent
  mock fallback. The draft pipeline's single bounded plan/generation repair is
  a host-level, event-visible decision (see `agent-execution-events.md`).
- Streaming is one HTTP response per run; no WebSocket/message broker.
- Conversations, runs and statistics are in-memory (single-process service).
- Provider-reported reasoning text (`reasoning_content`) is kept separate
  from the answer and displayed in a collapsed disclosure when available.

### 自动听音反馈

普通 Studio 草稿任务按模型音频能力自动启用，无独立请求开关。当前识别官方预设地址上的 Qwen 3.8 Omni Flash 与 GPT Audio、GPT-4o Audio Preview 系列。仅视觉能力不启用。ANAE_QWEN_AUDIO_REVIEW=0 可在服务端禁用。纯合成工程最多发送开头 10 秒单声道 48 kHz PCM16，含素材、采样绑定、采样播放器或子图定义时跳过。录音不写入聊天和历史。模型调用另行计费。

新建任务最多追加一次听评修订和一次原版与候选对照。只允许修改新增节点的参数和包络，重新执行校验和隔离构建。对照取同一时间范围，每侧最多 4.75 秒，中间静音半秒。优先覆盖发生波形变化的片段，无法覆盖时选择差异能量最高的连续窗口。自动采用新版要求改动覆盖完整、计划试听时长不超过 10 秒、无已检出的阶段消失且原有活动区间能按时间顺序分别匹配不同的修订版活动区间、通过复测且模型明确推荐新版。编辑任务在规划时听原版，生成后复听两个版本并提供建议，沿用用户确认事务。非音频模型暂未接入 CLAP。

异步草稿任务共用 ANAE_DRAFT_MODEL_CALL_LIMIT 次请求（默认及上限 6，负数或非法值按 0）。规划、修复、建图、听评和复听在进入传输前扣次，失败不退回。路由是独立请求，普通聊天及旧同步入口不受此项限制。这一上限不能代替账户费用限制。
