import { computed, onBeforeUnmount, onMounted, ref, watch, type Ref } from "vue";
import {
  createAneApiClient,
  type AneApiClient,
  type ModuleDefinition,
  type NodeInstance,
  type ParameterDefinition,
  type SaveResult,
} from "../../../../../packages/anae-api-client/src/index.ts";
import type { AudioExportOptions } from "../../audio-export.ts";
import { formatModuleDisplayName, translate, type Locale, type MessageKey } from "../../i18n/index.ts";
import {
  DEFAULT_UI_SCALE,
  isDarkTheme,
  parseStoredTheme,
  parseUiScale,
  STUDIO_THEMES,
  themeMetaFor,
  type StudioTheme,
  type UiScaleOption,
} from "../theme.ts";
import { createBrowserAudioHost } from "./previewController.ts";
import {
  COMBINED_PROJECT_PATH,
  createStudioController,
  PLAIN_PROJECT_PATH,
  type StudioController,
  type StudioStateSnapshot,
} from "./projectStore.ts";

export type { StudioTheme, UiScaleOption };

interface HarnessState {
  revision: number | null;
  /** Session-local definition revision, exposed for the acceptance harness. */
  definitionRevision: number | null;
  /** M2.5-10j: "synced" | "recovering" | "outOfSync" for recovery checks. */
  syncState: "synced" | "recovering" | "outOfSync";
  cursor: number;
  sessionId: string | null;
  projectPath: string | null;
  nodeCount: number;
  lastWavSha: string | null;
  playing: boolean;
  error: string | null;
  /** True while one store action is in flight; browser tests wait for false. */
  busy: boolean;
  /** Usable undo/redo steps (M2.5-10f-02), mirrored for the test harness. */
  undoDepth: number;
  redoDepth: number;
}

type HarnessWindow = Window & {
  __migrationState?: HarnessState;
  __migrationClient?: AneApiClient;
  __migrationApiBase?: string;
  /** Test-only hooks: drive the same controller methods the UI uses. */
  __studioSaveProject?: (path: string) => Promise<void>;
  __studioOpenProject?: (path: string) => Promise<void>;
  __studioResync?: () => Promise<void>;
};

function resolveApiBase(): string {
  const params = new URLSearchParams(window.location.search);
  const override = params.get("api");
  return override === null ? "" : override.trim();
}

function triggerBrowserDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function useStudio(previewAudioRef: Ref<HTMLAudioElement | null>, hooks?: {
  readonly onProjectSaved?: (path: string, saved: SaveResult) => void | Promise<void>;
  readonly onProjectOpened?: (path: string) => void;
}) {
  const apiBase = resolveApiBase();
  const client: AneApiClient = apiBase === "" ? createAneApiClient() : createAneApiClient({ baseUrl: apiBase });
  const audioHost = createBrowserAudioHost(() => previewAudioRef.value);

  const initialLocale: Locale = (() => {
    try {
      const saved = window.localStorage.getItem("anae.locale");
      if (saved === "en-US" || saved === "ja-JP" || saved === "zh-CN" || saved === "zh-TW") return saved;
      return "zh-CN";
    } catch {
      return "zh-CN";
    }
  })();

  const theme = ref<StudioTheme>(
    (() => {
      try {
        const saved = window.localStorage.getItem("anae.theme.v2");
        return parseStoredTheme(saved);
      } catch {
        return "light";
      }
    })(),
  );

  const uiScale = ref<UiScaleOption>(
    (() => {
      try {
        const saved = window.localStorage.getItem("anae.uiScale");
        return saved === null ? DEFAULT_UI_SCALE : parseUiScale(saved);
      } catch {
        return DEFAULT_UI_SCALE;
      }
    })(),
  );

  const isDark = computed(() => isDarkTheme(theme.value));
  const themeMeta = computed(() => themeMetaFor(theme.value));

  const scriptDirty = ref(false);
  const controller: StudioController = createStudioController({
    client,
    audioHost,
    initialLocale,
    allowSwitch: () => !scriptDirty.value || window.confirm(t("edit.discard")),
    downloadBlob: triggerBrowserDownload,
    ...(hooks?.onProjectSaved ? { onProjectSaved: hooks.onProjectSaved } : {}),
    ...(hooks?.onProjectOpened ? { onProjectOpened: hooks.onProjectOpened } : {}),
  });

  const snapshot = ref<StudioStateSnapshot>(controller.snapshot());
  const harnessWindow = window as HarnessWindow;

  function publishHarnessState(current: StudioStateSnapshot): void {
    harnessWindow.__migrationState = {
      revision: current.authoritative.revision?.graphRevision ?? null,
      definitionRevision: current.authoritative.revision?.definitionRevision ?? null,
      syncState: current.ephemeral.syncState,
      cursor: current.cursor,
      sessionId: current.authoritative.sessionId,
      projectPath: current.authoritative.projectPath,
      nodeCount: current.authoritative.graph?.nodes.length ?? 0,
      lastWavSha: current.ephemeral.lastWavSha === "" ? null : current.ephemeral.lastWavSha,
      playing: current.animation.playing && !previewAudioRef.value?.paused,
      error: current.ephemeral.error,
      busy: current.ephemeral.busy,
      undoDepth: current.ephemeral.undoDepth,
      redoDepth: current.ephemeral.redoDepth,
    };
  }

  const unsubscribe = controller.subscribe((next) => {
    snapshot.value = next;
    publishHarnessState(next);
  });

  watch(
    theme,
    (nextTheme) => {
      document.documentElement.setAttribute("data-theme", nextTheme);
      try {
        window.localStorage.setItem("anae.theme.v2", nextTheme);
      } catch {
        // Ignore storage errors in restricted environments.
      }
    },
    { immediate: true },
  );

  watch(
    uiScale,
    (nextScale) => {
      document.documentElement.style.zoom = String(nextScale);
      document.documentElement.style.setProperty("--anae-ui-scale", String(nextScale));
      try {
        window.localStorage.setItem("anae.uiScale", String(nextScale));
      } catch {
        // Ignore storage errors in restricted environments.
      }
    },
    { immediate: true },
  );

  function t(key: MessageKey, params?: Readonly<Record<string, string | number>>): string {
    return translate(snapshot.value.locale, key, params);
  }

  function moduleLabel(moduleId: string): string {
    return formatModuleDisplayName(snapshot.value.locale, moduleId);
  }

  function setLocale(next: Locale): void {
    controller.setLocale(next);
    document.documentElement.lang = next;
    try {
      window.localStorage.setItem("anae.locale", next);
    } catch {
      // Ignore storage errors.
    }
  }

  function toggleLocale(): void {
    const order: readonly Locale[] = ["zh-CN", "zh-TW", "ja-JP", "en-US"];
    const idx = order.indexOf(snapshot.value.locale);
    setLocale(order[(idx + 1) % order.length] ?? "zh-CN");
  }

  function setTheme(next: StudioTheme): void {
    theme.value = next;
  }

  function toggleTheme(): void {
    const order = STUDIO_THEMES.map((item) => item.id);
    const idx = order.indexOf(theme.value);
    theme.value = order[(idx + 1) % order.length] ?? "light";
  }

  function setUiScale(next: UiScaleOption): void {
    uiScale.value = parseUiScale(next);
  }

  function moduleDefinitionFor(node: NodeInstance): ModuleDefinition | undefined {
    const modules = snapshot.value.authoritative.modules;
    const key = `${node.moduleId}@${node.moduleVersion}`;
    return (
      modules.find((mod) => `${mod.id}@${mod.version}` === key) ??
      modules.find((mod) => mod.id === node.moduleId)
    );
  }

  const nodes = computed(() => snapshot.value.authoritative.graph?.nodes ?? []);
  const connections = computed(() => snapshot.value.authoritative.graph?.connections ?? []);
  const selectedNode = computed<NodeInstance | null>(
    () => nodes.value.find((item) => item.id === snapshot.value.ephemeral.selectedNodeId) ?? null,
  );
  const selectedDefinition = computed<ModuleDefinition | null>(() =>
    selectedNode.value === null ? null : (moduleDefinitionFor(selectedNode.value) ?? null),
  );
  const selectedParameters = computed<readonly ParameterDefinition[]>(
    () => selectedDefinition.value?.parameters ?? [],
  );
  const selectedParameter = computed<ParameterDefinition | null>(
    () =>
      selectedParameters.value.find((item) => item.id === snapshot.value.ephemeral.selectedParameterId) ?? null,
  );

  onMounted(() => {
    const updatePlayback = () => publishHarnessState(snapshot.value);
    const audio = previewAudioRef.value;
    if (audio) {
      audio.onplaying = updatePlayback;
      audio.onpause = updatePlayback;
    }
    document.documentElement.lang = snapshot.value.locale;
    harnessWindow.__migrationClient = client;
    harnessWindow.__migrationApiBase = client.baseUrl;
    harnessWindow.__studioSaveProject = (path: string) => controller.saveProject(path);
    harnessWindow.__studioOpenProject = (path: string) => controller.openProjectPath(path);
    harnessWindow.__studioResync = () => controller.resyncProject();
    publishHarnessState(snapshot.value);
    void controller.bootstrap();
  });

  onBeforeUnmount(() => {
    unsubscribe();
    void controller.dispose();
  });

  return {
    apiBaseLabel: client.baseUrl,
    snapshot,
    theme,
    isDark,
    themeMeta,
    uiScale,
    nodes,
    connections,
    selectedNode,
    selectedDefinition,
    selectedParameters,
    selectedParameter,
    t,
    moduleLabel,
    moduleDefinitionFor,
    setLocale,
    toggleLocale,
    setTheme,
    toggleTheme,
    setUiScale,
    setStatusNote: (message: string) => controller.setStatusNote(message),
    selectNode: (nodeId: string) => controller.selectNode(nodeId),
    setSelection: (nodeIds: readonly string[]) => controller.setSelection(nodeIds),
    toggleNodeSelection: (nodeId: string) => controller.toggleNodeSelection(nodeId),
    selectAllNodes: () => controller.selectAllNodes(),
    clearSelection: () => controller.clearSelection(),
    selectConnection: (connectionId: string) => controller.selectConnection(connectionId),
    deleteConnection: (connectionId: string) => void controller.deleteConnection(connectionId),
    selectParameter: (paramId: string) => controller.selectParameter(paramId),
    setParamInput: (value: string) => controller.setParamInput(value),
    updateLocalPositions: (updates: Readonly<Record<string, { readonly x: number; readonly y: number }>>) =>
      controller.updateLocalPositions(updates),
    setAgentPhase: (phase: StudioStateSnapshot["animation"]["agentPhase"]) => controller.setAgentPhase(phase),
    createPlainProject: () => void controller.createPlainProject(),
    openPlainProject: () => void controller.openProjectPath(PLAIN_PROJECT_PATH),
    openCombinedProject: () => void controller.openProjectPath(COMBINED_PROJECT_PATH),
    openProjectPath: (path: string) => void controller.openProjectPath(path),
    saveProject: () => void controller.saveProject(),
    saveProjectAsDialog: (path?: string) => void controller.saveProjectAs(path),
    openProjectViaDialog: () => controller.openProjectViaDialog(),
    saveProjectAs: (path: string) => void controller.saveProject(path),
    reopenProject: () => void controller.reopenProject(),
    resyncProject: () => void controller.resyncProject(),
    importAudioFile: (file: File) => void controller.importAudioFile(file),
    addModule: (moduleId: string) => void controller.addModule(moduleId),
    addModuleAt: (moduleId: string, position: { readonly x: number; readonly y: number }) =>
      void controller.addModuleAt(moduleId, position),
    connectPorts: (
      from: { readonly nodeId: string; readonly portId: string },
      to: { readonly nodeId: string; readonly portId: string },
    ) => void controller.connectPorts(from, to),
    setOutput: (source: { readonly nodeId: string; readonly portId: string } | null) =>
      void controller.setOutput(source),
    refreshSamples: () => void controller.refreshSamples(),
    addSamplePlayer: (assetId: string, name: string, position?: { readonly x: number; readonly y: number }) =>
      void controller.addSamplePlayer(assetId, name, position),
    analyzeMix: (durationSeconds?: number) => void controller.analyzeMix(durationSeconds),
    addTrigger: (nodeId: string, portId: string, timeSeconds: number) =>
      void controller.addTrigger(nodeId, portId, timeSeconds),
    removeTimelineEvent: (eventId: string) => void controller.removeTimelineEvent(eventId),
    addLayer: (name: string) => void controller.addLayer(name),
    moveSelectionToLayer: (layerId: string) => void controller.moveSelectionToLayer(layerId),
    setActiveLayer: (layerId: string) => controller.setActiveLayer(layerId),
    setLayerLocked: (layerId: string, locked: boolean) => void controller.setLayerLocked(layerId, locked),
    toggleLayerVisibility: (layerId: string) => controller.toggleLayerVisibility(layerId),
    toggleSoloLayer: (layerId: string) => controller.toggleSoloLayer(layerId),
    createSubgraphFromSelection: (name: string) => void controller.createSubgraphFromSelection(name),
    insertSubgraphCall: (id: string, version: string) => void controller.insertSubgraphCall(id, version),
    removeSubgraph: (id: string, version: string) => void controller.removeSubgraph(id, version),
    openDefinitionEditor: (id: string, version: string) => void controller.openDefinitionEditor(id, version),
    closeDefinitionEditor: () => controller.closeDefinitionEditor(),
    saveDefinitionEditor: () => void controller.saveDefinitionEditor(),
    deleteNodes: (nodeIds?: readonly string[]) => void controller.deleteNodes(nodeIds),
    setNodesLocked: (nodeIds: readonly string[], locked: boolean) => void controller.setNodesLocked(nodeIds, locked),
    toggleNodeLock: (nodeId: string) => void controller.toggleNodeLock(nodeId),
    copySelectedNodes: (positions: Readonly<Record<string, { readonly x: number; readonly y: number }>>) =>
      controller.copySelectedNodes(positions),
    pasteClipboard: (targetCenter: { readonly x: number; readonly y: number }) =>
      void controller.pasteClipboard(targetCenter),
    applyParameter: () => void controller.applyParameter(),
    commitNodeParameter: (nodeId: string, parameterId: string, value: number) =>
      void controller.commitNodeParameter(nodeId, parameterId, value),
    commitNodeParameters: (nodeId: string, params: Readonly<Record<string, number>>) =>
      void controller.commitNodeParameters(nodeId, params),
    undoLastCommand: () => void controller.undo(),
    redoLastCommand: () => void controller.redo(),
    scriptDirty,
    readScript: (session: string) => client.code(session),
    applyScript: controller.applyScript,
    previewProject: (seconds: number) => controller.preview(seconds),
    stopPreview: () => controller.stopPreview(),
    exportProject: (seconds: number) => void controller.exportWav(seconds),
    exportAudio: (options: AudioExportOptions) => controller.exportAudio(options),
  };
}
