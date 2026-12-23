/**
 * M3-05 SoundEditPlan v1 public contract (TypeScript side).
 *
 * The three JSON examples in `docs/contracts/examples/sound-edit-plan-*.v1.json`
 * are shared with the Python schema/host tests. Here we pin the TypeScript
 * surface: the defensive reader, the payload extractors, the summary line and
 * the API-client methods added for iterative editing.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  SOUND_EDIT_PLAN_SCHEMA_VERSION,
  createAneApiClient,
  editPlanNeedsClarification,
  editPlanSummaryLine,
  parseSoundEditPlan,
  soundEditDiffFromDraftPayload,
  soundEditIdFromDraftPayload,
  soundEditPlanFromDraftPayload,
  soundEditScopeFromDraftPayload,
  type ProjectHistoryEditRecord,
  type SoundEditPlan,
  type SoundEditScope,
} from "../../packages/anae-api-client/src/index.ts";

function example(name: string): Record<string, unknown> {
  return JSON.parse(
    readFileSync(new URL(`../../docs/contracts/examples/${name}`, import.meta.url), "utf8"),
  ) as Record<string, unknown>;
}

function planOf(name: string): SoundEditPlan {
  const parsed = parseSoundEditPlan(example(name));
  if (!parsed.ok) assert.fail(`${parsed.error.code} at ${parsed.error.path ?? "$"}: ${parsed.error.message}`);
  return parsed.value;
}

test("the three published edit-plan examples parse and keep every field", () => {
  const metal = planOf("sound-edit-plan-metal.v1.json");
  assert.equal(metal.schemaVersion, SOUND_EDIT_PLAN_SCHEMA_VERSION);
  assert.equal(metal.intent.editType, "parameter");
  assert.equal(metal.targets.parameters[0]?.nodeId, "metal-high");
  assert.equal(metal.targets.parameters[0]?.parameterId, "decay");
  assert.equal(metal.targets.parameters[0]?.change, "higher");
  assert.equal(metal.targets.parameters[0]?.expectedValue, 0.6);
  assert.deepEqual(metal.preserve?.layers.map(layer => layer.layerId),
    ["impact-transient", "metal-low"]);
  assert.equal(metal.editId, "edit-0123456789abcdef");
  assert.equal(metal.appliedPlanId, "plan-0123456789abcdef");
  assert.equal(metal.clarification, null);

  const structure = planOf("sound-edit-plan-structure.v1.json");
  assert.equal(structure.intent.editType, "structure");
  assert.deepEqual(structure.targets.newNodes.map(node => node.nodeId), ["mech-low"]);
  assert.deepEqual(structure.targets.newConnections.map(item => item.connectionId),
    ["wire-burst-mech", "wire-mech-mix"]);
  assert.equal(structure.targets.newConnections[0]?.to.portId, "audioIn");
  assert.equal(structure.targets.newConnections[1]?.to.portId, "in3");
  assert.equal(structure.sharedImpact?.[0]?.nodeId, "metal-mix");
  assert.equal(structure.sharedImpact?.[0]?.effect, "additive");

  const clarify = planOf("sound-edit-plan-clarify.v1.json");
  assert.equal(clarify.intent.editType, "clarify");
  assert.equal(editPlanNeedsClarification(clarify), true);
  assert.equal(editPlanNeedsClarification(metal), false);
  assert.deepEqual(clarify.clarification?.candidates.map(item => item.id),
    ["metal-low", "metal-high"]);
});

test("the reader rejects documents that cannot be rendered", () => {
  const base = example("sound-edit-plan-metal.v1.json");
  const wrongVersion = { ...base, schemaVersion: "2.0" };
  const parsedVersion = parseSoundEditPlan(wrongVersion);
  assert.equal(parsedVersion.ok, false);
  if (!parsedVersion.ok) assert.equal(parsedVersion.error.code, "EDIT_UNSUPPORTED_VERSION");

  const missingIntent = { ...base, intent: undefined };
  assert.equal(parseSoundEditPlan(missingIntent).ok, false);

  const badType = { ...base, intent: { summary: "x", editType: "replace" } };
  assert.equal(parseSoundEditPlan(badType).ok, false);

  const badTargets = { ...base, targets: { ...(base["targets"] as object), parameters: "metal-high" } };
  assert.equal(parseSoundEditPlan(badTargets).ok, false);

  const badClarify = {
    ...base,
    intent: { summary: "x", editType: "clarify" },
    clarification: { needed: true, question: " ", candidates: [] },
  };
  assert.equal(parseSoundEditPlan(badClarify).ok, false);

  // A newer host may add fields (forward compatible), but not change the version.
  const newer = { ...base, someFutureField: { nested: true } };
  assert.equal(parseSoundEditPlan(newer).ok, true);
});

test("the summary line only reports what the plan actually names", () => {
  const metal = planOf("sound-edit-plan-metal.v1.json");
  assert.match(editPlanSummaryLine(metal), /延长高频金属共鸣的衰减/);
  assert.match(editPlanSummaryLine(metal), /1 个参数/);

  const structure = planOf("sound-edit-plan-structure.v1.json");
  const line = editPlanSummaryLine(structure);
  assert.match(line, /新增 1 个节点/);
  assert.match(line, /新增 2 条连线/);
  assert.match(line, /1 个参数/);
  assert.doesNotMatch(line, /删除/);

  const clarify = planOf("sound-edit-plan-clarify.v1.json");
  assert.match(editPlanSummaryLine(clarify), /需要澄清/);
});

test("payload extractors read edit.plan.created and draft.created shapes", () => {
  const plan = planOf("sound-edit-plan-metal.v1.json");
  const scope = {
    passed: true,
    violations: [],
    diff: { empty: false, counts: { changedParameters: 1 } },
    preserve: [{ kind: "layer", id: "impact-transient", ok: true }],
    sharedImpact: [],
    summary: { changedParameters: 1 },
  } as unknown as SoundEditScope;

  const planEvent = { editId: plan.editId, editPlan: plan };
  assert.equal(soundEditPlanFromDraftPayload(planEvent)?.editId, plan.editId);
  assert.equal(soundEditIdFromDraftPayload(planEvent), plan.editId);
  assert.equal(soundEditScopeFromDraftPayload(planEvent), null);

  const draftEvent = {
    draft: {
      draftId: "draft-1",
      mode: "edit",
      editId: plan.editId,
      editPlan: plan,
      editScope: scope,
      editDiff: scope.diff,
      editNotes: [{ code: "EDIT_PARAMETER_UNDER_ENVELOPE", message: "…" }],
    },
  };
  assert.equal(soundEditPlanFromDraftPayload(draftEvent)?.intent.editType, "parameter");
  assert.equal(soundEditIdFromDraftPayload(draftEvent), plan.editId);
  assert.deepEqual(soundEditScopeFromDraftPayload(draftEvent)?.violations, []);
  assert.equal(soundEditDiffFromDraftPayload(draftEvent)?.counts["changedParameters"], 1);

  // Creation drafts carry no edit fields: every extractor returns null/empty.
  const creation = { draft: { draftId: "draft-2", mode: "create" } };
  assert.equal(soundEditPlanFromDraftPayload(creation), null);
  assert.equal(soundEditIdFromDraftPayload(creation), null);
  assert.equal(soundEditScopeFromDraftPayload(creation), null);
  assert.equal(soundEditDiffFromDraftPayload(creation), null);
  assert.equal(soundEditPlanFromDraftPayload(null), null);
});

test("history bundle and edit record types accept a real edit record", () => {
  const plan = planOf("sound-edit-plan-structure.v1.json");
  const record: ProjectHistoryEditRecord = {
    editId: "edit-abcdef0123456789",
    conversationId: "conv-01",
    draftId: "draft-abcdef0123456789",
    status: "applied",
    createdAt: "2026-12-14T10:05:00Z",
    updatedAt: "2026-12-14T10:06:00Z",
    baseGraphRevision: 3,
    appliedRevision: 4,
    appliedAt: "2026-12-14T10:06:00Z",
    instruction: "再加一点低频机械震动，让撞击更有重量。",
    summary: "增加一层轻微的低频机械共振",
    editType: "structure",
    planId: "plan-0123456789abcdef",
    editPlan: plan,
    scopeCheck: {
      passed: true,
      violations: [],
      preserve: [{ kind: "layer", id: "metal-low", ok: true }],
      sharedImpact: [{
        nodeId: "metal-mix", effect: "additive", declared: true, additive: true,
        affectsLayerIds: ["impact-transient", "metal-low", "metal-high"],
      }],
      summary: { addedNodes: 1, addedConnections: 1, changedParameters: 1 },
    },
    model: plan.model ?? null,
    provider: "fake-local",
    usage: { inputTokens: 1500, outputTokens: 240, totalTokens: 1740 },
    latencyMs: 410,
  };
  assert.equal(record.editPlan.targets.newNodes[0]?.nodeId, "mech-low");
  assert.equal(record.scopeCheck?.sharedImpact?.[0]?.effect, "additive");
  const bundle = { edits: [record] };
  assert.equal(bundle.edits[0]?.status, "applied");
});

test("the API client exposes the iterative-edit surface", async () => {
  const requests: string[] = [];
  const fetchImpl: typeof fetch = async (input) => {
    const url = String(input);
    requests.push(url);
    if (url.includes("/agent/edits/")) {
      return new Response(JSON.stringify({
        ok: true,
        value: { edit: { editId: "edit-abcdef0123456789", status: "applied" } },
      }), { status: 200, headers: { "content-type": "application/json" } });
    }
    if (url.includes("/agent/edits")) {
      return new Response(JSON.stringify({
        ok: true,
        value: { edits: [{ editId: "edit-abcdef0123456789", status: "applied" }] },
      }), { status: 200, headers: { "content-type": "application/json" } });
    }
    return new Response(JSON.stringify({ ok: true, value: { mode: "edit" } }),
      { status: 200, headers: { "content-type": "application/json" } });
  };
  const client = createAneApiClient({ baseUrl: "http://127.0.0.1:1/api/anae/v1", fetch: fetchImpl });
  const listed = await client.listAgentEdits("session-1");
  assert.equal(listed[0]?.editId, "edit-abcdef0123456789");
  const one = await client.getAgentEdit("session-1", "edit-abcdef0123456789");
  assert.equal(one.edit.status, "applied");
  assert.ok(requests.some(url => url.endsWith("/agent/edits")));
  assert.ok(requests.some(url => url.endsWith("/agent/edits/edit-abcdef0123456789")));
  // The new optional fields are accepted by the request types.
  assert.equal(typeof client.startSoundDraftTask, "function");
  assert.equal(typeof client.routeAgentMessage, "function");
  assert.equal(typeof client.previewSoundDraft, "function");
});
