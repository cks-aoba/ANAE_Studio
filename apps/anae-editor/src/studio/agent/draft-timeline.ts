/**
 * Pure reduction of real draft-task events into the staged execution timeline
 * shown in the Agent panel (M3-03).
 *
 * Only stages that a real `draft.*`, `plan.*`, `validation.*`, `repair.*`,
 * `execution.*` or `mapping` event reported become visible. Model text is never
 * used to invent a step, and durations come from the server payload when present
 * (falling back to the client-received event order otherwise).
 *
 * M3-04 adds the planning stage (`plan`) before generation and the host-computed
 * plan↔candidate mapping (`mapping`) after isolated execution. The plan model
 * call is attributed to `plan` through `payload.phase === "plan"`; generation
 * calls keep the existing `model` stage.
 */

export type DraftStageId =
  | "context"
  | "plan"
  | "model"
  | "validation"
  | "repair"
  | "execution"
  | "mapping"
  | "building"
  // M3-05 edit stages: only appear when the host really reported them.
  | "editRead"
  | "editLocate"
  | "editDependencies"
  | "editRender"
  | "editDiff"
  | "editConstraints";

export type DraftStageStatus = "pending" | "active" | "done" | "failed" | "skipped";

export interface DraftTimelineEvent {
  readonly type: string;
  readonly at: string;
  readonly payload: Readonly<Record<string, unknown>>;
}

export interface DraftStage {
  readonly id: DraftStageId;
  readonly status: DraftStageStatus;
  /** Server-measured duration of the completed step, in milliseconds. */
  readonly durationMs: number | null;
  /** Detail lines that really arrived with the events (diagnostics, mode...). */
  readonly detail: readonly string[];
  /** How many times this stage started (the repair loop can revisit stages). */
  readonly attempts: number;
}

export const DRAFT_STAGE_ORDER: readonly DraftStageId[] = [
  "context",
  "editRead",
  "editLocate",
  "editDependencies",
  "plan",
  "model",
  "validation",
  "repair",
  "execution",
  "editRender",
  "editDiff",
  "editConstraints",
  "mapping",
  "building",
];

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? Math.round(value)
    : null;
}

function stringOrNull(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function addDetail(sink: string[], text: string | null): void {
  if (text === null || sink.includes(text)) return;
  if (sink.length < 3) sink.push(text);
}

function layerCountDetail(value: unknown): string | null {
  const count = numberOrNull(value);
  if (count === null) return null;
  return `${count} layer${count === 1 ? "" : "s"}`;
}

/** Short display form of a host-generated plan id (`plan-[0-9a-f]{16}`). */
function shortPlanId(value: unknown): string | null {
  const planId = stringOrNull(value);
  if (planId === null) return null;
  return planId.length > 20 ? `${planId.slice(0, 20)}…` : planId;
}

/**
 * One honest line for a mapping summary: the host counts how many planned
 * layers really exist in the candidate graph. No mapping, no line.
 */
function mappingSummaryDetail(value: unknown): string | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return null;
  const record = value as Readonly<Record<string, unknown>>;
  const count = (key: string): number => numberOrNull(record[key]) ?? 0;
  const implemented = count("implemented");
  const partial = count("partial");
  const missing = count("missing");
  const unsupported = count("unsupported");
  const totalValue = numberOrNull(record["total"]);
  const total = totalValue ?? implemented + partial + missing + unsupported;
  if (total <= 0) return null;
  if (partial + missing + unsupported === 0) {
    return `${implemented}/${total} layers implemented`;
  }
  const parts: string[] = [];
  if (partial > 0) parts.push(`${partial} partial`);
  if (missing > 0) parts.push(`${missing} missing`);
  if (unsupported > 0) parts.push(`${unsupported} unsupported`);
  return parts.join(", ");
}

/**
 * Fold the received events into an ordered stage list.
 *
 * A stage appears with the first event that really belongs to it. `done` means
 * the server reported that stage as finished; `failed` means it reported a
 * failure there; `skipped` is only used when the whole task was cancelled.
 */
export function deriveDraftStages(
  events: readonly DraftTimelineEvent[],
): readonly DraftStage[] {
  const statuses = new Map<DraftStageId, DraftStageStatus>();
  const durations = new Map<DraftStageId, number | null>();
  const details = new Map<DraftStageId, string[]>();
  const attempts = new Map<DraftStageId, number>();
  const seen = new Set<DraftStageId>();

  const ensure = (id: DraftStageId): void => {
    if (seen.has(id)) return;
    seen.add(id);
    statuses.set(id, "pending");
    durations.set(id, null);
    details.set(id, []);
    attempts.set(id, 0);
  };
  const start = (id: DraftStageId): void => {
    ensure(id);
    const index = DRAFT_STAGE_ORDER.indexOf(id);
    for (const prior of DRAFT_STAGE_ORDER.slice(0, index)) {
      if (statuses.get(prior) === "active") statuses.set(prior, "done");
    }
    statuses.set(id, "active");
    attempts.set(id, (attempts.get(id) ?? 0) + 1);
  };
  const finish = (id: DraftStageId, payload: Readonly<Record<string, unknown>>): void => {
    ensure(id);
    statuses.set(id, "done");
    const value = numberOrNull(payload["durationMs"]);
    if (value !== null) durations.set(id, value);
  };
  const fail = (id: DraftStageId, payload: Readonly<Record<string, unknown>>): void => {
    ensure(id);
    statuses.set(id, "failed");
    const value = numberOrNull(payload["durationMs"]);
    if (value !== null) durations.set(id, value);
    const diagnostics = payload["diagnostics"];
    if (Array.isArray(diagnostics)) {
      for (const item of diagnostics.slice(0, 3)) {
        if (item === null || typeof item !== "object") continue;
        const record = item as Readonly<Record<string, unknown>>;
        const code = stringOrNull(record["code"]);
        const message = stringOrNull(record["message"]);
        if (code !== null && message !== null) addDetail(details.get(id)!, `${code}: ${message}`);
        else if (code !== null) addDetail(details.get(id)!, code);
      }
    }
    const error = payload["error"];
    if (error !== null && typeof error === "object") {
      addDetail(details.get(id)!,
                stringOrNull((error as Readonly<Record<string, unknown>>)["message"]));
    }
  };
  const addIsolation = (id: DraftStageId, payload: Readonly<Record<string, unknown>>): void => {
    const isolation = payload["isolation"];
    if (isolation === null || typeof isolation !== "object") return;
    const record = isolation as Readonly<Record<string, unknown>>;
    const mode = stringOrNull(record["mode"]);
    const verified = record["verified"] === true;
    if (mode === null) return;
    addDetail(details.get(id)!,
              verified ? `${mode} · verified` : `${mode} · resource limits only`);
  };

  for (const event of events) {
    const payload = event.payload;
    const phase = stringOrNull(payload["phase"]);
    switch (event.type) {
      case "draft.started":
        break;
      case "context.prepared":
        ensure("context");
        finish("context", payload);
        {
          const modules = numberOrNull(payload["modules"]);
          const nodes = numberOrNull(payload["nodes"]);
          if (modules !== null || nodes !== null) {
            addDetail(details.get("context")!,
                      `${modules ?? "?"} modules · ${nodes ?? "?"} nodes`);
          }
        }
        break;
      case "plan.started":
        start("plan");
        break;
      // -- M3-05 iterative edit stages (real `edit.*` events only) --------
      case "edit.started": {
        ensure("editRead");
        statuses.set("editRead", "done");
        attempts.set("editRead", (attempts.get("editRead") ?? 0) + 1);
        const value = numberOrNull(payload["durationMs"]);
        if (value !== null) durations.set("editRead", value);
        addDetail(details.get("editRead")!,
                  numberOrNull(payload["nodeCount"]) === null
                    ? null
                    : `${payload["nodeCount"]} nodes`);
        addDetail(details.get("editRead")!,
                  payload["planStale"] === true ? "plan stale" : null);
        addDetail(details.get("editRead")!,
                  payload["hasPreviousEdit"] === true ? "reference edit" : null);
        break;
      }
      case "edit.targets.located": {
        ensure("editRead");
        if (statuses.get("editRead") === "active") statuses.set("editRead", "done");
        ensure("editLocate");
        statuses.set("editLocate", "done");
        const count = numberOrNull(payload["targetCount"]);
        addDetail(details.get("editLocate")!,
                  count === null ? null : `${count} target${count === 1 ? "" : "s"}`);
        break;
      }
      case "edit.dependencies.checked": {
        ensure("editDependencies");
        statuses.set("editDependencies", "done");
        const duration = numberOrNull(payload["durationMs"]);
        if (duration !== null) durations.set("editDependencies", duration);
        const blocked = numberOrNull(payload["blocked"]);
        if (blocked !== null && blocked > 0) {
          addDetail(details.get("editDependencies")!, `${blocked} blocked`);
        }
        break;
      }
      case "edit.clarification": {
        ensure("plan");
        statuses.set("plan", "done");
        const question = stringOrNull(payload["question"]);
        if (question !== null) addDetail(details.get("plan")!, question);
        addDetail(details.get("plan")!, "clarification requested");
        break;
      }
      case "edit.render.checked": {
        ensure("editRender");
        statuses.set("editRender", "done");
        const duration = numberOrNull(payload["durationMs"]);
        if (duration !== null) durations.set("editRender", duration);
        addDetail(details.get("editRender")!,
                  payload["renderable"] === false ? "unrenderable" : "renderable");
        break;
      }
      case "edit.diff.computed": {
        ensure("editDiff");
        statuses.set("editDiff", "done");
        const counts = payload["summary"];
        if (counts !== null && typeof counts === "object") {
          const record = counts as Readonly<Record<string, unknown>>;
          const changed = numberOrNull(record["changedParameters"]);
          if (changed !== null) addDetail(details.get("editDiff")!, `${changed} params`);
          const added = numberOrNull(record["addedNodes"]);
          if (added !== null && added > 0) addDetail(details.get("editDiff")!, `+${added} nodes`);
          const removed = numberOrNull(record["removedNodes"]);
          if (removed !== null && removed > 0) addDetail(details.get("editDiff")!, `-${removed} nodes`);
        }
        break;
      }
      case "edit.constraints.checked": {
        ensure("editConstraints");
        statuses.set("editConstraints", "done");
        const passed = payload["passed"] === true;
        if (!passed) statuses.set("editConstraints", "failed");
        const violations = numberOrNull(payload["violationCount"]);
        if (violations !== null && violations > 0) {
          addDetail(details.get("editConstraints")!, `${violations} violation${violations === 1 ? "" : "s"}`);
        } else {
          addDetail(details.get("editConstraints")!, "constraints kept");
        }
        break;
      }
      case "edit.plan.failed": {
        ensure("plan");
        fail("plan", payload);
        break;
      }
      // M3-05b: one bounded edit-plan repair, symmetrically with plan repair.
      case "edit.plan.repair.started": {
        ensure("plan");
        statuses.set("plan", "active");
        attempts.set("plan", (attempts.get("plan") ?? 0) + 1);
        addDetail(details.get("plan")!, "edit plan repair (attempt 2)");
        const reason = stringOrNull(payload["reason"]);
        if (reason !== null) addDetail(details.get("plan")!, reason);
        const technical = stringOrNull(payload["detail"]);
        if (technical !== null) addDetail(details.get("plan")!, technical);
        break;
      }
      case "edit.plan.repaired": {
        ensure("plan");
        statuses.set("plan", "done");
        const repairMs = numberOrNull(payload["durationMs"]);
        const line = repairMs === null ? "edit plan repaired (attempt 2)"
          : `edit plan repaired (attempt 2, ${repairMs} ms)`;
        const sink = details.get("plan")!;
        const attemptLine = sink.indexOf("edit plan repair (attempt 2)");
        if (attemptLine >= 0) sink[attemptLine] = line;
        else addDetail(sink, line);
        break;
      }
      case "edit.plan.created": {
        ensure("plan");
        statuses.set("plan", "done");
        const editType = stringOrNull(payload["editType"]);
        if (editType !== null) addDetail(details.get("plan")!, editType);
        break;
      }
      case "plan.validated": {
        finish("plan", payload);
        addDetail(details.get("plan")!, layerCountDetail(payload["layerCount"]));
        addDetail(details.get("plan")!, stringOrNull(payload["designType"]));
        break;
      }
      case "plan.created": {
        ensure("plan");
        statuses.set("plan", "done");
        addDetail(details.get("plan")!, layerCountDetail(payload["layerCount"]));
        addDetail(details.get("plan")!, shortPlanId(payload["planId"]));
        break;
      }
      case "plan.failed":
        fail("plan", payload);
        break;
      // M3-05b: one bounded automatic plan repair, driven by real events.
      case "plan.repair.started": {
        ensure("plan");
        statuses.set("plan", "active");
        attempts.set("plan", (attempts.get("plan") ?? 0) + 1);
        addDetail(details.get("plan")!, "plan repair (attempt 2)");
        const reason = stringOrNull(payload["reason"]);
        if (reason !== null) addDetail(details.get("plan")!, reason);
        const technical = stringOrNull(payload["detail"]);
        if (technical !== null) addDetail(details.get("plan")!, technical);
        break;
      }
      case "plan.repaired": {
        ensure("plan");
        statuses.set("plan", "done");
        const repairMs = numberOrNull(payload["durationMs"]);
        const line = repairMs === null ? "plan repaired (attempt 2)"
          : `plan repaired (attempt 2, ${repairMs} ms)`;
        const sink = details.get("plan")!;
        const attemptLine = sink.indexOf("plan repair (attempt 2)");
        if (attemptLine >= 0) sink[attemptLine] = line;
        else addDetail(sink, line);
        break;
      }
      case "plan.cancelled":
        ensure("plan");
        statuses.set("plan", "skipped");
        break;
      case "plan.mapping": {
        finish("mapping", payload);
        addDetail(details.get("mapping")!, mappingSummaryDetail(payload["summary"]));
        break;
      }
      case "plan.partial": {
        ensure("mapping");
        const incomplete = payload["incomplete"];
        if (Array.isArray(incomplete) && incomplete.length > 0) {
          const count = incomplete.length;
          addDetail(details.get("mapping")!,
                    `${count} incomplete layer${count === 1 ? "" : "s"}`);
        }
        break;
      }
      case "model.requested":
        if (phase === "plan") {
          // The planning model call belongs to the plan stage: start it once,
          // even if `plan.started` was not delivered.
          ensure("plan");
          if (statuses.get("plan") !== "active") start("plan");
        } else {
          start("model");
        }
        break;
      case "model.completed": {
        if (phase === "plan") {
          // Still planning: keep the stage active until `plan.validated` /
          // `plan.created` reports the host verdict.
          ensure("plan");
          if (statuses.get("plan") === "pending") statuses.set("plan", "active");
          const model = stringOrNull(payload["model"]);
          if (model !== null) addDetail(details.get("plan")!, model);
        } else {
          ensure("model");
          finish("model", payload);
          const model = stringOrNull(payload["model"]);
          if (model !== null) addDetail(details.get("model")!, model);
        }
        break;
      }
      case "validation.started":
        start("validation");
        break;
      case "validation.failed":
        fail("validation", payload);
        break;
      case "repair.started": {
        ensure("repair");
        statuses.set("repair", "active");
        attempts.set("repair", (attempts.get("repair") ?? 0) + 1);
        const next = numberOrNull(payload["nextAttempt"]);
        const budget = numberOrNull(payload["budget"]);
        if (next !== null && budget !== null) {
          addDetail(details.get("repair")!, `attempt ${next}/${budget}`);
        }
        const count = numberOrNull(payload["diagnosticCount"]);
        if (count !== null && count > 0) addDetail(details.get("repair")!, `${count} diagnostics`);
        break;
      }
      case "repair.completed":
        finish("repair", payload);
        break;
      case "execution.started":
        start("execution");
        addIsolation("execution", payload);
        break;
      case "execution.completed":
        finish("execution", payload);
        addIsolation("execution", payload);
        {
          const resources = payload["resources"];
          if (resources !== null && typeof resources === "object") {
            const record = resources as Readonly<Record<string, unknown>>;
            const wall = numberOrNull(record["wallMs"]);
            const cpu = numberOrNull(record["cpuMs"]);
            if (wall !== null) addDetail(details.get("execution")!, `${wall} ms wall`);
            if (cpu !== null) addDetail(details.get("execution")!, `${cpu} ms CPU`);
          }
        }
        break;
      case "execution.failed":
        fail("execution", payload);
        addIsolation("execution", payload);
        break;
      case "draft.building":
        start("building");
        break;
      case "draft.created":
      case "draft.completed": {
        for (const id of seen) {
          if (statuses.get(id) === "active") statuses.set(id, "done");
        }
        break;
      }
      case "draft.cancelled": {
        for (const id of seen) {
          if (statuses.get(id) === "active") statuses.set(id, "skipped");
        }
        break;
      }
      case "draft.failed": {
        for (const id of seen) {
          if (statuses.get(id) === "active") statuses.set(id, "skipped");
        }
        break;
      }
      default:
        break;
    }
  }
  return DRAFT_STAGE_ORDER.filter((id) => seen.has(id)).map((id) => ({
    id,
    status: statuses.get(id) ?? "pending",
    durationMs: durations.get(id) ?? null,
    detail: [...(details.get(id) ?? [])],
    attempts: attempts.get(id) ?? 1,
  }));
}

/** Total elapsed time the server reported for a finished draft, if any. */
export function draftTaskElapsedMs(
  events: readonly DraftTimelineEvent[],
): number | null {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const value = numberOrNull(events[index]!.payload["elapsedMs"]);
    if (value !== null) return value;
  }
  return null;
}
