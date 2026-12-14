import assert from "node:assert/strict";
import { test } from "node:test";
import type {
  AgentConversationMessage,
  AgentEvent,
  AgentTokenUsage,
} from "../../packages/anae-api-client/src/index.ts";
import {
  createAgentRunView,
  elapsedSeconds,
  formatUsage,
  groupTurns,
  isTerminal,
  isWorking,
  legacyModeFromSettings,
  parseWorkMode,
  reduceAgentEvent,
  shouldAutoScroll,
  type AgentRunView,
} from "../../apps/anae-editor/src/studio/agent/chat-model.ts";
import { AGENT_ERROR_KEYS, agentErrorKey } from "../../apps/anae-editor/src/studio/agent/error-keys.ts";
import { translate } from "../../apps/anae-editor/src/i18n/index.ts";

function event(sequence: number, type: AgentEvent["type"], payload: object,
               runId = "run-1"): AgentEvent {
  return {
    eventId: `${runId}:${sequence}`,
    runId,
    conversationId: "conv-1",
    sequence,
    timestamp: "2026-12-13T10:00:00Z",
    type,
    payload: payload as Readonly<Record<string, unknown>>,
  };
}

function usage(payload: Partial<AgentTokenUsage> = {}): AgentTokenUsage {
  return {
    input_tokens: 10,
    output_tokens: 5,
    total_tokens: 15,
    reported: true,
    synthetic: false,
    ...payload,
  };
}

function apply(view: AgentRunView, events: AgentEvent[], now = 1_000): AgentRunView {
  return events.reduce((current, item) => reduceAgentEvent(current, item, now), view);
}

test("reduceAgentEvent follows started → requested → deltas → completed", () => {
  const started = apply(createAgentRunView(), [
    event(1, "agent.started", { providerId: "openai-compatible", model: "m", mock: false }),
    event(2, "model.requested", {
      model: "m", providerId: "openai-compatible",
      context: { messages: 3, characters: 120, trimmedMessages: 1 },
    }),
    event(3, "model.delta", { text: "Hel" }),
    event(4, "model.delta", { text: "lo" }),
    event(5, "model.usage", usage()),
    event(6, "model.completed", { latencyMs: 400, firstTokenMs: 120, finishReason: "stop" }),
    event(7, "agent.completed", { usage: usage(), finishReason: "stop", latencyMs: 420 }),
  ], 5_000);
  assert.equal(started.phase, "completed");
  assert.equal(started.text, "Hello");
  assert.equal(started.model, "m");
  assert.equal(started.provider, "openai-compatible");
  assert.deepEqual(started.context, { messages: 3, characters: 120, trimmedMessages: 1 });
  assert.equal(started.firstTokenMs, 120);
  assert.equal(started.latencyMs, 420);
  assert.equal(started.usage?.total_tokens, 15);
  assert.equal(started.lastSequence, 7);
  assert.equal(started.startedAt, 5_000);
  assert.equal(started.finishedAt, 5_000);
  assert.equal(isTerminal(started.phase), true);
  assert.equal(isWorking(started.phase), false);
});

test("duplicate and out-of-order events are ignored", () => {
  const base = apply(createAgentRunView(), [
    event(1, "agent.started", { providerId: "p", model: "m" }),
    event(2, "model.delta", { text: "a" }),
  ]);
  const duplicate = reduceAgentEvent(base, event(2, "model.delta", { text: "a" }));
  assert.equal(duplicate, base, "the same object is returned so Vue does not re-render");
  const late = reduceAgentEvent(duplicate, event(1, "model.delta", { text: "z" }));
  assert.equal(late, duplicate);
  const next = reduceAgentEvent(late, event(3, "model.delta", { text: "b" }));
  assert.equal(next.text, "ab");
});

test("model reasoning is collected separately from the answer", () => {
  const view = apply(createAgentRunView(), [
    event(1, "agent.started", { providerId: "p", model: "m" }),
    event(2, "model.reasoning", { text: "先分析。" }),
    event(3, "model.reasoning", { text: "再决定。" }),
    event(4, "model.delta", { text: "答案" }),
    event(5, "agent.completed", {}),
  ]);
  assert.equal(view.reasoning, "先分析。再决定。");
  assert.equal(view.text, "答案");
  assert.ok(!view.text.includes("分析"));
});

test("an event from another run can never touch this run", () => {
  const base = apply(createAgentRunView(), [
    event(1, "agent.started", { providerId: "p", model: "m" }),
    event(2, "model.delta", { text: "safe" }),
  ]);
  const foreign = reduceAgentEvent(base, event(3, "model.delta", { text: "pollution" }, "run-2"));
  assert.equal(foreign, base);
  assert.equal(foreign.text, "safe");
});

test("no event is applied after a terminal event", () => {
  const base = apply(createAgentRunView(), [
    event(1, "agent.started", { providerId: "p", model: "m" }),
    event(2, "agent.cancelled", { reason: "user" }),
  ]);
  const after = reduceAgentEvent(base, event(3, "model.delta", { text: "late" }));
  assert.equal(after, base);
  assert.equal(after.text, "");
});

test("cancellation keeps the partial text and failure carries the error", () => {
  const cancelled = apply(createAgentRunView(), [
    event(1, "agent.started", { providerId: "p", model: "m" }),
    event(2, "model.delta", { text: "partial" }),
    event(3, "agent.cancelled", { reason: "user" }),
  ]);
  assert.equal(cancelled.phase, "cancelled");
  assert.equal(cancelled.text, "partial");

  const failed = apply(createAgentRunView(), [
    event(1, "agent.started", { providerId: "p", model: "m" }),
    event(2, "model.delta", { text: "half" }),
    event(3, "agent.failed", { error: { code: "PROVIDER_ERROR", message: "boom", retryable: true } }),
  ]);
  assert.equal(failed.phase, "failed");
  assert.equal(failed.error?.code, "PROVIDER_ERROR");
  assert.equal(failed.error?.message, "boom");
  assert.equal(failed.text, "half");
});

test("malformed payloads do not crash the reducer", () => {
  const view = apply(createAgentRunView(), [
    event(1, "agent.started", { model: 42 }),
    event(2, "model.delta", { text: 7 }),
    event(3, "model.usage", {}),
    event(4, "agent.failed", { error: "nope" }),
  ]);
  assert.equal(view.phase, "failed");
  assert.equal(view.text, "");
  assert.equal(view.usage, null);
  assert.equal(view.error, null);
});

test("elapsedSeconds stops at the terminal timestamp", () => {
  const view = [
    event(1, "agent.started", { providerId: "p", model: "m" }),
    event(2, "model.delta", { text: "x" }),
    event(3, "agent.completed", {}),
  ].reduce((current, item, index) => reduceAgentEvent(current, item, [1_000, 3_000, 6_500][index] ?? 6_500),
    createAgentRunView());
  assert.equal(elapsedSeconds(view, 20_000), 5.5);
  assert.equal(elapsedSeconds(createAgentRunView(), 20_000), 0);
});

test("groupTurns pairs each user message with its assistant answer", () => {
  const messages: AgentConversationMessage[] = [
    { id: "u1", role: "user", text: "hello", createdAt: "", runId: "r1", status: "sent",
      model: null, provider: null, usage: null, error: null,
      attachments: [{ kind: "image", name: "a.png" }] },
    { id: "a1", role: "assistant", text: "hi", createdAt: "", runId: "r1",
      status: "completed", model: "m", provider: "p", reasoning: "thought",
      usage: usage(), error: null, attachments: [] },
    { id: "u2", role: "user", text: "again", createdAt: "", runId: "r2", status: "sent",
      model: null, provider: null, usage: null, error: null, attachments: [] },
    { id: "a2", role: "assistant", text: "", createdAt: "", runId: "r2",
      status: "failed", model: "m", provider: "p", usage: null,
      error: { code: "PROVIDER_ERROR", message: "x" }, attachments: [] },
  ];
  const turns = groupTurns(messages);
  assert.equal(turns.length, 2);
  assert.equal(turns[0]?.prompt, "hello");
  assert.equal(turns[0]?.reply, "hi");
  assert.equal(turns[0]?.status, "completed");
  assert.equal(turns[0]?.reasoning, "thought");
  assert.equal(turns[0]?.attachments.length, 1);
  assert.equal(turns[1]?.status, "failed");
  assert.equal(turns[1]?.error?.code, "PROVIDER_ERROR");
});

test("shouldAutoScroll only follows when the reader is near the bottom", () => {
  assert.equal(shouldAutoScroll({ scrollTop: 900, clientHeight: 300, scrollHeight: 1200 }), true);
  assert.equal(shouldAutoScroll({ scrollTop: 950, clientHeight: 300, scrollHeight: 1200 }), true);
  assert.equal(shouldAutoScroll({ scrollTop: 100, clientHeight: 300, scrollHeight: 1200 }), false);
  assert.equal(shouldAutoScroll({ scrollTop: 0, clientHeight: 300, scrollHeight: 200 }), true);
});

test("legacy agent settings storage contributes only the mode", () => {
  assert.equal(legacyModeFromSettings(JSON.stringify({ mode: "advanced", apiKey: "sk-secret" })), "advanced");
  assert.equal(legacyModeFromSettings(JSON.stringify({ mode: "unknown", apiKey: "sk" })), null);
  assert.equal(legacyModeFromSettings("{bad json"), null);
  assert.equal(legacyModeFromSettings(null), null);
  assert.equal(parseWorkMode("manual"), "manual");
  assert.equal(parseWorkMode("other"), null);
});

test("formatUsage reports only what the provider actually returned", () => {
  assert.equal(formatUsage(usage()), "15 · in 10 · out 5");
  assert.equal(formatUsage(usage({ reported: false })), null);
  assert.equal(formatUsage(null), null);
});

test("every public agent error code has a translated message in all locales", () => {
  const codes = [
    "INVALID_REQUEST", "URL_NOT_ALLOWED", "PROVIDER_NOT_CONFIGURED", "API_KEY_MISSING",
    "API_KEY_INVALID", "MODEL_NOT_FOUND", "PROFILE_NOT_FOUND", "CONVERSATION_NOT_FOUND",
    "RUN_NOT_FOUND", "RUN_ACTIVE", "CREDENTIAL_STORAGE_UNAVAILABLE", "PROVIDER_UNREACHABLE",
    "CONNECT_TIMEOUT", "READ_TIMEOUT", "RATE_LIMITED", "PROVIDER_ERROR",
    "CONTEXT_LENGTH_EXCEEDED", "UNSUPPORTED_CAPABILITY", "INVALID_RESPONSE",
    "STREAM_INTERRUPTED", "CANCELLED", "INTERNAL",
  ];
  for (const code of codes) {
    const key = agentErrorKey(code);
    assert.ok(key !== null, `no key for ${code}`);
    for (const locale of ["zh-CN", "zh-TW", "en-US", "ja-JP"] as const) {
      const text = translate(locale, key);
      assert.equal(typeof text, "string");
      assert.ok(text.length > 0, `${locale}/${code} is empty`);
      assert.notEqual(text, key, `${locale}/${code} is untranslated`);
    }
  }
  assert.equal(agentErrorKey("SOMETHING_NEW"), null);
  assert.equal(Object.keys(AGENT_ERROR_KEYS).length, codes.length);
});
