/**
 * SoundEditPlan v1 — public TypeScript view of the M3-05 iterative-edit contract
 * (`anae-sound-edit-plan/1`, format version `schemaVersion: "1.0"`).
 *
 * The authoritative implementation is
 * `services/anae-api/anae_agent/editplan.py`; the types here mirror what it
 * produces:
 *
 * - `validate_edit_plan()` returns the canonical body (intent, targets,
 *   preserve, shared impact, expected changes, constraints, assumptions) or a
 *   clarification request;
 * - `bind_edit_identity()` adds the host-only fields (`editId`, `editRevision`,
 *   `createdAt`, `status`, `project`, `baseGraphRevision`, `model`, ...);
 * - `check_edit_scope()` compares the *real* candidate graph with the live one
 *   and returns {@link SoundEditScope}: the semantic diff, the authorised-scope
 *   violations, the preserve verdicts and the shared-structure impact.
 *
 * An edit plan describes only intent, targets and constraints. It is not a
 * second project representation: the SoundGraph stays the source of truth and
 * the host decides what the edit may change.
 *
 * This module has no I/O and no dependencies beyond the shared `Result` /
 * `ApiFailure` types of {@link file://./index.ts} and the mapping type of
 * {@link file://./sound-plan.ts}.
 */

import type { ApiFailure, Result } from "./index.ts";
import type { SoundPlanMapping } from "./sound-plan.ts";

/* ------------------------------------------------------------------ */
/* Version                                                             */
/* ------------------------------------------------------------------ */

export const SOUND_EDIT_PLAN_SCHEMA_VERSION = "1.0" as const;
export const SOUND_EDIT_PLAN_CONTRACT = "anae-sound-edit-plan/1" as const;

/* ------------------------------------------------------------------ */
/* Enumerations (mirror editplan.py)                                   */
/* ------------------------------------------------------------------ */

/** What kind of local change this turn makes. Full graph replacement is not an
 * edit type: iterative editing is local by construction. */
export type SoundEditType = "parameter" | "envelope" | "structure" | "clarify";

/** Edit lifecycle. Only the host advances it. */
export type SoundEditStatus =
  | "validated"
  | "applied"
  | "discarded"
  | "expired"
  | "rejected"
  | "cancelled";

/** Intended direction of a parameter change (the exact value is in the
 * generated operations, not in the plan). */
export type SoundParameterChange = "lower" | "higher" | "set" | "unspecified";

/** Whether touching a shared node only adds capacity/inputs or changes existing
 * signal handling. */
export type SharedImpactEffect = "additive" | "modifies";

/* ------------------------------------------------------------------ */
/* Plan body                                                           */
/* ------------------------------------------------------------------ */

export interface SoundEditEndpoint {
  readonly nodeId: string;
  readonly portId: string;
}

export interface SoundEditEnvelopePoint {
  readonly timeSeconds: number;
  readonly value: number;
}

export interface SoundEditTargetLayer {
  readonly layerId: string;
  /** Resolved by the host from the applied plan's mapping; the model need not
   * send it. */
  readonly nodeIds?: readonly string[];
  readonly reason?: string;
}

export interface SoundEditTargetNode {
  readonly nodeId: string;
  readonly reason?: string;
}

export interface SoundEditParameterTarget {
  readonly nodeId: string;
  readonly parameterId: string;
  readonly change: SoundParameterChange;
  readonly expectedValue?: number;
  readonly reason?: string;
}

export interface SoundEditEnvelopeTarget {
  readonly nodeId: string;
  readonly parameterId: string;
  readonly expectedPoints?: readonly SoundEditEnvelopePoint[];
  readonly reason?: string;
}

export interface SoundEditNewNode {
  readonly nodeId: string;
  readonly moduleId: string;
  readonly moduleVersion: string;
  readonly layerId?: string;
  readonly purpose?: string;
}

export interface SoundEditRemoveNode {
  readonly nodeId: string;
  readonly reason?: string;
}

export interface SoundEditNewConnection {
  readonly connectionId: string;
  readonly from: SoundEditEndpoint;
  readonly to: SoundEditEndpoint;
  readonly reason?: string;
}

export interface SoundEditRemoveConnection {
  readonly connectionId: string;
  readonly reason?: string;
}

/** Everything this edit is allowed to change. The host compares the candidate
 * graph against exactly this list: anything else is a scope violation. */
export interface SoundEditTargets {
  readonly layers: readonly SoundEditTargetLayer[];
  readonly nodes: readonly SoundEditTargetNode[];
  readonly parameters: readonly SoundEditParameterTarget[];
  readonly envelopes: readonly SoundEditEnvelopeTarget[];
  readonly newNodes: readonly SoundEditNewNode[];
  readonly removeNodes: readonly SoundEditRemoveNode[];
  readonly newConnections: readonly SoundEditNewConnection[];
  readonly removeConnections: readonly SoundEditRemoveConnection[];
  readonly output: SoundEditEndpoint | null;
}

export interface SoundEditPreserveLayer {
  readonly layerId: string;
  readonly nodeIds?: readonly string[];
  readonly reason?: string;
}

export interface SoundEditPreserveNode {
  readonly nodeId: string;
  readonly reason?: string;
}

export interface SoundEditPreserveParameter {
  readonly nodeId: string;
  readonly parameterId: string;
  readonly reason?: string;
}

export interface SoundEditPreserveConnection {
  readonly connectionId: string;
  readonly reason?: string;
}

/** What the user asked to keep exactly as it is (checked against the real
 * candidate graph). */
export interface SoundEditPreserve {
  readonly layers: readonly SoundEditPreserveLayer[];
  readonly nodes: readonly SoundEditPreserveNode[];
  readonly parameters: readonly SoundEditPreserveParameter[];
  readonly connections: readonly SoundEditPreserveConnection[];
}

/** Declared impact of touching a shared node (bus/effect/output). */
export interface SoundEditSharedImpactDeclaration {
  readonly nodeId: string;
  readonly effect: SharedImpactEffect;
  readonly affectsLayerIds: readonly string[];
  readonly reason?: string;
}

export interface SoundEditExpectedChange {
  readonly target: string;
  readonly before?: number | string | readonly unknown[] | null;
  readonly after?: number | string | readonly unknown[] | null;
  readonly reason?: string;
}

export interface SoundEditConstraints {
  readonly hard: readonly string[];
  readonly soft: readonly string[];
}

export interface SoundEditAssumption {
  readonly field: string;
  readonly value: string;
  readonly reason?: string;
}

export interface SoundEditClarificationCandidate {
  readonly kind: "layer" | "node" | "parameter";
  readonly id: string;
  readonly label: string;
  readonly reason?: string;
}

/** A clarification request: the agent was not sure which object to edit, so it
 * asks instead of guessing (nothing is written). */
export interface SoundEditClarification {
  readonly needed: true;
  readonly question: string;
  readonly candidates: readonly SoundEditClarificationCandidate[];
}

export interface SoundEditIntent {
  readonly summary: string;
  readonly editType: SoundEditType;
  /** The user's own words, written by the host. */
  readonly requestText?: string;
}

/** The effective generation parameters of one model call (M3-05a). */
export interface ModelTaskParams {
  readonly stage?: string;
  readonly maxTokens?: number;
  readonly temperature?: number;
  readonly topP?: number | null;
  readonly maxTokensSource?: "profile" | "default" | "default-thinking";
  readonly temperatureSource?: "profile" | "default";
  readonly topPSource?: "profile" | "default";
  /** M3-05b: the thinking switch actually requested for this call. */
  readonly thinking?: boolean;
  readonly thinkingSource?: "profile" | "default";
  /** M3-05b: the wall-clock timeout the call was given. */
  readonly timeoutMs?: number;
  readonly timeoutSource?: "profile" | "default" | "default-thinking";
  /** M3-05b: JSON object mode was requested for this structured call. */
  readonly jsonMode?: boolean;
  /** Parameters the server safety bounds had to clamp (reported, not silent). */
  readonly clamped?: readonly string[];
}

export interface SoundEditModelUsage {
  readonly inputTokens?: number | null;
  readonly outputTokens?: number | null;
  readonly totalTokens?: number | null;
  readonly reasoningTokens?: number | null;
  readonly reported?: boolean | null;
  readonly synthetic?: boolean | null;
}

export interface SoundEditModel {
  readonly model: string | null;
  readonly provider: string | null;
  readonly route: string | null;
  readonly latencyMs: number | null;
  readonly usage: SoundEditModelUsage | null;
  readonly synthetic?: boolean | null;
  readonly params?: ModelTaskParams | null;
}

/** One parameter target with the facts the UI needs to show before/after. */
export interface SoundEditDisplayParameter {
  readonly nodeId: string;
  readonly parameterId: string;
  readonly moduleId?: string | null;
  readonly moduleVersion?: string | null;
  /** Real catalog unit (e.g. `s`, `Hz`, `linear`); never guessed in the UI. */
  readonly unit?: string;
  readonly change?: SoundParameterChange;
  readonly before?: number | null;
  readonly expectedValue?: number | null;
  readonly minimum?: number | null;
  readonly maximum?: number | null;
  readonly reason?: string;
}

export interface SoundEditDisplayEnvelope {
  readonly nodeId: string;
  readonly parameterId: string;
  readonly moduleId?: string | null;
  readonly unit?: string;
  readonly before?: readonly SoundEditEnvelopePoint[] | null;
  readonly expectedPoints?: readonly SoundEditEnvelopePoint[] | null;
  readonly reason?: string;
}

/** UI-ready, host-computed display data of one edit draft (`draft.editDisplay`). */
export interface SoundEditDisplay {
  readonly intent?: SoundEditIntent;
  readonly targets?: {
    readonly parameters: readonly SoundEditDisplayParameter[];
    readonly envelopes: readonly SoundEditDisplayEnvelope[];
    readonly layers: readonly {
      readonly layerId: string;
      readonly name?: string;
      readonly nodeIds?: readonly string[];
      readonly reason?: string;
    }[];
    readonly nodes: readonly { readonly nodeId: string; readonly moduleId?: string | null }[];
    readonly newNodes: readonly {
      readonly nodeId: string;
      readonly moduleId: string;
      readonly moduleVersion: string;
      readonly layerId?: string;
      readonly purpose?: string;
    }[];
    readonly removeNodes: readonly { readonly nodeId: string; readonly reason?: string }[];
    readonly newConnections: readonly SoundEditNewConnection[];
    readonly removeConnections: readonly SoundEditRemoveConnection[];
    readonly output: SoundEditEndpoint | null;
  };
  readonly preserve?: readonly Readonly<Record<string, unknown>>[];
  readonly sharedImpact?: readonly SoundEditSharedImpactResult[];
  readonly scopePassed?: boolean | null;
}

/** Host-verified outcome of the edit plan against the candidate graph. */
export interface SoundEditScopeSummary {
  readonly passed: boolean;
  readonly violations: readonly SoundEditViolation[];
  readonly preserve: readonly SoundEditPreserveResult[];
  readonly summary?: Readonly<Record<string, unknown>>;
}

export interface SoundEditPlan {
  readonly schemaVersion: typeof SOUND_EDIT_PLAN_SCHEMA_VERSION;
  readonly editId?: string;
  readonly editRevision?: number;
  readonly createdAt?: string;
  readonly status?: SoundEditStatus;
  readonly project?: {
    readonly sessionId: string;
    readonly graphId: string;
    readonly fileName?: string | null;
  };
  readonly conversationId?: string | null;
  readonly requestId?: string | null;
  readonly taskId?: string | null;
  readonly runId?: string | null;
  readonly baseGraphRevision?: number | null;
  readonly baseDefinitionRevision?: number | null;
  readonly draftId?: string | null;
  readonly appliedRevision?: number | null;
  readonly appliedAt?: string | null;
  readonly appliedPlanId?: string | null;
  readonly model?: SoundEditModel | null;
  readonly intent: SoundEditIntent;
  readonly clarification?: SoundEditClarification | null;
  readonly targets: SoundEditTargets;
  readonly preserve?: SoundEditPreserve;
  readonly sharedImpact?: readonly SoundEditSharedImpactDeclaration[];
  readonly expectedChanges?: readonly SoundEditExpectedChange[];
  readonly constraints?: SoundEditConstraints;
  readonly assumptions?: readonly SoundEditAssumption[];
  readonly diagnostics?: readonly Readonly<Record<string, unknown>>[];
  readonly scopeCheck?: SoundEditScopeSummary | null;
  /** Re-evaluated mapping of the previously applied SoundPlan against the edit
   * candidate (the original plan record itself is never rewritten). */
  readonly planMapping?: SoundPlanMapping | null;
}

/* ------------------------------------------------------------------ */
/* Semantic diff and scope verdict                                     */
/* ------------------------------------------------------------------ */

export interface SoundEditNodeFieldChange {
  /** `moduleId` | `moduleVersion` | `layerId` | `locked` | `parameters` | `envelopes` */
  readonly field: string;
  readonly parameterId?: string;
  readonly before: unknown;
  readonly after: unknown;
  /** M3-05a: real module id of the owning node (UI display). */
  readonly moduleId?: string | null;
  /** M3-05a: real catalog unit of the changed parameter (e.g. `s`, `Hz`). */
  readonly unit?: string;
}

export interface SoundEditNodeChange {
  readonly nodeId: string;
  readonly changes: readonly SoundEditNodeFieldChange[];
}

/** Structural diff of the base graph vs the candidate graph. Order, whitespace
 * and timestamps never appear here; only sound-relevant differences do. */
export interface SoundEditDiff {
  readonly empty: boolean;
  readonly nodes: {
    readonly added: readonly {
      readonly nodeId: string;
      readonly moduleId: string;
      readonly moduleVersion: string;
      readonly layerId: string | null;
      readonly parameters: Readonly<Record<string, unknown>>;
    }[];
    readonly removed: readonly {
      readonly nodeId: string;
      readonly moduleId: string;
      readonly moduleVersion: string;
    }[];
    readonly changed: readonly SoundEditNodeChange[];
  };
  readonly connections: {
    readonly added: readonly {
      readonly connectionId: string;
      readonly from: SoundEditEndpoint;
      readonly to: SoundEditEndpoint;
    }[];
    readonly removed: readonly {
      readonly connectionId: string;
      readonly from: SoundEditEndpoint;
      readonly to: SoundEditEndpoint;
    }[];
    readonly changed: readonly {
      readonly connectionId: string;
      readonly field: string;
      readonly before: unknown;
      readonly after: unknown;
    }[];
  };
  readonly layers: {
    readonly added: readonly Readonly<Record<string, unknown>>[];
    readonly removed: readonly Readonly<Record<string, unknown>>[];
    readonly changed: readonly Readonly<Record<string, unknown>>[];
  };
  readonly timeline: {
    readonly added: readonly Readonly<Record<string, unknown>>[];
    readonly removed: readonly Readonly<Record<string, unknown>>[];
    readonly changed: readonly Readonly<Record<string, unknown>>[];
  };
  readonly output: {
    readonly changed: boolean;
    readonly before: SoundEditEndpoint | null;
    readonly after: SoundEditEndpoint | null;
  };
  readonly counts: Readonly<Record<string, number>>;
}

/** One reason the candidate is not an authorised local edit. */
export interface SoundEditViolation {
  /** e.g. `EDIT_PARAMETER_CHANGE_UNAUTHORIZED`, `EDIT_NODE_REMOVAL_UNAUTHORIZED`,
   * `EDIT_PRESERVE_VIOLATION`, `EDIT_SHARED_IMPACT_UNDECLARED`,
   * `EDIT_SHARED_IMPACT_ON_PRESERVED`, `EDIT_LOCKED`, `EDIT_NO_CHANGE`. */
  readonly code: string;
  readonly message: string;
  readonly path?: string;
  readonly target?: string;
  readonly suggestion?: string;
  readonly repairable?: boolean;
}

export interface SoundEditPreserveResult {
  readonly kind: "layer" | "node" | "parameter" | "connection";
  readonly id: string;
  readonly ok: boolean;
  readonly reason?: string;
}

export interface SoundEditSharedImpactResult {
  readonly nodeId: string;
  readonly effect: SharedImpactEffect;
  readonly declared: boolean;
  readonly additive?: boolean;
  readonly affectsLayerIds: readonly string[];
  readonly affectsGraphLayers?: readonly string[];
  readonly reason?: string;
}

/** The host's authoritative verdict on a candidate edit. */
export interface SoundEditScope {
  readonly passed: boolean;
  readonly violations: readonly SoundEditViolation[];
  readonly diff: SoundEditDiff;
  readonly preserve: readonly SoundEditPreserveResult[];
  readonly sharedImpact: readonly SoundEditSharedImpactResult[];
  readonly summary: Readonly<Record<string, unknown>>;
  readonly affectedNodeIds?: readonly string[];
  readonly affectedLayerIds?: readonly string[];
  readonly affectedGraphLayers?: readonly string[];
  /** M3-05a: UI-ready display facts (units, layers) computed by the host. */
  readonly display?: SoundEditDisplay | null;
}

/** A non-blocking honesty note attached to an edit plan (for example a static
 * parameter that is currently driven by an envelope). */
export interface SoundEditNote {
  readonly code: string;
  readonly nodeId?: string;
  readonly parameterId?: string;
  readonly message: string;
}

/** One persisted iterative-edit record (`edits[]` in the project history). */
export interface ProjectHistoryEditRecord {
  readonly editId: string;
  readonly conversationId: string | null;
  readonly draftId: string | null;
  readonly status: SoundEditStatus;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly baseGraphRevision: number | null;
  readonly appliedRevision: number | null;
  readonly appliedAt: string | null;
  readonly instruction: string | null;
  readonly summary: string | null;
  readonly editType: SoundEditType | string | null;
  readonly planId: string | null;
  readonly editPlan: SoundEditPlan;
  readonly scopeCheck: {
    readonly passed?: boolean;
    readonly violations?: readonly SoundEditViolation[];
    readonly preserve?: readonly SoundEditPreserveResult[];
    readonly sharedImpact?: readonly SoundEditSharedImpactResult[];
    readonly summary?: Readonly<Record<string, unknown>>;
    readonly diff?: SoundEditDiff;
    readonly affectedNodeIds?: readonly string[];
    readonly affectedLayerIds?: readonly string[];
    readonly affectedGraphLayers?: readonly string[];
    readonly [key: string]: unknown;
  } | null;
  readonly model: SoundEditModel | null;
  readonly provider: string | null;
  readonly usage: SoundEditModelUsage | null;
  readonly latencyMs: number | null;
}

/* ------------------------------------------------------------------ */
/* Display-side readers (never a security boundary)                    */
/* ------------------------------------------------------------------ */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseFailure(code: string, message: string, path: string): Result<SoundEditPlan> {
  const error: ApiFailure = { code, message, path };
  return { ok: false, error };
}

const EDIT_TYPES: readonly SoundEditType[] = ["parameter", "envelope", "structure", "clarify"];
const EDIT_STATUSES: readonly string[] = [
  "validated", "applied", "discarded", "expired", "rejected", "cancelled",
];

/**
 * Defensive reader for a SoundEditPlan received from the host.
 *
 * Display guard only: the Python validator is authoritative about references,
 * locks, budgets and what may be edited. This reader makes sure a plan document
 * cannot break a view:
 *
 * - the value must be a JSON object;
 * - `schemaVersion` must be `"1.0"`;
 * - `intent` must carry a non-empty summary and a known `editType`;
 * - `targets` must be an object whose array members (when present) are arrays;
 * - `clarification`, when `needed`, must carry a non-empty question;
 * - `status`, when present, must be a known lifecycle status.
 */
export function parseSoundEditPlan(value: unknown): Result<SoundEditPlan> {
  if (!isRecord(value)) {
    return parseFailure("INVALID_SCHEMA", "SoundEditPlan 必须是 JSON 对象。", "$");
  }
  if (value["schemaVersion"] !== SOUND_EDIT_PLAN_SCHEMA_VERSION) {
    return parseFailure(
      "EDIT_UNSUPPORTED_VERSION",
      `不支持的 SoundEditPlan schemaVersion：${JSON.stringify(value["schemaVersion"]) ?? "缺失"}；`
        + `当前 Studio 只读 ${SOUND_EDIT_PLAN_SCHEMA_VERSION}。`,
      "$.schemaVersion",
    );
  }
  const intent = value["intent"];
  if (!isRecord(intent) || typeof intent["summary"] !== "string" || intent["summary"].trim() === "") {
    return parseFailure("INVALID_SCHEMA", "SoundEditPlan 缺少 intent.summary。", "$.intent.summary");
  }
  if (!EDIT_TYPES.includes(intent["editType"] as SoundEditType)) {
    return parseFailure(
      "INVALID_SCHEMA",
      "SoundEditPlan 的 intent.editType 不是已知的编辑类型（parameter / envelope / structure / clarify）。",
      "$.intent.editType",
    );
  }
  const targets = value["targets"];
  if (targets === undefined) {
    if (intent["editType"] !== "clarify") {
      return parseFailure("INVALID_SCHEMA", "SoundEditPlan 缺少 targets。", "$.targets");
    }
  } else if (!isRecord(targets)) {
    return parseFailure("INVALID_SCHEMA", "SoundEditPlan 的 targets 必须是对象。", "$.targets");
  } else {
    for (const key of ["layers", "nodes", "parameters", "envelopes", "newNodes",
                       "removeNodes", "newConnections", "removeConnections"]) {
      if (targets[key] !== undefined && !Array.isArray(targets[key])) {
        return parseFailure("INVALID_SCHEMA",
          `SoundEditPlan 的 targets.${key} 必须是数组。`, `$.targets.${key}`);
      }
    }
  }
  const clarification = value["clarification"];
  if (clarification !== undefined && clarification !== null) {
    if (!isRecord(clarification)) {
      return parseFailure("INVALID_SCHEMA", "SoundEditPlan 的 clarification 必须是对象或 null。",
        "$.clarification");
    }
    if (clarification["needed"] === true
        && (typeof clarification["question"] !== "string" || clarification["question"].trim() === "")) {
      return parseFailure("INVALID_SCHEMA", "clarification 需要非空的 question。",
        "$.clarification.question");
    }
  }
  const status = value["status"];
  if (status !== undefined && !EDIT_STATUSES.includes(status as string)) {
    return parseFailure("INVALID_SCHEMA", "SoundEditPlan 的 status 不是已知的生命周期状态。", "$.status");
  }
  return { ok: true, value: value as unknown as SoundEditPlan };
}

/** Whether the plan is a clarification request (the agent asks, nothing is written). */
export function editPlanNeedsClarification(plan: SoundEditPlan | null | undefined): boolean {
  return plan?.clarification?.needed === true;
}

/** Extract the edit plan from an `edit.plan.created` / `draft.created` payload. */
export function soundEditPlanFromDraftPayload(payload: unknown): SoundEditPlan | null {
  if (!isRecord(payload)) return null;
  let candidate: unknown = payload["editPlan"];
  if (candidate === undefined) {
    const draft = payload["draft"];
    if (isRecord(draft)) candidate = draft["editPlan"];
  }
  const parsed = parseSoundEditPlan(candidate);
  return parsed.ok ? parsed.value : null;
}

/** Extract the host scope verdict from a payload or draft record; never throws. */
export function soundEditScopeFromDraftPayload(payload: unknown): SoundEditScope | null {
  if (!isRecord(payload)) return null;
  let candidate: unknown = payload["editScope"];
  if (candidate === undefined) {
    const draft = payload["draft"];
    if (isRecord(draft)) candidate = draft["editScope"];
  }
  if (!isRecord(candidate) || typeof candidate["passed"] !== "boolean") return null;
  return candidate as unknown as SoundEditScope;
}

/** The semantic diff of an edit (from `draft.editDiff` or `draft.created`). */
export function soundEditDiffFromDraftPayload(payload: unknown): SoundEditDiff | null {
  if (!isRecord(payload)) return null;
  let candidate: unknown = payload["editDiff"];
  if (candidate === undefined) {
    const draft = payload["draft"];
    if (isRecord(draft)) candidate = draft["editDiff"];
  }
  if (!isRecord(candidate) || !isRecord(candidate["counts"])) return null;
  return candidate as unknown as SoundEditDiff;
}

/** The edit id of a draft payload, or `null` for a creation draft. */
export function soundEditIdFromDraftPayload(payload: unknown): string | null {
  if (!isRecord(payload)) return null;
  const direct = payload["editId"];
  if (typeof direct === "string" && direct !== "") return direct;
  const draft = payload["draft"];
  if (isRecord(draft) && typeof draft["editId"] === "string" && draft["editId"] !== "") {
    return draft["editId"];
  }
  return null;
}

/**
 * One short user-facing sentence for an edit plan: what kind of edit and how
 * many objects it names. Only reads data the plan really carries.
 */
export function editPlanSummaryLine(plan: SoundEditPlan): string {
  const targets = plan.targets;
  const parts: string[] = [];
  const parameters = targets?.parameters?.length ?? 0;
  const envelopes = targets?.envelopes?.length ?? 0;
  const addedNodes = targets?.newNodes?.length ?? 0;
  const addedConnections = targets?.newConnections?.length ?? 0;
  const removedNodes = targets?.removeNodes?.length ?? 0;
  const removedConnections = targets?.removeConnections?.length ?? 0;
  if (parameters > 0) parts.push(`${parameters} 个参数`);
  if (envelopes > 0) parts.push(`${envelopes} 个包络`);
  if (addedNodes > 0) parts.push(`新增 ${addedNodes} 个节点`);
  if (addedConnections > 0) parts.push(`新增 ${addedConnections} 条连线`);
  if (removedNodes > 0) parts.push(`删除 ${removedNodes} 个节点`);
  if (removedConnections > 0) parts.push(`删除 ${removedConnections} 条连线`);
  if (plan.intent.editType === "clarify") return `需要澄清：${plan.intent.summary}`;
  if (parts.length === 0) return plan.intent.summary;
  return `${plan.intent.summary}（涉及 ${parts.join("、")}）`;
}

/** Violation codes the Studio is expected to explain in plain language. */
export const SOUND_EDIT_VIOLATION_CODES = {
  parameterUnauthorized: "EDIT_PARAMETER_CHANGE_UNAUTHORIZED",
  envelopeUnauthorized: "EDIT_ENVELOPE_CHANGE_UNAUTHORIZED",
  nodeAddUndeclared: "EDIT_NEW_NODE_UNDECLARED",
  nodeRemoveUnauthorized: "EDIT_NODE_REMOVAL_UNAUTHORIZED",
  connectionUndeclared: "EDIT_NEW_CONNECTION_UNDECLARED",
  connectionRemovalUnauthorized: "EDIT_CONNECTION_REMOVAL_UNAUTHORIZED",
  preserveViolation: "EDIT_PRESERVE_VIOLATION",
  sharedImpactUndeclared: "EDIT_SHARED_IMPACT_UNDECLARED",
  sharedImpactOnPreserved: "EDIT_SHARED_IMPACT_ON_PRESERVED",
  locked: "EDIT_LOCKED",
  noChange: "EDIT_NO_CHANGE",
} as const;
