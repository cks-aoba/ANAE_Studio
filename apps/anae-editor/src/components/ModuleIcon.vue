<script lang="ts">
let nextIconUid = 0;
</script>

<script setup lang="ts">
import { computed } from "vue";

const props = withDefaults(
  defineProps<{
    moduleId: string;
    size?: "sm" | "md";
  }>(),
  {
    size: "md",
  },
);

const gradId = `mico-${++nextIconUid}`;
const gradUrl = `url(#${gradId})`;

const normalized = computed(() => {
  if (props.moduleId.startsWith("anae.subgraph.")) return "subgraph";
  return props.moduleId;
});
</script>

<template>
  <svg
    class="module-glyph"
    :class="`size-${size}`"
    viewBox="0 0 28 18"
    fill="none"
    aria-hidden="true"
  >
    <defs>
      <linearGradient :id="gradId" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="currentColor" stop-opacity="0.52" />
        <stop offset="58%" stop-color="currentColor" stop-opacity="0.18" />
        <stop offset="100%" stop-color="currentColor" stop-opacity="0.02" />
      </linearGradient>
    </defs>

    <!-- Faint micro-scope floor baseline -->
    <line x1="2" y1="15" x2="26" y2="15" stroke="currentColor" stroke-opacity="0.16" stroke-width="0.75" />

    <!-- Sine oscillator -->
    <template v-if="normalized === 'anae.sine'">
      <path d="M2 9 C5.2 2.2, 8.8 2.2, 14 9 C19.2 15.8, 22.8 15.8, 26 9 L26 15.5 L2 15.5 Z" :fill="gradUrl" />
      <path d="M2 9 C5.2 2.2, 8.8 2.2, 14 9 C19.2 15.8, 22.8 15.8, 26 9" class="glyph-stroke" />
    </template>

    <!-- Triangle oscillator -->
    <template v-else-if="normalized === 'anae.triangle'">
      <path d="M2 9.5 L7.5 3 L14 9.5 L20.5 14.8 L26 9.5 L26 15.5 L2 15.5 Z" :fill="gradUrl" />
      <path d="M2 9.5 L7.5 3 L14 9.5 L20.5 14.8 L26 9.5" class="glyph-stroke" />
    </template>

    <!-- Square oscillator -->
    <template v-else-if="normalized === 'anae.square'">
      <path d="M2 14.5 H6.5 V3.5 H14 V14.5 H21.5 V3.5 H26 L26 15.5 L2 15.5 Z" :fill="gradUrl" />
      <path d="M2 14.5 H6.5 V3.5 H14 V14.5 H21.5 V3.5 H26" class="glyph-stroke" />
    </template>

    <!-- Sawtooth oscillator -->
    <template v-else-if="normalized === 'anae.sawtooth'">
      <path d="M2 14.5 L11 3.5 V14.5 L20 3.5 V14.5 L26 7.5 L26 15.5 L2 15.5 Z" :fill="gradUrl" />
      <path d="M2 14.5 L11 3.5 V14.5 L20 3.5 V14.5 L26 7.5" class="glyph-stroke" />
    </template>

    <!-- FM oscillator -->
    <template v-else-if="normalized === 'anae.fm'">
      <path
        d="M2 9 C3 3.2, 4.3 3.2, 5.4 9 C6.5 14.5, 7.8 14.5, 9 9 C11.2 2.8, 13.8 2.8, 16 9 C17.6 14.5, 19.2 14.5, 20.6 9 C21.8 3.2, 23 3.2, 24 9 C24.8 12.5, 25.4 12.5, 26 9 L26 15.5 L2 15.5 Z"
        :fill="gradUrl"
      />
      <path
        d="M2 9 C3 3.2, 4.3 3.2, 5.4 9 C6.5 14.5, 7.8 14.5, 9 9 C11.2 2.8, 13.8 2.8, 16 9 C17.6 14.5, 19.2 14.5, 20.6 9 C21.8 3.2, 23 3.2, 24 9 C24.8 12.5, 25.4 12.5, 26 9"
        class="glyph-stroke thin"
      />
    </template>

    <!-- White noise -->
    <template v-else-if="normalized === 'anae.white-noise'">
      <path d="M3.5 5.5 L7 3 L10.5 5 L14 2.5 L17.5 5.2 L21 3 L24.5 5.5 L24.5 15 L3.5 15 Z" :fill="gradUrl" opacity="0.65" />
      <path
        d="M3.5 6v6.5 M7 3.2v11.3 M10.5 5v8.2 M14 2.6v12.2 M17.5 5.2v7.8 M21 3.2v11.3 M24.5 6v6.5"
        class="glyph-stroke"
      />
    </template>

    <!-- Pink noise (1/f slope) -->
    <template v-else-if="normalized === 'anae.pink-noise'">
      <path d="M3.5 2.8 L24.5 11.8 L24.5 15 L3.5 15 Z" :fill="gradUrl" />
      <path
        d="M3.5 3v12 M7 4.4v10.6 M10.5 6v9 M14 7.5v7.5 M17.5 9v6 M21 10.5v4.5 M24.5 11.8v3.2"
        class="glyph-stroke"
      />
    </template>

    <!-- Noise burst -->
    <template v-else-if="normalized === 'anae.noise-burst'">
      <path d="M2.5 15 L5.2 2.8 L8 12.5 L11 5.5 L14 12 L17.5 8.5 L21 12.8 L25.5 15 Z" :fill="gradUrl" />
      <path d="M2.5 15 L5.2 2.8 L8 12.5 L11 5.5 L14 12 L17.5 8.5 L21 12.8 L25.5 15" class="glyph-stroke" />
    </template>

    <!-- Sample player -->
    <template v-else-if="normalized === 'anae.sample-player'">
      <path d="M3.5 7 L7 5 L10.5 2.8 L14 5.5 L17.5 3.4 L21 5.6 L24.5 7.5 L24.5 11.2 L21 12.8 L17.5 14.8 L14 12.8 L10.5 15.2 L7 13.2 L3.5 11.2 Z" :fill="gradUrl" opacity="0.7" />
      <path
        d="M3.5 7.2v3.6 M7 5v8 M10.5 2.8v12.4 M14 5.4v7.2 M17.5 3.4v11.2 M21 5.6v6.8 M24.5 7.4v3.2"
        class="glyph-stroke"
      />
    </template>

    <!-- Lowpass filter -->
    <template v-else-if="normalized === 'anae.lowpass'">
      <path d="M2 5.2 H11.5 C15.8 5.2, 17.8 7.8, 25.5 15 L2 15 Z" :fill="gradUrl" />
      <line x1="14.5" y1="2.5" x2="14.5" y2="15" stroke="currentColor" stroke-opacity="0.34" stroke-width="0.9" stroke-dasharray="1.8 1.6" />
      <path d="M2 5.2 H11.5 C15.8 5.2, 17.8 7.8, 25.5 15" class="glyph-stroke" />
      <circle cx="14.5" cy="5.8" r="1.45" class="glyph-dot" />
    </template>

    <!-- Highpass filter -->
    <template v-else-if="normalized === 'anae.highpass'">
      <path d="M2.5 15 C10.2 7.8, 12.2 5.2, 16.5 5.2 H26 L26 15 Z" :fill="gradUrl" />
      <line x1="13.5" y1="2.5" x2="13.5" y2="15" stroke="currentColor" stroke-opacity="0.34" stroke-width="0.9" stroke-dasharray="1.8 1.6" />
      <path d="M2.5 15 C10.2 7.8, 12.2 5.2, 16.5 5.2 H26" class="glyph-stroke" />
      <circle cx="13.5" cy="5.8" r="1.45" class="glyph-dot" />
    </template>

    <!-- Bandpass filter -->
    <template v-else-if="normalized === 'anae.bandpass'">
      <path d="M2 15 C7.5 15, 10 3.2, 14 3.2 C18 3.2, 20.5 15, 26 15 Z" :fill="gradUrl" />
      <path d="M2 15 C7.5 15, 10 3.2, 14 3.2 C18 3.2, 20.5 15, 26 15" class="glyph-stroke" />
      <circle cx="14" cy="3.5" r="1.45" class="glyph-dot" />
    </template>

    <!-- Notch filter -->
    <template v-else-if="normalized === 'anae.notch'">
      <path d="M2 5 H9 C11.4 5, 12.4 14.5, 14 14.5 C15.6 14.5, 16.6 5, 19 5 H26 L26 15 L2 15 Z" :fill="gradUrl" />
      <path d="M2 5 H9 C11.4 5, 12.4 14.5, 14 14.5 C15.6 14.5, 16.6 5, 19 5 H26" class="glyph-stroke" />
    </template>

    <!-- Parametric EQ -->
    <template v-else-if="normalized === 'anae.parametric-eq'">
      <path d="M2 10.5 C7 10.5, 10 3.6, 14 3.6 C18 3.6, 21 10.5, 26 10.5 L26 15 L2 15 Z" :fill="gradUrl" />
      <line x1="2" y1="10.5" x2="26" y2="10.5" stroke="currentColor" stroke-opacity="0.28" stroke-width="0.9" />
      <path d="M2 10.5 C7 10.5, 10 3.6, 14 3.6 C18 3.6, 21 10.5, 26 10.5" class="glyph-stroke" />
      <circle cx="14" cy="3.8" r="1.65" class="glyph-dot" />
    </template>

    <!-- Modal resonator -->
    <template v-else-if="normalized === 'anae.modal-resonator'">
      <path d="M6.5 3.4 L13.5 5.8 L20.5 8.8 L20.5 15 L6.5 15 Z" :fill="gradUrl" opacity="0.72" />
      <path d="M6.5 15 V3.4 M13.5 15 V5.8 M20.5 15 V8.8" class="glyph-stroke" />
      <circle cx="6.5" cy="3.4" r="1.45" class="glyph-dot" />
      <circle cx="13.5" cy="5.8" r="1.35" class="glyph-dot" />
      <circle cx="20.5" cy="8.8" r="1.25" class="glyph-dot" />
    </template>

    <!-- Hard-clip distortion -->
    <template v-else-if="normalized === 'anae.distortion'">
      <path d="M2.5 14.5 H9 L19 3.5 H25.5 L25.5 15 L2.5 15 Z" :fill="gradUrl" />
      <line x1="2.5" y1="14.5" x2="25.5" y2="3" stroke="currentColor" stroke-opacity="0.24" stroke-width="0.9" stroke-dasharray="1.8 1.6" />
      <path d="M2.5 14.5 H9 L19 3.5 H25.5" class="glyph-stroke" />
    </template>

    <!-- Soft saturation -->
    <template v-else-if="normalized === 'anae.saturation'">
      <path d="M2.5 14.5 C10 14.5, 11.2 3.5, 25.5 3.5 L25.5 15 L2.5 15 Z" :fill="gradUrl" />
      <line x1="2.5" y1="14.5" x2="25.5" y2="3" stroke="currentColor" stroke-opacity="0.24" stroke-width="0.9" stroke-dasharray="1.8 1.6" />
      <path d="M2.5 14.5 C10 14.5, 11.2 3.5, 25.5 3.5" class="glyph-stroke" />
    </template>

    <!-- Delay -->
    <template v-else-if="normalized === 'anae.delay'">
      <path d="M5 3 L11 6 L17 9 L23 11.6 L23 15 L5 15 Z" :fill="gradUrl" opacity="0.72" />
      <path d="M5 15 V3 M11 15 V6 M17 15 V9 M23 15 V11.6" class="glyph-stroke" />
      <circle cx="11" cy="6" r="1.4" class="glyph-dot" />
    </template>

    <!-- Reverb -->
    <template v-else-if="normalized === 'anae.reverb'">
      <path d="M3 15 L6.2 3.2 C11 4.8, 16.5 11.4, 25.2 15 Z" :fill="gradUrl" />
      <path d="M3 15 L6.2 3.2 C11 4.8, 16.5 11.4, 25.2 15" class="glyph-stroke" />
      <circle cx="6.2" cy="3.4" r="1.4" class="glyph-dot" />
    </template>

    <!-- Compressor -->
    <template v-else-if="normalized === 'anae.compressor'">
      <path d="M3 15 L13.5 7.6 L25 5.2 L25 15 Z" :fill="gradUrl" />
      <line x1="3" y1="15" x2="25" y2="2.8" stroke="currentColor" stroke-opacity="0.24" stroke-width="0.9" stroke-dasharray="1.8 1.6" />
      <path d="M3 15 L13.5 7.6 L25 5.2" class="glyph-stroke" />
      <circle cx="13.5" cy="7.6" r="1.5" class="glyph-dot" />
    </template>

    <!-- Limiter -->
    <template v-else-if="normalized === 'anae.limiter'">
      <path d="M3 15 L13.5 4.8 H25 L25 15 Z" :fill="gradUrl" />
      <line x1="3" y1="4.8" x2="25" y2="4.8" stroke="currentColor" stroke-opacity="0.34" stroke-width="0.9" stroke-dasharray="1.8 1.6" />
      <path d="M3 15 L13.5 4.8 H25" class="glyph-stroke" />
      <circle cx="13.5" cy="4.8" r="1.45" class="glyph-dot" />
    </template>

    <!-- Gain -->
    <template v-else-if="normalized === 'anae.gain'">
      <path d="M3.5 14.5 L24 3.5 V14.5 Z" :fill="gradUrl" />
      <path d="M3.5 14.5 L24 3.5" class="glyph-stroke" />
      <circle cx="24" cy="3.5" r="1.5" class="glyph-dot" />
    </template>

    <!-- Stereo Pan -->
    <template v-else-if="normalized === 'anae.pan'">
      <path d="M14 14 L14 4.8 A9.2 9.2 0 0 1 19.6 6.8 Z" :fill="gradUrl" />
      <path d="M4.8 14 A9.2 9.2 0 0 1 23.2 14" stroke="currentColor" stroke-opacity="0.45" stroke-width="1.35" stroke-linecap="round" />
      <path d="M14 14 L19.4 6.8" class="glyph-stroke" />
      <circle cx="19.4" cy="6.8" r="1.45" class="glyph-dot" />
    </template>

    <!-- Mixer -->
    <template v-else-if="normalized === 'anae.mixer'">
      <rect x="4" y="5" width="3.8" height="10" rx="1" :fill="gradUrl" />
      <rect x="10" y="3.2" width="3.8" height="11.8" rx="1" :fill="gradUrl" />
      <rect x="16" y="7" width="3.8" height="8" rx="1" :fill="gradUrl" />
      <rect x="22" y="9.5" width="3.2" height="5.5" rx="1" fill="currentColor" fill-opacity="0.16" />
      <path d="M4.6 5.2 H7.2 M10.6 3.4 H13.2 M16.6 7.2 H19.2" class="glyph-stroke" />
    </template>

    <!-- LFO (Serum-style smooth bell modulation curve) -->
    <template v-else-if="normalized === 'anae.lfo'">
      <path d="M2 14.8 C7.5 14.8, 9.5 3, 14 3 C18.5 3, 20.5 14.8, 26 14.8 Z" :fill="gradUrl" />
      <path d="M2 14.8 C7.5 14.8, 9.5 3, 14 3 C18.5 3, 20.5 14.8, 26 14.8" class="glyph-stroke" />
      <circle cx="14" cy="3.2" r="1.55" class="glyph-dot" />
    </template>

    <!-- Gate (ADSR / step window) -->
    <template v-else-if="normalized === 'anae.gate'">
      <path d="M2 14.8 H7 L9.5 3.6 H18.5 L21 14.8 H26 Z" :fill="gradUrl" />
      <path d="M2 14.8 H7 L9.5 3.6 H18.5 L21 14.8 H26" class="glyph-stroke" />
    </template>

    <!-- Event source -->
    <template v-else-if="normalized === 'anae.event-source'">
      <rect x="5" y="4.5" width="3.4" height="10.5" rx="1" :fill="gradUrl" />
      <rect x="12.3" y="4.5" width="3.4" height="10.5" rx="1" :fill="gradUrl" />
      <rect x="19.6" y="4.5" width="3.4" height="10.5" rx="1" :fill="gradUrl" />
      <path d="M6.7 15 V4.6 M14 15 V4.6 M21.3 15 V4.6" class="glyph-stroke" />
      <circle cx="6.7" cy="4.4" r="1.45" class="glyph-dot" />
      <circle cx="14" cy="4.4" r="1.45" class="glyph-dot" />
      <circle cx="21.3" cy="4.4" r="1.45" class="glyph-dot" />
    </template>

    <!-- Subgraph -->
    <template v-else-if="normalized === 'subgraph'">
      <rect x="2.5" y="2.8" width="23" height="12.4" rx="2.8" :fill="gradUrl" opacity="0.48" stroke="currentColor" stroke-width="1.25" stroke-dasharray="2.6 1.8" />
      <rect x="6.5" y="6.2" width="5" height="5.6" rx="1.2" fill="currentColor" fill-opacity="0.72" />
      <rect x="16.5" y="6.2" width="5" height="5.6" rx="1.2" fill="currentColor" fill-opacity="0.72" />
      <line x1="11.5" y1="9" x2="16.5" y2="9" class="glyph-stroke thin" />
    </template>

    <!-- Generic DSP fallback -->
    <template v-else>
      <rect x="3" y="3.2" width="22" height="11.6" rx="2.6" :fill="gradUrl" opacity="0.45" stroke="currentColor" stroke-width="1.35" />
      <circle cx="9.5" cy="9" r="1.5" class="glyph-dot" />
      <circle cx="18.5" cy="9" r="1.5" class="glyph-dot" />
      <line x1="11" y1="9" x2="17" y2="9" class="glyph-stroke thin" />
    </template>
  </svg>
</template>

<style scoped>
.module-glyph {
  display: block;
  flex-shrink: 0;
}

.module-glyph.size-md {
  width: 28px;
  height: 18px;
}

.module-glyph.size-sm {
  width: 20px;
  height: 13px;
}

.glyph-stroke {
  stroke: currentColor;
  stroke-width: 1.55;
  stroke-linecap: round;
  stroke-linejoin: round;
  filter: drop-shadow(0 0 2.5px color-mix(in srgb, currentColor 55%, transparent));
}

.glyph-stroke.thin {
  stroke-width: 1.35;
}

.glyph-dot {
  fill: var(--anae-viz-handle-core, var(--anae-viz-bg));
  stroke: currentColor;
  stroke-width: 1.3;
}
</style>
