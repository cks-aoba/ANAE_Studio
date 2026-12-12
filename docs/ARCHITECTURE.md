# Architecture

ANAE keeps one rule: the project document is the authority, and every entry
point edits it through the same Core.

```text
ANAE Studio Web (apps/anae-editor)
        ↓ typed client (packages/anae-api-client)
FastAPI service (services/anae-api)
        ↓
Python SDK / Core (packages/anae-core/python)
        ↓
C++ native engine (packages/native-engine)
```

## Layers

**SoundGraph** is the public sound-program representation: versioned modules,
typed connections (audio/control/event), parameters, parameter envelopes,
timeline trigger events, layers, subgraph definitions and the output. The shape
is frozen in `docs/contracts/anae-0.2.0.schema.json`; subgraph definitions carry
their own `schemaVersion` (0.3.0 adds internal sample slots).

**ANAE Core** (`anae_core`) owns graph edits, validation, revisions, undo and
command receipts. An edit is one transaction: Core validates modules, ports,
parameter ranges, locks and the expected revision, then commits the whole batch
or nothing. Error codes (`INVALID_GRAPH`, `REVISION_CONFLICT`, …) are public API.

**Python SDK** (`anae_sdk`) is the host API: one `Sdk` owns the module catalogue
and the native library, one `ProjectSession` per open project, with commands,
document edits, events, rendering and save/open. `anae` is the readable authoring
facade on top of it (`with project.edit() as graph:`), including the graph ↔
Python code view.

**FastAPI service** (`services/anae-api`) exposes that session model over
`/api/anae/v1`: projects, commands, document edits, undo, graph/events reads,
render/preview, code editor endpoints and save/open. It keeps the session
authoritative: no second state store, no revision invented in the service.

**Studio** (`apps/anae-editor`) is the workbench: canvas, palette, layers,
subgraphs, materials, timeline, audio monitor, event stream and the built-in
Python SDK documentation page. It talks to the service through the typed client
and applies returned revisions/events; playback is a user-gesture action in the
browser, rendering is offline on the server.

**Native engine** (`packages/native-engine`) compiles a prepared
`anae-native-plan/1` into a miniaudio node graph and renders PCM. The render path
parses nothing, allocates nothing and takes no locks; plan swaps carry compatible
node state. The same engine builds as a Windows DLL for the Python binding, as a
WASM reactor for the browser worklet, and as offline runners.

## Invariants

- One authoritative session per opened project path; a second open reuses it.
- Commands are idempotent per `commandId`; a changed payload is rejected.
- A failed edit leaves graph, revision and events unchanged.
- Studio, HTTP and SDK see the same graph, revision, definitions, sample
  bindings, layout and rendered WAV for the same file.
- The code view refuses capabilities it cannot express (`UnsupportedCapability`)
  instead of writing code that would drop data.

## History

The first baseline was a browser-only editor: TypeScript Core plus Web Audio
rendering, with `web-audio.html` as the entry. M2-R and M2.5 moved the authority
to the Python Core, deleted Web Audio from the product path and made the native
engine the only renderer. `packages/renderer-webaudio` and `web-audio.html` remain
as behaviour references and as the frozen comparison baseline for the tolerance
matrix; neither is built or served.

See [contracts](contracts/README.md) for the frozen interfaces and
[versioning](versioning.md) for the version lines.
