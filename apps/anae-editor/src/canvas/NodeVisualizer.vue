<script lang="ts">
let nextVizUid = 0;
</script>

<script setup lang="ts">
import { computed, ref } from "vue";
import type { ParameterDefinition } from "../../../../packages/anae-api-client/src/index.ts";
import { roundForDisplay } from "../fx/glass/liquidSliderEngine.ts";
import type { MessageKey } from "../i18n/index.ts";
import {
  buildDynamicsCurve,
  buildFilterCurvePoints,
  buildOscillatorPoints,
  buildWaveformBars,
  buildWaveshaperPoints,
  clamp,
  filterMagnitudeDb,
  formatHzShort,
  freqToNorm,
  normToFreq,
  pointsToClosedAreaPath,
  pointsToSvgPath,
  visualizerKindForModule,
  type VisualizerKind,
} from "./nodeVisualizerMath.ts";

export interface VisualizerParamItem {
  readonly def: ParameterDefinition;
  readonly value: number;
}

const props = defineProps<{
  nodeId: string;
  moduleId: string;
  parameters: readonly VisualizerParamItem[];
  disabled: boolean;
  t: (key: MessageKey, params?: Readonly<Record<string, string | number>>) => string;
}>();

const emit = defineEmits<{
  (e: "live", parameterId: string, value: number): void;
  (e: "commit", parameterId: string, value: number): void;
  (e: "commit-batch", params: Readonly<Record<string, number>>): void;
}>();

const uid = `nvz-${++nextVizUid}`;
const fillGradId = `${uid}-fill`;
const barGradId = `${uid}-bar`;
const meterGradId = `${uid}-meter`;
const fillGradUrl = `url(#${fillGradId})`;
const barGradUrl = `url(#${barGradId})`;
const meterGradUrl = `url(#${meterGradId})`;

const W = 212;
const H = 58;
const PAD_X = 7;
const PAD_Y = 7;
const FLOOR_Y = H - PAD_Y;

const svgRef = ref<SVGSVGElement | null>(null);
const dragging = ref(false);
let dragPointerId: number | null = null;
let lastDrafts: Record<string, number> = {};

const kind = computed<VisualizerKind | null>(() => visualizerKindForModule(props.moduleId));

const paramMap = computed(() => {
  const map = new Map<string, VisualizerParamItem>();
  for (const item of props.parameters) {
    map.set(item.def.id, item);
  }
  return map;
});

function val(id: string, fallback: number): number {
  return paramMap.value.get(id)?.value ?? fallback;
}

function defOf(id: string): ParameterDefinition | undefined {
  return paramMap.value.get(id)?.def;
}

function roundParam(def: ParameterDefinition, value: number): number {
  const clamped = clamp(value, def.minimum, def.maximum);
  if (def.id === "inputs" || def.id === "count" || def.id === "loop") {
    return Math.round(clamped);
  }
  return roundForDisplay(clamped, def.minimum, def.maximum, def.unit);
}

const isInteractive = computed(() => {
  if (props.disabled || kind.value === null) return false;
  if (kind.value === "noise" || kind.value === "sample") return false;
  if (props.moduleId === "anae.gate") return false;
  return props.parameters.length > 0;
});

const accentTone = computed<"audio" | "control" | "event" | "play">(() => {
  const k = kind.value;
  if (k === "envelope" || k === "modal" || props.moduleId === "anae.lfo" || k === "pan") return "control";
  if (k === "waveshaper" || k === "events") return "event";
  if (k === "dynamics" || k === "gain") return "play";
  return "audio";
});

/* ── 1. Oscillator / LFO ── */
const oscCurve = computed(() => {
  const isLfo = props.moduleId === "anae.lfo";
  const freq = isLfo ? val("rate", 4) : val("frequency", 440);
  const ratio = val("ratio", 2);
  const depth = isLfo ? val("depth", 0.5) : val("depth", 2);
  const pts = buildOscillatorPoints(props.moduleId, freq, ratio, depth, W, H, PAD_X, PAD_Y, 84);
  return {
    path: pointsToSvgPath(pts),
    area: pointsToClosedAreaPath(pts, FLOOR_Y),
    label: isLfo ? `LFO · ${val("depth", 0.5).toFixed(2)}` : props.moduleId === "anae.fm" ? `FM ×${ratio.toFixed(1)}` : "Frequency",
    readout: isLfo ? `${freq.toFixed(1)} Hz` : formatHzShort(freq),
  };
});

/* ── 2. Filters & Parametric EQ ── */
const filterPlot = computed(() => {
  const cutoff = val("frequency", 1000);
  const isEq = props.moduleId === "anae.parametric-eq";
  const isLpHp = props.moduleId === "anae.lowpass" || props.moduleId === "anae.highpass";
  const isBandOrNotch = props.moduleId === "anae.bandpass" || props.moduleId === "anae.notch";
  const qOrRes = isLpHp ? val("resonance", 0) : val("q", 1);
  const gain = isEq ? val("gain", 0) : 0;

  const pts = buildFilterCurvePoints(props.moduleId, cutoff, qOrRes, gain, W, H, PAD_X, PAD_Y, 68);
  const minDb = isEq ? -24 : -26;
  const maxDb = isEq ? 24 : 16;
  const zeroY = PAD_Y + (1 - (0 - minDb) / (maxDb - minDb)) * (H - PAD_Y * 2);

  const mapPoint = (freqHz: number) => {
    const u = freqToNorm(freqHz, 20, 20000);
    const db = filterMagnitudeDb(props.moduleId, freqHz, cutoff, qOrRes, gain);
    return {
      x: PAD_X + u * (W - PAD_X * 2),
      y: PAD_Y + (1 - clamp((db - minDb) / (maxDb - minDb), 0, 1)) * (H - PAD_Y * 2),
    };
  };

  const handle = mapPoint(cutoff);
  const flankDots: { x: number; y: number }[] = [];
  if (isBandOrNotch) {
    const q = Math.max(0.1, Math.min(20, qOrRes));
    const halfRatio = Math.sqrt(1 + 1 / (4 * q * q)) + 1 / (2 * q);
    const fLow = clamp(cutoff / halfRatio, 22, 19500);
    const fHigh = clamp(cutoff * halfRatio, 22, 19500);
    flankDots.push(mapPoint(fLow), mapPoint(fHigh));
  }

  let extra = "";
  if (isEq) extra = `${gain >= 0 ? "+" : ""}${gain.toFixed(1)} dB`;
  else if (isLpHp) extra = `${qOrRes >= 0 ? "+" : ""}${qOrRes.toFixed(1)} dB`;
  else extra = `Q ${qOrRes.toFixed(1)}`;

  return {
    path: pointsToSvgPath(pts),
    area: pointsToClosedAreaPath(pts, FLOOR_Y),
    zeroY,
    handleX: handle.x,
    handleY: handle.y,
    flankDots,
    label: isLpHp ? props.t("viz.cutoff") : props.t("viz.center"),
    readout: `${formatHzShort(cutoff)} · ${extra}`,
  };
});

/* ── 3. Envelopes (Reverb / Noise Burst / Gate) ── */
const envelopePlot = computed(() => {
  const bottom = FLOOR_Y;
  const top = PAD_Y + 3;
  const usableW = W - PAD_X * 2;
  const usableH = bottom - top;

  if (props.moduleId === "anae.reverb") {
    const tail = val("tailSeconds", 1);
    const wet = val("wet", 0.3);
    const peakY = bottom - Math.max(0.18, clamp(wet, 0, 1)) * usableH;
    const endX = PAD_X + (0.28 + clamp((tail - 0.2) / 2.8, 0, 1) * 0.72) * usableW;
    const attackX = PAD_X + 14;
    const ctrlX = attackX + (endX - attackX) * 0.34;
    const ctrlY = bottom - (bottom - peakY) * 0.22;
    const line = `M ${PAD_X} ${bottom} L ${attackX} ${peakY.toFixed(1)} Q ${ctrlX.toFixed(1)} ${ctrlY.toFixed(1)}, ${endX.toFixed(1)} ${bottom}`;
    const area = `${line} L ${PAD_X} ${bottom} Z`;
    return {
      line,
      area,
      dots: [
        { x: attackX, y: peakY },
        { x: endX, y: bottom },
      ],
      label: `Wet ${Math.round(wet * 100)}%`,
      readout: `${tail.toFixed(2)} s`,
    };
  }

  if (props.moduleId === "anae.noise-burst") {
    const dur = val("duration", 0.018);
    const norm = clamp((dur - 0.005) / 0.075, 0, 1);
    const attackX = PAD_X + 10;
    const endX = PAD_X + (0.24 + norm * 0.72) * usableW;
    const midX = attackX + (endX - attackX) * 0.35;
    const midY = bottom - usableH * 0.32;
    const line = `M ${PAD_X} ${bottom} L ${attackX} ${top} Q ${midX.toFixed(1)} ${midY.toFixed(1)}, ${endX.toFixed(1)} ${bottom}`;
    const area = `${line} L ${PAD_X} ${bottom} Z`;
    return {
      line,
      area,
      dots: [
        { x: attackX, y: top },
        { x: endX, y: bottom },
      ],
      label: "Impulse Decay",
      readout: `${Math.round(dur * 1000)} ms`,
    };
  }

  // Gate (ADSR-style open/sustain/release shape)
  const p0 = { x: PAD_X, y: bottom };
  const p1 = { x: PAD_X + usableW * 0.16, y: top };
  const p2 = { x: PAD_X + usableW * 0.34, y: top + usableH * 0.32 };
  const p3 = { x: PAD_X + usableW * 0.72, y: top + usableH * 0.32 };
  const p4 = { x: PAD_X + usableW, y: bottom };
  const line = `M ${p0.x} ${p0.y} L ${p1.x} ${p1.y} L ${p2.x} ${p2.y} L ${p3.x} ${p3.y} L ${p4.x} ${p4.y}`;
  return {
    line,
    area: `${line} Z`,
    dots: [p0, p1, p2, p3, p4],
    label: props.t("viz.gate"),
    readout: "Open · Close",
  };
});

/* ── 4. Delay Echo Taps ── */
const delayPlot = computed(() => {
  const timeMs = val("timeMs", 200);
  const fb = val("feedback", 0.3);
  const wet = val("wet", 0.3);
  const bottom = FLOOR_Y;
  const usableH = H - PAD_Y * 2 - 2;
  const usableW = W - PAD_X * 2;
  const stepNorm = 0.08 + clamp((timeMs - 10) / 990, 0, 1) * 0.22;

  const taps: { x: number; yTop: number; primary: boolean }[] = [
    { x: PAD_X + 6, yTop: bottom - usableH * 0.92, primary: true },
  ];
  let amp = Math.max(0.16, clamp(wet, 0.12, 1));
  for (let i = 1; i <= 7; i += 1) {
    const x = PAD_X + 6 + i * stepNorm * usableW;
    if (x > W - PAD_X) break;
    taps.push({ x, yTop: bottom - usableH * clamp(amp, 0.06, 0.92), primary: false });
    amp *= Math.max(0.18, clamp(fb, 0, 0.92));
  }
  const envPts = taps.map((t) => ({ x: t.x, y: t.yTop }));
  const handle = taps[1] ?? taps[0]!;
  return {
    taps,
    envLine: pointsToSvgPath(envPts),
    envArea: pointsToClosedAreaPath(envPts, bottom),
    handle,
    label: `FB ${Math.round(fb * 100)}%`,
    readout: `${Math.round(timeMs)} ms`,
  };
});

/* ── 5. Modal Resonator ── */
const modalPlot = computed(() => {
  const freq = val("frequency", 440);
  const decay = val("decay", 0.6);
  const gain = val("gain", 0.8);
  const bottom = FLOOR_Y;
  const usableW = W - PAD_X * 2;
  const usableH = H - PAD_Y * 2 - 2;
  const modes = [1, 2.756, 5.404, 8.933];
  const peaks = modes.map((mult, idx) => {
    const f = Math.min(18000, freq * mult);
    const x = PAD_X + freqToNorm(f, 40, 18000) * usableW;
    const h = usableH * clamp(gain, 0.2, 1) * Math.pow(0.76, idx) * (0.55 + clamp(decay / 1.2, 0, 1) * 0.45);
    return { x, yTop: bottom - h };
  });
  const envPts = peaks.map((p) => ({ x: p.x, y: p.yTop }));
  return {
    peaks,
    envArea: pointsToClosedAreaPath(envPts, bottom),
    handle: peaks[0]!,
    label: `T60 ${decay.toFixed(2)} s`,
    readout: formatHzShort(freq),
  };
});

/* ── 6. Sample Player & Noise Bars ── */
const barPlot = computed(() => {
  const barKind =
    props.moduleId === "anae.sample-player"
      ? "sample"
      : props.moduleId === "anae.pink-noise"
        ? "pink"
        : "white";
  const heights = buildWaveformBars(barKind, 34);
  const usableW = W - PAD_X * 2;
  const midY = H / 2;
  const halfH = (H - PAD_Y * 2) * 0.48;
  const step = usableW / Math.max(1, heights.length - 1);
  const bars = heights.map((h, i) => ({
    x: PAD_X + i * step,
    y1: midY - h * halfH,
    y2: midY + h * halfH,
  }));
  const upperPath = bars.map((b, i) => `${i === 0 ? "M" : "L"} ${b.x.toFixed(1)} ${b.y1.toFixed(1)}`).join(" ");
  const lowerBack = bars
    .slice()
    .reverse()
    .map((b) => `L ${b.x.toFixed(1)} ${b.y2.toFixed(1)}`)
    .join(" ");
  const silhouette = bars.length > 0 ? `${upperPath} ${lowerBack} Z` : "";
  const isLoop = val("loop", 0) >= 0.5;
  return {
    bars,
    silhouette,
    label:
      barKind === "sample"
        ? props.t("viz.sample")
        : barKind === "pink"
          ? "1/f Pink"
          : "Flat White",
    readout:
      barKind === "sample"
        ? isLoop
          ? props.t("viz.loop")
          : props.t("viz.oneshot")
        : "Noise",
  };
});

/* ── 7. Waveshaper (Distortion / Saturation) ── */
const shaperPlot = computed(() => {
  const drive = val("drive", 2);
  const pts = buildWaveshaperPoints(props.moduleId, drive, W, H, PAD_X + 6, PAD_Y, 48);
  const handleIdx = Math.floor(pts.length * 0.68);
  const handle = pts[handleIdx] ?? { x: W / 2, y: H / 2 };
  return {
    path: pointsToSvgPath(pts),
    area: pointsToClosedAreaPath(pts, FLOOR_Y),
    handle,
    label: props.moduleId === "anae.distortion" ? "Hard Clip" : "Soft Tanh",
    readout: `Drive ${drive.toFixed(1)}×`,
  };
});

/* ── 8. Dynamics (Compressor / Limiter) ── */
const dynamicsPlot = computed(() => {
  const isLimiter = props.moduleId === "anae.limiter";
  const thr = isLimiter ? val("ceiling", -1) : val("threshold", -24);
  const ratio = isLimiter ? 20 : val("ratio", 4);
  const curve = buildDynamicsCurve(props.moduleId, thr, ratio, W, H, PAD_X + 6, PAD_Y);
  const endPt = curve.points[curve.points.length - 1] ?? { x: W - PAD_X - 6, y: PAD_Y };
  const grWedge = `M ${curve.knee.x} ${curve.knee.y} L ${W - PAD_X - 6} ${PAD_Y} L ${endPt.x} ${endPt.y} Z`;
  return {
    path: pointsToSvgPath(curve.points),
    area: pointsToClosedAreaPath(curve.points, FLOOR_Y),
    grWedge,
    knee: curve.knee,
    endPt,
    isLimiter,
    label: isLimiter ? "Ceiling" : `Ratio ${ratio.toFixed(1)}:1`,
    readout: `${thr.toFixed(1)} dB`,
  };
});

/* ── 9. Stereo Pan ── */
const panPlot = computed(() => {
  const pan = clamp(val("pan", 0), -1, 1);
  const cx = W / 2;
  const cy = H - PAD_Y - 2;
  const r = 36;
  const topX = cx;
  const topY = cy - r;
  const angle = (-90 + pan * 62) * (Math.PI / 180);
  const hx = cx + Math.cos(angle) * r;
  const hy = cy + Math.sin(angle) * r;
  const sweepFlag = pan >= 0 ? 1 : 0;
  const wedge =
    Math.abs(pan) > 0.02
      ? `M ${cx} ${cy} L ${topX} ${topY} A ${r} ${r} 0 0 ${sweepFlag} ${hx.toFixed(1)} ${hy.toFixed(1)} Z`
      : "";
  const pct = Math.round(Math.abs(pan) * 100);
  const readout = Math.abs(pan) < 0.03 ? "C" : pan < 0 ? `L ${pct}%` : `R ${pct}%`;
  return { cx, cy, r, hx, hy, wedge, label: "Stereo Pan", readout };
});

/* ── 10. Gain ── */
const gainPlot = computed(() => {
  const g = clamp(val("gain", 0.6), 0, 1);
  const usableW = W - PAD_X * 2;
  const barX = PAD_X + g * usableW;
  const topY = FLOOR_Y - g * (H - PAD_Y * 2 - 4);
  const db = g <= 0.0005 ? "-∞ dB" : `${(20 * Math.log10(g)).toFixed(1)} dB`;
  return { barX, topY, pct: Math.round(g * 100), label: `Gain ${Math.round(g * 100)}%`, readout: db };
});

/* ── 11. Mixer ── */
const mixerPlot = computed(() => {
  const active = Math.round(clamp(val("inputs", 2), 1, 8));
  const bars = Array.from({ length: 8 }, (_, idx) => {
    const on = idx < active;
    const h = on ? 26 + ((idx * 7) % 14) : 10;
    return {
      idx: idx + 1,
      x: PAD_X + 8 + idx * 24,
      y: FLOOR_Y - h,
      h,
      on,
    };
  });
  return { bars, label: "Channels", readout: `${active} / 8` };
});

/* ── 12. Event Source ── */
const eventsPlot = computed(() => {
  const at = val("atSeconds", 0.1);
  const interval = val("intervalSeconds", 0);
  const count = Math.round(clamp(val("count", 1), 1, 16));
  const span = Math.max(2, at + interval * Math.max(0, count - 1) + 0.5);
  const usableW = W - PAD_X * 2;
  const markers = Array.from({ length: Math.min(count, 10) }, (_, i) => {
    const tSec = at + i * interval;
    return {
      x: PAD_X + clamp(tSec / span, 0.04, 0.96) * usableW,
    };
  });
  return {
    markers,
    label: `×${count}`,
    readout: interval > 0 ? `${at.toFixed(2)}s +${interval.toFixed(2)}s` : `@ ${at.toFixed(2)} s`,
  };
});

/* ── Interactive Pointer Scrubbing (Zoom- & UI-Scale-Invariant!) ── */
function applyPointer(e: PointerEvent): void {
  const svg = svgRef.value;
  if (svg === null || !isInteractive.value) return;
  const rect = svg.getBoundingClientRect();
  if (rect.width <= 1 || rect.height <= 1) return;

  const u = clamp((e.clientX - rect.left) / rect.width, 0, 1);
  const v = clamp(1 - (e.clientY - rect.top) / rect.height, 0, 1); // 0 = bottom, 1 = top

  const setLive = (paramId: string, raw: number): void => {
    const def = defOf(paramId);
    if (def === undefined) return;
    const rounded = roundParam(def, raw);
    lastDrafts[paramId] = rounded;
    emit("live", paramId, rounded);
  };

  if (kind.value === "oscillator") {
    if (props.moduleId === "anae.lfo") {
      setLive("rate", normToFreq(u, 0.1, 20));
      setLive("depth", v);
    } else {
      const fDef = defOf("frequency");
      if (fDef) setLive("frequency", normToFreq(u, fDef.minimum, fDef.maximum));
      if (props.moduleId === "anae.fm") setLive("depth", v * 10);
    }
    return;
  }

  if (kind.value === "filter" || kind.value === "eq") {
    setLive("frequency", normToFreq(u, 20, 20000));
    if (props.moduleId === "anae.parametric-eq") {
      setLive("gain", -24 + v * 48);
    } else if (props.moduleId === "anae.lowpass" || props.moduleId === "anae.highpass") {
      setLive("resonance", -20 + v * 40);
    } else {
      setLive("q", normToFreq(v, 0.1, 20));
    }
    return;
  }

  if (kind.value === "envelope") {
    if (props.moduleId === "anae.reverb") {
      setLive("tailSeconds", 0.2 + u * 2.8);
      setLive("wet", v);
    } else if (props.moduleId === "anae.noise-burst") {
      setLive("duration", 0.005 + u * 0.075);
    }
    return;
  }

  if (kind.value === "delay") {
    setLive("timeMs", 10 + u * 990);
    setLive("feedback", v * 0.9);
    return;
  }

  if (kind.value === "modal") {
    setLive("frequency", normToFreq(u, 40, 2000));
    setLive("decay", 0.05 + v * 1.15);
    return;
  }

  if (kind.value === "waveshaper") {
    setLive("drive", 1 + (u * 0.5 + v * 0.5) * 9);
    return;
  }

  if (kind.value === "dynamics") {
    if (props.moduleId === "anae.limiter") {
      setLive("ceiling", -24 + u * 24);
    } else {
      setLive("threshold", -60 + u * 60);
      setLive("ratio", 1 + (1 - v) * 19);
    }
    return;
  }

  if (kind.value === "pan") {
    setLive("pan", u * 2 - 1);
    return;
  }

  if (kind.value === "gain") {
    setLive("gain", u);
    return;
  }

  if (kind.value === "mixer") {
    setLive("inputs", Math.round(1 + u * 7));
    return;
  }

  if (kind.value === "events") {
    setLive("atSeconds", u * 5);
  }
}

function onPointerDown(e: PointerEvent): void {
  if (!isInteractive.value || e.button !== 0) return;
  e.preventDefault();
  e.stopPropagation();
  const svg = svgRef.value;
  if (svg === null) return;
  svg.setPointerCapture(e.pointerId);
  dragPointerId = e.pointerId;
  dragging.value = true;
  lastDrafts = {};
  applyPointer(e);
}

function onPointerMove(e: PointerEvent): void {
  if (!dragging.value || e.pointerId !== dragPointerId) return;
  e.stopPropagation();
  applyPointer(e);
}

function finishPointer(e: PointerEvent): void {
  if (!dragging.value || e.pointerId !== dragPointerId) return;
  e.stopPropagation();
  const svg = svgRef.value;
  if (svg !== null && svg.hasPointerCapture(e.pointerId)) {
    svg.releasePointerCapture(e.pointerId);
  }
  dragging.value = false;
  dragPointerId = null;
  const batch = { ...lastDrafts };
  lastDrafts = {};
  if (Object.keys(batch).length > 0) {
    emit("commit-batch", batch);
  }
}

function onDoubleClick(e: MouseEvent): void {
  if (!isInteractive.value) return;
  e.stopPropagation();
  const defaults: Record<string, number> = {};
  for (const param of props.parameters) {
    defaults[param.def.id] = param.def.default;
    emit("live", param.def.id, param.def.default);
  }
  if (Object.keys(defaults).length > 0) {
    emit("commit-batch", defaults);
  }
}

const footerText = computed<{ label: string; readout: string }>(() => {
  switch (kind.value) {
    case "oscillator":
      return { label: oscCurve.value.label, readout: oscCurve.value.readout };
    case "filter":
    case "eq":
      return { label: filterPlot.value.label, readout: filterPlot.value.readout };
    case "envelope":
      return { label: envelopePlot.value.label, readout: envelopePlot.value.readout };
    case "delay":
      return { label: delayPlot.value.label, readout: delayPlot.value.readout };
    case "modal":
      return { label: modalPlot.value.label, readout: modalPlot.value.readout };
    case "sample":
    case "noise":
      return { label: barPlot.value.label, readout: barPlot.value.readout };
    case "waveshaper":
      return { label: shaperPlot.value.label, readout: shaperPlot.value.readout };
    case "dynamics":
      return { label: dynamicsPlot.value.label, readout: dynamicsPlot.value.readout };
    case "pan":
      return { label: panPlot.value.label, readout: panPlot.value.readout };
    case "gain":
      return { label: gainPlot.value.label, readout: gainPlot.value.readout };
    case "mixer":
      return { label: mixerPlot.value.label, readout: mixerPlot.value.readout };
    case "events":
      return { label: eventsPlot.value.label, readout: eventsPlot.value.readout };
    default:
      return { label: "", readout: "" };
  }
});
</script>

<template>
  <div
    v-if="kind !== null"
    class="node-viz"
    :class="[`tone-${accentTone}`, { interactive: isInteractive, dragging }]"
    :title="isInteractive ? t('viz.dragHint') : undefined"
    @pointerdown.stop
  >
    <svg
      ref="svgRef"
      class="viz-svg"
      :viewBox="`0 0 ${W} ${H}`"
      preserveAspectRatio="none"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="finishPointer"
      @pointercancel="finishPointer"
      @dblclick="onDoubleClick"
    >
      <defs>
        <linearGradient :id="fillGradId" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" class="viz-stop-top" />
          <stop offset="56%" class="viz-stop-mid" />
          <stop offset="100%" class="viz-stop-bot" />
        </linearGradient>
        <linearGradient :id="barGradId" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" class="viz-bar-stop-edge" />
          <stop offset="50%" class="viz-bar-stop-mid" />
          <stop offset="100%" class="viz-bar-stop-edge" />
        </linearGradient>
        <linearGradient :id="meterGradId" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" class="viz-meter-stop-top" />
          <stop offset="100%" class="viz-meter-stop-bot" />
        </linearGradient>
      </defs>

      <!-- Serum-style matrix reference gridlines -->
      <line :x1="W * 0.25" :y1="PAD_Y" :x2="W * 0.25" :y2="FLOOR_Y" class="viz-grid" />
      <line :x1="W * 0.5" :y1="PAD_Y" :x2="W * 0.5" :y2="FLOOR_Y" class="viz-grid" />
      <line :x1="W * 0.75" :y1="PAD_Y" :x2="W * 0.75" :y2="FLOOR_Y" class="viz-grid" />
      <line x1="6" :y1="H * 0.25" :x2="W - 6" :y2="H * 0.25" class="viz-grid" />
      <line x1="6" :y1="H * 0.5" :x2="W - 6" :y2="H * 0.5" class="viz-axis" />
      <line x1="6" :y1="H * 0.75" :x2="W - 6" :y2="H * 0.75" class="viz-grid" />

      <!-- 1. Oscillator / LFO waveform with vertical luminous gradient fill -->
      <template v-if="kind === 'oscillator'">
        <path :d="oscCurve.area" :fill="fillGradUrl" />
        <path :d="oscCurve.path" class="viz-stroke" />
      </template>

      <!-- 2. Filter / Parametric EQ frequency response -->
      <template v-else-if="kind === 'filter' || kind === 'eq'">
        <line
          :x1="filterPlot.handleX"
          :y1="PAD_Y"
          :x2="filterPlot.handleX"
          :y2="FLOOR_Y"
          class="viz-dashed-ref"
        />
        <line
          :x1="PAD_X"
          :y1="filterPlot.zeroY"
          :x2="W - PAD_X"
          :y2="filterPlot.zeroY"
          class="viz-axis"
        />
        <path :d="filterPlot.area" :fill="fillGradUrl" />
        <path :d="filterPlot.path" class="viz-stroke" />
        <circle
          v-for="(flank, idx) in filterPlot.flankDots"
          :key="idx"
          :cx="flank.x"
          :cy="flank.y"
          r="2.2"
          class="viz-sub-dot"
        />
        <circle :cx="filterPlot.handleX" :cy="filterPlot.handleY" r="7" class="viz-handle-halo" />
        <circle :cx="filterPlot.handleX" :cy="filterPlot.handleY" r="3.6" class="viz-handle" />
      </template>

      <!-- 3. Envelopes (Reverb / Noise Burst / Gate) -->
      <template v-else-if="kind === 'envelope'">
        <path :d="envelopePlot.area" :fill="fillGradUrl" />
        <path :d="envelopePlot.line" class="viz-stroke" />
        <circle
          v-for="(dot, idx) in envelopePlot.dots"
          :key="idx"
          :cx="dot.x"
          :cy="dot.y"
          r="3.1"
          class="viz-handle"
        />
      </template>

      <!-- 4. Delay echo taps with gradient decay envelope -->
      <template v-else-if="kind === 'delay'">
        <line :x1="PAD_X" :y1="FLOOR_Y" :x2="W - PAD_X" :y2="FLOOR_Y" class="viz-axis" />
        <path :d="delayPlot.envArea" :fill="fillGradUrl" opacity="0.72" />
        <path :d="delayPlot.envLine" class="viz-dashed-ref" />
        <line
          v-for="(tap, idx) in delayPlot.taps"
          :key="idx"
          :x1="tap.x"
          :y1="FLOOR_Y"
          :x2="tap.x"
          :y2="tap.yTop"
          :stroke="meterGradUrl"
          :class="tap.primary ? 'viz-tap-primary' : 'viz-tap-echo'"
        />
        <circle :cx="delayPlot.handle.x" :cy="delayPlot.handle.yTop" r="6" class="viz-handle-halo" />
        <circle :cx="delayPlot.handle.x" :cy="delayPlot.handle.yTop" r="3.4" class="viz-handle" />
      </template>

      <!-- 5. Modal resonator harmonic modes -->
      <template v-else-if="kind === 'modal'">
        <line :x1="PAD_X" :y1="FLOOR_Y" :x2="W - PAD_X" :y2="FLOOR_Y" class="viz-axis" />
        <path :d="modalPlot.envArea" :fill="fillGradUrl" opacity="0.65" />
        <g v-for="(pk, idx) in modalPlot.peaks" :key="idx">
          <line :x1="pk.x" :y1="FLOOR_Y" :x2="pk.x" :y2="pk.yTop" :stroke="meterGradUrl" class="viz-tap-primary" />
          <circle :cx="pk.x" :cy="pk.yTop" :r="idx === 0 ? 3.5 : 2.3" class="viz-handle" />
        </g>
      </template>

      <!-- 6. Sample Player & Noise vertical gradient bars + silhouette -->
      <template v-else-if="kind === 'sample' || kind === 'noise'">
        <path v-if="barPlot.silhouette" :d="barPlot.silhouette" :fill="fillGradUrl" opacity="0.38" />
        <line
          v-for="(bar, idx) in barPlot.bars"
          :key="idx"
          :x1="bar.x"
          :y1="bar.y1"
          :x2="bar.x"
          :y2="bar.y2"
          :stroke="barGradUrl"
          class="viz-bar"
        />
      </template>

      <!-- 7. Waveshaper (Distortion / Saturation) -->
      <template v-else-if="kind === 'waveshaper'">
        <line :x1="PAD_X + 6" :y1="FLOOR_Y" :x2="W - PAD_X - 6" :y2="PAD_Y" class="viz-dashed-ref" />
        <path :d="shaperPlot.area" :fill="fillGradUrl" />
        <path :d="shaperPlot.path" class="viz-stroke" />
        <circle :cx="shaperPlot.handle.x" :cy="shaperPlot.handle.y" r="6.5" class="viz-handle-halo" />
        <circle :cx="shaperPlot.handle.x" :cy="shaperPlot.handle.y" r="3.4" class="viz-handle" />
      </template>

      <!-- 8. Dynamics (Compressor / Limiter) -->
      <template v-else-if="kind === 'dynamics'">
        <line :x1="PAD_X + 6" :y1="FLOOR_Y" :x2="W - PAD_X - 6" :y2="PAD_Y" class="viz-dashed-ref" />
        <line :x1="dynamicsPlot.knee.x" :y1="PAD_Y" :x2="dynamicsPlot.knee.x" :y2="FLOOR_Y" class="viz-dashed-ref" />
        <path :d="dynamicsPlot.area" :fill="fillGradUrl" />
        <path :d="dynamicsPlot.grWedge" class="viz-gr-wedge" />
        <path :d="dynamicsPlot.path" class="viz-stroke" />
        <circle
          v-if="!dynamicsPlot.isLimiter"
          :cx="dynamicsPlot.endPt.x"
          :cy="dynamicsPlot.endPt.y"
          r="2.4"
          class="viz-sub-dot"
        />
        <circle :cx="dynamicsPlot.knee.x" :cy="dynamicsPlot.knee.y" r="6.8" class="viz-handle-halo" />
        <circle :cx="dynamicsPlot.knee.x" :cy="dynamicsPlot.knee.y" r="3.5" class="viz-handle" />
      </template>

      <!-- 9. Stereo Pan arc with luminous gradient wedge -->
      <template v-else-if="kind === 'pan'">
        <path v-if="panPlot.wedge" :d="panPlot.wedge" :fill="fillGradUrl" />
        <path
          :d="`M ${panPlot.cx - panPlot.r * 0.88} ${panPlot.cy - panPlot.r * 0.47} A ${panPlot.r} ${panPlot.r} 0 0 1 ${panPlot.cx + panPlot.r * 0.88} ${panPlot.cy - panPlot.r * 0.47}`"
          class="viz-track"
        />
        <line :x1="panPlot.cx" :y1="panPlot.cy" :x2="panPlot.hx" :y2="panPlot.hy" class="viz-stroke" />
        <circle :cx="panPlot.cx" :cy="panPlot.cy" r="2.2" class="viz-axis-dot" />
        <circle :cx="panPlot.hx" :cy="panPlot.hy" r="6.5" class="viz-handle-halo" />
        <circle :cx="panPlot.hx" :cy="panPlot.hy" r="3.6" class="viz-handle" />
      </template>

      <!-- 10. Gain ramp -->
      <template v-else-if="kind === 'gain'">
        <path
          :d="`M ${PAD_X} ${FLOOR_Y} L ${W - PAD_X} ${PAD_Y + 4} L ${W - PAD_X} ${FLOOR_Y} Z`"
          class="viz-grid-fill"
        />
        <path
          :d="`M ${PAD_X} ${FLOOR_Y} L ${gainPlot.barX} ${gainPlot.topY} L ${gainPlot.barX} ${FLOOR_Y} Z`"
          :fill="fillGradUrl"
        />
        <line
          :x1="PAD_X"
          :y1="FLOOR_Y"
          :x2="gainPlot.barX"
          :y2="gainPlot.topY"
          class="viz-stroke"
        />
        <circle :cx="gainPlot.barX" :cy="gainPlot.topY" r="6.5" class="viz-handle-halo" />
        <circle :cx="gainPlot.barX" :cy="gainPlot.topY" r="3.6" class="viz-handle" />
      </template>

      <!-- 11. Mixer active bus channels -->
      <template v-else-if="kind === 'mixer'">
        <g v-for="bar in mixerPlot.bars" :key="bar.idx">
          <rect
            :x="bar.x"
            :y="bar.y"
            width="12"
            :height="bar.h"
            rx="2.5"
            :fill="bar.on ? meterGradUrl : undefined"
            :class="bar.on ? 'viz-meter-on' : 'viz-meter-off'"
          />
          <line
            v-if="bar.on"
            :x1="bar.x + 1.5"
            :y1="bar.y + 1"
            :x2="bar.x + 10.5"
            :y2="bar.y + 1"
            class="viz-stroke-cap"
          />
        </g>
      </template>

      <!-- 12. Event trigger timeline -->
      <template v-else-if="kind === 'events'">
        <line :x1="PAD_X" :y1="FLOOR_Y - 4" :x2="W - PAD_X" :y2="FLOOR_Y - 4" class="viz-axis" />
        <g v-for="(mk, idx) in eventsPlot.markers" :key="idx">
          <rect
            :x="mk.x - 4"
            :y="PAD_Y + 6"
            width="8"
            :height="FLOOR_Y - 4 - (PAD_Y + 6)"
            rx="2"
            :fill="fillGradUrl"
            opacity="0.55"
          />
          <line :x1="mk.x" :y1="FLOOR_Y - 4" :x2="mk.x" :y2="PAD_Y + 6" class="viz-stroke" />
          <circle :cx="mk.x" :cy="PAD_Y + 6" r="3.1" class="viz-handle" />
        </g>
      </template>
    </svg>

    <div class="viz-footer">
      <span class="viz-label">{{ footerText.label }}</span>
      <span class="viz-readout">{{ footerText.readout }}</span>
    </div>
  </div>
</template>

<style scoped>
.node-viz {
  --viz-accent: var(--anae-viz-audio, var(--anae-signal-audio));
  margin: 4px 10px 4px;
  padding: 4px 6px 5px;
  border-radius: 9px;
  border: 1px solid var(--anae-viz-border, var(--anae-border-subtle));
  background: var(--anae-viz-bg);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04), inset 0 -1px 6px rgba(0, 0, 0, 0.16);
  display: flex;
  flex-direction: column;
  gap: 2px;
  user-select: none;
  transition: border-color 0.14s ease, box-shadow 0.14s ease;
}

.node-viz.tone-control {
  --viz-accent: var(--anae-viz-control, var(--anae-signal-control));
}

.node-viz.tone-event {
  --viz-accent: var(--anae-viz-event, var(--anae-signal-event));
}

.node-viz.tone-play {
  --viz-accent: var(--anae-viz-play, var(--anae-accent-play));
}

.node-viz.interactive {
  cursor: crosshair;
}

.node-viz.interactive:hover,
.node-viz.dragging {
  border-color: color-mix(in srgb, var(--viz-accent) 68%, var(--anae-border-default));
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 0 0 2px color-mix(in srgb, var(--viz-accent) 18%, transparent);
}

.viz-svg {
  display: block;
  width: 100%;
  height: 58px;
  overflow: visible;
  touch-action: none;
}

/* Serum-inspired vertical gradient stops */
.viz-stop-top {
  stop-color: var(--viz-accent);
  stop-opacity: var(--anae-viz-grad-top, 0.46);
}

.viz-stop-mid {
  stop-color: var(--viz-accent);
  stop-opacity: var(--anae-viz-grad-mid, 0.18);
}

.viz-stop-bot {
  stop-color: var(--viz-accent);
  stop-opacity: var(--anae-viz-grad-bot, 0.02);
}

.viz-bar-stop-edge {
  stop-color: var(--viz-accent);
  stop-opacity: 0.96;
}

.viz-bar-stop-mid {
  stop-color: var(--viz-accent);
  stop-opacity: 0.46;
}

.viz-meter-stop-top {
  stop-color: var(--viz-accent);
  stop-opacity: 0.94;
}

.viz-meter-stop-bot {
  stop-color: var(--viz-accent);
  stop-opacity: 0.2;
}

.viz-grid {
  stroke: var(--anae-viz-grid);
  stroke-width: 0.85;
}

.viz-axis {
  stroke: var(--anae-viz-axis);
  stroke-width: 1;
}

.viz-dashed-ref {
  stroke: color-mix(in srgb, var(--viz-accent) 46%, transparent);
  stroke-width: 1;
  stroke-dasharray: 3 3;
}

.viz-track {
  fill: none;
  stroke: var(--anae-viz-axis);
  stroke-width: 2;
  stroke-linecap: round;
}

.viz-stroke {
  fill: none;
  stroke: var(--viz-accent);
  stroke-width: 1.95;
  stroke-linecap: round;
  stroke-linejoin: round;
  filter: drop-shadow(0 0 3.5px color-mix(in srgb, var(--viz-accent) 55%, transparent));
}

.viz-stroke-cap {
  stroke: var(--viz-accent);
  stroke-width: 1.6;
  stroke-linecap: round;
  filter: drop-shadow(0 0 3px color-mix(in srgb, var(--viz-accent) 65%, transparent));
}

.viz-tap-primary {
  stroke-width: 2.3;
  stroke-linecap: round;
  filter: drop-shadow(0 0 3px color-mix(in srgb, var(--viz-accent) 48%, transparent));
}

.viz-tap-echo {
  stroke-width: 2;
  stroke-linecap: round;
  opacity: 0.86;
}

.viz-gr-wedge {
  fill: color-mix(in srgb, var(--viz-accent) 14%, transparent);
}

.viz-grid-fill {
  fill: var(--anae-viz-grid);
}

.viz-bar {
  stroke-width: 2.2;
  stroke-linecap: round;
}

.viz-handle-halo {
  fill: color-mix(in srgb, var(--viz-accent) 22%, transparent);
  transition: r 0.12s ease;
}

/* Serum-style luminous hollow control ring */
.viz-handle {
  fill: var(--anae-viz-handle-core, var(--anae-viz-bg));
  stroke: var(--viz-accent);
  stroke-width: 1.9;
  filter: drop-shadow(0 0 3px color-mix(in srgb, var(--viz-accent) 62%, transparent));
}

.viz-sub-dot {
  fill: var(--viz-accent);
  opacity: 0.88;
}

.viz-axis-dot {
  fill: var(--anae-viz-muted, var(--anae-text-muted));
}

.viz-meter-on {
  opacity: 0.92;
}

.viz-meter-off {
  fill: var(--anae-viz-grid);
}

.viz-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 1px 2px 0;
  font-size: 9.5px;
  line-height: 1.2;
}

.viz-label {
  color: var(--anae-viz-muted, var(--anae-text-muted));
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.viz-readout {
  font-family: var(--anae-font-mono);
  font-weight: 600;
  color: var(--anae-viz-text, var(--anae-text-primary));
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
</style>
