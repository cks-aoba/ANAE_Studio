import { normalizeProjectPath } from "../../apps/anae-editor/src/studio/store/projectStore.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AneApiError,
  createAneApiClient,
  type AneApiClient,
  type EventRecord,
  type ModuleDefinition,
  type RenderedWav,
  type Revision,
  type SoundGraph,
} from "../../packages/anae-api-client/src/index.ts";
import { formatModuleDisplayName, translate } from "../../apps/anae-editor/src/i18n/index.ts";
import {
  isBipolarParameter,
  isLogarithmicParameter,
  normalizedToValue,
  stepSpring,
  valueToNormalized,
} from "../../apps/anae-editor/src/fx/glass/liquidSliderEngine.ts";
import { formatAttachmentSize } from "../../apps/anae-editor/src/studio/agent/types.ts";
import { categorizeModules } from "../../apps/anae-editor/src/studio/catalog/categorizeModules.ts";
import {
  BOTTOM_DOCK_DEFAULT_HEIGHT,
  BOTTOM_DOCK_MIN_HEIGHT,
  clampAllDockSizes,
  clampBottomDockHeight,
  clampLeftDockWidth,
  clampRightDockWidth,
  LEFT_DOCK_DEFAULT_WIDTH,
  LEFT_DOCK_MIN_WIDTH,
  RIGHT_DOCK_DEFAULT_WIDTH,
  RIGHT_DOCK_MIN_WIDTH,
} from "../../apps/anae-editor/src/studio/layout/dockResize.ts";
import {
  generateAgentPreviewPython,
  generateProjectPython,
  tokenizePythonLine,
  toPythonIdentifier,
} from "../../apps/anae-editor/src/studio/script/soundGraphToPython.ts";
import { highlightCodeBlock } from "../../apps/anae-editor/src/docs/highlightCode.ts";
import { DOC_SECTIONS, MODULE_REFERENCE_ROWS } from "../../apps/anae-editor/src/docs/pythonSdkContent.ts";
import { buildDocOutline, filterModuleReference, searchSdkDocs } from "../../apps/anae-editor/src/docs/searchDocs.ts";
import { createEventSubscriber } from "../../apps/anae-editor/src/studio/store/eventSubscriber.ts";
import {
  createPreviewController,
  DEFAULT_PREVIEW_VOLUME,
  type PreviewAudioHost,
} from "../../apps/anae-editor/src/studio/store/previewController.ts";
import { createStudioController } from "../../apps/anae-editor/src/studio/store/projectStore.ts";

/**
 * The fake transport in this suite predates M3-01; the store never calls the
 * agent surface, so these stubs only satisfy the interface and fail loudly if
 * one of them is reached by accident.
 */
const agentStubs = {
  async agentProviders(): Promise<never> { throw new Error("agent surface not used"); },
  async agentSettings(): Promise<never> { throw new Error("agent surface not used"); },
  async saveAgentProfile(): Promise<never> { throw new Error("agent surface not used"); },
  async deleteAgentProfile(): Promise<never> { throw new Error("agent surface not used"); },
  async activateAgentProfile(): Promise<never> { throw new Error("agent surface not used"); },
  async testAgentConnection(): Promise<never> { throw new Error("agent surface not used"); },
  async agentModels(): Promise<never> { throw new Error("agent surface not used"); },
  async listAgentModelsForDraft(): Promise<never> { throw new Error("agent surface not used"); },
  async agentCapabilities(): Promise<never> { throw new Error("agent surface not used"); },
  async agentStats(): Promise<never> { throw new Error("agent surface not used"); },
  async createAgentConversation(): Promise<never> { throw new Error("agent surface not used"); },
  async listAgentConversations(): Promise<never> { throw new Error("agent surface not used"); },
  async getAgentConversation(): Promise<never> { throw new Error("agent surface not used"); },
  async sendAgentMessage(): Promise<never> { throw new Error("agent surface not used"); },
  async cancelAgentRun(): Promise<never> { throw new Error("agent surface not used"); },
  async agentRunSnapshot(): Promise<never> { throw new Error("agent surface not used"); },
  async streamAgentRun(): Promise<never> { throw new Error("agent surface not used"); },
  async projectHistory(): Promise<never> { throw new Error("agent surface not used"); },
  async saveProjectHistory(): Promise<never> { throw new Error("agent surface not used"); },
  async clearProjectHistory(): Promise<never> { throw new Error("agent surface not used"); },
  async importAgentConversation(): Promise<never> { throw new Error("agent surface not used"); },
  async createSoundDraft(): Promise<never> { throw new Error("agent surface not used"); },
  async applySoundDraft(): Promise<never> { throw new Error("agent surface not used"); },
  async previewSoundDraft(): Promise<never> { throw new Error("agent surface not used"); },
  async discardSoundDraft(): Promise<never> { throw new Error("agent surface not used"); },
  async startSoundDraftTask(): Promise<never> { throw new Error("agent surface not used"); },
  async streamSoundDraftTask(): Promise<never> { throw new Error("agent surface not used"); },
  async cancelSoundDraftTask(): Promise<never> { throw new Error("agent surface not used"); },
  async routeAgentMessage(): Promise<never> { throw new Error("agent surface not used"); },
  async listAgentPlans(): Promise<never> { throw new Error("agent surface not used"); },
  async getAgentPlan(): Promise<never> { throw new Error("agent surface not used"); },
  async listAgentEdits(): Promise<never> { throw new Error("agent surface not used"); },
  async getAgentEdit(): Promise<never> { throw new Error("agent surface not used"); },
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const sampleModules: readonly ModuleDefinition[] = [
  {
    id: "anae.sine",
    version: "0.1.0",
    description: "Sine oscillator",
    inputs: [],
    outputs: [{ id: "audioOut", kind: "audio", channels: "mono" }],
    parameters: [
      {
        id: "frequency",
        description: "Frequency",
        unit: "Hz",
        minimum: 20,
        maximum: 20000,
        default: 220,
        automatable: true,
      },
    ],
  },
  {
    id: "anae.gain",
    version: "0.1.0",
    description: "Gain stage",
    inputs: [
      { id: "audioIn", kind: "audio", channels: "input" },
      { id: "modulationIn", kind: "control" },
    ],
    outputs: [{ id: "audioOut", kind: "audio", channels: "input" }],
    parameters: [
      {
        id: "gain",
        description: "Linear gain",
        unit: "linear",
        minimum: 0,
        maximum: 2,
        default: 0.5,
        automatable: true,
      },
    ],
  },
];

function makeGraph(revisionNum: number, freq = 220): SoundGraph {
  return {
    schemaVersion: "0.2.0",
    graphId: "demo",
    revision: revisionNum,
    seed: 42,
    layers: [{ id: "main", name: "Main", locked: false }],
    nodes: [
      {
        id: "osc",
        moduleId: "anae.sine",
        moduleVersion: "0.1.0",
        layerId: "main",
        parameters: { frequency: freq },
      },
    ],
    connections: [],
    timeline: [],
    output: { nodeId: "osc", portId: "audioOut" },
  };
}

function makeRevision(graphRevision: number, definitionRevision = 0): Revision {
  return { graphId: "demo", graphRevision, definitionRevision };
}

test("eventSubscriber advances cursor, keeps cursor on empty pages, deduplicates, and resets on session switch", async () => {
  const rev1 = makeRevision(1);
  const rev2 = makeRevision(2);
  const pages: Array<{ events: EventRecord[]; lastSequence: number; revision: Revision }> = [
    {
      events: [
        { sequence: 1, type: "project.created", revision: rev1, payload: {} },
        { sequence: 2, type: "graph.committed", revision: rev1, payload: {} },
      ],
      lastSequence: 2,
      revision: rev1,
    },
    // Empty page keeps cursor 2
    { events: [], lastSequence: 2, revision: rev1 },
    // Duplicate sequence 2 plus new sequence 3
    {
      events: [
        { sequence: 2, type: "graph.committed", revision: rev1, payload: {} },
        { sequence: 3, type: "project.saved", revision: rev2, payload: {} },
      ],
      lastSequence: 3,
      revision: rev2,
    },
  ];
  const requestedAfter: number[] = [];

  const sub = createEventSubscriber({
    async events(_sid, after = 0) {
      requestedAfter.push(after);
      const next = pages.shift();
      assert.ok(next !== undefined);
      return next;
    },
  });

  sub.attach("s-1");
  await sub.pollOnce();
  assert.equal(sub.snapshot().cursor, 2);
  assert.equal(sub.snapshot().events.length, 2);

  await sub.pollOnce();
  assert.equal(sub.snapshot().cursor, 2);
  assert.equal(sub.snapshot().events.length, 2);

  await sub.pollOnce();
  assert.equal(sub.snapshot().cursor, 3);
  assert.equal(sub.snapshot().events.length, 3);
  assert.deepEqual(requestedAfter, [0, 2, 2]);

  // Reopen / switch session resets cursor to 0 and clears history.
  sub.attach("s-2");
  assert.equal(sub.snapshot().cursor, 0);
  assert.equal(sub.snapshot().events.length, 0);
});

test("eventSubscriber discards late poll response from a superseded session", async () => {
  const pending = deferred<{ events: EventRecord[]; lastSequence: number; revision: Revision }>();
  const sub = createEventSubscriber({
    events() {
      return pending.promise;
    },
  });

  sub.attach("s-old");
  const pollPromise = sub.pollOnce();
  sub.attach("s-new");

  pending.resolve({
    events: [{ sequence: 1, type: "project.created", revision: makeRevision(1), payload: {} }],
    lastSequence: 1,
    revision: makeRevision(1),
  });

  const outcome = await pollPromise;
  assert.equal(outcome.stale, true);
  assert.equal(sub.snapshot().sessionId, "s-new");
  assert.equal(sub.snapshot().cursor, 0);
  assert.equal(sub.snapshot().events.length, 0);
});

test("previewController cancels in-flight request on stop and never plays late WAV", async () => {
  const pendingWav = deferred<RenderedWav>();
  let playCalls = 0;
  let stopCalls = 0;
  let lastVolume = -1;

  const audioHost: PreviewAudioHost = {
    async attachAndPlay(_wav, volume) {
      playCalls += 1;
      lastVolume = volume;
    },
    stopAndRelease() {
      stopCalls += 1;
    },
  };

  const preview = createPreviewController(
    {
      previewWav() {
        return pendingWav.promise;
      },
    },
    audioHost,
  );

  const playPromise = preview.play("s-1");
  assert.equal(preview.snapshot().loading, true);

  // Stop while HTTP preview is still in flight.
  preview.stop();
  assert.equal(preview.snapshot().loading, false);
  assert.equal(preview.snapshot().playing, false);

  pendingWav.resolve({
    wav: new Blob([new Uint8Array([82, 73, 70, 70])], { type: "audio/wav" }),
    revision: makeRevision(1),
    wavSha256: "abc",
    frames: 24000,
  });

  const result = await playPromise;
  assert.equal(result.status, "cancelled");
  assert.equal(playCalls, 0);
  assert.ok(stopCalls >= 2);
  assert.equal(lastVolume, -1);
  assert.equal(preview.snapshot().playing, false);
  assert.equal(preview.snapshot().volume, DEFAULT_PREVIEW_VOLUME);
});

test("projectStore handles 409 REVISION_CONFLICT by refreshing server graph once without retrying applyCommand", async () => {
  let applyCalls = 0;
  let graphCalls = 0;

  const fakeClient: AneApiClient = {
    baseUrl: "/api/anae/v1",
    ...agentStubs,
    async code() { throw new Error("not used"); },
    async validateCode() { throw new Error("not used"); },
    async completeCode() { throw new Error("not used"); },
    async previewCode() { throw new Error("not used"); },
    async applyCode() { throw new Error("not used"); },
    async dialogOpenProject() { return { path: null, cancelled: true }; },
    async dialogSaveProject() { return { path: null, cancelled: true }; },
    async health() {
      return {
        service: "anae-api/1",
        native: { loaded: true },
        moduleCatalog: { count: sampleModules.length },
        sessions: [],
      };
    },
    async modules() {
      return sampleModules;
    },
    async createProject() {
      return { sessionId: "s-1", revision: makeRevision(0), graphId: "demo", path: null };
    },
    async openProject(path) {
      return { sessionId: "s-1", revision: makeRevision(1), graphId: "demo", path };
    },
    async listProjects() {
      return [];
    },
    async project() {
      const rev = graphCalls <= 1 ? 1 : 5;
      const freq = rev === 1 ? 220 : 660;
      return {
        sessionId: "s-1",
        revision: makeRevision(rev),
        graphId: "demo",
        path: "plain.soundgraph.json",
        snapshot: { graph: makeGraph(rev, freq), metadata: { layout: {} } },
      };
    },
    async graph() {
      graphCalls += 1;
      // First load rev 1 (220 Hz); the conflict recovery reads rev 5 (660 Hz).
      const rev = graphCalls === 1 ? 1 : 5;
      const freq = graphCalls === 1 ? 220 : 660;
      return { revision: makeRevision(rev), graph: makeGraph(rev, freq), modules: sampleModules };
    },
    async events(_sid, after = 0) {
      return { events: [], lastSequence: after, revision: makeRevision(graphCalls <= 1 ? 1 : 5) };
    },
    async applyCommand() {
      applyCalls += 1;
      throw new AneApiError(409, {
        code: "REVISION_CONFLICT",
        message: "expected revision 1 does not match 5",
      });
    },
    async commitEdit() {
      throw new Error("not used");
    },
    async undo() {
      throw new Error("not used");
    },
    async redo() {
      throw new Error("not used");
    },
    async history() {
      return { undoDepth: 0, redoDepth: 0 };
    },
    async save() {
      throw new Error("not used");
    },
    async renderWav() {
      throw new Error("not used");
    },
    async previewWav() {
      throw new Error("not used");
    },
    async renderMetadata() {
      throw new Error("not used");
    },
    async analyze() {
      throw new Error("not used");
    },
    async close() {
      return { sessionId: "s-1", closed: true };
    },
  };

  const silentAudioHost: PreviewAudioHost = {
    async attachAndPlay() {},
    stopAndRelease() {},
  };

  const store = createStudioController({ client: fakeClient, audioHost: silentAudioHost, autoStartProject: false });
  await store.bootstrap();
  await store.openProjectPath("plain.soundgraph.json");
  assert.equal(store.snapshot().authoritative.revision?.graphRevision, 1);

  store.setParamInput("440");
  await store.applyParameter();

  // Must NOT retry applyCommand; the consistency recovery re-reads the graph.
  assert.equal(applyCalls, 1);
  assert.equal(graphCalls, 4, "graph is read three times inside the consistency window");
  assert.equal(store.snapshot().authoritative.revision?.graphRevision, 5);
  assert.equal(store.snapshot().authoritative.graph?.nodes[0]?.parameters["frequency"], 660);
  assert.match(store.snapshot().ephemeral.error ?? "", /409.*expected revision 1 does not match 5/);
});

test("i18n dynamically formats unknown third-party and subgraph module IDs across zh-CN, zh-TW, ja-JP, and en-US", () => {
  assert.equal(formatModuleDisplayName("zh-CN", "anae.sine"), "正弦振荡器");
  assert.equal(formatModuleDisplayName("zh-TW", "anae.sine"), "正弦振盪器");
  assert.equal(formatModuleDisplayName("ja-JP", "anae.sine"), "サイン波");
  assert.equal(formatModuleDisplayName("en-US", "anae.sine"), "Sine Oscillator");
  assert.equal(formatModuleDisplayName("zh-CN", "anae.subgraph.energy-pulse"), "子图 · energy-pulse");
  assert.equal(formatModuleDisplayName("zh-TW", "anae.subgraph.energy-pulse"), "子圖 · energy-pulse");
  assert.equal(formatModuleDisplayName("ja-JP", "anae.subgraph.energy-pulse"), "サブグラフ · energy-pulse");
  assert.equal(formatModuleDisplayName("en-US", "anae.subgraph.energy-pulse"), "Subgraph · energy-pulse");
  assert.equal(formatModuleDisplayName("zh-CN", "community.granular-cloud"), "Community Granular Cloud");
  assert.equal(translate("zh-CN", "menu.file"), "文件");
  assert.equal(translate("zh-TW", "menu.file"), "檔案");
  assert.equal(translate("ja-JP", "menu.file"), "ファイル");
  assert.equal(translate("en-US", "menu.file"), "File");
  assert.equal(translate("en-US", "modules.sectionMeta", { count: 42 }), "42");
});

test("categorizeModules dynamically groups DSP modules and unknown third-party extensions", () => {
  const catalog: readonly ModuleDefinition[] = [
    ...sampleModules,
    {
      id: "anae.lowpass",
      version: "0.1.0",
      description: "Lowpass filter",
      inputs: [{ id: "audioIn", kind: "audio" }],
      outputs: [{ id: "audioOut", kind: "audio" }],
      parameters: [],
    },
    {
      id: "anae.reverb",
      version: "0.1.0",
      description: "Algorithmic reverb",
      inputs: [{ id: "audioIn", kind: "audio" }],
      outputs: [{ id: "audioOut", kind: "audio" }],
      parameters: [],
    },
    {
      id: "anae.lfo",
      version: "0.1.0",
      description: "Low frequency oscillator",
      inputs: [],
      outputs: [{ id: "controlOut", kind: "control" }],
      parameters: [],
    },
    {
      id: "anae.subgraph.energy-pulse",
      version: "0.1.0",
      description: "Subgraph",
      inputs: [],
      outputs: [{ id: "audioOut", kind: "audio" }],
      parameters: [],
    },
    {
      id: "community.mystery-processor",
      version: "1.0.0",
      description: "Custom experimental processor",
      inputs: [{ id: "audioIn", kind: "audio" }],
      outputs: [{ id: "audioOut", kind: "audio" }],
      parameters: [],
    },
  ];

  const groups = categorizeModules(catalog);
  const byId = new Map(groups.map((g) => [g.id, g.modules.map((m) => m.id)]));

  assert.deepEqual(byId.get("sources"), ["anae.sine"]);
  assert.deepEqual(byId.get("filters"), ["anae.lowpass"]);
  assert.deepEqual(byId.get("effects"), ["anae.reverb"]);
  assert.deepEqual(byId.get("dynamics"), ["anae.gain"]);
  assert.deepEqual(byId.get("modulation"), ["anae.lfo"]);
  assert.deepEqual(byId.get("subgraphs"), ["anae.subgraph.energy-pulse"]);
  assert.deepEqual(byId.get("other"), ["community.mystery-processor"]);
});

test("anae-api-client commitEdit accepts document edit operations like metadata.set and call.upgrade", async () => {
  const bodies: unknown[] = [];
  const fakeTransport = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(JSON.parse(String(init?.body)));
    return new Response(
      JSON.stringify({
        ok: true,
        value: {
          revision: makeRevision(1, 2),
          graph: makeGraph(1),
          definitions: [],
          receipt: { editId: "doc-1" },
          replayed: false,
        },
      }),
      { status: 200, headers: { "content-type": "application/json" } },
    );
  }) as unknown as typeof fetch;

  const client = createAneApiClient({ fetch: fakeTransport });
  const result = await client.commitEdit("s-1", {
    editId: "doc-1",
    expectedGraphRevision: 1,
    expectedDefinitionRevision: 1,
    operations: [
      {
        type: "metadata.set",
        layout: { osc: { x: 120, y: 80 } },
        nodeNames: { osc: "Lead Sine" },
      },
    ],
  });

  assert.equal(result.revision.definitionRevision, 2);
  assert.deepEqual(bodies[0], {
    editId: "doc-1",
    expectedGraphRevision: 1,
    expectedDefinitionRevision: 1,
    operations: [
      {
        type: "metadata.set",
        layout: { osc: { x: 120, y: 80 } },
        nodeNames: { osc: "Lead Sine" },
      },
    ],
  });
});

test("liquidSliderEngine detects bipolar/logarithmic ranges, round-trips values, and converges springs", () => {
  assert.equal(isBipolarParameter(-1, 1), true);
  assert.equal(isBipolarParameter(0, 2), false);
  assert.equal(isLogarithmicParameter(20, 20000, "Hz"), true);
  assert.equal(isLogarithmicParameter(0, 1, "linear"), false);

  const midHz = normalizedToValue(0.5, 20, 20000, true);
  assert.ok(Math.abs(midHz - Math.sqrt(20 * 20000)) < 1e-6);
  const backNorm = valueToNormalized(midHz, 20, 20000, true);
  assert.ok(Math.abs(backNorm - 0.5) < 1e-9);

  // Bipolar zero maps exactly to 0.5 for symmetric pan (-1..1)
  assert.equal(valueToNormalized(0, -1, 1, false), 0.5);

  const spring = { value: 0, velocity: 0 };
  let active = true;
  for (let i = 0; i < 240 && active; i += 1) {
    active = stepSpring(spring, 1, 32, 1.0, 0.016);
  }
  assert.equal(active, false);
  assert.equal(spring.value, 1);
});

test("soundGraphToPython dynamically projects nodes, ports, timeline, and attachments without hardcoding modules", () => {
  assert.match(generateProjectPython(null, sampleModules), /import anae/);

  const used = new Set<string>();
  assert.equal(toPythonIdentifier("pulse-a", used), "pulse_a");
  assert.equal(toPythonIdentifier("from", used), "from_node");
  assert.equal(toPythonIdentifier("pulse-a", used), "pulse_a_2");

  const richGraph: SoundGraph = {
    schemaVersion: "0.2.0",
    graphId: "sync-demo",
    revision: 7,
    seed: 99,
    layers: [
      { id: "main", name: "Main", locked: false },
      { id: "fx", name: "FX", locked: false },
    ],
    nodes: [
      {
        id: "noise-1",
        moduleId: "anae.white-noise",
        moduleVersion: "0.1.0",
        layerId: "main",
        parameters: {},
      },
      {
        id: "amp",
        moduleId: "anae.gain",
        moduleVersion: "0.1.0",
        layerId: "fx",
        parameters: { gain: 0.35 },
      },
      {
        id: "lfo",
        moduleId: "custom.lfo-mod",
        moduleVersion: "0.1.0",
        layerId: "main",
        parameters: { rate: 1.2 },
      },
    ],
    connections: [
      {
        id: "c1",
        from: { nodeId: "noise-1", portId: "audioOut" },
        to: { nodeId: "amp", portId: "audioIn" },
      },
      {
        id: "c2",
        from: { nodeId: "lfo", portId: "controlOut" },
        to: { nodeId: "amp", portId: "modulationIn" },
      },
    ],
    timeline: [
      {
        id: "t1",
        type: "trigger",
        timeSeconds: 0.1,
        target: { nodeId: "amp", portId: "open" },
      },
    ],
    output: { nodeId: "amp", portId: "audioOut" },
  };

  const python = generateProjectPython(richGraph, sampleModules);
  assert.match(python, /project = anae\.Project\("sync-demo", seed=99\)/);
  assert.match(python, /noise_1 = graph\.add\("anae\.white-noise"\)/);
  assert.match(python, /amp = graph\.add\("anae\.gain", layer="fx", gain=0\.35\)/);
  assert.match(python, /lfo = graph\.add\("custom\.lfo-mod", rate=1\.2\)/);
  assert.match(python, /graph\.connect\(noise_1, amp\)/);
  assert.match(python, /graph\.connect\(lfo\.controlOut, amp\.modulationIn\)/);
  assert.match(python, /graph\.schedule\(0\.1, amp\.open\)/);
  assert.match(python, /graph\.output\(amp\)/);

  const tokens = tokenizePythonLine('    noise = graph.add("anae.white-noise")  # live');
  assert.ok(tokens.some((tok) => tok.kind === "call" && tok.text === "add"));
  assert.ok(tokens.some((tok) => tok.kind === "string" && tok.text === '"anae.white-noise"'));
  assert.ok(tokens.some((tok) => tok.kind === "comment" && tok.text.includes("# live")));

  const agentScript = generateAgentPreviewPython(
    "metallic charge",
    [
      { id: "a1", kind: "image", name: "laser-blade.png", mimeType: "image/png", sizeBytes: 2048 },
      { id: "a2", kind: "audio", name: "ref-whoosh.wav", mimeType: "audio/wav", sizeBytes: 1_500_000 },
    ],
    richGraph,
  );
  assert.match(agentScript, /laser-blade\.png/);
  assert.match(agentScript, /ref-whoosh\.wav/);
  assert.equal(formatAttachmentSize(512), "512 B");
  assert.equal(formatAttachmentSize(2048), "2.0 KB");
  assert.equal(formatAttachmentSize(1_572_864), "1.5 MB");
});

test("projectStore supports multi-select, copy/paste with internal wires, lock fallback, and safe batch delete", async () => {
  const appliedBatches: Array<readonly { readonly type: string; readonly [k: string]: unknown }[]> = [];
  let currentRev = 1;
  let currentGraph: SoundGraph = {
    schemaVersion: "0.2.0",
    graphId: "edit-demo",
    revision: 1,
    seed: 42,
    layers: [{ id: "main", name: "Main", locked: false }],
    nodes: [
      { id: "osc", moduleId: "anae.sine", moduleVersion: "0.1.0", layerId: "main", parameters: { frequency: 220 } },
      { id: "amp", moduleId: "anae.gain", moduleVersion: "0.1.0", layerId: "main", parameters: { gain: 0.5 } },
    ],
    connections: [
      { id: "osc-amp", from: { nodeId: "osc", portId: "audioOut" }, to: { nodeId: "amp", portId: "audioIn" } },
    ],
    timeline: [],
    output: { nodeId: "amp", portId: "audioOut" },
  };

  const fakeClient: AneApiClient = {
    baseUrl: "/api/anae/v1",
    ...agentStubs,
    async code() { throw new Error("not used"); },
    async validateCode() { throw new Error("not used"); },
    async completeCode() { throw new Error("not used"); },
    async previewCode() { throw new Error("not used"); },
    async applyCode() { throw new Error("not used"); },
    async dialogOpenProject() { return { path: null, cancelled: true }; },
    async dialogSaveProject() { return { path: null, cancelled: true }; },
    async health() {
      return {
        service: "anae-api/1",
        native: { loaded: true },
        moduleCatalog: { count: sampleModules.length },
        sessions: [],
      };
    },
    async modules() {
      return sampleModules;
    },
    async createProject() {
      return { sessionId: "s-edit", revision: makeRevision(1), graphId: "edit-demo", path: null };
    },
    async openProject(path) {
      return { sessionId: "s-edit", revision: makeRevision(1), graphId: "edit-demo", path };
    },
    async listProjects() {
      return [];
    },
    async project() {
      return {
        sessionId: "s-edit",
        revision: makeRevision(currentRev),
        graphId: "edit-demo",
        path: "plain.soundgraph.json",
        snapshot: { metadata: { layout: { osc: { x: 80, y: 120 }, amp: { x: 420, y: 120 } } } },
      };
    },
    async graph() {
      return { revision: makeRevision(currentRev), graph: currentGraph, modules: sampleModules };
    },
    async events(_sid, after = 0) {
      return { events: [], lastSequence: after, revision: makeRevision(currentRev) };
    },
    async applyCommand(_sid, req) {
      appliedBatches.push(req.operations);
      if (req.operations.some((op) => op.type === "node.lock.set")) {
        throw new AneApiError(423, {
          code: "LOCKED_SCOPE",
          message: "Node locking is not allowed for this host.",
        });
      }
      currentRev += 1;
      let nextNodes = [...currentGraph.nodes];
      let nextConnections = [...currentGraph.connections];
      for (const op of req.operations) {
        if (op.type === "node.add") nextNodes.push(op.node);
        else if (op.type === "connection.add") nextConnections.push(op.connection);
        else if (op.type === "node.remove") {
          nextNodes = nextNodes.filter((n) => n.id !== op.nodeId);
          nextConnections = nextConnections.filter(
            (c) => c.from.nodeId !== op.nodeId && c.to.nodeId !== op.nodeId,
          );
        }
      }
      currentGraph = { ...currentGraph, revision: currentRev, nodes: nextNodes, connections: nextConnections };
      return { revision: makeRevision(currentRev), graph: currentGraph, replayed: false };
    },
    async commitEdit(_sid, req) {
      appliedBatches.push(req.operations as readonly { readonly type: string }[]);
      currentRev += 1;
      let nextNodes = [...currentGraph.nodes];
      let nextConnections = [...currentGraph.connections];
      for (const op of req.operations) {
        if (op.type === "graph.apply") {
          for (const graphOp of op.command.operations) {
            if (graphOp.type === "node.add") nextNodes.push(graphOp.node as never);
            else if (graphOp.type === "connection.add") nextConnections.push(graphOp.connection as never);
            else if (graphOp.type === "node.remove") {
              nextNodes = nextNodes.filter((n) => n.id !== graphOp.nodeId);
              nextConnections = nextConnections.filter(
                (c) => c.from.nodeId !== graphOp.nodeId && c.to.nodeId !== graphOp.nodeId,
              );
            }
          }
        }
      }
      currentGraph = { ...currentGraph, revision: currentRev, nodes: nextNodes, connections: nextConnections };
      return {
        revision: makeRevision(currentRev),
        graph: currentGraph,
        definitions: [],
        receipt: {},
        replayed: false,
        history: { undoDepth: 0, redoDepth: 0 },
      };
    },
    async undo() {
      throw new Error("not used");
    },
    async redo() {
      throw new Error("not used");
    },
    async history() {
      return { undoDepth: 0, redoDepth: 0 };
    },
    async save() {
      throw new Error("not used");
    },
    async renderWav() {
      throw new Error("not used");
    },
    async previewWav() {
      throw new Error("not used");
    },
    async renderMetadata() {
      throw new Error("not used");
    },
    async analyze() {
      throw new Error("not used");
    },
    async close() {
      return { sessionId: "s-edit", closed: true };
    },
  };

  const silentAudioHost: PreviewAudioHost = {
    async attachAndPlay() {},
    stopAndRelease() {},
  };

  const store = createStudioController({ client: fakeClient, audioHost: silentAudioHost, autoStartProject: false });
  await store.bootstrap();
  await store.openProjectPath("plain.soundgraph.json");

  // Saved layout from client.project().snapshot.metadata.layout was loaded
  assert.deepEqual(store.snapshot().ephemeral.localPositions["osc"], { x: 80, y: 120 });

  // Multi-select both nodes and copy + paste
  store.selectAllNodes();
  assert.deepEqual(store.snapshot().ephemeral.selectedNodeIds, ["osc", "amp"]);
  const copied = store.copySelectedNodes(store.snapshot().ephemeral.localPositions);
  assert.equal(copied, true);
  assert.equal(store.snapshot().ephemeral.hasClipboard, true);

  await store.pasteClipboard({ x: 300, y: 360 });
  assert.equal(store.snapshot().authoritative.graph?.nodes.length, 4);
  assert.equal(store.snapshot().authoritative.graph?.connections.length, 2);
  assert.equal(store.snapshot().ephemeral.selectedNodeIds.length, 2);

  // Locking falls back cleanly to local canvas lock when host returns 423 LOCKED_SCOPE
  await store.toggleNodeLock("osc");
  assert.equal(store.snapshot().ephemeral.error, null);
  assert.deepEqual(store.snapshot().ephemeral.localLockedIds, ["osc"]);

  // Batch delete of ["osc", "amp"] skips locked "osc" and removes only unlocked "amp"
  await store.deleteNodes(["osc", "amp"]);
  const remainingIds = store.snapshot().authoritative.graph?.nodes.map((n) => n.id) ?? [];
  assert.ok(remainingIds.includes("osc"));
  assert.ok(!remainingIds.includes("amp"));
});

test("dockResize allows shrinking down to red-box minimums and never exceeding defaults", () => {
  // Never shrinks below confirmed red-box minimums (204 / 272 / 112)
  assert.equal(clampLeftDockWidth(120, 1440, 316), LEFT_DOCK_MIN_WIDTH);
  assert.equal(clampRightDockWidth(180, 1440, 248), RIGHT_DOCK_MIN_WIDTH);
  assert.equal(clampBottomDockHeight(60, 900), BOTTOM_DOCK_MIN_HEIGHT);

  // Never grows larger than default sizes (248 / 316 / 190)
  assert.equal(clampLeftDockWidth(380, 1440, 316), LEFT_DOCK_DEFAULT_WIDTH);
  assert.equal(clampRightDockWidth(460, 1440, 248), RIGHT_DOCK_DEFAULT_WIDTH);
  assert.equal(clampBottomDockHeight(320, 900), BOTTOM_DOCK_DEFAULT_HEIGHT);

  // Smoothly adjusts within [min, default]
  assert.equal(clampLeftDockWidth(226, 1440, 316), 226);
  assert.equal(clampRightDockWidth(290, 1440, 248), 290);
  assert.equal(clampBottomDockHeight(148, 900), 148);

  const clamped = clampAllDockSizes({ leftWidth: 500, rightWidth: 500, bottomHeight: 500 }, 1440, 900);
  assert.equal(clamped.leftWidth, LEFT_DOCK_DEFAULT_WIDTH);
  assert.equal(clamped.rightWidth, RIGHT_DOCK_DEFAULT_WIDTH);
  assert.equal(clamped.bottomHeight, BOTTOM_DOCK_DEFAULT_HEIGHT);
});

test("pythonSdkDocs exposes all 14 chapters, module filtering, global search, and shell/python highlighting", () => {
  assert.equal(DOC_SECTIONS.length, 14);
  assert.ok(MODULE_REFERENCE_ROWS.length >= 27);

  const filtersOnly = filterModuleReference(MODULE_REFERENCE_ROWS, "filter", "");
  assert.ok(filtersOnly.length >= 5);
  assert.ok(filtersOnly.every((row) => row.category === "filter"));

  const lowpassHits = filterModuleReference(MODULE_REFERENCE_ROWS, "all", "lowpass");
  assert.equal(lowpassHits.length, 1);
  assert.match(lowpassHits[0]!.canonicalId, /anae\.lowpass/);

  const faqSearch = searchSdkDocs("NativeUnavailable");
  assert.ok(faqSearch.some((hit) => hit.badge === "FAQ"));

  const moduleSearch = searchSdkDocs("reverb");
  assert.ok(moduleSearch.some((hit) => hit.badge === "模块" && hit.sectionId === "module-reference"));

  const outline = buildDocOutline();
  assert.ok(outline.length > 20);

  const psLines = highlightCodeBlock('$env:PYTHONPATH = "packages/anae-core/python" # env', "powershell");
  assert.ok(psLines[0]!.some((t) => t.kind === "call" && t.text.includes("$env:PYTHONPATH")));
  assert.ok(psLines[0]!.some((t) => t.kind === "string"));
  assert.ok(psLines[0]!.some((t) => t.kind === "comment"));
});

test("project save paths always carry the .soundgraph suffix", () => {
  assert.equal(normalizeProjectPath("demo"), "demo.soundgraph");
  assert.equal(normalizeProjectPath("demo.json"), "demo.soundgraph");
  assert.equal(normalizeProjectPath("demo.soundgraph"), "demo.soundgraph");
  assert.equal(normalizeProjectPath("demo.soundgraph.json"), "demo.soundgraph.json");
  assert.equal(normalizeProjectPath("  /tmp/a  "), "/tmp/a.soundgraph");
  assert.equal(normalizeProjectPath("   "), "untitled.soundgraph");
});

test("commitNodeParameters sends multiple parameter updates in one atomic command batch", async () => {
  const bandpassModule: ModuleDefinition = {
    id: "anae.bandpass",
    version: "0.1.0",
    description: "Bandpass filter",
    inputs: [{ id: "audioIn", kind: "audio", channels: "input" }],
    outputs: [{ id: "audioOut", kind: "audio", channels: "input" }],
    parameters: [
      { id: "frequency", description: "Center frequency", unit: "Hz", minimum: 20, maximum: 20000, default: 1000, automatable: true },
      { id: "q", description: "Resonance Q", unit: "unitless", minimum: 0.1, maximum: 20, default: 1, automatable: true },
    ],
  };

  let currentRev = 1;
  let currentGraph: SoundGraph = {
    schemaVersion: "0.2.0",
    graphId: "bp-demo",
    revision: currentRev,
    seed: 1,
    layers: [{ id: "main", name: "Main", locked: false }],
    nodes: [
      {
        id: "bp-1",
        moduleId: "anae.bandpass",
        moduleVersion: "0.1.0",
        layerId: "main",
        parameters: { frequency: 1000, q: 1 },
      },
    ],
    connections: [],
    timeline: [],
    output: { nodeId: "bp-1", portId: "audioOut" },
  };

  const recordedBatches: Array<readonly unknown[]> = [];
  const fakeClient: AneApiClient = {
    ...agentStubs,
    baseUrl: "http://fake.test",
    async health() {
      return {
        service: "anae-api/1",
        native: { loaded: true },
        moduleCatalog: { count: 1 },
        sessions: [],
      };
    },
    async modules() { return [bandpassModule]; },
    async createProject() { throw new Error("not used"); },
    async openProject(path) {
      return { sessionId: "s-bp", path, graphId: "bp-demo", revision: makeRevision(currentRev) };
    },
    async listProjects() { return []; },
    async project() {
      return { sessionId: "s-bp", path: "bp.soundgraph.json", graphId: "bp-demo", revision: makeRevision(currentRev), snapshot: {}, samples: [] };
    },
    async graph() {
      return { revision: makeRevision(currentRev), graph: currentGraph, modules: [bandpassModule] };
    },
    async code() { throw new Error("not used"); },
    async validateCode() { throw new Error("not used"); },
    async completeCode() { throw new Error("not used"); },
    async previewCode() { throw new Error("not used"); },
    async applyCode() { throw new Error("not used"); },
    async dialogOpenProject() { return { path: null, cancelled: true }; },
    async dialogSaveProject() { return { path: null, cancelled: true }; },
    async events(_sid, after = 0) { return { revision: makeRevision(currentRev), events: [], lastSequence: after }; },
    async commitEdit() { throw new Error("not used"); },
    async applyCommand(_session, request) {
      recordedBatches.push(request.operations);
      currentRev += 1;
      const nextNodes = currentGraph.nodes.map((node) => {
        const nextParams = { ...node.parameters };
        for (const op of request.operations) {
          if (op.type === "parameter.set" && op.nodeId === node.id) {
            nextParams[op.parameterId] = op.value;
          }
        }
        return { ...node, parameters: nextParams };
      });
      currentGraph = { ...currentGraph, revision: currentRev, nodes: nextNodes };
      return {
        revision: makeRevision(currentRev),
        graph: currentGraph,
        definitions: [],
        receipt: {},
        replayed: false,
        history: { undoDepth: 1, redoDepth: 0 },
      };
    },
    async undo() { throw new Error("not used"); },
    async redo() { throw new Error("not used"); },
    async history() { return { undoDepth: 0, redoDepth: 0 }; },
    async save() { throw new Error("not used"); },
    async renderWav() { throw new Error("not used"); },
    async previewWav() { throw new Error("not used"); },
    async renderMetadata() { throw new Error("not used"); },
    async analyze() { throw new Error("not used"); },
    async close() { return { sessionId: "s-bp", closed: true }; },
  };

  const silentAudioHost: PreviewAudioHost = { async attachAndPlay() {}, stopAndRelease() {} };
  const store = createStudioController({ client: fakeClient, audioHost: silentAudioHost, autoStartProject: false });
  await store.bootstrap();
  await store.openProjectPath("bp.soundgraph.json");

  await store.commitNodeParameters("bp-1", { frequency: 2670, q: 7.5 });

  assert.equal(recordedBatches.length, 1);
  assert.equal(recordedBatches[0]!.length, 2);
  const updated = store.snapshot().authoritative.graph?.nodes.find((n) => n.id === "bp-1");
  assert.equal(updated?.parameters["frequency"], 2670);
  assert.equal(updated?.parameters["q"], 7.5);
  assert.equal(store.snapshot().ephemeral.undoDepth, 1);
});
