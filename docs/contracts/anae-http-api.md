# ANAE HTTP API · v1 (M2.5-08, candidate)

The Studio/Agent service exposes the formal Python SDK (`anae_sdk`) over HTTP.
One process-wide `Sdk` owns the native library and the production module
catalog; every open project is exactly one `ProjectSession`. The browser and any
other client therefore see the same authoritative project state and revision
stream as the Python SDK. This document is the candidate contract added by
M2.5-08 and is submitted to Developer A for review; the JSON project/command
formats themselves are unchanged.

Base path: `/api/anae/v1`. All JSON responses are `{"ok": true, "value": ...}`
or `{"ok": false, "error": {code, message[, path]}}`; the error object is the
existing public contract object (same nine codes as `docs/contracts`). Errors map
to HTTP: `NOT_FOUND→404`, `REVISION_CONFLICT→409`, `LOCKED_SCOPE→423`,
`INVALID_SCHEMA/INVALID_GRAPH/UNKNOWN_MODULE/UNSUPPORTED_CAPABILITY→422`,
`CANCELLED→408`, `INTERNAL→500`. Unknown routes return 404 `NOT_FOUND`; unknown
methods/unsupported routes return 422 `INVALID_SCHEMA` (both in the contract
envelope). Every response is `Cache-Control: no-store`. Mutating project
responses, audio responses and project reads carry the revision headers below;
healthz/modules/list/error responses are not project reads and do not. Audio
responses additionally carry `X-ANAE-Wav-Sha256` / `X-ANAE-Frames`.

The service is single-process / one worker: the workspace lock is in-process,
one `Sdk` owns the native library and module catalog, and one `ProjectSession`
serves every request for an open project. Mutations of one session are
serialised by the service; do not scale to multiple workers without adding a
cross-process lock (out of scope for 08). Only loopback Studio origins
(`http://localhost[:port]`, `http://127.0.0.1[:port]`) are allowed by CORS for
the documented `?api=` dev path.

Revision semantics are the SDK/Core semantics: the composite revision is
`{graphId, graphRevision, definitionRevision}`. `graphRevision` is durable in
the project file; `definitionRevision` is session-local (it resets when a project
is reopened) and advances on document edits. `expectedRevision` guards
`graphRevision` only. Replayed mutations return the stored revision (body) and
the same revision headers, even after later mutations.

History semantics (M2.5-10f-02, extended by M2.5-10h): the session keeps one
ordered history for graph commands and document operations, one entry per
committed command/edit — in the Studio one user operation is exactly one
composite edit, so the history depth counts user actions. The depth is capped at
50 entries and the cap drops whole entries. Every mutation response carries
`history: {undoDepth, redoDepth}`; `undo`/`redo` accept optional expected
revisions and answer 409 `REVISION_CONFLICT` when the caller saw another
revision, without moving the history. `recordHistory: false` marks
session-initialisation writes (the Studio starter project) that must not occupy
a history step. It is only legal while the session has no history at all
(`undoDepth == 0` and `redoDepth == 0`); a non-boolean value or a baseline write
with an existing undo/redo branch is rejected with 422 `INVALID_SCHEMA` and
`path: /recordHistory`, so a stale redo can never restore an older edit over a
non-history write (M2.5-10j-02). A mutation response that never arrives leaves
the outcome unknown to the client: the safe recovery is to re-read `graph`,
`project` and `history` and adopt one consistent snapshot, not to resend the
write (M2.5-10j-01).
`POST /undo` restores the state before the newest entry and `POST /redo`
re-applies the newest undone state; both advance `graphRevision` and
`definitionRevision` monotonically, so a request written before a history move
can neither commit nor replay. Undoing voids the request ids of the undone
operations: a retried command/edit id is `INVALID_GRAPH`, a stale expected
revision is `REVISION_CONFLICT`. Any new committed command or edit clears the
redo stack. `GET /history` reports the usable depth; an empty stack answers
`NOT_FOUND`. History is in-memory and session-scoped: closing or reopening a
project starts a fresh history, and it is not written to the project file.

Event pages use the SDK envelope
`{sequence, type, revision, payload}`. Types: `project.created`, `project.opened`,
`project.diagnostics`, `session.closed`, `project.committed`, `project.saved`,
`graph.committed`, `graph.undone`, `graph.redone`, `sample.imported`, `render.started`/`render.completed`,
`preview.*`, `export.*`, `plan.exported` (the full list is in the SDK
`events.py` docstring; `analyze` uses the internal render, so it publishes
`render.*` events only). `after=N` returns events with `sequence > N` and
`lastSequence` from the same read; an empty page keeps `N`. The cursor is
in-memory and session-scoped: poll `after=lastSequence`, use `last_sequence()`
(SDK) or the page's cursor as the head, and reset to `0` after reopening a
project (the new session starts a new log).

Paths in `open`/`save`: with `ANAE_SESSIONS_DIR` set, relative paths resolve
under it and escapes are rejected; without it, relative paths resolve against the
service process working directory. `GET /projects/{sid}` includes the SDK
snapshot (graph, definitions, metadata, layout and base64-encoded sample assets),
so clients should treat it as a large read and prefer `/graph` for polling.
`preview` defaults to 0.5 s, 48 kHz, mono; `analyze` renders with the same
options internally and returns only JSON readings (no audio bytes). The public
render options are duration-based; `frames` is not an HTTP option (the response
reports the derived frame count).

## Project path identity and ownership (M2.5-08a)

Within one service process a project file is identified by its canonical path
(absolute, real-path resolved, case-normalised). `one.soundgraph.json` and
`./one.soundgraph.json` are the same file and therefore one authority.

- `POST /projects/open` is idempotent per canonical file: a second open (alias,
  another browser tab, concurrent request) returns the existing session with
  `reused: true` and the same `sessionId`; it never creates a second
  `ProjectSession`. Opening after `close` (or after the owning session saved-as
  elsewhere) creates a new session.
- `POST /projects/{sid}/save` records the written target as owned by the session.
  Saving or saving-as to a canonical path owned by a *different* open session
  returns 423 `LOCKED_SCOPE` and leaves the target and both sessions unchanged.
  Saving to the session's own path (or a new unowned path) is allowed; save-as
  transfers ownership from the previous path to the new target and releases the
  old one.
- `POST /projects/{sid}/close` releases the session's owned path, so a later
  open creates a fresh session and a fresh event log.
- Ownership is in-process and single-worker (see the deployment boundary above);
  files edited by another process are still a conflict the client must resolve by
  reopening.

Studio pages: `/` is the normal Studio homepage and serves the FastAPI/Python
canvas; `/migration.html` is an alias for the same app (kept for the earlier 08
evidence); `/web-audio.html` is the clearly named old Web Audio editor kept only
as a migration comparison.

## Endpoints

| Method · path | Body / query | Result |
| --- | --- | --- |
| `GET /healthz` | — | `{service, native:{loaded,path,sha256,buildJsonSha256,matchesBuildFingerprint,error?}, moduleCatalog:{count,sha256}, sessions[]}` |
| `GET /modules` | — | `{modules: NodeDefinition[]}` (production catalog, 28 versions) |
| `POST /projects` | `{graphId?, seed?}` | `{sessionId, revision, graphId, path:null}` |
| `POST /projects/open` | `{path}` | `{sessionId, revision, graphId, path, reused, diagnostics}` (`reused:true` = existing authority for the canonical file) |
| `GET /projects` | — | `{sessions:[{sessionId,revision,graphId,path,closed}]}` |
| `GET /projects/{sid}` | — | `{sessionId,revision,graphId,path,snapshot,diagnostics,samples}` |
| `GET /projects/{sid}/graph` | — | `{revision, graph, modules}` |
| `GET /projects/{sid}/code` | — | code editor payload `{language:"python", dialect:"anae-python/1", source, revision, modules:[...]}` |
| `POST /projects/{sid}/code/validate` | `{source}` | `{valid, dialect, sourceLength, diagnostics:[{severity,code,message,line,column,endLine,endColumn,path}]}` |
| `POST /projects/{sid}/code/complete` | `{source, offset}` | `{context:{kind,token,...}, replaceStart, replaceEnd, items:[{label,kind,detail,documentation,insertText,sortText}]}` |
| `POST /projects/{sid}/code/preview` | `{source}` | `{valid, diagnostics, revision, graphId, seed, graph, definitions, samples:[metadata], sampleBindings, layout, nodeNames, stats}` (does not mutate the session) |
| `POST /projects/{sid}/code/apply` | `{source, expectedRevision?, commandId?}` | `{revision, graph, receipt, applied:{operations}, sourceRevision}`; one atomic graph command |
| `GET /projects/{sid}/events` | `?after=N` | `{events, lastSequence, revision}` (cursor is page-based; empty page keeps `after`) |
| `POST /projects/{sid}/commands` | `{operations, commandId?, expectedRevision?, recordHistory?}` | `{revision, graph, replayed, history}` |
| `POST /projects/{sid}/edits` | `{operations, editId?, expectedGraphRevision?, expectedDefinitionRevision?, recordHistory?}` | `{revision, graph, definitions, receipt, replayed, history}` |
| `POST /projects/{sid}/undo` | `{expectedGraphRevision?, expectedDefinitionRevision?}` (optional) | `{revision, graph, receipt, history}` (restores the state before the last committed operation) |
| `POST /projects/{sid}/redo` | `{expectedGraphRevision?, expectedDefinitionRevision?}` (optional) | `{revision, graph, receipt, history}` (re-applies the last undone state; 404 `NOT_FOUND` when the redo stack is empty) |
| `GET /projects/{sid}/history` | — | `{undoDepth, redoDepth}` (usable history moves of this session) |
| `POST /projects/{sid}/save` | `{path}` | `{path, bytes, sha256, revision}` (revision actually written; 423 if owned by another open session) |
| `POST /projects/{sid}/render` | render options | **`audio/wav`** body + `X-ANAE-Wav-Sha256`, `X-ANAE-Frames` |
| `POST /projects/{sid}/render/metadata` | render options | JSON projection: revision, revisionAfter, frames, sampleRate, channels, wavBytes, wavSha256, stats, renderAllocations |
| `POST /projects/{sid}/preview` | `{durationSeconds?, sampleRate?, channels?}` | **`audio/wav`** (unscaled; playback volume is the browser host's job) |
| `POST /projects/{sid}/analyze` | render options | JSON: revision, frames, peak, rms, frequencyEstimateHz, wavSha256, renderAllocations |
| `GET /projects/{sid}/download` | `?durationSeconds&sampleRate&channels` | `audio/wav` with `Content-Disposition` |
| `POST /projects/{sid}/close` | — | `{sessionId, closed}` (releases the owned path) |

`metadata.set` 操作除 `layout`、`nodeNames`、`sampleBindings` 外还接受可选的
`definitionLayouts`（M2.5-10d）：省略时保持现值，提供时整体替换并校验键为目录中的 `id@version`、
局部节点属于该定义、坐标为有限 `{x,y}`；失败返回 `INVALID_SCHEMA` 且整笔事务不生效，成功只推进
`definitionRevision`。提案见 [m2-5-10d-definition-layouts.md](../development/proposals/m2-5-10d-definition-layouts.md)。

Render options: `durationSeconds` (default 1.0; frame count chosen by plan
exporter), `sampleRate` (48000), `blockFrames` (128), `channels` (1 or 2),
`seed`, `expectedRevision` (guards `graphRevision` only; a render that overlaps
an edit renders its captured snapshot and reports it, while `revisionAfter` shows
the newer revision; a stale `expectedRevision` returns 409 and publishes no render
event). Input bounds: `durationSeconds` in (0, 600] for render/download and
(0, 60] for preview, `sampleRate` in [8000, 192000], `blockFrames` in [1, 8192];
unknown render options and `frames` are 422 `INVALID_SCHEMA`.

Every JSON response is `{"ok": true, "value": ...}` or `{"ok": false, "error": ...}`
including malformed request bodies (a non-object JSON body returns the contract
error envelope, not FastAPI's native `detail`). WAV responses carry
`Cache-Control: no-store`, the revision headers, `X-ANAE-Wav-Sha256` and
`X-ANAE-Frames` (the render frame count).

## Candidate HTTP additions needing Developer A review

- The `/api/anae/v1` route surface and the JSON projections above (no shared
  Schema/TypeScript type is added; the wire `graph`/`commands`/`revision`/`error`
  shapes are the existing public contract objects).
- The revision headers `X-ANAE-Graph-Revision` / `X-ANAE-Definition-Revision` /
  `X-ANAE-Graph-Id` and `X-ANAE-Wav-Sha256` / `X-ANAE-Frames`.
- Session ids as opaque project handles; the service is single-process, one
  worker per project session (workspace lock is in-process).
- Project path identity/ownership (M2.5-08a): canonical path keys, idempotent
  `open` with `reused`, 423 `LOCKED_SCOPE` on saving to another open session's
  path, ownership transfer on save-as and release on close.
- Studio entry split (M2.5-08a): `/` serves the FastAPI/Python canvas,
  `/migration.html` is an alias for the earlier 08 evidence, `/web-audio.html` is
  the old Web Audio comparison entry.
- Preview returns unscaled WAV; the browser applies user-gesture/low-volume
  playback. No audio device is opened by the service.
- **Python code editor backend (M2.5-14 candidate)**：
  - `GET /code` returns the same deterministic view as `project.to_code()` plus
    module metadata for completion; the generated dialect is `anae-python/1`.
  - `validate` is static only (syntax, restricted authoring subset, graph.add
    module/parameter/range checks); it does not execute user code.
  - `preview` executes the candidate script in a temporary project with bounded
    user-line steps/time and materialised project assets; it returns the
    resulting visual graph/definitions/samples metadata and never mutates the
    session.
  - `apply` executes/previews the candidate, rejects document-section changes
    (subgraph definitions, samples, layout/names) for this P0, diffs the graph
    and submits **one** `graph.apply` command with optional
    `expectedRevision`/`commandId` semantics, so the canvas sees one graph
    revision.
  - This is not an OS sandbox and is not for untrusted/LLM-generated code
    execution; the Agent draft pipeline must use an isolated process with
    resource limits (M3). Only the documented authoring subset is accepted;
    arbitrary file reads through `add_sample` are restricted to the project's
    extracted `assets/<name>.wav` files.
  - Completion offsets are Python string offsets (Unicode code points); the
    Studio client converts from editor positions.

## Errors and retries

`commands`/`edits` accept the existing optional idempotency ids. Repeating the
same id and payload returns the stored result (`replayed: true` for edits; for
commands the revision and event count do not advance) and must not publish a
second event. This also holds when the optional expected-revision fields are
omitted: the service caches `(id, payload)` per session after a successful call,
so a retry does not rebuild a stale `expectedRevision`. Reusing an id with a
different payload returns 422 `INVALID_GRAPH`; undo clears the session cache, so
a command voided by undo fails again instead of replaying. A stale expected
revision returns 409 (`REVISION_CONFLICT`); a failed batch leaves the project,
revision, event cursor and files untouched.

Path-ownership conflicts are 423 `LOCKED_SCOPE`; they do not mutate the target,
the owning session or the event stream. Closing a session releases its path; a
reopen creates a new session id and event log (the old in-memory cursor is not
valid for the new session).

## Agent model provider (M3-01)

The model-provider family lives under `/api/anae/v1/agent/*` and is documented
separately in [agent-model-provider.md](agent-model-provider.md). It is not part
of the project/command contract above: it has its own error vocabulary, its own
`/settings`, `/conversations`, `/runs` and `/stats` routes, and SSE run events
frozen in [agent-execution-events.md](agent-execution-events.md). Every response
still carries `Cache-Control: no-store`, and the service remains single-process:
settings, conversations and statistics are in memory except for the
DPAPI-protected profile file.

## M3-05 多轮局部编辑接口（加性）

全部复用现有 Agent 草稿会话；详细字段、时序与样例见
[SoundEditPlan](sound-edit-plan.md) 与 [新前端对接材料](../development/m3-05-frontend-handoff.md)。

| 方法与路径 | 说明 |
| --- | --- |
| `POST /projects/{sid}/agent/route` | 响应新增 `mode: "create"\|"edit"\|null`；`action="draft"` 时服务端按 `(sid, instruction)` 记住该结论 120 秒 |
| `POST /projects/{sid}/agent/draft/tasks` | 请求新增可选 `mode`；响应新增 `mode`；失败码 `EDIT_*` |
| `GET .../agent/draft/tasks/{taskId}/events` | 新增 `edit.*` 事件（见执行事件契约 §7） |
| `POST .../agent/draft`（同步） | 请求新增可选 `mode`；`mode="edit"` 时走同一编辑管线，响应带 `mode`/`editId`/`editPlan`/`editScope`/`editDiff` |
| `GET /projects/{sid}/agent/edits` | 编辑记录列表（内存 + 已保存历史，按当前历史代际与清空墓碑过滤）；M3-05a 加性字段 `historyGeneration` |
| `GET /projects/{sid}/agent/edits/{editId}` | 新增：单条编辑记录 |
| `POST .../agent/drafts/{draftId}/apply` | 响应新增 `mode`、`editId`、`edit`；编辑草稿不改变原 SoundPlan 正文/`appliedRevision`；过期 409、重复 422 |
| `DELETE .../agent/drafts/{draftId}` | 响应新增 `mode`、`editId`、`edit`；编辑记录变 `discarded` |
| `POST .../agent/drafts/{draftId}/preview` | 请求新增可选 `side: "base"\|"candidate"`（默认 `candidate`）；响应头新增 `X-ANAE-Preview-Side`、`X-ANAE-Preview-Sample-Rate`、`X-ANAE-Preview-Channels`、`X-ANAE-Preview-Duration-Seconds`；过期 409、已非待定 422 |
| `PUT /projects/{sid}/project-history` | 请求结构不变；`bundle.edits` 为可选数组；服务端合并本项目编辑记录、给对应草稿标 `mode/editId`，并保护原计划生命周期字段（`status`/`draftId`/`appliedRevision`）不被编辑草稿覆盖；响应新增 `edits` 计数；M3-05a 起清空墓碑会丢弃客户端旧 bundle 中已清除的 edits/plans/drafts/conversations/runs，旧窗口保存不能复活 |
| `DELETE /projects/{sid}/project-history` | 响应新增 `historyGeneration`、`clearedEditIds`；清空递增历史代际并丢弃该工程身份全部窗口的内存计划/编辑（未保存工程清空同样失效内存，`removed:false`）；历史文件仍只删除本项目文件 |

模型生成参数（M3-05a）：路由/计划/编辑计划/生成统一按「服务端安全上限 > 用户 profile 设置（越界钳制并在 `model.params.clamped` 上报）> 任务默认值」解析；实际值写入计划 `model.params` 与草稿 `execution.planning.params`/`execution.generation.params`。编辑草稿响应新增 `editDisplay`（真实单位与当前值、声层、保留/共享影响）与 `modelParams`；`edit.started` 事件新增 `referenceEdit`/`editHistoryCount`。

错误与状态：`REVISION_CONFLICT` 409；`DRAFT_NOT_PENDING` 422；`EDIT_CLARIFICATION`、
`EDIT_LOCKED`、`EDIT_SCOPE_VIOLATION`、`EDIT_CANDIDATE_UNRENDERABLE`、
`EDIT_SHARED_IMPACT_*` 等在任务流中以 `draft.failed.error.code` 返回，同步路由返回 422
（`EDIT_LOCKED`/`EDIT_UNSUPPORTED_VERSION` 等按 `STATUS` 映射）。跨工程访问其它会话的
`draftId`/`editId` 返回 404；`draft`/`edit` 记录始终绑定 `sessionId`。

## M3-05b 真实模型与错误反馈（加性）

- Agent 结构化阶段默认关闭思考、按 preset 使用 JSON 模式、按阶段设置 maxTokens/超时；字段与默认值见 [agent-model-provider.md](agent-model-provider.md) §2.1。
- 新增 Provider 错误码 `EMPTY_CONTENT`（502，可重试，`detail` 仅脱敏事实）；等待响应超时为 `READ_TIMEOUT`（504），不再误报 `CONNECT_TIMEOUT`。
- 草稿任务事件新增 `plan.repair.started`、`plan.repaired`、`plan.failed`；`model.completed` 新增 `finishReason`、`reasoningChars`（仅计数）。计划阶段最多 2 次调用（首轮 + 1 次自动修复），修复后仍完整校验；失败不写工程。字段与顺序见 [agent-execution-events.md](agent-execution-events.md) §5.3.1。
- 草稿失败响应/终态事件的 `error` 可带 `detail`（脱敏），并区分 `PLAN_EMPTY_CONTENT`、`PLAN_JSON_MISSING`、`PLAN_JSON_INVALID`、`PLAN_NOT_OBJECT`、`PLAN_WRONG_KIND`、`PLAN_INVALID`、`EDIT_PLAN_*`、`DRAFT_VALIDATION_FAILED`、`DRAFT_REPAIR_BUDGET_EXHAUSTED` 等代码；`retryable` 供 UI 决定操作，不改变既有 HTTP 状态映射。
- 计划/编辑计划/草稿的 `model.params` 增加 `thinking`、`thinkingSource`、`timeoutMs`、`timeoutSource`、`jsonMode`；`maxTokensSource` 可为 `default-thinking`（加性字段，旧响应仍合法）。

### Draft preview duration

POST /api/anae/v1/projects/{sid}/agent/drafts/{draftId}/preview accepts a finite durationSeconds in (0, 60], default 1. Studio requests the declared duration or procedural preview length, with a 3 s fallback. The same duration applies to base and candidate. Audio uploads retain their own shorter limit.
