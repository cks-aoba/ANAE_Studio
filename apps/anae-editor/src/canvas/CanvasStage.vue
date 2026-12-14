<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import type {
  CanvasPoint,
  ModuleDefinition,
  NodeInstance,
  ParameterDefinition,
  PortDefinition,
  SoundGraph,
} from "../../../../packages/anae-api-client/src/index.ts";
import {
  clampZoom,
  panAt,
  screenToWorld,
  wireHitStrokeWidth,
  zoomAt,
  type Point,
  type ViewState,
} from "../canvas-interaction.ts";
import AgentScreenAura, { type AuraOrigin } from "../fx/glass/AgentScreenAura.vue";
import LiquidActionButton, {
  type ActionButtonClickPayload,
  type ActionButtonStatus,
} from "../fx/glass/LiquidActionButton.vue";
import LiquidGlassMenu, { type LiquidMenuItem } from "../fx/glass/LiquidGlassMenu.vue";
import LiquidGlassSlider from "../fx/glass/LiquidGlassSlider.vue";
import LiquidGlassTabs, { type LiquidGlassTabOption } from "../fx/glass/LiquidGlassTabs.vue";
import {
  isBipolarParameter,
  isLogarithmicParameter,
  roundForDisplay,
} from "../fx/glass/liquidSliderEngine.ts";
import type { MessageKey } from "../i18n/index.ts";
import { nodesInRect, rectFromPoints, type NodeBox, type Rect } from "../selection.ts";
import { shortcutAction } from "../shortcuts.ts";
import {
  formatAttachmentSize,
  type AgentAttachment,
  type AgentAttachmentKind,
} from "../studio/agent/types.ts";
import type { AgentVisualPhase } from "../studio/store/projectStore.ts";
import {
  buildBezierWirePath,
  CANVAS_MARGIN,
  COLUMN_GAP,
  computeAutoLayout,
  estimateNodeHeight,
  NODE_WIDTH,
  PORT_GAP,
  PORT_TOP,
  portCenter,
  portTop,
} from "./layout.ts";
import NodeVisualizer from "./NodeVisualizer.vue";
import { visualizerKindForModule } from "./nodeVisualizerMath.ts";
import ScriptStage from "./ScriptStage.vue";

export type CanvasViewMode = "draw" | "script";

const props = defineProps<{
  graph: SoundGraph | null;
  modules: readonly ModuleDefinition[];
  selectedNodeId: string;
  selectedNodeIds: readonly string[];
  /** M2.5-10d-02: one wire can be selected; node and wire selection never mix. */
  selectedConnectionId?: string;
  localPositions: Readonly<Record<string, CanvasPoint>>;
  /** Nodes the user placed explicitly; the untouched-layout separation skips them. */
  pinnedNodeIds?: readonly string[];
  localLockedIds: readonly string[];
  hiddenLayerIds?: readonly string[];
  soloLayerId?: string | null;
  hasClipboard: boolean;
  busy: boolean;
  playing: boolean;
  dark: boolean;
  canvasMode: CanvasViewMode;
  showAgentBar: boolean;
  agentPhase: AgentVisualPhase;
  auraOrigin: AuraOrigin | null;
  agentButtonStatus: ActionButtonStatus;
  agentGeneratedScript: string;
  scriptViewSource: "graph" | "agent";
  t: (key: MessageKey, params?: Readonly<Record<string, string | number>>) => string;
  moduleLabel: (moduleId: string) => string;
  moduleDefinitionFor: (node: NodeInstance) => ModuleDefinition | undefined;
}>();

const emit = defineEmits<{
  (e: "select-node", nodeId: string): void;
  (e: "set-selection", nodeIds: readonly string[]): void;
  (e: "toggle-node-selection", nodeId: string): void;
  (e: "select-all"): void;
  (e: "clear-selection"): void;
  (e: "update-positions", updates: Readonly<Record<string, CanvasPoint>>): void;
  (e: "commit-parameter", nodeId: string, parameterId: string, value: number): void;
  (e: "commit-parameters", nodeId: string, params: Readonly<Record<string, number>>): void;
  (e: "delete-nodes", nodeIds: readonly string[]): void;
  (e: "select-connection", connectionId: string): void;
  (e: "delete-connection", connectionId: string): void;
  (e: "set-nodes-locked", nodeIds: readonly string[], locked: boolean): void;
  (e: "toggle-node-lock", nodeId: string): void;
  (e: "copy-selection", positions: Readonly<Record<string, CanvasPoint>>): void;
  (e: "paste-selection", targetCenter: CanvasPoint): void;
  (e: "undo"): void;
  (e: "redo"): void;
  (e: "update:canvasMode", mode: CanvasViewMode): void;
  (
    e: "trigger-agent-preview",
    payload: {
      prompt: string;
      attachments: readonly AgentAttachment[];
      origin?: ActionButtonClickPayload;
      thinking: boolean;
    },
  ): void;
  (e: "connect-ports", payload: { from: { nodeId: string; portId: string }; to: { nodeId: string; portId: string } }): void;
  (e: "add-node-at", payload: { moduleId: string; x: number; y: number }): void;
  (e: "add-sample-at", payload: { assetId: string; x: number; y: number }): void;
  (e: "set-output", payload: { source: { nodeId: string; portId: string } | null }): void;
}>();

const promptDraft = ref("");
const bodyShellRef = ref<HTMLDivElement | null>(null);
const viewportRef = ref<HTMLDivElement | null>(null);
const capsuleRef = ref<HTMLDivElement | null>(null);
const attachWrapRef = ref<HTMLDivElement | null>(null);
const imageInputRef = ref<HTMLInputElement | null>(null);
const audioInputRef = ref<HTMLInputElement | null>(null);
const attachMenuOpen = ref(false);
const pendingAttachments = ref<AgentAttachment[]>([]);
const THINKING_STORAGE_KEY = "anae.agentThinking";
const thinkingEnabled = ref<boolean>(
  (() => {
    try {
      return window.localStorage.getItem(THINKING_STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  })(),
);
let attachmentCounter = 0;

function setThinking(value: boolean): void {
  thinkingEnabled.value = value;
  try {
    window.localStorage.setItem(THINKING_STORAGE_KEY, thinkingEnabled.value ? "1" : "0");
  } catch {
    // Storage may be unavailable; the toggle still works for this session.
  }
}

// Infinite pan / zoom viewport state (reuses canvas-interaction.ts)
const view = ref<ViewState>({ pan: { x: 48, y: 36 }, zoom: 1 });
const isPanning = ref(false);
const spaceHeld = ref(false);
const lastPointerWorld = ref<Point | null>(null);
const userHasDragged = ref(false);
/** True once the user pans or zooms; container resizes then keep their view. */
const viewTouched = ref(false);

// Marquee box selection state
const marqueeRect = ref<Rect | null>(null);
let marqueeState: {
  pointerId: number;
  startClient: Point;
  startWorld: Point;
  additive: boolean;
  baseSelection: readonly string[];
  moved: boolean;
} | null = null;

// Panning drag state
let panState: {
  pointerId: number;
  originPan: Point;
  startClient: Point;
} | null = null;

// Single or multi-node dragging state
let nodeDragState: {
  pointerId: number;
  startClient: Point;
  nodeStartPositions: Record<string, Point>;
  moved: boolean;
} | null = null;

// Live inline slider preview values (keyed by `${nodeId}:${paramId}`)
const liveParamValues = reactive<Record<string, number>>({});

interface NodeParameterControl {
  readonly def: ParameterDefinition;
  readonly value: number;
  readonly bipolar: boolean;
  readonly logarithmic: boolean;
  readonly accentColor: string;
  readonly step: number;
}

interface NodeView {
  readonly id: string;
  readonly moduleId: string;
  readonly moduleVersion: string;
  readonly label: string;
  readonly x: number;
  readonly y: number;
  readonly height: number;
  readonly parameters: readonly NodeParameterControl[];
  readonly inputs: readonly PortDefinition[];
  readonly outputs: readonly PortDefinition[];
  readonly portRows: number;
  readonly selected: boolean;
  readonly locked: boolean;
  readonly isOutput: boolean;
  readonly accentKind: "audio" | "control" | "event";
}

interface WireView {
  readonly id: string;
  readonly d: string;
  readonly kind: "audio" | "control" | "event";
  /** False for the synthetic terminal wire: it mirrors the output, not a connection. */
  readonly connection: boolean;
}

// Drag-to-connect state: one port dot is being wired to a target port
interface PortDragState {
  readonly pointerId: number;
  readonly nodeId: string;
  readonly portId: string;
  readonly direction: "in" | "out";
  readonly kind: "audio" | "control" | "event";
  readonly origin: Point;
}

interface WirePreview {
  readonly origin: Point;
  readonly pointer: Point;
  readonly kind: "audio" | "control" | "event";
}

let portDragState: PortDragState | null = null;

// Dragging the terminal output node (UI-only; its position persists as `$output`).
let outputDragState: {
  pointerId: number;
  startClient: Point;
  startPosition: CanvasPoint;
} | null = null;

/** Start a wire drag from the terminal node's audio input back to a producer. */
function onOutputPortPointerDown(e: PointerEvent): void {
  if (e.button !== 0 || spaceHeld.value) return;
  e.preventDefault();
  e.stopPropagation();
  const position = outputNodePosition.value;
  const origin: Point = { x: position.x, y: position.y + portCenter(0) };
  portDragState = {
    pointerId: e.pointerId,
    nodeId: OUTPUT_NODE_ID,
    portId: "audioIn",
    direction: "in",
    kind: "audio",
    origin,
  };
  const world = clientToWorld(e.clientX, e.clientY);
  wirePreview.value = { origin, pointer: world, kind: "audio" };
  const vp = viewportRef.value;
  if (vp !== null) vp.setPointerCapture(e.pointerId);
}

function onOutputPointerDown(e: PointerEvent): void {
  if (e.button === 1 || e.button === 2 || (e.button === 0 && spaceHeld.value)) return;
  if (e.button !== 0) return;
  e.stopPropagation();  const vp = viewportRef.value;
  if (vp !== null) vp.setPointerCapture(e.pointerId);
  outputDragState = {
    pointerId: e.pointerId,
    startClient: { x: e.clientX, y: e.clientY },
    startPosition: { ...outputNodePosition.value },
  };
}
const wirePreview = ref<WirePreview | null>(null);
const dragOverCanvas = ref(false);

const MODULE_DRAG_MIME = "text/x-anae-module";
const SAMPLE_DRAG_MIME = "text/x-anae-sample";

const wirePreviewPath = computed<{ readonly d: string; readonly kind: WireView["kind"] } | null>(() => {
  const preview = wirePreview.value;
  if (preview === null) return null;
  return {
    d: buildBezierWirePath(preview.origin.x, preview.origin.y, preview.pointer.x, preview.pointer.y),
    kind: preview.kind,
  };
});

const leanOriginStyle = computed(() => {
  const origin = props.auraOrigin;
  const host = bodyShellRef.value;
  if (origin === null || host === null) {
    return { transformOrigin: "50% 92%" };
  }
  const rect = host.getBoundingClientRect();
  if (rect.width <= 1 || rect.height <= 1) {
    return { transformOrigin: "50% 92%" };
  }
  const lx = Math.max(0, Math.min(rect.width, origin.x - rect.left));
  const ly = Math.max(0, Math.min(rect.height, origin.y - rect.top));
  return { transformOrigin: `${lx.toFixed(1)}px ${ly.toFixed(1)}px` };
});

const canvasModeOptions = computed<readonly LiquidGlassTabOption[]>(() => [
  { id: "draw", label: props.t("canvas.mode.draw") },
  { id: "script", label: props.t("canvas.mode.script") },
]);

const nodes = computed<readonly NodeInstance[]>(() => props.graph?.nodes ?? []);
const connections = computed(() => props.graph?.connections ?? []);
const selectedSet = computed(() => new Set(props.selectedNodeIds));
const localLockedSet = computed(() => new Set(props.localLockedIds));

const graphSummary = computed(() =>
  props.graph === null
    ? props.t("canvas.context.empty")
    : props.t("canvas.context.summary", {
        graphId: props.graph.graphId,
        nodes: nodes.value.length,
        connections: connections.value.length,
      }),
);

const autoLayout = computed(() => computeAutoLayout(props.graph));

const resolvedPositions = computed<Record<string, CanvasPoint>>(() => {
  const result: Record<string, CanvasPoint> = {};
  const auto = autoLayout.value;
  const current = props.graph;
  if (current === null) return result;

  // 1) Seed from saved/dragged positions first
  for (const node of current.nodes) {
    const custom = props.localPositions[node.id];
    if (custom !== undefined) {
      result[node.id] = { x: custom.x, y: custom.y };
    }
  }

  // 2) Place any node missing from saved layout cleanly downstream of its upstream neighbor (or auto-layout)
  for (const node of current.nodes) {
    if (result[node.id] !== undefined) continue;
    const incoming = current.connections.find((c) => c.to.nodeId === node.id && result[c.from.nodeId] !== undefined);
    if (incoming !== undefined) {
      const src = result[incoming.from.nodeId]!;
      result[node.id] = { x: src.x + NODE_WIDTH + 68, y: src.y };
    } else {
      result[node.id] = auto[node.id] ?? { x: CANVAS_MARGIN, y: CANVAS_MARGIN };
    }
  }

  // 3) Before user drags manually, gently separate any overlapping cards authored for older compact fixtures
  if (!userHasDragged.value) {
    const heights = new Map<string, number>();
    for (const node of current.nodes) {
      const def = props.moduleDefinitionFor(node);
      const hasViz = visualizerKindForModule(node.moduleId) !== null;
      heights.set(
        node.id,
        estimateNodeHeight(def?.inputs.length ?? 0, def?.outputs.length ?? 0, def?.parameters.length ?? 0, hasViz),
      );
    }
    const ordered = [...current.nodes].sort((a, b) => {
      const pa = result[a.id]!;
      const pb = result[b.id]!;
      return pa.y - pb.y || pa.x - pb.x;
    });
    const pinned = new Set(props.pinnedNodeIds ?? []);
    for (let i = 0; i < ordered.length; i += 1) {
      const a = ordered[i]!;
      const pa = result[a.id]!;
      const ha = heights.get(a.id) ?? 150;
      for (let j = i + 1; j < ordered.length; j += 1) {
        const b = ordered[j]!;
        const pb = result[b.id]!;
        // A node the user dropped or pasted keeps the exact point it was put at.
        if (pinned.has(b.id)) continue;
        const horizOverlap = pa.x < pb.x + NODE_WIDTH + 18 && pa.x + NODE_WIDTH + 18 > pb.x;
        const minNextY = pa.y + ha + 20;
        if (horizOverlap && pb.y < minNextY) {
          result[b.id] = { x: pb.x, y: minNextY };
        }
      }
    }
    // The terminal OUTPUT card is UI-only, so this untouched-layout pass has to
    // clear it too: a card underneath it would hide its ports (M2.5-10d-03).
    const terminal = outputNodePosition.value;
    for (const node of current.nodes) {
      if (pinned.has(node.id)) continue;
      const point = result[node.id];
      if (point === undefined) continue;
      const height = heights.get(node.id) ?? 150;
      const overlapsX = point.x < terminal.x + NODE_WIDTH + 18
        && point.x + NODE_WIDTH + 18 > terminal.x;
      const overlapsY = point.y < terminal.y + OUTPUT_NODE_HEIGHT + 18
        && point.y + height + 18 > terminal.y;
      if (overlapsX && overlapsY) {
        result[node.id] = { x: point.x, y: terminal.y + OUTPUT_NODE_HEIGHT + 20 };
      }
    }
  }

  return result;
});

function accentKindFor(
  inputs: readonly PortDefinition[],
  outputs: readonly PortDefinition[],
): "audio" | "control" | "event" {
  if (outputs.some((p) => p.kind === "control")) return "control";
  if (outputs.some((p) => p.kind === "event")) return "event";
  if (inputs.some((p) => p.kind === "event") && !outputs.some((p) => p.kind === "audio")) return "event";
  return "audio";
}

function accentColorForParam(param: ParameterDefinition): string {
  if (isBipolarParameter(param.minimum, param.maximum)) return "#bf5af2";
  if (param.unit === "Hz") return "#3291FF";
  if (param.unit === "s") return "#38bdf8";
  if (param.unit === "dB" || param.unit === "linear") return "#30d158";
  return "#ff9f0a";
}

function stepForParam(param: ParameterDefinition): number {
  const span = Math.abs(param.maximum - param.minimum);
  if (param.unit === "Hz") return span >= 500 ? 1 : 0.1;
  if (span >= 100) return 1;
  if (span >= 10) return 0.1;
  return 0.01;
}

function paramKey(nodeId: string, parameterId: string): string {
  return `${nodeId}:${parameterId}`;
}

// Clear stale live preview overrides whenever authoritative graph revision advances
watch(
  () => props.graph?.revision,
  () => {
    for (const key of Object.keys(liveParamValues)) {
      delete liveParamValues[key];
    }
  },
);

const visibleNodes = computed<readonly NodeInstance[]>(() => {
  const current = props.graph;
  if (current === null) return [];
  const solo = props.soloLayerId ?? null;
  const hidden = new Set(props.hiddenLayerIds ?? []);
  return current.nodes.filter((node) => {
    const layerId = node.layerId ?? "main";
    if (solo !== null) return layerId === solo;
    return !hidden.has(layerId);
  });
});

const nodeViews = computed<readonly NodeView[]>(() => {
  const current = props.graph;
  if (current === null) return [];
  const positions = resolvedPositions.value;
  return visibleNodes.value.map((node) => {
    const definition = props.moduleDefinitionFor(node);
    const position = positions[node.id] ?? { x: CANVAS_MARGIN, y: CANVAS_MARGIN };
    const inputs = definition?.inputs ?? [];
    const outputs = definition?.outputs ?? [];
    const portRows = Math.max(inputs.length, outputs.length, 1);
    const params: NodeParameterControl[] = (definition?.parameters ?? [])
      // `sampleId` is the internal handle of the bound asset, not a sound
      // parameter: editing it would point the card at a handle that does not
      // exist while the sample binding stays on the old file.
      .filter((def) => !(node.moduleId === "anae.sample-player" && def.id === "sampleId"))
      .map((def) => {
      const key = paramKey(node.id, def.id);
      const live = liveParamValues[key];
      const serverVal = node.parameters[def.id] ?? def.default;
      return {
        def,
        value: live !== undefined ? live : serverVal,
        bipolar: isBipolarParameter(def.minimum, def.maximum),
        logarithmic: isLogarithmicParameter(def.minimum, def.maximum, def.unit),
        accentColor: accentColorForParam(def),
        step: stepForParam(def),
      };
    });
    const hasViz = visualizerKindForModule(node.moduleId) !== null;
    const height = estimateNodeHeight(inputs.length, outputs.length, params.length, hasViz);
    const locked = node.locked === true || localLockedSet.value.has(node.id);
    return {
      id: node.id,
      moduleId: node.moduleId,
      moduleVersion: node.moduleVersion,
      label: props.moduleLabel(node.moduleId),
      x: position.x,
      y: position.y,
      height,
      parameters: params,
      inputs,
      outputs,
      portRows,
      selected: selectedSet.value.has(node.id),
      locked,
      isOutput: current.output?.nodeId === node.id,
      accentKind: accentKindFor(inputs, outputs),
    };
  });
});

/** Synthetic terminal node: the project's audio output (not a graph node). */
const OUTPUT_NODE_ID = "$output";
const OUTPUT_NODE_LABEL = "OUTPUT";
const OUTPUT_NODE_HEIGHT = 96;

const outputNodePosition = computed<CanvasPoint>(() => {
  // The terminal keeps a stable spot: deriving it from the current producer made
  // it jump every time the project output changed. Drag it once to pin it.
  const stored = props.localPositions[OUTPUT_NODE_ID];
  if (stored !== undefined) return { x: stored.x, y: stored.y };
  return { x: 980, y: 210 };
});

const wires = computed<readonly WireView[]>(() => {
  const current = props.graph;
  if (current === null) return [];
  const viewMap = new Map(nodeViews.value.map((v) => [v.id, v] as const));
  const result: WireView[] = [];
  for (const connection of current.connections) {
    const from = viewMap.get(connection.from.nodeId);
    const to = viewMap.get(connection.to.nodeId);
    if (from === undefined || to === undefined) continue;
    const fromIndex = Math.max(0, from.outputs.findIndex((port) => port.id === connection.from.portId));
    const toIndex = Math.max(0, to.inputs.findIndex((port) => port.id === connection.to.portId));
    const sourcePort = from.outputs[fromIndex];
    const kind = sourcePort?.kind ?? "audio";
    const x1 = from.x + NODE_WIDTH;
    const y1 = from.y + portCenter(fromIndex);
    const x2 = to.x;
    const y2 = to.y + portCenter(toIndex);
    result.push({
      id: connection.id,
      d: buildBezierWirePath(x1, y1, x2, y2),
      kind,
      connection: true,
    });
  }
  // Terminal wire: the producer that feeds the project output -> output node.
  const output = current.output;
  if (output !== null) {
    const from = viewMap.get(output.nodeId);
    if (from !== undefined) {
      const fromIndex = Math.max(0, from.outputs.findIndex((port) => port.id === output.portId));
      const position = outputNodePosition.value;
      result.push({
        id: `${OUTPUT_NODE_ID}-wire`,
        d: buildBezierWirePath(from.x + NODE_WIDTH, from.y + portCenter(fromIndex),
                               position.x, position.y + portCenter(0)),
        kind: "audio",
        connection: false,
      });
    }
  }
  return result;
});

const allSelectedLocked = computed(() => {
  if (props.selectedNodeIds.length === 0) return false;
  const viewMap = new Map(nodeViews.value.map((v) => [v.id, v] as const));
  return props.selectedNodeIds.every((id) => viewMap.get(id)?.locked === true);
});

/* ── Wire selection, context menu and deletion (M2.5-10d-02) ── */
const wireMenu = ref<{ readonly connectionId: string; readonly x: number; readonly y: number } | null>(null);
const selectableWires = computed(() => wires.value.filter((wire) => wire.connection));
const selectedWireId = computed(() => props.selectedConnectionId ?? "");
const wireHitWidth = computed(() => `${wireHitStrokeWidth(view.value.zoom)}px`);

function onWirePointerDown(wire: WireView, event: PointerEvent): void {
  if (!wire.connection || event.button !== 0) return;
  event.stopPropagation();
  wireMenu.value = null;
  emit("select-connection", wire.id);
}

function onWireContextMenu(wire: WireView, event: MouseEvent): void {
  if (!wire.connection) return;
  event.preventDefault();
  event.stopPropagation();
  emit("select-connection", wire.id);
  const stage = bodyShellRef.value?.getBoundingClientRect();
  const stageScale =
    bodyShellRef.value && stage && bodyShellRef.value.clientWidth > 0
      ? stage.width / bodyShellRef.value.clientWidth
      : 1;
  wireMenu.value = {
    connectionId: wire.id,
    x: Math.round((event.clientX - (stage?.left ?? 0)) / stageScale),
    y: Math.round((event.clientY - (stage?.top ?? 0)) / stageScale),
  };
}

function closeWireMenu(): void {
  wireMenu.value = null;
}

function deleteWireFromMenu(): void {
  const id = wireMenu.value?.connectionId ?? "";
  wireMenu.value = null;
  if (id !== "") emit("delete-connection", id);
}

const zoomPercent = computed(() => `${Math.round(view.value.zoom * 100)}%`);

const viewportBgStyle = computed(() => {
  const z = view.value.zoom;
  const grid = Math.max(10, 22 * z);
  const px = view.value.pan.x;
  const py = view.value.pan.y;
  return {
    backgroundSize: `100% 100%, 100% 100%, 100% 100%, ${grid.toFixed(2)}px ${grid.toFixed(2)}px`,
    backgroundPosition: `0 0, 0 0, 0 0, ${px.toFixed(1)}px ${py.toFixed(1)}px`,
  };
});

const worldTransformStyle = computed(() => ({
  transform: `translate(${view.value.pan.x}px, ${view.value.pan.y}px) scale(${view.value.zoom})`,
}));

function viewportScale(): number {
  const vp = viewportRef.value;
  if (vp === null || vp.clientWidth <= 0) return 1;
  const rect = vp.getBoundingClientRect();
  if (rect.width <= 0) return 1;
  const ratio = rect.width / vp.clientWidth;
  return Number.isFinite(ratio) && ratio > 0.1 ? ratio : 1;
}

function clientToViewportLocal(clientX: number, clientY: number): Point {
  const vp = viewportRef.value;
  if (vp === null) return { x: clientX, y: clientY };
  const rect = vp.getBoundingClientRect();
  const scale = viewportScale();
  return {
    x: (clientX - rect.left) / scale,
    y: (clientY - rect.top) / scale,
  };
}

function clientToWorld(clientX: number, clientY: number): Point {
  return screenToWorld(clientToViewportLocal(clientX, clientY), { left: 0, top: 0 }, view.value);
}

function fitToGraph(): void {
  // An explicit fit hands the view back to the automatic one.
  viewTouched.value = false;
  const vp = viewportRef.value;
  if (vp === null || nodeViews.value.length === 0) {
    view.value = { pan: { x: 48, y: 36 }, zoom: 1 };
    return;
  }
  const viewW = vp.clientWidth || vp.getBoundingClientRect().width;
  const viewH = vp.clientHeight || vp.getBoundingClientRect().height;
  if (viewW <= 40 || viewH <= 40) return;

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const nv of nodeViews.value) {
    minX = Math.min(minX, nv.x);
    minY = Math.min(minY, nv.y);
    maxX = Math.max(maxX, nv.x + NODE_WIDTH);
    maxY = Math.max(maxY, nv.y + nv.height);
  }
  // The terminal OUTPUT card is UI-only and not part of `nodeViews`; leaving it
  // out of the bounds let "fit" (and the initial view) park it outside the
  // visible canvas at 1366x768, where its port could not be clicked.
  const terminal = outputNodePosition.value;
  minX = Math.min(minX, terminal.x);
  minY = Math.min(minY, terminal.y);
  maxX = Math.max(maxX, terminal.x + NODE_WIDTH);
  maxY = Math.max(maxY, terminal.y + OUTPUT_NODE_HEIGHT);
  const contentW = Math.max(1, maxX - minX);
  const contentH = Math.max(1, maxY - minY);
  const padX = 52;
  const padTop = 44;
  const padBottom = 104; // leave clean breathing room above bottom Agent capsule
  const availW = Math.max(120, viewW - padX * 2);
  const availH = Math.max(120, viewH - padTop - padBottom);
  const fitZoom = clampZoom(Math.min(1, availW / contentW, availH / contentH));
  const panX = padX + (availW - contentW * fitZoom) / 2 - minX * fitZoom;
  const panY = padTop + (availH - contentH * fitZoom) / 2 - minY * fitZoom;
  view.value = { pan: { x: Math.round(panX), y: Math.round(panY) }, zoom: fitZoom };
}

function resetZoom(): void {
  viewTouched.value = true;
  const vp = viewportRef.value;
  if (vp === null) {
    view.value = { pan: { x: 48, y: 36 }, zoom: 1 };
    return;
  }
  const viewW = vp.clientWidth || vp.getBoundingClientRect().width;
  const viewH = vp.clientHeight || vp.getBoundingClientRect().height;
  view.value = zoomAt(view.value, { x: viewW / 2, y: viewH / 2 }, { left: 0, top: 0 }, 1);
}

function stepZoom(factor: number): void {
  viewTouched.value = true;
  const vp = viewportRef.value;
  if (vp === null) return;
  const viewW = vp.clientWidth || vp.getBoundingClientRect().width;
  const viewH = vp.clientHeight || vp.getBoundingClientRect().height;
  view.value = zoomAt(view.value, { x: viewW / 2, y: viewH / 2 }, { left: 0, top: 0 }, view.value.zoom * factor);
}

// Auto-fit cleanly whenever switching to a different graph (opening plain / combined / new project)
watch(
  () => props.graph?.graphId,
  (nextId, prevId) => {
    if (nextId && nextId !== prevId) {
      userHasDragged.value = false;
      viewTouched.value = false;
      requestAnimationFrame(() => fitToGraph());
    }
  },
);

/**
 * Re-fit when the canvas container changes size (window resize, dock collapse),
 * but only while the user has not taken over the view. A manual pan or zoom is
 * kept: the "适应画布" button is the explicit way back (M2.5-10d-04).
 */
let resizeObserver: ResizeObserver | null = null;
watch(viewportRef, (element) => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  if (element === null || typeof ResizeObserver === "undefined") return;
  let lastWidth = element.clientWidth;
  let lastHeight = element.clientHeight;
  resizeObserver = new ResizeObserver(() => {
    const width = element.clientWidth;
    const height = element.clientHeight;
    if (Math.abs(width - lastWidth) < 2 && Math.abs(height - lastHeight) < 2) return;
    lastWidth = width;
    lastHeight = height;
    if (viewTouched.value) return;
    requestAnimationFrame(() => fitToGraph());
  });
  resizeObserver.observe(element);
}, { flush: "post" });

/* ── Viewport Pointer & Wheel Interaction (Pan, Zoom, Marquee Box Select) ── */
function onViewportWheel(e: WheelEvent): void {
  if (props.canvasMode !== "draw") return;
  e.preventDefault();
  viewTouched.value = true;
  const localPoint = clientToViewportLocal(e.clientX, e.clientY);
  const scaleFactor = Math.exp(-e.deltaY * 0.00115);
  const nextZoom = clampZoom(view.value.zoom * scaleFactor);
  view.value = zoomAt(view.value, localPoint, { left: 0, top: 0 }, nextZoom);
}

function onViewportPointerDown(e: PointerEvent): void {
  const vp = viewportRef.value;
  if (vp === null) return;
  // A click on empty canvas dismisses the wire menu and the wire selection.
  wireMenu.value = null;

  // Middle (button === 1), right (button === 2) or Space + Left button -> pan canvas anywhere!
  if (e.button === 1 || e.button === 2 || (e.button === 0 && spaceHeld.value)) {
    e.preventDefault();
    vp.setPointerCapture(e.pointerId);
    viewTouched.value = true;
    isPanning.value = true;
    panState = {
      pointerId: e.pointerId,
      originPan: { ...view.value.pan },
      startClient: { x: e.clientX, y: e.clientY },
    };
    return;
  }

  // Left-drag on empty canvas background -> Marquee box selection
  if (e.button === 0) {
    const startWorld = clientToWorld(e.clientX, e.clientY);
    vp.setPointerCapture(e.pointerId);
    marqueeState = {
      pointerId: e.pointerId,
      startClient: { x: e.clientX, y: e.clientY },
      startWorld,
      additive: e.shiftKey || e.ctrlKey || e.metaKey,
      baseSelection: [...props.selectedNodeIds],
      moved: false,
    };
    marqueeRect.value = null;
  }
}

/* ── Port Drag-to-Connect (Output -> Input / Input -> Output) ── */
function onPortPointerDown(
  nodeView: NodeView,
  port: PortDefinition,
  direction: "in" | "out",
  index: number,
  e: PointerEvent,
): void {
  if (props.canvasMode !== "draw") return;
  // Middle / right / Space+drag keep panning the canvas instead of starting a wire
  if (e.button !== 0 || spaceHeld.value) return;

  e.preventDefault();
  e.stopPropagation();

  const vp = viewportRef.value;
  const origin: Point = {
    x: direction === "out" ? nodeView.x + NODE_WIDTH : nodeView.x,
    y: nodeView.y + portCenter(index),
  };
  portDragState = {
    pointerId: e.pointerId,
    nodeId: nodeView.id,
    portId: port.id,
    direction,
    kind: port.kind,
    origin,
  };
  wirePreview.value = {
    origin,
    pointer: clientToWorld(e.clientX, e.clientY),
    kind: port.kind,
  };
  if (vp !== null) {
    vp.setPointerCapture(e.pointerId);
  }
}

function resolveConnectTarget(e: PointerEvent, drag: PortDragState): { nodeId: string; portId: string } | null {
  const x = e.clientX;
  const y = e.clientY;

  // Prefer the element directly under the pointer, then fall back to a small
  // geometric search so the drop still resolves when a transient overlay (wire
  // preview, aura canvas, glass surface) swallows the hit test.
  const candidates: Element[] = [];
  const direct = document.elementFromPoint(x, y)?.closest("[data-port-node-id]") ?? null;
  if (direct !== null) candidates.push(direct);
  // Ports sit ~22px apart, so a plain radius search used to resolve to whichever
  // input came first in DOM order. Rank the fallbacks by distance instead.
  const nearby = [...document.querySelectorAll("[data-port-node-id]")]
    .map((element) => {
      const rect = element.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) return { element, distance: Number.POSITIVE_INFINITY };
      const centerX = rect.x + rect.width / 2;
      const centerY = rect.y + rect.height / 2;
      return { element, distance: Math.hypot(centerX - x, centerY - y) };
    })
    .filter((entry) => entry.distance <= 24 && entry.element !== direct)
    .sort((left, right) => left.distance - right.distance);
  for (const entry of nearby) candidates.push(entry.element);

  const targetDirection = drag.direction === "out" ? "in" : "out";
  for (const target of candidates) {
    const nodeId = target.getAttribute("data-port-node-id");
    const portId = target.getAttribute("data-port-port-id");
    const direction = target.getAttribute("data-port-direction");
    const kind = target.getAttribute("data-port-kind");
    if (nodeId === null || portId === null) continue;
    // Only the opposite direction and the same signal kind can be connected
    if (direction !== targetDirection || kind !== drag.kind) continue;
    if (nodeId === drag.nodeId && portId === drag.portId) continue;
    return { nodeId, portId };
  }
  return null;
}

function cancelPortDrag(): void {
  const vp = viewportRef.value;
  if (portDragState !== null && vp !== null && vp.hasPointerCapture(portDragState.pointerId)) {
    vp.releasePointerCapture(portDragState.pointerId);
  }
  portDragState = null;
  wirePreview.value = null;
}

function onViewportPointerMove(e: PointerEvent): void {
  const scale = viewportScale();
  const pointerWorld = clientToWorld(e.clientX, e.clientY);
  lastPointerWorld.value = pointerWorld;

  if (portDragState !== null && e.pointerId === portDragState.pointerId) {
    wirePreview.value = {
      origin: portDragState.origin,
      pointer: pointerWorld,
      kind: portDragState.kind,
    };
    return;
  }

  if (panState !== null && e.pointerId === panState.pointerId) {
    const scaledStart = { x: panState.startClient.x / scale, y: panState.startClient.y / scale };
    const scaledNow = { x: e.clientX / scale, y: e.clientY / scale };
    view.value = {
      ...view.value,
      pan: panAt(panState.originPan, scaledStart, scaledNow),
    };
    return;
  }

  if (outputDragState !== null && e.pointerId === outputDragState.pointerId) {
    const dx = (e.clientX - outputDragState.startClient.x) / (view.value.zoom * scale);
    const dy = (e.clientY - outputDragState.startClient.y) / (view.value.zoom * scale);
    emit("update-positions", {
      [OUTPUT_NODE_ID]: {
        x: Math.round(outputDragState.startPosition.x + dx),
        y: Math.round(outputDragState.startPosition.y + dy),
      },
    });
    return;
  }

  if (nodeDragState !== null && e.pointerId === nodeDragState.pointerId) {
    const dx = (e.clientX - nodeDragState.startClient.x) / (view.value.zoom * scale);
    const dy = (e.clientY - nodeDragState.startClient.y) / (view.value.zoom * scale);
    if (!nodeDragState.moved && Math.hypot(e.clientX - nodeDragState.startClient.x, e.clientY - nodeDragState.startClient.y) > 3) {
      nodeDragState.moved = true;
      if (!userHasDragged.value) {
        // Freeze current clean non-overlapping positions before switching to freeform drag
        emit("update-positions", { ...resolvedPositions.value });
        userHasDragged.value = true;
      }
    }
    if (nodeDragState.moved) {
      const updates: Record<string, CanvasPoint> = {};
      for (const [id, startPos] of Object.entries(nodeDragState.nodeStartPositions)) {
        updates[id] = {
          x: Math.round(startPos.x + dx),
          y: Math.round(startPos.y + dy),
        };
      }
      emit("update-positions", updates);
    }
    return;
  }

  if (marqueeState !== null && e.pointerId === marqueeState.pointerId) {
    if (
      !marqueeState.moved &&
      Math.hypot(e.clientX - marqueeState.startClient.x, e.clientY - marqueeState.startClient.y) > 4
    ) {
      marqueeState.moved = true;
    }
    if (!marqueeState.moved) return;

    const currentWorld = clientToWorld(e.clientX, e.clientY);
    const rect = rectFromPoints(marqueeState.startWorld, currentWorld);
    marqueeRect.value = rect;

    const boxes: NodeBox[] = nodeViews.value.map((nv) => ({
      id: nv.id,
      x: nv.x,
      y: nv.y,
      width: NODE_WIDTH,
      height: nv.height,
    }));
    const inside = nodesInRect(rect, boxes);
    const nextSelection = marqueeState.additive
      ? [...new Set([...marqueeState.baseSelection, ...inside])]
      : inside;
    emit("set-selection", nextSelection);
  }
}

function finishViewportPointer(e: PointerEvent): void {
  const vp = viewportRef.value;

  if (portDragState !== null && e.pointerId === portDragState.pointerId) {
    const drag = portDragState;
    portDragState = null;
    wirePreview.value = null;
    if (vp !== null && vp.hasPointerCapture(e.pointerId)) vp.releasePointerCapture(e.pointerId);
    // pointercancel (e.g. OS gesture interruption) must cancel cleanly without connecting
    if (e.type !== "pointercancel") {
      const target = resolveConnectTarget(e, drag);
      if (target !== null) {
        // Freeze the current on-screen layout before the graph changes so the
        // auto-layout pass cannot move nodes when a connection is added.
        emit("update-positions", { ...resolvedPositions.value });
        const source = { nodeId: drag.nodeId, portId: drag.portId };
        // Wiring into the terminal output node sets the project output instead of
        // creating a graph connection (the output node is not a graph node).
        if (target.nodeId === OUTPUT_NODE_ID) {
          emit("set-output", { source: drag.direction === "out" ? source : target });
        } else if (drag.nodeId === OUTPUT_NODE_ID) {
          emit("set-output", { source: target });
        } else if (drag.direction === "out") {
          emit("connect-ports", { from: source, to: target });
        } else {
          emit("connect-ports", { from: target, to: source });
        }
      }
    }
    return;
  }

  if (panState !== null && e.pointerId === panState.pointerId) {
    panState = null;
    isPanning.value = false;
    if (vp !== null && vp.hasPointerCapture(e.pointerId)) vp.releasePointerCapture(e.pointerId);
    return;
  }

  if (outputDragState !== null && e.pointerId === outputDragState.pointerId) {
    outputDragState = null;
    if (vp !== null && vp.hasPointerCapture(e.pointerId)) vp.releasePointerCapture(e.pointerId);
    return;
  }

  if (nodeDragState !== null && e.pointerId === nodeDragState.pointerId) {
    nodeDragState = null;
    if (vp !== null && vp.hasPointerCapture(e.pointerId)) vp.releasePointerCapture(e.pointerId);
    return;
  }

  if (marqueeState !== null && e.pointerId === marqueeState.pointerId) {
    const wasClickOnly = !marqueeState.moved && !marqueeState.additive;
    marqueeState = null;
    marqueeRect.value = null;
    if (vp !== null && vp.hasPointerCapture(e.pointerId)) vp.releasePointerCapture(e.pointerId);
    if (wasClickOnly) {
      emit("clear-selection");
    }
  }
}

/* ── Palette Module Drag & Drop (add a module where it is dropped) ── */
function onViewportDragOver(e: DragEvent): void {
  const transfer = e.dataTransfer;
  if (transfer === null) return;
  transfer.dropEffect = "copy";
  if (transfer.types.includes(MODULE_DRAG_MIME)) {
    dragOverCanvas.value = true;
  }
}

function onViewportDragEnter(e: DragEvent): void {
  if (e.dataTransfer?.types.includes(MODULE_DRAG_MIME) ?? false) {
    dragOverCanvas.value = true;
  }
}

function onViewportDragLeave(e: DragEvent): void {
  const related = e.relatedTarget;
  const vp = viewportRef.value;
  // Moving between children of the viewport is not actually leaving it
  if (vp !== null && related instanceof Node && vp.contains(related)) return;
  dragOverCanvas.value = false;
}

function onViewportDrop(e: DragEvent): void {
  dragOverCanvas.value = false;
  const transfer = e.dataTransfer;
  if (transfer === null) return;
  const moduleId = transfer.getData(MODULE_DRAG_MIME);
  const assetId = transfer.getData(SAMPLE_DRAG_MIME);
  if (moduleId === "" && assetId === "") return;

  const world = clientToWorld(e.clientX, e.clientY);
  const x = Math.round(world.x - 40);
  const y = Math.round(world.y - 20);
  if (moduleId !== "") {
    emit("add-node-at", { moduleId, x, y });
  } else {
    emit("add-sample-at", { assetId, x, y });
  }
}

/* ── Node Card Pointer Interaction (Select, Multi-Select, Drag) ── */
function onNodePointerDown(nodeView: NodeView, e: PointerEvent): void {
  // Middle / right mouse button or Space+drag pan the canvas instead of dragging the node
  // (the event bubbles up to the viewport pan handler).
  if (e.button === 1 || e.button === 2 || spaceHeld.value) return;
  if (e.button !== 0) return;
  wireMenu.value = null;

  e.stopPropagation();
  const isAdditive = e.shiftKey || e.ctrlKey || e.metaKey;

  if (isAdditive) {
    emit("toggle-node-selection", nodeView.id);
    return;
  }

  const alreadyInMulti = selectedSet.value.has(nodeView.id) && props.selectedNodeIds.length > 1;
  const dragIds = alreadyInMulti ? [...props.selectedNodeIds] : [nodeView.id];
  if (!alreadyInMulti) {
    emit("select-node", nodeView.id);
  }

  // Only drag unlocked nodes
  const viewMap = new Map(nodeViews.value.map((v) => [v.id, v] as const));
  const startPositions: Record<string, Point> = {};
  for (const id of dragIds) {
    const nv = viewMap.get(id);
    if (nv !== undefined && !nv.locked) {
      startPositions[id] = { x: nv.x, y: nv.y };
    }
  }
  if (Object.keys(startPositions).length === 0) return;

  const vp = viewportRef.value;
  if (vp !== null) {
    vp.setPointerCapture(e.pointerId);
  }
  nodeDragState = {
    pointerId: e.pointerId,
    startClient: { x: e.clientX, y: e.clientY },
    nodeStartPositions: startPositions,
    moved: false,
  };
}

/* ── Inline Parameter Editing (Liquid Glass Slider + Exact Numeric Input) ── */
function onInlineSliderLive(nodeId: string, paramId: string, val: number): void {
  liveParamValues[paramKey(nodeId, paramId)] = val;
}

function onInlineSliderCommit(nodeId: string, paramId: string, val: number): void {
  liveParamValues[paramKey(nodeId, paramId)] = val;
  emit("commit-parameter", nodeId, paramId, val);
}

function onInlineParamsCommit(nodeId: string, params: Readonly<Record<string, number>>): void {
  const entries = Object.entries(params);
  if (entries.length === 0) return;
  for (const [paramId, val] of entries) {
    liveParamValues[paramKey(nodeId, paramId)] = val;
  }
  emit("commit-parameters", nodeId, params);
}

function onInlineNumberCommit(nodeView: NodeView, param: NodeParameterControl, event: Event): void {
  if (nodeView.locked || props.busy) return;
  const input = event.target as HTMLInputElement;
  const parsed = Number(input.value);
  if (!Number.isFinite(parsed)) {
    input.value = String(param.value);
    return;
  }
  const clamped = Math.min(param.def.maximum, Math.max(param.def.minimum, parsed));
  const rounded = roundForDisplay(clamped, param.def.minimum, param.def.maximum, param.def.unit);
  input.value = String(rounded);
  liveParamValues[paramKey(nodeView.id, param.def.id)] = rounded;
  if (rounded !== (props.graph?.nodes.find((n) => n.id === nodeView.id)?.parameters[param.def.id] ?? param.def.default)) {
    emit("commit-parameter", nodeView.id, param.def.id, rounded);
  }
}

function panHintFor(param: NodeParameterControl): string {
  if (!param.bipolar) return "";
  if (Math.abs(param.value) < 0.02) return props.t("inspector.panCenter");
  const pct = Math.round(Math.abs(param.value) * 100);
  return param.value < 0 ? `${props.t("inspector.panLeft")} ${pct}%` : `${props.t("inspector.panRight")} ${pct}%`;
}

const nodePickerItems = computed<readonly LiquidMenuItem[]>(() =>
  nodes.value.map((node) => ({
    id: node.id,
    label: `${node.id} · ${props.moduleLabel(node.moduleId)}`,
    active: node.id === props.selectedNodeId,
  })),
);

const selectedNodePickerLabel = computed(() => {
  if (nodes.value.length === 0) return props.t("canvas.context.noNodes");
  const active = nodes.value.find((n) => n.id === props.selectedNodeId);
  if (active === undefined) return props.t("canvas.context.selectNode");
  return `${active.id} · ${props.moduleLabel(active.moduleId)}`;
});

/* ── Global Keyboard Shortcuts (Ctrl+Z, Ctrl+C, Ctrl+V, Delete, Ctrl+A, Space Pan) ── */
function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT") {
    const type = (target as HTMLInputElement).type;
    // Number/range controls carry no text-edit undo; canvas shortcuts keep working.
    return type !== "number" && type !== "range";
  }
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  return target.isContentEditable;
}

/**
 * Any focused form field, including the number inputs that let canvas undo/redo
 * through. Delete and Backspace inside such a field edit its text, so they must
 * never delete a wire or a node (M2.5-10d-02).
 */
function isFormFieldTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

function viewportCenterWorld(): Point {
  const vp = viewportRef.value;
  if (vp === null) return { x: 320, y: 260 };
  const viewW = vp.clientWidth || vp.getBoundingClientRect().width;
  const viewH = vp.clientHeight || vp.getBoundingClientRect().height;
  return screenToWorld({ x: viewW / 2, y: viewH / 2 }, { left: 0, top: 0 }, view.value);
}

function currentPasteTargetWorld(): Point {
  if (lastPointerWorld.value !== null) {
    return { x: lastPointerWorld.value.x, y: lastPointerWorld.value.y };
  }
  const vp = viewportRef.value;
  if (vp !== null) {
    const rect = vp.getBoundingClientRect();
    return screenToWorld(
      { x: rect.left + rect.width * 0.5, y: rect.top + rect.height * 0.42 },
      { left: rect.left, top: rect.top },
      view.value,
    );
  }
  return { x: 320, y: 200 };
}

function onWindowKeyDown(e: KeyboardEvent): void {
  if (isEditableTarget(e.target)) return;

  if (e.code === "Space" && !e.repeat && props.canvasMode === "draw") {
    e.preventDefault();
    spaceHeld.value = true;
    return;
  }

  if (props.canvasMode !== "draw") return;

  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "a" && nodes.value.length > 0) {
    e.preventDefault();
    emit("select-all");
    return;
  }

  if (e.key === "Escape") {
    // Cancel an in-flight wire drag first; a second Esc clears the selection as before
    if (portDragState !== null) {
      cancelPortDrag();
    } else {
      wireMenu.value = null;
      emit("clear-selection");
    }
    return;
  }

  // A selected wire is the active selection: Delete/Backspace removes the wire,
  // not the node selection (M2.5-10d-02). A focused parameter field keeps its
  // own Delete/Backspace.
  if ((e.key === "Delete" || e.key === "Backspace") && (props.selectedConnectionId ?? "") !== ""
      && !isFormFieldTarget(e.target)) {
    e.preventDefault();
    emit("delete-connection", props.selectedConnectionId ?? "");
    return;
  }

  // Support Backspace as an alias for Delete on canvas selection
  const normalizedKey = e.key === "Backspace" ? "Delete" : e.key;
  const action = shortcutAction(
    {
      key: normalizedKey,
      ctrlKey: e.ctrlKey,
      metaKey: e.metaKey,
      shiftKey: e.shiftKey,
    },
    {
      renameOpen: false,
      clearOpen: false,
      exportOpen: false,
      selectionSize: props.selectedNodeIds.length,
      hasClipboard: props.hasClipboard,
    },
  );

  if (action === "undo") {
    e.preventDefault();
    emit("undo");
  } else if (action === "redo") {
    e.preventDefault();
    emit("redo");
  } else if (action === "copy") {
    e.preventDefault();
    emit("copy-selection", resolvedPositions.value);
  } else if (action === "paste") {
    e.preventDefault();
    emit("paste-selection", currentPasteTargetWorld());
  } else if (action === "delete") {
    if (isFormFieldTarget(e.target)) return;
    e.preventDefault();
    emit("delete-nodes", props.selectedNodeIds);
  }
}

function onWindowKeyUp(e: KeyboardEvent): void {
  if (e.code === "Space") {
    spaceHeld.value = false;
  }
}

/* ── Multimodal Agent Prompt Attachments ── */
function classifyFile(file: File, forcedKind?: AgentAttachmentKind): AgentAttachmentKind | null {
  if (forcedKind !== undefined) return forcedKind;
  if (file.type.startsWith("image/")) return "image";
  if (file.type.startsWith("audio/") || /\.(wav|mp3|ogg|flac|m4a|aac|aif|aiff)$/i.test(file.name)) {
    return "audio";
  }
  return null;
}

function addFiles(files: FileList | File[], forcedKind?: AgentAttachmentKind): void {
  const list = Array.from(files);
  for (const file of list) {
    const kind = classifyFile(file, forcedKind);
    if (kind === null) continue;
    attachmentCounter += 1;
    const previewUrl =
      kind === "image" && typeof URL !== "undefined" && typeof URL.createObjectURL === "function"
        ? URL.createObjectURL(file)
        : undefined;
    pendingAttachments.value.push({
      id: `att-${attachmentCounter}`,
      kind,
      name: file.name || (kind === "image" ? `image-${attachmentCounter}.png` : `reference-${attachmentCounter}.wav`),
      mimeType: file.type || (kind === "image" ? "image/png" : "audio/wav"),
      sizeBytes: file.size,
      ...(previewUrl === undefined ? {} : { previewUrl }),
    });
  }
}

function openPicker(kind: AgentAttachmentKind): void {
  attachMenuOpen.value = false;
  if (kind === "image") {
    imageInputRef.value?.click();
  } else {
    audioInputRef.value?.click();
  }
}

function onFileInputChange(kind: AgentAttachmentKind, event: Event): void {
  const input = event.target as HTMLInputElement;
  if (input.files && input.files.length > 0) {
    addFiles(input.files, kind);
  }
  input.value = "";
}

function removePendingAttachment(id: string): void {
  const idx = pendingAttachments.value.findIndex((item) => item.id === id);
  if (idx < 0) return;
  const removed = pendingAttachments.value[idx];
  if (removed?.previewUrl && typeof URL !== "undefined") {
    URL.revokeObjectURL(removed.previewUrl);
  }
  pendingAttachments.value.splice(idx, 1);
}

function onCapsulePaste(event: ClipboardEvent): void {
  const files = event.clipboardData?.files;
  if (files && files.length > 0) {
    addFiles(files);
  }
}

function onDocumentPointerDown(event: PointerEvent): void {
  if (!attachMenuOpen.value) return;
  const target = event.target as Node | null;
  if (attachWrapRef.value !== null && target !== null && !attachWrapRef.value.contains(target)) {
    attachMenuOpen.value = false;
  }
}

function submitAgentPreview(origin?: ActionButtonClickPayload): void {
  attachMenuOpen.value = false;
  let resolvedOrigin = origin;
  if (resolvedOrigin === undefined && capsuleRef.value !== null) {
    const rect = capsuleRef.value.getBoundingClientRect();
    resolvedOrigin = { x: rect.right - 56, y: rect.top + rect.height / 2 };
  }
  const text = promptDraft.value.trim();
  const handedOver = pendingAttachments.value.slice();
  pendingAttachments.value = [];
  promptDraft.value = "";
  emit("trigger-agent-preview", {
    prompt: text,
    attachments: handedOver,
    thinking: thinkingEnabled.value,
    ...(resolvedOrigin === undefined ? {} : { origin: resolvedOrigin }),
  });
}

onMounted(() => {
  document.addEventListener("pointerdown", onDocumentPointerDown);
  window.addEventListener("keydown", onWindowKeyDown);
  window.addEventListener("keyup", onWindowKeyUp);
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onDocumentPointerDown);
  window.removeEventListener("keydown", onWindowKeyDown);
  window.removeEventListener("keyup", onWindowKeyUp);
  for (const item of pendingAttachments.value) {
    if (item.previewUrl && typeof URL !== "undefined") {
      URL.revokeObjectURL(item.previewUrl);
    }
  }
});
function findFreeSpot(width = 248, height = 300): Point {
  const center = viewportCenterWorld();
  const start = { x: Math.round(center.x - width / 2), y: Math.round(center.y - height / 2) };
  const placed = nodeViews.value.map((view) => ({ x: view.x, y: view.y, width: 248, height: view.height }));
  // The terminal OUTPUT card is not a graph node, so it was missing from the
  // collision list: a palette node could land underneath it and its ports became
  // unclickable (M2.5-10d-03, control port hidden by OUTPUT at 1920x1080).
  const terminal = outputNodePosition.value;
  placed.push({ x: terminal.x, y: terminal.y, width: NODE_WIDTH, height: OUTPUT_NODE_HEIGHT });
  const margin = 28;
  const collides = (candidate: { x: number; y: number }): boolean =>
    placed.some((box) =>
      candidate.x < box.x + box.width + margin &&
      candidate.x + width + margin > box.x &&
      candidate.y < box.y + box.height + margin &&
      candidate.y + height + margin > box.y,
    );
  if (!collides(start)) return start;
  const stepX = 296;
  const stepY = 332;
  const ringDirections: readonly (readonly [number, number])[] = [
    [1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1],
  ];
  for (let ring = 1; ring <= 8; ring += 1) {
    for (const direction of ringDirections) {
      const candidate = {
        x: start.x + direction[0] * ring * stepX,
        y: start.y + direction[1] * ring * stepY,
      };
      if (!collides(candidate)) return candidate;
    }
  }
  return start;
}

defineExpose({ viewportCenterWorld, findFreeSpot });

</script>

<template>
  <section class="canvas-stage">
    <!-- Top Context Bar with Centered Liquid Glass Draw / Script Tabs -->
    <div class="canvas-context-bar">
      <div class="breadcrumb-group">
        <span class="fig-tag">{{ canvasMode === "draw" ? "GRAPH" : "SDK" }}</span>
        <span class="breadcrumb-root">{{ t("canvas.context.breadcrumbRoot") }}</span>
        <span class="breadcrumb-sep">/</span>
        <span class="graph-summary">{{ graphSummary }}</span>
      </div>

      <div class="canvas-mode-switch">
        <LiquidGlassTabs
          :model-value="canvasMode"
          :options="canvasModeOptions"
          :dark="dark"
          :tab-width="74"
          :aria-label="t('canvas.mode.aria')"
          @update:model-value="(id) => emit('update:canvasMode', id as CanvasViewMode)"
        />
      </div>

      <div class="context-right">
        <div class="node-picker">
          <span class="node-picker-label">{{ t("canvas.context.selectNode") }}</span>
          <LiquidGlassMenu
            variant="select"
            trigger-style="pill"
            align="right"
            trigger-id="node-select"
            :min-width="196"
            :max-height="260"
            :label="selectedNodePickerLabel"
            :aria-label="t('canvas.context.selectNode')"
            :items="nodePickerItems"
            :disabled="nodes.length === 0"
            @select="(id) => emit('select-node', id)"
          />
        </div>
      </div>
    </div>

    <!-- Canvas Workspace Frame (Host for Draw View, Script View, Canvas-Scoped Sweep-to-Halo Aura, and Agent Bar) -->
    <div ref="bodyShellRef" class="canvas-body-shell">
      <div
        class="canvas-lean-wrap"
        :class="{ 'gather-lean': agentPhase === 'activating' }"
        :style="leanOriginStyle"
      >
        <!-- Infinite Interactive Draw Viewport -->
        <div
          v-show="canvasMode === 'draw'"
          ref="viewportRef"
          class="canvas-viewport"
          :class="{
            playing,
            panning: isPanning,
            'space-pan': spaceHeld && !isPanning,
            'agent-active': agentPhase === 'working' || agentPhase === 'activating',
            'drop-target': dragOverCanvas,
          }"
          :style="viewportBgStyle"
          @wheel="onViewportWheel"
          @pointerdown="onViewportPointerDown"
          @pointermove="onViewportPointerMove"
          @pointerup="finishViewportPointer"
          @pointercancel="finishViewportPointer"
          @auxclick.prevent
          @contextmenu.prevent
          @dragover.prevent="onViewportDragOver"
          @dragenter="onViewportDragEnter"
          @dragleave="onViewportDragLeave"
          @drop.prevent="onViewportDrop"
        >
          <!-- Infinite World Layer (Transformed by Pan & Zoom) -->
          <div class="canvas-world" :style="worldTransformStyle">
            <svg class="wire-layer" width="1" height="1" aria-hidden="true">
              <path
                v-for="wire in wires"
                :key="`rail-${wire.id}`"
                :d="wire.d"
                class="wire-rail"
                :class="[`kind-${wire.kind}`, { selected: wire.connection && wire.id === selectedWireId }]"
              />
              <path
                v-for="wire in wires"
                :key="wire.id"
                :data-connection-id="wire.id"
                :d="wire.d"
                class="wire-path"
                :class="[`kind-${wire.kind}`, { selected: wire.connection && wire.id === selectedWireId }]"
              />
              <path
                v-if="wirePreviewPath !== null"
                :d="wirePreviewPath.d"
                class="wire-preview"
                :class="`kind-${wirePreviewPath.kind}`"
              />
            </svg>

            <!-- Wire hit targets live outside the aria-hidden drawing layer so a
                 keyboard user can focus and delete a connection. -->
            <svg class="wire-hit-layer" width="1" height="1">
              <path
                v-for="wire in selectableWires"
                :key="`hit-${wire.id}`"
                :d="wire.d"
                class="wire-hit"
                :class="[`kind-${wire.kind}`, { selected: wire.id === selectedWireId }]"
                :style="{ strokeWidth: wireHitWidth }"
                :data-connection-id="wire.id"
                tabindex="0"
                role="button"
                :aria-label="t('canvas.wire.aria', { id: wire.id, kind: wire.kind })"
                :aria-pressed="wire.id === selectedWireId"
                @pointerdown="onWirePointerDown(wire, $event)"
                @contextmenu="onWireContextMenu(wire, $event)"
                @keydown.enter.prevent="emit('select-connection', wire.id)"
                @keydown.space.prevent="emit('select-connection', wire.id)"
                @keydown.delete.prevent="emit('delete-connection', wire.id)"
                @keydown.backspace.prevent="emit('delete-connection', wire.id)"
              />
            </svg>

            <article
              v-for="nodeView in nodeViews"
              :key="nodeView.id"
              class="node-card"
              :class="[
                `accent-${nodeView.accentKind}`,
                { selected: nodeView.selected, locked: nodeView.locked, output: nodeView.isOutput },
              ]"
              :data-node-id="nodeView.id"
              :data-locked="nodeView.locked ? 'true' : 'false'"
              :style="{
                left: `${nodeView.x}px`,
                top: `${nodeView.y}px`,
                width: `${NODE_WIDTH}px`,
                minHeight: `${nodeView.height}px`,
              }"
              @pointerdown="onNodePointerDown(nodeView, $event)"
            >
              <div class="node-accent-bar"></div>

              <!-- Node Header with Inline Lock & Delete Controls -->
              <div class="node-header">
                <div class="node-title-wrap">
                  <span class="node-label">{{ nodeView.label }}</span>
                </div>

                <div class="node-header-actions" @pointerdown.stop>
                  <button
                    type="button"
                    class="node-mini-btn"
                    :class="{ active: nodeView.locked }"
                    :disabled="busy"
                    :aria-pressed="nodeView.locked"
                    :title="nodeView.locked ? t('canvas.node.locked') : t('canvas.node.lock')"
                    @click="emit('toggle-node-lock', nodeView.id)"
                  >
                    {{ nodeView.locked ? t("canvas.node.locked") : t("canvas.node.lock") }}
                  </button>
                  <button
                    type="button"
                    class="node-mini-btn danger"
                    :disabled="busy || nodeView.locked"
                    :title="t('canvas.node.delete')"
                    @click="emit('delete-nodes', [nodeView.id])"
                  >
                    {{ t("canvas.node.delete") }}
                  </button>
                </div>
              </div>

              <div class="node-subrow">
                <code class="node-module-id">{{ nodeView.id }} · {{ nodeView.moduleId }}</code>
                <span class="node-ver">{{ nodeView.moduleVersion }}</span>
              </div>

              <!-- Typed Ports Section (Labels aligned with Edge Port Dots) -->
              <div class="node-ports-area" :style="{ height: `${nodeView.portRows * PORT_GAP}px` }">
                <span
                  v-for="(port, index) in nodeView.inputs"
                  :key="`in-label-${port.id}`"
                  class="port-label in"
                  :class="`kind-${port.kind}`"
                  :style="{ top: `${index * PORT_GAP}px` }"
                >
                  {{ port.id }}
                </span>

                <span
                  v-for="(port, index) in nodeView.outputs"
                  :key="`out-label-${port.id}`"
                  class="port-label out"
                  :class="`kind-${port.kind}`"
                  :style="{ top: `${index * PORT_GAP}px` }"
                >
                  {{ port.id }}
                </span>
              </div>

              <!-- Edge Port Dots (Exact Coordinates for Bézier Wire Endpoints) -->
              <span
                v-for="(port, index) in nodeView.inputs"
                :key="`in-${port.id}`"
                class="node-port in"
                :class="`kind-${port.kind}`"
                :style="{ top: `${portTop(index)}px` }"
                :title="t('canvas.portIn', { portId: port.id, kind: port.kind })"
                :data-port-node-id="nodeView.id"
                :data-port-port-id="port.id"
                data-port-direction="in"
                :data-port-kind="port.kind"
                @pointerdown="onPortPointerDown(nodeView, port, 'in', index, $event)"
              ></span>

              <span
                v-for="(port, index) in nodeView.outputs"
                :key="`out-${port.id}`"
                class="node-port out"
                :class="`kind-${port.kind}`"
                :style="{ top: `${portTop(index)}px` }"
                :title="t('canvas.portOut', { portId: port.id, kind: port.kind })"
                :data-port-node-id="nodeView.id"
                :data-port-port-id="port.id"
                data-port-direction="out"
                :data-port-kind="port.kind"
                @pointerdown="onPortPointerDown(nodeView, port, 'out', index, $event)"
              ></span>

              <!-- Interactive DAW-style Node Visualizer Widget -->
              <NodeVisualizer
                :node-id="nodeView.id"
                :module-id="nodeView.moduleId"
                :parameters="nodeView.parameters"
                :disabled="busy || nodeView.locked"
                :t="t"
                @live="(paramId, val) => onInlineSliderLive(nodeView.id, paramId, val)"
                @commit="(paramId, val) => onInlineSliderCommit(nodeView.id, paramId, val)"
                @commit-batch="(params) => onInlineParamsCommit(nodeView.id, params)"
              />

              <!-- Inline Parameter Controls (Liquid Glass Slider + Exact Numeric Input) -->
              <div v-if="nodeView.parameters.length > 0" class="node-inline-params" @pointerdown.stop>
                <div
                  v-for="param in nodeView.parameters"
                  :key="param.def.id"
                  class="inline-param-row"
                >
                  <div class="inline-param-head">
                    <span class="inline-param-name">{{ param.def.id }}</span>
                    <span v-if="param.logarithmic" class="inline-scale-pill">{{ t("inspector.logScale") }}</span>
                    <span v-else-if="param.bipolar" class="inline-scale-pill bipolar">{{ panHintFor(param) }}</span>
                    <span v-if="param.def.unit && param.def.unit !== 'unitless'" class="inline-param-unit">
                      {{ param.def.unit }}
                    </span>
                  </div>

                  <div class="inline-param-control">
                    <LiquidGlassSlider
                      compact
                      :model-value="param.value"
                      :min="param.def.minimum"
                      :max="param.def.maximum"
                      :default-value="param.def.default"
                      :unit="param.def.unit"
                      :disabled="busy || nodeView.locked"
                      :dark="dark"
                      :accent-color="param.accentColor"
                      :aria-label="`${nodeView.id} ${param.def.id}`"
                      @update:model-value="(val) => onInlineSliderLive(nodeView.id, param.def.id, val)"
                      @commit="(val) => onInlineSliderCommit(nodeView.id, param.def.id, val)"
                    />
                    <input
                      type="number"
                      class="node-num-input"
                      :value="param.value"
                      :min="param.def.minimum"
                      :max="param.def.maximum"
                      :step="param.step"
                      :disabled="busy || nodeView.locked"
                      :aria-label="`${nodeView.id} ${param.def.id} value`"
                      @keydown.enter.prevent="onInlineNumberCommit(nodeView, param, $event)"
                      @blur="onInlineNumberCommit(nodeView, param, $event)"
                    />
                  </div>
                </div>
              </div>
            </article>

            <!-- Terminal output node (UI only): the project's audio destination -->
            <article
              class="node-card output-node"
              :data-node-id="OUTPUT_NODE_ID"
              :style="{
                left: `${outputNodePosition.x}px`,
                top: `${outputNodePosition.y}px`,
                width: `${NODE_WIDTH}px`,
                minHeight: `${OUTPUT_NODE_HEIGHT}px`,
              }"
              @pointerdown="onOutputPointerDown"
            >
              <div class="node-accent-bar"></div>
              <div class="node-header">
                <div class="node-title-wrap">
                  <span class="node-label">{{ t("canvas.outputNode") }}</span>
                  <span class="output-pill">{{ OUTPUT_NODE_LABEL }}</span>
                </div>
              </div>
              <div class="node-subrow">
                <code class="node-module-id">master out</code>
              </div>
              <div class="node-ports-area" :style="{ height: `${PORT_GAP}px` }">
                <span class="port-label in kind-audio" :style="{ top: '0px' }">audioIn</span>
              </div>
              <span
                class="node-port in kind-audio"
                :style="{ top: `${portTop(0)}px` }"
                data-port-node-id="$output"
                data-port-port-id="audioIn"
                data-port-direction="in"
                data-port-kind="audio"
                :title="t('canvas.outputNodeHint')"
                @pointerdown="onOutputPortPointerDown"
              ></span>
            </article>

            <!-- Marquee Box-Selection Overlay in World Space -->
            <div
              v-if="marqueeRect"
              class="marquee-box"
              :style="{
                left: `${marqueeRect.x}px`,
                top: `${marqueeRect.y}px`,
                width: `${marqueeRect.width}px`,
                height: `${marqueeRect.height}px`,
              }"
              aria-hidden="true"
            ></div>
          </div>

          <p v-if="nodes.length === 0" class="canvas-empty-hint">{{ t("canvas.emptyHint") }}</p>

          <!-- Floating Top-Right Canvas HUD (Multi-Selection Actions + Zoom Controls) -->
          <div class="canvas-hud-top-right" @pointerdown.stop @wheel.stop>
            <div v-if="selectedNodeIds.length > 1" class="selection-hud-pill">
              <span class="sel-count">{{ t("canvas.selectionCount", { count: selectedNodeIds.length }) }}</span>
              <button
                type="button"
                class="hud-btn"
                :disabled="busy"
                @click="emit('set-nodes-locked', selectedNodeIds, !allSelectedLocked)"
              >
                {{ allSelectedLocked ? t("canvas.batchUnlock") : t("canvas.batchLock") }}
              </button>
              <button
                type="button"
                class="hud-btn danger"
                :disabled="busy || allSelectedLocked"
                @click="emit('delete-nodes', selectedNodeIds)"
              >
                {{ t("canvas.batchDelete") }}
              </button>
            </div>

            <div class="zoom-hud-pill">
              <button type="button" class="hud-btn icon" aria-label="Zoom out" @click="stepZoom(1 / 1.18)">−</button>
              <button type="button" class="hud-btn zoom-readout" :title="t('canvas.zoomReset')" @click="resetZoom">
                {{ zoomPercent }}
              </button>
              <button type="button" class="hud-btn icon" aria-label="Zoom in" @click="stepZoom(1.18)">+</button>
              <span class="hud-sep" aria-hidden="true"></span>
              <button type="button" class="hud-btn" @click="fitToGraph">{{ t("canvas.zoomFit") }}</button>
            </div>
          </div>
        </div>

        <!-- Wire context menu (M2.5-10d-02): right-click a connection to remove it. -->
        <div
          v-if="wireMenu !== null"
          class="wire-menu"
          role="menu"
          aria-label="wire actions"
          :style="{ left: `${wireMenu.x}px`, top: `${wireMenu.y}px` }"
          @pointerdown.stop
        >
          <button type="button" class="wire-menu-item danger" role="menuitem" @click="deleteWireFromMenu">
            {{ t("canvas.wire.delete") }}
          </button>
        </div>

        <!-- Clean Editable Highlighted Python SDK Script Stage -->
        <ScriptStage
          v-show="canvasMode === 'script'"
          :graph="graph"
          :modules="modules"
          :agent-code="agentGeneratedScript"
          :source-mode="scriptViewSource"
          :t="t"
        />
      </div>

      <!-- Canvas-Scoped Sweep-to-Halo WebGL2 Overlay -->
      <AgentScreenAura
        scope="container"
        :phase="agentPhase"
        :origin="auraOrigin"
        :dark="dark"
      />

      <!-- Floating Liquid Glass Agent Input Capsule (hidden automatically in Manual mode) -->
      <Transition name="chat-rise">
        <div v-show="showAgentBar && canvasMode === 'draw'" :inert="!showAgentBar || canvasMode !== 'draw'" class="agent-capsule-wrap" @wheel.stop>
          <div class="agent-dock-stack">
            <div
              ref="capsuleRef"
              class="agent-composer"
              :class="{ 'has-attachments': pendingAttachments.length > 0 }"
              @paste="onCapsulePaste"
            >
            <!-- Pending Multimodal Reference Attachments Tray -->
            <div v-if="pendingAttachments.length > 0" class="pending-attachments-tray">
              <span
                v-for="item in pendingAttachments"
                :key="item.id"
                class="pending-att-chip"
                :class="`att-${item.kind}`"
              >
                <img
                  v-if="item.kind === 'image' && item.previewUrl"
                  :src="item.previewUrl"
                  :alt="item.name"
                  class="pending-thumb"
                />
                <span v-else class="pending-icon" aria-hidden="true">
                  <svg v-if="item.kind === 'image'" viewBox="0 0 16 16" fill="none">
                    <rect x="2" y="3" width="12" height="10" rx="2" stroke="currentColor" stroke-width="1.3" />
                    <circle cx="6" cy="6.6" r="1.1" fill="currentColor" />
                    <path d="M3.5 11.5 6.8 8.3 9.4 10.6 11.2 9 13 11.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" />
                  </svg>
                  <svg v-else viewBox="0 0 16 16" fill="none">
                    <path d="M3 9.5v-3M5.5 12V4M8 10.5v-5M10.5 13V3M13 9.5v-3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
                  </svg>
                </span>
                <span class="pending-meta">
                  <span class="pending-name">{{ item.name }}</span>
                  <small class="pending-size">{{ formatAttachmentSize(item.sizeBytes) }}</small>
                </span>
                <button
                  type="button"
                  class="pending-remove"
                  :aria-label="t('agent.attachRemove', { name: item.name })"
                  @click="removePendingAttachment(item.id)"
                >
                  ×
                </button>
              </span>
            </div>

            <div class="agent-capsule">
              <!-- Multimodal + Attachment Button & Popover -->
              <div ref="attachWrapRef" class="attach-wrap">
                <button
                  id="agent-attach-btn"
                  type="button"
                  class="attach-plus-btn"
                  :class="{ open: attachMenuOpen }"
                  :aria-label="t('agent.attachAria')"
                  :aria-expanded="attachMenuOpen"
                  @click="attachMenuOpen = !attachMenuOpen"
                >
                  <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <path
                      d="M8 3.2v9.6M3.2 8h9.6"
                      stroke="currentColor"
                      stroke-width="1.75"
                      stroke-linecap="round"
                    />
                  </svg>
                </button>

                <Transition name="popover-pop">
                  <div v-if="attachMenuOpen" class="attach-popover" role="menu">
                    <button
                      id="attach-image-option"
                      type="button"
                      class="attach-option"
                      role="menuitem"
                      @click="openPicker('image')"
                    >
                      <span class="attach-opt-icon opt-image" aria-hidden="true">
                        <svg viewBox="0 0 18 18" fill="none">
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
                      </span>
                      <span class="attach-opt-copy">
                        <strong>{{ t("agent.attachImage") }}</strong>
                        <small>{{ t("agent.attachImageDesc") }}</small>
                      </span>
                    </button>

                    <button
                      id="attach-audio-option"
                      type="button"
                      class="attach-option"
                      role="menuitem"
                      @click="openPicker('audio')"
                    >
                      <span class="attach-opt-icon opt-audio" aria-hidden="true">
                        <svg viewBox="0 0 18 18" fill="none">
                          <path
                            d="M3 10.5v-3M6 13.5v-9M9 11.8V6.2M12 14.5v-11M15 10.5v-3"
                            stroke="currentColor"
                            stroke-width="1.5"
                            stroke-linecap="round"
                          />
                        </svg>
                      </span>
                      <span class="attach-opt-copy">
                        <strong>{{ t("agent.attachAudio") }}</strong>
                        <small>{{ t("agent.attachAudioDesc") }}</small>
                      </span>
                    </button>
                  </div>
                </Transition>

                <input
                  ref="imageInputRef"
                  type="file"
                  accept="image/*"
                  multiple
                  class="sr-file-input"
                  @change="onFileInputChange('image', $event)"
                />
                <input
                  ref="audioInputRef"
                  type="file"
                  accept="audio/*,.wav,.mp3,.ogg,.flac,.m4a"
                  multiple
                  class="sr-file-input"
                  @change="onFileInputChange('audio', $event)"
                />
              </div>

              <input
                v-model="promptDraft"
                type="text"
                class="capsule-input"
                :placeholder="t('agent.capsulePlaceholder')"
                @keydown.enter.prevent="submitAgentPreview()"
              />
              <button
                type="button"
                class="thinking-toggle"
                :class="{ on: thinkingEnabled }"
                :aria-pressed="thinkingEnabled ? 'true' : 'false'"
                :aria-label="t('agent.thinkingButton')"
                :title="t('agent.thinkingButtonHint')"
                @click="setThinking(!thinkingEnabled)"
              >
                <span class="thinking-led" aria-hidden="true"></span>
                <svg class="thinking-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                  <path
                    d="M8 1.9 9.5 6.5 14.1 8 9.5 9.5 8 14.1 6.5 9.5 1.9 8 6.5 6.5 8 1.9Z"
                    stroke="currentColor"
                    stroke-width="1.3"
                    stroke-linejoin="round"
                  />
                </svg>
                <span class="thinking-label">{{ t("agent.thinkingButton") }}</span>
              </button>
              <LiquidActionButton
                compact
                :label="t('agent.send')"
                :pending-label="t('agent.working')"
                :success-label="t('agent.ready')"
                :status="agentButtonStatus"
                @click="(origin) => submitAgentPreview(origin)"
              />
            </div>
          </div>
          </div>
        </div>
      </Transition>
    </div>
  </section>
</template>

<style scoped>
.canvas-stage {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  background: var(--anae-bg-canvas);
}

.canvas-context-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  padding: 6px 14px;
  border-bottom: 1px solid var(--anae-border-subtle);
  background: var(--anae-glass-bar-surface);
  flex: 0 0 auto;
  overflow: visible;
  z-index: 4;
}

.breadcrumb-group {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  font-size: 12px;
}

.fig-tag {
  padding: 1px 6px;
  border-radius: var(--anae-radius-xs);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-muted);
  font-family: var(--anae-font-mono);
  font-size: 9.5px;
  letter-spacing: 0.08em;
  flex-shrink: 0;
}

.breadcrumb-root {
  color: var(--anae-text-primary);
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}

.breadcrumb-sep {
  color: var(--anae-text-muted);
  flex-shrink: 0;
}

.graph-summary {
  color: var(--anae-text-secondary);
  font-family: var(--anae-font-mono);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.canvas-mode-switch {
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: visible;
}

.context-right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  min-width: 0;
}

.node-picker {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 11px;
  color: var(--anae-text-muted);
  white-space: nowrap;
  max-width: 100%;
  min-width: 0;
}

.node-picker :deep(.lg-menu-root) {
  min-width: 0;
  max-width: 100%;
}

.node-picker :deep(.lg-menu-trigger) {
  max-width: 100%;
  font-family: var(--anae-font-mono);
  font-size: 11px;
  padding: 4px 10px;
}

.node-picker :deep(.lg-menu-label) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Host shell for Draw / Script / Canvas-Scoped Sweep-to-Halo Aura / Floating Agent Dock */
.canvas-body-shell {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
  background: var(--anae-bg-canvas);
}

.canvas-lean-wrap {
  width: 100%;
  height: 100%;
  min-height: 0;
  transform: scale(1);
  transition: transform 0.56s cubic-bezier(0.16, 1, 0.3, 1);
  will-change: transform;
}

.canvas-lean-wrap.gather-lean {
  transform: scale(0.982);
  transition: transform 0.24s cubic-bezier(0.32, 0, 0.2, 1);
}

@media (prefers-reduced-motion: reduce) {
  .canvas-lean-wrap,
  .canvas-lean-wrap.gather-lean {
    transform: none;
    transition: none;
  }
}

.canvas-viewport {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  user-select: none;
  touch-action: none;
  background-color: var(--anae-bg-canvas);
  background-image:
    radial-gradient(circle at 18% 22%, var(--anae-ambient-1), transparent 44%),
    radial-gradient(circle at 82% 76%, var(--anae-ambient-2), transparent 46%),
    radial-gradient(circle at 52% 48%, var(--anae-ambient-3), transparent 52%),
    radial-gradient(var(--anae-canvas-dot) 1px, transparent 1px);
  cursor: default;
}

.canvas-viewport.space-pan {
  cursor: grab;
}

.canvas-viewport.panning {
  cursor: grabbing;
}

.canvas-viewport.drop-target {
  box-shadow: inset 0 0 0 2px color-mix(in srgb, var(--anae-accent-primary) 55%, transparent);
}

.canvas-world {
  position: absolute;
  left: 0;
  top: 0;
  width: 0;
  height: 0;
  transform-origin: 0 0;
  will-change: transform;
}

.wire-layer {
  position: absolute;
  left: 0;
  top: 0;
  overflow: visible;
  pointer-events: none;
}

.wire-rail {
  fill: none;
  stroke: var(--anae-signal-audio);
  stroke-width: 6;
  stroke-opacity: 0.12;
}

.wire-rail.kind-control {
  stroke: var(--anae-signal-control);
}

.wire-rail.kind-event {
  stroke: var(--anae-signal-event);
}

.wire-path {
  fill: none;
  stroke: var(--anae-signal-audio);
  stroke-width: 2;
  stroke-opacity: 0.84;
  transition: stroke-opacity 0.2s ease, stroke-width 0.2s ease;
}

.wire-path.kind-control {
  stroke: var(--anae-signal-control);
}

.wire-path.kind-event {
  stroke: var(--anae-signal-event);
}

/* Selected wire: clear but not loud (M2.5-10d-02). */
.wire-path.selected {
  stroke-width: 3;
  stroke-opacity: 1;
}

.wire-rail.selected {
  stroke-opacity: 0.32;
}

/* Invisible hit targets above the drawing layer; width is set per zoom so the
   pointer target stays ~14 screen pixels at any scale. */
.wire-hit-layer {
  position: absolute;
  left: 0;
  top: 0;
  overflow: visible;
  pointer-events: none;
}

.wire-hit {
  fill: none;
  stroke: transparent;
  pointer-events: stroke;
  cursor: pointer;
  outline: none;
}

.wire-hit.selected {
  stroke: color-mix(in srgb, var(--anae-accent-primary) 22%, transparent);
}

.wire-hit:focus-visible {
  stroke: color-mix(in srgb, var(--anae-accent-primary) 34%, transparent);
}

.wire-menu {
  position: absolute;
  z-index: 40;
  min-width: 132px;
  padding: 4px;
  border: 1px solid var(--anae-border-default);
  border-radius: var(--anae-radius-sm);
  background: var(--anae-bg-panel);
  box-shadow: var(--anae-shadow-card);
}

.wire-menu-item {
  display: block;
  width: 100%;
  padding: 6px 10px;
  border: 0;
  border-radius: var(--anae-radius-xs);
  background: transparent;
  color: var(--anae-text-primary);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.wire-menu-item:hover {
  background: var(--anae-bg-control);
}

.wire-menu-item.danger {
  color: var(--anae-signal-event);
}

/* Dashed preview wire while dragging from a port dot */
.wire-preview {
  fill: none;
  stroke: var(--anae-signal-audio);
  stroke-width: 2;
  stroke-dasharray: 7 5;
  stroke-linecap: round;
  stroke-opacity: 0.9;
  pointer-events: none;
}

.wire-preview.kind-control {
  stroke: var(--anae-signal-control);
}

.wire-preview.kind-event {
  stroke: var(--anae-signal-event);
}

.canvas-viewport.playing .wire-path {
  stroke-opacity: 1;
  stroke-width: 2.5;
}

/* Rich Inline Shader-Graph Node Card */
.node-card {
  position: absolute;
  border: 1px solid var(--anae-border-default);
  border-radius: var(--anae-radius-md);
  background: var(--anae-glass-control-surface);
  box-shadow: var(--anae-glass-rim-top), var(--anae-glass-inner-depth), var(--anae-shadow-card);
  cursor: grab;
  overflow: visible;
  transition: border-color 0.16s ease, box-shadow 0.2s ease;
}

.node-card:active {
  cursor: grabbing;
}

.node-card:hover {
  border-color: var(--anae-border-strong);
}

.node-card.selected {
  border-color: var(--anae-selected-ring);
  box-shadow:
    var(--anae-glass-rim-top),
    0 0 0 1.5px var(--anae-selected-ring),
    0 0 28px var(--anae-selected-glow),
    var(--anae-shadow-card);
  z-index: 6;
}

.node-card.locked {
  border-color: color-mix(in srgb, var(--anae-accent-warn) 55%, var(--anae-border-default));
  cursor: default;
}

.node-card.locked.selected {
  border-color: var(--anae-accent-warn);
  box-shadow:
    var(--anae-glass-rim-top),
    0 0 0 1.5px color-mix(in srgb, var(--anae-accent-warn) 85%, transparent),
    0 0 24px rgba(255, 159, 10, 0.2),
    var(--anae-shadow-card);
}

.canvas-viewport.agent-active .node-card {
  box-shadow:
    var(--anae-glass-rim-top),
    0 0 22px rgba(168, 85, 247, 0.18),
    var(--anae-shadow-card);
}

.node-accent-bar {
  height: 2.5px;
  margin: 0 12px;
  border-radius: 0 0 4px 4px;
  background: linear-gradient(90deg, var(--anae-signal-audio), var(--anae-signal-audio-end));
  opacity: 0.92;
}

.node-card.accent-control .node-accent-bar {
  background: linear-gradient(90deg, var(--anae-signal-control), var(--anae-signal-control-end));
}

.node-card.accent-event .node-accent-bar {
  background: linear-gradient(90deg, var(--anae-signal-event), var(--anae-signal-event-end));
}

.node-card.locked .node-accent-bar {
  background: linear-gradient(90deg, var(--anae-accent-warn), #f97316);
}

.node-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  height: 34px;
  padding: 0 9px 0 11px;
  background: var(--anae-bg-card-header);
  border-bottom: 1px solid var(--anae-border-subtle);
}

.node-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.node-label {
  font-size: 12.5px;
  font-weight: 600;
  letter-spacing: -0.015em;
  color: var(--anae-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.node-header-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.node-mini-btn {
  padding: 2px 7px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 10px;
  font-weight: 500;
  line-height: 1.4;
  transition: color 0.14s ease, border-color 0.14s ease, background-color 0.14s ease;
}

.node-mini-btn:hover:not(:disabled) {
  color: var(--anae-text-primary);
  border-color: var(--anae-border-strong);
  background: var(--anae-bg-control-hover);
}

.node-mini-btn.active {
  border-color: color-mix(in srgb, var(--anae-accent-warn) 55%, transparent);
  background: color-mix(in srgb, var(--anae-accent-warn) 18%, transparent);
  color: var(--anae-accent-warn);
  font-weight: 600;
}

.node-mini-btn.danger:hover:not(:disabled) {
  border-color: rgba(255, 69, 58, 0.5);
  background: var(--anae-accent-danger-bg);
  color: var(--anae-accent-danger);
}

.node-subrow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  height: 22px;
  padding: 0 12px;
}

.node-module-id {
  font-size: 10px;
  color: var(--anae-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.node-ver {
  font-size: 9.5px;
  font-family: var(--anae-font-mono);
  color: var(--anae-text-muted);
  flex-shrink: 0;
}

.output-pill {
  padding: 1px 5px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid color-mix(in srgb, var(--anae-accent-play) 55%, transparent);
  background: color-mix(in srgb, var(--anae-accent-play) 14%, transparent);
  color: var(--anae-accent-play);
  font-family: var(--anae-font-mono);
  font-size: 8.5px;
  font-weight: 700;
  letter-spacing: 0.06em;
  flex-shrink: 0;
}

/* Labeled Ports Area aligned exactly with PORT_TOP / PORT_GAP */
.node-ports-area {
  position: relative;
  margin-top: 3px;
}

.port-label {
  position: absolute;
  display: inline-flex;
  align-items: center;
  height: 14px;
  font-family: var(--anae-font-mono);
  font-size: 10px;
  color: var(--anae-text-secondary);
  pointer-events: none;
}

.port-label.in {
  left: 12px;
}

.port-label.out {
  right: 12px;
}

.port-label.kind-control {
  color: color-mix(in srgb, var(--anae-signal-control) 82%, var(--anae-text-primary));
}

.port-label.kind-event {
  color: color-mix(in srgb, var(--anae-signal-event) 85%, var(--anae-text-primary));
}

.node-port {
  position: absolute;
  left: -6px;
  width: 12px;
  height: 12px;
  border: 2px solid var(--anae-bg-card-solid);
  border-radius: 50%;
  background: var(--anae-signal-audio);
  box-shadow: 0 0 10px color-mix(in srgb, var(--anae-signal-audio) 75%, transparent);
  pointer-events: auto;
  cursor: crosshair;
  /* A port always paints above the card's own text, so a title can never
     swallow the click (M2.5-10d-06). */
  z-index: 3;
}

/* Generous invisible hit area so tiny port dots are easy to grab. The inset is
   capped at half the row gap (PORT_GAP 22, dot 12) so neighbouring ports never
   steal each other's clicks; that keeps the target 16-22 screen px across the
   normal zoom range (M2.5-10d-06). */
.node-port::before {
  content: "";
  position: absolute;
  inset: -5px;
  border-radius: 50%;
}

.node-port.out {
  left: auto;
  right: -6px;
}

.node-port.kind-control {
  background: var(--anae-signal-control);
  box-shadow: 0 0 10px color-mix(in srgb, var(--anae-signal-control) 75%, transparent);
}

.node-port.kind-event {
  background: var(--anae-signal-event);
  box-shadow: 0 0 10px color-mix(in srgb, var(--anae-signal-event) 75%, transparent);
}

/* Inline Node Parameter Sliders + Numeric Inputs */
.node-inline-params {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-top: 3px;
  padding: 7px 9px 9px;
  border-top: 1px solid var(--anae-border-subtle);
  overflow: visible;
}

.inline-param-row {
  display: flex;
  flex-direction: column;
  gap: 1px;
  overflow: visible;
}

.inline-param-head {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 10.5px;
  padding: 0 2px;
}

.inline-param-name {
  font-weight: 600;
  color: var(--anae-text-secondary);
}

.inline-scale-pill {
  padding: 0 5px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-muted);
  font-size: 9px;
}

.inline-scale-pill.bipolar {
  color: var(--anae-signal-control);
  border-color: color-mix(in srgb, var(--anae-signal-control) 35%, transparent);
}

.inline-param-unit {
  margin-left: auto;
  font-family: var(--anae-font-mono);
  font-size: 9.5px;
  color: var(--anae-text-muted);
}

.inline-param-control {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 58px;
  align-items: center;
  gap: 5px;
  overflow: visible;
}

.node-num-input {
  width: 100%;
  padding: 3px 6px;
  border-radius: var(--anae-radius-xs);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-input);
  color: var(--anae-text-primary);
  font-family: var(--anae-font-mono);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  text-align: right;
  outline: none;
  transition: border-color 0.15s ease;
}

.node-num-input:focus {
  border-color: var(--anae-border-focus);
}

.node-num-input:disabled {
  opacity: 0.48;
  cursor: not-allowed;
}

/* Marquee Box-Selection Overlay */
.marquee-box {
  position: absolute;
  border: 1px solid var(--anae-accent-primary);
  border-radius: 6px;
  background: color-mix(in srgb, var(--anae-accent-primary) 15%, transparent);
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.12);
  pointer-events: none;
  z-index: 15;
}

/* Floating Canvas HUD (Top-Right Zoom + Multi-Selection Batch Bar) */
.canvas-hud-top-right {
  position: absolute;
  top: 12px;
  right: 14px;
  left: 14px;
  z-index: 20;
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  pointer-events: none;
}

.selection-hud-pill,
.zoom-hud-pill {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  gap: 4px;
  padding: 3px 6px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-bg-topbar);
  box-shadow: var(--anae-glass-rim-subtle), 0 6px 18px rgba(0, 0, 0, 0.28);
  backdrop-filter: blur(18px) saturate(160%);
  pointer-events: auto;
}

.sel-count {
  padding: 0 6px;
  font-size: 11px;
  font-weight: 600;
  color: var(--anae-accent-primary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  flex-shrink: 0;
}

.hud-btn {
  padding: 3px 8px;
  border: 0;
  border-radius: var(--anae-radius-pill);
  background: transparent;
  color: var(--anae-text-secondary);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
  transition: color 0.14s ease, background-color 0.14s ease;
}

.hud-btn:hover:not(:disabled) {
  color: var(--anae-text-primary);
  background: var(--anae-bg-control-hover);
}

.hud-btn.icon {
  padding: 2px 7px;
  font-size: 13px;
  font-weight: 600;
}

.hud-btn.zoom-readout {
  min-width: 44px;
  font-family: var(--anae-font-mono);
  font-variant-numeric: tabular-nums;
  color: var(--anae-text-primary);
}

.hud-btn.danger:hover:not(:disabled) {
  color: var(--anae-accent-danger);
  background: var(--anae-accent-danger-bg);
}

.hud-sep {
  width: 1px;
  height: 12px;
  background: var(--anae-border-subtle);
}

.canvas-empty-hint {
  position: absolute;
  left: 44px;
  top: 44px;
  font-size: 13px;
  color: var(--anae-text-muted);
  pointer-events: none;
}

/* Floating Liquid Glass Agent Command Capsule + Progress Stack (stays pinned inside Canvas) */
.agent-capsule-wrap {
  position: absolute;
  transform-origin: center bottom;
  bottom: 14px;
  left: 0;
  right: 0;
  z-index: 35;
  display: flex;
  justify-content: center;
  padding: 0 10px;
  pointer-events: none;
}

.agent-dock-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: min(636px, 100%);
  pointer-events: none;
}

.agent-dock-stack > * {
  pointer-events: auto;
}

.chat-rise-enter-active,
.chat-rise-leave-active {
  transition: opacity 0.28s cubic-bezier(0.2, 0.8, 0.2, 1), transform 0.28s cubic-bezier(0.2, 0.8, 0.2, 1);
}

.chat-rise-enter-from,
.chat-rise-leave-to {
  opacity: 0;
  transform: translateY(28px) scale(0.78, 0.36);
}
@media (prefers-reduced-motion: reduce) {
  .chat-rise-enter-active, .chat-rise-leave-active { transition: none; }
}

.agent-composer {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  padding: 6px 8px;
  border-radius: 26px;
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-bg-topbar);
  box-shadow: var(--anae-glass-rim-top), var(--anae-glass-inner-depth), var(--anae-shadow-elevated);
  backdrop-filter: blur(26px) saturate(180%);
  transition: border-color 0.2s ease, box-shadow 0.25s ease, border-radius 0.2s ease;
}

.agent-composer.has-attachments {
  border-radius: 20px;
  padding: 8px 8px 6px;
}

.agent-composer:focus-within {
  border-color: color-mix(in srgb, var(--anae-accent-primary) 55%, var(--anae-glass-pill-border));
  box-shadow:
    var(--anae-glass-rim-top),
    0 0 0 1px color-mix(in srgb, var(--anae-accent-primary) 28%, transparent),
    var(--anae-shadow-elevated);
}

.pending-attachments-tray {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 4px 4px;
  border-bottom: 1px solid var(--anae-border-subtle);
}

.pending-att-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 210px;
  padding: 3px 6px 3px 4px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-control);
}

.pending-thumb {
  width: 26px;
  height: 26px;
  border-radius: 6px;
  object-fit: cover;
  flex-shrink: 0;
}

.pending-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 6px;
  flex-shrink: 0;
}

.pending-att-chip.att-audio .pending-icon {
  background: color-mix(in srgb, var(--anae-signal-audio) 18%, transparent);
  color: var(--anae-signal-audio);
}

.pending-att-chip.att-image .pending-icon {
  background: color-mix(in srgb, var(--anae-signal-control) 18%, transparent);
  color: var(--anae-signal-control);
}

.pending-icon svg {
  width: 14px;
  height: 14px;
}

.pending-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.2;
}

.pending-name {
  font-size: 11px;
  font-weight: 500;
  color: var(--anae-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pending-size {
  font-size: 9.5px;
  font-family: var(--anae-font-mono);
  color: var(--anae-text-muted);
}

.pending-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: var(--anae-text-muted);
  font-size: 13px;
  line-height: 1;
  flex-shrink: 0;
}

.pending-remove:hover {
  background: var(--anae-bg-control-hover);
  color: var(--anae-text-primary);
}

.agent-capsule {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}

/* Deep-thinking toggle: one glass pill, lit while enabled. */
.thinking-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: 0 0 auto;
  height: 30px;
  padding: 0 9px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
  color: var(--anae-text-secondary);
  box-shadow: var(--anae-glass-rim-top), 0 2px 8px rgba(0, 0, 0, 0.12);
  backdrop-filter: blur(18px) saturate(160%);
  transition:
    color 0.2s ease,
    border-color 0.2s ease,
    background-color 0.2s ease,
    box-shadow 0.25s ease;
}

.thinking-toggle:hover {
  color: var(--anae-text-primary);
  border-color: var(--anae-border-strong);
}

.thinking-toggle.on {
  color: var(--anae-accent-primary);
  border-color: color-mix(in srgb, var(--anae-accent-primary) 55%, transparent);
  background: color-mix(in srgb, var(--anae-accent-primary) 16%, var(--anae-glass-pill-active));
  box-shadow:
    var(--anae-glass-rim-top),
    0 0 14px color-mix(in srgb, var(--anae-accent-primary) 38%, transparent),
    inset 0 0 10px color-mix(in srgb, var(--anae-accent-primary) 14%, transparent);
}

.thinking-led {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: 0 0 auto;
  background: var(--anae-text-muted);
  transition: background-color 0.2s ease, box-shadow 0.25s ease;
}

.thinking-toggle.on .thinking-led {
  background: var(--anae-accent-primary);
  box-shadow: 0 0 8px var(--anae-accent-primary);
}

.thinking-icon {
  width: 13px;
  height: 13px;
  flex: 0 0 auto;
}

.thinking-label {
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

/* Circular Liquid Glass + Attachment Trigger & Popover */
.attach-wrap {
  position: relative;
  flex: 0 0 auto;
}

.attach-plus-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
  color: var(--anae-text-primary);
  box-shadow: var(--anae-glass-rim-top), 0 2px 8px rgba(0, 0, 0, 0.16);
  transition: transform 0.2s cubic-bezier(0.2, 0.8, 0.2, 1), border-color 0.16s ease, background-color 0.16s ease;
}

.attach-plus-btn svg {
  width: 15px;
  height: 15px;
  transition: transform 0.22s cubic-bezier(0.2, 0.85, 0.25, 1);
}

.attach-plus-btn:hover {
  border-color: var(--anae-border-strong);
  transform: scale(1.04);
}

.attach-plus-btn.open {
  border-color: color-mix(in srgb, var(--anae-accent-primary) 60%, transparent);
  color: var(--anae-accent-primary);
}

.attach-plus-btn.open svg {
  transform: rotate(45deg);
}

.attach-popover {
  position: absolute;
  left: 0;
  bottom: calc(100% + 12px);
  min-width: 230px;
  padding: 6px;
  border-radius: var(--anae-radius-md);
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-bg-topbar);
  box-shadow: var(--anae-glass-rim-top), var(--anae-glass-inner-depth), var(--anae-shadow-elevated);
  backdrop-filter: blur(28px) saturate(180%);
  display: flex;
  flex-direction: column;
  gap: 4px;
  z-index: 45;
}

.attach-option {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: var(--anae-radius-sm);
  background: transparent;
  color: var(--anae-text-primary);
  text-align: left;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.attach-option:hover {
  background: var(--anae-bg-control-hover);
  border-color: var(--anae-border-subtle);
}

.attach-opt-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 9px;
  flex-shrink: 0;
}

.attach-opt-icon.opt-image {
  background: color-mix(in srgb, var(--anae-signal-control) 18%, transparent);
  color: var(--anae-signal-control);
}

.attach-opt-icon.opt-audio {
  background: color-mix(in srgb, var(--anae-signal-audio) 18%, transparent);
  color: var(--anae-signal-audio);
}

.attach-opt-icon svg {
  width: 16px;
  height: 16px;
}

.attach-opt-copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.attach-opt-copy strong {
  font-size: 12px;
  font-weight: 600;
  color: var(--anae-text-primary);
}

.attach-opt-copy small {
  font-size: 10.5px;
  color: var(--anae-text-muted);
}

.popover-pop-enter-active,
.popover-pop-leave-active {
  transition: opacity 0.18s ease, transform 0.2s cubic-bezier(0.2, 0.85, 0.25, 1);
}

.popover-pop-enter-from,
.popover-pop-leave-to {
  opacity: 0;
  transform: translateY(6px) scale(0.96);
}

.sr-file-input {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.capsule-input {
  flex: 1 1 auto;
  min-width: 0;
  padding: 4px 0;
  border: 0;
  background: transparent;
  color: var(--anae-text-primary);
  font-size: 12.5px;
  outline: none;
}

.capsule-input::placeholder {
  color: var(--anae-text-muted);
}

@media (max-width: 1080px) {
  .node-picker-label,
  .breadcrumb-sep,
  .graph-summary {
    display: none;
  }
}

/* Terminal audio output node: the destination of the project's signal chain. */
.output-node {
  border-color: var(--anae-accent-primary-rgb, var(--anae-accent-primary));
  box-shadow: var(--anae-glass-rim-top), var(--anae-glass-inner-depth),
    0 0 0 1px color-mix(in srgb, var(--anae-accent-primary) 35%, transparent),
    var(--anae-shadow-card);
  cursor: move;
}

.output-node .node-accent-bar {
  background: var(--anae-accent-primary);
  height: 3px;
}

.output-node .node-label {
  color: var(--anae-accent-primary);
  letter-spacing: 0.04em;
}
</style>
