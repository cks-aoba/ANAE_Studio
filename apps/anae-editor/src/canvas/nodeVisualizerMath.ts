/**
 * Pure DSP curve & coordinate helpers for DAW-style interactive Node Visualizers.
 *
 * All curve computations are deterministic, dependency-free, and unit-tested
 * so every node card renders an accurate visual model of its DSP parameters.
 */

export type VisualizerKind =
  | "oscillator"
  | "filter"
  | "eq"
  | "envelope"
  | "delay"
  | "modal"
  | "sample"
  | "noise"
  | "waveshaper"
  | "dynamics"
  | "pan"
  | "gain"
  | "mixer"
  | "events";

export interface SvgPoint {
  readonly x: number;
  readonly y: number;
}

export function visualizerKindForModule(moduleId: string): VisualizerKind | null {
  switch (moduleId) {
    case "anae.sine":
    case "anae.triangle":
    case "anae.square":
    case "anae.sawtooth":
    case "anae.fm":
    case "anae.lfo":
      return "oscillator";
    case "anae.lowpass":
    case "anae.highpass":
    case "anae.bandpass":
    case "anae.notch":
      return "filter";
    case "anae.parametric-eq":
      return "eq";
    case "anae.reverb":
    case "anae.noise-burst":
    case "anae.gate":
      return "envelope";
    case "anae.delay":
      return "delay";
    case "anae.modal-resonator":
      return "modal";
    case "anae.sample-player":
      return "sample";
    case "anae.white-noise":
    case "anae.pink-noise":
      return "noise";
    case "anae.distortion":
    case "anae.saturation":
      return "waveshaper";
    case "anae.compressor":
    case "anae.limiter":
      return "dynamics";
    case "anae.pan":
      return "pan";
    case "anae.gain":
      return "gain";
    case "anae.mixer":
      return "mixer";
    case "anae.event-source":
      return "events";
    default:
      return null;
  }
}

export function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export function freqToNorm(freq: number, minFreq = 20, maxFreq = 20000): number {
  const safeMin = Math.max(1, minFreq);
  const safeMax = Math.max(safeMin + 1, maxFreq);
  const clamped = clamp(freq, safeMin, safeMax);
  return Math.log(clamped / safeMin) / Math.log(safeMax / safeMin);
}

export function normToFreq(norm: number, minFreq = 20, maxFreq = 20000): number {
  const safeMin = Math.max(1, minFreq);
  const safeMax = Math.max(safeMin + 1, maxFreq);
  const t = clamp(norm, 0, 1);
  return safeMin * Math.pow(safeMax / safeMin, t);
}

/**
 * Second-order analog-prototype magnitude response in dB for visual filter plots.
 * Mirrors WebAudio/DSP biquad behavior cleanly without sample-rate Nyquist warping glitches.
 */
export function filterMagnitudeDb(
  moduleId: string,
  evalFreqHz: number,
  cutoffHz: number,
  qOrResonance: number,
  gainDb = 0,
): number {
  const f = Math.max(1, evalFreqHz);
  const fc = Math.max(10, cutoffHz);
  const r = f / fc;
  const r2 = r * r;

  if (moduleId === "anae.lowpass" || moduleId === "anae.highpass") {
    // Convert resonance dB (-40..+40) into damping Q (0.35..14)
    const clampedRes = clamp(qOrResonance, -24, 24);
    const q = Math.max(0.35, Math.min(14, Math.pow(10, clampedRes / 20) * 0.7071));
    const denom = Math.sqrt((1 - r2) * (1 - r2) + (r / q) * (r / q));
    const mag = moduleId === "anae.lowpass" ? 1 / Math.max(1e-6, denom) : r2 / Math.max(1e-6, denom);
    return clamp(20 * Math.log10(Math.max(1e-4, mag)), -30, 24);
  }

  if (moduleId === "anae.bandpass") {
    const q = Math.max(0.1, Math.min(20, qOrResonance));
    const num = r / q;
    const denom = Math.sqrt((1 - r2) * (1 - r2) + num * num);
    const mag = num / Math.max(1e-6, denom);
    return clamp(20 * Math.log10(Math.max(1e-4, mag)), -30, 18);
  }

  if (moduleId === "anae.notch") {
    const q = Math.max(0.1, Math.min(20, qOrResonance));
    const num = Math.abs(1 - r2);
    const denom = Math.sqrt((1 - r2) * (1 - r2) + (r / q) * (r / q));
    const mag = num / Math.max(1e-6, denom);
    return clamp(20 * Math.log10(Math.max(1e-4, mag)), -30, 12);
  }

  // Parametric peaking EQ
  const q = Math.max(0.1, Math.min(20, qOrResonance));
  const A = Math.pow(10, clamp(gainDb, -24, 24) / 40);
  const bwTerm = r / q;
  const num = Math.sqrt((1 - r2) * (1 - r2) + (bwTerm * A) * (bwTerm * A));
  const denom = Math.sqrt((1 - r2) * (1 - r2) + (bwTerm / A) * (bwTerm / A));
  const mag = num / Math.max(1e-6, denom);
  return clamp(20 * Math.log10(Math.max(1e-4, mag)), -26, 26);
}

/** Generate smooth SVG polyline points for a filter/EQ magnitude curve. */
export function buildFilterCurvePoints(
  moduleId: string,
  cutoffHz: number,
  qOrResonance: number,
  gainDb: number,
  width: number,
  height: number,
  padX = 6,
  padY = 8,
  steps = 64,
): readonly SvgPoint[] {
  const usableW = width - padX * 2;
  const usableH = height - padY * 2;
  const minDb = moduleId === "anae.parametric-eq" ? -24 : -26;
  const maxDb = moduleId === "anae.parametric-eq" ? 24 : 16;
  const points: SvgPoint[] = [];

  for (let i = 0; i <= steps; i += 1) {
    const u = i / steps;
    const freq = normToFreq(u, 20, 20000);
    const db = filterMagnitudeDb(moduleId, freq, cutoffHz, qOrResonance, gainDb);
    const yNorm = clamp((db - minDb) / (maxDb - minDb), 0, 1);
    points.push({
      x: Number((padX + u * usableW).toFixed(2)),
      y: Number((padY + (1 - yNorm) * usableH).toFixed(2)),
    });
  }
  return points;
}

/** Generate waveform points for sine / triangle / square / sawtooth / FM / LFO. */
export function buildOscillatorPoints(
  moduleId: string,
  frequencyOrRate: number,
  ratio: number,
  depth: number,
  width: number,
  height: number,
  padX = 6,
  padY = 9,
  steps = 84,
): readonly SvgPoint[] {
  const usableW = width - padX * 2;
  const midY = height / 2;
  const amp = (height - padY * 2) * 0.45 * (moduleId === "anae.lfo" ? Math.max(0.18, clamp(depth, 0, 1)) : 1);
  const cycles =
    moduleId === "anae.lfo"
      ? 1 + freqToNorm(Math.max(0.1, frequencyOrRate), 0.1, 20) * 3.5
      : 1.4 + freqToNorm(Math.max(20, frequencyOrRate), 20, 8000) * 3.6;

  const points: SvgPoint[] = [];
  for (let i = 0; i <= steps; i += 1) {
    const u = i / steps;
    const phase = u * cycles;
    const frac = phase - Math.floor(phase);
    let sample = 0;

    if (moduleId === "anae.sine" || moduleId === "anae.lfo") {
      sample = Math.sin(phase * Math.PI * 2);
    } else if (moduleId === "anae.triangle") {
      sample = 1 - 4 * Math.abs(Math.round(phase - 0.25) - (phase - 0.25));
    } else if (moduleId === "anae.square") {
      sample = frac < 0.5 ? 0.88 : -0.88;
    } else if (moduleId === "anae.sawtooth") {
      sample = 2 * frac - 1;
    } else if (moduleId === "anae.fm") {
      const mod = Math.sin(phase * Math.PI * 2 * Math.max(0.25, ratio)) * clamp(depth, 0, 10) * 0.65;
      sample = Math.sin(phase * Math.PI * 2 + mod);
    }

    points.push({
      x: Number((padX + u * usableW).toFixed(2)),
      y: Number((midY - sample * amp).toFixed(2)),
    });
  }
  return points;
}

/** Generate transfer curve points for hard-clip distortion or soft tanh saturation. */
export function buildWaveshaperPoints(
  moduleId: string,
  drive: number,
  width: number,
  height: number,
  padX = 8,
  padY = 8,
  steps = 48,
): readonly SvgPoint[] {
  const usableW = width - padX * 2;
  const usableH = height - padY * 2;
  const d = clamp(drive, 1, 10);
  const points: SvgPoint[] = [];
  for (let i = 0; i <= steps; i += 1) {
    const u = i / steps;
    const xIn = u * 2 - 1; // -1..1
    const yOut =
      moduleId === "anae.distortion"
        ? clamp(xIn * d, -1, 1)
        : Math.tanh(xIn * d * 0.75) / Math.tanh(Math.max(1, d * 0.75));
    points.push({
      x: Number((padX + u * usableW).toFixed(2)),
      y: Number((padY + (1 - (yOut + 1) / 2) * usableH).toFixed(2)),
    });
  }
  return points;
}

/** Generate compressor / limiter dB transfer curve (-60..0 dBFS). */
export function buildDynamicsCurve(
  moduleId: string,
  thresholdDb: number,
  ratio: number,
  width: number,
  height: number,
  padX = 8,
  padY = 8,
): { readonly points: readonly SvgPoint[]; readonly knee: SvgPoint } {
  const usableW = width - padX * 2;
  const usableH = height - padY * 2;
  const minDb = -60;
  const maxDb = 0;
  const thr = clamp(thresholdDb, minDb, maxDb);
  const effectiveRatio = moduleId === "anae.limiter" ? 100 : Math.max(1, ratio);

  const mapPt = (inDb: number, outDb: number): SvgPoint => ({
    x: Number((padX + ((inDb - minDb) / (maxDb - minDb)) * usableW).toFixed(2)),
    y: Number((padY + (1 - (outDb - minDb) / (maxDb - minDb)) * usableH).toFixed(2)),
  });

  const outAtZero = thr + (0 - thr) / effectiveRatio;
  const knee = mapPt(thr, thr);
  const points: SvgPoint[] = [mapPt(minDb, minDb), knee, mapPt(0, clamp(outAtZero, minDb, maxDb))];
  return { points, knee };
}

/** Generate deterministic symmetric waveform bar heights (0..1) for Sample Player / Noise. */
export function buildWaveformBars(kind: "sample" | "white" | "pink", barCount = 34): readonly number[] {
  const bars: number[] = [];
  for (let i = 0; i < barCount; i += 1) {
    const u = i / Math.max(1, barCount - 1);
    // Deterministic pseudo-random texture
    const hash = Math.abs(Math.sin(i * 12.9898 + 78.233) * 43758.5453) % 1;
    if (kind === "sample") {
      // Multi-lobe musical audio sample envelope (mirrors reference screenshot!)
      const env =
        Math.exp(-u * 1.4) * 0.45 +
        Math.sin(u * Math.PI * 2.6 + 0.4) ** 2 * 0.52 +
        Math.sin(u * Math.PI * 6.5) ** 2 * 0.14;
      bars.push(clamp(env * (0.72 + hash * 0.28), 0.08, 0.96));
    } else if (kind === "white") {
      bars.push(clamp(0.35 + hash * 0.58, 0.15, 0.95));
    } else {
      // Pink noise 1/f spectral rolloff
      const slope = Math.pow(1 - u * 0.78, 1.35);
      bars.push(clamp(slope * (0.55 + hash * 0.42), 0.1, 0.95));
    }
  }
  return bars;
}

export function pointsToSvgPath(points: readonly SvgPoint[]): string {
  if (points.length === 0) return "";
  return points.map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x} ${pt.y}`).join(" ");
}

export function pointsToClosedAreaPath(points: readonly SvgPoint[], baselineY: number): string {
  if (points.length === 0) return "";
  const first = points[0]!;
  const last = points[points.length - 1]!;
  return `${pointsToSvgPath(points)} L ${last.x} ${baselineY} L ${first.x} ${baselineY} Z`;
}

export function formatHzShort(hz: number): string {
  if (hz >= 1000) return `${(hz / 1000).toFixed(hz >= 10000 ? 1 : 2)} kHz`;
  return `${Math.round(hz)} Hz`;
}
