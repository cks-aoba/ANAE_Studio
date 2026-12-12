/**
 * M2-R-10 editor boundary to the M2-R-14 public subgraph SDK.
 *
 * This is the only file in apps/anae-editor that may import the public SDK
 * authoring/validation/v4-project helpers. `App.vue` and the panel call these
 * functions; when the SDK changes, only this file changes.
 *
 * Rules kept here:
 * - app `SampleAsset` (handle + content assetId + raw bytes + decoded channels)
 *   <-> SDK `ResolvedSampleAsset` (handle + content assetId + channels);
 * - the v4 save path always embeds every host binding and definition sample
 *   slot, so a reopen cannot silently lose material;
 * - the v4 open path resolves samples from the file's own bytes only;
 * - every graph/catalog rebuild goes through the four-argument
 *   `openTrialEngine` (through `rebuildEditorEngine` here), never a two-argument
 *   rebuild that would drop the historical host binding fix.
 *
 * Known SDK gaps (reported to the M2-R-14 owner, worked around locally without
 * touching packages/**):
 * 1. no public standalone `validateSubgraphDefinition(definition, modules,
 *    catalog)` or `importSubgraphDefinition`; import validation builds a
 *    temporary `SubgraphDocument` and calls the public
 *    `validateSubgraphDocument` instead;
 * 2. no public definition-level `resolveSubgraphSamples`; slot resolution is
 *    scanned here over the app session assets;
 * 3. `instantiateSubgraph` is covered by `wrapSelection`/`subgraphCallNode`;
 * 4. save-time asset collection uses public `encodeBase64`/
 *    `serializeV4Project` plus `projectSampleClosure`-compatible collection.
 */

import type {
  Connection, GraphOperation, NodeDefinition, NodeInstance, Result, SoundGraph,
} from "../../../packages/contracts/src/index.ts";
import type {
  SubgraphDefinition, SubgraphSampleBinding,
} from "../../../packages/soundgraph/src/index.ts";
import {
  catalogDefinitionFacts, copySubgraphDefinition, createSubgraphQuery, decodeBase64, definitionDependencyClosure,
  definitionFactsOf, detectProjectFile, editSubgraphDefinition, encodeBase64, parseV4Project, planDefinitionUpgrade,
  resolveV4ProjectSamples, serializeV4Project, validateSubgraphDocument, wrapSelection,
} from "../../../packages/sdk/src/index.ts";
import type {
  DefinitionLayouts, ProjectDiagnostic, ResolvedSampleAsset, SubgraphDefinitionEdit, SubgraphDefinitionFacts,
  SubgraphDocument, SubgraphDefinitionFormats, SubgraphInstanceView, SubgraphUpgradePlan, V4Project, V4ProjectAsset,
  VersionedDefinitionRef, WrapSelectionResult,
} from "../../../packages/sdk/src/index.ts";
import { findSampleByAssetId, loadProjectAssets, type SampleAsset, type SampleBinding } from "./samples.ts";
import { parseFormalProject } from "./formal-project.ts";
import { openTrialEngine } from "./engine.ts";
import type { Point } from "./canvas-interaction.ts";

export interface ProjectLayout {
  readonly [nodeId: string]: Point;
}

/** A parsed approved v4 wrapper; the app only uses the opened-state form. */
export type OpenableProject = V4Project;

/** One opened v4 project, already converted to editor session state. */
export interface OpenedProjectState {
  readonly definitionFormats?: SubgraphDefinitionFormats;
  readonly graph: SoundGraph;
  readonly definitions: readonly SubgraphDefinition[];
  readonly bindings: ReadonlyMap<string, SampleAsset>;
  readonly definitionAssets: ReadonlyMap<string, SampleAsset>;
  readonly resolvedBindings: Readonly<Record<string, SampleBinding>>;
  readonly layout: ProjectLayout;
  /** M2-R-10a: definition id@version -> internal local node positions. */
  readonly definitionLayouts: DefinitionLayouts;
  readonly nodeNames: Readonly<Record<string, string>>;
  readonly remapped: readonly { readonly from: string; readonly name: string; readonly to: string }[];
  readonly missingInternalSamples: readonly string[];
  readonly diagnostics: readonly ProjectDiagnostic[];
}

/** Everything the editor keeps next to the graph for one project save. */
export interface SaveState {
  readonly definitionFormats?: SubgraphDefinitionFormats;
  readonly graph: SoundGraph;
  readonly definitions: readonly SubgraphDefinition[];
  readonly layout: ProjectLayout;
  readonly nodeNames: Readonly<Record<string, string>>;
  readonly sampleBindings: Readonly<Record<string, SampleBinding>>;
  /** M2-R-10a: optional per-definition-version internal layouts (written only when non-empty). */
  readonly definitionLayouts?: DefinitionLayouts;
  readonly lookupAsset: (assetId: string) => SampleAsset | undefined;
}

function failure(code: "INVALID_SCHEMA" | "INVALID_GRAPH" | "UNKNOWN_MODULE" | "UNSUPPORTED_CAPABILITY" | "NOT_FOUND", message: string): Result<never> {
  return { ok: false, error: { code, message } };
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function samplesOf(definition: SubgraphDefinition): readonly SubgraphSampleBinding[] {
  return (definition as { readonly samples?: readonly SubgraphSampleBinding[] }).samples ?? [];
}

export function definitionKey(definition: { readonly id: string; readonly version: string }): string {
  return `${definition.id}@${definition.version}`;
}

/** Editor sample asset -> public SDK resolved sample. */
export function toResolvedSampleAsset(asset: SampleAsset): ResolvedSampleAsset {
  return {
    assetId: asset.assetId,
    handle: asset.handle,
    name: asset.name,
    sampleRate: asset.sampleRate,
    durationSeconds: asset.durationSeconds,
    channels: asset.channels,
  };
}

export function resolvedMapOf(assets: Iterable<SampleAsset>): Map<string, ResolvedSampleAsset> {
  const map = new Map<string, ResolvedSampleAsset>();
  for (const asset of assets) map.set(asset.assetId, toResolvedSampleAsset(asset));
  return map;
}

function resolvedToAppAsset(resolved: ResolvedSampleAsset, byContent: ReadonlyMap<string, SampleAsset>): SampleAsset | undefined {
  return byContent.get(resolved.assetId);
}

// --------------------------------------------------------------- rebuild ----

/**
 * The editor's only graph/catalog rebuild entry. Always four arguments: the
 * current host sample bindings and the definition-internal sample assets are
 * carried across, which is the historical silent-sample defect's invariant.
 * Nothing is changed when the rebuild fails.
 */
export function rebuildEditorEngine(options: {
  readonly graph?: SoundGraph;
  readonly catalog: readonly SubgraphDefinition[];
  readonly bindings?: ReadonlyMap<string, SampleAsset>;
  readonly sampleAssets?: ReadonlyMap<string, SampleAsset>;
}): Result<void> {
  const graph = options.graph ?? engineGraphSnapshot();
  if (graph === undefined) return failure("INVALID_GRAPH", "没有可重建的当前图。");
  const opened = openTrialEngine(
    clone(graph),
    options.catalog,
    new Map(options.bindings ?? currentEditorBindings()),
    new Map(options.sampleAssets ?? currentEditorDefinitionAssets()),
  );
  if (!opened.ok) return { ok: false, error: opened.error };
  return { ok: true, value: undefined };
}

/**
 * The internal-definition view has no host sample bindings of its own, but its
 * local sample nodes resolve through the definition's declared slots.
 */
export function rebuildDefinitionEditorEngine(options: {
  readonly graph: SoundGraph;
  readonly catalog: readonly SubgraphDefinition[];
  readonly definitionBindings: ReadonlyMap<string, SampleAsset>;
  readonly definitionAssets: ReadonlyMap<string, SampleAsset>;
}): Result<void> {
  const opened = openTrialEngine(
    clone(options.graph),
    options.catalog,
    new Map(options.definitionBindings),
    new Map(options.definitionAssets),
  );
  if (!opened.ok) return { ok: false, error: opened.error };
  return { ok: true, value: undefined };
}

// The adapter keeps no engine state; App passes the state explicitly. These two
// accessors are late-bound to avoid a circular import at module load.
let currentEditorBindings: () => ReadonlyMap<string, SampleAsset> = () => new Map();
let currentEditorDefinitionAssets: () => ReadonlyMap<string, SampleAsset> = () => new Map();
let engineGraphSnapshot: () => SoundGraph | undefined = () => undefined;

/** App installs the live accessors once at setup, before the first rebuild. */
export function installEditorStateAccessors(accessors: {
  readonly currentBindings: () => ReadonlyMap<string, SampleAsset>;
  readonly currentDefinitionAssets: () => ReadonlyMap<string, SampleAsset>;
  readonly currentGraph: () => SoundGraph | undefined;
}): void {
  currentEditorBindings = accessors.currentBindings;
  currentEditorDefinitionAssets = accessors.currentDefinitionAssets;
  engineGraphSnapshot = accessors.currentGraph;
}

// ------------------------------------------------------------- v4 project ----

function decodeAssetBytes(text: string): Result<ArrayBuffer> {
  const decoded = decodeBase64(text);
  if (!decoded.ok) return { ok: false, error: decoded.error };
  const copy = new Uint8Array(decoded.value.byteLength);
  copy.set(decoded.value);
  return { ok: true, value: copy.buffer };
}

/**
 * Open one parsed v4 project: the SDK decides the file/sample rules, the app
 * registers the embedded bytes so saving it again can embed the same material.
 */
export async function openV4ProjectObject(
  project: V4Project, modules: readonly NodeDefinition[], diagnostics: readonly ProjectDiagnostic[] = [],
  fallbackLayouts?: DefinitionLayouts,
): Promise<Result<OpenedProjectState>> {
  const inputs: { assetId: string; name: string; mimeType: string; bytes: ArrayBuffer }[] = [];
  for (const asset of project.assets) {
    const bytes = decodeAssetBytes(asset.bytes);
    if (!bytes.ok) return { ok: false, error: bytes.error };
    inputs.push({ assetId: asset.assetId, name: asset.name, mimeType: asset.mimeType, bytes: bytes.value });
  }
  let resolvedDeclared = new Map<string, SampleAsset>();
  const remapped: { from: string; name: string; to: string }[] = [];
  if (inputs.length > 0) {
    const loaded = await loadProjectAssets(inputs, { verifyAssetId: false });
    if (!loaded.ok) return failure("INVALID_SCHEMA", `v4 工程的素材无法读取：${loaded.error}。当前工程保持不变。`);
    resolvedDeclared = new Map(loaded.resolved);
    remapped.push(...loaded.remapped);
  }
  const resolvedForSdk = new Map<string, ResolvedSampleAsset>();
  for (const [declaredId, asset] of resolvedDeclared) resolvedForSdk.set(declaredId, toResolvedSampleAsset(asset));
  const usage = resolveV4ProjectSamples(project, resolvedForSdk);
  if (usage.missingBinding !== undefined) {
    return failure("INVALID_SCHEMA", `v4 工程缺少采样素材：${usage.missingBinding}。当前工程保持不变。`);
  }
  const appByContent = new Map<string, SampleAsset>();
  for (const asset of resolvedDeclared.values()) appByContent.set(asset.assetId, asset);
  const bindings = new Map<string, SampleAsset>();
  for (const [nodeId, resolved] of usage.bindings) {
    const asset = resolvedToAppAsset(resolved, appByContent);
    if (asset !== undefined) bindings.set(nodeId, asset);
  }
  const definitionAssets = new Map<string, SampleAsset>();
  for (const [contentId, resolved] of usage.definitionSampleAssets) {
    const asset = resolvedToAppAsset(resolved, appByContent);
    if (asset !== undefined) definitionAssets.set(contentId, asset);
  }
  const nodes = usage.nodes;
  return {
    ok: true,
    value: {
      graph: { ...clone(project.graph), nodes },
      definitions: usage.remappedDefinitions,
      ...(project.definitionFormats === undefined ? {} : { definitionFormats: clone(project.definitionFormats) }),
      bindings,
      definitionAssets,
      resolvedBindings: usage.resolvedBindings as Readonly<Record<string, SampleBinding>>,
      layout: clone(project.layout ?? {}) as ProjectLayout,
      definitionLayouts: clone((project.definitionLayouts ?? fallbackLayouts ?? {}) as DefinitionLayouts),
      nodeNames: clone(project.nodeNames ?? {}),
      remapped,
      missingInternalSamples: usage.missingInternalSamples,
      diagnostics,
    },
  };
}

/** Read the M2-R-10a layout field before falling back to the app v4 reader. */
function rawDefinitionLayouts(text: string): DefinitionLayouts | undefined {
  try {
    const value = JSON.parse(text) as unknown;
    if (!isRecord(value)) return undefined;
    const layouts = value.definitionLayouts;
    return isRecord(layouts) ? layouts as unknown as DefinitionLayouts : undefined;
  } catch {
    return undefined;
  }
}

/** Read one v4 project text through the public SDK reader. */
export async function openV4ProjectText(
  text: string, modules: readonly NodeDefinition[],
): Promise<Result<OpenedProjectState>> {
  const detection = detectProjectFile(text);
  if (detection.kind !== "v4") return failure("INVALID_SCHEMA", "这不是 v4 工程文件。");
  const parsed = parseV4Project(text, modules);
  if (parsed.ok) return openV4ProjectObject(parsed.value.project, modules, parsed.value.diagnostics);
  // Definition-layout problems are strict read failures, not a reason to fall
  // back to the older app reader.
  const path = parsed.error.path ?? "";
  if (path.startsWith("definitionLayouts") || parsed.error.message.includes("definitionLayouts")) {
    return { ok: false, error: parsed.error };
  }
  // Fallback for files the public SDK reader rejects but the reviewed app v4
  // reader accepts (kept from the M2-R-10 integration; the layout field is read
  // above so a fallback open still round-trips definition layouts).
  const fallback = parseFormalProject(text, modules);
  if (!fallback.ok) return { ok: false, error: parsed.error };
  return openV4ProjectObject(
    fallback.value.project as unknown as V4Project,
    modules,
    [{
      code: "UNSUPPORTED_CAPABILITY",
      message: "The public SDK v4 reader rejected this file; structure was read by the app v4 reader and samples/layouts by the public helpers. Recorded in the M2-R-10 evidence.",
    }],
    rawDefinitionLayouts(text),
  );
}

/**
 * Collect every asset the focused v4 save must embed: host sample bindings plus
 * all definition-local slots (nested definitions included because the whole
 * catalog is scanned). Returns located missing content ids instead of saving a
 * file that would drop the material.
 */
export function documentForSave(state: SaveState): Result<{ document: SubgraphDocument; missingAssets: readonly string[] }> {
  const ids: string[] = [];
  const seen = new Set<string>();
  const add = (assetId: string | undefined) => {
    if (assetId === undefined || seen.has(assetId)) return;
    seen.add(assetId);
    ids.push(assetId);
  };
  for (const binding of Object.values(state.sampleBindings)) add(binding.assetId);
  for (const definition of state.definitions) {
    for (const sample of samplesOf(definition)) add(sample.assetId);
  }
  const assets: V4ProjectAsset[] = [];
  const missing: string[] = [];
  for (const assetId of ids) {
    const asset = state.lookupAsset(assetId);
    if (asset === undefined) {
      missing.push(assetId);
      continue;
    }
    assets.push({
      assetId: asset.assetId,
      name: asset.name,
      mimeType: asset.mimeType,
      bytes: encodeBase64(new Uint8Array(asset.bytes)),
    });
  }
  const definitionLayouts = state.definitionLayouts ?? {};
  const document: SubgraphDocument = {
    graph: clone(state.graph),
    subgraphDefinitions: clone(state.definitions),
    ...(state.definitionFormats === undefined ? {} : { definitionFormats: clone(state.definitionFormats) }),
    assets,
    layout: clone(state.layout),
    nodeNames: clone(state.nodeNames),
    sampleBindings: clone(state.sampleBindings),
    // The SDK writes the optional field only when the map is non-empty.
    ...(Object.keys(definitionLayouts).length > 0 ? { definitionLayouts: clone(definitionLayouts) } : {}),
  };
  return { ok: true, value: { document, missingAssets: missing } };
}

/** Build and validate one v4 project text; the only save path for definitions/material. */
export function serializeProjectForSave(state: SaveState, modules: readonly NodeDefinition[]): Result<string> {
  const built = documentForSave(state);
  if (!built.ok) return built;
  if (built.value.missingAssets.length > 0) {
    return failure(
      "INVALID_SCHEMA",
      `保存已取消：${built.value.missingAssets.length} 份素材不在当前会话中（${built.value.missingAssets.map(id => `${id.slice(0, 12)}…`).join("、")}），文件会丢失素材。当前工程保留。`,
    );
  }
  return serializeV4Project(built.value.document, modules);
}

// ------------------------------------------------------------- definitions ----

function temporaryDocument(graph: SoundGraph, definitions: readonly SubgraphDefinition[]): SubgraphDocument {
  return {
    graph: clone(graph),
    subgraphDefinitions: clone(definitions),
    layout: {},
    nodeNames: {},
    sampleBindings: {},
  };
}

/**
 * Validate one imported definition against the current graph, module list and
 * exact-version catalog. Validates the whole temporary document, so nested call
 * dependencies and cycles are checked exactly like save/load.
 */
export function importDefinitionValue(
  value: unknown,
  context: { readonly graph: SoundGraph; readonly existing: readonly SubgraphDefinition[]; readonly modules: readonly NodeDefinition[] },
): Result<SubgraphDefinition> {
  if (!isRecord(value)) return failure("INVALID_SCHEMA", "子图定义不是 JSON 对象。");
  if (typeof value.id !== "string" || !value.id.startsWith("anae.subgraph.")) {
    return failure("INVALID_SCHEMA", `子图定义 id ${String(value.id)} 不是 anae.subgraph.* 标识。`);
  }
  if (typeof value.version !== "string" || value.version.trim().length === 0) {
    return failure("INVALID_SCHEMA", "子图定义缺少 version。");
  }
  if (context.existing.some(item => item.id === value.id && item.version === value.version)) {
    return failure("INVALID_GRAPH", `子图定义 ${value.id}@${value.version} 已存在，内容不会被替换。`);
  }
  // Shape pre-check: the public document validator normalizes call modules
  // before its per-definition error handling, so a missing arrays field has to
  // be reported here with a located path instead of throwing.
  const requiredArrays = ["inputs", "outputs", "parameters", "nodes", "connections"] as const;
  const missing = requiredArrays.filter(field => !Array.isArray(value[field]));
  if (missing.length > 0) {
    return failure("INVALID_SCHEMA", `子图定义缺少数组字段 ${missing.join("、")}（路径 ${missing.map(field => `subgraphDefinitions[0].${field}`).join("、")}）。`);
  }
  if (value.schemaVersion === "0.1.0" && !isRecord(value.output)) {
    return failure("INVALID_SCHEMA", "0.1.0 子图定义缺少 output 端点。");
  }
  if (value.symbolValue !== undefined) return failure("INVALID_SCHEMA", "子图定义包含不支持的字段。");
  const candidate = value as unknown as SubgraphDefinition;
  let validation: Result<void>;
  try {
    validation = validateSubgraphDocument(
      temporaryDocument(context.graph, [...context.existing, candidate]),
      context.modules,
    );
  } catch (error) {
    return failure("INVALID_SCHEMA", `子图定义无法解析：${error instanceof Error ? error.message : "unreadable"}。`);
  }
  if (!validation.ok) return { ok: false, error: validation.error };
  return { ok: true, value: clone(candidate) };
}

/** Definition-local sample slots whose content id the session cannot resolve. */
export function missingDefinitionSampleAssets(
  definitions: readonly SubgraphDefinition[],
  lookup: (assetId: string) => SampleAsset | undefined,
): readonly { readonly definitionId: string; readonly definitionVersion: string; readonly localNodeId: string; readonly assetId: string }[] {
  const missing: { definitionId: string; definitionVersion: string; localNodeId: string; assetId: string }[] = [];
  for (const definition of definitions) {
    for (const sample of samplesOf(definition)) {
      if (sample.assetId === undefined) continue;
      if (lookup(sample.assetId) !== undefined) continue;
      missing.push({
        definitionId: definition.id, definitionVersion: definition.version,
        localNodeId: sample.localNodeId, assetId: sample.assetId,
      });
    }
  }
  return missing;
}

/** Content ids of the definitions referenced transitively from one definition. */
export function definitionSampleAssetIds(
  definitions: readonly SubgraphDefinition[], root: { readonly id: string; readonly version: string },
): readonly string[] {
  const closure = definitionDependencyClosure(definitions, root.id, root.version);
  const keys = new Set([definitionKey(root), ...closure.map(ref => definitionKey(ref))]);
  const ids: string[] = [];
  for (const definition of definitions) {
    if (!keys.has(definitionKey(definition))) continue;
    for (const sample of samplesOf(definition)) {
      if (sample.assetId !== undefined && !ids.includes(sample.assetId)) ids.push(sample.assetId);
    }
  }
  return ids;
}

export function applyDefinitionEdits(
  definition: SubgraphDefinition,
  edits: readonly SubgraphDefinitionEdit[],
  modules: readonly NodeDefinition[],
  catalog: readonly SubgraphDefinition[],
): Result<SubgraphDefinition> {
  return editSubgraphDefinition(definition, edits, modules, catalog);
}

export function catalogFacts(definitions: readonly SubgraphDefinition[]): {
  readonly facts: readonly SubgraphDefinitionFacts[];
  readonly diagnostics: readonly ProjectDiagnostic[];
} {
  const catalog = catalogDefinitionFacts(definitions);
  return { facts: catalog.facts, diagnostics: catalog.diagnostics };
}

export function dependenciesOf(definition: SubgraphDefinition): readonly VersionedDefinitionRef[] {
  return definitionFactsOf(definition).dependencies;
}

/** Direct + transitive dependencies of one definition, exact versions only. */
export function dependencyClosure(
  definitions: readonly SubgraphDefinition[], reference: VersionedDefinitionRef,
): readonly VersionedDefinitionRef[] {
  return definitionDependencyClosure(definitions, reference.id, reference.version);
}

/**
 * Reject a call that would make the catalog recursive: the target definition
 * must not (transitively) reference the definition that is being edited.
 */
export function cycleBlocker(
  definitions: readonly SubgraphDefinition[],
  source: VersionedDefinitionRef,
  target: VersionedDefinitionRef,
): string | null {
  if (source.id === target.id && source.version === target.version) {
    return `不能把定义 ${definitionKey(source)} 调用自身，会形成递归子图。`;
  }
  const closure = dependencyClosure(definitions, target);
  const hit = closure.find(ref => ref.id === source.id && ref.version === source.version);
  if (hit !== undefined) {
    const chain = [definitionKey(hit), ...closure.filter(ref => ref.id !== hit.id).map(ref => definitionKey(ref))];
    return `不能创建循环依赖：${definitionKey(target)} 依赖 ${chain.join(" → ")}，其中包含正在编辑的 ${definitionKey(source)}。`;
  }
  return null;
}

export function instanceViews(
  graph: SoundGraph, definitions: readonly SubgraphDefinition[], modules: readonly NodeDefinition[],
): readonly SubgraphInstanceView[] {
  return createSubgraphQuery(graph, definitions, modules).instances();
}

export function definitionUsageCount(
  graph: SoundGraph, definitions: readonly SubgraphDefinition[], modules: readonly NodeDefinition[],
  id: string, version?: string,
): number {
  return createSubgraphQuery(graph, definitions, modules).definitionUsage(id, version).length;
}

/** Nested references to one definition inside the catalog (other definitions). */
export function nestedReferences(
  definitions: readonly SubgraphDefinition[], id: string, version: string,
): readonly string[] {
  const refs: string[] = [];
  for (const definition of definitions) {
    if (definition.id === id && definition.version === version) continue;
    for (const dependency of dependenciesOf(definition)) {
      if (dependency.id === id && dependency.version === version) refs.push(definitionKey(definition));
    }
  }
  return refs;
}

// ---------------------------------------------------------------- wrapping ----

export interface WrapInput {
  readonly graph: SoundGraph;
  readonly selectedIds: readonly string[];
  readonly modules: readonly NodeDefinition[];
  readonly definitions: readonly SubgraphDefinition[];
  readonly sampleBindings: Readonly<Record<string, string>>;
  readonly version?: string;
  readonly id?: string;
  readonly description?: string;
}

export function wrapSelectionForEditor(input: WrapInput): Result<WrapSelectionResult> {
  return wrapSelection(input.graph, input.selectedIds, input.modules, {
    version: input.version ?? "0.1.0",
    ...(input.id === undefined ? {} : { id: input.id }),
    ...(input.description === undefined ? {} : { description: input.description }),
    definitions: input.definitions,
    sampleBindings: input.sampleBindings,
    rewriteHost: true,
  });
}

// ----------------------------------------------- internal definition editing ----

export function nextDefinitionVersion(version: string): string {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(version.trim());
  if (match === null) return `${version}.1`;
  return `${match[1]}.${match[2]}.${Number(match[3]) + 1}`;
}

/**
 * Highest existing version of one definition id in the catalog.
 *
 * "Save as new version" used to bump the version of the definition that was
 * opened; editing an older row then computed a version that already existed, the
 * document validator rejected it and the save appeared to hang. Bumping from the
 * catalog maximum always produces a free version.
 */
export function latestDefinitionVersion(
  catalog: readonly SubgraphDefinition[], id: string,
): string | null {
  let best: readonly [number, number, number] | null = null;
  let bestVersion: string | null = null;
  for (const definition of catalog) {
    if (definition.id !== id) continue;
    const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(definition.version.trim());
    if (match === null) continue;
    const triple: readonly [number, number, number] = [
      Number(match[1]), Number(match[2]), Number(match[3]),
    ];
    const newer = best === null
      || triple[0] > best[0]
      || (triple[0] === best[0] && triple[1] > best[1])
      || (triple[0] === best[0] && triple[1] === best[1] && triple[2] > best[2]);
    if (newer) {
      best = triple;
      bestVersion = definition.version;
    }
  }
  return bestVersion;
}

/** Compose the internal editing graph from one definition (no host call layer). */
export function definitionToGraph(definition: SubgraphDefinition): SoundGraph {
  const layerIds: string[] = [];
  for (const node of definition.nodes) {
    const layerId = node.layerId ?? "main";
    if (!layerIds.includes(layerId)) layerIds.push(layerId);
  }
  if (layerIds.length === 0) layerIds.push("main");
  const nodes: NodeInstance[] = definition.nodes.map(node => ({
    ...clone(node),
    layerId: node.layerId ?? "main",
  }));
  const output = definition.schemaVersion === "0.1.0"
    ? clone(definition.output)
    : (definition.outputs[0] === undefined ? null : clone(definition.outputs[0].source));
  return {
    schemaVersion: "0.2.0",
    graphId: `definition:${definition.id}@${definition.version}`,
    revision: 0,
    seed: 42,
    layers: layerIds.map(layerId => ({ id: layerId, name: layerId === "main" ? "Main" : layerId, locked: false })),
    nodes,
    connections: clone(definition.connections),
    timeline: [],
    output,
  };
}

/**
 * Write the edited internal graph back into a definition body. Sample slots come
 * from the definition editor's own bindings (local node -> content id); their
 * presence upgrades the definition to 0.3.0. Timeline events are rejected
 * because a definition cannot carry them.
 */
export function graphToDefinition(
  base: SubgraphDefinition,
  graph: SoundGraph,
  sampleSlots: Readonly<Record<string, string>>,
): Result<SubgraphDefinition> {
  if (graph.timeline.length > 0) {
    return failure("UNSUPPORTED_CAPABILITY", "定义内部不能包含工程时间线事件；请先在主图使用事件，再封装为子图。");
  }
  const slotEntries = Object.entries(sampleSlots).filter(([, assetId]) => assetId !== "");
  const nodes: NodeInstance[] = graph.nodes.map(node => ({ ...clone(node), layerId: "main" }));
  const connections = clone(graph.connections) as Connection[];
  if (base.schemaVersion === "0.1.0") {
    const output = graph.output ?? base.output;
    const updated: SubgraphDefinition = {
      ...clone(base),
      nodes,
      connections,
      output: clone(output),
    };
    return { ok: true, value: updated };
  }
  const outputs = base.outputs.map((port, index) => (
    index === 0 && graph.output !== null ? { ...clone(port), source: clone(graph.output) } : clone(port)
  ));
  const schemaVersion = slotEntries.length > 0
    ? "0.3.0"
    : (base.schemaVersion === "0.3.0" && samplesOf(base).length === 0 ? "0.2.0" : base.schemaVersion);
  const body = {
    ...clone(base),
    schemaVersion,
    nodes,
    connections: connections.map(connection => ({ ...connection })),
    outputs,
    ...(slotEntries.length > 0
      ? { samples: slotEntries.map(([localNodeId, assetId]) => ({ localNodeId, assetId })) }
      : {}),
  } as SubgraphDefinition;
  if (slotEntries.length === 0) delete (body as { samples?: unknown }).samples;
  return { ok: true, value: body };
}

/** Local sample-player node bindings for the internal editing view. */
export function definitionSampleBindings(
  definition: SubgraphDefinition, definitionAssets: ReadonlyMap<string, SampleAsset>,
): Map<string, SampleAsset> {
  const bindings = new Map<string, SampleAsset>();
  for (const sample of samplesOf(definition)) {
    if (sample.assetId === undefined) continue;
    const asset = definitionAssets.get(sample.assetId);
    if (asset !== undefined) bindings.set(sample.localNodeId, asset);
  }
  return bindings;
}

/** Definition samples -> content ids, from one internal editing binding map. */
export function definitionSampleSlots(
  graph: SoundGraph, bindingForNode: (nodeId: string) => SampleAsset | undefined,
): Record<string, string> {
  const slots: Record<string, string> = {};
  for (const node of graph.nodes) {
    if (node.moduleId !== "anae.sample-player") continue;
    const asset = bindingForNode(node.id);
    if (asset !== undefined) slots[node.id] = asset.assetId;
  }
  return slots;
}

/**
 * Save one internally edited definition as a new version plus the explicit
 * call-upgrade operations. The old version stays in the catalog so instances
 * that are not upgraded keep resolving.
 */
export function saveEditedDefinition(input: {
  readonly base: SubgraphDefinition;
  readonly internalGraph: SoundGraph;
  readonly sampleSlots: Readonly<Record<string, string>>;
  readonly mainGraph: SoundGraph;
  readonly catalog: readonly SubgraphDefinition[];
  readonly modules: readonly NodeDefinition[];
  readonly callNodeIds?: readonly string[];
}): Result<{
  readonly edited: SubgraphDefinition;
  readonly nextDefinition: SubgraphDefinition;
  readonly nextCatalog: readonly SubgraphDefinition[];
  readonly plan: SubgraphUpgradePlan;
}> {
  const edited = graphToDefinition(input.base, input.internalGraph, input.sampleSlots);
  if (!edited.ok) return edited;
  const baseVersion = latestDefinitionVersion(input.catalog, input.base.id)
    ?? input.base.version;
  const nextVersion = nextDefinitionVersion(baseVersion);
  // SDK gap workaround: copySubgraphDefinition() validates in isolation and so
  // rejects nested calls. Build the new version here and validate it against the
  // whole catalog through the public document validator instead.
  const nextDefinition = {
    ...(JSON.parse(JSON.stringify(edited.value)) as SubgraphDefinition),
    version: nextVersion,
  } as SubgraphDefinition;
  if (nextDefinition.id === input.base.id && nextVersion === input.base.version) {
    return failure("INVALID_GRAPH", "保存定义需要新版本，但版本号没有变化。");
  }
  const nextCatalog = [...input.catalog, nextDefinition];
  const validation = validateSubgraphDocument(
    temporaryDocument(input.mainGraph, nextCatalog),
    input.modules,
  );
  if (!validation.ok) return { ok: false, error: validation.error };
  const plan = planDefinitionUpgrade(
    input.mainGraph, nextCatalog, input.modules, nextDefinition,
    input.callNodeIds === undefined ? {} : { callNodeIds: input.callNodeIds },
  );
  if (!plan.ok) return plan;
  return {
    ok: true,
    value: { edited: edited.value, nextDefinition, nextCatalog, plan: plan.value },
  };
}

/** Refuse definition deletion while host instances or nested calls still use it. */
export function definitionDeleteBlocker(
  graph: SoundGraph, definitions: readonly SubgraphDefinition[], modules: readonly NodeDefinition[],
  id: string, version: string,
): string | null {
  const usages = createSubgraphQuery(graph, definitions, modules).definitionUsage(id, version);
  if (usages.length > 0) {
    return `定义 ${id}@${version} 仍被 ${usages.length} 个实例使用（${usages.map(usage => usage.callNodeId).join("、")}），先删除或升级这些实例。`;
  }
  const nested = nestedReferences(definitions, id, version);
  if (nested.length > 0) {
    return `定义 ${id}@${version} 仍被嵌套定义 ${nested.join("、")} 引用，先移除嵌套调用。`;
  }
  return null;
}

// ------------------------------------------------------------------ layout ----

/** Deterministic grid for definitions whose layout is not in the session map. */
export function gridLayout(graph: SoundGraph, perRow = 4): ProjectLayout {
  const layout: Record<string, Point> = {};
  let index = 0;
  for (const node of graph.nodes) {
    const column = index % perRow;
    const row = Math.floor(index / perRow);
    layout[node.id] = { x: 40 + column * 180, y: 60 + row * 150 };
    index += 1;
  }
  if (graph.output !== null) {
    const column = index % perRow;
    const row = Math.floor(index / perRow);
    layout.$output = { x: 40 + column * 180, y: 60 + row * 150 };
  }
  return layout;
}

export function definitionLayoutKey(reference: { readonly id: string; readonly version: string }): string {
  return `${reference.id}@${reference.version}`;
}

/** Look up one session asset by content id; used by the internal sample panel. */
export function findAssetByContentId(assetId: string): SampleAsset | undefined {
  return findSampleByAssetId(assetId);
}

export type { GraphOperation, SubgraphDefinitionFacts, SubgraphDefinitionEdit };
