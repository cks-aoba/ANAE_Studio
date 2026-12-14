import assert from "node:assert/strict";
import { test } from "node:test";
import type { AgentProfile, AgentProviderPreset } from "../../packages/anae-api-client/src/index.ts";
import {
  describeEndpoint,
  draftFromPreset,
  draftFromProfile,
  draftNeedsKey,
  draftToInput,
  emptyDraft,
  endpointPreview,
  hasErrors,
  hostIsPrivate,
  normalizeBaseUrlClient,
  profileStatusLabelKey,
  providerPresets,
  validateDraft,
} from "../../apps/anae-editor/src/studio/agent/settings-model.ts";

const preset: AgentProviderPreset = {
  id: "ollama",
  label: "Ollama (Local)",
  kind: "local",
  defaultBaseUrl: "http://127.0.0.1:11434/v1",
  defaultModel: "",
  requiresApiKey: false,
  verified: false,
  note: "local note",
};

const cloudProfile: AgentProfile = {
  id: "profile-a",
  name: "Cloud A",
  kind: "cloud",
  preset: "openai",
  baseUrl: "https://api.openai.com/v1",
  modelId: "gpt-test",
  hasApiKey: true,
  maskedKey: "…cdef",
  options: { temperature: 0.4, top_p: null, max_output_tokens: 256, timeout_ms: null },
  readOnly: false,
  createdAt: "2026-12-13T00:00:00Z",
};

test("draftFromPreset fills the template and a numbered name", () => {
  const draft = draftFromPreset(preset, 3);
  assert.equal(draft.kind, "local");
  assert.equal(draft.preset, "ollama");
  assert.equal(draft.baseUrl, "http://127.0.0.1:11434/v1");
  assert.equal(draft.name, "Ollama (Local) 3");
  assert.equal(draft.apiKey, "");
});

test("draftFromProfile never includes the stored secret", () => {
  const draft = draftFromProfile(cloudProfile);
  assert.equal(draft.id, "profile-a");
  assert.equal(draft.apiKey, "");
  assert.equal(draft.temperature, "0.4");
  assert.equal(draft.maxOutputTokens, "256");
  assert.equal(draft.timeoutMs, "");
  assert.equal("hasApiKey" in draft, false);
});

test("draftToInput omits blank advanced fields and an empty key", () => {
  const input = draftToInput({
    ...emptyDraft("cloud"),
    name: " A ",
    baseUrl: "https://api.example.com/v1",
    modelId: "m",
  });
  assert.equal(input.name, "A");
  assert.equal(input.apiKey, undefined);
  assert.equal(input.options, undefined);
  const withOptions = draftToInput({
    ...emptyDraft("cloud"),
    baseUrl: "https://api.example.com/v1",
    modelId: "m",
    apiKey: "sk-test-1234",
    temperature: "0.2",
    topP: "0.9",
    maxOutputTokens: "128",
    timeoutMs: "30000",
  });
  assert.equal(withOptions.apiKey, "sk-test-1234");
  assert.deepEqual(withOptions.options,
    { temperature: 0.2, topP: 0.9, maxOutputTokens: 128, timeoutMs: 30000 });
});

test("the thinking switch is only sent when the user enables it", () => {
  const base = {
    ...emptyDraft("cloud"),
    baseUrl: "https://api.example.com/v1",
    modelId: "m",
  };
  assert.equal(draftToInput(base).options, undefined);
  const withThinking = draftToInput({ ...base, thinking: true });
  assert.deepEqual(withThinking.options, { thinking: true });
  const restored = draftFromProfile({ ...cloudProfile, options: { ...cloudProfile.options, thinking: true } });
  assert.equal(restored.thinking, true);
});

test("the endpoint preview shows the exact URL that will be called", () => {
  assert.equal(endpointPreview({ ...emptyDraft("cloud"), baseUrl: "https://api.openai.com/v1/" }),
    "POST https://api.openai.com/v1/chat/completions");
  assert.equal(endpointPreview({ ...emptyDraft("local"), baseUrl: "http://127.0.0.1:11434" }),
    "POST http://127.0.0.1:11434/v1/chat/completions");
  assert.equal(endpointPreview({ ...emptyDraft("cloud"), baseUrl: "" }), "");
  assert.equal(endpointPreview({ ...emptyDraft("mock") }), "mock://local");
});

test("provider presets fall back to a built-in list when the server has not answered", () => {
  const presets = providerPresets([]);
  assert.ok(presets.length >= 10);
  const gemini = presets.find((item) => item.id === "gemini");
  assert.equal(gemini?.defaultBaseUrl, "https://generativelanguage.googleapis.com/v1beta/openai");
  assert.ok(presets.some((preset) => preset.id === "qwen-beijing"));
  assert.ok(presets.some((preset) => preset.id === "mock"));
  const serverList = providerPresets([preset]);
  assert.deepEqual(serverList, [preset]);
});

test("validateDraft accepts a valid cloud draft and rejects unsafe ones", () => {
  const valid = {
    ...emptyDraft("cloud"),
    baseUrl: "https://api.openai.com/v1",
    modelId: "gpt-test",
    apiKey: "sk-test-1234",
  };
  assert.deepEqual(validateDraft(valid), {});
  assert.equal(hasErrors(validateDraft(valid)), false);

  const cases: Array<[Record<string, string>, string]> = [
    [{ baseUrl: "ftp://example.com/v1" }, "baseUrl"],
    [{ baseUrl: "https://user:pass@example.com/v1" }, "baseUrl"],
    [{ baseUrl: "https://example.com/v1?x=1" }, "baseUrl"],
    [{ baseUrl: "http://example.com/v1" }, "baseUrl"],
    [{ baseUrl: "not a url" }, "baseUrl"],
    [{ modelId: "bad model" }, "modelId"],
    [{ apiKey: "key with spaces" }, "apiKey"],
  ];
  for (const [patch, field] of cases) {
    const errors = validateDraft({ ...valid, ...patch } as typeof valid);
    assert.ok(errors[field as keyof typeof errors] !== undefined, JSON.stringify(patch));
  }
});

test("local drafts only accept loopback or LAN addresses", () => {
  const local = {
    ...emptyDraft("local"),
    baseUrl: "http://127.0.0.1:11434/v1",
    modelId: "qwen",
  };
  assert.deepEqual(validateDraft(local), {});
  assert.equal(validateDraft({ ...local, baseUrl: "https://api.openai.com/v1" }).baseUrl, "localHostRequired");
  assert.equal(validateDraft({ ...local, baseUrl: "http://192.168.1.20:1234/v1" }).baseUrl, undefined);
  assert.equal(validateDraft({ ...local, baseUrl: "http://10.1.2.3:8000/v1" }).baseUrl, undefined);
});

test("hostIsPrivate covers loopback, RFC1918 and mDNS names", () => {
  for (const host of ["localhost", "127.0.0.1", "127.5.5.5", "10.0.0.5", "192.168.0.9",
    "172.16.0.1", "172.31.255.1", "169.254.1.1", "mac.local", "studio.internal", "[::1]"]) {
    assert.equal(hostIsPrivate(host), true, host);
  }
  for (const host of ["api.openai.com", "8.8.8.8", "172.32.0.1", "example.com"]) {
    assert.equal(hostIsPrivate(host), false, host);
  }
});

test("client base URL normalisation matches the backend rules", () => {
  assert.equal(normalizeBaseUrlClient("https://api.openai.com/v1/"), "https://api.openai.com/v1");
  assert.equal(normalizeBaseUrlClient("https://api.openai.com"), "https://api.openai.com/v1");
  assert.equal(normalizeBaseUrlClient("https://api.openai.com/v1/chat/completions"),
    "https://api.openai.com/v1");
  assert.equal(normalizeBaseUrlClient("https://openrouter.ai/api/v1"), "https://openrouter.ai/api/v1");
  assert.equal(normalizeBaseUrlClient(""), "");
});

test("draftNeedsKey asks for a key only for a cloud profile without one", () => {
  const cloudDraft = { ...emptyDraft("cloud"), baseUrl: "https://api.example.com/v1", modelId: "m" };
  assert.equal(draftNeedsKey(cloudDraft, undefined), true);
  assert.equal(draftNeedsKey(cloudDraft, cloudProfile), false,
    "an existing profile with a saved key needs no new key");
  assert.equal(draftNeedsKey({ ...cloudDraft, apiKey: "sk-x" }, undefined), false);
  assert.equal(draftNeedsKey({ ...emptyDraft("local"), modelId: "m" }, undefined), false);
});

test("profile labels describe role and endpoint", () => {
  assert.equal(profileStatusLabelKey(cloudProfile, "profile-a"), "model.profile.active");
  assert.equal(profileStatusLabelKey(cloudProfile, "other"), "model.profile.saved");
  assert.equal(profileStatusLabelKey({ ...cloudProfile, kind: "mock", readOnly: false }, "x"),
    "model.profile.mockMode");
  assert.equal(profileStatusLabelKey({ ...cloudProfile, readOnly: true }, "x"),
    "model.profile.envReadOnly");
  assert.equal(describeEndpoint(cloudProfile), "api.openai.com");
  assert.equal(describeEndpoint({ ...cloudProfile, kind: "mock", baseUrl: "" }), "mock");
});
