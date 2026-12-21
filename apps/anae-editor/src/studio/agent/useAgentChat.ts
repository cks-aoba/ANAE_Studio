/**
 * The single state owner for the Studio agent chat (M3-01).
 *
 * It talks to the real backend only: provider presets and settings, one
 * conversation, one streaming run at a time, cancellation and usage. It never
 * simulates a model, never stores a key and never lets an older run write into a
 * newer conversation (each send/cancel bumps a generation token and the SSE
 * reducer rejects foreign `runId`s).
 */

import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  AneApiError,
  createAneApiClient,
  editPlanNeedsClarification,
  parseSoundPlan,
  soundEditDiffFromDraftPayload,
  soundEditIdFromDraftPayload,
  soundEditPlanFromDraftPayload,
  soundEditScopeFromDraftPayload,
  soundPlanFromDraftPayload,
  type AneApiClient,
  type AgentCapabilities,
  type AgentConversationMessage,
  type AgentConnectionTestInput,
  type AgentConnectionTestResult,
  type AgentConversation,
  type AgentMessageError,
  type AgentModelInfo,
  type AgentProfile,
  type AgentProfileInput,
  type AgentProviderPreset,
  type AgentSettingsStatus,
  type AgentDraftApplied,
  type AgentDraftCreated,
  type AgentDraftExecution,
  type AgentSoundDraft,
  type ProjectHistoryBundle,
  type ProjectHistoryConversation,
  type ProjectHistoryMessage,
  type ProjectHistoryEditRecord,
  type ProjectHistoryPlanRecord,
  type ProjectHistoryPlanStatus,
  type ProjectHistorySaved,
  type ProjectHistoryStatus,
  type ProjectSaveHistoryInfo,
  type SoundEditClarification,
  type SoundEditDiff,
  type SoundEditDisplay,
  type SoundEditNote,
  type SoundEditPlan,
  type SoundEditScope,
  type SoundPlan,
} from "../../../../../packages/anae-api-client/src/index.ts";
import type { AgentVisualPhase } from "../store/projectStore.ts";
import {
  deriveDraftStages,
  draftTaskElapsedMs,
  type DraftStage,
  type DraftTimelineEvent,
} from "./draft-timeline.ts";
import {
  soundPlanMappingView,
  type SoundPlanMappingView,
} from "./sound-plan-ui.ts";
import {
  createAgentRunView,
  elapsedSeconds,
  groupTurns,
  isTerminal,
  isWorking,
  legacyModeFromSettings,
  parseWorkMode,
  reduceAgentEvent,
  type AgentPhase,
  type AgentRunView,
  type AgentTurn,
  type AgentWorkMode,
} from "./chat-model.ts";
import type { AgentAttachment } from "./types.ts";

const CONVERSATION_KEY = "anae.agentConversationId";
const MODE_KEY = "anae.agentMode";
const LEGACY_SETTINGS_KEY = "anae.agentSettings";

export interface AgentChatOptions {
  readonly client?: AneApiClient;
  readonly onPhase?: (phase: AgentVisualPhase) => void;
  /** M3-02c: the authoritative project accepted a confirmed draft. */
  readonly onDraftApplied?: (applied: AgentDraftApplied) => void;
}

/** Result of one project save, as handed over by `StudioShell` (M3-02b-2). */
export interface AgentProjectSavedInput {
  readonly sessionId: string;
  readonly path: string;
  readonly graphRevision: number;
  readonly history?: ProjectSaveHistoryInfo | null;
}

/** Two independent outcomes so the UI can say "project saved, history failed". */
export interface AgentHistorySyncState {
  readonly projectSaved: boolean;
  readonly historySaved: boolean;
  readonly path: string | null;
  readonly message: string | null;
}

/**
 * A refused history write because the server moved since this tab loaded it.
 * The local content is kept intact; nothing is overwritten or resurrected.
 */
export interface AgentHistoryConflict {
  readonly kind: "changed" | "cleared" | "unreadable";
  readonly path: string;
  readonly localVersionId: string | null;
  readonly serverVersionId: string | null;
  readonly serverConversations: number | null;
  readonly serverDrafts: number | null;
  readonly message: string;
}

export interface AgentSendInput {
  readonly text: string;
  readonly attachments?: readonly AgentAttachment[];
  /** Per-message deep-thinking override (undefined = use the profile setting). */
  readonly thinking?: boolean;
}

function resolveApiBase(): string {
  if (typeof window === "undefined") return "";
  const override = new URLSearchParams(window.location.search).get("api");
  return override === null ? "" : override.trim();
}

function readStorage(key: string): string | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string | null): void {
  try {
    if (typeof window === "undefined") return;
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    // Storage may be unavailable (private mode); the chat still works in memory.
  }
}

function errorFrom(error: unknown): AgentMessageError {
  if (error instanceof AneApiError) {
    return {
      code: error.failure.code,
      message: error.failure.message,
    };
  }
  if (error instanceof Error) {
    return { code: "INTERNAL", message: error.message };
  }
  return { code: "INTERNAL", message: String(error) };
}

export function useAgentChat(options: AgentChatOptions = {}) {
  const client = options.client ?? createAneApiClient(
    resolveApiBase() === "" ? {} : { baseUrl: resolveApiBase() },
  );

  const providers = ref<readonly AgentProviderPreset[]>([]);
  const providersError = ref(false);
  const capabilityNote = ref("");
  const settings = ref<AgentSettingsStatus | null>(null);
  const conversation = ref<AgentConversation | null>(null);
  const run = ref<AgentRunView>(createAgentRunView());
  const capabilities = ref<AgentCapabilities | null>(null);
  const agentError = ref<AgentMessageError | null>(null);
  const loading = ref(false);
  const busy = ref(false);
  const testing = ref(false);
  const testResult = ref<AgentConnectionTestResult | null>(null);
  const models = ref<readonly AgentModelInfo[]>([]);
  const modelsSupported = ref<boolean | null>(null);
  const modelsMessage = ref("");
  const modelsLoading = ref(false);
  const elapsed = ref(0);
  const initialized = ref(false);
  const mode = ref<AgentWorkMode>(loadWorkMode());
  const lastSend = ref<AgentSendInput | null>(null);
  // M3-02b/02c: project-scoped creative history and the pending sound draft.
  const project = ref<{ sessionId: string; path: string | null; graphRevision: number } | null>(null);
  const historyConversations = ref<readonly ProjectHistoryConversation[]>([]);
  const historyStatus = ref<ProjectHistoryStatus | null>(null);
  const historyLoading = ref(false);
  const historySaving = ref(false);
  const historyError = ref<string | null>(null);
  const historyConflict = ref<AgentHistoryConflict | null>(null);
  // Set when a trusted Studio save changed the project file SHA while the
  // history binding still points at the previous SHA. The next history write
  // relinks it using the SAME local base version (the server keeps the version
  // until that write), so a failed write can be retried without bypassing CAS.
  const historyRelinkPending = ref(false);
  const historySync = ref<AgentHistorySyncState>({
    projectSaved: false,
    historySaved: false,
    path: null,
    message: null,
  });
  const soundDraft = ref<AgentSoundDraft | null>(null);
  // M3-04: the host-validated SoundPlan and the mapping the host computed from
  // it to the candidate graph. The plan card is rendered from these; the plan
  // is a proposal, never current project content.
  const livePlan = ref<SoundPlan | null>(null);
  const livePlanMapping = ref<SoundPlanMappingView | null>(null);
  // Plans restored read-only from the project's creative history bundle.
  const historyPlans = ref<readonly ProjectHistoryPlanRecord[]>([]);
  const restoredPlanRecord = ref<ProjectHistoryPlanRecord | null>(null);
  const draftArchive = ref<readonly AgentSoundDraft[]>([]);
  const runArchive = ref<readonly ProjectHistoryBundle["runs"][number][]>([]);
  const draftEvents = ref<readonly { type: string; at: string; payload: Readonly<Record<string, unknown>> }[]>([]);
  const drafting = ref(false);
  const draftTaskId = ref<string | null>(null);
  const draftTaskPhase = ref<"idle" | "starting" | "context" | "model" | "validation"
    | "plan" | "repair" | "execution" | "mapping" | "building" | "completed"
    | "failed" | "cancelled">("idle");
  const draftIntent = ref("");
  const draftTaskLabel = ref("");
  const draftTaskStartedAt = ref<number | null>(null);
  const draftElapsed = ref(0);
  const draftPreviewUrl = ref<string | null>(null);
  const draftPreviewLoading = ref(false);
  const draftPreviewError = ref<string | null>(null);
  // -- M3-05a: local edit state ---------------------------------------
  // The *display* history of applied/discarded edits is independent from the
  // original SoundPlan's lifecycle (I-024: an edit draft never rewrites it).
  const liveEditPlan = ref<SoundEditPlan | null>(null);
  const liveEditScope = ref<SoundEditScope | null>(null);
  const liveEditDiff = ref<SoundEditDiff | null>(null);
  const liveEditNotes = ref<readonly SoundEditNote[]>([]);
  const liveEditDisplay = ref<SoundEditDisplay | null>(null);
  const editClarification = ref<SoundEditClarification | null>(null);
  const editHistory = ref<readonly ProjectHistoryEditRecord[]>([]);
  const editHistoryLoading = ref(false);
  // A/B audition: the real candidate render and the real base render.
  const basePreviewUrl = ref<string | null>(null);
  const candidatePreviewUrl = ref<string | null>(null);
  const previewSide = ref<"base" | "candidate" | null>(null);
  const previewRenderingSide = ref<"base" | "candidate" | null>(null);
  const draftError = ref<{
    readonly message: string;
    readonly code: string | null;
    readonly stage: string | null;
    readonly detail: string | null;
    readonly retryable: boolean;
    readonly diagnostics: readonly Readonly<Record<string, unknown>>[];
    readonly operations: readonly Readonly<Record<string, unknown>>[];
    readonly instruction: string;
  } | null>(null);
  // Unified entry: the model chooses chat / project question / draft.
  const routing = ref(false);
  const lastRouteAction = ref<"chat" | "project" | "draft" | null>(null);
  let scopeEpoch = 0;
  let draftStreamController: AbortController | null = null;
  let draftTimer: ReturnType<typeof setInterval> | null = null;
  let historySaveToken = 0;
  // Monotonic token: only the newest preview render may become the audition.
  let previewRequestToken = 0;

  const turns = computed<readonly AgentTurn[]>(() =>
    conversation.value === null ? [] : groupTurns(conversation.value.messages));
  const working = computed(() => isWorking(run.value.phase));
  const phase = computed<AgentPhase>(() => run.value.phase);
  const configured = computed(() => settings.value?.configured === true);
  const activeProfile = computed<AgentProfile | null>(() => {
    const value = settings.value;
    if (value === null || value.activeProfileId === null) return null;
    return value.profiles.find((profile) => profile.id === value.activeProfileId) ?? null;
  });

  let streamController: AbortController | null = null;
  let generation = 0;
  let clock: ReturnType<typeof setInterval> | null = null;
  let idleTimer: ReturnType<typeof setTimeout> | null = null;

  function emitPhase(next: AgentVisualPhase): void {
    options.onPhase?.(next);
  }

  // Keep chat's request guard separate: a route hands off to sendChat/startDraft.
  watch(() => routing.value || drafting.value, (busy) => {
    if (busy) {
      if (idleTimer !== null) clearTimeout(idleTimer);
      emitPhase("working");
    } else if (!working.value) {
      emitPhase(soundDraft.value?.status === "created" && draftError.value === null ? "draft-ready" : "idle");
    }
  });

  function stopClock(): void {
    if (clock !== null) {
      clearInterval(clock);
      clock = null;
    }
  }

  function startClock(): void {
    stopClock();
    elapsed.value = 0;
    clock = setInterval(() => {
      elapsed.value = elapsedSeconds(run.value);
    }, 200);
  }

  function cancelIdleTimer(): void {
    if (idleTimer !== null) {
      clearTimeout(idleTimer);
      idleTimer = null;
    }
  }

  function abortStream(): void {
    if (streamController !== null) {
      streamController.abort();
      streamController = null;
    }
  }

  function loadWorkMode(): AgentWorkMode {
    const stored = parseWorkMode(readStorage(MODE_KEY));
    if (stored !== null) return stored;
    // One-time migration of the retired prototype storage: keep only the mode
    // and delete the record, which may hold a plaintext API key from before M3.
    const legacy = legacyModeFromSettings(readStorage(LEGACY_SETTINGS_KEY));
    if (readStorage(LEGACY_SETTINGS_KEY) !== null) {
      writeStorage(LEGACY_SETTINGS_KEY, null);
    }
    return legacy ?? "agent";
  }

  function setMode(next: AgentWorkMode): void {
    mode.value = next;
    writeStorage(MODE_KEY, next);
  }

  async function refreshSettings(): Promise<void> {
    settings.value = await client.agentSettings();
  }

  async function refreshProviders(): Promise<void> {
    try {
      const catalog = await client.agentProviders();
      providers.value = catalog.providers;
      capabilityNote.value = catalog.capabilityNote;
      providersError.value = false;
    } catch {
      providersError.value = true;
    }
  }

  async function refreshCapabilities(): Promise<void> {
    // Without a configured profile the backend answers 422; asking anyway would
    // put a red network entry in the console for a normal first-run state.
    if (settings.value?.configured !== true) {
      capabilities.value = null;
      return;
    }
    try {
      capabilities.value = await client.agentCapabilities();
    } catch {
      capabilities.value = null;
    }
  }

  async function refreshConversation(): Promise<void> {
    const current = conversation.value;
    if (current === null) return;
    const fetched = await client.getAgentConversation(current.id);
    // A slow refresh for an old conversation must not overwrite a newer one
    // started while the request was in flight.
    if (conversation.value?.id === current.id) {
      conversation.value = fetched;
    }
  }

  async function refreshConversationQuietly(): Promise<void> {
    try {
      await refreshConversation();
    } catch {
      // The run state already tells the user what happened.
    }
  }

  async function initialize(): Promise<void> {
    if (initialized.value) return;
    // Discard the former cross-project pointer, keeping model settings and mode.
    writeStorage(CONVERSATION_KEY, null);
    loading.value = true;
    try {
      const [catalog, status] = await Promise.all([
        client.agentProviders(),
        client.agentSettings(),
      ]);
      providers.value = catalog.providers;
      providersError.value = false;
      capabilityNote.value = catalog.capabilityNote;
      settings.value = status;
      await refreshCapabilities();
      agentError.value = null;
    } catch (error) {
      agentError.value = errorFrom(error);
      providersError.value = providers.value.length === 0;
    } finally {
      loading.value = false;
      initialized.value = true;
    }
  }

  function archiveCurrentConversation(): void {
    const current = conversation.value;
    if (current === null || current.messages.length === 0) return;
    const archived = conversationAsHistory(current);
    const rest = historyConversations.value.filter((item) => item.id !== archived.id);
    historyConversations.value = [archived, ...rest];
  }

  function newConversation(): void {
    archiveCurrentConversation();
    const previous = run.value;
    generation += 1;
    abortStream();
    stopClock();
    cancelIdleTimer();
    conversation.value = null;
    run.value = createAgentRunView();
    emitPhase("idle");
    agentError.value = null;
    lastSend.value = null;
    if (draftTaskId.value !== null && project.value !== null) {
      void client.cancelSoundDraftTask(project.value.sessionId, draftTaskId.value)
        .catch(() => undefined);
    }
    resetDraftState();
    // A fresh conversation has no restored draft; the plan card comes back when
    // the user reopens a saved conversation or creates a new draft.
    restoredPlanRecord.value = null;
    if (previous.runId !== null && isWorking(previous.phase)) {
      void client.cancelAgentRun(previous.runId).catch(() => undefined);
    }
  }

  // -- M3-02b: project-scoped creative history -------------------------

  function usageToHistory(usage: AgentConversationMessage["usage"]):
    Readonly<Record<string, number | null>> | null {
    if (usage === null || usage === undefined) return null;
    return {
      inputTokens: usage.input_tokens,
      outputTokens: usage.output_tokens,
      totalTokens: usage.total_tokens,
    };
  }

  function usageFromHistory(usage: ProjectHistoryBundle["runs"][number]["usage"]):
    AgentConversationMessage["usage"] {
    if (usage === null || usage === undefined) return null;
    return {
      input_tokens: usage.inputTokens ?? null,
      output_tokens: usage.outputTokens ?? null,
      total_tokens: usage.totalTokens ?? null,
      reported: true,
      synthetic: false,
    };
  }

  function messageAsHistory(message: AgentConversationMessage): ProjectHistoryMessage {
    const status = message.status === "cancelled" || message.status === "failed"
      ? message.status : "completed";
    return {
      id: message.id,
      role: message.role,
      text: message.text,
      createdAt: message.createdAt,
      status,
      runId: message.runId,
      model: message.model,
      provider: message.provider,
      usage: usageToHistory(message.usage),
      attachments: message.attachments,
      ...(message.draft ? { draft: message.draft } : {}),
    };
  }

  function conversationAsHistory(value: AgentConversation): ProjectHistoryConversation {
    return {
      id: value.id,
      title: value.title,
      createdAt: value.createdAt,
      updatedAt: value.updatedAt,
      messages: value.messages.map(messageAsHistory),
    };
  }

  function draftAsHistory(archived: AgentSoundDraft): ProjectHistoryBundle["drafts"][number] {
    return {
      draftId: archived.draftId,
      conversationId: archived.conversationId ?? `conv-${archived.draftId}`,
      baseGraphRevision: archived.baseGraphRevision,
      status: archived.status,
      createdAt: archived.createdAt,
      summary: archived.summary,
      operationCount: archived.operationCount,
      code: archived.code,
      diagnostics: archived.diagnostics ?? [],
      instruction: archived.instruction,
      operations: archived.operations,
      draftGraphRevision: archived.draftGraphRevision,
      model: archived.model,
      provider: archived.provider,
      usage: usageToHistory(archived.usage),
      latencyMs: archived.latencyMs,
      ...(archived.execution ? { execution: archived.execution } : {}),
    };
  }

  function draftFromHistory(record: ProjectHistoryBundle["drafts"][number]): AgentSoundDraft {
    return {
      draftId: record.draftId,
      conversationId: record.conversationId,
      instruction: record.instruction ?? "",
      summary: record.summary ?? "",
      operations: record.operations ?? [],
      operationCount: record.operationCount,
      code: record.code ?? null,
      diff: null,
      baseGraphRevision: record.baseGraphRevision,
      draftGraphRevision: record.draftGraphRevision ?? null,
      model: record.model ?? null,
      provider: record.provider ?? null,
      usage: usageFromHistory(record.usage),
      latencyMs: record.latencyMs ?? null,
      createdAt: record.createdAt,
      status: record.status,
      ...(record.execution ? { execution: record.execution } : {}),
      ...(record.diagnostics ? { diagnostics: record.diagnostics } : {}),
    };
  }

  function buildHistoryBundle(path: string): ProjectHistoryBundle {
    const current = conversation.value;
    const conversations = [
      ...(current !== null && current.messages.length > 0 ? [conversationAsHistory(current)] : []),
      ...historyConversations.value.filter((item) => item.id !== current?.id),
    ];
    // Runs and drafts come from records captured when they really happened; the
    // chat text is never used to reconstruct times or measurements.
    const runs = [...runArchive.value];
    const drafts = draftArchive.value.map(draftAsHistory);
    return {
      format: "anae-project-history",
      version: 1,
      project: {
        key: "",
        path,
        fileName: path.split(/[\\/]/).pop() ?? path,
        graphId: null,
        createdAt: new Date().toISOString(),
        fileSha256: null,
      },
      savedAt: new Date().toISOString(),
      conversations,
      runs,
      drafts,
      // M3-04: plans ride along in the additive v1 `plans` array; a save must
      // not erase plans the Studio already loaded from this project's history.
      plans: [...historyPlans.value],
      checkpoints: [],
    };
  }

  function isCurrentScope(epoch: number,
                          scope: { sessionId: string; path: string | null }): boolean {
    return epoch === scopeEpoch && project.value !== null
      && project.value.sessionId === scope.sessionId
      && project.value.path === scope.path;
  }

  function stopDraftTimer(): void {
    if (draftTimer !== null) {
      clearInterval(draftTimer);
      draftTimer = null;
    }
  }

  function cancelDraftStream(): void {
    if (draftStreamController !== null) {
      draftStreamController.abort();
      draftStreamController = null;
    }
    stopDraftTimer();
  }

  function resetDraftState(): void {
    cancelDraftStream();
    clearDraftPreview();
    soundDraft.value = null;
    livePlan.value = null;
    livePlanMapping.value = null;
    liveEditPlan.value = null;
    liveEditScope.value = null;
    liveEditDiff.value = null;
    liveEditNotes.value = [];
    liveEditDisplay.value = null;
    editClarification.value = null;
    draftArchive.value = [];
    runArchive.value = [];
    draftEvents.value = [];
    draftError.value = null;
    draftTaskId.value = null;
    draftTaskPhase.value = "idle";
    draftIntent.value = "";
    draftTaskLabel.value = "";
    draftTaskStartedAt.value = null;
    draftElapsed.value = 0;
    drafting.value = false;
  }

  function resetAgentTemporaryState(): void {
    generation += 1;
    abortStream();
    resetDraftState();
    conversation.value = null;
    historyConversations.value = [];
    historyStatus.value = null;
    historyLoading.value = false;
    historySaving.value = false;
    historyError.value = null;
    historyConflict.value = null;
    historyRelinkPending.value = false;
    historyPlans.value = [];
    restoredPlanRecord.value = null;
    editHistory.value = [];
    editHistoryLoading.value = false;
    historySync.value = { projectSaved: false, historySaved: false, path: null, message: null };
    run.value = createAgentRunView();
    agentError.value = null;
    testResult.value = null;
    lastSend.value = null;
    emitPhase("idle");
  }

  async function importConversation(payload: ProjectHistoryConversation,
                                    epoch: number,
                                    scope: { sessionId: string; path: string | null }): Promise<boolean> {
    const imported = await client.importAgentConversation(payload);
    if (!isCurrentScope(epoch, scope)) return false;
    conversation.value = imported;
    run.value = createAgentRunView();
    emitPhase("idle");
    agentError.value = null;
    return true;
  }

  async function loadProjectHistory(epoch: number,
                                    scope: { sessionId: string; path: string | null }): Promise<void> {
    if (!isCurrentScope(epoch, scope) || scope.path === null) return;
    historyLoading.value = true;
    try {
      const snapshot = await client.projectHistory(scope.sessionId);
      if (!isCurrentScope(epoch, scope)) return;
      historyConflict.value = null;
      historyRelinkPending.value = false;
      historyStatus.value = snapshot.status;
      if (snapshot.status.state !== "ok") {
        conversation.value = null;
        historyPlans.value = [];
        restoredPlanRecord.value = null;
        editHistory.value = [];
        return;
      }
      historyConversations.value = snapshot.bundle.conversations;
      // M3-05a: display history of edits comes from the bundle first and is
      // then refreshed from the server (which applies generation/tombstone
      // filters, so a cleared record can never come back).
      editHistory.value = snapshot.bundle.edits ?? [];
      void refreshEditHistory(scope);
      runArchive.value = snapshot.bundle.runs;
      draftArchive.value = snapshot.bundle.drafts.map(draftFromHistory);
      historyPlans.value = snapshot.bundle.plans ?? [];
      const latest = snapshot.bundle.conversations[0];
      if (latest === undefined) {
        conversation.value = null;
        restoredPlanRecord.value = null;
        return;
      }
      const imported = await importConversation(latest, epoch, scope);
      if (!imported || !isCurrentScope(epoch, scope)) return;
      // A saved plan renders read-only for the conversation it belongs to; a
      // conversation without a plan (or an old bundle without `plans`) simply
      // shows no plan card.
      restoredPlanRecord.value = planForConversation(latest.id);
      historyConversations.value = snapshot.bundle.conversations.filter(
        (item) => item.id !== latest.id);
    } catch (error) {
      if (!isCurrentScope(epoch, scope)) return;
      historyConflict.value = null;
      historyStatus.value = { state: "invalid", message: errorFrom(error).message, savedAt: null };
      conversation.value = null;
      historyPlans.value = [];
      restoredPlanRecord.value = null;
      editHistory.value = [];
    } finally {
      if (isCurrentScope(epoch, scope)) historyLoading.value = false;
    }
  }

  async function setProjectScope(next: { sessionId: string; path: string | null;
                                          graphRevision: number } | null): Promise<void> {
    const changed = project.value?.sessionId !== next?.sessionId
      || project.value?.path !== next?.path;
    if (!changed) {
      project.value = next;
      return;
    }
    const previousScope = project.value;
    const previousTask = draftTaskId.value;
    scopeEpoch += 1;
    const epoch = scopeEpoch;
    project.value = next;
    if (previousTask !== null && previousScope !== null) {
      void client.cancelSoundDraftTask(previousScope.sessionId, previousTask)
        .catch(() => undefined);
    }
    resetAgentTemporaryState();
    if (next !== null && next.path !== null) {
      await loadProjectHistory(epoch, next);
    }
  }

  function updateGraphRevision(graphRevision: number): void {
    if (project.value !== null) project.value = { ...project.value, graphRevision };
  }

  /** Read the server's current history version (never used to bypass CAS). */
  async function readServerHistoryVersion(sessionId: string): Promise<{
    versionId: string | null;
    bundle: ProjectHistoryBundle | null;
    state: string;
  } | null> {
    try {
      const snapshot = await client.projectHistory(sessionId);
      const ok = snapshot.status.state === "ok";
      return {
        versionId: ok ? (snapshot.status.versionId ?? null) : null,
        bundle: ok ? snapshot.bundle : null,
        state: snapshot.status.state,
      };
    } catch {
      return null;
    }
  }

  function historyStatusFromSaved(saved: ProjectHistorySaved): ProjectHistoryStatus {
    return {
      state: "ok",
      message: `saved ${saved.conversations} conversation(s)`,
      savedAt: saved.savedAt,
      versionId: saved.versionId ?? null,
      revision: saved.revision ?? 0,
    };
  }

  function conflictMessage(kind: AgentHistoryConflict["kind"]): string {
    if (kind === "cleared") {
      return "服务器上的创作历史已被其他窗口清空；本地保存不会恢复已删除的历史。"
        + "本地内容仍保留在内存中，可另存为新工程后继续。";
    }
    if (kind === "unreadable") {
      return "服务器上的创作历史无法读取（损坏、归属不符或工程文件被外部替换）；"
        + "本次保存未改写历史，本地内容仍保留在内存中。";
    }
    return "服务器上的创作历史已被其他窗口修改；本次保存没有覆盖它，"
      + "本地未同步内容仍保留在内存中。可先另存为新工程以保留本地内容。";
  }

  function setHistoryConflict(input: {
    kind: AgentHistoryConflict["kind"];
    path: string;
    localVersionId: string | null;
    serverVersionId: string | null;
    serverConversations: number | null;
    serverDrafts: number | null;
  }): void {
    const message = conflictMessage(input.kind);
    historyConflict.value = {
      kind: input.kind,
      path: input.path,
      localVersionId: input.localVersionId,
      serverVersionId: input.serverVersionId,
      serverConversations: input.serverConversations,
      serverDrafts: input.serverDrafts,
      message,
    };
    historyError.value = message;
    historySync.value = { projectSaved: true, historySaved: false,
                          path: input.path, message };
  }

  /**
   * Refuse a write when the server moved since this tab loaded its history.
   *
   * Same-id content is *not* compared field by field: the persisted write
   * version is the change token. Reading the latest bundle here is only for
   * diagnostics (counts) and never becomes the CAS token of the write.
   */
  async function reportHistoryConflict(input: {
    path: string;
    sessionId: string;
    localVersionId: string | null;
    serverVersionId: string | null;
    state: string;
    bundle: ProjectHistoryBundle | null;
  }): Promise<void> {
    const kind: AgentHistoryConflict["kind"] = input.state !== "ok"
      ? (input.state === "missing" ? "cleared" : "unreadable")
      : "changed";
    setHistoryConflict({
      kind,
      path: input.path,
      localVersionId: input.localVersionId,
      serverVersionId: input.serverVersionId,
      serverConversations: kind === "changed" || kind === "cleared"
        ? (input.bundle?.conversations.length ?? null) : null,
      serverDrafts: kind === "changed" || kind === "cleared"
        ? (input.bundle?.drafts.length ?? null) : null,
    });
  }

  /**
   * Write the in-memory creative history to the currently bound project path.
   *
   * ``expectedVersionId`` must be the version the local content was based on
   * (or the target identity's version for first save / save-as). Passing the
   * server's newest version just to make the write pass would overwrite another
   * window's changes, so callers never do that.
   */
  async function saveProjectHistory(path: string, options: {
    expectedVersionId?: string | null;
    expectedSavedAt?: string | null;
    sessionId?: string;
  } = {}): Promise<boolean> {
    const scope = project.value;
    if (scope === null) {
      historyError.value = "project scope is not bound";
      return false;
    }
    if (options.sessionId !== undefined && options.sessionId !== scope.sessionId) return false;
    const epoch = scopeEpoch;
    const token = ++historySaveToken;
    const nextScope = { ...scope, path };
    project.value = nextScope;
    const expectedVersionId = options.expectedVersionId !== undefined
      ? options.expectedVersionId
      : (historyStatus.value?.versionId ?? null);
    const bundle = buildHistoryBundle(path);
    historySaving.value = true;
    historyError.value = null;
    historySync.value = { projectSaved: true, historySaved: false, path, message: null };
    try {
      const saved = await client.saveProjectHistory(
        nextScope.sessionId,
        bundle,
        options.expectedSavedAt !== undefined && options.expectedSavedAt !== null
          ? { expectedSavedAt: options.expectedSavedAt }
          : { expectedVersionId },
      );
      if (!isCurrentScope(epoch, nextScope) || token !== historySaveToken) return false;
      historyStatus.value = historyStatusFromSaved(saved);
      historyConflict.value = null;
      historyRelinkPending.value = false;
      historySync.value = { projectSaved: true, historySaved: true, path, message: null };
      return true;
    } catch (error) {
      if (!isCurrentScope(epoch, nextScope) || token !== historySaveToken) return false;
      const failure = errorFrom(error);
      historyError.value = failure.message;
      historySync.value = {
        projectSaved: true,
        historySaved: false,
        path,
        message: failure.message,
      };
      if (failure.code === "HISTORY_CONFLICT") {
        // A write raced with another window between our check and the PUT. Keep
        // the local base version (never the guessed newest one) and refuse.
        historyConflict.value = {
          kind: "changed",
          path,
          localVersionId: expectedVersionId ?? null,
          serverVersionId: null,
          serverConversations: null,
          serverDrafts: null,
          message: conflictMessage("changed"),
        };
      }
      return false;
    } finally {
      if (isCurrentScope(epoch, nextScope) && token === historySaveToken) {
        historySaving.value = false;
      }
    }
  }

  /**
   * A project save completed (first save, ordinary save or save-as).
   *
   * - First save / save-as: the local in-memory history is authoritative for
   *   that (new) identity; write with the target version the server reported.
   * - Ordinary save of an already-loaded history: the local content may only be
   *   written when the server still sits on the version this tab loaded. Any
   *   external write (changed content, same-id edits, cleared history) refuses
   *   the save instead of silently dropping or resurrecting data.
   */
  async function handleProjectSaved(input: AgentProjectSavedInput): Promise<boolean> {
    const previous = project.value;
    const previousPath = previous?.path ?? null;
    const previousSession = previous?.sessionId ?? null;
    if (previous === null || previousSession !== input.sessionId) {
      project.value = {
        sessionId: input.sessionId,
        path: input.path,
        graphRevision: input.graphRevision,
      };
    } else {
      project.value = { ...previous, path: input.path,
                        graphRevision: input.graphRevision };
    }
    const saveAs = previousPath !== null && previousPath !== input.path;
    const firstSave = previousPath === null;
    const info = input.history ?? null;

    let targetVersionId: string | null | undefined;
    if (info !== null) {
      if (info.state === "ok" && typeof info.versionId === "string") {
        targetVersionId = info.versionId;
      } else if (info.state === "missing") {
        targetVersionId = null;
      } else {
        targetVersionId = undefined; // unreadable target: read before deciding
      }
    } else {
      targetVersionId = undefined; // older backend without history metadata
    }
    let serverState = info?.state ?? "ok";
    let serverBundle: ProjectHistoryBundle | null = null;
    if (targetVersionId === undefined) {
      const server = await readServerHistoryVersion(input.sessionId);
      if (project.value?.sessionId !== input.sessionId) return false;
      if (server === null) {
        setHistoryConflict({
          kind: "unreadable", path: input.path,
          localVersionId: historyStatus.value?.versionId ?? null,
          serverVersionId: null, serverConversations: null, serverDrafts: null,
        });
        return false;
      }
      serverState = server.state;
      serverBundle = server.bundle;
      if (targetVersionId === undefined) {
        targetVersionId = server.versionId;
      }
    }

    if (firstSave || saveAs) {
      // New project identity: local content is authoritative. For save-as the
      // backend already copied A's history and reported the target version.
      if (saveAs && serverState === "ok" && serverBundle !== null
          && historyStatus.value?.versionId !== null
          && serverBundle.conversations.length > 0
          && info?.copied !== true) {
        // Save-as over an identity whose history was NOT copied from this
        // project (e.g. overwriting an unrelated existing project) would
        // destroy that history; refuse instead of silently replacing it.
        await reportHistoryConflict({
          path: input.path, sessionId: input.sessionId,
          localVersionId: historyStatus.value?.versionId ?? null,
          serverVersionId: targetVersionId ?? null,
          state: serverState, bundle: serverBundle,
        });
        return false;
      }
      historyConflict.value = null;
      historyRelinkPending.value = false;
      return saveProjectHistory(input.path, { expectedVersionId: targetVersionId });
    }

    // Ordinary save of the same project identity.
    //
    // A trusted Studio save writes the project file first, which changes its
    // SHA while the history binding still points at the previous file. The save
    // endpoint reports that as ``previousFileShaMatched`` + ``needsRelink`` and
    // keeps the history version unchanged; the next history write uses the
    // very same local base version to relink the SHA and save the content.
    // An external replacement reports ``previousFileShaMatched: false`` and is
    // never written through.
    const localVersionId = historyStatus.value?.versionId ?? null;
    const localState = historyStatus.value?.state ?? null;
    if (info !== null) {
      if (info.previousFileShaMatched === false) {
        setHistoryConflict({
          kind: "unreadable",
          path: input.path,
          localVersionId,
          serverVersionId: null,
          serverConversations: null,
          serverDrafts: null,
        });
        return false;
      }
      if (targetVersionId === undefined) {
        await reportHistoryConflict({
          path: input.path, sessionId: input.sessionId,
          localVersionId, serverVersionId: null,
          state: info.state, bundle: null,
        });
        return false;
      }
      if (localState === null) {
        if (targetVersionId !== null) {
          await reportHistoryConflict({
            path: input.path, sessionId: input.sessionId,
            localVersionId: null, serverVersionId: targetVersionId,
            state: info.state, bundle: null,
          });
          return false;
        }
        return saveProjectHistory(input.path, { expectedVersionId: null });
      }
      if (targetVersionId !== localVersionId) {
        await reportHistoryConflict({
          path: input.path, sessionId: input.sessionId,
          localVersionId, serverVersionId: targetVersionId,
          state: info.state, bundle: null,
        });
        return false;
      }
      historyConflict.value = null;
      historyRelinkPending.value = info.needsRelink === true;
      const written = await saveProjectHistory(input.path,
                                               { expectedVersionId: localVersionId });
      if (written) historyRelinkPending.value = false;
      return written;
    }

    // Older backend without the save history metadata: fall back to reading the
    // server version explicitly. A mismatch means the history is not readable
    // (for example the project file was changed outside Studio) and is refused.
    const server = await readServerHistoryVersion(input.sessionId);
    if (project.value?.sessionId !== input.sessionId) return false;
    if (server === null || server.state !== "ok") {
      await reportHistoryConflict({
        path: input.path, sessionId: input.sessionId, localVersionId,
        serverVersionId: server?.versionId ?? null,
        state: server?.state ?? "invalid", bundle: server?.bundle ?? null,
      });
      return false;
    }
    if (localState === null || server.versionId !== localVersionId) {
      await reportHistoryConflict({
        path: input.path, sessionId: input.sessionId, localVersionId,
        serverVersionId: server.versionId, state: server.state,
        bundle: server.bundle,
      });
      return false;
    }
    historyConflict.value = null;
    return saveProjectHistory(input.path, { expectedVersionId: localVersionId });
  }

  /**
   * Retry the history half of a save without bypassing protection.
   *
   * 1. Trusted same-path save whose history write failed (the project SHA and
   *    the history binding are out of sync): the server kept the history version
   *    unchanged, so retrying with the local base version is safe and CAS still
   *    rejects any concurrent change.
   * 2. Otherwise read the current server version: write only when it still
   *    matches the local base; refuse and report the conflict when it does not.
   */
  async function retryProjectHistory(): Promise<boolean> {
    const scope = project.value;
    const path = scope?.path ?? null;
    if (scope === null || path === null) {
      historyError.value = "工程尚未保存，无法重试历史同步";
      return false;
    }
    const epoch = scopeEpoch;
    const localVersionId = historyStatus.value?.versionId ?? null;
    const localState = historyStatus.value?.state ?? null;
    if (!historyRelinkPending.value && historyError.value === null
        && historyConflict.value === null && localState === "ok") {
      // Nothing failed and nothing is pending: retry would only rewrite the
      // same bundle and bump the version for no reason.
      return true;
    }
    if (historyRelinkPending.value) {
      const written = await saveProjectHistory(
        path, { expectedVersionId: localState === null ? null : localVersionId });
      if (written) historyRelinkPending.value = false;
      return written;
    }
    const server = await readServerHistoryVersion(scope.sessionId);
    if (epoch !== scopeEpoch || project.value?.sessionId !== scope.sessionId) return false;
    if (server === null) {
      historyError.value = "读取服务器历史失败，无法安全重试；本地内容仍保留。";
      return false;
    }
    const expected = localState === null ? null : localVersionId;
    if (server.versionId !== expected) {
      await reportHistoryConflict({
        path, sessionId: scope.sessionId, localVersionId,
        serverVersionId: server.versionId, state: server.state,
        bundle: server.bundle,
      });
      return false;
    }
    historyConflict.value = null;
    return saveProjectHistory(path, { expectedVersionId: expected });
  }

  async function clearProjectHistory(): Promise<boolean> {
    const scope = project.value;
    if (scope === null) return false;
    const epoch = scopeEpoch;
    historySaving.value = true;
    historyError.value = null;
    try {
      await client.clearProjectHistory(scope.sessionId);
      if (!isCurrentScope(epoch, scope)) return false;
      historyConversations.value = [];
      historyStatus.value = { state: "missing", message: "history cleared",
                              savedAt: null, versionId: null, revision: 0 };
      historySync.value = { projectSaved: true, historySaved: true,
                            path: scope.path, message: null };
      historyConflict.value = null;
      historyRelinkPending.value = false;
      resetDraftState();
      historyPlans.value = [];
      restoredPlanRecord.value = null;
      editHistory.value = [];
      editHistoryLoading.value = false;
      previewRequestToken += 1;
      runArchive.value = [];
      conversation.value = null;
      run.value = createAgentRunView();
      emitPhase("idle");
      historyError.value = null;
      return true;
    } catch (error) {
      if (!isCurrentScope(epoch, scope)) return false;
      historyError.value = errorFrom(error).message;
      return false;
    } finally {
      if (isCurrentScope(epoch, scope)) historySaving.value = false;
    }
  }

  async function openHistoryConversation(id: string): Promise<void> {
    const scope = project.value;
    if (scope === null) return;
    const epoch = scopeEpoch;
    const saved = historyConversations.value.find((item) => item.id === id);
    if (saved === undefined) return;
    archiveCurrentConversation();
    historyConversations.value = historyConversations.value.filter((item) => item.id !== id);
    resetDraftState();
    const imported = await importConversation(saved, epoch, scope);
    if (imported) restoredPlanRecord.value = planForConversation(id);
  }

  // -- M3-02c: SDK-programming drafts ----------------------------------

  function draftPhaseFor(eventType: string, stage: unknown, phase: unknown):
    typeof draftTaskPhase.value {
    // M3-04: the planning model call and the plan stages report `phase: "plan"`
    // or their own stage; they must never be labelled as generation.
    if (phase === "plan") return "plan";
    if (stage === "plan") return "plan";
    if (stage === "mapping") return "mapping";
    if (stage === "context") return "context";
    if (stage === "model") return "model";
    if (stage === "validation") return "validation";
    if (stage === "repair") return "repair";
    if (stage === "execution") return "execution";
    if (stage === "building") return "building";
    if (eventType === "plan.mapping" || eventType === "plan.partial") return "mapping";
    if (eventType.startsWith("plan.")) return "plan";
    if (eventType === "execution.started" || eventType === "execution.completed"
        || eventType === "execution.failed") return "execution";
    if (eventType === "repair.started" || eventType === "repair.completed") return "repair";
    if (eventType === "draft.created") return "building";
    if (eventType === "draft.completed") return "completed";
    if (eventType === "draft.cancelled") return "cancelled";
    if (eventType === "draft.failed") return "failed";
    return "starting";
  }

  const draftStages = computed<readonly DraftStage[]>(() => deriveDraftStages(
    draftEvents.value.map((event): DraftTimelineEvent => ({
      type: event.type,
      at: event.at,
      payload: event.payload,
    })),
  ));

  const draftReportedElapsedMs = computed<number | null>(() => draftTaskElapsedMs(
    draftEvents.value.map((event): DraftTimelineEvent => ({
      type: event.type,
      at: event.at,
      payload: event.payload,
    })),
  ));

  /** A restored plan body may be older/invalid: the card is simply absent then. */
  const restoredSoundPlan = computed<SoundPlan | null>(() => {
    const record = restoredPlanRecord.value;
    if (record === null) return null;
    const parsed = parseSoundPlan(record.plan);
    return parsed.ok ? parsed.value : null;
  });

  /** Live plan first; the read-only history plan only fills the gap. */
  const soundPlan = computed<SoundPlan | null>(() =>
    livePlan.value ?? restoredSoundPlan.value);

  const soundPlanMapping = computed<SoundPlanMappingView | null>(() => {
    if (livePlan.value !== null) {
      return livePlanMapping.value ?? livePlan.value.mapping;
    }
    const record = restoredPlanRecord.value;
    if (record === null) return null;
    return record.mapping ?? restoredSoundPlan.value?.mapping ?? null;
  });

  const soundPlanRestored = computed(() =>
    livePlan.value === null && soundPlan.value !== null);

  /** Newest saved plan attached to one conversation, if the history has one. */
  function planForConversation(conversationId: string | null): ProjectHistoryPlanRecord | null {
    if (conversationId === null) return null;
    let newest: ProjectHistoryPlanRecord | null = null;
    for (const record of historyPlans.value) {
      if (record.conversationId !== conversationId) continue;
      if (newest === null || record.updatedAt > newest.updatedAt) newest = record;
    }
    return newest;
  }

  /**
   * Keep the plan record that rides along in the project history bundle so a
   * later save neither erases it nor loses its real lifecycle status.
   */
  function upsertHistoryPlan(input: {
    plan: SoundPlan;
    mapping?: SoundPlanMappingView | null;
    draftId?: string | null;
    status?: ProjectHistoryPlanStatus;
    appliedRevision?: number | null;
    appliedAt?: string | null;
  }): void {
    const existing = historyPlans.value.find(
      (record) => record.planId === input.plan.planId) ?? null;
    const mapping = input.mapping ?? existing?.mapping ?? null;
    const record: ProjectHistoryPlanRecord = {
      planId: input.plan.planId,
      plan: input.plan,
      // A mapping event can arrive before the full `draft.created` mapping; it
      // is still the host's real mapping, just without `shared`/`unmapped`.
      mapping: mapping as unknown as ProjectHistoryPlanRecord["mapping"],
      draftId: input.draftId !== undefined
        ? input.draftId
        : (existing?.draftId ?? input.plan.draftId ?? null),
      status: input.status ?? existing?.status ?? "validated",
      createdAt: existing?.createdAt ?? input.plan.createdAt,
      updatedAt: new Date().toISOString(),
      appliedRevision: input.appliedRevision !== undefined
        ? input.appliedRevision
        : (existing?.appliedRevision ?? null),
      appliedAt: input.appliedAt !== undefined
        ? input.appliedAt
        : (existing?.appliedAt ?? null),
      conversationId: existing?.conversationId
        ?? input.plan.conversationId
        ?? conversation.value?.id
        ?? null,
    };
    historyPlans.value = [
      record,
      ...historyPlans.value.filter((item) => item.planId !== record.planId),
    ].slice(0, 24);
  }

  function revokePreviewUrl(url: string | null): void {
    if (url === null) return;
    try { URL.revokeObjectURL(url); } catch { /* session only */ }
  }

  function upsertHistoryEdit(record: ProjectHistoryEditRecord): void {
    editHistory.value = [
      record,
      ...editHistory.value.filter((item) => item.editId !== record.editId),
    ].sort((a, b) => (a.createdAt < b.createdAt ? -1 : a.createdAt > b.createdAt ? 1 : 0))
      .slice(-50);
  }

  /**
   * Build the *display* record for the current edit draft from its real host
   * payload. Creating/applying/discarding a local edit never touches the
   * original SoundPlan record (I-024).
   */
  function editRecordFromDraft(draft: AgentSoundDraft,
                               status: ProjectHistoryEditRecord["status"] | null = null,
                               applied = false): ProjectHistoryEditRecord | null {
    if (draft.mode !== "edit") return null;
    const editId = soundEditIdFromDraftPayload({ draft }) ?? draft.editId ?? null;
    if (editId === null) return null;
    const existing = editHistory.value.find((item) => item.editId === editId) ?? null;
    const plan = draft.editPlan ?? existing?.editPlan ?? null;
    const scope = draft.editScope ?? null;
    const now = new Date().toISOString();
    return {
      editId,
      conversationId: draft.conversationId ?? existing?.conversationId ?? null,
      draftId: draft.draftId,
      status: status ?? existing?.status ?? "validated",
      createdAt: existing?.createdAt ?? draft.createdAt,
      updatedAt: now,
      baseGraphRevision: draft.baseGraphRevision ?? existing?.baseGraphRevision ?? null,
      appliedRevision: status === "applied"
        ? (project.value?.graphRevision ?? null)
        : (existing?.appliedRevision ?? null),
      appliedAt: status === "applied" ? now : (existing?.appliedAt ?? null),
      instruction: draft.instruction ?? existing?.instruction ?? null,
      summary: draft.summary ?? existing?.summary ?? null,
      editType: (plan?.intent?.editType ?? existing?.editType ?? null) as never,
      planId: draft.planId ?? existing?.planId ?? null,
      editPlan: plan as never,
      scopeCheck: (scope ?? existing?.scopeCheck ?? null) as never,
      model: (plan?.model as never) ?? (existing?.model ?? null),
      provider: draft.provider ?? existing?.provider ?? null,
      usage: (existing?.usage ?? null) as never,
      latencyMs: draft.latencyMs ?? existing?.latencyMs ?? null,
    };
  }

  /** Server history is authoritative; fall back to the bundle's `edits[]`. */
  async function refreshEditHistory(scope: { sessionId: string }): Promise<void> {
    editHistoryLoading.value = true;
    try {
      editHistory.value = await client.listAgentEdits(scope.sessionId);
    } catch {
      // Keep whatever the history bundle delivered; the Studio stays usable.
    } finally {
      editHistoryLoading.value = false;
    }
  }

  async function answerClarification(candidateLabel: string): Promise<boolean> {
    const clarification = editClarification.value;
    const text = candidateLabel.trim();
    if (clarification === null || text === "") return false;
    editClarification.value = null;
    return send({ text });
  }

  function clearDraftPreview(): void {
    // Stop and release every rendered candidate; a later apply/discard must
    // never leave a playable object URL behind.
    revokePreviewUrl(draftPreviewUrl.value);
    revokePreviewUrl(basePreviewUrl.value);
    revokePreviewUrl(candidatePreviewUrl.value);
    draftPreviewUrl.value = null;
    basePreviewUrl.value = null;
    candidatePreviewUrl.value = null;
    previewSide.value = null;
    previewRenderingSide.value = null;
    draftPreviewError.value = null;
    draftPreviewLoading.value = false;
    previewRequestToken += 1;
  }

  /**
   * Real native-engine render of one side of an unapplied draft.
   *
   * The edit card offers an A/B audition: `base` is the current project, the
   * `candidate` is the modified graph. Only one render runs at a time; a late
   * response for an older side/epoch is revoked and never replaces the audio
   * the user is currently auditioning.
   */
  async function previewSoundDraft(side: "base" | "candidate" | null = null): Promise<boolean> {
    const draft = soundDraft.value;
    const scope = project.value;
    if (draft === null || scope === null) return false;
    if (draft.status !== "created") return false;
    const wanted: "base" | "candidate" = side ?? "candidate";
    const epoch = scopeEpoch;
    previewRequestToken += 1;
    const token = previewRequestToken;
    previewRenderingSide.value = wanted;
    draftPreviewLoading.value = true;
    draftPreviewError.value = null;
    try {
      const plan = draft.plan;
      const requested = plan?.intent.designType === "procedural"
        ? plan.procedural?.previewSeconds ?? plan.intent.durationSeconds
        : plan?.intent.durationSeconds;
      const durationSeconds = requested && Number.isFinite(requested) && requested > 0
        ? Math.min(requested, 60) : 3;
      const effective = draft.mode === "edit"
        ? { durationSeconds, side: wanted }
        : { durationSeconds };
      const rendered = await client.previewSoundDraft(scope.sessionId, draft.draftId,
                                                      effective);
      const url = URL.createObjectURL(rendered.wav);
      if (epoch !== scopeEpoch || token !== previewRequestToken
          || soundDraft.value?.draftId !== draft.draftId) {
        // The user switched side/draft/scope meanwhile: drop this response.
        revokePreviewUrl(url);
        return false;
      }
      const target = wanted === "base" ? basePreviewUrl : candidatePreviewUrl;
      revokePreviewUrl(target.value);
      target.value = url;
      draftPreviewUrl.value = url; // single <audio> source = active side
      previewSide.value = wanted;
      return true;
    } catch (error) {
      if (epoch !== scopeEpoch || token !== previewRequestToken) return false;
      draftPreviewError.value = errorFrom(error).message;
      return false;
    } finally {
      if (epoch === scopeEpoch && token === previewRequestToken) {
        draftPreviewLoading.value = false;
        previewRenderingSide.value = null;
      }
    }
  }

  function selectPreviewSide(side: "base" | "candidate"): void {
    if (side === "base" && basePreviewUrl.value === null) {
      void previewSoundDraft("base");
      return;
    }
    if (side === "candidate" && candidatePreviewUrl.value === null) {
      void previewSoundDraft("candidate");
      return;
    }
    const url = side === "base" ? basePreviewUrl.value : candidatePreviewUrl.value;
    if (url === null) return;
    draftPreviewUrl.value = url;
    previewSide.value = side;
  }

  function applyDraftTaskEvent(event: {
    type: string; timestamp: string; payload: Readonly<Record<string, unknown>>;
  }, epoch: number, scope: { sessionId: string; path: string | null }): void {
    if (!isCurrentScope(epoch, scope)) return;
    draftEvents.value = [...draftEvents.value.slice(-39),
      { type: event.type, at: event.timestamp, payload: event.payload }];
    const stage = event.payload["stage"];
    draftTaskPhase.value = draftPhaseFor(event.type, stage, event.payload["phase"]);
    if (typeof event.payload["label"] === "string") {
      draftTaskLabel.value = event.payload["label"];
    }
    if (event.type === "plan.created") {
      const plan = soundPlanFromDraftPayload(event.payload);
      if (plan !== null) {
        livePlan.value = plan;
        livePlanMapping.value = null;
        upsertHistoryPlan({ plan });
      }
    }
    if (event.type === "plan.mapping") {
      const mappingView = soundPlanMappingView(event.payload);
      if (mappingView !== null) {
        livePlanMapping.value = mappingView;
        const plan = livePlan.value;
        if (plan !== null) upsertHistoryPlan({ plan, mapping: mappingView });
      }
    }
    // -- M3-05a: local edit events -----------------------------------
    if (event.type === "edit.started") {
      liveEditPlan.value = null;
      liveEditScope.value = null;
      liveEditDiff.value = null;
      liveEditNotes.value = [];
      liveEditDisplay.value = null;
      editClarification.value = null;
    }
    if (event.type === "edit.plan.created") {
      const plan = soundEditPlanFromDraftPayload(event.payload);
      if (plan !== null) liveEditPlan.value = plan;
      const notes = event.payload["notes"];
      liveEditNotes.value = Array.isArray(notes)
        ? (notes as readonly SoundEditNote[]) : [];
    }
    if (event.type === "edit.clarification") {
      const question = event.payload["question"];
      const candidates = event.payload["candidates"];
      if (typeof question === "string" && question !== "") {
        editClarification.value = {
          needed: true,
          question,
          candidates: Array.isArray(candidates)
            ? (candidates as SoundEditClarification["candidates"]) : [],
        };
      }
    }
    if (event.type === "edit.diff.computed") {
      const diff = soundEditDiffFromDraftPayload(event.payload);
      if (diff !== null) liveEditDiff.value = diff;
    }
    if (event.type === "edit.constraints.checked") {
      const passed = event.payload["passed"] === true;
      const scope = soundEditScopeFromDraftPayload(event.payload);
      if (scope !== null) liveEditScope.value = scope;
      else {
        liveEditScope.value = {
          passed,
          violations: (event.payload["violations"] ?? []) as never,
          diff: null as never,
          preserve: (event.payload["preserve"] ?? []) as never,
          sharedImpact: (event.payload["sharedImpact"] ?? []) as never,
          summary: (event.payload["summary"] ?? {}) as never,
        };
      }
    }
    if (event.type === "draft.created") {
      const draft = event.payload["draft"] as AgentSoundDraft | undefined;
      if (draft !== undefined) {
        soundDraft.value = draft;
        draftArchive.value = [draft,
          ...draftArchive.value.filter((item) => item.draftId !== draft.draftId)];
        // A successful (possibly auto-repaired) draft supersedes earlier
        // validation diagnostics from this same task.
        draftError.value = null;
        emitPhase("draft-ready");
        if (draft.mode === "edit") {
          // The edit draft's own display facts come straight from the host.
          liveEditPlan.value = draft.editPlan ?? liveEditPlan.value;
          liveEditScope.value = draft.editScope ?? liveEditScope.value;
          liveEditDiff.value = draft.editDiff ?? liveEditDiff.value;
          liveEditNotes.value = draft.editNotes ?? liveEditNotes.value;
          liveEditDisplay.value = draft.editDisplay ?? liveEditDisplay.value;
          const record = editRecordFromDraft(draft);
          if (record !== null) upsertHistoryEdit(record);
          // I-024: the original SoundPlan record is never rewritten here; the
          // plan card still shows it read-only, but the edit is a separate
          // record with its own lifecycle.
          const originalPlan = soundPlanFromDraftPayload(event.payload);
          if (originalPlan !== null && livePlan.value === null) {
            livePlan.value = originalPlan;
          }
          if (event.payload["mapping"] !== undefined
              && livePlanMapping.value === null) {
            livePlanMapping.value = soundPlanMappingView(event.payload["mapping"]);
          }
        }
      }
      // The draft payload carries the authoritative plan+mapping pair for the
      // candidate it was built from; fall back to what `plan.created` delivered.
      const planFromDraft = soundPlanFromDraftPayload(event.payload) ?? livePlan.value;
      const mappingFromDraft = soundPlanMappingView(event.payload["mapping"]);
      const editDraft = (event.payload["draft"] as AgentSoundDraft | undefined)?.mode === "edit";
      if (editDraft) {
        // A local edit proposes nothing new for the original plan: keep its
        // applied record (and mapping) exactly as it is.
        if (mappingFromDraft !== null && livePlanMapping.value === null) {
          livePlanMapping.value = mappingFromDraft;
        }
      } else if (planFromDraft !== null) {
        const planChanged = livePlan.value?.planId !== planFromDraft.planId;
        livePlan.value = planFromDraft;
        if (planChanged) livePlanMapping.value = null;
        if (mappingFromDraft !== null) {
          livePlanMapping.value = mappingFromDraft;
        } else if (livePlanMapping.value === null) {
          livePlanMapping.value = planFromDraft.mapping;
        }
        upsertHistoryPlan({
          plan: planFromDraft,
          mapping: livePlanMapping.value,
          ...(draft === undefined ? {} : { draftId: draft.draftId }),
        });
      } else if (mappingFromDraft !== null) {
        livePlanMapping.value = mappingFromDraft;
      }
      const conversationPayload = event.payload["conversation"] as AgentConversation | undefined;
      if (conversationPayload) conversation.value = conversationPayload;
    }
    if (event.type === "draft.failed") {
      const error = (event.payload["error"] ?? {}) as Readonly<Record<string, unknown>>;
      const diagnostics = (event.payload["diagnostics"] ?? []) as readonly Readonly<Record<string, unknown>>[];
      const operations = (event.payload["operations"] ?? []) as readonly Readonly<Record<string, unknown>>[];
      // M3-05b: a draft-task failure is shown once, by the draft error card.
      // Setting agentError here duplicated the same message in the global
      // banner; global errors remain for routing/chat failures outside a task.
      draftError.value = {
        message: typeof error["message"] === "string" ? error["message"] : "草稿没有通过校验。",
        code: typeof error["code"] === "string" ? error["code"] : null,
        stage: typeof (event.payload["stage"]) === "string"
          ? String(event.payload["stage"]) : null,
        detail: typeof error["detail"] === "string" ? error["detail"] : null,
        retryable: error["retryable"] !== false,
        diagnostics,
        operations,
        instruction: lastSend.value?.text ?? "",
      };
      drafting.value = false;
      stopDraftTimer();
    }
    if (event.type === "validation.failed") {
      // A repairable validation failure keeps running; the final terminal event
      // decides what the user sees. Keep the task alive and its stages visible.
      drafting.value = true;
    }
    if (event.type === "draft.completed" || event.type === "draft.cancelled") {
      drafting.value = false;
      stopDraftTimer();
      const reported = draftTaskElapsedMs(draftEvents.value.map(
        (entry): DraftTimelineEvent => ({
          type: entry.type, at: entry.at, payload: entry.payload,
        })));
      if (reported !== null) draftElapsed.value = Math.round(reported / 1000);
    }
  }

  async function startDraft(instruction: string, repair: {
    diagnostics: readonly Readonly<Record<string, unknown>>[];
    operations: readonly Readonly<Record<string, unknown>>[];
    instruction: string;
  } | null, mode: "create" | "edit" | null = null): Promise<boolean> {
    const text = instruction.trim();
    if (text === "" || drafting.value || working.value) return false;
    const scope = project.value;
    if (scope === null) {
      agentError.value = { code: "NO_PROJECT", message: "请先打开或新建一个工程。" };
      return false;
    }
    if (!configured.value) {
      agentError.value = {
        code: "PROVIDER_NOT_CONFIGURED",
        message: "尚未配置模型。请在「模型设置」中新建配置并测试连接。",
      };
      return false;
    }
    const epoch = scopeEpoch;
    drafting.value = true;
    agentError.value = null;
    draftError.value = null;
    soundDraft.value = null;
    livePlan.value = null;
    livePlanMapping.value = null;
    liveEditPlan.value = null;
    liveEditScope.value = null;
    liveEditDiff.value = null;
    liveEditNotes.value = [];
    liveEditDisplay.value = null;
    editClarification.value = null;
    clearDraftPreview();
    restoredPlanRecord.value = null;
    draftEvents.value = [];
    draftTaskPhase.value = "starting";
    draftIntent.value = text;
    draftTaskLabel.value = "准备工程上下文";
    draftTaskStartedAt.value = Date.now();
    draftElapsed.value = 0;
    stopDraftTimer();
    draftTimer = setInterval(() => {
      if (epoch !== scopeEpoch) return;
      draftElapsed.value = Math.max(0, Math.round((Date.now() - (draftTaskStartedAt.value ?? Date.now())) / 1000));
    }, 200);
    try {
      let conversationId = conversation.value?.id;
      if (conversationId === undefined) {
        const created = await client.createAgentConversation(text.slice(0, 60));
        if (epoch !== scopeEpoch) return false;
        conversation.value = created;
        conversationId = created.id;
      }
      const started = await client.startSoundDraftTask(scope.sessionId, {
        instruction: text,
        conversationId,
        expectedGraphRevision: scope.graphRevision,
        // Explicit routing decision: the server never has to guess create/edit
        // from keywords or a stale pending-route memory.
        ...(mode === null ? {} : { mode }),
        ...(repair !== null
          ? { repairDiagnostics: repair.diagnostics, repairOperations: repair.operations }
          : {}),
      });
      if (epoch !== scopeEpoch) {
        void client.cancelSoundDraftTask(started.sessionId, started.taskId).catch(() => undefined);
        return false;
      }
      draftTaskId.value = started.taskId;
      draftTaskPhase.value = "context";
      draftTaskLabel.value = "读取真实模块目录与工程";
      lastSend.value = { text };
      const controller = new AbortController();
      draftStreamController = controller;
      await client.streamSoundDraftTask(started.taskId, scope.sessionId, {
        signal: controller.signal,
        onEvent: (event) => applyDraftTaskEvent(event, epoch, scope),
      });
      if (epoch !== scopeEpoch) return false;
      const phaseAfterStream: string = draftTaskPhase.value;
      if (phaseAfterStream !== "failed" && phaseAfterStream !== "cancelled") {
        draftTaskPhase.value = "completed";
        drafting.value = false;
        stopDraftTimer();
      }
      return draftTaskPhase.value === "completed" || soundDraft.value !== null;
    } catch (error) {
      if (epoch !== scopeEpoch) return false;
      if (error instanceof DOMException && error.name === "AbortError") return false;
      const failure = errorFrom(error);
      // Same single-entry rule for a task that failed before its stream opened.
      draftError.value = {
        message: failure.message,
        code: failure.code,
        stage: "start",
        detail: null,
        retryable: true,
        diagnostics: [],
        operations: [],
        instruction: text,
      };
      draftTaskPhase.value = "failed";
      drafting.value = false;
      stopDraftTimer();
      return false;
    } finally {
      if (epoch === scopeEpoch) {
        draftStreamController = null;
        const phaseAtFinally: string = draftTaskPhase.value;
        if (phaseAtFinally === "failed" || phaseAtFinally === "cancelled") {
          drafting.value = false;
          stopDraftTimer();
        }
      }
    }
  }

  async function generateSoundDraft(instruction: string): Promise<boolean> {
    return startDraft(instruction, null);
  }

  async function regenerateDraft(): Promise<boolean> {
    const failure = draftError.value;
    if (failure === null) return false;
    return startDraft(failure.instruction, failure);
  }

  async function cancelDraftTask(): Promise<boolean> {
    const taskId = draftTaskId.value;
    const scope = project.value;
    if (taskId === null || scope === null) return false;
    try {
      await client.cancelSoundDraftTask(scope.sessionId, taskId);
    } catch {
      // The stream's cancelled event is authoritative; ignore the HTTP result.
    }
    draftTaskPhase.value = "cancelled";
    draftTaskLabel.value = "已取消";
    drafting.value = false;
    stopDraftTimer();
    draftStreamController?.abort();
    draftStreamController = null;
    return true;
  }

  async function applySoundDraft(): Promise<boolean> {
    const draft = soundDraft.value;
    const scope = project.value;
    if (draft === null || scope === null) return false;
    const epoch = scopeEpoch;
    drafting.value = true;
    try {
      const applied = await client.applySoundDraft(scope.sessionId, draft.draftId, {
        expectedGraphRevision: draft.baseGraphRevision ?? scope.graphRevision,
      });
      if (epoch !== scopeEpoch) return false;
      clearDraftPreview();
      if (draft.mode === "edit") {
        // I-024 (UI): the original SoundPlan record keeps its own lifecycle;
        // only the edit record advances, with the real applied revision.
        const record = editRecordFromDraft(draft, "applied", true);
        if (record !== null) upsertHistoryEdit(record);
        soundDraft.value = { ...draft, status: "applied" };
      } else {
        soundDraft.value = { ...draft, status: "applied" };
        if (livePlan.value !== null) {
          upsertHistoryPlan({
            plan: livePlan.value,
            mapping: livePlanMapping.value,
            status: "applied",
            appliedRevision: applied.revision.graphRevision,
            appliedAt: new Date().toISOString(),
          });
        }
      }
      draftArchive.value = draftArchive.value.map((item) =>
        item.draftId === draft.draftId ? { ...item, status: "applied" } : item);
      options.onDraftApplied?.(applied);
      await refreshConversationQuietly();
      return true;
    } catch (error) {
      if (epoch !== scopeEpoch) return false;
      const failure = errorFrom(error);
      agentError.value = failure;
      if (failure.code === "REVISION_CONFLICT") {
        draftArchive.value = draftArchive.value.map((item) =>
          item.draftId === draft.draftId ? { ...item, status: "expired" } : item);
        soundDraft.value = { ...draft, status: "expired" };
        if (draft.mode === "edit") {
          const expired = editRecordFromDraft(draft, "expired");
          if (expired !== null) upsertHistoryEdit(expired);
        } else if (livePlan.value !== null) {
          upsertHistoryPlan({ plan: livePlan.value, status: "expired" });
        }
      }
      return false;
    } finally {
      if (epoch === scopeEpoch) drafting.value = false;
    }
  }

  async function discardSoundDraft(): Promise<boolean> {
    const draft = soundDraft.value;
    const scope = project.value;
    if (draft === null || scope === null) return false;
    const epoch = scopeEpoch;
    try {
      await client.discardSoundDraft(scope.sessionId, draft.draftId);
      if (epoch !== scopeEpoch) return false;
      clearDraftPreview();
      soundDraft.value = null;
      draftArchive.value = draftArchive.value.map((item) =>
        item.draftId === draft.draftId ? { ...item, status: "discarded" } : item);
      if (draft.mode === "edit") {
        const discarded = editRecordFromDraft(draft, "discarded");
        if (discarded !== null) upsertHistoryEdit(discarded);
        liveEditPlan.value = null;
        liveEditScope.value = null;
        liveEditDiff.value = null;
        liveEditNotes.value = [];
        liveEditDisplay.value = null;
        editClarification.value = null;
      } else if (livePlan.value !== null) {
        upsertHistoryPlan({ plan: livePlan.value, mapping: livePlanMapping.value, status: "discarded" });
      }
      draftEvents.value = [];
      return true;
    } catch (error) {
      if (epoch !== scopeEpoch) return false;
      agentError.value = errorFrom(error);
      return false;
    }
  }

  async function sendChat(input: AgentSendInput, context?: string): Promise<boolean> {
    const text = input.text.trim();
    if (text === "" || working.value) return false;
    if (!configured.value) {
      agentError.value = {
        code: "PROVIDER_NOT_CONFIGURED",
        message: "尚未配置模型。请在「模型设置」中新建配置并测试连接。",
      };
      return false;
    }
    generation += 1;
    const myGeneration = generation;
    abortStream();
    cancelIdleTimer();
    agentError.value = null;
    testResult.value = null;
    lastSend.value = { text, attachments: [...(input.attachments ?? [])] };
    run.value = {
      ...createAgentRunView(),
      phase: "starting",
      startedAt: Date.now(),
    };
    startClock();
    emitPhase("activating");
    try {
      if (conversation.value === null) {
        const created = await client.createAgentConversation();
        if (myGeneration !== generation) return false;
        conversation.value = created;
      }
      const current = conversation.value;
      if (current === null) throw new Error("conversation unavailable");
      const started = await client.sendAgentMessage(current.id, {
        text,
        attachments: (input.attachments ?? []).map((item) => ({ kind: item.kind, name: item.name })),
        ...(input.thinking === undefined ? {} : { thinking: input.thinking }),
        ...(context === undefined || context === "" ? {} : { context }),
      });
      if (myGeneration !== generation) {
        // A stop or a newer send won the race; cancel the run we just created so
        // it cannot keep spending tokens in the background.
        void client.cancelAgentRun(started.runId).catch(() => undefined);
        return false;
      }
      run.value = {
        ...run.value,
        runId: started.runId,
        model: started.model,
        provider: started.providerId,
      };
      // The live turn owns this prompt until finalizeRun refreshes history.
      streamController = new AbortController();
      const controller = streamController;
      await client.streamAgentRun(started.runId, {
        signal: controller.signal,
        onEvent: (event) => {
          if (myGeneration !== generation) return;
          const before = run.value;
          const next = reduceAgentEvent(before, event);
          if (next === before) return;
          run.value = next;
          if (next.phase === "requesting" || next.phase === "streaming") emitPhase("working");
        },
      });
      if (myGeneration !== generation) return false;
      streamController = null;
      if (!isTerminal(run.value.phase)) {
        // The SSE connection ended without a terminal event (network drop,
        // proxy timeout). Never leave the running aura stuck: report failure.
        const failure: AgentMessageError = {
          code: "STREAM_INTERRUPTED",
          message: "流式响应在完成前中断。",
        };
        run.value = { ...run.value, phase: "failed", error: failure, finishedAt: Date.now() };
        agentError.value = failure;
      }
      await finalizeRun(myGeneration);
      return true;
    } catch (error) {
      if (myGeneration !== generation) return false;
      if (error instanceof DOMException && error.name === "AbortError") return false;
      const failure = errorFrom(error);
      run.value = { ...run.value, phase: "failed", error: failure, finishedAt: Date.now() };
      agentError.value = failure;
      stopClock();
      emitPhase("idle");
      await refreshConversationQuietly();
      return false;
    }
  }

  /**
   * Unified Agent entry. One model call (the router) understands the intent;
   * ordinary chat streams as before, "project" answers carry a read-only
   * project snapshot, and "draft" starts the SDK programming task. The host
   * never decides from keywords and a broken router reply only falls back to chat.
   */
  async function send(input: AgentSendInput): Promise<boolean> {
    const text = input.text.trim();
    if (text === "" || working.value || drafting.value || routing.value) return false;
    const scope = project.value;
    if (scope === null) {
      agentError.value = { code: "NO_PROJECT", message: "请先打开或新建一个工程。" };
      return false;
    }
    if (!configured.value) {
      agentError.value = {
        code: "PROVIDER_NOT_CONFIGURED",
        message: "尚未配置模型。请在「模型设置」中新建配置并测试连接。",
      };
      return false;
    }
    // Chat attachments keep their existing chat path; the sound draft tool has
    // no attachment capability yet.
    if ((input.attachments?.length ?? 0) > 0) {
      return sendChat(input);
    }
    const epoch = scopeEpoch;
    routing.value = true;
    agentError.value = null;
    try {
      let conversationId = conversation.value?.id;
      if (conversationId === undefined) {
        const created = await client.createAgentConversation(text.slice(0, 60));
        if (epoch !== scopeEpoch) return false;
        conversation.value = created;
        conversationId = created.id;
      }
      const route = await client.routeAgentMessage(scope.sessionId, {
        text,
        conversationId,
      });
      if (epoch !== scopeEpoch) return false;
      lastRouteAction.value = route.action;
      routing.value = false;
      if (route.action === "draft") {
        return await startDraft(text, null, route.mode ?? null);
      }
      return await sendChat({ ...input, text }, route.context);
    } catch (error) {
      if (epoch !== scopeEpoch) return false;
      // A router failure must not block ordinary conversation: fall back to the
      // chat path, which surfaces its own honest provider error if needed.
      routing.value = false;
      return await sendChat(input);
    } finally {
      if (epoch === scopeEpoch) routing.value = false;
    }
  }

  async function finalizeRun(myGeneration: number): Promise<void> {
    const current = run.value;
    stopClock();
    if (myGeneration !== generation) return;
    if (current.phase === "failed") {
      agentError.value = current.error;
      emitPhase("idle");
    } else if (current.phase === "cancelled") {
      emitPhase("cancelled");
      idleTimer = setTimeout(() => {
        if (myGeneration === generation) emitPhase("idle");
      }, 260);
    } else {
      emitPhase("idle");
    }
    await refreshConversationQuietly();
    if (myGeneration !== generation) return;
    // The visible run is done; keep the final view for the usage chip but mark
    // it so components stop showing the progress card.
    run.value = {
      ...run.value,
      phase: current.phase === "completed" ? "completed" : current.phase,
    };
    // Persist only genuinely observed run metadata (never a rebuilt time).
    if (current.runId !== null && current.startedAt > 0
        && !runArchive.value.some((item) => item.runId === current.runId)) {
      const status = current.phase === "completed" ? "completed"
        : current.phase === "cancelled" ? "cancelled" : "failed";
      const started = new Date(current.startedAt).toISOString();
      const finished = new Date(current.finishedAt ?? Date.now()).toISOString();
      runArchive.value = [{
        runId: current.runId,
        conversationId: conversation.value?.id ?? "",
        status,
        providerId: current.provider ?? "",
        model: current.model ?? "",
        startedAt: started,
        finishedAt: finished,
        latencyMs: current.latencyMs,
        firstTokenMs: current.firstTokenMs,
        usage: usageToHistory(current.usage),
        errorCode: current.error?.code ?? null,
      }, ...runArchive.value].slice(0, 200);
    }
  }

  async function cancel(): Promise<void> {
    if (!working.value) return;
    const current = run.value;
    const cancelling = generation;
    try {
      if (current.runId !== null) await client.cancelAgentRun(current.runId);
    } catch {
      // The SSE stream still ends with agent.cancelled; ignore the HTTP result.
    }
    if (cancelling !== generation || !working.value) return;
    generation += 1;
    abortStream();
    stopClock();
    run.value = { ...current, phase: "cancelled", finishedAt: Date.now() };
    emitPhase("cancelled");
    idleTimer = setTimeout(() => emitPhase("idle"), 260);
    await refreshConversationQuietly();
  }

  async function retry(): Promise<boolean> {
    const previous = lastSend.value;
    if (previous === null) return false;
    return send(previous);
  }

  async function saveProfile(input: AgentProfileInput, profileId?: string): Promise<boolean> {
    busy.value = true;
    try {
      settings.value = await client.saveAgentProfile(input, profileId);
      agentError.value = null;
      await refreshCapabilities();
      return true;
    } catch (error) {
      agentError.value = errorFrom(error);
      return false;
    } finally {
      busy.value = false;
    }
  }

  async function deleteProfile(profileId: string): Promise<boolean> {
    busy.value = true;
    try {
      settings.value = await client.deleteAgentProfile(profileId);
      await refreshCapabilities();
      return true;
    } catch (error) {
      agentError.value = errorFrom(error);
      return false;
    } finally {
      busy.value = false;
    }
  }

  async function activateProfile(profileId: string): Promise<boolean> {
    busy.value = true;
    try {
      settings.value = await client.activateAgentProfile(profileId);
      await refreshCapabilities();
      return true;
    } catch (error) {
      agentError.value = errorFrom(error);
      return false;
    } finally {
      busy.value = false;
    }
  }

  async function testConnection(input: AgentConnectionTestInput): Promise<AgentConnectionTestResult | null> {
    testing.value = true;
    testResult.value = null;
    try {
      testResult.value = await client.testAgentConnection(input);
      return testResult.value;
    } catch (error) {
      const failure = errorFrom(error);
      agentError.value = failure;
      testResult.value = {
        ok: false,
        message: failure.message,
        model: null,
        latencyMs: null,
        detail: failure.detail ?? null,
        profileId: input.profileId ?? null,
        capabilities: {
          streaming: false, tools: false, json_mode: false, usage_reporting: false,
          model_listing: false, max_context_tokens: null, supported_parameters: [],
        },
      };
      return testResult.value;
    } finally {
      testing.value = false;
    }
  }

  async function loadModels(profileId?: string): Promise<void> {
    modelsLoading.value = true;
    try {
      const result = await client.agentModels(profileId);
      models.value = result.models;
      modelsSupported.value = result.supported;
      modelsMessage.value = result.message;
    } catch (error) {
      const parsed = errorFrom(error);
      models.value = [];
      modelsSupported.value = false;
      modelsMessage.value = parsed.message;
      agentError.value = parsed;
    } finally {
      modelsLoading.value = false;
    }
  }

  async function loadModelsForDraft(input: AgentConnectionTestInput): Promise<void> {
    modelsLoading.value = true;
    try {
      const result = await client.listAgentModelsForDraft(input);
      models.value = result.models;
      modelsSupported.value = result.supported;
      modelsMessage.value = result.message;
      // Not an error: compatible services often have no GET /models. The panel
      // shows the hint and the user types the model id manually.
      if (!result.supported) agentError.value = null;
    } catch (error) {
      const parsed = errorFrom(error);
      models.value = [];
      modelsSupported.value = false;
      modelsMessage.value = parsed.message;
      agentError.value = parsed;
    } finally {
      modelsLoading.value = false;
    }
  }

  function clearError(): void {
    agentError.value = null;
  }

  function clearTestResult(): void {
    testResult.value = null;
  }

  onBeforeUnmount(() => {
    generation += 1;
    abortStream();
    stopClock();
    cancelIdleTimer();
  });

  return {
    // state
    providers,
    providersError,
    capabilityNote,
    settings,
    conversation,
    turns,
    run,
    phase,
    working,
    configured,
    activeProfile,
    capabilities,
    agentError,
    loading,
    busy,
    testing,
    testResult,
    models,
    modelsSupported,
    modelsMessage,
    modelsLoading,
    elapsed,
    mode,
    project,
    historyConversations,
    historyStatus,
    historyLoading,
    historySaving,
    historyError,
    historyConflict,
    historySync,
    soundDraft,
    soundPlan,
    soundPlanMapping,
    soundPlanRestored,
    draftArchive,
    runArchive,
    draftEvents,
    drafting,
    draftTaskId,
    draftTaskPhase,
    draftIntent,
    draftTaskLabel,
    draftTaskStartedAt,
    draftElapsed,
    draftStages,
    draftReportedElapsedMs,
    draftPreviewUrl,
    draftPreviewLoading,
    draftPreviewError,
    draftError,
    liveEditPlan,
    liveEditScope,
    liveEditDiff,
    liveEditNotes,
    liveEditDisplay,
    editClarification,
    editHistory,
    editHistoryLoading,
    basePreviewUrl,
    candidatePreviewUrl,
    previewSide,
    previewRenderingSide,
    routing,
    lastRouteAction,
    // actions
    initialize,
    refreshSettings,
    refreshProviders,
    refreshCapabilities,
    newConversation,
    send,
    cancel,
    retry,
    saveProfile,
    deleteProfile,
    activateProfile,
    testConnection,
    loadModels,
    loadModelsForDraft,
    setMode,
    clearError,
    clearTestResult,
    lastSend,
    setProjectScope,
    updateGraphRevision,
    saveProjectHistory,
    handleProjectSaved,
    retryProjectHistory,
    clearProjectHistory,
    openHistoryConversation,
    generateSoundDraft,
    regenerateDraft,
    cancelDraftTask,
    applySoundDraft,
    discardSoundDraft,
    previewSoundDraft,
    selectPreviewSide,
    clearDraftPreview,
    answerClarification,
    refreshEditHistory,
  };
}

export type AgentChat = ReturnType<typeof useAgentChat>;
