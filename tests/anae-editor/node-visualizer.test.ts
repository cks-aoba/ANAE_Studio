import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildDynamicsCurve,
  buildFilterCurvePoints,
  buildOscillatorPoints,
  buildWaveformBars,
  buildWaveshaperPoints,
  filterMagnitudeDb,
  freqToNorm,
  normToFreq,
  visualizerKindForModule,
} from "../../apps/anae-editor/src/canvas/nodeVisualizerMath.ts";
import {
  DEFAULT_UI_SCALE,
  formatUiScale,
  isDarkTheme,
  parseStoredTheme,
  parseUiScale,
  STUDIO_THEMES,
} from "../../apps/anae-editor/src/studio/theme.ts";

test("logarithmic frequency mapping round-trips across the audible spectrum", () => {
  for (const hz of [20, 100, 440, 1200, 5000, 20000]) {
    const norm = freqToNorm(hz, 20, 20000);
    assert.ok(norm >= 0 && norm <= 1);
    const back = normToFreq(norm, 20, 20000);
    assert.ok(Math.abs(back - hz) / hz < 1e-6);
  }
});

test("filter magnitude response reflects lowpass, highpass, bandpass, notch, and peaking EQ", () => {
  // Lowpass passes low frequencies and attenuates high frequencies
  assert.ok(filterMagnitudeDb("anae.lowpass", 100, 1000, 0) > -1);
  assert.ok(filterMagnitudeDb("anae.lowpass", 10000, 1000, 0) < -18);

  // Highpass attenuates low frequencies and passes high frequencies
  assert.ok(filterMagnitudeDb("anae.highpass", 100, 1000, 0) < -18);
  assert.ok(filterMagnitudeDb("anae.highpass", 10000, 1000, 0) > -1);

  // Bandpass peaks near center frequency
  assert.ok(filterMagnitudeDb("anae.bandpass", 1000, 1000, 2) > filterMagnitudeDb("anae.bandpass", 100, 1000, 2) + 10);

  // Notch dips sharply at center frequency
  assert.ok(filterMagnitudeDb("anae.notch", 1000, 1000, 4) < -20);
  assert.ok(filterMagnitudeDb("anae.notch", 100, 1000, 4) > -1);

  // Parametric EQ boosts or cuts at center frequency
  assert.ok(filterMagnitudeDb("anae.parametric-eq", 1000, 1000, 2, 12) > 10);
  assert.ok(filterMagnitudeDb("anae.parametric-eq", 1000, 1000, 2, -12) < -10);
});

test("node visualizer curves and themes cover all core DSP categories and default 125% UI scale", () => {
  assert.equal(visualizerKindForModule("anae.sine"), "oscillator");
  assert.equal(visualizerKindForModule("anae.lowpass"), "filter");
  assert.equal(visualizerKindForModule("anae.parametric-eq"), "eq");
  assert.equal(visualizerKindForModule("anae.reverb"), "envelope");
  assert.equal(visualizerKindForModule("anae.sample-player"), "sample");
  assert.equal(visualizerKindForModule("anae.compressor"), "dynamics");
  assert.equal(visualizerKindForModule("anae.subgraph.foo"), null);

  assert.equal(buildOscillatorPoints("anae.sine", 440, 2, 2, 212, 58).length, 85);
  assert.equal(buildFilterCurvePoints("anae.lowpass", 1200, 0, 0, 212, 58).length, 65);
  assert.equal(buildWaveshaperPoints("anae.saturation", 4, 212, 58).length, 49);
  assert.equal(buildDynamicsCurve("anae.compressor", -24, 4, 212, 58).points.length, 3);
  assert.equal(buildWaveformBars("sample", 34).length, 34);

  assert.equal(STUDIO_THEMES.length, 3);
  assert.equal(isDarkTheme("light"), false);
  assert.equal(isDarkTheme("synth"), false);
  assert.equal(isDarkTheme("dark"), true);
  assert.equal(parseStoredTheme("midnight"), "synth");
  assert.equal(parseStoredTheme("sage"), "synth");
  assert.equal(parseStoredTheme("sand"), "light");
  assert.equal(parseStoredTheme("synth"), "synth");
  assert.equal(DEFAULT_UI_SCALE, 1.25);
  assert.equal(formatUiScale(DEFAULT_UI_SCALE), "125%");
  assert.equal(parseUiScale("1.4"), 1.4);
  assert.equal(parseUiScale("invalid"), 1.25);
});
