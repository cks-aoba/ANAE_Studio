<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { MessageKey } from "../i18n/index.ts";

interface MonitorAnalysis {
  readonly peak: number;
  readonly rms: number;
  /** Normalized magnitude per log-spaced spectrum bar (0.0–1.0 scale). */
  readonly bars: Float32Array;
}

interface DecodedWav {
  readonly channels: readonly Float32Array[];
  readonly sampleRate: number;
}

type AudioContextConstructor = new (options?: AudioContextOptions) => AudioContext;

const SPECTRUM_BARS = 64;
const SPECTRUM_SAMPLES = 1024;
const MIN_FREQUENCY_HZ = 20;
const DB_FLOOR = -90;

const props = defineProps<{
  player: HTMLAudioElement | null;
  playing: boolean;
  dark: boolean;
  wav: Blob | null;
  sha256: string;
  frames: number;
  loading: boolean;
  durationSeconds: number;
  t: (key: MessageKey, params?: Readonly<Record<string, string | number>>) => string;
}>();

const emit = defineEmits<{
  (e: "analyze", durationSeconds: number): void;
}>();

const waveCanvas = ref<HTMLCanvasElement | null>(null);
const spectrumCanvas = ref<HTMLCanvasElement | null>(null);
const analysis = ref<MonitorAnalysis | null>(null);
/** Peak/RMS of the first two decoded channels, for the left/right readout. */
const channelMetrics = ref<readonly { readonly peak: number; readonly rms: number }[]>([]);
/** Only stereo material gets the per-channel cells; mono keeps one peak row. */
const stereoMetrics = computed(() =>
  channelMetrics.value.length > 1 ? channelMetrics.value : []);
const decoding = ref(false);
const decodeFailed = ref(false);

let sampleRate = 48000;
let channels: readonly Float32Array[] = [];
let frameHandle: number | null = null;
let decodeToken = 0;

function emitAnalyze(): void {
  const seconds = Number.isFinite(props.durationSeconds) && props.durationSeconds > 0 ? props.durationSeconds : 1;
  emit("analyze", seconds);
}

function tokenColor(name: string, fallback: string): string {
  if (typeof document === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value === "" ? fallback : value;
}

function prepareCanvas(canvas: HTMLCanvasElement): {
  readonly context: CanvasRenderingContext2D;
  readonly width: number;
  readonly height: number;
} | null {
  const context = canvas.getContext("2d");
  if (context === null) return null;
  const ratio = window.devicePixelRatio > 0 ? window.devicePixelRatio : 1;
  const width = Math.max(1, canvas.clientWidth);
  const height = Math.max(1, canvas.clientHeight);
  const pixelWidth = Math.max(1, Math.round(width * ratio));
  const pixelHeight = Math.max(1, Math.round(height * ratio));
  if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
  if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.fillStyle = tokenColor("--anae-viz-bg", tokenColor("--anae-bg-canvas", "#090a0e"));
  context.fillRect(0, 0, width, height);
  return { context, width, height };
}

async function decodeWav(wav: Blob): Promise<DecodedWav | null> {
  const legacy = window as unknown as { readonly webkitAudioContext?: AudioContextConstructor };
  const AudioContextClass: AudioContextConstructor | undefined = window.AudioContext ?? legacy.webkitAudioContext;
  if (AudioContextClass === undefined) return null;
  const context = new AudioContextClass();
  try {
    const buffer = await wav.arrayBuffer();
    const audioBuffer = await context.decodeAudioData(buffer);
    const decoded: Float32Array[] = [];
    for (let channel = 0; channel < audioBuffer.numberOfChannels; channel += 1) {
      decoded.push(audioBuffer.getChannelData(channel));
    }
    return { channels: decoded, sampleRate: audioBuffer.sampleRate };
  } catch {
    return null;
  } finally {
    void context.close().catch(() => undefined);
  }
}

function measurePeakRms(source: readonly Float32Array[]): { readonly peak: number; readonly rms: number } {
  let peak = 0;
  let sumSquares = 0;
  let count = 0;
  for (const channel of source) {
    for (const sample of channel) {
      const magnitude = Math.abs(sample);
      if (magnitude > peak) peak = magnitude;
      sumSquares += sample * sample;
      count += 1;
    }
  }
  return { peak, rms: count === 0 ? 0 : Math.sqrt(sumSquares / count) };
}

/** Peak/RMS per channel so a stereo render can show left and right separately. */
function measureChannels(source: readonly Float32Array[]): readonly { readonly peak: number; readonly rms: number }[] {
  return source.slice(0, 2).map((channel) => measurePeakRms([channel]));
}

/**
 * Naive DFT of the first 1024 mono frames (Hann-windowed) at 64 log-spaced
 * frequencies. 64 × 1024 terms is cheap and correctness beats speed here.
 */
function computeSpectrum(source: readonly Float32Array[], sampleRate: number): Float32Array {
  const channelCount = Math.max(1, source.length);
  const length = Math.min(SPECTRUM_SAMPLES, source[0]?.length ?? 0);
  const mono = new Float64Array(SPECTRUM_SAMPLES);
  for (let index = 0; index < length; index += 1) {
    let mixed = 0;
    for (const channel of source) mixed += channel[index] ?? 0;
    mono[index] = (mixed / channelCount) * (0.5 - 0.5 * Math.cos((2 * Math.PI * index) / Math.max(1, length - 1)));
  }
  const bars = new Float32Array(SPECTRUM_BARS);
  if (length === 0 || sampleRate <= 0) return bars;
  const maximumHz = Math.max(MIN_FREQUENCY_HZ * 2, sampleRate / 2);
  for (let bar = 0; bar < SPECTRUM_BARS; bar += 1) {
    const frequency = MIN_FREQUENCY_HZ * Math.pow(maximumHz / MIN_FREQUENCY_HZ, (bar + 0.5) / SPECTRUM_BARS);
    const angleStep = (2 * Math.PI * frequency) / sampleRate;
    const stepReal = Math.cos(angleStep);
    const stepImag = Math.sin(angleStep);
    let rotationReal = 1;
    let rotationImag = 0;
    let real = 0;
    let imag = 0;
    for (let index = 0; index < length; index += 1) {
      const sample = mono[index] ?? 0;
      real += sample * rotationReal;
      imag += sample * rotationImag;
      const nextReal = rotationReal * stepReal - rotationImag * stepImag;
      rotationImag = rotationReal * stepImag + rotationImag * stepReal;
      rotationReal = nextReal;
    }
    bars[bar] = (4 * Math.hypot(real, imag)) / length;
  }
  return bars;
}

function drawWaveform(): void {
  const canvas = waveCanvas.value;
  if (canvas === null) return;
  const setup = prepareCanvas(canvas);
  if (setup === null) return;
  const { context, width, height } = setup;
  const middle = height / 2;
  const player = props.player;
  const live = props.playing && player && !player.paused && !decoding.value && channels.length;
  const accent = tokenColor("--anae-viz-audio", tokenColor("--anae-accent-primary", "#3291ff"));
  context.lineJoin = "round";
  context.lineWidth = 1.6;
  if (!live || !player) {
    context.strokeStyle = accent;
    context.globalAlpha = 0.56;
    context.beginPath();
    context.moveTo(0, middle);
    context.lineTo(width, middle);
    context.stroke();
    context.globalAlpha = 1;
    return;
  }
  // Display the last 32 ms of decoded PCM at the media clock, including after seeks.
  const end = Math.floor(player.currentTime * sampleRate);
  const span = Math.max(1, Math.round(sampleRate * 0.032));
  for (const [index, samples] of channels.entries()) {
    context.strokeStyle = index ? tokenColor("--anae-viz-control", "#bf5af2") : accent;
    context.globalAlpha = index ? 0.62 : 1;
    context.beginPath();
    for (let x = 0; x <= width; x++) {
      const frame = end - span + Math.floor(x * (span - 1) / width);
      const y = middle - Math.max(-1, Math.min(1, samples[frame] ?? 0)) * (middle - 3);
      if (x === 0) context.moveTo(x, y);
      else context.lineTo(x, y);
    }
    context.stroke();
  }
  context.globalAlpha = 1;
}

function drawSpectrum(): void {
  const canvas = spectrumCanvas.value;
  if (canvas === null) return;
  const setup = prepareCanvas(canvas);
  if (setup === null) return;
  const { context, width, height } = setup;
  const current = analysis.value;
  if (!current) {
    context.fillStyle = tokenColor("--anae-viz-audio", "#38bdf8");
    context.globalAlpha = 0.45;
    for (let i = 0; i < SPECTRUM_BARS; i++) context.fillRect(i * width / SPECTRUM_BARS, height - 4, width / SPECTRUM_BARS * 0.65, 2);
    context.globalAlpha = 1;
    return;
  }
  if (current.bars.length === 0) return;
  const barWidth = width / current.bars.length;
  context.fillStyle = tokenColor("--anae-viz-audio", "#38bdf8");
  context.globalAlpha = 0.85;
  for (let bar = 0; bar < current.bars.length; bar += 1) {
    const decibels = 20 * Math.log10((current.bars[bar] ?? 0) + 1e-12);
    const level = Math.max(0, Math.min(1, (decibels - DB_FLOOR) / -DB_FLOOR));
    const barHeight = Math.max(1, level * height);
    context.fillRect(bar * barWidth, height - barHeight, Math.max(1, barWidth - 1), barHeight);
  }
  context.globalAlpha = 1;
}

let redrawSpectrum = true;
function redraw() { redrawSpectrum = true; scheduleDraw(); }
function scheduleDraw(): void {
  if (frameHandle !== null) return;
  frameHandle = requestAnimationFrame(() => {
    frameHandle = null;
    drawWaveform();
    if (redrawSpectrum) { drawSpectrum(); redrawSpectrum = false; }
    if (props.playing) scheduleDraw();

  });
}

async function analyzeWav(): Promise<void> {
  const token = (decodeToken += 1);
  const wav = props.wav;
  redraw();
  if (wav === null) {
    channels = [];
    analysis.value = null;
    channelMetrics.value = [];
    decoding.value = false;
    decodeFailed.value = false;
    return;
  }
  decoding.value = true;
  decodeFailed.value = false;
  const decoded = await decodeWav(wav);
  if (token !== decodeToken) return;
  decoding.value = false;
  if (decoded === null) {
    channels = [];
    analysis.value = null;
    channelMetrics.value = [];
    decodeFailed.value = true;
    return;
  }
  sampleRate = decoded.sampleRate;
  channels = decoded.channels;
  const measured = measurePeakRms(decoded.channels);
  channelMetrics.value = measureChannels(decoded.channels);
  analysis.value = {
    peak: measured.peak,
    rms: measured.rms,
    bars: computeSpectrum(decoded.channels, decoded.sampleRate),
  };
  redraw();
}

watch(
  () => props.wav,
  () => {
    void analyzeWav();
  },
  { flush: "post" },
);

// Redraw when the canvases remount (e.g. after a loading/empty state).
watch([waveCanvas, spectrumCanvas, () => props.playing, () => props.dark], redraw, { flush: "post" });
let observer: ResizeObserver | undefined;
let themeObserver: MutationObserver | undefined;

onMounted(() => {
  observer = new ResizeObserver(redraw);
  if (waveCanvas.value) observer.observe(waveCanvas.value);
  if (spectrumCanvas.value) observer.observe(spectrumCanvas.value);
  themeObserver = new MutationObserver(redraw);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  redraw();
  if (props.wav !== null) void analyzeWav();
});

onBeforeUnmount(() => {
  observer?.disconnect();
  themeObserver?.disconnect();
  decodeToken += 1;
  if (frameHandle !== null) {
    cancelAnimationFrame(frameHandle);
    frameHandle = null;
  }
});
</script>

<template>
  <div class="monitor-panel">
    <div class="monitor-head">
      <span v-if="loading || decoding" class="monitor-label">{{ t("monitor.loading") }}</span>
      <span v-else-if="decodeFailed" class="monitor-label">{{ t("monitor.empty") }}</span>
      <div class="monitor-metrics">
        <span
          v-for="(metric, index) in stereoMetrics"
          :key="`channel-${index}`"
          class="monitor-metric monitor-metric--channel"
          :class="index === 0 ? 'monitor-metric--left' : 'monitor-metric--right'"
        >
          <span class="monitor-metric-label">{{ index === 0 ? t("monitor.left") : t("monitor.right") }}</span>
          <code class="monitor-metric-value">{{ metric.peak.toFixed(4) }}</code>
        </span>
        <span class="monitor-metric"><span class="monitor-metric-label">{{ t("monitor.peak") }}</span><code class="monitor-metric-value">{{ analysis === null ? "—" : analysis.peak.toFixed(4) }}</code></span>
        <span class="monitor-metric"><span class="monitor-metric-label">{{ t("monitor.rms") }}</span><code class="monitor-metric-value">{{ analysis === null ? "—" : analysis.rms.toFixed(4) }}</code></span>
        <span class="monitor-metric"><span class="monitor-metric-label">{{ t("monitor.frames") }}</span><code class="monitor-metric-value">{{ frames.toLocaleString("en-US") }}</code></span>
      </div>

      <code v-if="sha256" class="monitor-sha" :title="sha256">{{ sha256.slice(0, 10) }}</code>
      <button type="button" class="monitor-analyze" :title="sha256" :disabled="loading || playing" @click="emitAnalyze">
        {{ t("monitor.analyze") }}
      </button>
    </div>
      <div class="monitor-charts">
        <div class="monitor-chart monitor-chart--wave">
          <span class="monitor-chart-label">{{ t("monitor.waveform") }}</span>
          <canvas ref="waveCanvas" class="monitor-canvas" :aria-label="t('monitor.waveform')"></canvas>
        </div>
        <div class="monitor-chart monitor-chart--spectrum">
          <span class="monitor-chart-label">{{ t("monitor.spectrum") }}</span>
          <canvas ref="spectrumCanvas" class="monitor-canvas" :aria-label="t('monitor.spectrum')"></canvas>
        </div>
      </div>
  </div>
</template>

<style scoped>
.monitor-panel { display: flex; flex-direction: column; gap: 6px; height: 100%; min-height: 0; }
.monitor-head { display: flex; align-items: center; gap: 8px; flex: 0 0 auto; }
.monitor-label {
  font-size: 10.5px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase;
  color: var(--anae-text-secondary); white-space: nowrap;
}
.monitor-sha { margin-left: 8px; font-family: var(--anae-font-mono); font-size: 10px; color: var(--anae-signal-audio); opacity: 0.8; }
.monitor-analyze {
  margin-left: auto; padding: 3px 10px; border: 1px solid var(--anae-border-default);
  border-radius: var(--anae-radius-pill); background: var(--anae-bg-control); color: var(--anae-accent-primary);
  font-size: 10.5px; font-weight: 600; white-space: nowrap; box-shadow: var(--anae-glass-rim-subtle);
  transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease;
}
.monitor-analyze:hover:not(:disabled) {
  border-color: var(--anae-accent-primary); background: var(--anae-accent-primary-soft); color: var(--anae-text-primary);
}
.monitor-state {
  padding: 12px; border: 1px solid var(--anae-border-subtle); border-radius: var(--anae-radius-sm);
  background: var(--anae-bg-panel-alt); color: var(--anae-text-muted); font-size: 11.5px; line-height: 1.6;
}
.monitor-metrics { display: flex; align-items: baseline; gap: 14px; flex: 0 0 auto; flex-wrap: wrap; }
.monitor-metric { display: inline-flex; align-items: baseline; gap: 5px; }
.monitor-metric-label { font-size: 10px; letter-spacing: 0.05em; text-transform: uppercase; color: var(--anae-text-muted); }
.monitor-metric-value {
  font-family: var(--anae-font-mono); font-size: 11px; color: var(--anae-text-primary); font-variant-numeric: tabular-nums;
}
.monitor-metric--left .monitor-metric-value { color: var(--anae-signal-audio); }
.monitor-metric--right .monitor-metric-value { color: var(--anae-accent-primary); }
.monitor-charts { display: flex; flex-direction: row; gap: 8px; flex: 1 1 auto; min-height: 0; }
.monitor-chart { display: grid; grid-template-rows: auto minmax(0, 1fr); gap: 2px; min-height: 0; min-width: 0; }
.monitor-chart--wave { flex: 1.5 1 0; }
.monitor-chart--spectrum { flex: 1 1 0; }
.monitor-chart-label { font-size: 10px; letter-spacing: 0.05em; text-transform: uppercase; color: var(--anae-text-muted); }
.monitor-canvas {
  display: block; width: 100%; height: 100%; min-height: 0; border: 1px solid var(--anae-border-subtle);
  border-radius: var(--anae-radius-md); background: var(--anae-bg-well);
}
@media(max-width:1000px){.monitor-sha{display:none}.monitor-metrics{gap:8px}}
</style>
