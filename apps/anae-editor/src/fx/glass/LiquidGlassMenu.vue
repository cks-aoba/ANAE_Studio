<script setup lang="ts">
/**
 * Unified-Body Morphing Liquid Glass Dropdown Menu & Select.
 *
 * Closely follows `GlassDropdownMenu` / `GlassMenu` from `bilalgursen/liquid-glass`:
 * "A menu of actions that swells out of its button as a single unified body of glass."
 *
 * - Closed state: crisp frosted button (ghost, pill, or circular droplet).
 * - Opening: ONE unified liquid-glass container springs directly from the trigger's exact
 *   bounding box (W0 x H0, pill radius) into the expanded menu sheet (W1 x H1, 20px radius),
 *   using analytic spring physics (`stepSpring`). The trigger blurs out while menu items
 *   focus in from soft optical blur to razor-sharp readability.
 * - Hover: a frosted glass highlight pill glides smoothly beneath the active/hovered item.
 * - Closing: the unified glass container springs seamlessly back into the trigger pill.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { stepSpring } from "./liquidSliderEngine.ts";

export interface LiquidMenuItem {
  readonly id: string;
  readonly label: string;
  readonly sublabel?: string;
  readonly badge?: string;
  readonly icon?: "image" | "audio";
  readonly danger?: boolean;
  readonly disabled?: boolean;
  readonly active?: boolean;
  readonly dividerBefore?: boolean;
  readonly sectionTitle?: string;
}

const props = withDefaults(
  defineProps<{
    label: string;
    items: readonly LiquidMenuItem[];
    variant?: "dropdown" | "select";
    triggerStyle?: "ghost" | "pill" | "circle";
    align?: "left" | "right";
    direction?: "down" | "up";
    showChevron?: boolean;
    disabled?: boolean;
    ariaLabel?: string;
    triggerId?: string;
    minWidth?: number;
    maxHeight?: number;
    fullWidth?: boolean;
  }>(),
  {
    variant: "dropdown",
    align: "left",
    direction: "down",
    showChevron: true,
    disabled: false,
    minWidth: 188,
    maxHeight: 340,
    fullWidth: false,
  },
);

const emit = defineEmits<{
  (e: "select", itemId: string): void;
}>();

const resolvedTriggerStyle = computed<"ghost" | "pill" | "circle">(() => {
  if (props.triggerStyle !== undefined) return props.triggerStyle;
  return props.variant === "select" ? "pill" : "ghost";
});

const rootRef = ref<HTMLDivElement | null>(null);
const anchorRef = ref<HTMLButtonElement | null>(null);
const menuMeasureRef = ref<HTMLDivElement | null>(null);
const morphSheetRef = ref<HTMLDivElement | null>(null);

const isOpen = ref(false);
const isMountedSheet = ref(false);
const morphProgress = ref(0);

// Measured resting trigger & expanded menu dimensions
const triggerW = ref(72);
const triggerH = ref(30);
const menuW = ref(200);
const menuH = ref(160);

// Sliding frosted hover highlight inside the menu
const hoverTop = ref(0);
const hoverHeight = ref(0);
const hoverVisible = ref(false);

const progressSpring = { value: 0, velocity: 0 };
let rafId: number | null = null;
let lastFrameTime = 0;

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);
}

function measureTrigger(): void {
  const anchor = anchorRef.value;
  if (anchor === null) return;
  const w = anchor.offsetWidth;
  const h = anchor.offsetHeight;
  if (w > 0 && h > 0) {
    triggerW.value = Math.round(w);
    triggerH.value = Math.round(h);
  } else {
    const rect = anchor.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      triggerW.value = Math.round(rect.width);
      triggerH.value = Math.round(rect.height);
    }
  }
}

function measureMenu(): void {
  const mirror = menuMeasureRef.value;
  if (mirror === null) return;
  const w = mirror.offsetWidth || mirror.getBoundingClientRect().width;
  const h = mirror.offsetHeight || mirror.getBoundingClientRect().height;
  const minW = props.fullWidth ? triggerW.value : Math.max(props.minWidth, triggerW.value);
  menuW.value = Math.max(minW, Math.ceil(w));
  menuH.value = Math.min(props.maxHeight, Math.max(triggerH.value + 16, Math.ceil(h)));
}

function cancelMorphLoop(): void {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
}

function startMorphLoop(): void {
  if (prefersReducedMotion()) {
    cancelMorphLoop();
    const target = isOpen.value ? 1 : 0;
    progressSpring.value = target;
    progressSpring.velocity = 0;
    morphProgress.value = target;
    if (!isOpen.value) {
      isMountedSheet.value = false;
    }
    return;
  }
  if (rafId !== null) return;
  lastFrameTime = performance.now();
  const tick = (now: number) => {
    const dt = Math.min(0.05, Math.max(0.001, (now - lastFrameTime) / 1000));
    lastFrameTime = now;
    const target = isOpen.value ? 1 : 0;
    // Slightly underdamped spring on open for liquid swell; crisp critically-damped snap on close
    const omega = isOpen.value ? 20 : 25;
    const zeta = isOpen.value ? 0.78 : 0.94;
    const moving = stepSpring(progressSpring, target, omega, zeta, dt);
    morphProgress.value = progressSpring.value;

    if (moving) {
      rafId = requestAnimationFrame(tick);
    } else {
      rafId = null;
      progressSpring.value = target;
      progressSpring.velocity = 0;
      morphProgress.value = target;
      if (!isOpen.value) {
        isMountedSheet.value = false;
        hoverVisible.value = false;
      }
    }
  };
  rafId = requestAnimationFrame(tick);
}

async function openMenu(): Promise<void> {
  if (props.disabled || isOpen.value) return;
  measureTrigger();
  isMountedSheet.value = true;
  await nextTick();
  measureMenu();
  isOpen.value = true;
  startMorphLoop();
  await nextTick();
  syncActiveHighlight();
}

function closeMenu(): void {
  if (!isOpen.value) return;
  isOpen.value = false;
  hoverVisible.value = false;
  startMorphLoop();
}

function toggle(): void {
  if (props.disabled) return;
  if (isOpen.value) {
    closeMenu();
  } else {
    void openMenu();
  }
}

function onChoose(item: LiquidMenuItem): void {
  if (item.disabled) return;
  emit("select", item.id);
  closeMenu();
}

function moveHighlight(target: HTMLElement | null): void {
  const sheet = morphSheetRef.value;
  if (sheet === null || target === null) {
    hoverVisible.value = false;
    return;
  }
  hoverTop.value = target.offsetTop;
  hoverHeight.value = target.offsetHeight;
  hoverVisible.value = true;
}

function syncActiveHighlight(): void {
  const sheet = morphSheetRef.value;
  if (sheet === null) return;
  const activeBtn = sheet.querySelector<HTMLButtonElement>("button.lg-menu-item.active");
  if (activeBtn !== null) {
    moveHighlight(activeBtn);
  } else {
    hoverVisible.value = false;
  }
}

// Live spring-driven geometry for the single unified morph shell
const morphShellStyle = computed(() => {
  const p = morphProgress.value;
  const pc = clamp(p, 0, 1);
  // Subtle organic overshoot allowed on width/height (clamped safely so never negative)
  const w = Math.max(triggerW.value * 0.9, lerp(triggerW.value, menuW.value, p));
  const h = Math.max(triggerH.value * 0.9, lerp(triggerH.value, menuH.value, p));
  const startRadius = Math.min(triggerW.value, triggerH.value) / 2;
  const endRadius = 20;
  const r = lerp(startRadius, endRadius, pc);

  return {
    width: `${w.toFixed(1)}px`,
    height: `${h.toFixed(1)}px`,
    borderRadius: `${r.toFixed(1)}px`,
  };
});

// Trigger label blurs & fades out seamlessly as the glass body swells open
const morphTriggerGhostStyle = computed(() => {
  const p = clamp(morphProgress.value, 0, 1);
  const opacity = clamp(1 - p * 3.1, 0, 1);
  const blur = clamp(p * 2.4, 0, 1) * 7;
  const scale = lerp(1, 0.88, clamp(p * 2.2, 0, 1));
  return {
    opacity: opacity.toFixed(3),
    filter: blur > 0.15 ? `blur(${blur.toFixed(2)}px)` : "none",
    transform: `scale(${scale.toFixed(3)})`,
  };
});

// Menu items pour & sharpen out of optical blur (exact look of bilalgursen/liquid-glass video)
const morphItemsStyle = computed(() => {
  const p = clamp(morphProgress.value, 0, 1);
  const reveal = clamp((p - 0.14) / 0.86, 0, 1);
  const blur = (1 - reveal) * 8.5;
  const shiftY = lerp(props.direction === "up" ? 8 : -8, 0, reveal);
  const scale = lerp(0.95, 1, reveal);
  return {
    opacity: reveal.toFixed(3),
    filter: blur > 0.15 ? `blur(${blur.toFixed(2)}px)` : "none",
    transform: `translateY(${shiftY.toFixed(2)}px) scale(${scale.toFixed(3)})`,
    width: `${menuW.value}px`,
  };
});

watch(
  () => [props.items, props.label] as const,
  async () => {
    await nextTick();
    measureTrigger();
    if (isMountedSheet.value) {
      measureMenu();
      syncActiveHighlight();
    }
  },
  { deep: true },
);

function onDocumentPointerDown(e: PointerEvent): void {
  if (!isOpen.value) return;
  const target = e.target as Node | null;
  if (rootRef.value !== null && target !== null && !rootRef.value.contains(target)) {
    closeMenu();
  }
}

function onDocumentKeyDown(e: KeyboardEvent): void {
  if (isOpen.value && e.key === "Escape") {
    e.preventDefault();
    closeMenu();
  }
}

onMounted(() => {
  measureTrigger();
  document.addEventListener("pointerdown", onDocumentPointerDown);
  document.addEventListener("keydown", onDocumentKeyDown);
});

onBeforeUnmount(() => {
  cancelMorphLoop();
  document.removeEventListener("pointerdown", onDocumentPointerDown);
  document.removeEventListener("keydown", onDocumentKeyDown);
});
</script>

<template>
  <div
    ref="rootRef"
    class="lg-menu-root"
    :class="[
      `variant-${variant}`,
      `style-${resolvedTriggerStyle}`,
      `align-${align}`,
      `dir-${direction}`,
      { open: isOpen, morphing: isMountedSheet, 'full-width': fullWidth },
    ]"
  >
    <!-- Resting trigger button (holds exact layout footprint so neighboring controls never shift) -->
    <button
      :id="triggerId"
      ref="anchorRef"
      type="button"
      class="lg-menu-trigger"
      :class="[
        `style-${resolvedTriggerStyle}`,
        { 'hidden-during-morph': isMountedSheet, 'full-width': fullWidth },
      ]"
      :disabled="disabled"
      :aria-expanded="isOpen"
      :aria-haspopup="variant === 'select' ? 'listbox' : 'menu'"
      :aria-label="ariaLabel ?? label"
      @click="toggle"
    >
      <slot name="icon"></slot>
      <span v-if="resolvedTriggerStyle !== 'circle'" class="lg-trigger-label">{{ label }}</span>
      <svg
        v-if="showChevron && resolvedTriggerStyle !== 'circle'"
        class="lg-chevron"
        viewBox="0 0 14 14"
        fill="none"
        aria-hidden="true"
      >
        <path
          d="M3.5 5.25 7 8.75l3.5-3.5"
          stroke="currentColor"
          stroke-width="1.5"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
    </button>

    <!-- Single Unified Liquid Glass Morphing Body (swells directly out of trigger button) -->
    <div
      v-if="isMountedSheet"
      class="lg-morph-shell"
      :class="[`align-${align}`, `dir-${direction}`, { closing: !isOpen }]"
      :style="morphShellStyle"
      :role="variant === 'select' ? 'listbox' : 'menu'"
    >
      <!-- Specular optical rim overlay -->
      <span class="lg-morph-rim" aria-hidden="true"></span>

      <!-- Dissolving trigger ghost inside the swelling glass -->
      <div
        class="lg-morph-trigger-ghost"
        :class="`style-${resolvedTriggerStyle}`"
        :style="[morphTriggerGhostStyle, { width: `${triggerW}px`, height: `${triggerH}px` }]"
        aria-hidden="true"
      >
        <slot name="icon"></slot>
        <span v-if="resolvedTriggerStyle !== 'circle'" class="lg-trigger-label">{{ label }}</span>
        <svg
          v-if="showChevron && resolvedTriggerStyle !== 'circle'"
          class="lg-chevron"
          viewBox="0 0 14 14"
          fill="none"
        >
          <path
            d="M3.5 5.25 7 8.75l3.5-3.5"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
      </div>

      <!-- Focused menu items layer (scrolls safely if taller than maxHeight) -->
      <div
        ref="morphSheetRef"
        class="lg-morph-items"
        :style="[morphItemsStyle, { maxHeight: `${maxHeight}px` }]"
        @pointerleave="syncActiveHighlight"
      >
        <!-- Gliding frosted liquid highlight pill -->
        <span
          v-if="hoverVisible"
          class="lg-menu-pill"
          :style="{ transform: `translateY(${hoverTop}px)`, height: `${hoverHeight}px` }"
          aria-hidden="true"
        ></span>

        <template v-for="item in items" :key="item.id">
          <div v-if="item.dividerBefore" class="lg-menu-divider" role="separator"></div>
          <div v-if="item.sectionTitle" class="lg-menu-section">{{ item.sectionTitle }}</div>

          <button
            type="button"
            class="lg-menu-item"
            :class="{
              active: item.active,
              disabled: item.disabled,
              danger: item.danger,
              'has-sublabel': Boolean(item.sublabel),
            }"
            :disabled="item.disabled"
            :data-menu-item-id="item.id"
            :role="variant === 'select' ? 'option' : 'menuitem'"
            :aria-selected="variant === 'select' ? Boolean(item.active) : undefined"
            @pointerenter="(e) => !item.disabled && moveHighlight(e.currentTarget as HTMLElement)"
            @click="onChoose(item)"
          >
            <span v-if="item.icon" class="lg-item-icon" :class="`icon-${item.icon}`" aria-hidden="true">
              <svg v-if="item.icon === 'image'" viewBox="0 0 18 18" fill="none">
                <rect x="2.2" y="3.2" width="13.6" height="11.6" rx="2.4" stroke="currentColor" stroke-width="1.4" />
                <circle cx="6.7" cy="7.2" r="1.25" fill="currentColor" />
                <path
                  d="M4 13l3.6-3.6 2.7 2.5 2-1.8 2 2.9"
                  stroke="currentColor"
                  stroke-width="1.4"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              </svg>
              <svg v-else viewBox="0 0 18 18" fill="none">
                <path
                  d="M3 10.5v-3M6 13.5v-9M9 11.8V6.2M12 14.5v-11M15 10.5v-3"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linecap="round"
                />
              </svg>
            </span>

            <span class="lg-item-copy">
              <span class="lg-item-label">{{ item.label }}</span>
              <small v-if="item.sublabel" class="lg-item-sublabel">{{ item.sublabel }}</small>
            </span>

            <span v-if="item.badge" class="lg-item-badge">{{ item.badge }}</span>
            <svg
              v-else-if="item.active"
              class="lg-item-check"
              viewBox="0 0 14 14"
              fill="none"
              aria-hidden="true"
            >
              <path
                d="M3 7.4 5.7 10 11 4.4"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
          </button>
        </template>
      </div>
    </div>

    <!-- Invisible off-flow measurement mirror so target (W1, H1) is pixel-exact before springing -->
    <div
      v-if="isMountedSheet"
      ref="menuMeasureRef"
      class="lg-measure-mirror"
      :style="{ minWidth: fullWidth ? `${triggerW}px` : `${Math.max(minWidth, triggerW)}px` }"
      aria-hidden="true"
    >
      <template v-for="item in items" :key="`m-${item.id}`">
        <div v-if="item.dividerBefore" class="lg-menu-divider"></div>
        <div v-if="item.sectionTitle" class="lg-menu-section">{{ item.sectionTitle }}</div>
        <div class="lg-menu-item" :class="{ 'has-sublabel': Boolean(item.sublabel) }">
          <span v-if="item.icon" class="lg-item-icon"></span>
          <span class="lg-item-copy">
            <span class="lg-item-label">{{ item.label }}</span>
            <small v-if="item.sublabel" class="lg-item-sublabel">{{ item.sublabel }}</small>
          </span>
          <span v-if="item.badge" class="lg-item-badge">{{ item.badge }}</span>
          <span v-else-if="item.active" class="lg-item-check"></span>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.lg-menu-root {
  position: relative;
  display: inline-flex;
  flex: 0 0 auto;
}

.lg-menu-root.morphing {
  z-index: 160;
}

.lg-menu-root.full-width {
  display: flex;
  width: 100%;
}

.lg-menu-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 5px 11px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid transparent;
  background: transparent;
  color: var(--anae-text-secondary);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  transition:
    color 0.16s ease,
    background-color 0.16s ease,
    border-color 0.16s ease,
    box-shadow 0.2s ease,
    transform 0.16s cubic-bezier(0.2, 0.85, 0.25, 1);
}

.lg-menu-trigger.style-pill {
  border-color: var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
  color: var(--anae-text-primary);
  box-shadow: var(--anae-glass-rim-top), 0 2px 8px rgba(0, 0, 0, 0.08);
}

.lg-menu-trigger.style-circle {
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 50%;
  border-color: var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
  color: var(--anae-text-primary);
  box-shadow: var(--anae-glass-rim-top), 0 2px 8px rgba(0, 0, 0, 0.18);
}

.lg-menu-trigger.full-width {
  width: 100%;
  padding: 7px 12px;
  border-radius: var(--anae-radius-sm);
}

.lg-menu-trigger:hover:not(:disabled) {
  color: var(--anae-text-primary);
  background: var(--anae-bg-control-hover);
  border-color: var(--anae-glass-pill-border);
  box-shadow: var(--anae-glass-rim-top), 0 4px 14px rgba(0, 0, 0, 0.1);
}

.lg-menu-trigger.style-circle:hover:not(:disabled) {
  transform: scale(1.04);
}

.lg-menu-trigger.hidden-during-morph {
  opacity: 0;
  pointer-events: none;
}

.lg-trigger-label {
  overflow: hidden;
  text-overflow: ellipsis;
}

.lg-chevron {
  width: 13px;
  height: 13px;
  opacity: 0.72;
  flex-shrink: 0;
}

/* Single Unified Liquid Glass Morph Shell (swells right out of the button!) */
.lg-morph-shell {
  position: absolute;
  z-index: 165;
  overflow: hidden;
  border: 1px solid var(--anae-glass-pill-border);
  background:
    linear-gradient(
      180deg,
      rgba(255, 255, 255, 0.14) 0%,
      rgba(255, 255, 255, 0.02) 38%,
      rgba(255, 255, 255, 0.06) 100%
    ),
    color-mix(in srgb, var(--anae-bg-topbar) 88%, var(--anae-bg-card-solid));
  box-shadow:
    var(--anae-glass-rim-top),
    inset 0 -1px 0 rgba(255, 255, 255, 0.08),
    0 22px 54px rgba(15, 23, 42, 0.24),
    0 6px 16px rgba(15, 23, 42, 0.1);
  backdrop-filter: blur(32px) saturate(210%);
  -webkit-backdrop-filter: blur(32px) saturate(210%);
  will-change: width, height, border-radius;
}

.lg-morph-shell.align-left {
  left: 0;
}

.lg-morph-shell.align-right {
  right: 0;
}

.lg-morph-shell.dir-down {
  top: 0;
}

.lg-morph-shell.dir-up {
  bottom: 0;
}

.lg-morph-shell.closing {
  pointer-events: none;
}

.lg-morph-rim {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  border: 1px solid rgba(255, 255, 255, 0.18);
  mask-image: linear-gradient(180deg, #000 0%, rgba(0, 0, 0, 0.25) 55%, rgba(0, 0, 0, 0.65) 100%);
  -webkit-mask-image: linear-gradient(180deg, #000 0%, rgba(0, 0, 0, 0.25) 55%, rgba(0, 0, 0, 0.65) 100%);
  pointer-events: none;
  z-index: 3;
}

.lg-morph-trigger-ghost {
  position: absolute;
  top: 0;
  left: 0;
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 5px 11px;
  color: var(--anae-text-primary);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  pointer-events: none;
  z-index: 2;
}

.lg-morph-shell.align-right .lg-morph-trigger-ghost {
  left: auto;
  right: 0;
}

.lg-morph-shell.dir-up .lg-morph-trigger-ghost {
  top: auto;
  bottom: 0;
}

.lg-morph-trigger-ghost.style-circle {
  justify-content: center;
  padding: 0;
}

.lg-morph-items {
  position: relative;
  display: flex;
  flex-direction: column;
  padding: 6px;
  overflow-y: auto;
  overflow-x: hidden;
  z-index: 2;
  will-change: opacity, filter, transform;
}

.lg-measure-mirror {
  position: fixed;
  top: -9999px;
  left: -9999px;
  visibility: hidden;
  pointer-events: none;
  display: flex;
  flex-direction: column;
  padding: 6px;
  white-space: nowrap;
}

.lg-menu-pill {
  position: absolute;
  left: 6px;
  right: 6px;
  top: 0;
  z-index: 0;
  border-radius: 13px;
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
  box-shadow: var(--anae-glass-rim-top), 0 4px 12px rgba(15, 23, 42, 0.12);
  pointer-events: none;
  transition: transform 0.22s cubic-bezier(0.2, 0.9, 0.25, 1), height 0.18s ease;
}

.lg-menu-divider {
  height: 1px;
  margin: 4px 8px;
  background: var(--anae-border-subtle);
}

.lg-menu-section {
  padding: 4px 11px 2px;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--anae-text-muted);
}

.lg-menu-item {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 7px 11px;
  border: 0;
  border-radius: 13px;
  background: transparent;
  color: var(--anae-text-primary);
  font-size: 12px;
  font-weight: 500;
  text-align: left;
  white-space: nowrap;
  transition: color 0.14s ease;
}

.lg-menu-item.has-sublabel {
  padding: 8px 10px;
}

.lg-menu-item.active {
  font-weight: 600;
  color: var(--anae-accent-primary);
}

.lg-menu-item.danger {
  color: var(--anae-accent-danger);
}

.lg-menu-item.disabled {
  color: var(--anae-text-muted);
  opacity: 0.62;
  cursor: not-allowed;
}

.lg-item-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 9px;
  flex-shrink: 0;
}

.lg-item-icon.icon-image {
  background: color-mix(in srgb, var(--anae-signal-control) 18%, transparent);
  color: var(--anae-signal-control);
}

.lg-item-icon.icon-audio {
  background: color-mix(in srgb, var(--anae-signal-audio) 18%, transparent);
  color: var(--anae-signal-audio);
}

.lg-item-icon svg {
  width: 15px;
  height: 15px;
}

.lg-item-copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  flex: 1 1 auto;
}

.lg-item-label {
  overflow: hidden;
  text-overflow: ellipsis;
}

.lg-item-sublabel {
  font-size: 10.5px;
  font-weight: 400;
  color: var(--anae-text-muted);
}

.lg-item-badge {
  padding: 1px 7px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-muted);
  font-family: var(--anae-font-mono);
  font-size: 9.5px;
  flex-shrink: 0;
}

.lg-item-check {
  width: 13px;
  height: 13px;
  color: var(--anae-accent-primary);
  flex-shrink: 0;
}
</style>
