<script setup lang="ts">
/**
 * Right dock: the existing Agent chat surface, now backed by real model runs.
 *
 * The layout, bubbles and thinking accordion are the M2.5 design; what changed
 * is the data. Every line shown here comes from a real agent event or from a
 * saved conversation on the backend, and the panel says "unknown" rather than
 * inventing token counts or reasoning.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import LiquidGlassTabs, { type LiquidGlassTabOption } from "../fx/glass/LiquidGlassTabs.vue";
import LiquidActionButton from "../fx/glass/LiquidActionButton.vue";
import type { MessageKey } from "../i18n/index.ts";
import type { DraftStageId } from "../studio/agent/draft-timeline.ts";
import { agentErrorKey } from "../studio/agent/error-keys.ts";
import {
  elapsedSeconds,
  formatUsage,
  shouldAutoScroll,
  type AgentTurn,
} from "../studio/agent/chat-model.ts";
import { formatAttachmentSize, type AgentAttachment } from "../studio/agent/types.ts";
import type { AgentChat } from "../studio/agent/useAgentChat.ts";
import AgentAnswer from "./AgentAnswer.vue";
import AgentDraftCard from "./AgentDraftCard.vue";
import AgentSoundPlanCard from "./AgentSoundPlanCard.vue";
import MarkdownText from "./MarkdownText.vue";
import ModelSettingsPanel from "./ModelSettingsPanel.vue";

export type RightAgentTab = "thinking" | "model";

const props = defineProps<{
  activeTab: RightAgentTab;
  dark: boolean;
  surfaceHex?: string;
  maxTabWidth?: number;
  agent: AgentChat;
  t: (key: MessageKey, params?: Readonly<Record<string, string | number>>) => string;
  /** Open the Studio save-as dialog so local content survives a conflict. */
  onSaveAs?: () => void;
}>();

const emit = defineEmits<{
  (e: "update:activeTab", tab: RightAgentTab): void;
}>();

const scrollBox = ref<HTMLElement | null>(null);
const nearBottom = ref(true);

const tabOptions = computed<readonly LiquidGlassTabOption[]>(() => [
  { id: "thinking", label: props.t("dock.right.thinking") },
  { id: "model", label: props.t("dock.right.model") },
]);

const working = computed(() => props.agent.working.value);

const run = computed(() => props.agent.run.value);
const turns = computed<readonly AgentTurn[]>(() => props.agent.turns.value);
const mode = computed(() => props.agent.mode.value);
const settingsReady = computed(() => props.agent.settings.value !== null);
const configured = computed(() => props.agent.configured.value);

const pendingPrompt = computed(() => {
  if (!working.value) return "";
  return props.agent.lastSend.value?.text ?? "";
});

const pendingAttachments = computed<readonly AgentAttachment[]>(() => {
  if (!working.value) return [];
  return props.agent.lastSend.value?.attachments ?? [];
});

const streamingText = computed(() => (working.value ? run.value.text : ""));
const streamingReasoning = computed(() => (working.value ? run.value.reasoning : ""));

const stages = ["agent.stepContext", "agent.stepRequest", "agent.stepStream"] as const;
const stage = computed(() => streamingText.value ? 2 : run.value.phase === "requesting" ? 1 : 0);

const errorText = computed(() => {
  const error = props.agent.agentError.value;
  if (error === null) return null;
  const key = agentErrorKey(error.code);
  return key === null ? error.message : props.t(key);
});

const thinkingSeconds = computed(() => elapsedSeconds(run.value));

const elapsedLabel = computed(() => thinkingSeconds.value.toFixed(1));

function statusLabel(turn: AgentTurn): string | null {
  if (turn.status === "cancelled") return props.t("agent.turnCancelled");
  if (turn.status === "failed") return props.t("agent.turnFailed");
  return null;
}

function turnUsage(turn: AgentTurn): string | null {
  return formatUsage(turn.usage);
}

function onScroll(): void {
  const element = scrollBox.value;
  if (element === null) return;
  nearBottom.value = shouldAutoScroll({
    scrollTop: element.scrollTop,
    clientHeight: element.clientHeight,
    scrollHeight: element.scrollHeight,
  });
}

function scrollToBottom(behavior: ScrollBehavior = "auto"): void {
  const element = scrollBox.value;
  if (element === null) return;
  element.scrollTo({ top: element.scrollHeight, behavior });
  nearBottom.value = true;
}

watch(
  () => [turns.value.length, turns.value[turns.value.length - 1]?.reply.length ?? 0,
         streamingText.value.length, streamingReasoning.value.length,
         working.value, props.activeTab] as const,
  async () => {
    if (props.activeTab !== "thinking") return;
    if (!nearBottom.value) return;
    await nextTick();
    scrollToBottom(working.value ? "auto" : "smooth");
  },
);

async function newConversation(): Promise<void> {
  await props.agent.newConversation();
  nearBottom.value = true;
  await nextTick();
  scrollToBottom("auto");
}

function openModelTab(): void {
  emit("update:activeTab", "model");
}

const historyOpen = ref(false);
const savedConversations = computed(() => props.agent.historyConversations.value);
const historyState = computed(() => props.agent.historyStatus.value?.state ?? "unsaved");

async function restoreConversation(id: string): Promise<void> {
  await props.agent.openHistoryConversation(id);
  historyOpen.value = false;
  await nextTick();
  scrollToBottom("auto");
}

async function clearHistory(): Promise<void> {
  if (!window.confirm(props.t("agent.historyClearConfirm"))) return;
  await props.agent.clearProjectHistory();
  historyOpen.value = false;
  await nextTick();
  scrollToBottom("auto");
}

function applyDraft(): void {
  void props.agent.applySoundDraft();
}

function discardDraft(): void {
  void props.agent.discardSoundDraft();
}
function previewDraft(): void {
  void props.agent.previewSoundDraft();
}
function previewDraftSide(side: "base" | "candidate"): void {
  props.agent.selectPreviewSide(side);
}
function clearDraftPreview(): void {
  props.agent.clearDraftPreview();
}
async function answerClarification(label: string): Promise<void> {
  await props.agent.answerClarification(label);
}
const clarification = computed(() => props.agent.editClarification.value);
const editHistory = computed(() => props.agent.editHistory.value);
const editHistoryLoading = computed(() => props.agent.editHistoryLoading.value);
const editHistoryOpen = ref(false);
const draftStageLabels: Readonly<Record<DraftStageId, MessageKey>> = {
  context: "agent.draftStageContext",
  plan: "agent.draftStagePlan",
  model: "agent.draftStageModel",
  validation: "agent.draftStageValidation",
  repair: "agent.draftStageRepair",
  execution: "agent.draftStageExecution",
  mapping: "agent.draftStageMapping",
  building: "agent.draftStageBuilding",
  editRead: "agent.editStageRead",
  editLocate: "agent.editStageLocate",
  editDependencies: "agent.editStageDependencies",
  editRender: "agent.editStageRender",
  editDiff: "agent.editStageDiff",
  editConstraints: "agent.editStageConstraints",
};
function editHistoryStatusLabel(status: string): string {
  if (status === "applied") return props.t("agent.editHistoryApplied");
  if (status === "discarded") return props.t("agent.editHistoryDiscarded");
  if (status === "expired") return props.t("agent.editHistoryExpired");
  if (status === "rejected") return props.t("agent.editHistoryRejected");
  if (status === "cancelled") return props.t("agent.editHistoryCancelled");
  return props.t("agent.editHistoryValidated");
}
function editHistoryStatusClass(status: string): string {
  return status === "applied" ? "applied" : status === "discarded" || status === "expired"
    ? "inactive" : "pending";
}
function editHistoryTitle(record: { editType: string | null; summary: string | null; instruction: string | null }): string {
  return record.summary || record.instruction || record.editType || "";
}
const draftStages = computed(() => props.agent.draftStages.value);
const draftStageDetail = computed(() => props.agent.draftStages.value
  .reduce((total, stage) => total + (stage.status === "failed" ? 1 : 0), 0));
const draftElapsed = computed(() => Math.max(0, props.agent.draftElapsed.value));
const soundPlan = computed(() => props.agent.soundPlan.value);
const soundPlanMapping = computed(() => props.agent.soundPlanMapping.value);
const soundPlanRestored = computed(() => props.agent.soundPlanRestored.value);
const draftDiagnostics = computed(() =>
  (props.agent.draftError.value?.diagnostics ?? []).filter(
    (item): item is Readonly<Record<string, unknown>> & {
      nodeId?: string;
      parameterId?: string;
      value?: unknown;
      allowedRange?: { minimum?: number; maximum?: number };
      unit?: string;
      message?: string;
      suggestion?: string;
    } => typeof item === "object" && item !== null,
  ));
const draftFailure = computed(() => props.agent.draftError.value);
const draftFailureInfo = computed(() => {
  const failure = draftFailure.value;
  if (failure === null) return null;
  const code = failure.code ?? "";
  let titleKey: MessageKey = "agent.draftErrorTitle";
  let hintKey: MessageKey | null = null;
  if (code === "PLAN_EMPTY_CONTENT" || code === "EMPTY_CONTENT"
      || code === "EDIT_PLAN_EMPTY_CONTENT") {
    titleKey = "agent.failureEmptyTitle";
    hintKey = "agent.failureEmptyHint";
  } else if (code === "PLAN_INVALID" || code === "EDIT_PLAN_INVALID") {
    titleKey = "agent.invalidStructureTitle";
    hintKey = "agent.invalidStructureHint";
  } else if (code.startsWith("PLAN_JSON") || code.startsWith("PLAN_NOT")
             || code.startsWith("PLAN_WRONG")
             || code.startsWith("EDIT_PLAN_JSON")) {
    titleKey = "agent.failurePlanTitle";
    hintKey = "agent.failurePlanHint";
  } else if (code === "READ_TIMEOUT" || code === "CONNECT_TIMEOUT") {
    titleKey = "agent.failureTimeoutTitle";
    hintKey = "agent.failureTimeoutHint";
  } else if (code === "RATE_LIMITED") {
    titleKey = "agent.failureRateTitle";
    hintKey = "agent.failureRateHint";
  } else if (code.startsWith("DRAFT_") || draftDiagnostics.value.length > 0) {
    titleKey = "agent.failureRepairTitle";
    hintKey = "agent.failureRepairHint";
  } else if (code.startsWith("PROVIDER") || code === "INVALID_RESPONSE"
             || code === "CONTEXT_LENGTH_EXCEEDED") {
    titleKey = "agent.failureProviderTitle";
    hintKey = "agent.failureProviderHint";
  }
  return {
    title: props.t(titleKey),
    hint: hintKey === null ? failure.message : props.t(hintKey),
    code,
    stage: failure.stage,
    detail: failure.detail,
    message: failure.message,
  };
});
const draftCanRepair = computed(() => {
  const failure = draftFailure.value;
  if (failure === null) return false;
  // Plan/provider failures are retried, not "repaired" from host diagnostics:
  // the plan stage accepts no operation list, so showing "修正并重新生成" would
  // promise an action that does not use those diagnostics.
  if ((failure.code ?? "").startsWith("PLAN_") || failure.code === "EMPTY_CONTENT"
      || (failure.code ?? "").startsWith("EDIT_PLAN_")) return false;
  return failure.code === "DRAFT_VALIDATION_FAILED"
    || failure.code === "DRAFT_REPAIR_BUDGET_EXHAUSTED"
    || failure.operations.length > 0
    || failure.diagnostics.some((item) => item["repairable"] === true);
});
const draftShowModelSettings = computed(() => {
  const code = draftFailure.value?.code ?? "";
  return code.startsWith("PROVIDER") || code === "READ_TIMEOUT"
    || code === "CONNECT_TIMEOUT" || code === "EMPTY_CONTENT"
    || code.startsWith("PLAN_") || code === "CONTEXT_LENGTH_EXCEEDED"
    || code === "INVALID_RESPONSE" || code === "RATE_LIMITED";
});

async function ensureDraftProgressVisible(): Promise<void> {
  if (props.activeTab !== "thinking") return;
  const box = scrollBox.value;
  if (box === null) return;
  const card = box.querySelector<HTMLElement>(".draft-progress-card");
  if (card === null) return;
  const head = card.querySelector<HTMLElement>(".draft-progress-head");
  const toolbar = box.querySelector<HTMLElement>(".agent-toolbar-row");
  const boxRect = box.getBoundingClientRect();
  const topLimit = boxRect.top + (toolbar?.getBoundingClientRect().height ?? 0) + 4;
  if (head !== null) {
    const headRect = head.getBoundingClientRect();
    if (headRect.top < topLimit) box.scrollTop -= Math.ceil(topLimit - headRect.top + 4);
  }
  const cardRect = card.getBoundingClientRect();
  if (cardRect.bottom > boxRect.bottom - 2) {
    box.scrollTop += Math.ceil(cardRect.bottom - boxRect.bottom + 4);
  }
  nearBottom.value = shouldAutoScroll({
    scrollTop: box.scrollTop,
    clientHeight: box.clientHeight,
    scrollHeight: box.scrollHeight,
  });
}

watch(
  () => props.agent.drafting.value,
  async (drafting) => {
    if (drafting) await ensureDraftProgressVisible();
  },
  // Scroll once, after the card is in the DOM and before the next paint/frame:
  // re-scrolling on every stage update would move the cancel button under a
  // user's cursor and could turn a real click into a miss.
  { flush: "post" },
);

// A viewport/zoom change can put the active progress card below the scroll
// viewport even though it was visible before; keep it (and its cancel button)
// reachable after a resize.
function onPanelResize(): void {
  if (props.agent.drafting.value || props.agent.draftError.value !== null) {
    void ensureDraftProgressVisible();
  }
}
onMounted(() => {
  if (typeof window !== "undefined") window.addEventListener("resize", onPanelResize);
});
onBeforeUnmount(() => {
  if (typeof window !== "undefined") window.removeEventListener("resize", onPanelResize);
});
function cancelDraft(): void {
  void props.agent.cancelDraftTask();
}
function regenerateDraft(): void {
  void props.agent.regenerateDraft();
}
function retryHistory(): void {
  // Reads the current server version and merges other windows' records before
  // writing; a retry never blind-overwrites a newer history (M3-02b-2).
  void props.agent.retryProjectHistory();
}
function saveAsAfterConflict(): void {
  props.onSaveAs?.();
}
function retryHistoryAction(): void {
  retryHistory();
}
</script>

<template>
  <aside class="studio-dock dock-right">
    <div class="dock-header">
      <LiquidGlassTabs
        compact
        :model-value="activeTab"
        :options="tabOptions"
        :dark="dark"
        :surface-hex="surfaceHex ?? (dark ? '#13151b' : '#f1f3f8')"
        :max-width="maxTabWidth"
        aria-label="Agent workspace panels"
        @update:model-value="(id) => emit('update:activeTab', id as RightAgentTab)"
      />
      <button
        v-if="activeTab === 'thinking'"
        type="button"
        class="new-chat-btn"
        :aria-label="t('agent.newConversation')"
        :disabled="working"
        @click="newConversation"
      >
        ＋
      </button>
    </div>

    <div class="dock-body">
      <div v-if="activeTab === 'thinking'" ref="scrollBox" class="thinking-stream" @scroll="onScroll">
        <div v-if="mode === 'manual'" class="manual-banner">{{ t("agent.manualNotice") }}</div>

        <div class="agent-toolbar-row">
          <span v-if="agent.routing.value" class="route-status" role="status">
            {{ t("agent.agentRouting") }}
          </span>
          <button type="button" class="history-toggle" :aria-expanded="historyOpen" @click="historyOpen = !historyOpen">
            {{ t("agent.historyToggle") }}
          </button>
        </div>

        <div v-if="historyOpen" class="history-panel">
          <p v-if="savedConversations.length === 0" class="history-empty">{{ t("agent.historyEmpty") }}</p>
          <button
            v-for="item in savedConversations"
            :key="item.id"
            type="button"
            class="history-item"
            @click="restoreConversation(item.id)"
          >
            <span>{{ item.title || t("agent.historyUntitled") }}</span>
            <small>{{ item.messages.length }} · {{ item.updatedAt.slice(0, 16).replace("T", " ") }}</small>
          </button>
          <button type="button" class="mini-btn danger" :disabled="agent.historySaving.value" @click="clearHistory">
            {{ t("agent.historyClear") }}
          </button>
          <p v-if="agent.historyError.value" class="history-error">{{ agent.historyError.value }}</p>
          <button
            v-if="agent.historyError.value && agent.project.value?.path"
            type="button"
            class="mini-btn"
            :disabled="agent.historySaving.value"
            @click="retryHistory"
          >
            {{ t("agent.historyRetry") }}
          </button>
          <p v-else-if="historyState === 'invalid'" class="history-error">{{ t("agent.historyCorrupt") }}</p>
        </div>

        <div v-if="agent.historyConflict.value" class="history-conflict-card" role="alert"
             data-history-conflict>
          <strong>{{ t("agent.historyConflictTitle") }}</strong>
          <p class="history-conflict-text">{{ agent.historyConflict.value.message }}</p>
          <div class="history-conflict-actions">
            <LiquidActionButton
              :label="t('agent.historyConflictRetry')"
              compact
              :disabled="agent.historySaving.value"
              data-history-conflict-retry
              @click="retryHistoryAction"
            />
            <LiquidActionButton
              v-if="props.onSaveAs"
              :label="t('agent.historyConflictSaveAs')"
              compact
              data-history-conflict-save-as
              @click="saveAsAfterConflict"
            />
          </div>
        </div>

        <div v-if="!configured && settingsReady" class="config-banner" role="status">
          <strong>{{ t("agent.notConfiguredTitle") }}</strong>
          <p>{{ t("agent.notConfiguredHint") }}</p>
          <button type="button" class="mini-btn" @click="openModelTab">{{ t("agent.openModelSettings") }}</button>
        </div>

        <div v-for="turn in turns" :key="turn.id" class="chat-turn">
          <div class="user-row">
            <div class="user-bubble">
              <div v-if="turn.attachments.length > 0" class="turn-attachments">
                <span v-for="item in turn.attachments" :key="`${turn.id}-${item.name}`" class="turn-att-chip">
                  {{ item.kind === "image" ? "🖼" : "♪" }} {{ item.name }}
                </span>
              </div>
              <span>{{ turn.prompt }}</span>
            </div>
          </div>
          <div v-if="turn.reply || turn.status !== 'pending'" class="assistant-row">
            <div class="assistant-bubble" :class="`turn-${turn.status}`">
              <details v-if="turn.reasoning" class="reasoning-box">
                <summary class="reasoning-summary">
                  <span class="reasoning-title">{{ t("agent.reasoningTitle") }}</span>
                  <span class="reasoning-hint">{{ t("agent.reasoningHint") }}</span>
                </summary>
                <div class="reasoning-text">{{ turn.reasoning }}</div>
              </details>
              <AgentAnswer v-if="turn.reply" :text="turn.reply" :complete="turn.status === 'completed'" />
              <div v-else class="assistant-empty">{{ t("agent.emptyReply") }}</div>
              <div class="assistant-meta">
                <span v-if="statusLabel(turn)" class="meta-warn">{{ statusLabel(turn) }}</span>
                <span v-if="turn.model" class="meta-item">{{ turn.model }}</span>
                <span v-if="turnUsage(turn)" class="meta-item">{{ turnUsage(turn) }}</span>
              </div>
              <div v-if="turn.error" class="turn-error">{{ turn.error.message }}</div>
            </div>
          </div>
        </div>

        <div v-if="agent.drafting.value" class="draft-progress-card" role="status"
             data-draft-progress>
          <div class="draft-progress-head">
            <strong class="draft-progress-title">{{ t("agent.draftProgressTitle") }}</strong>
            <span class="draft-elapsed">{{ draftElapsed }}s</span>
            <button type="button" class="mini-btn stop-run" data-action="cancel-draft"
                    @click="cancelDraft">
              {{ t("agent.draftCancel") }}
            </button>
          </div>
          <p v-if="agent.draftIntent.value" class="draft-current draft-intent">{{ agent.draftIntent.value }}</p>
          <ol class="draft-stages">
            <li v-for="stage in draftStages" :key="stage.id"
                :class="[`stage-${stage.status}`]"
                :data-stage="stage.id" :data-status="stage.status">
              <span class="stage-mark" aria-hidden="true"></span>
              <span class="stage-label">{{ t(draftStageLabels[stage.id]) }}</span>
              <small v-if="stage.durationMs !== null" class="stage-meta">{{ stage.durationMs }} ms</small>
              <span v-if="stage.detail.length > 0" class="stage-detail">
                {{ stage.detail.join(" · ") }}
              </span>
            </li>
          </ol>
          <p v-if="soundPlan && !soundPlanRestored" class="draft-current">{{ soundPlan.layers.map(layer => layer.name).join(' · ') }}</p>
          <p v-if="draftStageDetail > 0" class="draft-current">
            {{ t("agent.draftStageFailedHint") }}
          </p>
          <p class="draft-current" data-draft-current>
            {{ agent.draftTaskLabel.value || t("agent.draftGenerating") }}
          </p>
        </div>

        <div v-if="draftFailureInfo" class="draft-error-card" role="alert"
             data-draft-error :data-error-code="draftFailureInfo.code"
             :data-error-stage="draftFailureInfo.stage ?? ''">
          <strong>{{ draftFailureInfo.title }}</strong>
          <p class="draft-error-hint">{{ draftFailureInfo.hint }}</p>
          <div class="draft-error-actions">
            <button type="button" class="mini-btn primary" :disabled="agent.drafting.value"
                    data-action="retry-draft" @click="regenerateDraft">
              {{ draftCanRepair ? t("agent.draftRegenerate") : t("agent.draftRetry") }}
            </button>
            <button v-if="draftShowModelSettings" type="button" class="mini-btn"
                    data-action="open-model-settings" @click="openModelTab">
              {{ t("agent.draftOpenModelSettings") }}
            </button>
          </div>
          <details class="draft-error-details" data-draft-error-details>
            <summary>{{ t("agent.draftDetails") }}</summary>
            <p class="draft-error-message">{{ draftFailureInfo.message }}</p>
            <dl class="draft-error-meta">
              <div v-if="draftFailureInfo.code">
                <dt>{{ t("agent.draftFailureCode") }}</dt>
                <dd><code>{{ draftFailureInfo.code }}</code></dd>
              </div>
              <div v-if="draftFailureInfo.stage">
                <dt>{{ t("agent.draftFailureStage") }}</dt>
                <dd>{{ draftFailureInfo.stage }}</dd>
              </div>
            </dl>
            <p v-if="draftFailureInfo.detail" class="draft-error-detail">
              {{ draftFailureInfo.detail }}
            </p>
            <ul v-if="draftDiagnostics.length > 0" class="draft-diagnostics">
              <li v-for="(diagnostic, index) in draftDiagnostics" :key="index">
                <div class="diag-target">
                  <span v-if="diagnostic.nodeId">{{ t("agent.draftNode") }} {{ diagnostic.nodeId }}</span>
                  <span v-if="diagnostic.parameterId"> · {{ diagnostic.parameterId }}</span>
                  <span v-if="diagnostic.value !== undefined && diagnostic.value !== null">
                    = {{ diagnostic.value }}
                  </span>
                  <span v-if="diagnostic.allowedRange">
                    （允许 {{ diagnostic.allowedRange.minimum }}–{{ diagnostic.allowedRange.maximum }}
                    {{ diagnostic.unit || "" }}）
                  </span>
                </div>
                <div>{{ diagnostic.message }}</div>
                <div v-if="diagnostic.suggestion" class="diag-suggestion">
                  {{ t("agent.draftSuggestion") }}{{ diagnostic.suggestion }}
                </div>
              </li>
            </ul>
          </details>
        </div>

        <div v-if="soundPlan" class="plan-wrap" data-sound-plan-wrap>
          <AgentSoundPlanCard
            :plan="soundPlan"
            :mapping="soundPlanMapping"
            :restored="soundPlanRestored"
            :t="t"
          />
        </div>

        <div v-if="clarification" class="clarification-card" role="status" data-edit-clarification>
          <strong>{{ t("agent.editClarificationTitle") }}</strong>
          <p data-clarification-question>{{ clarification.question }}</p>
          <div v-if="clarification.candidates.length > 0" class="clarification-candidates">
            <button v-for="candidate in clarification.candidates"
                    :key="`${candidate.kind}-${candidate.id}`" type="button"
                    class="mini-btn" :disabled="agent.working.value || agent.drafting.value"
                    :data-candidate="`${candidate.kind}:${candidate.id}`"
                    @click="answerClarification(candidate.label || candidate.id)">
              {{ candidate.label || candidate.id }}
            </button>
          </div>
          <p class="clarification-hint">{{ t("agent.editClarificationHint") }}</p>
        </div>

        <div v-if="agent.soundDraft.value" class="draft-wrap">
          <AgentDraftCard
            :draft="agent.soundDraft.value"
            :stages="agent.draftStages.value"
            :diagnostics="(agent.soundDraft.value?.diagnostics ?? agent.draftError.value?.diagnostics ?? []) as readonly Readonly<Record<string, unknown>>[]"
            :preview-url="agent.draftPreviewUrl.value"
            :preview-loading="agent.draftPreviewLoading.value"
            :preview-error="agent.draftPreviewError.value"
            :busy="agent.drafting.value"
            :t="t"
            :edit-plan="agent.liveEditPlan.value"
            :edit-scope="agent.liveEditScope.value"
            :edit-diff="agent.liveEditDiff.value"
            :edit-notes="agent.liveEditNotes.value"
            :edit-display="agent.liveEditDisplay.value"
            :preview-side="agent.previewSide.value"
            :preview-rendering-side="agent.previewRenderingSide.value"
            @apply="applyDraft"
            @discard="discardDraft"
            @preview="previewDraft"
            @preview-side="previewDraftSide"
            @clear-preview="clearDraftPreview"
          />
        </div>

        <details v-if="editHistory.length > 0" class="edit-history" data-edit-history
                 :open="editHistoryOpen" @toggle="editHistoryOpen = !editHistoryOpen">
          <summary>
            {{ t("agent.editHistoryTitle", { count: editHistory.length }) }}
            <small v-if="editHistoryLoading">{{ t("agent.editHistoryLoading") }}</small>
          </summary>
          <ol class="edit-history-list">
            <li v-for="record in editHistory.slice().reverse()" :key="record.editId"
                :data-edit-id="record.editId"
                :data-edit-status="record.status"
                :class="editHistoryStatusClass(record.status)">
              <div class="edit-history-head">
                <span class="edit-history-status">{{ editHistoryStatusLabel(record.status) }}</span>
                <span class="edit-history-title">{{ editHistoryTitle(record) }}</span>
                <small v-if="record.appliedRevision !== null" class="edit-history-rev">
                  r{{ record.appliedRevision }}
                </small>
              </div>
              <div v-if="record.instruction" class="edit-history-instruction">{{ record.instruction }}</div>
            </li>
          </ol>
        </details>

        <div v-if="working" class="chat-turn active-turn">
          <div class="user-row">
            <div class="user-bubble">
              <div v-if="pendingAttachments.length > 0" class="turn-attachments">
                <span v-for="item in pendingAttachments" :key="item.id" class="turn-att-chip">
                  <img v-if="item.previewUrl" :src="item.previewUrl" :alt="item.name" class="att-thumb" />
                  <span v-else>{{ item.kind === "image" ? "🖼" : "♪" }}</span>
                  {{ item.name }}
                  <small>{{ formatAttachmentSize(item.sizeBytes) }}</small>
                </span>
              </div>
              <span v-if="pendingPrompt">{{ pendingPrompt }}</span>
            </div>
          </div>
          <div class="assistant-row">
            <div class="assistant-bubble streaming">
              <div class="run-lights" role="status">
                <span v-for="(label, i) in stages" :key="label" :title="t(label)"
                      class="run-dot" :class="{ lit: i <= stage, current: i === stage }" aria-hidden="true"></span>
                {{ t(stages[stage]) }}
              </div>
              <details v-if="streamingReasoning" class="reasoning-box active">
                <summary class="reasoning-summary">
                  <span class="reasoning-title">{{ t("agent.reasoningTitle") }}</span>
                </summary>
                <div class="reasoning-text">{{ streamingReasoning }}</div>
              </details>
              <div v-if="streamingText" class="assistant-text streaming-markdown">
                <MarkdownText :text="streamingText" />
                <span class="stream-cursor" aria-hidden="true"></span>
              </div>
              <div class="assistant-meta">
                <span class="meta-item">{{ run.model ?? "—" }}</span>
                <span class="meta-item">{{ elapsedLabel }}s</span>
                <button v-if="run.runId !== null" type="button" class="mini-btn stop-run" @click="agent.cancel">{{ t("agent.stop") }}</button>
              </div>
            </div>
          </div>
        </div>

        <div v-if="!working && errorText" class="error-banner" role="alert">{{ errorText }}</div>

        <div v-if="!working && !agent.routing.value && !agent.drafting.value && !agent.draftError.value && !agent.soundDraft.value && !clarification && turns.length === 0 && mode !== 'manual'" class="agent-empty">
          <span class="empty-orb" aria-hidden="true"></span>
          <strong>{{ t("agent.emptyTitle") }}</strong>
          <p>{{ t("agent.emptyHint") }}</p>
        </div>

        <button
          v-if="!nearBottom && (working || turns.length > 0)"
          type="button"
          class="scroll-bottom-btn"
          @click="scrollToBottom('smooth')"
        >
          ↓ {{ t("agent.scrollToBottom") }}
        </button>
      </div>

      <div v-else class="model-scroll">
        <ModelSettingsPanel :agent="agent" :t="t" />
      </div>
    </div>
  </aside>
</template>

<style scoped>
.studio-dock {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--anae-bg-panel);
  backdrop-filter: var(--anae-glass-blur);
  overflow: hidden;
  border-left: 1px solid var(--anae-border-subtle);
}

.dock-header {
  position: relative;
  z-index: 4;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-panel-alt);
  flex: 0 0 auto;
  overflow: visible;
}

.new-chat-btn {
  width: 24px;
  height: 24px;
  flex-shrink: 0;
  border-radius: 50%;
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 13px;
  line-height: 1;
}

.new-chat-btn:hover:not(:disabled) {
  color: var(--anae-text-primary);
  border-color: var(--anae-border-strong);
}

.new-chat-btn:disabled {
  opacity: 0.45;
}

.dock-body {
  flex: 1 1 auto;
  min-height: 0;
  padding: 12px;
  overflow: hidden;
}

.thinking-stream,
.model-scroll {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  padding-right: 2px;
}

.manual-banner {
  padding: 10px 12px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 11.5px;
  line-height: 1.5;
}

.config-banner {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 11px 12px;
  border-radius: var(--anae-radius-sm);
  border: 1px dashed color-mix(in srgb, var(--anae-accent-primary) 45%, transparent);
  background: var(--anae-accent-primary-soft);
}

.config-banner strong {
  font-size: 12px;
  color: var(--anae-text-primary);
}

.config-banner p {
  font-size: 11px;
  line-height: 1.5;
  color: var(--anae-text-secondary);
}

.config-banner .mini-btn {
  align-self: flex-start;
}

.chat-turn {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.user-row {
  display: flex;
  justify-content: flex-end;
}

.user-bubble {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-width: 92%;
  padding: 6px 10px;
  border-radius: 12px 12px 4px 12px;
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control-hover);
  color: var(--anae-text-primary);
  font-size: 11.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
}

.turn-attachments {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.turn-att-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 220px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--anae-bg-well);
  font-size: 10px;
  color: var(--anae-text-secondary);
}

.att-thumb {
  width: 18px;
  height: 18px;
  border-radius: 3px;
  object-fit: cover;
}

.assistant-row {
  display: flex;
}

.assistant-bubble {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 8px 11px;
  border-radius: 12px 12px 12px 4px;
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-card);
  color: var(--anae-text-primary);
  font-size: 11.5px;
  line-height: 1.55;
}

.assistant-bubble.turn-cancelled {
  border-color: rgba(255, 159, 10, 0.35);
}

.assistant-bubble.turn-failed {
  border-color: rgba(255, 69, 58, 0.4);
}

.assistant-text {
  white-space: pre-wrap;
  word-break: break-word;
}

.run-lights { display:flex; align-items:center; gap:6px; font-size:12px; margin-bottom:8px; }
.run-dot { width:6px; height:6px; border-radius:50%; background:currentColor; opacity:.2; }
.run-dot.lit { opacity:1; background:var(--accent, #16ad97); }
.run-dot.current { box-shadow:0 0 7px var(--accent, #16ad97); margin-right:2px; }
.reasoning-box {
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-subtle);
  background: color-mix(in srgb, var(--anae-bg-well) 82%, transparent);
  overflow: hidden;
}

.reasoning-box.active {
  border-color: color-mix(in srgb, var(--anae-signal-control) 36%, var(--anae-border-subtle));
}

.reasoning-summary {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 5px 9px;
  cursor: pointer;
  color: var(--anae-text-secondary);
  font-size: 10.5px;
  list-style: none;
}

.reasoning-summary::-webkit-details-marker {
  display: none;
}

.reasoning-title {
  font-weight: 600;
  color: var(--anae-text-primary);
}

.reasoning-hint {
  font-size: 9.5px;
  color: var(--anae-text-muted);
}

.reasoning-text {
  max-height: 220px;
  overflow-y: auto;
  padding: 0 9px 7px;
  border-top: 1px solid var(--anae-border-subtle);
  color: var(--anae-text-muted);
  font-size: 10.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
}

.assistant-empty {
  color: var(--anae-text-muted);
  font-style: italic;
}

.thinking-placeholder {
  color: var(--anae-text-muted);
}

.stream-cursor {
  display: inline-block;
  width: 5px;
  height: 11px;
  margin-left: 3px;
  vertical-align: -1px;
  border-radius: 1px;
  background: var(--anae-accent-primary);
  animation: cursor-blink 0.9s steps(2, start) infinite;
}

.assistant-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-family: var(--anae-font-mono);
  font-size: 9.5px;
  color: var(--anae-text-muted);
}

.meta-warn {
  color: var(--anae-accent-warning, #ff9f0a);
  font-weight: 600;
}

.turn-error {
  font-size: 10.5px;
  color: var(--anae-accent-danger);
}

.error-banner {
  padding: 8px 10px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid rgba(255, 69, 58, 0.4);
  background: rgba(255, 69, 58, 0.08);
  color: var(--anae-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.agent-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  margin: auto 0;
  padding: 24px 16px;
  border-radius: var(--anae-radius-md);
  border: 1px dashed var(--anae-border-default);
  background: var(--anae-bg-panel-alt);
}

.empty-orb {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: conic-gradient(from 0deg, #38bdf8, #818cf8, #f472b6, #38bdf8);
  opacity: 0.78;
  box-shadow: 0 0 18px rgba(99, 102, 241, 0.35);
}

.agent-empty strong {
  font-size: 13px;
  font-weight: 600;
  color: var(--anae-text-primary);
}

.agent-empty p {
  font-size: 11.5px;
  line-height: 1.55;
  color: var(--anae-text-muted);
}

.scroll-bottom-btn {
  position: sticky;
  bottom: 4px;
  align-self: center;
  padding: 4px 12px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-topbar);
  color: var(--anae-text-secondary);
  font-size: 10.5px;
  box-shadow: var(--anae-shadow-card);
}

.mini-btn {
  padding: 4px 10px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 10.5px;
}

.stop-run { margin-inline-start: auto; }
.mini-btn:hover {
  color: var(--anae-text-primary);
}

@keyframes cursor-blink {
  to {
    opacity: 0;
  }
}

.agent-toolbar-row {
  display: flex;
  align-items: center;
  gap: 8px;
  position: sticky;
  top: 0;
  z-index: 3;
  padding: 2px 0 6px;
  background: linear-gradient(var(--anae-bg-panel) 70%, transparent);
}

.route-status {
  font-size: 10px;
  color: var(--anae-accent-primary);
}

.history-toggle {
  margin-inline-start: auto;
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill);
  color: var(--anae-text-secondary);
  border-radius: var(--anae-radius-pill);
  font-size: 10px;
  padding: 4px 10px;
}

.history-panel {
  display: grid;
  gap: 5px;
  padding: 8px;
  margin-bottom: 6px;
  border-radius: var(--anae-radius-md);
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
}

.history-conflict-card {
  display: grid;
  gap: 8px;
  padding: 10px;
  margin-bottom: 8px;
  border-radius: var(--anae-radius-md);
  border: 1px solid color-mix(in srgb, var(--anae-accent-danger) 45%, transparent);
  background: color-mix(in srgb, var(--anae-accent-danger) 8%, var(--anae-glass-pill-active));
  box-shadow: var(--anae-glass-rim-top);
}

.history-conflict-card strong {
  font-size: 11px;
  color: var(--anae-accent-danger);
}

.history-conflict-text {
  margin: 0;
  font-size: 10px;
  line-height: 1.55;
  color: var(--anae-text-secondary);
}

.history-conflict-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.history-empty,
.history-error {
  margin: 0;
  font-size: 10px;
  color: var(--anae-text-muted);
}

.history-error { color: var(--anae-accent-danger); }

.history-item {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  text-align: start;
  border: 1px solid transparent;
  border-radius: var(--anae-radius-sm);
  background: transparent;
  color: var(--anae-text-primary);
  font-size: 10.5px;
  padding: 4px 6px;
}

.history-item:hover { background: color-mix(in srgb, var(--anae-text-primary) 6%, transparent); }
.history-item small { color: var(--anae-text-muted); white-space: nowrap; }

.draft-progress {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 10.5px;
  color: var(--anae-text-secondary);
  padding: 6px 2px;
}

.plan-wrap { margin-bottom: 8px; }
.draft-wrap { margin-bottom: 8px; }

.draft-progress-card,
.draft-error-card {
  display: grid;
  gap: 6px;
  padding: 9px 10px;
  margin-bottom: 8px;
  border-radius: var(--anae-radius-md);
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
}

.draft-error-card { border-color: color-mix(in srgb, var(--anae-accent-danger) 45%, transparent); }
.draft-progress-card {
  /* The panel is a column flex container; keep the card at its content height.
     (overflow:hidden on a flex item also zeroes its automatic minimum size,
     which previously let the stage list be clipped into a 25px strip.) */
  flex: 0 0 auto;
  min-width: 0;
  scroll-margin-top: 40px;
}
.draft-progress-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.draft-progress-title {
  min-width: 0;
  overflow-wrap: anywhere;
}
.draft-elapsed {
  justify-self: end;
  font-family: var(--anae-font-mono);
  font-size: 10px;
  color: var(--anae-text-muted);
  white-space: nowrap;
}
.draft-progress-head .stop-run { margin-inline-start: 0; white-space: nowrap; }
.draft-stages {
  list-style: none;
  display: grid;
  gap: 5px;
  margin: 0;
  padding: 0;
  font-size: 10.5px;
  color: var(--anae-text-secondary);
  min-width: 0;
}
.draft-stages li {
  display: grid;
  grid-template-columns: 12px minmax(0, 1fr) auto;
  column-gap: 7px;
  row-gap: 2px;
  align-items: start;
  min-width: 0;
}
.stage-mark {
  width: 7px;
  height: 7px;
  margin-top: 3px;
  border-radius: 50%;
  border: 1px solid var(--anae-text-muted);
  background: transparent;
}
.draft-stages li.stage-active { color: var(--anae-accent-primary); font-weight: 600; }
.draft-stages li.stage-active .stage-mark {
  border-color: var(--anae-accent-primary);
  background: var(--anae-accent-primary);
  box-shadow: 0 0 6px var(--anae-accent-primary);
}
.draft-stages li.stage-done { color: var(--anae-text-secondary); }
.draft-stages li.stage-done .stage-mark {
  border-color: var(--anae-accent-play);
  background: var(--anae-accent-play);
}
.draft-stages li.stage-failed { color: var(--anae-accent-danger); }
.draft-stages li.stage-failed .stage-mark {
  border-color: var(--anae-accent-danger);
  background: var(--anae-accent-danger);
}
.draft-stages li.stage-skipped { opacity: 0.6; }
.stage-label {
  min-width: 0;
  overflow-wrap: anywhere;
  word-break: normal;
  line-height: 1.4;
}
.stage-meta {
  justify-self: end;
  white-space: nowrap;
  font-family: var(--anae-font-mono);
  font-size: 9.5px;
  color: var(--anae-text-muted);
  line-height: 1.5;
}
.draft-stages .stage-detail {
  grid-column: 2 / -1;
  min-width: 0;
  overflow-wrap: anywhere;
  font-size: 9.5px;
  line-height: 1.45;
  color: var(--anae-text-muted);
}
.draft-intent { max-height: 3.2em; overflow: auto; line-height: 1.5; }
.draft-current { margin: 0; font-size: 10px; color: var(--anae-text-secondary); overflow-wrap: anywhere; }
.draft-error-card > p { margin: 0; font-size: 10.5px; line-height: 1.5; color: var(--anae-text-secondary); }
.draft-error-hint { color: var(--anae-text-secondary); }
.draft-error-actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.draft-error-details {
  border-top: 1px dashed var(--anae-glass-pill-border);
  padding-top: 5px;
  font-size: 10px;
  color: var(--anae-text-muted);
}
.draft-error-details > summary {
  cursor: pointer;
  color: var(--anae-text-secondary);
  font-size: 10px;
}
.draft-error-message { overflow-wrap: anywhere; }
.draft-error-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin: 4px 0;
}
.draft-error-meta > div { display: inline-flex; gap: 4px; align-items: baseline; }
.draft-error-meta dt { opacity: 0.75; }
.draft-error-meta dd { margin: 0; }
.draft-error-detail {
  font-family: var(--anae-font-mono);
  font-size: 9px;
  overflow-wrap: anywhere;
  opacity: 0.85;
}
.draft-diagnostics { margin: 4px 0 0; padding: 0; list-style: none; display: grid; gap: 5px; }
.draft-diagnostics li { font-size: 10px; line-height: 1.45; padding: 5px 6px; border-radius: var(--anae-radius-sm); background: rgba(255, 69, 58, 0.06); }
.diag-target { color: var(--anae-text-primary); font-weight: 600; overflow-wrap: anywhere; }
.diag-suggestion { color: var(--anae-text-muted); }

/* M3-05a: local edit card, A/B audition, clarification and edit history */
.edit-detail { display: grid; gap: 8px; }
.edit-scope-verdict { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 12px; }
.edit-verdict { font-weight: 600; }
.edit-scope-verdict[data-scope-passed="true"] .edit-verdict { color: var(--anae-accent, #5ad1c8); }
.edit-scope-verdict[data-scope-passed="false"] .edit-verdict { color: #f08a8a; }
.edit-affected { opacity: 0.8; }
.edit-intent-meta { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 2px 0 0; font-size: 12px; }
.edit-type-badge { padding: 1px 6px; border-radius: 999px; border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active); font-size: 11px; }
.edit-request { opacity: 0.75; }
.edit-section { border-top: 1px dashed var(--anae-glass-pill-border); padding-top: 6px; font-size: 12px; }
.edit-section > summary { cursor: pointer; font-weight: 600; }
.edit-table { width: 100%; border-collapse: collapse; margin-top: 4px; font-size: 12px; }
.edit-table th, .edit-table td { text-align: left; padding: 3px 4px; border-bottom: 1px solid var(--anae-glass-pill-border); vertical-align: top; }
.edit-table th { opacity: 0.7; font-weight: 500; }
.edit-module { display: block; opacity: 0.65; font-size: 11px; }
.edit-envelopes, .edit-structure-list, .edit-preserve-list, .edit-impact-list,
.edit-violations, .edit-notes { margin: 4px 0 0; padding-left: 16px; display: grid; gap: 2px; }
.edit-preserve-list li[data-preserve-ok="false"] { color: #f08a8a; }
.edit-notes { color: #e6c07a; }
.edit-no-impact { margin: 4px 0 0; opacity: 0.75; }
.ab-audition { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.ab-audition .mini-btn.active { border-color: var(--anae-accent, #5ad1c8); box-shadow: 0 0 0 1px var(--anae-accent, #5ad1c8); }
.ab-current { font-size: 11px; opacity: 0.8; }
.clarification-card { display: grid; gap: 6px; padding: 10px; margin-bottom: 8px; border-radius: var(--anae-radius-md);
  border: 1px solid #e6c07a; background: var(--anae-glass-pill-active); font-size: 13px; }
.clarification-candidates { display: flex; flex-wrap: wrap; gap: 6px; }
.clarification-hint { margin: 0; font-size: 11px; opacity: 0.75; }
.edit-history { margin-top: 8px; font-size: 12px; }
.edit-history > summary { cursor: pointer; font-weight: 600; }
.edit-history-list { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 4px; }
.edit-history-list li { padding: 6px 8px; border-radius: var(--anae-radius-sm, 6px);
  border: 1px solid var(--anae-glass-pill-border); background: var(--anae-glass-pill-active); }
.edit-history-head { display: flex; gap: 6px; align-items: center; }
.edit-history-status { font-size: 11px; padding: 0 5px; border-radius: 999px; border: 1px solid var(--anae-glass-pill-border); }
.edit-history-list li.applied .edit-history-status { color: var(--anae-accent, #5ad1c8); }
.edit-history-list li.inactive { opacity: 0.65; }
.edit-history-title { flex: 1; }
.edit-history-instruction { margin-top: 2px; opacity: 0.75; }
.edit-history-rev { opacity: 0.7; }
</style>
