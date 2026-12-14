<script setup lang="ts">
/**
 * Liquid Glass Traveling Lens Tabs (WebGL2 + Analytic Spring Physics).
 *
 * Inspired by `GlassTabs` from `bilalgursen/liquid-glass` (MIT License):
 * "The selection travels as a lens that magnifies what it passes."
 *
 * Uses ANAE Studio's shared single-context WebGL2 UBO runtime (`getSharedGlassRuntime`)
 * so zero extra WebGL contexts are allocated regardless of how many tab bars exist.
 * Supports fixed-width tabs (e.g. Draw/Script) OR dynamic per-tab widths with optional
 * count badges (e.g. Events 2, Left/Right/Bottom Dock tabs), smooth dual-spring X & Width
 * morphing, click & drag-scrubbing, keyboard arrow navigation, dark/light themes, and CSS fallback.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  getSharedGlassRuntime,
  stepSpring,
  type LensDrawResult,
  type SharedGlassViewHandle,
} from "./liquidSliderEngine.ts";

export interface LiquidGlassTabOption {
  readonly id: string;
  readonly label: string;
  readonly badge?: string;
}

const props = withDefaults(
  defineProps<{
    modelValue: string;
    options: readonly LiquidGlassTabOption[];
    dark?: boolean;
    ariaLabel?: string | undefined;
    tabWidth?: number | undefined;
    height?: number | undefined;
    compact?: boolean | undefined;
    surfaceHex?: string | undefined;
    maxWidth?: number | undefined;
  }>(),
  {
    dark: false,
    ariaLabel: "Tabs",
    compact: false,
  },
);

const emit = defineEmits<{
  (e: "update:modelValue", id: string): void;
}>();

const PAD = 3;
const MARGIN_X = 18;
const MARGIN_Y = 14;
const UNIT_SCALE = 0.28;

const canvasRef = ref<HTMLCanvasElement | null>(null);
const rootRef = ref<HTMLDivElement | null>(null);
const useFallback = ref(false);
const dragging = ref(false);

const resolvedHeight = computed(() => props.height ?? (props.compact ? 28 : 32));
const fontSize = computed(() => (props.compact ? 11 : 12));

interface TabSlot {
  readonly id: string;
  readonly label: string;
  readonly badge?: string;
  readonly left: number;
  readonly width: number;
  readonly centerX: number;
  readonly labelWidth: number;
  readonly badgeWidth: number;
}

let measureCanvas: HTMLCanvasElement | null = null;
let cachedFontFamily = "";

function getFontFamily(): string {
  if (cachedFontFamily === "" && typeof document !== "undefined") {
    cachedFontFamily = getComputedStyle(document.body).fontFamily || "system-ui, sans-serif";
  }
  return cachedFontFamily || "system-ui, sans-serif";
}

function measureTextWidth(text: string, font: string): number {
  if (typeof document === "undefined") return text.length * 8;
  if (measureCanvas === null) {
    measureCanvas = document.createElement("canvas");
  }
  const ctx = measureCanvas.getContext("2d");
  if (ctx === null) return text.length * 8;
  ctx.font = font;
  return ctx.measureText(text).width;
}

const slots = computed<readonly TabSlot[]>(() => {
  const opts = props.options;
  if (opts.length === 0) return [];

  const labelFont = `600 ${fontSize.value}px ${getFontFamily()}`;
  const badgeFont = `600 9.5px ${getFontFamily()}`;

  // Fixed equal tabWidth mode (e.g. Draw / Script)
  if (props.tabWidth !== undefined) {
    let cursor = PAD;
    return opts.map((opt) => {
      const w = props.tabWidth!;
      const labelW = measureTextWidth(opt.label, labelFont);
      const badgeW = opt.badge !== undefined ? Math.max(16, measureTextWidth(opt.badge, badgeFont) + 10) : 0;
      const slot: TabSlot = {
        id: opt.id,
        label: opt.label,
        ...(opt.badge === undefined ? {} : { badge: opt.badge }),
        left: cursor,
        width: w,
        centerX: MARGIN_X + cursor + w / 2,
        labelWidth: labelW,
        badgeWidth: badgeW,
      };
      cursor += w;
      return slot;
    });
  }

  // Dynamic per-tab sizing based on actual label + optional badge width
  const rawPadX = props.compact ? 11 : 16;
  const rawWidths = opts.map((opt) => {
    const labelW = measureTextWidth(opt.label, labelFont);
    const badgeW = opt.badge !== undefined ? Math.max(16, measureTextWidth(opt.badge, badgeFont) + 9) : 0;
    const gap = badgeW > 0 ? 5 : 0;
    return {
      labelW,
      badgeW,
      contentW: labelW + gap + badgeW,
      width: Math.ceil(labelW + gap + badgeW + rawPadX * 2),
    };
  });

  // Gently tighten padding if maxWidth is constrained (so English 4-tab bars never clip in narrow docks)
  const totalRaw = rawWidths.reduce((sum, item) => sum + item.width, PAD * 2);
  let padX = rawPadX;
  if (props.maxWidth !== undefined && props.maxWidth > 80 && totalRaw > props.maxWidth) {
    const totalContent = rawWidths.reduce((sum, item) => sum + item.contentW, 0);
    const availForPads = Math.max(opts.length * 8, props.maxWidth - PAD * 2 - totalContent);
    padX = Math.max(4.5, availForPads / (opts.length * 2));
  }

  let cursor = PAD;
  return opts.map((opt, idx) => {
    const item = rawWidths[idx]!;
    const w = Math.max(props.compact ? 38 : 48, Math.round(item.contentW + padX * 2));
    const slot: TabSlot = {
      id: opt.id,
      label: opt.label,
      ...(opt.badge === undefined ? {} : { badge: opt.badge }),
      left: cursor,
      width: w,
      centerX: MARGIN_X + cursor + w / 2,
      labelWidth: item.labelW,
      badgeWidth: item.badgeW,
    };
    cursor += w;
    return slot;
  });
});

const trackWidth = computed(() => {
  const list = slots.value;
  if (list.length === 0) return PAD * 2 + 64;
  const last = list[list.length - 1]!;
  return last.left + last.width + PAD;
});

const canvasWidth = computed(() => trackWidth.value + MARGIN_X * 2);
const canvasHeight = computed(() => resolvedHeight.value + MARGIN_Y * 2);

const activeIndex = computed(() => {
  const idx = props.options.findIndex((o) => o.id === props.modelValue);
  return idx >= 0 ? idx : 0;
});

const activeSlot = computed<TabSlot | undefined>(() => slots.value[activeIndex.value] ?? slots.value[0]);

const xSpring = { value: activeSlot.value?.centerX ?? MARGIN_X + 32, velocity: 0 };
const wSpring = { value: activeSlot.value?.width ?? 64, velocity: 0 };
const pressSpring = { value: 0, velocity: 0 };
let targetX = xSpring.value;
let targetW = wSpring.value;
let isPointerDown = false;
let dragStarted = false;
let pointerStartX = 0;
let travelBoost = 0;
let glassHandle: SharedGlassViewHandle | null = null;

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function clientXToLocal(el: HTMLDivElement, clientX: number): number {
  const rect = el.getBoundingClientRect();
  const scale = rect.width > 0 && el.offsetWidth > 0 ? rect.width / el.offsetWidth : 1;
  return (clientX - rect.left) / scale;
}

function clientXToIndex(clientX: number): number {
  const el = rootRef.value;
  const list = slots.value;
  if (el === null || list.length === 0) return activeIndex.value;
  const rel = clientXToLocal(el, clientX);
  for (let i = 0; i < list.length; i += 1) {
    const slot = list[i]!;
    if (rel <= slot.left + slot.width) return i;
  }
  return list.length - 1;
}

function clientXToTrackX(clientX: number): number {
  const el = rootRef.value;
  const list = slots.value;
  if (el === null || list.length === 0) return targetX;
  const minX = list[0]!.centerX;
  const maxX = list[list.length - 1]!.centerX;
  return clamp(MARGIN_X + clientXToLocal(el, clientX), minX, maxX);
}

function selectByIndex(idx: number, withTravelKick = true): void {
  const slot = slots.value[idx];
  if (slot === undefined) return;
  targetX = slot.centerX;
  targetW = slot.width;
  if (withTravelKick && slot.id !== props.modelValue) {
    travelBoost = 1;
  }
  if (slot.id !== props.modelValue) {
    emit("update:modelValue", slot.id);
  }
  glassHandle?.invalidate();
}

function onPointerDown(e: PointerEvent): void {
  if (e.button !== 0 && e.pointerType === "mouse") return;
  const el = rootRef.value;
  if (el === null) return;
  el.setPointerCapture(e.pointerId);
  isPointerDown = true;
  dragStarted = false;
  dragging.value = true;
  pointerStartX = e.clientX;
  const clickedIdx = clientXToIndex(e.clientX);
  if (clickedIdx !== activeIndex.value) {
    selectByIndex(clickedIdx, true);
  }
  glassHandle?.invalidate();
}

function onPointerMove(e: PointerEvent): void {
  if (!isPointerDown) return;
  if (Math.abs(e.clientX - pointerStartX) > 4) {
    dragStarted = true;
  }
  if (dragStarted) {
    targetX = clientXToTrackX(e.clientX);
    const hoveredIdx = clientXToIndex(e.clientX);
    const slot = slots.value[hoveredIdx];
    if (slot !== undefined) {
      targetW = slot.width;
      if (slot.id !== props.modelValue) {
        emit("update:modelValue", slot.id);
      }
    }
    glassHandle?.invalidate();
  }
}

function finishPointer(e: PointerEvent): void {
  if (!isPointerDown) return;
  isPointerDown = false;
  dragging.value = false;
  const idx = clientXToIndex(e.clientX);
  selectByIndex(idx, false);
  const slot = slots.value[idx];
  if (slot !== undefined) {
    targetX = slot.centerX;
    targetW = slot.width;
  }
  dragStarted = false;
  glassHandle?.invalidate();
}

function onKeyDown(e: KeyboardEvent): void {
  const count = slots.value.length;
  if (count === 0) return;
  if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
    e.preventDefault();
    selectByIndex(Math.max(0, activeIndex.value - 1), true);
  } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
    e.preventDefault();
    selectByIndex(Math.min(count - 1, activeIndex.value + 1), true);
  }
}

function drawSlotContent(
  ctx: CanvasRenderingContext2D,
  slot: TabSlot,
  centerY: number,
  textColor: string,
  dark: boolean,
): void {
  const labelFont = `600 ${fontSize.value}px ${getFontFamily()}`;
  const badgeFont = `600 9.5px ${getFontFamily()}`;
  const hasBadge = slot.badge !== undefined;
  const gap = hasBadge ? 5 : 0;
  const totalW = slot.labelWidth + gap + slot.badgeWidth;
  const startX = slot.centerX - totalW / 2;

  ctx.save();
  ctx.font = labelFont;
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillStyle = textColor;
  ctx.fillText(slot.label, startX, centerY + 0.5);

  if (hasBadge) {
    const bx = startX + slot.labelWidth + gap;
    const bh = 15;
    const by = centerY - bh / 2;
    ctx.beginPath();
    ctx.roundRect(bx, by, slot.badgeWidth, bh, bh / 2);
    ctx.fillStyle = dark ? "rgba(255, 255, 255, 0.09)" : "rgba(15, 23, 42, 0.08)";
    ctx.fill();
    ctx.font = badgeFont;
    ctx.textAlign = "center";
    ctx.fillStyle = dark ? "#b5bac9" : "#4b5160";
    ctx.fillText(slot.badge!, bx + slot.badgeWidth / 2, centerY + 0.5);
  }
  ctx.restore();
}

function buildSpec() {
  return {
    width: canvasWidth.value,
    height: canvasHeight.value,
    unit: UNIT_SCALE,
    step(dt: number, reducedMotion: boolean): boolean {
      const dist = Math.abs(targetX - xSpring.value) + Math.abs(targetW - wSpring.value);
      if (dist < 4 && !isPointerDown) {
        travelBoost = Math.max(0, travelBoost - dt * 5.2);
      } else if (dist >= 4) {
        travelBoost = Math.min(1, travelBoost + dt * 9);
      }
      const pressTarget = isPointerDown ? 1 : travelBoost > 0.08 ? 0.92 : 0;

      if (reducedMotion) {
        xSpring.value = targetX;
        xSpring.velocity = 0;
        wSpring.value = targetW;
        wSpring.velocity = 0;
        pressSpring.value = 0;
        pressSpring.velocity = 0;
        travelBoost = 0;
        return false;
      }

      const xMoving = stepSpring(xSpring, targetX, isPointerDown ? 30 : 20, isPointerDown ? 0.92 : 0.76, dt);
      const wMoving = stepSpring(wSpring, targetW, 22, 0.82, dt);
      const pMoving = stepSpring(pressSpring, pressTarget, 17, 0.72, dt);
      return xMoving || wMoving || pMoving || travelBoost > 0.004;
    },
    draw(bg: CanvasRenderingContext2D, fg: CanvasRenderingContext2D): LensDrawResult {
      const tw = trackWidth.value;
      const th = resolvedHeight.value;
      const dark = props.dark;
      const pillH = th - PAD * 2;
      const centerY = MARGIN_Y + th / 2;

      // 1) Draw recessed pill well on background texture
      bg.save();
      bg.beginPath();
      bg.roundRect(MARGIN_X, MARGIN_Y, tw, th, th / 2);
      bg.fillStyle = dark ? "rgba(255, 255, 255, 0.065)" : "rgba(15, 23, 42, 0.065)";
      bg.fill();
      bg.lineWidth = 1;
      bg.strokeStyle = dark ? "rgba(255, 255, 255, 0.09)" : "rgba(15, 23, 42, 0.085)";
      bg.stroke();
      bg.restore();

      // 2) Draw all tab labels + badges onto bg (magnified & refracted cleanly as clear lens passes!)
      const mutedColor = dark ? "#8e94a4" : "#646b7a";
      const activeColor = dark ? "#f5f6fa" : "#111318";

      for (const slot of slots.value) {
        const proximity = clamp(1 - Math.abs(xSpring.value - slot.centerX) / Math.max(24, slot.width * 0.65), 0, 1);
        drawSlotContent(bg, slot, centerY, proximity > 0.5 ? activeColor : mutedColor, dark);
      }

      // 3) Draw crisp active resting label onto fg (hidden automatically inside lens while traveling!)
      const active = activeSlot.value;
      if (active !== undefined) {
        drawSlotContent(fg, active, centerY, activeColor, dark);
      }

      // 4) Optical glass lens parameters (smooth morph between frosted resting tab & clear magnifying traveling lens)
      const p = clamp(pressSpring.value, 0, 1.12);
      const pc = clamp(pressSpring.value, 0, 1);
      const frost = clamp(1 - pc * 0.96, 0.04, 1);
      const clear = 1 - frost;

      const restW = wSpring.value;
      const restH = pillH;
      const heldW = restW + (props.compact ? 8 : 10);
      const heldH = pillH + (props.compact ? 6 : 7);

      const hx = lerp(restW / 2, heldW / 2, p) / UNIT_SCALE;
      const hy = lerp(restH / 2, heldH / 2, p) / UNIT_SCALE;
      const velStretch = clamp(Math.abs(xSpring.velocity) / 1400, 0, 0.14);

      const defaultSurface = dark ? "#13151b" : "#eceff5";

      return {
        x: xSpring.value / UNIT_SCALE,
        y: centerY / UNIT_SCALE,
        hx,
        hy,
        radius: Math.min(hy - 1, hx - 1),
        bevel: Math.max(lerp(hy * 0.42, hy * 0.88, pc), 4),
        refract: lerp(4, 28, pc) * lerp(0.12, 1, clear),
        mag: lerp(0, 0.24, pc),
        disp: 0.16 * clear,
        blurCenter: lerp(0.2, 2.2, frost),
        blurEdge: lerp(1.6, 2.6, frost),
        frost,
        rim: lerp(0.28, 0.65, clear),
        caustic: 0.07 * clear,
        inner: lerp(0.04, 0.1, clear),
        topRefl: lerp(0.14, 0.34, clear),
        shadowOpacity: dark ? lerp(0.18, 0.24, pc) : lerp(0.09, 0.15, pc),
        shadowSoftness: lerp(14, 28, pc),
        shadowOffset: lerp(6, 16, pc),
        stretchX: 1 + velStretch,
        stretchY: 1 - velStretch * 0.42,
        shiftX: 0,
        surfaceHex: props.surfaceHex ?? defaultSurface,
        frostCenterHex: dark ? "#2f3340" : "#ffffff",
        frostEdgeHex: dark ? "#222530" : "#eef0f5",
        fgHide: 1,
      };
    },
  };
}

function remountCanvas(): void {
  glassHandle?.dispose();
  glassHandle = null;
  const runtime = getSharedGlassRuntime();
  const canvas = canvasRef.value;
  if (!runtime.supported || canvas === null) {
    useFallback.value = true;
    return;
  }
  useFallback.value = false;
  const active = activeSlot.value;
  if (active !== undefined) {
    targetX = active.centerX;
    targetW = active.width;
    xSpring.value = active.centerX;
    wSpring.value = active.width;
  }
  glassHandle = runtime.mount(canvas, buildSpec);
}

watch(
  () => [props.modelValue, props.dark, props.surfaceHex] as const,
  () => {
    const active = activeSlot.value;
    if (active === undefined) return;
    if (Math.abs(active.centerX - targetX) > 1 && !isPointerDown) {
      travelBoost = 1;
    }
    targetX = active.centerX;
    targetW = active.width;
    glassHandle?.invalidate();
  },
);

watch(
  () => [canvasWidth.value, canvasHeight.value] as const,
  () => {
    if (glassHandle !== null) {
      remountCanvas();
    }
  },
);

watch(
  () => props.options.map((o) => `${o.id}:${o.label}:${o.badge ?? ""}`).join("|"),
  () => {
    const active = activeSlot.value;
    if (active !== undefined) {
      targetX = active.centerX;
      targetW = active.width;
    }
    glassHandle?.invalidate();
  },
);

onMounted(() => {
  remountCanvas();
});

onBeforeUnmount(() => {
  glassHandle?.dispose();
  glassHandle = null;
});
</script>

<template>
  <div
    ref="rootRef"
    class="liquid-glass-tabs"
    :class="{ dragging, fallback: useFallback, compact }"
    role="tablist"
    :aria-label="ariaLabel"
    tabindex="0"
    :style="{ width: `${trackWidth}px`, height: `${resolvedHeight}px` }"
    @pointerdown="onPointerDown"
    @pointermove="onPointerMove"
    @pointerup="finishPointer"
    @pointercancel="finishPointer"
    @keydown="onKeyDown"
  >
    <canvas
      v-if="!useFallback"
      ref="canvasRef"
      class="liquid-tabs-canvas"
      :style="{
        width: `${canvasWidth}px`,
        height: `${canvasHeight}px`,
        left: `${-MARGIN_X}px`,
        top: `${-MARGIN_Y}px`,
      }"
      aria-hidden="true"
    ></canvas>

    <!-- Accessible tab buttons (transparent hit-targets over WebGL2 canvas, styled in CSS fallback) -->
    <div class="liquid-tabs-overlay" :class="{ visible: useFallback }">
      <span
        v-if="useFallback && activeSlot"
        class="fallback-pill"
        :style="{
          width: `${activeSlot.width}px`,
          transform: `translateX(${activeSlot.left - PAD}px)`,
        }"
        aria-hidden="true"
      ></span>
      <button
        v-for="(slot, idx) in slots"
        :key="slot.id"
        type="button"
        role="tab"
        class="liquid-tab-hit"
        :class="{ active: slot.id === modelValue }"
        :aria-selected="slot.id === modelValue"
        :data-tab-id="slot.id"
        :data-canvas-mode="slot.id"
        :style="{ width: `${slot.width}px`, fontSize: `${fontSize}px` }"
        @click="selectByIndex(idx, true)"
      >
        <span>{{ slot.label }}</span>
        <span v-if="slot.badge" class="fallback-badge">{{ slot.badge }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.liquid-glass-tabs {
  position: relative;
  display: inline-flex;
  align-items: center;
  flex: 0 0 auto;
  border-radius: var(--anae-radius-pill);
  cursor: pointer;
  user-select: none;
  touch-action: none;
  outline: none;
}

.liquid-glass-tabs.dragging {
  cursor: grabbing;
}

.liquid-glass-tabs:focus-visible {
  box-shadow: 0 0 0 2px var(--anae-accent-primary);
}

.liquid-tabs-canvas {
  position: absolute;
  pointer-events: none;
  z-index: 1;
}

.liquid-tabs-overlay {
  position: relative;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  width: 100%;
  height: 100%;
  padding: 3px;
  border-radius: var(--anae-radius-pill);
}

.liquid-tabs-overlay.visible {
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-well);
}

.fallback-pill {
  position: absolute;
  top: 3px;
  bottom: 3px;
  left: 3px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
  box-shadow: var(--anae-glass-rim-top), 0 3px 10px rgba(0, 0, 0, 0.22);
  transition:
    transform 0.28s cubic-bezier(0.2, 0.85, 0.25, 1),
    width 0.28s cubic-bezier(0.2, 0.85, 0.25, 1);
  pointer-events: none;
}

.liquid-tab-hit {
  position: relative;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 100%;
  padding: 0;
  border: 0;
  border-radius: var(--anae-radius-pill);
  background: transparent;
  font-weight: 600;
  color: transparent;
  cursor: inherit;
  white-space: nowrap;
  pointer-events: auto;
}

.liquid-tabs-overlay.visible .liquid-tab-hit {
  color: var(--anae-text-muted);
}

.liquid-tabs-overlay.visible .liquid-tab-hit.active {
  color: var(--anae-text-primary);
}

.fallback-badge {
  padding: 0 5px;
  border-radius: var(--anae-radius-pill);
  background: var(--anae-bg-control);
  font-size: 9.5px;
  font-family: var(--anae-font-mono);
}
</style>
