import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import type { NodeDefinition, SoundGraph } from '../../packages/contracts/src/index.ts';
import type { SubgraphDefinition } from '../../packages/soundgraph/src/index.ts';
import { baseNodeDefinitions } from '../../apps/anae-editor/src/engine.ts';
import {
  cycleBlocker, definitionDeleteBlocker, definitionSampleSlots, definitionToGraph, dependenciesOf, documentForSave,
  graphToDefinition, importDefinitionValue, latestDefinitionVersion, missingDefinitionSampleAssets,
  nextDefinitionVersion, openV4ProjectText, saveEditedDefinition, serializeProjectForSave,
  wrapSelectionForEditor,
} from '../../apps/anae-editor/src/subgraph-adapter.ts';
import type { SampleAsset } from '../../apps/anae-editor/src/samples.ts';

const modules: readonly NodeDefinition[] = baseNodeDefinitions();

const fixtureDefinition = (): SubgraphDefinition => JSON.parse(readFileSync(
  new URL('../fixtures/handoff/definition-220.subgraph.json', import.meta.url), 'utf8',
)) as SubgraphDefinition;

/** The same body in the current editable port model (needed for slot editing). */
function modernDefinition(): SubgraphDefinition {
  const base = fixtureDefinition();
  if (base.schemaVersion !== '0.1.0') return base;
  return {
    schemaVersion: '0.2.0',
    id: base.id,
    version: base.version,
    description: base.description,
    inputs: [],
    outputs: base.outputs.map(port => ({ id: port.id, kind: port.kind, source: base.output })),
    parameters: base.parameters,
    nodes: base.nodes,
    connections: base.connections,
  } as unknown as SubgraphDefinition;
}

/** A minimal valid 0.3.0 definition with one internal sample slot. */
function sampledDefinition(assetId: string): SubgraphDefinition {
  return {
    schemaVersion: '0.3.0',
    id: 'anae.subgraph.with-sample',
    version: '0.1.0',
    description: 'Sampled definition',
    inputs: [],
    outputs: [{ id: 'audioOut', kind: 'audio', source: { nodeId: 'hit', portId: 'audioOut' } }],
    parameters: [],
    nodes: [{ id: 'hit', moduleId: 'anae.sample-player', moduleVersion: '0.1.0', layerId: 'main', parameters: { sampleId: 1 } }],
    connections: [],
    samples: [{ localNodeId: 'hit', assetId }],
  } as unknown as SubgraphDefinition;
}

function sineGraph(): SoundGraph {
  return {
    schemaVersion: '0.2.0', graphId: 'adapter-test', revision: 0, seed: 42,
    layers: [{ id: 'main', name: 'Main', locked: false }],
    nodes: [
      { id: 'osc', moduleId: 'anae.sine', moduleVersion: '0.1.0', layerId: 'main', parameters: { frequency: 440 } },
      { id: 'gain', moduleId: 'anae.gain', moduleVersion: '0.1.0', layerId: 'main', parameters: { gain: 0.6 } },
    ],
    connections: [{ id: 'wire', from: { nodeId: 'osc', portId: 'audioOut' }, to: { nodeId: 'gain', portId: 'audioIn' } }],
    timeline: [],
    output: { nodeId: 'gain', portId: 'audioOut' },
  };
}

function asset(assetId: string, handle = 1): SampleAsset {
  return {
    handle, assetId, name: `sample-${handle}.wav`, mimeType: 'audio/wav',
    bytes: new Uint8Array([82, 73, 70, 70, 0, 0, 0, 0]).buffer,
    sampleRate: 48000, durationSeconds: 0.25, channels: [new Float32Array(16)],
  };
}

test('nextDefinitionVersion bumps the patch part and never drops the prefix', () => {
  assert.equal(nextDefinitionVersion('0.1.0'), '0.1.1');
  assert.equal(nextDefinitionVersion('2.3.9'), '2.3.10');
  assert.equal(nextDefinitionVersion('draft'), 'draft.1');
});

test('latestDefinitionVersion finds the catalog maximum so a save never reuses a version', () => {
  const definition = modernDefinition();
  const clone = (version: string): SubgraphDefinition => ({ ...definition, version });
  assert.equal(latestDefinitionVersion([clone('0.1.0')], definition.id), '0.1.0');
  assert.equal(latestDefinitionVersion(
    [clone('0.1.0'), clone('0.1.3'), clone('0.1.1')], definition.id), '0.1.3');
  assert.equal(latestDefinitionVersion(
    [clone('0.1.9'), clone('0.2.0')], definition.id), '0.2.0');
  assert.equal(latestDefinitionVersion([definition], 'anae.subgraph.other'), null);
});

test('saveEditedDefinition bumps from the newest version when an older row is edited', () => {
  const definition = modernDefinition();
  const older = { ...definition, version: '0.1.0' } as SubgraphDefinition;
  const newer = { ...definition, version: '0.1.1' } as SubgraphDefinition;
  const hostGraph: SoundGraph = {
    ...sineGraph(),
    nodes: [
      ...sineGraph().nodes,
      { id: 'call', moduleId: definition.id, moduleVersion: '0.1.0', layerId: 'main', parameters: {} },
    ],
    output: { nodeId: 'call', portId: 'audioOut' },
  };
  const saved = saveEditedDefinition({
    base: older,
    internalGraph: definitionToGraph(older),
    sampleSlots: {},
    mainGraph: hostGraph,
    catalog: [older, newer],
    modules,
  });
  assert.equal(saved.ok, true, saved.ok ? '' : saved.error.message);
  if (!saved.ok) return;
  assert.equal(saved.value.nextDefinition.version, '0.1.2');
  assert.equal(saved.value.edited.version, '0.1.0');
});

test('importDefinitionValue accepts a reviewed 0.1.0 definition and its located failures', () => {
  const graph = sineGraph();
  const definition = fixtureDefinition();
  const accepted = importDefinitionValue(definition, { graph, existing: [], modules });
  assert.equal(accepted.ok, true, accepted.ok ? '' : accepted.error.message);
  const duplicate = importDefinitionValue(definition, { graph, existing: [definition], modules });
  assert.equal(duplicate.ok, false);
  if (!duplicate.ok) assert.match(duplicate.error.message, /已存在/);
  const malformed = importDefinitionValue({ id: 'anae.subgraph.bad', version: '0.1.0', nodes: [null] }, { graph, existing: [], modules });
  assert.equal(malformed.ok, false);
});

test('wrapSelectionForEditor returns a call instance and rewrites the host graph', () => {
  const graph = sineGraph();
  const wrapped = wrapSelectionForEditor({
    graph, selectedIds: ['osc', 'gain'], modules, definitions: [], sampleBindings: {},
  });
  assert.equal(wrapped.ok, true, wrapped.ok ? '' : wrapped.error.message);
  if (!wrapped.ok) return;
  assert.equal(wrapped.value.definition.schemaVersion, '0.2.0');
  assert.ok(wrapped.value.definition.parameters.length >= 1);
  assert.equal(wrapped.value.hostGraph.nodes.some(node => node.id === wrapped.value.callNodeId), true);
  assert.ok(wrapped.value.operations.length > 0);
});

test('wrapping a sample player needs content identities and writes a 0.3.0 slot', () => {
  const graph: SoundGraph = {
    ...sineGraph(),
    nodes: [{ id: 'hit', moduleId: 'anae.sample-player', moduleVersion: '0.1.0', layerId: 'main', parameters: { sampleId: 1 } }],
    connections: [],
    output: { nodeId: 'hit', portId: 'audioOut' },
  };
  const contentId = 'a'.repeat(64);
  const missing = wrapSelectionForEditor({ graph, selectedIds: ['hit'], modules, definitions: [], sampleBindings: {} });
  assert.equal(missing.ok, false);
  const wrapped = wrapSelectionForEditor({
    graph, selectedIds: ['hit'], modules, definitions: [], sampleBindings: { hit: contentId },
  });
  assert.equal(wrapped.ok, true, wrapped.ok ? '' : wrapped.error.message);
  if (!wrapped.ok) return;
  assert.equal(wrapped.value.definition.schemaVersion, '0.3.0');
  assert.deepEqual((wrapped.value.definition as { samples?: readonly { localNodeId: string; assetId?: string }[] }).samples?.map(sample => [sample.localNodeId, sample.assetId]), [['hit', contentId]]);
});

test('definitionToGraph and graphToDefinition round-trip ports, nodes and sample slots', () => {
  const definition = modernDefinition();
  const graph = definitionToGraph(definition);
  assert.equal(graph.graphId, `definition:${definition.id}@${definition.version}`);
  assert.equal(graph.nodes.length, definition.nodes.length);
  const slots = { fm: 'b'.repeat(64) };
  const written = graphToDefinition(definition, graph, slots);
  assert.equal(written.ok, true, written.ok ? '' : written.error.message);
  if (!written.ok) return;
  assert.equal(written.value.schemaVersion, '0.3.0');
  const slotList = (written.value as { samples?: readonly { localNodeId: string; assetId?: string }[] }).samples ?? [];
  assert.deepEqual(slotList.map(sample => [sample.localNodeId, sample.assetId]), [['fm', 'b'.repeat(64)]]);
  assert.deepEqual(written.value.connections, definition.connections);
  // A definition cannot carry host timeline events.
  const withTimeline: SoundGraph = { ...graph, timeline: [{ id: 'e1', type: 'trigger', timeSeconds: 1, target: { nodeId: 'fm', portId: 'audioOut' } }] };
  assert.equal(graphToDefinition(definition, withTimeline, {}).ok, false);
});

test('definitionSampleSlots maps internal sample nodes to content identities', () => {
  const graph: SoundGraph = {
    ...sineGraph(),
    nodes: [
      { id: 'hit', moduleId: 'anae.sample-player', moduleVersion: '0.2.0', layerId: 'main', parameters: { sampleId: 1 } },
      { id: 'kept', moduleId: 'anae.sine', moduleVersion: '0.1.0', layerId: 'main', parameters: { frequency: 440 } },
    ],
  };
  const contentId = 'c'.repeat(64);
  const slots = definitionSampleSlots(graph, nodeId => nodeId === 'hit' ? asset(contentId) : undefined);
  assert.deepEqual(slots, { hit: contentId });
});

test('cycleBlocker rejects self-reference and transitive recursion only', () => {
  const base = fixtureDefinition();
  const outer: SubgraphDefinition = {
    ...JSON.parse(JSON.stringify(base)) as SubgraphDefinition,
    id: 'anae.subgraph.outer',
    nodes: [{ id: 'inner', moduleId: base.id, moduleVersion: base.version, layerId: 'main', parameters: {} }],
    connections: [],
    ...(base.schemaVersion === '0.1.0' ? { output: { nodeId: 'inner', portId: 'audioOut' }, outputs: [{ id: 'audioOut', kind: 'audio' }] } : {}),
  } as SubgraphDefinition;
  assert.match(cycleBlocker([base, outer], { id: base.id, version: base.version }, { id: base.id, version: base.version }) ?? '', /自身/);
  assert.match(cycleBlocker([base, outer], { id: base.id, version: base.version }, { id: outer.id, version: outer.version }) ?? '', /循环/);
  assert.equal(cycleBlocker([base, outer], { id: outer.id, version: outer.version }, { id: base.id, version: base.version }), null);
  assert.deepEqual(dependenciesOf(outer).map(dependency => dependency.id), [base.id]);
});

test('missingDefinitionSampleAssets and definitionDeleteBlocker name the exact blocker', () => {
  const contentId = 'd'.repeat(64);
  const definition: SubgraphDefinition = {
    ...fixtureDefinition(), id: 'anae.subgraph.with-sample', schemaVersion: '0.3.0',
    samples: [{ localNodeId: 'hit', assetId: contentId }],
  } as SubgraphDefinition;
  const missing = missingDefinitionSampleAssets([definition], () => undefined);
  assert.deepEqual(missing, [{ definitionId: definition.id, definitionVersion: definition.version, localNodeId: 'hit', assetId: contentId }]);
  assert.deepEqual(missingDefinitionSampleAssets([definition], () => asset(contentId)), []);

  const graph = sineGraph();
  const callGraph: SoundGraph = {
    ...graph,
    nodes: [...graph.nodes, { id: 'call', moduleId: definition.id, moduleVersion: definition.version, layerId: 'main', parameters: { frequency: 220, ratio: 2 } }],
  };
  assert.match(definitionDeleteBlocker(callGraph, [definition], [...modules, ...[]], definition.id, definition.version) ?? '', /实例/);
  assert.equal(definitionDeleteBlocker(graph, [definition], modules, definition.id, definition.version), null);
});

test('serializeProjectForSave embeds referenced material and rejects missing content', () => {
  const contentId = 'e'.repeat(64);
  const definition = sampledDefinition(contentId);
  const state = {
    graph: sineGraph(),
    definitions: [definition],
    layout: { osc: { x: 10, y: 20 } },
    nodeNames: { osc: '正弦' },
    sampleBindings: { },
    lookupAsset: (assetId: string) => assetId === contentId ? asset(contentId) : undefined,
  };
  const serialized = serializeProjectForSave(state, modules);
  assert.equal(serialized.ok, true, serialized.ok ? '' : `${serialized.error.code}: ${serialized.error.message}`);
  if (!serialized.ok) return;
  const project = JSON.parse(serialized.value) as { fileVersion: number; assets: readonly { assetId: string }[]; subgraphDefinitions: readonly unknown[] };
  assert.equal(project.fileVersion, 4);
  assert.deepEqual(project.assets.map(item => item.assetId), [contentId]);
  assert.equal(project.subgraphDefinitions.length, 1);

  const missing = serializeProjectForSave({ ...state, lookupAsset: () => undefined }, modules);
  assert.equal(missing.ok, false);
  if (!missing.ok) assert.match(missing.error.message, /素材/);

  const document = documentForSave(state);
  assert.equal(document.ok, true);
  if (document.ok) assert.equal(document.value.document.assets?.length, 1);
});
test('M2-R-10a: definition layouts go through the public v4 field and round-trip', async () => {
  const definition = modernDefinition();
  const definitionLayouts = {
    [`${definition.id}@${definition.version}`]: {
      fm: { x: 220, y: 60 },
      amp: { x: 360, y: 100 },
    },
  };
  const baseState = {
    graph: sineGraph(),
    definitions: [definition],
    layout: { osc: { x: 10, y: 20 } },
    nodeNames: {},
    sampleBindings: {},
    lookupAsset: () => undefined,
  };
  const withLayouts = serializeProjectForSave({ ...baseState, definitionLayouts }, modules);
  assert.equal(withLayouts.ok, true, withLayouts.ok ? '' : withLayouts.error.message);
  if (!withLayouts.ok) return;
  const parsed = JSON.parse(withLayouts.value) as { definitionLayouts?: unknown };
  assert.deepEqual(parsed.definitionLayouts, definitionLayouts);

  const reopened = await openV4ProjectText(withLayouts.value, modules);
  assert.equal(reopened.ok, true, reopened.ok ? '' : reopened.error.message);
  if (!reopened.ok) return;
  assert.deepEqual(reopened.value.definitionLayouts, definitionLayouts);
  assert.deepEqual(reopened.value.layout, { osc: { x: 10, y: 20 } });

  const withoutLayouts = serializeProjectForSave(baseState, modules);
  assert.equal(withoutLayouts.ok, true);
  if (!withoutLayouts.ok) return;
  assert.equal(Object.prototype.hasOwnProperty.call(JSON.parse(withoutLayouts.value), 'definitionLayouts'), false);
  const reopenedEmpty = await openV4ProjectText(withoutLayouts.value, modules);
  assert.equal(reopenedEmpty.ok, true);
  if (reopenedEmpty.ok) assert.deepEqual(reopenedEmpty.value.definitionLayouts, {});
});

test('M2-R-10a: a file with a malformed definition layout is rejected with a located error', async () => {
  const definition = modernDefinition();
  const state = {
    graph: sineGraph(),
    definitions: [definition],
    layout: {},
    nodeNames: {},
    sampleBindings: {},
    lookupAsset: () => undefined,
  };
  const serialized = serializeProjectForSave(state, modules);
  assert.equal(serialized.ok, true);
  if (!serialized.ok) return;
  const project = JSON.parse(serialized.value) as Record<string, unknown>;
  project.definitionLayouts = { 'not-a-definition-key': { fm: { x: 1, y: 2 } } };
  const rejected = await openV4ProjectText(JSON.stringify(project), modules);
  assert.equal(rejected.ok, false);
  if (!rejected.ok) assert.match(`${rejected.error.path ?? ''} ${rejected.error.message}`, /definitionLayouts/);
});