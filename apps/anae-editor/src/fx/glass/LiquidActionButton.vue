<script setup lang="ts">
/**
 * Unified Single-Pill Liquid Glass Action Button.
 *
 * One unmistakable frosted glass pill housing both label and animated status icon:
 * - idle    : [ 生成音效 → ]
 * - pending : [ 工作中…  ◌ ] (letters blur-fade in, spinner rotates, soft accent rim glow)
 * - success : [ 待审批   ✓ ] (pill swells gently, checkmark stroke draws in)
 *
 * Emits click origin `{ x, y }` so Canvas-scoped Sweep-to-Halo waves launch directly from the button.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

export type ActionButtonStatus = "idle" | "pending" | "success";

export interface ActionButtonClickPayload {
  readonly x: number;
  readonly y: number;
}

const props = withDefaults(
  defineProps<{
    label: string;
    pendingLabel?: string;
    successLabel?: string;
    status?: ActionButtonStatus;
    disabled?: boolean;
    compact?: boolean;
  }>(),
  {
    pendingLabel: "Working…",
    successLabel: "Done",
    status: "idle",
    disabled: false,
    compact: false,
  },
);

const emit = defineEmits<{
  (e: "click", payload: ActionButtonClickPayload): void;
}>();

const sizerRef = ref<HTMLSpanElement | null>(null);
const labelWidth = ref<number | undefined>(undefined);
const touched = ref(false);
const pointerX = ref(50);
const pointerY = ref(50);
let resizeObserver: ResizeObserver | null = null;

const activeText = computed(() => {
  if (props.status === "pending") return props.pendingLabel;
  if (props.status === "success") return props.successLabel;
  return props.label;
});

const chars = computed(() => Array.from(activeText.value));

function measureLabel(): void {
  if (sizerRef.value !== null) {
    labelWidth.value = sizerRef.value.offsetWidth;
  }
}

watch(activeText, async () => {
  await nextTick();
  measureLabel();
});

onMounted(() => {
  measureLabel();
  if (sizerRef.value !== null && typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(measureLabel);
    resizeObserver.observe(sizerRef.value);
  }
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
});

function onPointerMove(event: PointerEvent): void {
  const el = event.currentTarget as HTMLElement | null;
  if (el === null) return;
  const rect = el.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;
  pointerX.value = ((event.clientX - rect.left) / rect.width) * 100;
  pointerY.value = ((event.clientY - rect.top) / rect.height) * 100;
}

function onClick(event: MouseEvent): void {
  if (props.disabled) return;
  touched.value = true;
  const el = event.currentTarget as HTMLElement | null;
  const rect = el?.getBoundingClientRect();
  const x = rect ? rect.left + rect.width / 2 : event.clientX;
  const y = rect ? rect.top + rect.height / 2 : event.clientY;
  emit("click", { x, y });
}
</script>

<template>
  <button
    type="button"
    class="liquid-action-btn"
    :class="[`state-${status}`, { compact }]"
    :disabled="disabled"
    :style="{
      '--mx': `${pointerX}%`,
      '--my': `${pointerY}%`,
    }"
    @pointermove="onPointerMove"
    @click="onClick"
  >
    <span
      class="label-window"
      :style="labelWidth !== undefined ? { width: `${labelWidth}px` } : undefined"
    >
      <span ref="sizerRef" class="label-sizer" aria-hidden="true">{{ activeText }}</span>
      <span :key="`${status}-${activeText}`" class="label-chars">
        <span
          v-for="(ch, idx) in chars"
          :key="`${idx}-${ch}`"
          class="action-char"
          :class="{ animate: touched }"
          :style="{ '--char-i': idx }"
        >{{ ch === " " ? "\u00A0" : ch }}</span>
      </span>
    </span>

    <span class="action-icon" aria-hidden="true">
      <svg
        v-if="status === 'idle'"
        class="icon-svg icon-arrow"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2.1"
        stroke-linecap="round"
        stroke-linejoin="round"
      >
        <path d="M5 12h13" />
        <path d="m12 6 6 6-6 6" />
      </svg>

      <svg
        v-else-if="status === 'pending'"
        class="icon-svg icon-spinner"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2.4"
        stroke-linecap="round"
      >
        <path d="M21 12a9 9 0 1 1-6.22-8.56" />
      </svg>

      <svg
        v-else
        class="icon-svg icon-check"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2.5"
        stroke-linecap="round"
        stroke-linejoin="round"
      >
        <path class="check-path" d="M4.5 12.75l6 6 9-13.5" />
      </svg>
    </span>
  </button>
</template>

<style scoped>
.liquid-action-btn {
  --mx: 50%;
  --my: 50%;
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 36px;
  padding: 0 14px 0 16px;
  border-radius: 9999px;
  border: 1px solid var(--anae-glass-pill-border);
  background:
    radial-gradient(circle at var(--mx) var(--my), rgba(255, 255, 255, 0.22), transparent 64%),
    var(--anae-glass-pill-active);
  color: var(--anae-text-primary);
  font-size: 12.5px;
  font-weight: 600;
  letter-spacing: -0.01em;
  white-space: nowrap;
  box-shadow: var(--anae-glass-rim-top), var(--anae-glass-inner-depth), 0 4px 14px rgba(15, 23, 42, 0.14);
  backdrop-filter: blur(20px) saturate(170%);
  outline: none;
  flex-shrink: 0;
  transition:
    transform 0.24s cubic-bezier(0.2, 0.85, 0.25, 1),
    border-color 0.22s ease,
    box-shadow 0.26s ease,
    color 0.2s ease;
}

.liquid-action-btn.compact {
  height: 32px;
  padding: 0 12px 0 14px;
  gap: 6px;
}

.liquid-action-btn:hover:not(:disabled) {
  border-color: var(--anae-border-strong);
  box-shadow: var(--anae-glass-rim-top), 0 6px 20px rgba(50, 145, 255, 0.2);
}

/* Teenage Engineering K.O. II tactile vermilion COMMIT/RECORD keycap */
:global([data-theme="synth"]) .liquid-action-btn {
  border-color: rgba(154, 41, 12, 0.45);
  background:
    radial-gradient(circle at var(--mx) var(--my), rgba(255, 210, 185, 0.28), transparent 64%),
    linear-gradient(180deg, #f2572b 0%, #db3f16 100%);
  color: #fffaf5;
  box-shadow:
    inset 0 1px 0 rgba(255, 210, 185, 0.42),
    inset 0 -1px 0 rgba(120, 26, 6, 0.35),
    0 2px 0 rgba(26, 29, 33, 0.2),
    0 6px 14px rgba(219, 63, 22, 0.28);
}

:global([data-theme="synth"]) .liquid-action-btn:hover:not(:disabled) {
  border-color: rgba(130, 32, 8, 0.6);
  box-shadow:
    inset 0 1px 0 rgba(255, 220, 200, 0.52),
    0 2px 0 rgba(26, 29, 33, 0.24),
    0 8px 18px rgba(232, 72, 29, 0.36);
}

.liquid-action-btn:active:not(:disabled) {
  transform: scale(0.97);
}

.liquid-action-btn.state-pending {
  border-color: rgba(50, 145, 255, 0.56);
  box-shadow: var(--anae-glass-rim-top), 0 0 22px rgba(50, 145, 255, 0.24);
}

.liquid-action-btn.state-success {
  border-color: rgba(48, 209, 88, 0.56);
  color: var(--anae-accent-play);
  box-shadow: var(--anae-glass-rim-top), 0 0 20px rgba(48, 209, 88, 0.2);
  animation: glass-swell 0.6s cubic-bezier(0.2, 0.85, 0.25, 1);
}

.label-window {
  position: relative;
  display: inline-flex;
  align-items: center;
  box-sizing: content-box;
  margin: -10px;
  padding: 10px;
  overflow: hidden;
  transition: width 0.3s cubic-bezier(0.2, 0.8, 0.2, 1);
  mask-image: linear-gradient(to right, transparent, #000 8px, #000 calc(100% - 8px), transparent);
  -webkit-mask-image: linear-gradient(to right, transparent, #000 8px, #000 calc(100% - 8px), transparent);
}

.label-sizer {
  position: absolute;
  visibility: hidden;
  white-space: nowrap;
  pointer-events: none;
}

.label-chars {
  display: inline-flex;
  white-space: nowrap;
}

.action-char {
  display: inline-block;
}

.action-char.animate {
  animation: glass-letter 0.25s ease-out both;
  animation-delay: calc(var(--char-i, 0) * 10ms);
}

.action-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 15px;
  height: 15px;
  flex-shrink: 0;
}

.icon-svg {
  width: 15px;
  height: 15px;
  flex-shrink: 0;
}

.icon-arrow {
  transition: transform 0.22s cubic-bezier(0.2, 0.85, 0.25, 1);
}

.liquid-action-btn:hover:not(:disabled) .icon-arrow {
  transform: translateX(2px);
}

.icon-spinner {
  animation: glass-spin 0.8s linear infinite;
}

.check-path {
  stroke-dasharray: 26;
  stroke-dashoffset: 26;
  animation: glass-draw 0.42s cubic-bezier(0.65, 0, 0.35, 1) 0.12s forwards;
}

@keyframes glass-letter {
  from {
    opacity: 0;
    filter: blur(10px) brightness(0.4);
  }
}

@keyframes glass-spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes glass-draw {
  to {
    stroke-dashoffset: 0;
  }
}

@keyframes glass-swell {
  0% {
    transform: scale(1);
  }
  40% {
    transform: scale(1.04);
  }
  100% {
    transform: scale(1);
  }
}

@media (prefers-reduced-motion: reduce) {
  .action-char.animate,
  .liquid-action-btn.state-success {
    animation: none;
  }
}
</style>
