/**
 * M3-03 draft execution timeline: only real events may light stages, durations
 * come from the server payload, and failed steps keep their diagnostics.
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  deriveDraftStages,
  draftTaskElapsedMs,
  type DraftTimelineEvent,
} from "../../apps/anae-editor/src/studio/agent/draft-timeline.ts";

function event(type: string, payload: Record<string, unknown> = {},
               at = "2026-12-14T00:00:00Z"): DraftTimelineEvent {
  return { type, at, payload };
}

test("a normal creation ends with every real stage done and server durations", () => {
  const stages = deriveDraftStages([
    event("draft.started", { stage: "started" }),
    event("context.prepared", { stage: "context", modules: 28, nodes: 0, durationMs: 4 }),
    event("model.requested", { stage: "model", attempt: 1 }),
    event("model.completed", { stage: "model", attempt: 1, model: "fake-chat",
                               durationMs: 320 }),
    event("validation.started", { stage: "validation", attempt: 1 }),
    event("execution.started", { stage: "execution", attempt: 1,
                                 mode: "appcontainer",
                                 isolation: { mode: "appcontainer", verified: true } }),
    event("execution.completed", { stage: "execution", attempt: 1,
                                   mode: "appcontainer",
                                   isolation: { mode: "appcontainer", verified: true },
                                   resources: { wallMs: 120, cpuMs: 40,
                                                peakMemoryBytes: 21000000,
                                                outputBytes: 0 },
                                   hostVerified: true, durationMs: 120 }),
    event("draft.building", { stage: "building" }),
    event("draft.created", { elapsedMs: 512 }),
    event("draft.completed", { elapsedMs: 512 }),
  ]);
  assert.deepEqual(stages.map((stage) => stage.id),
                   ["context", "model", "validation", "execution", "building"]);
  assert.deepEqual(stages.map((stage) => stage.status),
                   ["done", "done", "done", "done", "done"]);
  assert.equal(stages[0]!.durationMs, 4);
  assert.equal(stages[1]!.durationMs, 320);
  assert.equal(stages[3]!.durationMs, 120);
  assert.ok(stages[3]!.detail.some((line) => line.includes("appcontainer")));
  assert.ok(stages[3]!.detail.some((line) => line.includes("120 ms wall")));
  assert.ok(stages[0]!.detail.includes("28 modules · 0 nodes"));
  assert.equal(draftTaskElapsedMs([event("draft.completed", { elapsedMs: 512 })]), 512);
});

test("a repair round is visible only because repair events really arrived", () => {
  const stages = deriveDraftStages([
    event("context.prepared", { stage: "context", durationMs: 3 }),
    event("model.requested", { stage: "model", attempt: 1 }),
    event("model.completed", { stage: "model", attempt: 1, durationMs: 200 }),
    event("validation.started", { stage: "validation", attempt: 1 }),
    event("validation.failed", {
      stage: "validation", attempt: 1, durationMs: 2,
      error: { code: "DRAFT_VALIDATION_FAILED", message: "outside range" },
      diagnostics: [{ code: "OUT_OF_RANGE", message: "frequency=9000 outside [40, 2000] Hz" }],
    }),
    event("repair.started", { stage: "repair", attempt: 1, nextAttempt: 2,
                              budget: 1, diagnosticCount: 1 }),
    event("model.requested", { stage: "model", attempt: 2, repair: true }),
    event("model.completed", { stage: "model", attempt: 2, durationMs: 180 }),
    event("execution.started", { stage: "execution", attempt: 2,
                                 isolation: { mode: "appcontainer", verified: true } }),
    event("execution.completed", { stage: "execution", attempt: 2,
                                   isolation: { mode: "appcontainer", verified: true },
                                   durationMs: 90 }),
    event("draft.created", { elapsedMs: 700 }),
  ]);
  const validation = stages.find((stage) => stage.id === "validation")!;
  assert.equal(validation.status, "failed");
  assert.ok(validation.detail.some((line) => line.includes("OUT_OF_RANGE")));
  const repair = stages.find((stage) => stage.id === "repair")!;
  assert.equal(repair.status, "done");
  assert.equal(repair.attempts, 1);
  assert.ok(repair.detail.some((line) => line.includes("attempt 2/1"))
            || repair.detail.some((line) => line.includes("1 diagnostics")));
  const execution = stages.find((stage) => stage.id === "execution")!;
  assert.equal(execution.status, "done");
});

test("a cancelled task never shows completed stages", () => {
  const stages = deriveDraftStages([
    event("context.prepared", { stage: "context", durationMs: 3 }),
    event("model.requested", { stage: "model", attempt: 1 }),
    event("draft.cancelled", { elapsedMs: 1200 }),
  ]);
  assert.equal(stages.find((stage) => stage.id === "model")!.status, "skipped");
  assert.ok(!stages.some((stage) => stage.status === "done" && stage.id === "model"));
});

test("no events produce no stages and no fabricated elapsed time", () => {
  assert.deepEqual(deriveDraftStages([]), []);
  assert.equal(draftTaskElapsedMs([]), null);
});

test("the planning events light the plan stage with real host details", () => {
  const stages = deriveDraftStages([
    event("context.prepared", { stage: "context", modules: 28, durationMs: 4 }),
    event("plan.started", { stage: "plan", label: "制定声音设计计划", attempt: 1 }),
    event("plan.validated", {
      stage: "plan", planId: "plan-0123456789abcdef", planRevision: 1,
      layerCount: 3, controlCount: 0, designType: "oneshot", durationMs: 210,
    }),
    event("plan.created", {
      stage: "plan", planId: "plan-0123456789abcdef", planRevision: 1,
      layerCount: 3, controlCount: 0, designType: "oneshot", durationMs: 210,
    }),
  ]);
  assert.deepEqual(stages.map((stage) => stage.id), ["context", "plan"]);
  const plan = stages.find((stage) => stage.id === "plan")!;
  assert.equal(plan.status, "done");
  assert.equal(plan.durationMs, 210);
  assert.ok(plan.detail.includes("3 layers"));
  assert.ok(plan.detail.includes("oneshot"));
  assert.ok(plan.detail.some((line) => line.includes("plan-0123")));
});

test("plan.created alone reports one layer and the short plan id", () => {
  const stages = deriveDraftStages([
    event("plan.created", {
      stage: "plan", planId: "plan-0123456789abcdef", layerCount: 1,
      designType: "procedural",
    }),
  ]);
  assert.deepEqual(stages.map((stage) => stage.id), ["plan"]);
  assert.equal(stages[0]!.status, "done");
  assert.ok(stages[0]!.detail.includes("1 layer"));
  assert.ok(!stages[0]!.detail.includes("1 layers"));
});

test("M3-05b: one bounded plan repair is shown only from real plan.repair events", () => {
  const events = [
    event("context.prepared", { stage: "context", modules: 28, nodes: 1, durationMs: 4 }),
    event("plan.started", { stage: "plan", label: "制定声音设计计划", attempt: 1 }),
    event("plan.repair.started", {
      stage: "plan", label: "自动修正声音设计计划", attempt: 2,
      reason: "声音设计计划没有通过宿主校验。",
      detail: "content_chars=900", diagnostics: [{ path: "$.layers", message: "$.layers 必填。" }],
      durationMs: 12,
    }),
    event("plan.repaired", { stage: "plan", label: "声音设计计划已自动修正",
                             attempt: 2, durationMs: 1800 }),
    event("plan.validated", {
      stage: "plan", planId: "plan-0123456789abcdef", planRevision: 1,
      layerCount: 2, designType: "oneshot", durationMs: 2400,
    }),
    event("plan.created", {
      stage: "plan", planId: "plan-0123456789abcdef", planRevision: 1,
      layerCount: 2, designType: "oneshot",
    }),
  ];
  const stages = deriveDraftStages(events);
  const plan = stages.find((stage) => stage.id === "plan")!;
  assert.equal(plan.status, "done");
  assert.equal(plan.attempts, 2);
  assert.equal(plan.durationMs, 2400);
  assert.ok(plan.detail.some((line) => line.includes("plan repaired (attempt 2, 1800 ms)")));
  assert.ok(plan.detail.some((line) => line.includes("content_chars=900")));
  assert.deepEqual(stages.find((stage) => stage.id === "context")!.detail,
                   ["28 modules · 1 nodes"]);
});

test("M3-05b: a repaired-then-failed plan is failed, not done", () => {
  const stages = deriveDraftStages([
    event("plan.started", { stage: "plan", attempt: 1 }),
    event("plan.repair.started", { stage: "plan", attempt: 2,
                                   reason: "模型输出的计划 JSON 不合法。" }),
    event("plan.failed", {
      stage: "plan", label: "声音设计计划修正后仍未通过校验",
      error: { code: "PLAN_JSON_INVALID", message: "模型输出的计划 JSON 不合法。" },
      diagnostics: [],
    }),
  ]);
  const plan = stages.find((stage) => stage.id === "plan")!;
  assert.equal(plan.status, "failed");
  assert.equal(plan.attempts, 2);
});

test("M3-05b: edit.plan repair events update the plan stage from real events", () => {
  const stages = deriveDraftStages([
    event("context.prepared", { stage: "context", modules: 28, nodes: 9 }),
    event("edit.started", { stage: "edit", nodeCount: 9, durationMs: 16 }),
    event("edit.plan.repair.started", {
      stage: "edit", attempt: 2, editId: "edit-0123456789abcdef",
      reason: "局部编辑计划未通过宿主校验。",
      detail: "content_chars=900",
      diagnostics: [{ path: "$.assumptions[0].value",
                      message: "$.assumptions[0].value 必须是字符串。" }],
      durationMs: 30,
    }),
    event("edit.plan.repaired", { stage: "edit", attempt: 2,
                                  editId: "edit-0123456789abcdef",
                                  durationMs: 1400 }),
    event("edit.plan.created", {
      stage: "edit", editId: "edit-0123456789abcdef", editType: "parameter",
      targetCount: 3,
    }),
  ]);
  const plan = stages.find((stage) => stage.id === "plan")!;
  assert.equal(plan.status, "done");
  assert.equal(plan.attempts, 1);
  assert.ok(plan.detail.some((line) => line.includes("edit plan repaired (attempt 2, 1400 ms)")));
  assert.ok(plan.detail.some((line) => line.includes("content_chars=900")));
  assert.ok(plan.detail.some((line) => line.includes("局部编辑计划未通过宿主校验")));
});

test("a rejected plan keeps the host diagnostics on the plan stage", () => {
  const stages = deriveDraftStages([
    event("plan.started", { stage: "plan", attempt: 1 }),
    event("plan.failed", {
      stage: "plan", durationMs: 12,
      error: { code: "PLAN_INVALID", message: "计划没有通过宿主校验。", retryable: false },
      diagnostics: [{ code: "OUT_OF_RANGE", message: "targets.fundamentalHz=9000 outside [20, 8000]" }],
    }),
  ]);
  const plan = stages[0]!;
  assert.equal(plan.status, "failed");
  assert.equal(plan.durationMs, 12);
  assert.ok(plan.detail.some((line) => line.includes("OUT_OF_RANGE")));
  assert.ok(plan.detail.some((line) => line.includes("计划没有通过宿主校验")));
});

test("a cancelled planning stage is reported as skipped, never as done", () => {
  const stages = deriveDraftStages([
    event("plan.started", { stage: "plan", attempt: 1 }),
    event("model.requested", { stage: "model", phase: "plan", attempt: 1 }),
    event("plan.cancelled", { stage: "plan", label: "计划已取消" }),
    event("draft.cancelled", { elapsedMs: 1200 }),
  ]);
  const plan = stages.find((stage) => stage.id === "plan")!;
  assert.equal(plan.status, "skipped");
  assert.ok(!stages.some((stage) => stage.id === "plan" && stage.status === "done"));
});

test("cancelling a draft during planning collapses the plan stage to skipped", () => {
  const stages = deriveDraftStages([
    event("context.prepared", { stage: "context", durationMs: 3 }),
    event("plan.started", { stage: "plan", attempt: 1 }),
    event("model.requested", { stage: "model", phase: "plan", attempt: 1 }),
    event("draft.cancelled", { elapsedMs: 800 }),
  ]);
  assert.equal(stages.find((stage) => stage.id === "plan")!.status, "skipped");
  assert.equal(stages.find((stage) => stage.id === "context")!.status, "done");
  assert.ok(!stages.some((stage) => stage.status === "active"));
});

test("planning model calls belong to plan; generation calls keep the model stage", () => {
  const stages = deriveDraftStages([
    event("plan.started", { stage: "plan", attempt: 1 }),
    event("model.requested", { stage: "model", phase: "plan", attempt: 1 }),
    event("model.completed", { stage: "model", phase: "plan",
                               model: "planner-model", durationMs: 900 }),
    event("plan.validated", { stage: "plan", layerCount: 2,
                              designType: "procedural", durationMs: 901 }),
    event("model.requested", { stage: "model", phase: "generate", attempt: 1 }),
    event("model.completed", { stage: "model", phase: "generate",
                               model: "generator-model", durationMs: 300 }),
  ]);
  assert.deepEqual(stages.map((stage) => stage.id), ["plan", "model"]);
  const plan = stages[0]!;
  const model = stages[1]!;
  assert.equal(plan.attempts, 1);
  assert.equal(plan.status, "done");
  assert.ok(plan.detail.includes("planner-model"));
  assert.equal(model.status, "done");
  assert.equal(model.durationMs, 300);
  assert.ok(model.detail.includes("generator-model"));
});

test("the full planning happy path keeps every real stage in order", () => {
  const stages = deriveDraftStages([
    event("draft.started", { stage: "started" }),
    event("context.prepared", { stage: "context", modules: 28, nodes: 4, durationMs: 4 }),
    event("plan.started", { stage: "plan", label: "制定声音设计计划", attempt: 1 }),
    event("model.requested", { stage: "model", phase: "plan", attempt: 1 }),
    event("model.completed", { stage: "model", phase: "plan", model: "planner", durationMs: 380 }),
    event("plan.validated", { stage: "plan", planId: "plan-0123456789abcdef",
                              layerCount: 2, designType: "procedural", durationMs: 402 }),
    event("plan.created", { stage: "plan", planId: "plan-0123456789abcdef",
                            layerCount: 2, designType: "procedural", durationMs: 402 }),
    event("model.requested", { stage: "model", phase: "generate", attempt: 1 }),
    event("model.completed", { stage: "model", phase: "generate", model: "generator",
                               durationMs: 320 }),
    event("validation.started", { stage: "validation", attempt: 1 }),
    event("execution.started", { stage: "execution", attempt: 1,
                                 isolation: { mode: "appcontainer", verified: true } }),
    event("execution.completed", { stage: "execution", attempt: 1,
                                   isolation: { mode: "appcontainer", verified: true },
                                   durationMs: 120 }),
    event("plan.mapping", { stage: "mapping", planId: "plan-0123456789abcdef",
                            checkedAt: "2026-12-14T00:00:05Z", graphRevision: 12, durationMs: 5,
                            summary: { implemented: 2, partial: 0, missing: 0,
                                       unsupported: 0, total: 2 },
                            layers: [], controls: [] }),
    event("draft.building", { stage: "building" }),
    event("draft.created", { elapsedMs: 900 }),
    event("draft.completed", { elapsedMs: 900 }),
  ]);
  assert.deepEqual(stages.map((stage) => stage.id), [
    "context", "plan", "model", "validation", "execution", "mapping", "building",
  ]);
  assert.deepEqual(stages.map((stage) => stage.status),
                   ["done", "done", "done", "done", "done", "done", "done"]);
  const mapping = stages.find((stage) => stage.id === "mapping")!;
  assert.equal(mapping.durationMs, 5);
  assert.ok(mapping.detail.includes("2/2 layers implemented"));
  assert.equal(draftTaskElapsedMs([event("draft.completed", { elapsedMs: 900 })]), 900);
});

test("a partial mapping reports the non-implemented layers honestly", () => {
  const stages = deriveDraftStages([
    event("plan.mapping", {
      stage: "mapping", planId: "plan-0123456789abcdef", durationMs: 3,
      summary: { implemented: 1, partial: 1, missing: 0, unsupported: 1, total: 3 },
      layers: [], controls: [],
    }),
    event("plan.partial", {
      stage: "mapping", planId: "plan-0123456789abcdef",
      summary: { implemented: 1, partial: 1, missing: 0, unsupported: 1, total: 3 },
      incomplete: [
        { layerId: "engine-base", status: "partial", reason: "缺少节点 x" },
        { layerId: "drift", status: "unsupported", reason: "外部控制未实现" },
      ],
    }),
  ]);
  const mapping = stages[0]!;
  assert.equal(mapping.status, "done");
  assert.ok(mapping.detail.includes("1 partial, 1 unsupported"));
  assert.ok(mapping.detail.some((line) => line.includes("2 incomplete layers")));
});
