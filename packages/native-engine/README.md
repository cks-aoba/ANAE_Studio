# ANAE native engine (M2.5-05a)

C++ engine that consumes one prepared `anae-native-plan/1` (see
[NATIVE_PLAN.md](NATIVE_PLAN.md)), compiles it into a real **miniaudio Node Graph**
and renders PCM natively. It is the production candidate selected in
[ADR 0010](../../docs/adr/0010-native-dsp-route-evaluation.md); the Web Audio
renderer in `packages/renderer-webaudio/src/index.ts` is the sound reference.

M2.5-05a closes the four module gaps of the first round (`anae.reverb`,
`anae.modal-resonator`, `anae.compressor`, `anae.limiter`), makes plan swaps take
over render state instead of restarting the sources, adds the Windows shared
library, and aligns the AudioParam event frame rule with Chrome. The render path
only reads prepared state: no JSON parsing, no allocation, no locking. Parsing,
sample decoding, impulse-response construction and node/split/convert
construction happen in `ane_engine_create` / `ane_engine_swap` on the control
side.

- Engine + C ABI: `src/engine.cpp`, `include/anae_native.h`
- Offline runner: `src/main.cpp` (`anae-native-run`)
- Hard self-check: `src/selfcheck.cpp` (`anae-selfcheck`)
- Rebuild: `build.ps1`; rebuild + self-check + evidence: `selfcheck.ps1`
- Readings: `work/m2-5-native-engine/results-engine-05a.json` (05 baseline kept
  in `results-engine.json`)
- Web Audio comparison (owned by the plan/host side):
  `work/m2-5-native-engine/results-compare.json` and the 05a expansion under
  `work/m2-5-native-engine/results-05a/`

## 1. Build

Two pinned dependencies are restored outside the repository. Point the build at
them with environment variables; the defaults keep the workspace copy this
project was developed against, so an existing machine needs no change:

| Dependency | Pin | Where to get it | Default lookup |
| --- | --- | --- | --- |
| Zig | 0.15.2 (clang 20.1.2) | <https://ziglang.org/download/> (Windows x86_64 archive) | `../anae-m2-5-native-dsp/.m25-local/zig-wheel/ziglang/zig.exe` |
| miniaudio | 0.11.26, commit `877ea4a7c2601c7b0f2a44e83dfac42e6470fea6` | <https://github.com/mackron/miniaudio> (`miniaudio.h` plus the two-line `miniaudio.c` wrapper) | `../anae-m2-5-native-dsp/.m25-local/miniaudio/` |

```powershell
# once per machine, when the dependencies are not at the default paths
$env:ANAE_ZIG = "C:\tools\zig-0.15.2\zig.exe"
$env:ANAE_MINIAUDIO_DIR = "C:\tools\miniaudio-0.11.26"

# from the repository root
powershell -File packages/native-engine/build.ps1
```

The build fails with the pinned version, the download location and the variable
name when a dependency is missing, instead of building with a different Zig.

Outputs (fingerprinted in `work/m2-5-native-engine/build/build.json`; the
current build is the authority, older hashes in this file and in the delivery
cards are historical):

| Artifact | Purpose |
| --- | --- |
| `anae-native-run.exe` | offline runner: plan JSON in, PCM16 WAV out |
| `anae-selfcheck.exe` | hard self-check and readings |
| `anae-native.wasm` | AudioWorklet reactor used by the Chrome host |
| `anae-native-run.wasm` | WASI CLI runner |
| `anae-native.dll` | x86_64-windows-gnu shared library used by the Python SDK |

Compile commands (what `build.ps1` runs):

```text
zig cc  -target x86_64-windows-gnu -O2 <MINIAUDIO_DEFS> -c miniaudio.c
zig c++ -target x86_64-windows-gnu -std=c++20 -O2 <MINIAUDIO_DEFS> -I<include> -c src/engine.cpp
zig c++ -target x86_64-windows-gnu -std=c++20 -O2 <MINIAUDIO_DEFS> ... -o anae-native-run.exe
zig c++ -target x86_64-windows-gnu -std=c++20 -O2 <MINIAUDIO_DEFS> ... -o anae-selfcheck.exe
zig c++ -shared -target x86_64-windows-gnu -std=c++20 -O2 <MINIAUDIO_DEFS> \
        -DANE_BUILD_DLL -o anae-native.dll engine-dll.o miniaudio-win.o
# wasm: same but -target wasm32-wasi -DMA_NO_THREADING -fno-exceptions -DANE_ENGINE_NO_TIMING
#       and the engine-only link uses -mexec-model=reactor -Wl,--export-memory
```

`MINIAUDIO_DEFS = -DMA_NO_DEVICE_IO -DMA_NO_ENCODING -DMA_NO_DECODING
-DMA_NO_ENGINE -DMA_NO_RESOURCE_MANAGER`.

`anae-native.dll` is meant for the M2.5-06 Python ctypes binding: it exports
`ane_engine_create`, `ane_engine_render`, `ane_engine_swap`, `ane_engine_stats`,
`ane_engine_destroy` plus the additive diagnostics (`ane_engine_last_error`,
`ane_alloc`, `ane_free`, `ane_engine_render_allocations`,
`ane_engine_plan_info`). The build was smoke-tested by loading it with
`ctypes`, creating the minimal plan, rendering 188 blocks, swapping once and
reading the six stats doubles.

The Zig cache and intermediate objects live in `.migration-local/build/native-engine`;
only the five artifacts above are deliverables. The wasm binary is reproducible
on this machine: rebuilding the unchanged engine sources produced the same
`anae-native.wasm` hash across the 05a runs (the Windows exe hashes vary with
their embedded PDB signature and are re-fingerprinted in `build.json`).

## 2. Run

```powershell
# from the migration root
work/m2-5-native-engine/build/anae-native-run.exe <plan.json> <out.wav>
work/m2-5-native-engine/build/anae-native-run.exe <plan.json> <out.wav> --swap <plan2.json> --swap-block N
```

The runner renders the active plan's `frames` frames, writes a 16-bit PCM WAV
(same `encodePcm16` rounding rule as `packages/renderer-webaudio/src/wav.ts`) and
prints exactly one JSON line:

```json
{"engine":"native","plan":"...","blocks":188,"frames":24000,"maxBlockUs":14.1,
 "overBudget":0,"nodes":2,"connections":1,"sha256":"...","peak":0.45,"rms":0.31,
 "renderAllocations":0}
```

`blocks` counts `ane_engine_render` calls (`ceil(frames/blockFrames)` without a
duration-changing swap), `nodes` / `connections` are the prepared plan
nodes/connections (internal splitter and converter nodes are not counted),
`sha256` is the WAV file hash, `renderAllocations` is the number of heap
allocations observed inside the render path (must be 0). With `--swap` the runner
follows the replacement's duration: it extends the output when the new plan is
longer, and stops plus trims the WAV when the new plan ends at or before the
current position; `frames` in the report and WAV is the number of frames actually
rendered. On failure the runner prints
`{"engine":"native","plan":"...","error":"<CODE>: ..."}` and exits 2.

```powershell
# hard self-check + evidence + merged readings
powershell -File packages/native-engine/selfcheck.ps1            # rebuilds first
powershell -File packages/native-engine/selfcheck.ps1 -SkipBuild # reuse build
# 05a delivery reading (keeps results-engine.json untouched)
powershell -File packages/native-engine/selfcheck.ps1 -SkipBuild -ResultsFile results-engine-05a.json
```

`selfcheck.ps1` writes:

- `work/m2-5-native-engine/selfcheck/plans/*.json` - the self-check plans
- `work/m2-5-native-engine/selfcheck/results-selfcheck.json` - per-check readings
- `work/m2-5-native-engine/evidence/*.wav` + `runner-*.jsonl` - runner evidence
- `work/m2-5-native-engine/evidence/tech-leader-swap/results.json` - swap probe
- `work/m2-5-native-engine/results-engine.json` (default) or the file selected
  with `-ResultsFile`

## 3. Prepared plan consumption

The engine implements the `anae-native-plan/1` contract from
[NATIVE_PLAN.md](NATIVE_PLAN.md) strictly:

- required top level: `schemaVersion`, `graph` (expanded SoundGraph 0.2.0),
  `sampleRate`, `blockFrames`, `channels` (1/2), `frames`, `assets`; `seed`
  falls back to `graph.seed`. `frames` must be `round(durationSeconds*sampleRate)`.
- every `moduleId` must start with `anae.` and not `anae.subgraph.`; unknown
  module ids/versions fail with `UNKNOWN_MODULE`, invalid or missing parameters
  fail with `INVALID_GRAPH` (never silence).
- nodes are compiled in execution order; audio cycles fail create. Control
  (LFO) and event edges may point at a later node. Every connection port is
  validated against the module definitions in `packages/sdk/src/builtin-modules.ts`.
- `graph.timeline` `trigger` events are consumed for gate `open`/`close` and
  sample-player `start`/`stop`; `parameter.set` timeline entries are ignored,
  exactly like the Web Audio renderer (parameters must be materialised in the
  graph snapshot).
- assets are session data: `handle == sampleId`, `pcmBase64` is interleaved
  float32 little-endian. The engine never opens a file.
- the last block may be shorter than `blockFrames`; rendering past `frames` writes
  silence without error.
- event and automation boundary frames follow Chrome's AudioParam timeline:
  the first frame at which an event applies is `ceil(timeSeconds * sampleRate)`
  (no epsilon), and linear ramps evaluate `clamp(frame / sampleRate, t0, t1)`.
  Gate events use this rule; the 05a fix removed a one-sample early `0.14 s`
  close (see section 8).

## 4. C ABI

`include/anae_native.h`, exactly the five M2.5-05 functions:

```c
void* ane_engine_create(const char* plan_json, size_t length);    /* control side */
int   ane_engine_render(void* engine, float* out, int frames);    /* audio side   */
int   ane_engine_swap(void* engine, const char* plan_json, size_t length); /* block boundary */
void  ane_engine_stats(void* engine, double* out_stats, int count);
void  ane_engine_destroy(void* engine);
```

Return conventions:

| Call | Result |
| --- | --- |
| `create` | engine pointer, `NULL` on failure; reason via `ane_engine_last_error()` |
| `render` | `0` success, `-1` NULL arg, `-2` frames <= 0, `-3` frames > plan.blockFrames, `-4` internal graph error. Writes `frames*channels` interleaved float32; past-plan frames become silence |
| `swap` | `0` success; `-1` NULL engine; `-2` invalid plan (reason via `ane_engine_last_error()`); `-3` valid plan that changes `sampleRate` / `blockFrames` / `channels`. The plan takes effect at the next render block and takes over compatible node state; the replacement's `frames` becomes the reported duration as soon as `swap` returns (M2.5-05b); a failed swap leaves the running plan and its duration untouched |
| `stats` | **`void`** (no return code). Six doubles in NATIVE_PLAN order: prepared nodes, prepared connections, rendered blocks, max block microseconds, blocks over budget, swaps published. NULL arguments / count <= 0 are ignored |
| `destroy` | frees the active plan and any retired/pending plan |

`ane_engine_stats` returns `void` in both the declaration and the definition;
earlier M2.5-05 draft comments described an integer return code. The M2.5-06
binding must be written against the real symbol (verified with
`ctypes`/`GetProcAddress`), and the header and plan document now say so.

Additive, non-render-path diagnostics used by the runner and the WASM host:
`ane_engine_last_error`, `ane_alloc`, `ane_free`, `ane_engine_plan_info`
(`[sampleRate, blockFrames, channels, published frames]`),
`ane_engine_render_allocations`. The five contract entry points are unchanged.

`ane_engine_plan_info()[3]` is the duration of the **published** plan, not the
duration frozen at `create`: `create` publishes the initial plan, and a
successful `swap` publishes the replacement together with its `frames` at the
moment it returns — before that plan renders its first block. Playback position
is engine-global and continues across the swap; each render call derives the
8 ms fade-in / 8 ms tail fade and the past-the-end silence from that position and
the published `frames`. Lengthening therefore cancels an in-progress tail fade
and keeps sounding to the new end; shortening applies the new tail from the
current position and writes silence immediately once the position is at or past
the new end. The M2.5-05b self-check group `swapDuration` pins these readings.

Threading: `create`/`swap`/`destroy`/`stats` are control side; `render` may run
on any thread with preallocated buffers. `swap` publishes atomically and must be
called at a block boundary (as NATIVE_PLAN states); the retired plan is freed by
the control side on a later `swap`/`destroy`, never inside `render`.

### WASM host contract

`anae-native.wasm` is a `wasm32-wasi` **reactor** module: instantiate it with the
usual `wasi_snapshot_preview1` imports (this module imports `fd_close`,
`fd_prestat_get`, `fd_prestat_dir_name`, `fd_seek`, `fd_write`, `proc_exit`),
call `_initialize()` once, then use the exports. `memory` is exported; copy plan
JSON into it with `ane_alloc`, render into an `ane_alloc` buffer, read
`ane_engine_stats` from another. The wasm build disables block timing
(`-DANE_ENGINE_NO_TIMING`): `stats[3]`/`stats[4]` are 0 and the AudioWorklet host
measures wall time itself. `render` returns the same codes and still writes
silence past the plan's frames. The wasm artifact for M2.5-05a is
`c64f0ac6...` (section 1); the host-side Chrome worklet re-run is owned by the
plan/host side.

### Windows shared library host contract

Load `anae-native.dll` (same directory as the Python module or an absolute
path), declare the five function pointers plus the diagnostics with ctypes and
keep the Python `bytes` plan alive for the duration of `create`/`swap`. The
engine allocates its own copies of everything it needs; `ane_alloc`/`ane_free`
exist only for hosts that pass plans through linear memory (WASM).

## 5. Module coverage (27 modules / 28 versions implemented)

All 28 registered versions load and render. The columns distinguish the three
evidence levels: **loadable** (plan validates and the node is prepared),
**audible** (a self-check proves non-silent output or, for control-only modules,
that it drives sound), and **Web Audio compared** (a version exercised by the
four long-standing comparison plans whose official result is
`work/m2-5-native-engine/results-compare.json`). The 05a module comparison
expansion (all 28 versions) is owned by the plan/host side and lives under
`work/m2-5-native-engine/results-05a/`.

| Version | Native algorithm | Loadable | Audible check | Web Audio compared |
| --- | --- | --- | --- | --- |
| `anae.sine@0.1.0` | double phase accumulator, `sin(2 pi phase)` per sample | yes | minimal | yes (`minimal`) |
| `anae.triangle@0.1.0` | Blink band-limited periodic-wave tables (4096-point, 36 ranges, K-rate linear interpolation) | yes | alignedModules | no |
| `anae.square@0.1.0` | Blink periodic-wave tables with the truncated-series peak normalisation (0.8482x) | yes | alignedModules | no |
| `anae.sawtooth@0.1.0` | Blink periodic-wave tables; the half-cycle phase convention comes from the coefficients | yes | alignedModules | no |
| `anae.fm@0.1.0` | two sine operators, per-sample carrier/modulator phase, depth as modulation index, instantaneous frequency clamped to `[-nyquist, +nyquist]` (M2.5-05b fix) | yes | alignedModules | no |
| `anae.white-noise@0.1.0` | exact mulberry32/Tonic-style port, FNV-1a seed `seed:nodeId:white` | yes | noise | no |
| `anae.pink-noise@0.1.0` | same one-pole pink chain in double precision | yes | noise | no |
| `anae.noise-burst@0.1.0` | same seeded white noise + quadratic envelope, same buffer length formula | yes | noise | no |
| `anae.sample-player@0.1.0` | one-shot from frame 0, immutable float32 asset | yes | samples | yes (`sample-two-instances`) |
| `anae.sample-player@0.2.0` | start/stop/loop transport, events merged timeline-then-connection, frame-rounded scheduling, voice list | yes | samples | yes (`sample-two-instances`) |
| `anae.gain@0.1.0` | per-sample level automation x (1 - depth/2 + LFO sample) when modulated | yes | minimal | yes (`minimal`) |
| `anae.pan@0.1.0` | StereoPannerNode equal-power spec (mono and stereo input formulas) | yes | moduleSmoke | no |
| `anae.mixer@0.1.0` | 1-8 input buses, channel-aware sum in port order, double accumulation | yes | sharedModulation | yes (`shared-modulation`) |
| `anae.gate@0.1.0` | event table, gain exactly 0/1 from the event frame on | yes | events | yes (`events`) |
| `anae.lfo@0.1.0` | control source, `depth/2 * sin(2 pi rate t)`, explicit splitter fan-out | yes | sharedModulation | yes (`shared-modulation`) |
| `anae.event-source@0.1.0` | compile-time event table, no audio node | yes | events | yes (`events`) |
| `anae.lowpass@0.1.0` | RBJ biquad, Q parameter interpreted in dB (Web Audio spec) | yes | moduleSmoke | no |
| `anae.highpass@0.1.0` | RBJ biquad, Q in dB | yes | moduleSmoke | no |
| `anae.bandpass@0.1.0` | RBJ band-pass, constant 0 dB peak gain | yes | moduleSmoke | no |
| `anae.notch@0.1.0` | RBJ notch | yes | moduleSmoke | no |
| `anae.parametric-eq@0.1.0` | RBJ peaking (dB gain) | yes | moduleSmoke | no |
| `anae.distortion@0.1.0` | Blink 4x WaveShaper chain (two 2x half-band up/down-samplers, 192-frame latency) + 4096-point hard-clip curve | yes | moduleSmoke | yes (host `distortion`) |
| `anae.saturation@0.1.0` | same 4x chain + 4096-point tanh curve | yes | moduleSmoke | yes (host `saturation`) |
| `anae.delay@0.1.0` | dry/wet + feedback; feedback loop uses the reference compensation: wet tap `round(timeMs*sr/1000) - 128`, re-entry `round(timeMs*sr/1000)` (48 kHz: 1792/1920) | yes | alignedModules | no |
| `anae.reverb@0.1.0` | generated unit-energy IR + zero-latency staged FFT convolution + dry/wet | yes | newModules:reverb | host side (`reverb`) |
| `anae.modal-resonator@0.1.0` | four-mode unit-energy IR + zero-latency staged FFT convolution x gain | yes | newModules:modal-resonator | host side (`modal-resonator`) |
| `anae.compressor@0.1.0` | Blink DynamicsCompressor port (6 ms look-ahead, knee 0, attack 3 ms, release 100 ms) | yes | newModules:compressor | host side (`compressor`) |
| `anae.limiter@0.1.0` | DynamicsCompressor (ceiling, ratio 20, attack 1 ms, release 50 ms) + 4096-point ceiling curve | yes | newModules:limiter | host side (`limiter`) |

### The four 05a modules

- **`anae.reverb@0.1.0`** - the impulse response is a deliberate
  re-implementation of `reverbImpulse()` in the Web Audio renderer:
  length `ceil(tailSeconds * plan.sampleRate)`, seeded
  `randomSequence(FNV-1a("seed:nodeId:reverb"))`, `exp(-6.907755*i/length)`
  decay, unit-energy normalisation with the reference's float32 rounding order.
  Convolution uses the same zero-latency scheme as Chrome's `ConvolverNode`
  (direct 128-tap first stage, then FFT stages 256/512/.../16384 with the stage
  offset absorbed by the FFT block latency; a stage whose offset exceeds its
  chunk size gets an explicit pre-delay). Output = `(1-wet)*in + wet*conv(in)`;
  a mono IR convolves each input channel independently. No algorithmic reverb.
- **`anae.modal-resonator@0.1.0`** - the four inharmonic modes of
  `modalImpulse()` (ratios `1, 2.756, 5.404, 8.933`, amplitudes
  `1, 0.55, 0.35, 0.22`, T60 decay, modes at/above `0.98*nyquist` skipped,
  unit-energy normalisation), convolved by the same zero-latency FFT bank and
  multiplied by `gain`.
- **`anae.compressor@0.1.0`** - a port of Blink's `DynamicsCompressor`
  (`third_party/blink/renderer/platform/audio/dynamics_compressor.cc`, BSD
  license): static knee/ratio curve, adaptive release, automatic makeup gain
  and the 6 ms pre-delay look-ahead, so the output has the same 288-frame
  (48 kHz) group delay as Chrome's `DynamicsCompressorNode`. Parameters:
  `threshold` (-60..0 dB), `ratio` (1..20); knee/attack/release are the
  renderer's constants.
- **`anae.limiter@0.1.0`** - the same compressor with
  `threshold = ceiling`, `ratio = 20`, `attack = 1 ms`, `release = 50 ms`,
  followed by a 4096-point hard-clip curve at `10^(ceiling/20)` with linear
  interpolation and no oversampling, exactly like the reference
  `DynamicsCompressorNode` + `WaveShaperNode`.

## 6. Swap semantics and state takeover

`ane_engine_swap` parses and compiles the replacement plan first (a failure
returns an error and leaves the engine untouched), then copies the render state
of every node whose **`node.id + moduleId@version`** also exists in the newest
prepared plan:

| Node state carried across the swap |
| --- |
| oscillator / FM carrier + modulator phase and sample clock |
| LFO phase and sample clock |
| noise PRNG state and pink-filter / burst index |
| biquad history; coefficients come from the new plan |
| delay-line contents; the ring is sized for the module's maximum legal time, so the whole history is carried and a lengthening retime can read it (M2.5-05e) |
| sample-player transport position, active voice, event cursor |
| gate open state and event cursor recomputed for the new event table |
| convolution delay lines, FFT input/output/overlap state |
| compressor pre-delay buffers, detector, gain and metering state |
| engine-global playback position; the 8 ms fade envelope is recomputed from that position and the published plan's `frames` on every render call |

The replacement is then published together with its duration and takes effect at
the next block boundary; the previous plan is reclaimed by the control side. The
render path is unchanged: no allocation, no lock, no parse.

### Swap duration (M2.5-05b)

`ane_engine_plan_info()[3]` reports the **published** plan's `frames`. On a
successful swap the new duration is visible when the call returns, and rendering
applies it at the current playback position from the next block on. The 8 ms
fade-in (which only affects the project start at position 0) and the 8 ms tail
fade ending at `frames` are derived from that position and the published
duration; every sample at or past `frames` is silence. A lengthening swap
cancels an in-progress tail fade; a shortening swap starts the new tail at the
current position, or silences immediately when the position is already past the
new end. A block that crosses the end renders the audible remainder and then
zeros. A rejected swap keeps both the running plan and the old duration.

Readings (`anae-selfcheck` `swapDuration`, 48 kHz, 330 Hz sine at gain 0.45,
`work/m2-5-native-engine/results-engine-05b.json`):

| Scenario | Reading |
| --- | --- |
| 512 -> 1024 swap at frame 64 | `plan_info` 512 -> 1024 on return; frames 512..576 peak 0.449913 equals a continuous 1024-plan render (max diff 0); silence from 1024; last frame abs 2.4e-4 |
| 1024 -> 512 swap at frame 64 | `plan_info` 1024 -> 512 on return; frames 64..512 byte-identical to a continuous 512-plan render (max diff 0); silence from 512 (peak 0) |
| 1024 -> 512 at frame 600 (past the new end) | old plan sounds up to 600 (peak 0.449913); the first block after the swap is silence |
| 512 -> 500 at frame 384, 128-frame crossing block | 116-frame shortened tail matches a continuous 500-plan render (diff 0), zeros from 500 and for the next block |
| consecutive swaps 512 -> 768 at 64, -> 640 at 320, -> 1024 at 576 | each `plan_info` value visible on return (768 / 640 / 1024), 3 swaps published; piecewise-analytic envelope error 4.0e-8, silence past 1024 |
| rejected swaps (bad JSON, changed blockFrames) | -2 `INVALID_SCHEMA`, -3 `INVALID_GRAPH`; duration stays 1024; remaining audio byte-identical; 0 swaps published |
| identical-plan swap (512) | byte-identical to an uninterrupted render (diff 0); duration unchanged |
| gain-only swap (0.45 -> 0.225, 512) | before-boundary diff 0, after-boundary max error 0 LSB; duration unchanged |
| two engines (512 -> 1024 and 1024 -> 2048) | independent durations; A silent from 1024 while B still sounds (peak 0.45 in 1024..1664) and ends at 2048; both byte-identical to continuous renders |

The independent probe is `python -B work/m2-5-native-binding/probe-tl-native-boundaries.py`:
after the fix both `nativeSwap` rows report the new frames and
`windowMatchesReference: true` (512 -> 1024 actual peak 0.449913, matching the
replacement reference; 1024 -> 512 actual peak 0 and reference peak 0).

Readings (`anae-selfcheck` `swap` + `swapContinuity`, 48 kHz, 128-frame blocks,
`work/m2-5-native-engine/results-engine-05a.json`):

| Scenario | Reading |
| --- | --- |
| identical plan swap, 375 Hz at block 4 (whole-cycle boundary) | bit-identical to a continuous render, boundary step equals steady-state step |
| identical plan swap, 330 Hz at block 10 = frame 1280 (not a whole cycle) | byte-identical (`maxAbsDifference = 0`), probe `byteIdentical: true` |
| gain-only change (0.45 to 0.225) at frame 1280 | 0 LSB error; expected/actual boundary sample both `-0.213987723`; probe max error **1 LSB** |
| stateful graph (noise PRNG + gate + sample transport + biquad + delay), 4 swaps | byte-identical, 4 swaps published |
| 3 consecutive swaps of the same plan | byte-identical, 3 swaps published |
| rejected swap (invalid JSON, then invalid reverb parameter) | returns `-2` with `INVALID_SCHEMA` / `INVALID_GRAPH`; later audio remains byte-identical to the uninterrupted render; 0 swaps published |

The gate probe is `python -B work/m2-5-native-engine/probe-swap-continuity.py`
and now exits 0.

## 7. Hard self-check readings

`anae-selfcheck` (17 groups, all pass, `renderAllocations = 0` everywhere):

| Check | Reading |
| --- | --- |
| 1. minimal sine to gain (0.5 s, 48 kHz, 128-frame blocks) | 220.0000002 Hz (error 1.9e-7 Hz), peak 0.5 (error 0), max abs error vs analytic 3.2e-8, 188 blocks |
| 2. shared modulation: one LFO to two `modulationIn` | max abs error 1.8e-7; 1.29999995 at the modulation maximum, 0 at the minimum |
| 3. event frames (gate) | timeline triggers: open 5856, close 8256; same-instant order: close at frame 6721 wins, 0 after it (Chrome `ceil(t*sr)` rule) |
| 4. sample player | 0.2.0 transport: starts 960 / 2400, natural end + loop + stop exact (max abs error 0); 0.1.0 one-shot max abs error 1.5e-8 |
| 5. two engines, interleaved renders | 0 / 0 difference vs single renders; plans differ by 0.999 |
| 6. block-boundary swap (375 Hz, block 4) | identical-plan swap max diff 0, boundary step 0.024534; parameter swap max error 3.5e-8, new plan active on the first block |
| 7. swap state takeover (see section 6) | identical/gain-only/stateful/multiple/failed swap readings as above |
| 7b. swap duration (M2.5-05b, see section 6) | lengthen/shorten/shorten-past-end/crossing-block/consecutive/rejected/identical/gain-only/two-instance readings as above; all `renderAllocations = 0` |
| 8. noise bit-identity | white/pink/noise-burst: 0 differing samples vs the reference algorithm (after the 05a FNV/PRNG UB fix) |
| 9. the four 05a modules | reverb peak 0.539 / RMS 0.321; modal peak 39.05 / RMS 24.96 (resonant sine, unit-energy IR); compressor peak 0.390 / RMS 0.265; limiter peak 0.50119 <= ceiling 0.50119; reverb tail RMS 0.01255 and modal tail RMS 0.00617 at 100 ms after a 30 ms burst |
| 10. module smoke graph (all pre-05a modules, stereo pan) | peak 0.0502, RMS 0.0129, all finite, L/R differ by 0.0137 |
| 11. performance graph (62 nodes) | 375 blocks, worst block 60.1 microseconds vs budget 2666.7, 0 over budget, 0 allocations |
| 12. explicit errors | invalid reverb wet/tail, modal frequency/decay, compressor ratio, limiter ceiling -> `INVALID_GRAPH`; unknown module/version -> `UNKNOWN_MODULE`; runner exits 2 with the same error |
| 13. M2.5-05b aligned modules | FM: 3/9600 samples differ from the analytic symmetric-clamp model by 5.3e-16, 41.92% negative instantaneous-frequency samples; delay: 0 differing samples vs the independent loop model, impulse probe first wet echo +1792 frames and first feedback echo +1920 frames; triangle/square/sawtooth: 0 differing samples vs the band-limited table model, table-vs-Fourier-series residual 1.2e-7 / 1.9e-7 / 8.3e-8, 55.0000 / 55.0000 / 55.0028 Hz measured |

Performance (62 prepared nodes / 61 connections, 1 s, 375 blocks of 128 frames,
3 consecutive runs in the final build):

| Run | Blocks | max block microseconds | mean block microseconds | total microseconds | over budget |
| --- | --- | --- | --- | --- | --- |
| 1 | 375 | 57.9 | 26.0 | 9,767.9 | 0 |
| 2 | 375 | 40.3 | 25.8 | 9,679.0 | 0 |
| 3 | 375 | 60.1 | 26.0 | 9,756.5 | 0 |

The worst observed block is 8.4% of the 2,666.7 microsecond budget; the spread
between runs is host scheduling noise, not graph cost. (The readings are
re-measured on every `selfcheck.ps1` run; `results-engine-05a.json` holds the
delivery run.)

## 8. Bug fixes shipped with 05a

- **FNV-1a / mulberry32 seeds** - the seed hash and the PRNG multiply were
  written with `static_cast<int32_t>(x) * static_cast<int32_t>(y)`, which is
  signed 32-bit overflow (undefined behaviour). clang -O2 folded the hash to a
  wrong constant, so every noise seed (and therefore every reverb IR) was
  wrong. The engine now uses explicit modulo-2^32 unsigned arithmetic exactly
  like JavaScript `Math.imul`; white/pink/noise-burst and reverb/modal-
  resonator now match the Web Audio reference (the host side measured
  reverb, modal-resonator, pink-noise and noise-burst byte-identical, white
  noise within 1 LSB from the float32 gain stage).
- **AudioParam event frames** - gates used `ceil(t*sr - 1e-9)`, which moved a
  `0.14 s` close one sample early (`0.14*48000 = 6720.000000000001`). Gate
  events and envelope/automation evaluation now use Chrome's rule
  (`ceil(t*sr)` for event frames, ramps evaluated at `clamp(frame/sr, t0, t1)`);
  the host side measured gate/event-source drop from 12466 LSB to 1 LSB and
  envelope-automation from 233 LSB to 5 LSB.
- **`ane_engine_stats` documentation** - the header promised integer return
  codes for a `void` function; the header, NATIVE_PLAN and README now document
  the real symbol.
- **Swap state takeover** - see section 6.
- **Swap duration (M2.5-05b)** - `Engine.totalFrames` was fixed at creation, so a
  plan swap changed the audio source but not the render window: 512 -> 1024
  stayed silent after frame 512 and 1024 -> 512 kept sounding past the new end,
  while `ane_engine_plan_info` reported the old duration. A successful
  `ane_engine_swap` now publishes the replacement's `frames` with the plan (the
  visible point is the successful return; rendering uses it from the next block),
  and the per-sample fade/out-of-range rule is derived from the engine-global
  playback position plus the published duration. The offline runner follows the
  swapped duration (extends or trims its render window). See section 6.

## 9. Web Audio parity (plan/host side `compare-wav.py`)

The four long-standing prepared plans under `work/m2-5-native-engine/plans/`
remain **4/4 within tolerance** (max 1 LSB, no timing/phase offset); see
`work/m2-5-native-engine/results-compare.json` and section 7 of the M2.5-05
delivery. The 05a expansion to all 28 versions is owned by the plan/host side:
`work/m2-5-native-engine/plans-05a/`, `reference-05a/` (Chrome headless
references) and `results-05a/`. That matrix is the authority for per-version
tolerances; this engine records its own hard self-check only.

Known per-module differences that the tolerance matrix must keep (state after
M2.5-05b; read-only matrix under `compare-wav.py --set 05a`):

| Module | Difference |
| --- | --- |
| triangle / sawtooth | **aligned in M2.5-05b**: native renders the Blink periodic-wave tables; frozen reference comparison max 1 LSB. No registered difference remains |
| square | **aligned in M2.5-05b with a residual**: native renders the Blink periodic-wave tables (0.8482x normalisation) and matches the table model bit-exactly; against the frozen reference the band-limited edge still shows max 3 LSB / RMS 0.252 (151/24000 samples), one LSB above the frozen 2 LSB bound. Table generation, culling counts and normalisation were verified against the defining Fourier series, so the residual is a reference-table detail that the model does not reproduce; registered as the only oscillator difference |
| fm | **fixed clamp semantics in M2.5-05b**: instantaneous frequency is clamped to `[-nyquist, +nyquist]`, so the 41.92% negative-frequency samples integrate backwards; frozen comparison max 13,106 -> 4 LSB, RMS 6,400.8 -> 1.58 (up to 4 LSB now comes from the wavetable-vs-analytic sine operators of the two operators) |
| distortion / saturation | **aligned in M2.5-05c**: `src/blink_oversampling.h` ports Chrome's `oversample = "4x"` path (two 2x half-band up-samplers, the 4096-point curve at 4x, two 2x half-band down-samplers, 192-frame chain latency). Frozen comparison max 3981/7017 -> 1 LSB, RMS 2706/4888 -> 0.194/0.088 |
| delay | **aligned in M2.5-05b**: feedback loops use the reference compensation (wet tap `T-128`, feedback re-entry `T`), so the first wet echo lands at 1792 frames and the echo train repeats at 1920. Frozen comparison max 5940 -> 1 LSB, RMS 3030.7 -> 0.115, 315/24000 samples; self-check impulse probe confirms both taps |
| sine with envelopes | analytic sine vs Chrome wavetable; a frequency sweep accumulates a few LSB of phase difference (5 LSB max on the 05a envelope plan). Not changed in 05b by decision: the residual is Chrome's float32 AudioParamTimeline ramp evaluation, registered as a host numerical difference |

## 10. Licenses

The complete third-party statements, the pinned upstream fingerprint and the
verification command live in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
`build.ps1` copies that file into `work/m2-5-native-engine/build/` next to every
binary artifact, and records its SHA-256 in `build.json` so a distributor can
prove which notice shipped with which build.

| Component | License | Use |
| --- | --- | --- |
| miniaudio 0.11.26 (commit `877ea4a7c2601c7b0f2a44e83dfac42e6470fea6`) | public domain (Unlicense) or MIT-0, at your option; the full text is embedded at the end of `miniaudio.h` | node graph, buses, PCM helpers |
| Blink `DynamicsCompressor` algorithm (Chromium `third_party/blink/renderer/platform/audio/dynamics_compressor.cc`, pinned commit `39095d03d67beb956ec7983cb4a51833536dc894`, file SHA-256 `be48c17c9d4039cd608269130e87c164cf8ea82f18c7a551fcadd92a37db2a13`, BSD 3-Clause style) | BSD 3-Clause style; the copyright notice, conditions and disclaimer are reproduced in the source header of `src/engine.cpp` and in full in `THIRD_PARTY_NOTICES.md` | behavioural port behind `anae.compressor@0.1.0` and `anae.limiter@0.1.0` |
| Blink `PeriodicWave` oscillators (Chromium `third_party/blink/renderer/modules/webaudio/periodic_wave_handler.cc` SHA-256 `940a3fad...` and `oscillator_handler.cc` SHA-256 `a34fc084...`, same pinned commit) | BSD 3-Clause style, reproduced in `THIRD_PARTY_NOTICES.md` | behavioural port behind `anae.triangle@0.1.0`, `anae.square@0.1.0`, `anae.sawtooth@0.1.0` (`src/blink_periodic_wave.h`) |
| Blink `FFTConvolver` / `ReverbConvolver` partition scheme (Chromium, BSD-style) | algorithm/partition scheme only; no Chromium code is linked or copied | zero-latency staged FFT convolution scheme implemented from scratch |

No DaisySP, LabSound, libnyquist or other third-party DSP library is linked:
the sine oscillator, noise generators, biquads, waveshapers and delay are
implemented in `src/engine.cpp` from the formulas in
`renderer-webaudio/src/index.ts` and the Web Audio specification; the
triangle / square / sawtooth oscillators are the Chromium periodic-wave
behavioural port. The reference implementation itself is read-only for this
package.

## 11. Known gaps / risks

- The module comparison for 28 versions is host-side work; the engine-side
  evidence is the hard self-check plus the four-plan comparison. The plan/host
  side's frozen 05a matrix reports **27/30** fixture plans within the pre-written
  tolerance after M2.5-05c (was 25/30 after 05b, 22/30 after 05a); the three remaining rows are square (3
  LSB, see §9), FM (4 LSB, improved from 13,106), distortion / saturation (4x
  oversampling chain not implemented) and the envelope-automation plan
  (Chrome float32 timeline evaluation, deliberately not chased).
- `src/blink_periodic_wave.h` generates 36 float32 tables (about 590 kB per
  waveform) once per process and sample rate, on the control side. Plan creation
  therefore allocates and takes a few milliseconds for the first
  triangle/square/sawtooth node; the render path only reads the tables and the
  `swap` state takeover carries the table position (`virtualReadIndex`).
- The FM operator still uses analytic sines while Chrome uses wavetable sine
  operators; that is the difference behind the remaining 4 LSB / 1.58 RMS of the
  fm plan (the clamp-semantics bug is fixed).
- The `ane_engine_swap` state takeover is defined on `node.id + moduleId@version`
  and block-aligned calls; swapping to a plan with a different node list keeps
  the compatible nodes only, and non-matching nodes start from a clean state.
  `swap` must not run concurrently with `render` (the contract calls it at a
  block boundary; the engine keeps the single control thread assumption).
- A duration-extending swap that happens after the playback position already
  passed the previous end still sounds to the new end (duration, tail fade and
  out-of-range silence follow the published plan), but the graph is not advanced
  while the engine renders post-end silence, so node-internal clocks resume from
  the last rendered sample rather than a continuous time line. Swap before the
  old end for phase-exact continuity (the `swapDuration` readings cover that
  case).
- If `asset.sampleRate != plan.sampleRate`, the engine linearly resamples; the
  reference relies on Chrome's `AudioBufferSourceNode` resampler, so that case is
  tolerance-only. All comparison plans use 48 kHz assets.
- `parameter.set` timeline entries are ignored (the plan must carry the final
  parameters/envelopes); this matches the Web Audio renderer.
- WASM stats block timing is disabled (`ANE_ENGINE_NO_TIMING`); the host
  measures wall time. WASM is a reactor module and requires `_initialize()`.
- No realtime device output in this engine: the offline runner renders to WAV and
  the AudioWorklet host drives `ane_engine_render` per quantum. Linux native and
  Godot are out of scope (M6-02 for Godot).
- The engine is single-threaded on the render side.

## 12. M2.5-05e delay history (compatible swap)

M2.5-05e fixes a silent first block when a compatible swap lengthens an existing
`anae.delay` node. The ring is allocated once, on the control side in `create`,
for the module's maximum legal time (`anae.delay@0.1.0` timeMs 10-1000 ms, so
`ceil(1000 ms * sampleRate / 1000) + 2 = sampleRate + 2` frames per channel:
48 002 float32 samples / 192 008 B per channel at 48 kHz, 384 016 B stereo)
instead of the prepared plan's current tap. A compatible `swap` copies the whole
ring on the control side, so the new tap reads the history it addresses. The
render loop is untouched and `renderAllocations` stays 0. A plan above the
public maximum is rejected with `INVALID_GRAPH` instead of allocating an
unbounded ring. See `ABI.md` ("State carried across a compatible swap") for the
contract wording, including the feedback piecewise semantic.

Readings (`work/m2-5-native-engine/results-05e/README.md`, 48 kHz, fully wet,
no feedback, same node retimed at frame 2048):

| Case | Before M2.5-05e | After |
| --- | --- | --- |
| 10.0078125 -> 10.0078125 ms | 0/128 different, peak 0.349901 | 0/128, peak 0.349901 (max diff 0) |
| 40.0078125 -> 10.0078125 ms | 0/128, peak 0.349901 | 0/128, peak 0.349901 (max diff 0) |
| 10.0078125 -> 40.0078125 ms | **128/128 different, peak 0** | **0/128, peak 0.34992140 = continuous control** |

`anae-selfcheck` group `delayHistory` has 11 cases: 10 PCM comparisons with
`maxAbsDifference = 0` (same/lengthen/shorten/fractional/ring boundary/feedback
piecewise/instance isolation) plus the module-maximum rejection case; all report
`renderAllocations = 0`. Measured per-instance marginal ring cost 211 968 B
(float32 payload 192 008 B, rest is Windows heap rounding), control-side swap
~19.65 µs (192 KB ring copy), slowest matrix block 19.6 µs against the 2666.7 µs
budget. Chrome AudioWorklet evidence (218 assertions, worklet==Windows DLL
bit-exact) and the unchanged frozen 30-plan / 05-slice regressions are in the
same directory.

## 13. Files

```
packages/native-engine/
  NATIVE_PLAN.md          plan contract + engine ABI (upstream, read-only)
  README.md               this file
  ABI.md                  C ABI contract (duration visible point, swap semantics)
  THIRD_PARTY_NOTICES.md  distribution notices for the shipped binaries
  build.ps1               reproducible Windows + DLL + wasm32-wasi build, copies
                          the notices next to the binaries
  selfcheck.ps1           build + self-check + swap probe + evidence + results
  include/anae_native.h   C ABI
  src/engine.cpp          engine: JSON plan reader, node graph compiler, nodes,
                          FFT convolution, DynamicsCompressor port, swap state
  src/main.cpp            offline runner, WAV writer, SHA-256
  src/selfcheck.cpp       hard self-check and readings
work/m2-5-native-engine/  (generated)
  build/                  five artifacts + build.json + THIRD_PARTY_NOTICES.md
  selfcheck/              plans + results-selfcheck.json
  evidence/               WAVs, runner JSON lines, swap probe readings
  logs/                   build/selfcheck logs
  results-engine.json     M2.5-05 delivery readings (unchanged)
  results-engine-05a.json M2.5-05a delivery readings (unchanged)
  results-engine-05b.json M2.5-05b swap-duration readings
  results-engine-05a.json M2.5-05a delivery readings
```
