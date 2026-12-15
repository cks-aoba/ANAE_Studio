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

**Model provider** (`services/anae-api/anae_agent`, M3-01) is the only code that
holds a model credential. It owns provider adapters (OpenAI-compatible cloud and
local services, plus an explicit mock test mode), the BYOK profile store
(Windows DPAPI; other platforms session-only), conversations and runs, the
ordered execution event stream over SSE, cancellation and usage statistics. The
Studio reaches it through `/api/anae/v1/agent/*`; contracts are
[agent-model-provider](contracts/agent-model-provider.md) and
[agent-execution-events](contracts/agent-execution-events.md). The retired
TypeScript agent prototype (`services/agent-runtime`, `services/api`) stays as a
historical reference and does not serve the product entry.

**Script execution** (`services/anae-api/anae_agent/sandbox.py` + `execution.py`, M3-03) runs the
trusted SDK runner in a separate low-privilege Windows process (AppContainer lowbox token when
verified, Job Object limits, no network/file/spawn access in the strong mode), then revalidates
the candidate document with the host SDK before it can become a draft. Contracts:
[agent-script-execution](contracts/agent-script-execution.md) and
[ADR 0012](adr/0012-agent-script-execution.md).

**Sound planning** (`services/anae-api/anae_agent/soundplan.py` + `planning.py`, M3-04) sits
between the intent router and SDK programming: the model authors a versioned SoundPlan (acoustic
targets, logical layers, time behaviour, dynamic controls and the candidate nodes that realise
them), the host validates it against the live catalog, graph, locks and budget, and only a
validated plan becomes the input of the operation-generation prompt. After the isolated build the
host checks the *real* candidate graph against the plan layer by layer and records
`implemented`/`partial`/`missing`/`unsupported`. A plan is a proposal bound to one base revision:
it never renders, never enters `.soundgraph`, and never becomes a second source of truth — the
project document stays authoritative, and the capability matrix (`support`) is written by the host
so a plan cannot claim a control binding the SDK does not have. Contracts:
[sound-plan](contracts/sound-plan.md), [ADR 0013](adr/0013-sound-plan-driven-authoring.md).

**Iterative editing** (`services/anae-api/anae_agent/editplan.py` + the edit branch of
`app.py`, M3-05) keeps the SoundGraph as the only source of truth for a local edit. The model
authors a versioned SoundEditPlan (intent, targets, preserve constraints, shared-structure impact,
expected changes); the host validates it against the live graph, catalog, locks and the applied
SoundPlan (used only as a targeting hint; its mapping is re-evaluated live), then lets the model
propose restricted incremental operations (including `node.remove`/`connection.remove` in edit mode
only). After the isolated build the host compares the *real* candidate graph with the *real* current
graph (semantic diff: module, parameter values, envelope points, connection endpoints, output,
timeline), rejects any undeclared or preserve-breaking change, probes a throw-away render so a
draft is actually auditionable, and routes a failed check through the same one-repair budget. The
original SoundPlan body and `appliedRevision` stay immutable; its mapping is re-evaluated against
the edited graph and the edit record (`edits[]`) stores intent, plan, revisions, diff, preserve and
shared-impact verdicts. Contracts: [sound-edit-plan](contracts/sound-edit-plan.md),
[ADR 0014](adr/0014-iterative-local-editing.md).

**History isolation and reference resolution** (M3-05a, `app.py` + `editplan.py`): every project
identity (canonical path, or a session-scoped key while unsaved) owns a history *generation* and a
bounded set of cleared record ids. An explicit clear captures the disk bundle and live records,
deletes the file, bumps the generation, drops every window's in-memory plans/edits and tombstones the
ids, so a stale bundle write, a late task started before the clear, a reopen or a restart cannot
resurrect cleared history; tasks capture the generation at start and refused records are never
stored. Display history (`GET /agent/edits`) stays complete, but the model only ever receives one
*reference edit* chosen by `select_reference_edit`: applied, same conversation, applied revision not
ahead of the graph, targets still present, and `state=applied|modified` from re-checking the recorded
after-values against the live graph. Model generation parameters share one precedence chain
(`model_params.py`): server safety bounds > explicit profile settings (clamped and reported) > task
defaults; the effective values are recorded as `model.params` in plans and execution summaries.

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
