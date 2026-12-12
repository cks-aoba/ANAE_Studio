import {
  AneApiError,
  type AneApiClient,
  type CanvasPoint,
  type CreateProjectRequest,
  type Endpoint,
  type EventRecord,
  type GraphOperation,
  type GraphPayload,
  type HealthPayload,
  type ModuleDefinition,
  type NodeInstance,
  type ParameterDefinition,
  type ProjectSummary,
  type Revision,
  type SoundGraph,
} from "../../../../../packages/anae-api-client/src/index.ts";
import { copyNodes, planPaste, type ClipboardSnapshot } from "../../clipboard.ts";
import {
  definitionToGraph,
  gridLayout,
  saveEditedDefinition,
  wrapSelectionForEditor,
} from "../../subgraph-adapter.ts";
import { translate, type Locale, type MessageKey } from "../../i18n/index.ts";
import { diffGraphOperations } from "../graph-diff.ts";
import { createEventSubscriber, type EventSubscriber } from "./eventSubscriber.ts";
import {
  createPreviewController,
  DEFAULT_PREVIEW_VOLUME,
  type PreviewAudioHost,
  type PreviewController,
} from "./previewController.ts";

export const PLAIN_PROJECT_PATH = "plain.soundgraph.json";
export const COMBINED_PROJECT_PATH = "combined.soundgraph.json";

export type AgentVisualPhase = "idle" | "activating" | "working" | "draft-ready" | "cancelled";

/** Layer 1: Authoritative server-owned project state. Never fabricated locally. */
export interface ProjectSample {
  readonly assetId: string;
  readonly name: string;
  readonly mimeType: string | null;
  readonly sampleRate: number | null;
  readonly durationSeconds: number | null;
  readonly channels: number | null;
}

export interface ProjectSampleBinding {
  readonly assetId: string;
  readonly name: string;
  readonly sampleRate: number;
  readonly durationSeconds: number;
  readonly channels: number;
}

export interface DefinitionEditorState {
  readonly id: string;
  readonly version: string;
  readonly label: string;
  readonly base: unknown;
  readonly graph: SoundGraph;
  readonly positions: Readonly<Record<string, CanvasPoint>>;
  readonly sampleSlots: Readonly<Record<string, string>>;
  readonly dirty: boolean;
  readonly undoStack: readonly SoundGraph[];
  readonly redoStack: readonly SoundGraph[];
}

export interface SubgraphDefinitionSummary {
  readonly id: string;
  readonly version: string;
  readonly description: string;
  readonly parameters: readonly { readonly id: string; readonly default: number }[];
  readonly inputs: readonly string[];
  readonly outputs: readonly string[];
}

export interface MonitorState {
  readonly wav: Blob | null;
  readonly sha256: string;
  readonly frames: number;
  readonly revision: number | null;
  readonly loading: boolean;
}

export interface AuthoritativeState {
  readonly health: HealthPayload | null;
  readonly sessionId: string | null;
  readonly revision: Revision | null;
  readonly graph: SoundGraph | null;
  readonly modules: readonly ModuleDefinition[];
  readonly projectPath: string | null;
  readonly diagnosticsCount: number;
  readonly samples: readonly ProjectSample[];
  readonly sampleBindings: Readonly<Record<string, ProjectSampleBinding>>;
  readonly subgraphDefinitions: readonly SubgraphDefinitionSummary[];
  readonly definitionEditor: DefinitionEditorState | null;
}

/** Layer 2: High-frequency local interactive state (does not mutate server graph). */
export interface EphemeralState {
  readonly selectedNodeId: string;
  readonly selectedNodeIds: readonly string[];
  readonly selectedParameterId: string;
  readonly paramInput: string;
  readonly localPositions: Readonly<Record<string, CanvasPoint>>;
  readonly localLockedIds: readonly string[];
  readonly layoutDirty: boolean;
  readonly hasClipboard: boolean;
  readonly busy: boolean;
  readonly status: string;
  readonly error: string | null;
  readonly lastWavSha: string;
  readonly activeLayerId: string;
  readonly hiddenLayerIds: readonly string[];
  readonly soloLayerId: string | null;
  readonly definitionEditor: DefinitionEditorState | null;
}

/** Layer 3: Non-blocking visual animation / feedback state. */
export interface AnimationState {
  readonly playing: boolean;
  readonly previewLoading: boolean;
  readonly highlightedNodeIds: readonly string[];
  readonly highlightedEdgeIds: readonly string[];
  readonly agentPhase: AgentVisualPhase;
}

export interface StudioStateSnapshot {
  readonly locale: Locale;
  readonly authoritative: AuthoritativeState;
  readonly ephemeral: EphemeralState;
  readonly animation: AnimationState;
  readonly monitor: MonitorState;
  readonly events: readonly EventRecord[];
  readonly cursor: number;
}

export interface StudioControllerOptions {
  readonly client: AneApiClient;
  readonly audioHost: PreviewAudioHost;
  readonly initialLocale?: Locale;
  readonly sha256Hex?: (blob: Blob) => Promise<string>;
  readonly downloadBlob?: (blob: Blob, filename: string) => void;
  /**
   * Create a starter project when `bootstrap()` finds no open session (default
   * `true`). Fixtures that drive the controller against a fake transport set
   * this to `false` so bootstrap only loads health/modules.
   */
  readonly autoStartProject?: boolean;
}

export interface StudioController {
  snapshot(): StudioStateSnapshot;
  subscribe(listener: (state: StudioStateSnapshot) => void): () => void;
  setLocale(locale: Locale): void;
  setStatusNote(message: string): void;
  setAgentPhase(phase: AgentVisualPhase): void;
  selectNode(nodeId: string): void;
  setSelection(nodeIds: readonly string[]): void;
  toggleNodeSelection(nodeId: string): void;
  selectAllNodes(): void;
  clearSelection(): void;
  selectParameter(parameterId: string): void;
  setParamInput(value: string): void;
  updateLocalPositions(updates: Readonly<Record<string, CanvasPoint>>): void;
  bootstrap(): Promise<void>;
  createPlainProject(): Promise<void>;
  openProjectPath(path: string, reopened?: boolean): Promise<void>;
  saveProject(path?: string): Promise<void>;
  saveProjectAs(path?: string): Promise<void>;
  openProjectViaDialog(): Promise<boolean>;
  reopenProject(): Promise<void>;
  addModule(moduleId: string): Promise<void>;
  addModuleAt(moduleId: string, position: CanvasPoint): Promise<void>;
  connectPorts(from: Endpoint, to: Endpoint): Promise<void>;
  setOutput(source: Endpoint | null): Promise<void>;
  deleteNodes(nodeIds?: readonly string[]): Promise<void>;
  setNodesLocked(nodeIds: readonly string[], locked: boolean): Promise<void>;
  toggleNodeLock(nodeId: string): Promise<void>;
  copySelectedNodes(positions: Readonly<Record<string, CanvasPoint>>): boolean;
  pasteClipboard(targetCenter: CanvasPoint): Promise<void>;
  applyParameter(): Promise<void>;
  commitNodeParameter(nodeId: string, parameterId: string, value: number): Promise<void>;
  undo(): Promise<void>;
  redo(): Promise<void>;
  importAudioFile(file: File): Promise<void>;
  refreshSamples(): Promise<void>;
  addSamplePlayer(assetId: string, name: string, position?: CanvasPoint): Promise<void>;
  analyzeMix(durationSeconds?: number): Promise<void>;
  addTrigger(nodeId: string, portId: string, timeSeconds: number): Promise<void>;
  removeTimelineEvent(eventId: string): Promise<void>;
  addLayer(name: string): Promise<void>;
  moveSelectionToLayer(layerId: string): Promise<void>;
  setActiveLayer(layerId: string): void;
  createSubgraphFromSelection(name: string): Promise<void>;
  insertSubgraphCall(id: string, version: string, position?: CanvasPoint): Promise<void>;
  removeSubgraph(id: string, version: string): Promise<void>;
  openDefinitionEditor(id: string, version: string): Promise<void>;
  closeDefinitionEditor(): void;
  saveDefinitionEditor(): Promise<void>;
  setLayerLocked(layerId: string, locked: boolean): Promise<void>;
  toggleLayerVisibility(layerId: string): void;
  toggleSoloLayer(layerId: string): void;
  preview(): Promise<void>;
  stopPreview(): void;
  exportWav(): Promise<void>;
  dispose(): Promise<void>;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function nextNodeId(moduleId: string, current: SoundGraph, extraReserved?: ReadonlySet<string>): string {
  const base =
    moduleId
      .replace(/^anae\./, "")
      .replace(/[^a-z0-9-]+/gi, "-")
      .replace(/-+/g, "-")
      .replace(/^-|-$/g, "")
      .toLowerCase() || "node";
  const existing = new Set(current.nodes.map((node) => node.id));
  if (extraReserved !== undefined) {
    for (const id of extraReserved) existing.add(id);
  }
  let index = 1;
  while (existing.has(`${base}-${index}`)) index += 1;
  return `${base}-${index}`;
}

function nextConnectionId(current: SoundGraph, extraReserved: ReadonlySet<string>): string {
  const existing = new Set(current.connections.map((c) => c.id));
  for (const id of extraReserved) existing.add(id);
  let index = 1;
  while (existing.has(`wire-${index}`)) index += 1;
  return `wire-${index}`;
}

function connectionIdBetween(current: SoundGraph, from: Endpoint, to: Endpoint): string {
  const base = `${from.nodeId}-${to.nodeId}`;
  const existing = new Set(current.connections.map((connection) => connection.id));
  if (!existing.has(base)) return base;
  let index = 1;
  while (existing.has(`${base}-${index}`)) index += 1;
  return `${base}-${index}`;
}

function extractLayoutFromSnapshot(snapshot: unknown): Record<string, CanvasPoint> {
  if (snapshot === null || typeof snapshot !== "object") return {};
  const snapObj = snapshot as Record<string, unknown>;
  const meta =
    snapObj["metadata"] !== null && typeof snapObj["metadata"] === "object"
      ? (snapObj["metadata"] as Record<string, unknown>)
      : snapObj;
  const rawLayout = meta["layout"];
  if (rawLayout === null || typeof rawLayout !== "object") return {};
  const result: Record<string, CanvasPoint> = {};
  for (const [id, point] of Object.entries(rawLayout as Record<string, unknown>)) {
    if (id.startsWith("$") || point === null || typeof point !== "object") continue;
    const p = point as Record<string, unknown>;
    if (typeof p["x"] === "number" && Number.isFinite(p["x"]) && typeof p["y"] === "number" && Number.isFinite(p["y"])) {
      result[id] = { x: p["x"], y: p["y"] };
    }
  }
  return result;
}

function renderProfileFor(current: SoundGraph): { durationSeconds: number; channels: number } {
  const stereo = current.nodes.some((node) => node.moduleId === "anae.pan");
  return stereo ? { durationSeconds: 0.5, channels: 2 } : { durationSeconds: 0.25, channels: 1 };
}

function extractDiagnosticsCount(diagnostics: unknown): number {
  if (diagnostics !== null && typeof diagnostics === "object" && "diagnostics" in diagnostics) {
    const list = (diagnostics as { diagnostics?: unknown }).diagnostics;
    return Array.isArray(list) ? list.length : 0;
  }
  return 0;
}

async function defaultSha256Hex(blob: Blob): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function blobToBase64(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const chunkSize = 0x8000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, Math.min(bytes.length, i + chunkSize));
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

/** Project files use the .soundgraph suffix; never leave a bare .json name. */
export function normalizeProjectPath(path: string): string {
  const trimmed = path.trim();
  if (trimmed === "") return "untitled.soundgraph";
  if (/\.soundgraph(\.json)?$/i.test(trimmed)) return trimmed;
  if (/\.json$/i.test(trimmed)) return trimmed.replace(/\.json$/i, ".soundgraph");
  return `${trimmed}.soundgraph`;
}

export function createStudioController(options: StudioControllerOptions): StudioController {
  const { client, audioHost } = options;
  const sha256Fn = options.sha256Hex ?? defaultSha256Hex;
  const downloadFn = options.downloadBlob;
  const autoStartProject = options.autoStartProject !== false;

  let locale: Locale = options.initialLocale ?? "zh-CN";
  let commandSerial = 0;
  let clipboard: ClipboardSnapshot | null = null;
  // Client-side multi-level history: Core undo is a single step, so every
  // accepted graph is kept and replayed through `diffGraphOperations`.
  let undoStack: SoundGraph[] = [];
  let redoStack: SoundGraph[] = [];
  const decodedFactsByAsset = new Map<
    string,
    { sampleRate: number; channels: number; durationSeconds: number }
  >();
  let historyOperation = false;
  const MAX_HISTORY = 50;

  function resetHistory(graph: SoundGraph | null): void {
    undoStack = [];
    redoStack = [];
    if (graph !== null) undoStack.push(graph);
  }
  let consecutivePasteCount = 0;

  let authoritative: AuthoritativeState = {
    health: null,
    sessionId: null,
    revision: null,
    graph: null,
    modules: [],
    projectPath: null,
    diagnosticsCount: 0,
    samples: [],
    sampleBindings: {},
    subgraphDefinitions: [],
    definitionEditor: null,
  };

  let monitor: MonitorState = {
    wav: null,
    sha256: "",
    frames: 0,
    revision: null,
    loading: false,
  };

  let ephemeral: EphemeralState = {
    selectedNodeId: "",
    selectedNodeIds: [],
    selectedParameterId: "",
    paramInput: "",
    localPositions: {},
    localLockedIds: [],
    layoutDirty: false,
    hasClipboard: false,
    busy: false,
    status: translate(locale, "status.initializing"),
    error: null,
    lastWavSha: "",
    activeLayerId: "main",
    hiddenLayerIds: [],
    soloLayerId: null,
    definitionEditor: null,
  };

  let animation: AnimationState = {
    playing: false,
    previewLoading: false,
    highlightedNodeIds: [],
    highlightedEdgeIds: [],
    agentPhase: "idle",
  };

  let events: readonly EventRecord[] = [];
  let cursor = 0;
  const listeners = new Set<(state: StudioStateSnapshot) => void>();

  const eventSubscriber: EventSubscriber = createEventSubscriber(client);
  const previewController: PreviewController = createPreviewController(
    client,
    audioHost,
    DEFAULT_PREVIEW_VOLUME,
  );

  function t(key: MessageKey, params?: Readonly<Record<string, string | number>>): string {
    return translate(locale, key, params);
  }

  function currentSnapshot(): StudioStateSnapshot {
    return {
      locale,
      authoritative,
      ephemeral,
      animation,
      monitor,
      events,
      cursor,
    };
  }

  function emit(): void {
    const snap = currentSnapshot();
    for (const listener of listeners) listener(snap);
  }

  eventSubscriber.subscribe((stream) => {
    events = stream.events;
    cursor = stream.cursor;
    if (stream.lastRevision !== null && stream.sessionId === authoritative.sessionId) {
      authoritative = { ...authoritative, revision: stream.lastRevision };
    }
    emit();
  });

  previewController.subscribe((previewState) => {
    animation = {
      ...animation,
      playing: previewState.playing,
      previewLoading: previewState.loading,
    };
    emit();
  });

  function nextCommandId(prefix: string): string {
    commandSerial += 1;
    return `studio-${prefix}-${commandSerial}`;
  }

  function expectedRevisionBody(): { expectedRevision?: number } {
    return authoritative.revision === null ? {} : { expectedRevision: authoritative.revision.graphRevision };
  }

  function moduleDefinitionFor(node: NodeInstance): ModuleDefinition | undefined {
    const key = `${node.moduleId}@${node.moduleVersion}`;
    return (
      authoritative.modules.find((mod) => `${mod.id}@${mod.version}` === key) ??
      authoritative.modules.find((mod) => mod.id === node.moduleId)
    );
  }

  function moduleDefinitionById(moduleId: string, version?: string): ModuleDefinition | undefined {
    if (version !== undefined) {
      return authoritative.modules.find(
        (module) => module.id === moduleId && module.version === version,
      );
    }
    const matches = authoritative.modules.filter((mod) => mod.id === moduleId);
    return matches[matches.length - 1];
  }

  function isNodeLocked(node: NodeInstance): boolean {
    return node.locked === true || ephemeral.localLockedIds.includes(node.id);
  }

  function syncSelectionAndParameter(fallbackToFirst = true): void {
    const nodes = authoritative.graph?.nodes ?? [];
    const nodeIds = new Set(nodes.map((node) => node.id));
    const filteredLocked = ephemeral.localLockedIds.filter((id) => nodeIds.has(id));
    let selectedNodeIds = ephemeral.selectedNodeIds.filter((id) => nodeIds.has(id));
    let selectedNodeId = ephemeral.selectedNodeId;

    if (!nodeIds.has(selectedNodeId)) {
      selectedNodeId = selectedNodeIds[selectedNodeIds.length - 1] ?? (fallbackToFirst ? (nodes[0]?.id ?? "") : "");
    }
    if (selectedNodeId !== "" && !selectedNodeIds.includes(selectedNodeId)) {
      selectedNodeIds = [...selectedNodeIds, selectedNodeId];
    }

    const node = nodes.find((item) => item.id === selectedNodeId) ?? null;
    const definition = node === null ? null : (moduleDefinitionFor(node) ?? null);
    const params = definition?.parameters ?? [];

    let selectedParameterId = ephemeral.selectedParameterId;
    if (!params.some((param) => param.id === selectedParameterId)) {
      selectedParameterId = params[0]?.id ?? "";
    }

    const activeParam = params.find((param) => param.id === selectedParameterId) ?? null;
    const paramValue =
      node !== null && activeParam !== null ? (node.parameters[activeParam.id] ?? activeParam.default) : null;

    ephemeral = {
      ...ephemeral,
      selectedNodeId,
      selectedNodeIds,
      localLockedIds: filteredLocked,
      selectedParameterId,
      paramInput: paramValue === null ? "" : String(paramValue),
    };
  }

  function applyGraphPayload(payload: GraphPayload): void {
    authoritative = {
      ...authoritative,
      graph: payload.graph,
      revision: payload.revision,
      modules: payload.modules.length > 0 ? payload.modules : authoritative.modules,
    };
    const layerIds = new Set(payload.graph.layers.map((layer) => layer.id));
    if (!layerIds.has(ephemeral.activeLayerId)) {
      ephemeral = { ...ephemeral, activeLayerId: payload.graph.layers[0]?.id ?? "main" };
    }
    syncSelectionAndParameter();
    emit();
  }

  function applyCommandResult(result: { revision: Revision; graph: SoundGraph }): void {
    if (!historyOperation) {
      const previous = authoritative.graph;
      if (previous !== null) {
        undoStack.push(previous);
        if (undoStack.length > MAX_HISTORY) undoStack.shift();
      }
      redoStack = [];
    }
    authoritative = {
      ...authoritative,
      graph: result.graph,
      revision: result.revision,
    };
    syncSelectionAndParameter();
    emit();
  }

  function setLocalNodePosition(nodeId: string, position: CanvasPoint): void {
    ephemeral = {
      ...ephemeral,
      localPositions: { ...ephemeral.localPositions, [nodeId]: position },
      layoutDirty: true,
    };
  }

  /**
   * Best-effort flush of the local canvas layout into the server project
   * metadata (same `metadata.set` path used before saving). When the transport
   * does not support document edits the local positions stay dirty so the next
   * save retries.
   */
  /** Layout entries for nodes that no longer exist invalidate the whole document. */
  function liveLayout(
    layout: Readonly<Record<string, CanvasPoint>>,
    graph: SoundGraph | null,
  ): Record<string, CanvasPoint> {
    const ids = new Set<string>((graph?.nodes ?? []).map((node) => node.id));
    ids.delete("$output");
    const result: Record<string, CanvasPoint> = {};
    for (const [nodeId, position] of Object.entries(layout)) {
      if (ids.has(nodeId)) result[nodeId] = position;
    }
    return result;
  }

  async function persistLayoutMetadata(): Promise<void> {
    const session = authoritative.sessionId;
    const revision = authoritative.revision;
    if (!ephemeral.layoutDirty || session === null || revision === null) return;
    const layout = liveLayout(ephemeral.localPositions, authoritative.graph);
    if (Object.keys(layout).length === 0) {
      ephemeral = { ...ephemeral, layoutDirty: false };
      return;
    }
    try {
      const committed = await client.commitEdit(session, {
        operations: [{ type: "metadata.set", layout }],
        editId: nextCommandId("layout"),
        expectedGraphRevision: revision.graphRevision,
        expectedDefinitionRevision: revision.definitionRevision,
      });
      authoritative = { ...authoritative, revision: committed.revision, graph: committed.graph };
      ephemeral = { ...ephemeral, layoutDirty: false };
      emit();
    } catch {
      // Layout metadata is optional; keep the dirty flag so a later save persists it.
    }
  }

  /**
   * The server stores layout and sample bindings as document metadata. When nodes
   * disappear (wrap, delete, undo) stale keys invalidate the whole document, so
   * rebuild both maps from live nodes and write them back in one edit.
   */
  async function repairLayoutMetadata(): Promise<void> {
    const session = authoritative.sessionId;
    const revision = authoritative.revision;
    const graph = authoritative.graph;
    if (session === null || revision === null || graph === null) return;
    let serverLayout: Record<string, CanvasPoint> = {};
    try {
      const info = await client.project(session);
      const snapshot = info.snapshot as unknown as {
        readonly metadata?: { readonly layout?: Record<string, CanvasPoint> };
      } | undefined;
      serverLayout = snapshot?.metadata?.layout ?? {};
    } catch {
      // Fall back to local positions only.
    }
    const merged = liveLayout({ ...serverLayout, ...ephemeral.localPositions }, graph);
    const bindings = prunedSampleBindings(graph);
    try {
      const committed = await client.commitEdit(session, {
        operations: [{ type: "metadata.set", layout: merged, sampleBindings: bindings }],
        editId: nextCommandId("metadata-repair"),
        expectedGraphRevision: revision.graphRevision,
        expectedDefinitionRevision: revision.definitionRevision,
      });
      authoritative = { ...authoritative, revision: committed.revision, graph: committed.graph };
      ephemeral = { ...ephemeral, localPositions: merged, layoutDirty: false };
      emit();
    } catch {
      ephemeral = { ...ephemeral, localPositions: merged };
      emit();
    }
  }

  function resetSessionState(): void {
    previewController.invalidate();
    eventSubscriber.reset();
    authoritative = {
      ...authoritative,
      sessionId: null,
      revision: null,
      graph: null,
      projectPath: null,
      diagnosticsCount: 0,
    };
    ephemeral = {
      ...ephemeral,
      selectedNodeId: "",
      selectedNodeIds: [],
      selectedParameterId: "",
      paramInput: "",
      localPositions: {},
      localLockedIds: [],
      layoutDirty: false,
      lastWavSha: "",
    };
    animation = {
      ...animation,
      highlightedNodeIds: [],
      highlightedEdgeIds: [],
    };
    emit();
  }

  async function refreshEvents(): Promise<void> {
    const outcome = await eventSubscriber.pollOnce();
    if (!outcome.stale && outcome.error !== undefined) {
      ephemeral = {
        ...ephemeral,
        error: t("error.eventPollFailed", { message: errorMessage(outcome.error) }),
      };
      emit();
    }
  }

  async function resyncAfterConflict(): Promise<void> {
    const session = authoritative.sessionId;
    if (session === null) return;
    try {
      const payload = await client.graph(session);
      applyGraphPayload(payload);
      await refreshEvents();
      void refreshSamplesInternal();
      ephemeral = { ...ephemeral, status: t("status.action.resynced") };
    } catch (error) {
      ephemeral = {
        ...ephemeral,
        error: t("error.resyncFailed", { message: errorMessage(error) }),
        status: t("status.action.resyncFailed"),
      };
    }
    emit();
  }

  async function refreshSamplesInternal(): Promise<void> {
    const session = authoritative.sessionId;
    if (session === null) return;
    try {
      const info = await client.project(session);
      const rawSamples = info.samples as unknown;
      const container = (
        rawSamples !== null && typeof rawSamples === "object" && !Array.isArray(rawSamples)
          ? rawSamples
          : {}
      ) as { readonly assets?: readonly Record<string, unknown>[] };
      const embedded = ((info.snapshot as unknown as {
        readonly assets?: readonly Record<string, unknown>[];
      } | undefined)?.assets ?? []);
      const resolvedAssets = Array.isArray(rawSamples)
        ? (rawSamples as readonly Record<string, unknown>[])
        : (container.assets ?? []);
      const resolvedById = new Map(resolvedAssets.map((asset) => [String(asset["assetId"] ?? ""), asset]));
      const assets = embedded.length > 0
        ? embedded.map((asset) => ({
            ...asset,
            ...(resolvedById.get(String(asset["assetId"] ?? "")) ?? {}),
          }))
        : resolvedAssets;
      const snapshot = info.snapshot as unknown as {
        readonly metadata?: { readonly sampleBindings?: Readonly<Record<string, Record<string, unknown>>> };
      } | undefined;
      const rawBindings = snapshot?.metadata?.sampleBindings ?? {};
      const bindings: Record<string, ProjectSampleBinding> = {};
      for (const [nodeId, binding] of Object.entries(rawBindings)) {
        if (binding === null || typeof binding !== "object") continue;
        bindings[nodeId] = {
          assetId: String(binding["assetId"] ?? ""),
          name: String(binding["name"] ?? "sample"),
          sampleRate: typeof binding["sampleRate"] === "number" ? binding["sampleRate"] : 48000,
          durationSeconds: typeof binding["durationSeconds"] === "number" ? binding["durationSeconds"] : 1,
          channels: typeof binding["channels"] === "number" ? binding["channels"] : 1,
        };
      }
      const rawDefinitions = ((info.snapshot as unknown as {
        readonly subgraphDefinitions?: readonly Record<string, unknown>[];
      } | undefined)?.subgraphDefinitions ?? []);
      const definitions: SubgraphDefinitionSummary[] = rawDefinitions.map((definition) => ({
        id: String(definition["id"] ?? ""),
        version: String(definition["version"] ?? ""),
        description: String(definition["description"] ?? ""),
        parameters: (Array.isArray(definition["parameters"]) ? definition["parameters"] : [])
          .map((parameter) => ({
            id: String((parameter as Record<string, unknown>)["id"] ?? ""),
            default: Number((parameter as Record<string, unknown>)["default"] ?? 0),
          })),
        inputs: (Array.isArray(definition["inputs"]) ? definition["inputs"] : [])
          .map((port) => String((port as Record<string, unknown>)["id"] ?? "")),
        outputs: (Array.isArray(definition["outputs"]) ? definition["outputs"] : [])
          .map((port) => String((port as Record<string, unknown>)["id"] ?? "")),
      }));
      authoritative = {
        ...authoritative,
        subgraphDefinitions: definitions,
        sampleBindings: bindings,
        samples: assets.map((sample) => ({
          assetId: String(sample["assetId"] ?? ""),
          name: String(sample["name"] ?? "sample"),
          mimeType: typeof sample["mimeType"] === "string" ? sample["mimeType"] : null,
          sampleRate: typeof sample["sampleRate"] === "number" ? sample["sampleRate"] : null,
          durationSeconds: typeof sample["durationSeconds"] === "number" ? sample["durationSeconds"] : null,
          channels: typeof sample["channels"] === "number" ? sample["channels"] : null,
        })),
      };
      emit();
    } catch {
      // Sample listing is best-effort; the editor keeps working without it.
    }
  }

  /** Read PCM16 WAV header facts without a decoder (works when AudioContext cannot decode). */
  async function readWavFacts(
    file: File,
  ): Promise<{ sampleRate: number; channels: number; durationSeconds: number } | null> {
    try {
      const buffer = await file.arrayBuffer();
      const view = new DataView(buffer);
      if (view.byteLength < 44) return null;
      const tag = (offset: number) => String.fromCharCode(
        view.getUint8(offset), view.getUint8(offset + 1),
        view.getUint8(offset + 2), view.getUint8(offset + 3),
      );
      if (tag(0) !== "RIFF" || tag(8) !== "WAVE") return null;
      let offset = 12;
      let channels = 0;
      let sampleRate = 0;
      let bits = 0;
      let dataBytes = 0;
      while (offset + 8 <= view.byteLength) {
        const chunkId = tag(offset);
        const size = view.getUint32(offset + 4, true);
        const body = offset + 8;
        if (chunkId === "fmt " && body + 16 <= view.byteLength) {
          channels = view.getUint16(body + 2, true);
          sampleRate = view.getUint32(body + 4, true);
          bits = view.getUint16(body + 14, true);
        } else if (chunkId === "data") {
          dataBytes = Math.min(size, Math.max(0, view.byteLength - body));
          break;
        }
        offset = body + size + (size % 2);
      }
      if (bits !== 16 || channels < 1 || channels > 8) return null;
      if (sampleRate < 8000 || sampleRate > 192000) return null;
      if (dataBytes <= 0) return null;
      const blockAlign = channels * 2;
      const durationSeconds = dataBytes / blockAlign / sampleRate;
      if (!Number.isFinite(durationSeconds) || durationSeconds <= 0) return null;
      return { sampleRate, channels, durationSeconds };
    } catch {
      return null;
    }
  }

  /** Decode any browser-supported audio into float channels for PCM16 re-encoding. */
  async function decodeAudioBuffer(file: File): Promise<{
    sampleRate: number;
    channels: Float32Array[];
    durationSeconds: number;
  } | null> {
    try {
      const ctor = window.AudioContext
        ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (ctor === undefined) return null;
      const context = new ctor();
      try {
        const buffer = await context.decodeAudioData(await file.arrayBuffer());
        const sampleRate = buffer.sampleRate;
        if (!Number.isFinite(sampleRate) || sampleRate < 8000 || sampleRate > 192000) return null;
        if (buffer.numberOfChannels < 1 || buffer.duration <= 0) return null;
        const count = Math.min(2, buffer.numberOfChannels);
        const channels: Float32Array[] = [];
        for (let index = 0; index < count; index += 1) {
          channels.push(buffer.getChannelData(index));
        }
        return { sampleRate, channels, durationSeconds: buffer.duration };
      } finally {
        void context.close();
      }
    } catch {
      return null;
    }
  }

  /** 16-bit PCM WAV from decoded float channels (what the native engine consumes). */
  function encodePcm16Wav(channels: readonly Float32Array[], sampleRate: number): Uint8Array {
    const channelCount = Math.max(1, Math.min(2, channels.length));
    const frames = channels[0]?.length ?? 0;
    const blockAlign = channelCount * 2;
    const dataBytes = frames * blockAlign;
    const bytes = new Uint8Array(44 + dataBytes);
    const view = new DataView(bytes.buffer);
    const writeTag = (offset: number, text: string) => {
      for (let index = 0; index < text.length; index += 1) {
        view.setUint8(offset + index, text.charCodeAt(index));
      }
    };
    writeTag(0, "RIFF");
    view.setUint32(4, 36 + dataBytes, true);
    writeTag(8, "WAVE");
    writeTag(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, channelCount, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * blockAlign, true);
    view.setUint16(32, blockAlign, true);
    view.setUint16(34, 16, true);
    writeTag(36, "data");
    view.setUint32(40, dataBytes, true);
    let offset = 44;
    for (let frame = 0; frame < frames; frame += 1) {
      for (let channel = 0; channel < channelCount; channel += 1) {
        const source = channels[channel];
        const value = source === undefined ? 0 : source[frame] ?? 0;
        const clamped = Math.max(-1, Math.min(1, value));
        view.setInt16(offset, Math.round(clamped * 32767), true);
        offset += 2;
      }
    }
    return bytes;
  }

  function bytesToBase64(bytes: Uint8Array): string {
    let binary = "";
    const chunk = 0x8000;
    for (let offset = 0; offset < bytes.length; offset += chunk) {
      binary += String.fromCharCode(...bytes.subarray(offset, offset + chunk));
    }
    return btoa(binary);
  }

  async function sha256Bytes(bytes: Uint8Array): Promise<string> {
    try {
      if (crypto?.subtle === undefined) return `asset-${Date.now()}`;
      const digest = await crypto.subtle.digest("SHA-256", bytes as unknown as ArrayBuffer);
      return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
    } catch {
      return `asset-${Date.now()}`;
    }
  }

  /** Re-read the session catalog (includes subgraph call modules) after a definition change. */
  async function refreshModules(): Promise<void> {
    const session = authoritative.sessionId;
    if (session === null) return;
    try {
      const payload = await client.graph(session);
      authoritative = {
        ...authoritative,
        graph: payload.graph,
        revision: payload.revision,
        modules: payload.modules.length > 0 ? payload.modules : authoritative.modules,
      };
      emit();
    } catch {
      // Module refresh is best-effort.
    }
  }


  function suggestedProjectName(): string {
    const graphId = authoritative.graph?.graphId ?? "untitled";
    return `${graphId}.soundgraph`;
  }

  async function persistProjectFile(targetPath: string): Promise<void> {
    await runAction(t("status.action.saving"), async () => {
      const session = authoritative.sessionId;
      if (session === null) throw new Error(t("error.noSession"));
      // Flush custom dragged canvas layout into project metadata before writing to disk.
      await persistLayoutMetadata();
      const saved = await client.save(session, { path: targetPath });
      authoritative = {
        ...authoritative,
        revision: saved.revision,
        projectPath: targetPath,
      };
      await refreshEvents();
      ephemeral = {
        ...ephemeral,
        status: t("status.action.saved", {
          path: targetPath,
          bytes: saved.bytes,
          sha: saved.sha256.slice(0, 12),
          rev: saved.revision.graphRevision,
        }),
      };
      emit();
    });
  }

  // ---- definition (subgraph internal) editor helpers ----------------------
  function editorState(): DefinitionEditorState | null {
    return ephemeral.definitionEditor;
  }

  function pushEditorHistory(editor: DefinitionEditorState, graph: SoundGraph): DefinitionEditorState {
    return {
      ...editor,
      undoStack: [...editor.undoStack, editor.graph].slice(-40),
      redoStack: [],
      graph,
      dirty: true,
    };
  }

  function setEditorGraph(graph: SoundGraph): void {
    const editor = ephemeral.definitionEditor;
    if (editor === null) return;
    ephemeral = { ...ephemeral, definitionEditor: pushEditorHistory(editor, graph) };
    syncSelectionAndParameter();
    emit();
  }

  function editorModuleDefinition(moduleId: string, version?: string): ModuleDefinition | undefined {
    if (version !== undefined) {
      return authoritative.modules.find((module) => module.id === moduleId && module.version === version);
    }
    const matches = authoritative.modules.filter((module) => module.id === moduleId);
    return matches[matches.length - 1];
  }

  function editorUniqueNodeId(moduleId: string): string {
    const editor = ephemeral.definitionEditor;
    const used = new Set((editor?.graph.nodes ?? []).map((node) => node.id));
    const base = moduleId.split(".").pop() ?? "node";
    let index = 1;
    while (used.has(`${base}-${index}`)) index += 1;
    return `${base}-${index}`;
  }

  function editorUniqueConnectionId(from: Endpoint, to: Endpoint): string {
    const editor = ephemeral.definitionEditor;
    const used = new Set((editor?.graph.connections ?? []).map((connection) => connection.id));
    const base = `${from.nodeId}-${to.nodeId}`;
    if (!used.has(base)) return base;
    let index = 1;
    while (used.has(`${base}-${index}`)) index += 1;
    return `${base}-${index}`;
  }

  function editorNodeDefaults(definition: ModuleDefinition): Record<string, number> {
    const parameters: Record<string, number> = {};
    for (const parameter of definition.parameters) parameters[parameter.id] = parameter.default;
    return parameters;
  }

  function addEditorNode(moduleId: string, position?: CanvasPoint): void {
    const editor = ephemeral.definitionEditor;
    if (editor === null) return;
    const definition = editorModuleDefinition(moduleId);
    if (definition === undefined) {
      ephemeral = { ...ephemeral, status: t("error.moduleMissing", { moduleId }), error: t("error.moduleMissing", { moduleId }) };
      emit();
      return;
    }
    const nodeId = editorUniqueNodeId(moduleId);
    const node = {
      id: nodeId,
      moduleId: definition.id,
      moduleVersion: definition.version,
      layerId: "main",
      parameters: editorNodeDefaults(definition),
    } as unknown as NodeInstance;
    const spot = position ?? (gridLayout(editor.graph as never, 4)[nodeId] ?? { x: 80, y: 120 });
    ephemeral = {
      ...ephemeral,
      selectedNodeId: nodeId,
      selectedNodeIds: [nodeId],
      definitionEditor: pushEditorHistory(editor, {
        ...editor.graph,
        nodes: [...editor.graph.nodes, node],
      }),
    };
    ephemeral = {
      ...ephemeral,
      definitionEditor: {
        ...(ephemeral.definitionEditor as DefinitionEditorState),
        positions: { ...(ephemeral.definitionEditor as DefinitionEditorState).positions, [nodeId]: spot },
      },
    };
    syncSelectionAndParameter();
    emit();
  }

  function deleteEditorNodes(nodeIds: readonly string[]): void {
    const editor = ephemeral.definitionEditor;
    if (editor === null) return;
    const remove = new Set(nodeIds);
    const graph = editor.graph;
    const output = graph.output !== null && remove.has(graph.output.nodeId) ? null : graph.output;
    setEditorGraph({
      ...graph,
      nodes: graph.nodes.filter((node) => !remove.has(node.id)),
      connections: graph.connections.filter(
        (connection) => !remove.has(connection.from.nodeId) && !remove.has(connection.to.nodeId),
      ),
      output,
    });
    const remaining = nodeIds.filter((nodeId) => ephemeral.selectedNodeIds.includes(nodeId));
    if (remaining.length > 0) {
      ephemeral = { ...ephemeral, selectedNodeId: "", selectedNodeIds: [] };
      emit();
    }
  }

  function connectEditorPorts(from: Endpoint, to: Endpoint): void {
    const editor = ephemeral.definitionEditor;
    if (editor === null) return;
    const graph = editor.graph;
    const duplicate = graph.connections.some(
      (connection) =>
        connection.from.nodeId === from.nodeId &&
        connection.from.portId === from.portId &&
        connection.to.nodeId === to.nodeId &&
        connection.to.portId === to.portId,
    );
    if (duplicate) return;
    const connection = { id: editorUniqueConnectionId(from, to), from, to } as unknown as SoundGraph["connections"][number];
    setEditorGraph({ ...graph, connections: [...graph.connections, connection] });
    ephemeral = { ...ephemeral, status: t("note.autoConnectTarget", { nodeId: to.nodeId, portId: to.portId }) };
    emit();
  }

  function setEditorParameter(nodeId: string, parameterId: string, value: number): void {
    const editor = ephemeral.definitionEditor;
    if (editor === null) return;
    const graph = editor.graph;
    if (!Number.isFinite(value)) return;
    setEditorGraph({
      ...graph,
      nodes: graph.nodes.map((node) =>
        node.id === nodeId
          ? { ...node, parameters: { ...(node.parameters ?? {}), [parameterId]: value } }
          : node,
      ),
    });
    ephemeral = {
      ...ephemeral,
      status: t("status.action.paramSet", { nodeId, parameterId, value }),
    };
    emit();
  }

  function addEditorSamplePlayer(assetId: string, position?: CanvasPoint): void {
    const editor = ephemeral.definitionEditor;
    if (editor === null) return;
    const definition = editorModuleDefinition("anae.sample-player");
    if (definition === undefined) return;
    const nodeId = editorUniqueNodeId("anae.sample-player");
    const node = {
      id: nodeId,
      moduleId: definition.id,
      moduleVersion: definition.version,
      layerId: "main",
      parameters: editorNodeDefaults(definition),
    } as unknown as NodeInstance;
    const spot = position ?? (gridLayout(editor.graph as never, 4)[nodeId] ?? { x: 80, y: 120 });
    ephemeral = {
      ...ephemeral,
      selectedNodeId: nodeId,
      selectedNodeIds: [nodeId],
      definitionEditor: {
        ...pushEditorHistory(editor, { ...editor.graph, nodes: [...editor.graph.nodes, node] }),
        sampleSlots: { ...editor.sampleSlots, [nodeId]: assetId },
        positions: { ...editor.positions, [nodeId]: spot },
      },
    };
    syncSelectionAndParameter();
    emit();
  }

  /** Bindings whose node is no longer in the graph must not be re-sent to Core. */
  function prunedSampleBindings(graph: SoundGraph | null): Record<string, ProjectSampleBinding> {
    if (graph === null) return {};
    const ids = new Set(graph.nodes.map((node) => node.id));
    const result: Record<string, ProjectSampleBinding> = {};
    for (const [nodeId, binding] of Object.entries(authoritative.sampleBindings)) {
      if (ids.has(nodeId)) result[nodeId] = binding;
    }
    return result;
  }

  /** Resolve the layer new nodes should be created in. */
  function targetLayerId(): string {
    const layers = authoritative.graph?.layers ?? [];
    if (layers.some((layer) => layer.id === ephemeral.activeLayerId)) return ephemeral.activeLayerId;
    return layers[0]?.id ?? "main";
  }

  /** Force the planned node.add operation into the given layer. */
  function withLayer(operations: readonly GraphOperation[], layerId: string): GraphOperation[] {
    return operations.map((operation) =>
      operation.type === "node.add"
        ? { type: "node.add", node: { ...operation.node, layerId } }
        : operation,
    );
  }

  async function reportError(error: unknown): Promise<void> {
    if (error instanceof AneApiError) {
      if (error.status === 409 || error.code === "REVISION_CONFLICT") {
        ephemeral = {
          ...ephemeral,
          error: t("error.conflictDetail", { message: error.message }),
          status: t("status.action.conflict"),
        };
        emit();
        await resyncAfterConflict();
        return;
      }
      const pathSuffix = error.path === undefined ? "" : ` (${error.path})`;
      ephemeral = {
        ...ephemeral,
        error: `${error.status > 0 ? `${error.status} ` : ""}${error.code}: ${error.message}${pathSuffix}`,
        status: t("status.action.failed"),
      };
    } else {
      ephemeral = {
        ...ephemeral,
        error: errorMessage(error),
        status: t("status.action.failed"),
      };
    }
    emit();
  }

  async function runAction(label: string, action: () => Promise<void>): Promise<void> {
    if (ephemeral.busy) return;
    ephemeral = { ...ephemeral, busy: true, error: null, status: label };
    emit();
    try {
      await action();
    } catch (error) {
      await reportError(error);
    } finally {
      ephemeral = { ...ephemeral, busy: false };
      emit();
    }
  }

  async function closeCurrentSession(): Promise<void> {
    const session = authoritative.sessionId;
    if (session === null) return;
    try {
      await client.close(session);
    } catch {
      // Closed or missing session is safe to ignore before opening a new one.
    }
  }

  /** Opens a brand-new server project and mirrors the `createPlainProject` session wiring. */
  async function createProjectSession(request: CreateProjectRequest): Promise<ProjectSummary> {
    previewController.invalidate();
    await closeCurrentSession();
    resetSessionState();

    const created = await client.createProject(request);
    eventSubscriber.attach(created.sessionId);
    authoritative = {
      ...authoritative,
      sessionId: created.sessionId,
      revision: created.revision,
      projectPath: null,
    };
    return created;
  }

  function planModuleAdd(
    definition: ModuleDefinition,
    current: SoundGraph,
  ): { nodeId: string; operations: GraphOperation[]; note: string } {
    const nodeId = nextNodeId(definition.id, current);
    const layerId = current.layers[0]?.id;
    const parameters: Record<string, number> = {};
    for (const parameter of definition.parameters) parameters[parameter.id] = parameter.default;
    const node: NodeInstance = {
      id: nodeId,
      moduleId: definition.id,
      moduleVersion: definition.version,
      parameters,
      ...(layerId === undefined ? {} : { layerId }),
    };

    // Nodes are added standalone: the user wires them and routes the signal into
    // the terminal output node by hand (no implicit connections or output change).
    return {
      nodeId,
      operations: [{ type: "node.add", node }],
      note: t("note.addedStandalone"),
    };
  }

  /** Shared implementation for palette click-add and canvas drag-add (optional world position). */
  async function addModuleInternal(moduleId: string, position?: CanvasPoint): Promise<void> {
    if (editorState() !== null) {
      addEditorNode(moduleId, position);
      return;
    }
    await runAction(t("status.action.addingModule", { moduleId }), async () => {
      const session = authoritative.sessionId;
      const current = authoritative.graph;
      if (session === null) throw new Error(t("error.noSession"));
      if (current === null) throw new Error(t("error.noGraph"));
      const definition = moduleDefinitionById(moduleId);
      if (definition === undefined) throw new Error(t("error.moduleMissing", { moduleId }));

      const planned = planModuleAdd(definition, current);
      const layerId = targetLayerId();
      const applied = await client.applyCommand(session, {
        operations: withLayer(planned.operations, layerId),
        commandId: nextCommandId("node-add"),
        ...expectedRevisionBody(),
      });
      // Place the node before publishing the new graph so it renders at the drop point immediately.
      if (position !== undefined) setLocalNodePosition(planned.nodeId, position);
      applyCommandResult(applied);
      if (position !== undefined) await persistLayoutMetadata();
      animation = { ...animation, highlightedNodeIds: [planned.nodeId] };
      await refreshEvents();
      ephemeral = {
        ...ephemeral,
        selectedNodeId: planned.nodeId,
        selectedNodeIds: [planned.nodeId],
        status: t("status.action.addedModule", {
          nodeId: planned.nodeId,
          note: planned.note,
          rev: applied.revision.graphRevision,
        }),
      };
      syncSelectionAndParameter(false);
      emit();
    });
  }

  async function openPathInternal(path: string, reopened: boolean): Promise<void> {
    previewController.invalidate();
    await closeCurrentSession();
    resetSessionState();

    const opened = await client.openProject(path);
    eventSubscriber.attach(opened.sessionId);
    const diagnosticsCount = extractDiagnosticsCount(opened.diagnostics);
    authoritative = {
      ...authoritative,
      sessionId: opened.sessionId,
      revision: opened.revision,
      projectPath: path,
      diagnosticsCount,
    };

    const payload = await client.graph(opened.sessionId);
    let savedLayout: Record<string, CanvasPoint> = {};
    try {
      const info = await client.project(opened.sessionId);
      savedLayout = extractLayoutFromSnapshot(info.snapshot);
    } catch {
      // Optional metadata read; keep auto-layout fallback if unavailable.
    }
    ephemeral = {
      ...ephemeral,
      localPositions: savedLayout,
      layoutDirty: false,
    };
    applyGraphPayload(payload);
    resetHistory(payload.graph);
    await refreshEvents();

    const baseStatus = t(reopened ? "status.action.reopened" : "status.action.opened", {
      path,
      rev: payload.revision.graphRevision,
      nodes: payload.graph.nodes.length,
    });
    const diagSuffix =
      diagnosticsCount > 0 ? t("status.action.diagnosticsSuffix", { count: diagnosticsCount }) : "";
    ephemeral = { ...ephemeral, status: `${baseStatus}${diagSuffix}` };
    emit();
  }

  return {
    snapshot: currentSnapshot,
    subscribe(listener: (state: StudioStateSnapshot) => void): () => void {
      listeners.add(listener);
      listener(currentSnapshot());
      return () => {
        listeners.delete(listener);
      };
    },
    setLocale(nextLocale: Locale): void {
      if (locale === nextLocale) return;
      locale = nextLocale;
      emit();
    },
    setStatusNote(message: string): void {
      ephemeral = { ...ephemeral, error: null, status: message };
      emit();
    },
    setAgentPhase(phase: AgentVisualPhase): void {
      if (animation.agentPhase === phase) return;
      animation = { ...animation, agentPhase: phase };
      emit();
    },
    selectNode(nodeId: string): void {
      if (nodeId === "") {
        ephemeral = {
          ...ephemeral,
          selectedNodeId: "",
          selectedNodeIds: [],
          selectedParameterId: "",
          paramInput: "",
        };
        emit();
        return;
      }
      if (
        ephemeral.selectedNodeId === nodeId &&
        ephemeral.selectedNodeIds.length === 1 &&
        ephemeral.selectedNodeIds[0] === nodeId
      ) {
        return;
      }
      ephemeral = {
        ...ephemeral,
        selectedNodeId: nodeId,
        selectedNodeIds: [nodeId],
        selectedParameterId: "",
      };
      syncSelectionAndParameter(false);
      emit();
    },
    setSelection(nodeIds: readonly string[]): void {
      const nodes = authoritative.graph?.nodes ?? [];
      const valid = new Set(nodes.map((n) => n.id));
      const deduped: string[] = [];
      for (const id of nodeIds) {
        if (valid.has(id) && !deduped.includes(id)) deduped.push(id);
      }
      const primary = deduped[deduped.length - 1] ?? "";
      ephemeral = {
        ...ephemeral,
        selectedNodeId: primary,
        selectedNodeIds: deduped,
        selectedParameterId: primary === ephemeral.selectedNodeId ? ephemeral.selectedParameterId : "",
      };
      syncSelectionAndParameter(false);
      emit();
    },
    toggleNodeSelection(nodeId: string): void {
      if (nodeId === "") return;
      const exists = ephemeral.selectedNodeIds.includes(nodeId);
      const next = exists
        ? ephemeral.selectedNodeIds.filter((id) => id !== nodeId)
        : [...ephemeral.selectedNodeIds, nodeId];
      const primary = next[next.length - 1] ?? "";
      ephemeral = {
        ...ephemeral,
        selectedNodeId: primary,
        selectedNodeIds: next,
        selectedParameterId: primary === ephemeral.selectedNodeId ? ephemeral.selectedParameterId : "",
      };
      syncSelectionAndParameter(false);
      emit();
    },
    selectAllNodes(): void {
      const ids = (authoritative.graph?.nodes ?? []).map((node) => node.id);
      const primary = ids[ids.length - 1] ?? "";
      ephemeral = {
        ...ephemeral,
        selectedNodeId: primary,
        selectedNodeIds: ids,
      };
      syncSelectionAndParameter(false);
      emit();
    },
    clearSelection(): void {
      if (ephemeral.selectedNodeIds.length === 0 && ephemeral.selectedNodeId === "") return;
      ephemeral = {
        ...ephemeral,
        selectedNodeId: "",
        selectedNodeIds: [],
        selectedParameterId: "",
        paramInput: "",
      };
      emit();
    },
    selectParameter(parameterId: string): void {
      ephemeral = { ...ephemeral, selectedParameterId: parameterId };
      syncSelectionAndParameter(false);
      emit();
    },
    setParamInput(value: string): void {
      ephemeral = { ...ephemeral, paramInput: value };
      emit();
    },
    updateLocalPositions(updates: Readonly<Record<string, CanvasPoint>>): void {
      const editor = ephemeral.definitionEditor;
      if (editor !== null) {
        ephemeral = {
          ...ephemeral,
          definitionEditor: {
            ...editor,
            positions: { ...editor.positions, ...updates },
            dirty: true,
          },
        };
        emit();
        return;
      }
      ephemeral = {
        ...ephemeral,
        localPositions: { ...ephemeral.localPositions, ...updates },
        layoutDirty: true,
      };
      emit();
    },
    async bootstrap(): Promise<void> {
      await runAction(t("status.initializing"), async () => {
        const health = await client.health();
        const modules = await client.modules();
        authoritative = {
          ...authoritative,
          health,
          modules,
        };
        ephemeral = {
          ...ephemeral,
          status: t("status.connected", {
            service: health.service,
            native: health.native.loaded ? t("status.nativeLoaded") : t("status.nativeMissing"),
            count: modules.length,
          }),
        };
        emit();

        // Studio always boots into a usable project so the draw canvas and preview playback work immediately.
        if (!autoStartProject) return;
        if (authoritative.sessionId !== null) return;
        const created = await createProjectSession({ graphId: "untitled", seed: 42 });
        const operations: GraphOperation[] = [
          {
            type: "node.add",
            node: {
              id: "sine-1",
              moduleId: "anae.sine",
              moduleVersion: "0.1.0",
              layerId: "main",
              parameters: { frequency: 220 },
            },
          },
          { type: "output.set", output: { nodeId: "sine-1", portId: "audioOut" } },
        ];
        const applied = await client.applyCommand(created.sessionId, {
          operations,
          commandId: nextCommandId("startup"),
          expectedRevision: created.revision.graphRevision,
        });
        setLocalNodePosition("sine-1", { x: 280, y: 240 });
        applyCommandResult(applied);
        await persistLayoutMetadata();
        await refreshEvents();
        await refreshSamplesInternal();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.createdPlain", { rev: applied.revision.graphRevision }),
        };
        emit();
      });
    },
    async createPlainProject(): Promise<void> {
      await runAction(t("status.action.creatingPlain"), async () => {
        const created = await createProjectSession({ graphId: "migration-plain", seed: 42 });

        const operations: GraphOperation[] = [
          {
            type: "node.add",
            node: {
              id: "osc",
              moduleId: "anae.sine",
              moduleVersion: "0.1.0",
              layerId: "main",
              parameters: { frequency: 220 },
            },
          },
          {
            type: "node.add",
            node: {
              id: "amp",
              moduleId: "anae.gain",
              moduleVersion: "0.1.0",
              layerId: "main",
              parameters: { gain: 0.2 },
            },
          },
          {
            type: "connection.add",
            connection: {
              id: "osc-amp",
              from: { nodeId: "osc", portId: "audioOut" },
              to: { nodeId: "amp", portId: "audioIn" },
            },
          },
          { type: "output.set", output: { nodeId: "amp", portId: "audioOut" } },
        ];

        const applied = await client.applyCommand(created.sessionId, {
          operations,
          commandId: nextCommandId("new-plain"),
          expectedRevision: created.revision.graphRevision,
        });
        applyCommandResult(applied);
        const payload = await client.graph(created.sessionId);
        applyGraphPayload(payload);
        resetHistory(payload.graph);
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.createdPlain", { rev: applied.revision.graphRevision }),
        };
        emit();
      });
    },
    async openProjectPath(path: string, reopened = false): Promise<void> {
      await runAction(t("status.action.opening", { path }), () => openPathInternal(path, reopened));
    },
    async saveProject(pathOverride?: string): Promise<void> {
      const target = pathOverride ?? authoritative.projectPath;
      if (target === null || target === undefined) {
        await this.saveProjectAs();
        return;
      }
      await persistProjectFile(normalizeProjectPath(target));
    },
    async saveProjectAs(pathOverride?: string): Promise<void> {
      let target = pathOverride;
      if (target === undefined) {
        try {
          const picked = await client.dialogSaveProject(suggestedProjectName());
          if (picked.path === null) return;
          target = picked.path;
        } catch (error) {
          if (error instanceof AneApiError && error.code === "UNSUPPORTED_CAPABILITY") {
            ephemeral = {
              ...ephemeral,
              status: t("status.action.dialogUnavailable"),
              error: t("error.dialogUnavailable"),
            };
            emit();
            return;
          }
          await reportError(error);
          return;
        }
      }
      await persistProjectFile(normalizeProjectPath(target));
    },
    async openProjectViaDialog(): Promise<boolean> {
      try {
        const picked = await client.dialogOpenProject();
        if (picked.path !== null) {
          await openPathInternal(picked.path, false);
        }
        return true;
      } catch (error) {
        if (error instanceof AneApiError && error.code === "UNSUPPORTED_CAPABILITY") return false;
        await reportError(error);
        return true;
      }
    },
    async reopenProject(): Promise<void> {
      await runAction(t("status.action.reopening"), async () => {
        if (authoritative.sessionId === null) throw new Error(t("error.needSaveBeforeReopen"));
        const targetPath = authoritative.projectPath ?? PLAIN_PROJECT_PATH;
        await openPathInternal(targetPath, true);
      });
    },
    async addModule(moduleId: string): Promise<void> {
      await addModuleInternal(moduleId);
    },
    async addModuleAt(moduleId: string, position: CanvasPoint): Promise<void> {
      await addModuleInternal(moduleId, position);
    },
    async connectPorts(from: Endpoint, to: Endpoint): Promise<void> {
      if (editorState() !== null) {
        connectEditorPorts(from, to);
        return;
      }
      const current = authoritative.graph;
      if (authoritative.sessionId === null) {
        await reportError(new Error(t("error.noSession")));
        return;
      }
      if (current === null) {
        await reportError(new Error(t("error.noGraph")));
        return;
      }
      // Reject self-loops, same-port wires and duplicate connections before touching the server.
      if (from.nodeId === to.nodeId || from.portId === to.portId) return;
      const duplicate = current.connections.some(
        (connection) =>
          connection.from.nodeId === from.nodeId &&
          connection.from.portId === from.portId &&
          connection.to.nodeId === to.nodeId &&
          connection.to.portId === to.portId,
      );
      if (duplicate) return;

      // Variadic modules (e.g. anae.mixer) only accept ports up to their inputs
      // parameter; raise it in the same command before wiring the new source.
      const targetNode = current.nodes.find((node) => node.id === to.nodeId);
      const portMatch = /^in(\d+)$/.exec(to.portId);
      const operations: GraphOperation[] = [];
      if (targetNode !== undefined && portMatch !== null) {
        const definition = moduleDefinitionFor(targetNode);
        const gate = definition?.parameters.find((parameter) => parameter.id === "inputs");
        const index = Number(portMatch[1]);
        const active = Number(targetNode.parameters?.["inputs"] ?? gate?.default ?? 0);
        if (gate !== undefined && Number.isFinite(index) && index > active) {
          const maximum = gate.maximum ?? index;
          operations.push({
            type: "parameter.set",
            nodeId: to.nodeId,
            parameterId: "inputs",
            value: Math.min(index, maximum),
          });
        }
      }
      operations.push({
        type: "connection.add",
        connection: { id: connectionIdBetween(current, from, to), from, to },
      });

      await runAction(t("note.autoConnectTarget", { nodeId: to.nodeId, portId: to.portId }), async () => {
        const session = authoritative.sessionId;
        if (session === null) throw new Error(t("error.noSession"));
        const applied = await client.applyCommand(session, {
          operations,
          commandId: nextCommandId("connection-add"),
          expectedRevision: current.revision,
        });
        applyCommandResult(applied);
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t("note.autoConnectTarget", { nodeId: to.nodeId, portId: to.portId }),
        };
        emit();
      });
    },
    async setOutput(source: Endpoint | null): Promise<void> {
      if (editorState() !== null) {
        const editor = ephemeral.definitionEditor as DefinitionEditorState;
        if (source !== null) {
          const node = editor.graph.nodes.find((item) => item.id === source.nodeId);
          const definition = node === undefined ? undefined : moduleDefinitionFor(node);
          const port = definition?.outputs.find((item) => item.id === source.portId);
          if (node === undefined || port === undefined) return;
        }
        setEditorGraph({ ...editor.graph, output: source });
        ephemeral = { ...ephemeral, status: t("status.outputSet", { nodeId: source?.nodeId ?? "", portId: source?.portId ?? "" }) };
        emit();
        return;
      }
      const session = authoritative.sessionId;
      const current = authoritative.graph;
      if (session === null) {
        await reportError(new Error(t("error.noSession")));
        return;
      }
      if (current === null) {
        await reportError(new Error(t("error.noGraph")));
        return;
      }
      if (source !== null) {
        const node = current.nodes.find((item) => item.id === source.nodeId);
        const definition = node === undefined ? undefined : moduleDefinitionFor(node);
        const port = definition?.outputs.find((item) => item.id === source.portId);
        if (node === undefined || port === undefined || port.kind !== "audio") {
          await reportError(new Error(t("error.moduleMissing", { moduleId: source.nodeId })));
          return;
        }
      }
      await runAction(t("note.autoSetOutput"), async () => {
        const applied = await client.applyCommand(session, {
          operations: [{ type: "output.set", output: source }],
          commandId: nextCommandId("output-set"),
          expectedRevision: current.revision,
        });
        applyCommandResult(applied);
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: source === null
            ? t("status.action.deleting")
            : t("status.outputSet", { nodeId: source.nodeId, portId: source.portId }),
        };
        emit();
      });
    },
    async deleteNodes(nodeIds?: readonly string[]): Promise<void> {
      const targetIds = nodeIds !== undefined ? [...nodeIds] : [...ephemeral.selectedNodeIds];
      if (targetIds.length === 0) return;
      if (editorState() !== null) {
        deleteEditorNodes(targetIds);
        return;
      }
      await runAction(t("status.action.deleting"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));

        const unlockedIds = targetIds.filter((id) => {
          const node = current.nodes.find((item) => item.id === id);
          return node !== undefined && !isNodeLocked(node);
        });
        if (unlockedIds.length === 0) {
          ephemeral = { ...ephemeral, status: t("status.action.allLockedSkipDelete") };
          emit();
          return;
        }

        const operations: GraphOperation[] = unlockedIds.map((nodeId) => ({
          type: "node.remove",
          nodeId,
        }));
        const applied = await client.applyCommand(session, {
          operations,
          commandId: nextCommandId("node-remove"),
          ...expectedRevisionBody(),
        });

        const nextPositions = { ...ephemeral.localPositions };
        for (const id of unlockedIds) {
          delete nextPositions[id];
        }
        ephemeral = {
          ...ephemeral,
          localPositions: nextPositions,
          selectedNodeIds: ephemeral.selectedNodeIds.filter((id) => !unlockedIds.includes(id)),
          selectedNodeId: unlockedIds.includes(ephemeral.selectedNodeId) ? "" : ephemeral.selectedNodeId,
        };
        applyCommandResult(applied);
        await repairLayoutMetadata();
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.deleted", {
            count: unlockedIds.length,
            rev: applied.revision.graphRevision,
          }),
        };
        emit();
      });
    },
    async setNodesLocked(nodeIds: readonly string[], locked: boolean): Promise<void> {
      const editor = editorState();
      if (editor !== null) {
        setEditorGraph({
          ...editor.graph,
          nodes: editor.graph.nodes.map((node) =>
            nodeIds.includes(node.id) ? { ...node, locked } : node,
          ),
        });
        ephemeral = {
          ...ephemeral,
          localLockedIds: locked
            ? [...new Set([...ephemeral.localLockedIds, ...nodeIds])]
            : ephemeral.localLockedIds.filter((id) => !nodeIds.includes(id)),
          status: t(locked ? "status.action.localLocked" : "status.action.localUnlocked", { count: nodeIds.length }),
        };
        emit();
        return;
      }
      const current = authoritative.graph;
      if (current === null || nodeIds.length === 0) return;
      const validIds = nodeIds.filter((id) => current.nodes.some((n) => n.id === id));
      if (validIds.length === 0) return;

      await runAction(t("status.action.locking"), async () => {
        const session = authoritative.sessionId;
        if (session === null) throw new Error(t("error.noSession"));
        const operations: GraphOperation[] = validIds.map((nodeId) => ({
          type: "node.lock.set",
          nodeId,
          locked,
        }));
        try {
          const applied = await client.applyCommand(session, {
            operations,
            commandId: nextCommandId("node-lock"),
            ...expectedRevisionBody(),
          });
          // Clear any redundant local lock entries now that server holds authoritative lock state.
          const nextLocal = ephemeral.localLockedIds.filter((id) => !validIds.includes(id));
          ephemeral = { ...ephemeral, localLockedIds: nextLocal };
          applyCommandResult(applied);
          await refreshEvents();
          ephemeral = {
            ...ephemeral,
            status: t(locked ? "status.action.locked" : "status.action.unlocked", {
              count: validIds.length,
              rev: applied.revision.graphRevision,
            }),
          };
          emit();
        } catch (error) {
          // Graceful fallback when backend host has allow_node_lock=False (423 LOCKED_SCOPE).
          if (
            error instanceof AneApiError &&
            error.code === "LOCKED_SCOPE" &&
            /not allowed for this host/i.test(error.message)
          ) {
            const nextSet = new Set(ephemeral.localLockedIds);
            for (const id of validIds) {
              if (locked) nextSet.add(id);
              else nextSet.delete(id);
            }
            ephemeral = {
              ...ephemeral,
              localLockedIds: [...nextSet],
              error: null,
              status: t(locked ? "status.action.localLocked" : "status.action.localUnlocked", {
                count: validIds.length,
              }),
            };
            emit();
            return;
          }
          throw error;
        }
      });
    },
    async toggleNodeLock(nodeId: string): Promise<void> {
      const node = authoritative.graph?.nodes.find((item) => item.id === nodeId);
      if (node === undefined) return;
      await this.setNodesLocked([nodeId], !isNodeLocked(node));
    },
    copySelectedNodes(positions: Readonly<Record<string, CanvasPoint>>): boolean {
      const current = authoritative.graph;
      if (current === null || ephemeral.selectedNodeIds.length === 0) return false;
      const snapshot = copyNodes(
        current as unknown as Parameters<typeof copyNodes>[0],
        ephemeral.selectedNodeIds,
        positions,
        {},
      );
      if (snapshot === null) return false;
      clipboard = snapshot;
      consecutivePasteCount = 0;
      ephemeral = {
        ...ephemeral,
        hasClipboard: true,
        status: t("status.action.copied", { count: snapshot.nodes.length }),
      };
      emit();
      return true;
    },
    async pasteClipboard(targetCenter: CanvasPoint): Promise<void> {
      if (clipboard === null) return;
      const snap = clipboard;
      await runAction(t("status.action.pasting"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));

        const reservedNodes = new Set<string>();
        const reservedConns = new Set<string>();
        const cascade = consecutivePasteCount * 36;
        const plan = planPaste(
          snap,
          { x: targetCenter.x + cascade, y: targetCenter.y + cascade },
          (node) => {
            const id = nextNodeId(node.moduleId, current, reservedNodes);
            reservedNodes.add(id);
            return id;
          },
          () => {
            const id = nextConnectionId(current, reservedConns);
            reservedConns.add(id);
            return id;
          },
        );
        if (plan === null) return;

        const applied = await client.applyCommand(session, {
          operations: plan.operations as unknown as readonly GraphOperation[],
          commandId: nextCommandId("paste"),
          ...expectedRevisionBody(),
        });
        consecutivePasteCount += 1;

        const pastedPrimary = plan.nodeIds[plan.nodeIds.length - 1] ?? "";
        ephemeral = {
          ...ephemeral,
          localPositions: { ...ephemeral.localPositions, ...plan.positions },
          layoutDirty: true,
          selectedNodeId: pastedPrimary,
          selectedNodeIds: [...plan.nodeIds],
        };
        applyCommandResult(applied);
        animation = { ...animation, highlightedNodeIds: [...plan.nodeIds] };
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.pasted", {
            count: plan.nodeIds.length,
            rev: applied.revision.graphRevision,
          }),
        };
        emit();
      });
    },
    async applyParameter(): Promise<void> {
      await runAction(t("status.action.applyingParam"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));

        const node = current.nodes.find((item) => item.id === ephemeral.selectedNodeId) ?? null;
        if (node === null) throw new Error(t("error.noSelectedNode"));
        const definition = moduleDefinitionFor(node);
        const parameter: ParameterDefinition | null =
          definition?.parameters.find((item) => item.id === ephemeral.selectedParameterId) ?? null;
        if (parameter === null) throw new Error(t("error.noEditableParam"));

        const value = Number(ephemeral.paramInput);
        if (!Number.isFinite(value)) {
          throw new Error(t("error.paramNotNumber", { paramId: parameter.id }));
        }
        if (value < parameter.minimum || value > parameter.maximum) {
          throw new Error(
            t("error.paramOutOfRange", {
              paramId: parameter.id,
              min: parameter.minimum,
              max: parameter.maximum,
              unit: parameter.unit,
            }),
          );
        }

        const applied = await client.applyCommand(session, {
          operations: [{ type: "parameter.set", nodeId: node.id, parameterId: parameter.id, value }],
          commandId: nextCommandId("parameter-set"),
          ...expectedRevisionBody(),
        });
        applyCommandResult(applied);
        animation = { ...animation, highlightedNodeIds: [node.id] };
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.appliedParam", {
            nodeId: node.id,
            paramId: parameter.id,
            value,
            unit: parameter.unit,
            rev: applied.revision.graphRevision,
          }),
        };
        emit();
      });
    },
    async commitNodeParameter(nodeId: string, parameterId: string, rawValue: number): Promise<void> {
      if (editorState() !== null) {
        setEditorParameter(nodeId, parameterId, rawValue);
        return;
      }
      await runAction(t("status.action.applyingParam"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));

        const node = current.nodes.find((item) => item.id === nodeId) ?? null;
        if (node === null) throw new Error(t("error.noSelectedNode"));
        if (isNodeLocked(node)) return;
        const definition = moduleDefinitionFor(node);
        const parameter: ParameterDefinition | null =
          definition?.parameters.find((item) => item.id === parameterId) ?? null;
        if (parameter === null) throw new Error(t("error.noEditableParam"));

        if (!Number.isFinite(rawValue)) {
          throw new Error(t("error.paramNotNumber", { paramId: parameter.id }));
        }
        const value = Math.min(parameter.maximum, Math.max(parameter.minimum, rawValue));

        ephemeral = {
          ...ephemeral,
          selectedNodeId: node.id,
          selectedParameterId: parameter.id,
          paramInput: String(value),
        };

        const applied = await client.applyCommand(session, {
          operations: [{ type: "parameter.set", nodeId: node.id, parameterId: parameter.id, value }],
          commandId: nextCommandId("parameter-set"),
          ...expectedRevisionBody(),
        });
        applyCommandResult(applied);
        animation = { ...animation, highlightedNodeIds: [node.id] };
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.appliedParam", {
            nodeId: node.id,
            paramId: parameter.id,
            value,
            unit: parameter.unit,
            rev: applied.revision.graphRevision,
          }),
        };
        emit();
      });
    },
    async undo(): Promise<void> {
      const editor = editorState();
      if (editor !== null) {
        const previous = editor.undoStack[editor.undoStack.length - 1];
        if (previous === undefined) {
          ephemeral = { ...ephemeral, status: t("status.nothingToUndo") };
          emit();
          return;
        }
        ephemeral = {
          ...ephemeral,
          definitionEditor: {
            ...editor,
            graph: previous,
            undoStack: editor.undoStack.slice(0, -1),
            redoStack: [...editor.redoStack, editor.graph],
            dirty: true,
          },
        };
        syncSelectionAndParameter();
        ephemeral = { ...ephemeral, status: t("status.action.undone", { rev: 0 }) };
        emit();
        return;
      }
      const previous = undoStack[undoStack.length - 1];
      if (previous === undefined) {
        ephemeral = { ...ephemeral, error: null, status: t("status.nothingToUndo") };
        emit();
        return;
      }
      await runAction(t("status.action.undoing"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const operations = diffGraphOperations(current, previous);
        historyOperation = true;
        try {
          if (operations.length > 0) {
            const applied = await client.applyCommand(session, {
              operations,
              commandId: nextCommandId("undo"),
              ...expectedRevisionBody(),
            });
            applyCommandResult(applied);
          }
          undoStack.pop();
          redoStack.push(current);
          if (redoStack.length > MAX_HISTORY) redoStack.shift();
        } finally {
          historyOperation = false;
        }
        await repairLayoutMetadata();
        await refreshEvents();
        await refreshSamplesInternal();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.undone", { rev: authoritative.revision?.graphRevision ?? 0 }),
        };
        emit();
      });
    },
    async redo(): Promise<void> {
      const editor = editorState();
      if (editor !== null) {
        const next = editor.redoStack[editor.redoStack.length - 1];
        if (next === undefined) {
          ephemeral = { ...ephemeral, status: t("status.nothingToRedo") };
          emit();
          return;
        }
        ephemeral = {
          ...ephemeral,
          definitionEditor: {
            ...editor,
            graph: next,
            redoStack: editor.redoStack.slice(0, -1),
            undoStack: [...editor.undoStack, editor.graph],
            dirty: true,
          },
        };
        syncSelectionAndParameter();
        ephemeral = { ...ephemeral, status: t("status.action.redone", { rev: 0 }) };
        emit();
        return;
      }
      const target = redoStack[redoStack.length - 1];
      if (target === undefined) {
        ephemeral = { ...ephemeral, error: null, status: t("status.nothingToRedo") };
        emit();
        return;
      }
      await runAction(t("status.action.redoing"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const operations = diffGraphOperations(current, target);
        historyOperation = true;
        try {
          if (operations.length > 0) {
            const applied = await client.applyCommand(session, {
              operations,
              commandId: nextCommandId("redo"),
              ...expectedRevisionBody(),
            });
            applyCommandResult(applied);
          }
          redoStack.pop();
          undoStack.push(current);
          if (undoStack.length > MAX_HISTORY) undoStack.shift();
        } finally {
          historyOperation = false;
        }
        await repairLayoutMetadata();
        await refreshEvents();
        await refreshSamplesInternal();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.redone", { rev: authoritative.revision?.graphRevision ?? 0 }),
        };
        emit();
      });
    },
    async importAudioFile(file: File): Promise<void> {
      await runAction(t("status.action.importingAudio", { name: file.name }), async () => {
        const session = authoritative.sessionId;
        if (session === null) throw new Error(t("error.noSession"));
        const decoded = await decodeAudioBuffer(file);
        if (decoded === null) {
          ephemeral = {
            ...ephemeral,
            status: t("status.action.failed"),
            error: t("error.audioUnsupported", { name: file.name }),
          };
          emit();
          return;
        }
        const pcm16 = encodePcm16Wav(decoded.channels, decoded.sampleRate);
        const assetId = await sha256Bytes(pcm16);
        const base64Bytes = bytesToBase64(pcm16);
        const facts = {
          sampleRate: decoded.sampleRate,
          channels: Math.min(2, decoded.channels.length),
          durationSeconds: decoded.durationSeconds,
        };
        const rev = authoritative.revision;
        if (rev === null) {
          ephemeral = { ...ephemeral, status: t("status.action.importedAudioLocal", { name: file.name }) };
          emit();
          return;
        }
        try {
          const committed = await client.commitEdit(session, {
            operations: [{
              type: "asset.put",
              asset: { assetId, bytes: base64Bytes, name: file.name, mimeType: "audio/wav" },
            }],
            editId: nextCommandId("import-audio-asset"),
            expectedGraphRevision: rev.graphRevision,
            expectedDefinitionRevision: rev.definitionRevision,
          });
          authoritative = { ...authoritative, revision: committed.revision, graph: committed.graph };
        } catch (error) {
          await reportError(error);
          return;
        }
        // Keep the decoded facts available for the upcoming drag-in binding.
        decodedFactsByAsset.set(assetId, facts);
        await refreshEvents();
        await refreshSamplesInternal();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.importedAudioAsset", { name: file.name }),
        };
        emit();
      });
    },
    async refreshSamples(): Promise<void> {
      await refreshSamplesInternal();
    },
    async addSamplePlayer(assetId: string, name: string, position?: CanvasPoint): Promise<void> {
      if (editorState() !== null) {
        addEditorSamplePlayer(assetId, position);
        ephemeral = { ...ephemeral, status: t("samples.addedAsNode") };
        emit();
        return;
      }
      await runAction(t("samples.addedAsNode"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const sampleDef = moduleDefinitionById("anae.sample-player");
        const sample = authoritative.samples.find((item) => item.assetId === assetId);
        if (sampleDef === undefined) {
          throw new Error(t("error.moduleMissing", { moduleId: "anae.sample-player" }));
        }
        if (sample === undefined) throw new Error(t("error.notFound", { name }));

        const planned = planModuleAdd(sampleDef, current);
        const layerId = targetLayerId();
        const applied = await client.applyCommand(session, {
          operations: withLayer(planned.operations, layerId),
          commandId: nextCommandId("sample-player-node"),
          ...expectedRevisionBody(),
        });
        if (position !== undefined) setLocalNodePosition(planned.nodeId, position);
        applyCommandResult(applied);

        const decoded = decodedFactsByAsset.get(assetId);
        const binding: ProjectSampleBinding = decoded !== undefined
          ? {
              assetId,
              name: sample.name,
              sampleRate: decoded.sampleRate,
              durationSeconds: decoded.durationSeconds,
              channels: decoded.channels,
            }
          : {
              assetId,
              name: sample.name,
              sampleRate: sample.sampleRate ?? 48000,
              durationSeconds: sample.durationSeconds ?? 1,
              channels: sample.channels ?? 1,
            };
        const rev = authoritative.revision;
        if (rev !== null) {
          try {
            const committed = await client.commitEdit(session, {
              operations: [
                {
                  type: "metadata.set",
                  sampleBindings: {
                    ...prunedSampleBindings(authoritative.graph),
                    [planned.nodeId]: binding,
                  },
                },
              ],
              editId: nextCommandId("sample-binding"),
              expectedGraphRevision: rev.graphRevision,
              expectedDefinitionRevision: rev.definitionRevision,
            });
            authoritative = { ...authoritative, revision: committed.revision, graph: committed.graph };
          } catch (error) {
            try {
              const rolled = await client.applyCommand(session, {
                operations: [{ type: "node.remove", nodeId: planned.nodeId }],
                commandId: nextCommandId("sample-binding-rollback"),
                ...expectedRevisionBody(),
              });
              applyCommandResult(rolled);
            } catch {
              // Rollback is best-effort.
            }
            throw error;
          }
        }

        if (position !== undefined) await persistLayoutMetadata();
        animation = { ...animation, highlightedNodeIds: [planned.nodeId] };
        ephemeral = {
          ...ephemeral,
          selectedNodeId: planned.nodeId,
          selectedNodeIds: [planned.nodeId],
          status: t("samples.addedAsNode"),
        };
        emit();
        await refreshEvents();
        await refreshSamplesInternal();
      });
    },
    async analyzeMix(durationSeconds = 1): Promise<void> {
      const session = authoritative.sessionId;
      const revision = authoritative.revision;
      if (session === null) {
        await reportError(new Error(t("error.noSession")));
        return;
      }
      monitor = { ...monitor, loading: true };
      emit();
      try {
        // Analyse in stereo even when the graph is mono: the monitor shows a
        // left/right peak readout, and a mono render would hide that section.
        const rendered = await client.renderWav(session, { durationSeconds, channels: 2 });
        monitor = {
          wav: rendered.wav,
          sha256: rendered.wavSha256,
          frames: rendered.frames,
          revision: revision === null ? null : revision.graphRevision,
          loading: false,
        };
        ephemeral = { ...ephemeral, lastWavSha: rendered.wavSha256 };
      } catch (error) {
        monitor = { ...monitor, loading: false };
        await reportError(error);
        return;
      }
      emit();
    },
    async addTrigger(nodeId: string, portId: string, timeSeconds: number): Promise<void> {
      await runAction(t("status.action.addingModule", { moduleId: "trigger" }), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const seconds = Math.max(0, Math.round(timeSeconds * 1000) / 1000);
        const base = `trigger-${nodeId}-${portId}`.replace(/[^a-zA-Z0-9-]+/g, "-");
        const taken = new Set(current.timeline.map((event) => event.id));
        let eventId = base;
        let counter = 1;
        while (taken.has(eventId)) {
          counter += 1;
          eventId = `${base}-${counter}`;
        }
        const applied = await client.applyCommand(session, {
          operations: [
            { type: "timeline.add", event: {
              id: eventId,
              type: "trigger",
              timeSeconds: seconds,
              target: { nodeId, portId },
            } as never },
          ],
          commandId: nextCommandId("timeline-add"),
          ...expectedRevisionBody(),
        });
        applyCommandResult(applied);
        await refreshEvents();
        ephemeral = { ...ephemeral, status: t("status.triggerAdded", { nodeId, portId, seconds }) };
        emit();
      });
    },
    async removeTimelineEvent(eventId: string): Promise<void> {
      await runAction(t("status.action.deleting"), async () => {
        const session = authoritative.sessionId;
        if (session === null) throw new Error(t("error.noSession"));
        const applied = await client.applyCommand(session, {
          operations: [{ type: "timeline.remove", eventId }],
          commandId: nextCommandId("timeline-remove"),
          ...expectedRevisionBody(),
        });
        applyCommandResult(applied);
        await refreshEvents();
        emit();
      });
    },
    async addLayer(name: string): Promise<void> {
      await runAction(t("status.action.addingModule", { moduleId: name }), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const label = name.trim();
        if (label === "") throw new Error(t("error.moduleMissing", { moduleId: name }));
        const slug = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "layer";
        const taken = new Set(current.layers.map((layer) => layer.id));
        let layerId = slug;
        let counter = 1;
        while (taken.has(layerId)) {
          counter += 1;
          layerId = `${slug}-${counter}`;
        }
        const applied = await client.applyCommand(session, {
          operations: [{ type: "layer.add", layer: { id: layerId, name: label, locked: false } }],
          commandId: nextCommandId("layer-add"),
          ...expectedRevisionBody(),
        });
        applyCommandResult(applied);
        await refreshEvents();
        ephemeral = { ...ephemeral, status: t("status.layerAdded", { name: label }) };
        emit();
      });
    },
    async moveSelectionToLayer(layerId: string): Promise<void> {
      await runAction(t("status.action.movingToLayer"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const layer = current.layers.find((item) => item.id === layerId);
        if (layer === undefined) throw new Error(t("error.notFound", { name: layerId }));
        const selected = new Set(ephemeral.selectedNodeIds);
        if (selected.size === 0) throw new Error(t("error.noSelection"));
        const target: SoundGraph = {
          ...current,
          nodes: current.nodes.map((node) =>
            selected.has(node.id) ? { ...node, layerId } : node,
          ),
        };
        const operations = diffGraphOperations(current, target);
        if (operations.length === 0) {
          ephemeral = { ...ephemeral, status: t("status.action.movedToLayer", { count: 0, layer: layer.name }) };
          emit();
          return;
        }
        const applied = await client.applyCommand(session, {
          operations,
          commandId: nextCommandId("node-layer"),
          ...expectedRevisionBody(),
        });
        applyCommandResult(applied);
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.movedToLayer", { count: selected.size, layer: layer.name }),
        };
        emit();
      });
    },
    setActiveLayer(layerId: string): void {
      ephemeral = { ...ephemeral, activeLayerId: layerId };
      emit();
    },
    async setLayerLocked(layerId: string, locked: boolean): Promise<void> {
      await runAction(t("status.action.layerLocking"), async () => {
        const session = authoritative.sessionId;
        if (session === null) throw new Error(t("error.noSession"));
        const layer = authoritative.graph?.layers.find((item) => item.id === layerId);
        if (layer === undefined) throw new Error(t("error.notFound", { name: layerId }));
        const applied = await client.applyCommand(session, {
          operations: [{ type: "layer.lock.set", layerId, locked }],
          commandId: nextCommandId("layer-lock"),
          ...expectedRevisionBody(),
        });
        applyCommandResult(applied);
        await refreshEvents();
        ephemeral = {
          ...ephemeral,
          status: t(locked ? "status.action.layerLocked" : "status.action.layerUnlocked", { layer: layer.name }),
        };
        emit();
      });
    },
    toggleLayerVisibility(layerId: string): void {
      const hidden = new Set(ephemeral.hiddenLayerIds);
      if (hidden.has(layerId)) hidden.delete(layerId);
      else hidden.add(layerId);
      ephemeral = { ...ephemeral, hiddenLayerIds: [...hidden] };
      emit();
    },
    toggleSoloLayer(layerId: string): void {
      ephemeral = {
        ...ephemeral,
        soloLayerId: ephemeral.soloLayerId === layerId ? null : layerId,
      };
      emit();
    },
    async createSubgraphFromSelection(name: string): Promise<void> {
      await runAction(t("status.action.creatingSubgraph"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const selectedIds = ephemeral.selectedNodeIds;
        if (selectedIds.length === 0) throw new Error(t("error.noSelection"));
        const label = name.trim();
        if (label === "") throw new Error(t("error.subgraphNameRequired"));
        const slug = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "subgraph";
        const existing = new Set(authoritative.subgraphDefinitions.map((item) => item.id));
        let id = `anae.subgraph.${slug}`;
        let counter = 1;
        while (existing.has(id)) {
          counter += 1;
          id = `anae.subgraph.${slug}-${counter}`;
        }
        // Internal WAV sample players travel by content identity (0.3.0 slots).
        const sampleBindings: Record<string, string> = {};
        for (const [nodeId, binding] of Object.entries(authoritative.sampleBindings)) {
          sampleBindings[nodeId] = binding.assetId;
        }
        // A selection may contain call nodes; the adapter needs the full catalog
        // so nested definition references stay resolvable.
        let catalog: readonly unknown[] = [];
        try {
          const info = await client.project(session);
          catalog = (info.snapshot as unknown as {
            readonly subgraphDefinitions?: readonly unknown[];
          } | undefined)?.subgraphDefinitions ?? [];
        } catch {
          catalog = [];
        }
        const wrapped = wrapSelectionForEditor({
          graph: current as never,
          selectedIds,
          modules: authoritative.modules as never,
          definitions: catalog as never,
          sampleBindings,
          version: "0.1.0",
          id,
          description: label,
        });
        if (!wrapped.ok) {
          throw new Error(wrapped.error.message);
        }
        const { definition, operations, callNodeId } = wrapped.value;
        const rev = authoritative.revision;
        if (rev === null) throw new Error(t("error.noGraph"));

        const committed = await client.commitEdit(session, {
          operations: [{ type: "definition.put", definition } as never],
          editId: nextCommandId("subgraph-put"),
          expectedGraphRevision: rev.graphRevision,
          expectedDefinitionRevision: rev.definitionRevision,
        });
        authoritative = { ...authoritative, revision: committed.revision, graph: committed.graph };

        // Replace the selection with the wrapped call node.
        const graphOps = operations as unknown as GraphOperation[];
        if (graphOps.length > 0) {
          const applied = await client.applyCommand(session, {
            operations: graphOps,
            commandId: nextCommandId("subgraph-wrap"),
            ...expectedRevisionBody(),
          });
          applyCommandResult(applied);
        }
        await repairLayoutMetadata();
        await refreshModules();
        await refreshEvents();
        await refreshSamplesInternal();
        ephemeral = {
          ...ephemeral,
          selectedNodeId: callNodeId,
          selectedNodeIds: [callNodeId],
          status: t("status.action.subgraphCreated", { name: label }),
        };
        emit();
      });
    },
    async insertSubgraphCall(id: string, version: string, position?: CanvasPoint): Promise<void> {
      await runAction(t("status.action.insertingSubgraph"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const definition = moduleDefinitionById(id, version);
        if (definition === undefined) throw new Error(t("error.moduleMissing", { moduleId: id }));
        const planned = planModuleAdd(definition, current);
        const layerId = targetLayerId();
        const applied = await client.applyCommand(session, {
          operations: withLayer(planned.operations, layerId),
          commandId: nextCommandId("subgraph-call"),
          ...expectedRevisionBody(),
        });
        if (position !== undefined) setLocalNodePosition(planned.nodeId, position);
        applyCommandResult(applied);
        if (position !== undefined) await persistLayoutMetadata();
        animation = { ...animation, highlightedNodeIds: [planned.nodeId] };
        ephemeral = {
          ...ephemeral,
          selectedNodeId: planned.nodeId,
          selectedNodeIds: [planned.nodeId],
          status: t("status.action.subgraphInserted", { nodeId: planned.nodeId }),
        };
        emit();
        await refreshEvents();
      });
    },
    async removeSubgraph(id: string, version: string): Promise<void> {
      await runAction(t("status.action.removingSubgraph"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));
        const rev = authoritative.revision;
        if (rev === null) throw new Error(t("error.noGraph"));
        let committed;
        try {
          committed = await client.commitEdit(session, {
            operations: [{ type: "definition.remove", id, version }],
            editId: nextCommandId("subgraph-remove"),
            expectedGraphRevision: rev.graphRevision,
            expectedDefinitionRevision: rev.definitionRevision,
          });
        } catch (error) {
          if (error instanceof AneApiError && error.code === "LOCKED_SCOPE") {
            ephemeral = {
              ...ephemeral,
              status: t("status.action.failed"),
              error: t("error.subgraphInUse", { id }),
            };
            emit();
            return;
          }
          throw error;
        }
        authoritative = { ...authoritative, revision: committed.revision, graph: committed.graph };
        await refreshModules();
        await refreshEvents();
        await refreshSamplesInternal();
        ephemeral = { ...ephemeral, status: t("status.action.subgraphRemoved", { id }) };
        emit();
      });
    },
    async preview(): Promise<void> {
      const session = authoritative.sessionId;
      if (session === null) {
        await reportError(new Error(t("error.noSession")));
        return;
      }
      ephemeral = { ...ephemeral, error: null, status: t("status.action.previewing") };
      emit();

      const outcome = await previewController.play(session, { durationSeconds: 0.5 });
      if (outcome.status === "cancelled") return;
      if (outcome.status === "failed") {
        await reportError(outcome.error);
        return;
      }
      if (outcome.status === "playback-blocked") {
        await reportError(new Error(t("error.playbackBlocked", { message: errorMessage(outcome.error) })));
        return;
      }

      ephemeral = {
        ...ephemeral,
        status: t("status.action.previewPlayed", {
          rev: outcome.rendered.revision.graphRevision,
          frames: outcome.rendered.frames,
        }),
        lastWavSha: outcome.rendered.wavSha256,
      };
      monitor = {
        wav: outcome.rendered.wav,
        sha256: outcome.rendered.wavSha256,
        frames: outcome.rendered.frames,
        revision: outcome.rendered.revision.graphRevision,
        loading: false,
      };
      emit();
      await refreshEvents();
    },
    stopPreview(): void {
      previewController.stop();
      ephemeral = { ...ephemeral, status: t("status.action.previewStopped") };
      emit();
    },
    async exportWav(): Promise<void> {
      await runAction(t("status.action.exporting"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null) throw new Error(t("error.noGraph"));

        const profile = renderProfileFor(current);
        ephemeral = {
          ...ephemeral,
          status: t("status.action.renderingExport", {
            duration: profile.durationSeconds,
            channels: profile.channels,
          }),
        };
        emit();

        const rendered = await client.renderWav(session, {
          durationSeconds: profile.durationSeconds,
          channels: profile.channels,
          sampleRate: 48000,
          blockFrames: 128,
          seed: current.seed,
          ...expectedRevisionBody(),
        });

        let sha256 = rendered.wavSha256;
        try {
          sha256 = await sha256Fn(rendered.wav);
        } catch {
          // Keep server hash when subtle crypto is unavailable.
        }

        const mismatchError =
          sha256 !== rendered.wavSha256
            ? t("error.shaMismatch", { local: sha256, remote: rendered.wavSha256 })
            : null;

        downloadFn?.(rendered.wav, `anae-studio-${rendered.revision.graphRevision}.wav`);
        await refreshEvents();

        ephemeral = {
          ...ephemeral,
          lastWavSha: sha256,
          error: mismatchError,
          status: t("status.action.exported", {
            rev: rendered.revision.graphRevision,
            frames: rendered.frames,
            sha: sha256.slice(0, 12),
          }),
        };
        emit();
      });
    },
    async openDefinitionEditor(id: string, version: string): Promise<void> {
      await runAction(t("status.action.openingDefinition"), async () => {
        const session = authoritative.sessionId;
        if (session === null) throw new Error(t("error.noSession"));
        const info = await client.project(session);
        const raw = ((info.snapshot as unknown as {
          readonly subgraphDefinitions?: readonly Record<string, unknown>[];
        } | undefined)?.subgraphDefinitions ?? []);
        const found = raw.find(
          (definition) => definition["id"] === id && definition["version"] === version,
        );
        if (found === undefined) throw new Error(t("error.definitionNotFound", { id, version }));
        const graph = definitionToGraph(found as never) as unknown as SoundGraph;
        // Internal canvas starts with a readable, non-overlapping arrangement
        // (the shared grid helper spaces nodes closer than the card width).
        const positions: Record<string, CanvasPoint> = {};
        let column = 0;
        let row = 0;
        const place = (nodeId: string): void => {
          positions[nodeId] = { x: 80 + column * 340, y: 90 + row * 330 };
          column += 1;
          if (column >= 3) {
            column = 0;
            row += 1;
          }
        };
        for (const node of graph.nodes) place(node.id);
        place('$output');
        const slots: Record<string, string> = {};
        const samples = Array.isArray(found["samples"]) ? found["samples"] : [];
        for (const sample of samples) {
          const entry = sample as Record<string, unknown>;
          if (typeof entry["localNodeId"] === "string" && typeof entry["assetId"] === "string") {
            slots[entry["localNodeId"]] = entry["assetId"];
          }
        }
        ephemeral = {
          ...ephemeral,
          selectedNodeId: "",
          selectedNodeIds: [],
          localLockedIds: [],
          definitionEditor: {
            id,
            version,
            label: String(found["description"] ?? id),
            base: found,
            graph,
            positions,
            sampleSlots: slots,
            dirty: false,
            undoStack: [],
            redoStack: [],
          },
          status: t("status.action.editingDefinition", { id, version }),
        };
        syncSelectionAndParameter();
        emit();
      });
    },
    closeDefinitionEditor(): void {
      if (ephemeral.definitionEditor === null) return;
      ephemeral = {
        ...ephemeral,
        definitionEditor: null,
        selectedNodeId: "",
        selectedNodeIds: [],
        localLockedIds: [],
        status: t("status.action.leftDefinition"),
      };
      syncSelectionAndParameter();
      emit();
    },
    async saveDefinitionEditor(): Promise<void> {
      const editor = ephemeral.definitionEditor;
      if (editor === null) return;
      await runAction(t("status.action.savingDefinition"), async () => {
        const session = authoritative.sessionId;
        const current = authoritative.graph;
        const revision = authoritative.revision;
        if (session === null) throw new Error(t("error.noSession"));
        if (current === null || revision === null) throw new Error(t("error.noGraph"));
        const info = await client.project(session);
        const catalog = ((info.snapshot as unknown as {
          readonly subgraphDefinitions?: readonly unknown[];
        } | undefined)?.subgraphDefinitions ?? []) as never[];
        const saved = saveEditedDefinition({
          base: editor.base as never,
          internalGraph: editor.graph as never,
          sampleSlots: editor.sampleSlots,
          mainGraph: current as never,
          catalog,
          modules: authoritative.modules as never,
        });
        if (!saved.ok) throw new Error(saved.error.message);
        const { nextDefinition, plan } = saved.value;
        const committed = await client.commitEdit(session, {
          operations: [{ type: "definition.put", definition: nextDefinition } as never],
          editId: nextCommandId("definition-save"),
          expectedGraphRevision: revision.graphRevision,
          expectedDefinitionRevision: revision.definitionRevision,
        });
        authoritative = { ...authoritative, revision: committed.revision, graph: committed.graph };
        if (plan.operations.length > 0) {
          const applied = await client.applyCommand(session, {
            operations: plan.operations as unknown as GraphOperation[],
            commandId: nextCommandId("definition-upgrade"),
            ...expectedRevisionBody(),
          });
          applyCommandResult(applied);
        }
        ephemeral = {
          ...ephemeral,
          definitionEditor: null,
          selectedNodeId: "",
          selectedNodeIds: [],
          localLockedIds: [],
        };
        await repairLayoutMetadata();
        await refreshModules();
        await refreshEvents();
        await refreshSamplesInternal();
        ephemeral = {
          ...ephemeral,
          status: t("status.action.definitionSaved", {
            id: nextDefinition.id,
            version: nextDefinition.version,
          }),
        };
        emit();
      });
    },
    async dispose(): Promise<void> {
      previewController.invalidate();
      eventSubscriber.reset();
      await closeCurrentSession();
    },
  };
}
