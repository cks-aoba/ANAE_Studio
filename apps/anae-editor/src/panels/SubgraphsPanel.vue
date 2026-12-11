<script setup lang="ts">
import { computed, ref } from "vue";
import type { MessageKey } from "../i18n/index.ts";

const props = defineProps<{
  definitions: readonly {
    readonly id: string;
    readonly version: string;
    readonly description: string;
    readonly inputs: readonly string[];
    readonly outputs: readonly string[];
  }[];
  selectedCount: number;
  busy: boolean;
  t: (key: MessageKey, params?: Readonly<Record<string, string | number>>) => string;
}>();

const emit = defineEmits<{
  (e: "create-subgraph", name: string): void;
  (e: "insert-call", id: string, version: string): void;
  (e: "remove-definition", id: string, version: string): void;
  (e: "edit-definition", id: string, version: string): void;
}>();

const draftName = ref("");
const canCreate = computed(() => draftName.value.trim().length > 0 && props.selectedCount > 0 && !props.busy);

function createSubgraph(): void {
  if (!canCreate.value) return;
  emit("create-subgraph", draftName.value.trim());
  draftName.value = "";
}
</script>

<template>
  <div class="subgraphs-panel">
    <div class="panel-head">
      <span class="panel-label">{{ t("subgraphs.title") }}</span>
      <span class="panel-count">{{ definitions.length }}</span>
    </div>

    <div v-if="definitions.length === 0" class="subgraphs-empty">{{ t("subgraphs.empty") }}</div>

    <ul v-else class="subgraph-list">
      <li v-for="definition in definitions" :key="definition.id + '@' + definition.version" class="subgraph-row">
        <div class="subgraph-head">
          <span class="subgraph-name">{{ definition.description || definition.id }}</span>
          <code class="subgraph-version">@{{ definition.version }}</code>
        </div>
        <div class="subgraph-meta">
          <code class="subgraph-id">{{ definition.id }}</code>
          <span class="subgraph-count">{{ t("subgraphs.outputCount", { count: definition.outputs.length }) }}</span>
        </div>
        <div class="subgraph-actions">
          <button
            type="button"
            class="glass-chip"
            :disabled="busy"
            @click="emit('edit-definition', definition.id, definition.version)"
          >{{ t("subgraphs.edit") }}</button>
          <button
            type="button"
            class="glass-chip primary"
            :disabled="busy"
            @click="emit('insert-call', definition.id, definition.version)"
          >{{ t("subgraphs.insert") }}</button>
          <button
            type="button"
            class="glass-chip danger"
            :disabled="busy"
            @click="emit('remove-definition', definition.id, definition.version)"
          >{{ t("subgraphs.remove") }}</button>
        </div>
      </li>
    </ul>

    <form class="create-form" @submit.prevent="createSubgraph">
      <input
        v-model="draftName"
        class="glass-input"
        type="text"
        :placeholder="t('subgraphs.namePlaceholder')"
        :aria-label="t('subgraphs.namePlaceholder')"
      />
      <button
        type="submit"
        class="glass-chip primary block"
        :disabled="!canCreate"
        :title="t('subgraphs.selectedCount', { count: selectedCount })"
      >{{ t("subgraphs.create") }}</button>
      <p class="selection-note">{{ t("subgraphs.selectedCount", { count: selectedCount }) }}</p>
    </form>
  </div>
</template>

<style scoped>
/* Liquid Glass screen rules: panels stay plain, controls are glass, one 8px gap scale. */
.subgraphs-panel { display: flex; flex-direction: column; gap: 8px; height: 100%; min-height: 0; }
.panel-head { display: flex; flex: 0 0 auto; align-items: center; justify-content: space-between; gap: 8px; }
.panel-label { color: var(--anae-text-secondary); font-size: 10.5px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; }
.panel-count { padding: 1px 7px; border: 1px solid var(--anae-border-subtle); border-radius: var(--anae-radius-pill); background: var(--anae-bg-control); color: var(--anae-text-muted); font-family: var(--anae-font-mono); font-size: 10px; font-variant-numeric: tabular-nums; }

.subgraphs-empty { display: flex; flex: 1 1 auto; align-items: center; justify-content: center; padding: 16px; border: 1px dashed var(--anae-border-subtle); border-radius: var(--anae-radius-md); background: var(--anae-bg-well); color: var(--anae-text-muted); font-size: 11.5px; line-height: 1.5; text-align: center; }

.subgraph-list { display: flex; flex: 1 1 auto; flex-direction: column; gap: 8px; min-height: 0; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
.subgraph-row { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border: 1px solid var(--anae-border-subtle); border-radius: var(--anae-radius-md); background: var(--anae-bg-control); }
.subgraph-head { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.subgraph-name { min-width: 0; overflow: hidden; color: var(--anae-text-primary); font-size: 12px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.subgraph-version { color: var(--anae-text-muted); font-family: var(--anae-font-mono); font-size: 10px; }
.subgraph-meta { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; }
.subgraph-id { min-width: 0; overflow: hidden; color: var(--anae-text-muted); font-family: var(--anae-font-mono); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.subgraph-count { flex: 0 0 auto; color: var(--anae-text-muted); font-size: 10px; }
.subgraph-actions { display: flex; gap: 6px; min-width: 0; }

/* Glass chips: 28px tall controls inside a 40px row rhythm. */
.glass-chip { flex: 1 1 0; min-width: 0; height: 26px; padding: 0 6px; overflow: hidden; border: 1px solid var(--anae-border-subtle); border-radius: var(--anae-radius-pill); background: var(--anae-bg-control); color: var(--anae-text-secondary); font-family: var(--anae-font-sans); font-size: 10px; font-weight: 600; line-height: 24px; text-align: center; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; transition: border-color 0.16s ease, background-color 0.16s ease, color 0.16s ease; }
.glass-chip:hover:not(:disabled) { border-color: var(--anae-border-strong); background: var(--anae-bg-control-hover); color: var(--anae-text-primary); transform: translateY(-1px); }
.glass-chip.primary { border-color: var(--anae-accent-primary); background: var(--anae-accent-primary-soft); color: var(--anae-accent-primary); }
.glass-chip.danger { border-color: var(--anae-accent-danger-bg); color: var(--anae-accent-danger); }
.glass-chip.danger:hover:not(:disabled) { border-color: var(--anae-accent-danger); background: var(--anae-accent-danger-bg); color: var(--anae-accent-danger); }
.glass-chip.block { flex: 0 0 auto; width: 100%; height: 32px; line-height: 30px; }
.glass-chip:disabled { opacity: 0.45; cursor: not-allowed; transform: none; }

.create-form { display: flex; flex: 0 0 auto; flex-direction: column; gap: 8px; }
.glass-input { width: 100%; height: 32px; padding: 0 10px; border: 1px solid var(--anae-border-subtle); border-radius: var(--anae-radius-sm); outline: none; background: var(--anae-bg-input); color: var(--anae-text-primary); font-size: 11.5px; transition: border-color 0.16s ease; }
.glass-input:focus { border-color: var(--anae-border-focus); }
.selection-note { margin: 0; color: var(--anae-text-muted); font-size: 10px; }
</style>
