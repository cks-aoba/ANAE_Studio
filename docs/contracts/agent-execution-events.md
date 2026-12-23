# ANAE Agent Execution Events · `anae-agent/1`

Status: candidate contract submitted by M3-01 (Programmer self-test complete,
awaiting Tech Leader review). The transport is HTTP SSE
(`GET /api/anae/v1/agent/runs/{runId}/events?after=<sequence>`); the envelope is
transport-neutral so a future transport can carry the same events.

This contract has two layers:

1. **M3-01 events** — emitted today by the real model chat.
2. **Reserved authoring/render events** — frozen names and semantics for
   M3-02..M3-11, not emitted in M3-01. The Studio aura only reacts to layer 1
   today; the reserved layer exists so later work does not invent a second
   vocabulary.

## 1. Envelope

Every event is one JSON object:

```json
{
  "eventId": "run-1a2b:3",
  "runId": "run-1a2b",
  "conversationId": "conv-9c8d",
  "sequence": 3,
  "timestamp": "2026-12-13T10:00:00Z",
  "type": "model.delta",
  "payload": { "text": "Hel" }
}
```

| Field | Rule |
| --- | --- |
| `eventId` | Unique per event; `"<runId>:<sequence>"` |
| `runId` | Unique id of one execution; all events of a run share it |
| `conversationId` | Conversation the run belongs to |
| `sequence` | Starts at 1 and strictly increases within a run |
| `timestamp` | UTC ISO-8601 seconds |
| `type` | One of the frozen names below |
| `payload` | Type-specific; unknown fields must be ignored by readers |

Rules:

- events of one run are append-only and never renumbered;
- no event may be appended after a terminal event;
- servers may drop nothing silently: a client that resumes with `after=N`
  receives every event with `sequence > N`, in order;
- a client following a run **must** ignore events whose `runId` differs and
  must ignore non-increasing `sequence` values (duplicates, late frames after
  reconnect). This is what prevents an old run from polluting a new
  conversation;
- `payload.partialText` on terminal cancellation/failure is informational; the
  authoritative partial answer is the persisted assistant message.

## 2. M3-01 events

| Type | When | Payload |
| --- | --- | --- |
| `agent.started` | Run accepted, before provider I/O | `{conversationId, providerId, kind, profileId, model, mock}` |
| `model.requested` | Request handed to the adapter | `{providerId, kind, model, messageCount, context:{messages,characters,trimmedMessages,historyLimitMessages,historyLimitCharacters}, stream:true, parameters:{temperature?,topP?,maxOutputTokens?,thinking?}}` |
| `model.delta` | Each text fragment from the model | `{text}` |
| `model.reasoning` | Each provider-supplied thinking fragment (optional; absent when the service exposes none) | `{text}` |
| `model.usage` | Provider reported usage (0–1 per run) | `{input_tokens, output_tokens, total_tokens, reported:true, synthetic:false}` |
| `model.completed` | Provider finished normally | `{finishReason, latencyMs, firstTokenMs, usage}` |
| `agent.completed` | Turn committed | `{messageId, usage, finishReason, latencyMs}` |
| `agent.cancelled` | User stopped the run | `{reason:"user"\|"host", partialText, messageId}` |
| `agent.failed` | Run ended with a public error | `{error:{code,message,retryable,detail?}, messageId, partialText}` |

Terminal events: `agent.completed`, `agent.cancelled`, `agent.failed`. Exactly
one per run.

Typical order:

```
agent.started → model.requested → [model.reasoning*] → model.delta* → [model.usage] →
model.completed → agent.completed
```

Failure/cancel after any prefix:

```
agent.started → model.requested → model.delta* → agent.cancelled
agent.started → model.requested → agent.failed
```

`model.usage` is absent when the provider does not report it; readers must
render "unknown", not zero. A mock profile sets `synthetic: true`; UIs must
label that as a test value.

`model.reasoning` is not chat content. Readers render it in a separate
collapsible block labelled as model-provided thinking and never append it to
the assistant answer. The persisted assistant message carries the same text in
its `reasoning` field.

## 3. Lifecycle mapping (Studio running light)

| Event | Studio state |
| --- | --- |
| `agent.started` | aura `activating` → running |
| `model.requested` / first `model.delta` | aura `working`, streaming text |
| last delta / `agent.completed` | aura returns to idle, reply committed |
| `agent.cancelled` | aura exits immediately; partial answer shown as stopped |
| `agent.failed` | aura exits; error surfaced; conversation usable again |

The aura is never driven by a timer. If the SSE connection dies before a
terminal event, the client must mark the run failed (`STREAM_INTERRUPTED`) and
leave running state; a run cannot remain "working" forever.

## 4. Reserved authoring events (not emitted in M3-01)

These names and payload intents are frozen for M3-02..M3-11. They describe
**real host operations only**; a model statement alone never produces one.

| Type | Payload intent |
| --- | --- |
| `plan.created` | `{planId, summary, layers[], durationSeconds?}` — a host-validated plan |
| `node.visited` | `{nodeId, reason}` — the agent inspected a node |
| `node.created` | `{nodeId, moduleId, moduleVersion, layerId, parameters}` |
| `node.removed` | `{nodeId}` |
| `connection.created` | `{connectionId, from:{nodeId,portId}, to:{nodeId,portId}}` |
| `connection.removed` | `{connectionId}` |
| `parameter.changed` | `{nodeId, parameterId, from, to, unit}` |
| `subgraph.created` | `{definitionId, version, nodeIds[]}` |
| `subgraph.entered` | `{definitionId, version}` |
| `render.started` | `{renderId, durationSeconds, sampleRate, channels}` |
| `render.completed` | `{renderId, frames, sampleRate, wavSha256, elapsedMs}` |
| `analysis.completed` | `{renderId, metrics:{peak,rms,spectralCentroidHz,…}}` |
| `optimization.started` | `{optimizationId, baseline, budget}` |
| `candidate.created` | `{candidateId, label, revision, renderId?}` |

Design constraints for these events (M3-02 input):

- every event corresponds to an operation that actually happened on the
  authoritative project or renderer; visualisation never invents nodes;
- playback speed is decoupled from execution speed: a viewer may merge or skip
  events, and a "skip animation" switch must exist;
- users may disable canvas auto-follow; animation must not reorder real project
  transactions;
- the final canvas always equals the authoritative project snapshot;
- a confirmed agent draft is one undoable transaction, not a replay of the
  animation.

## 5. Draft task events (M3-03, real execution stages)

Status: additive section delivered by M3-03. These events belong to the
**separate draft-task stream**, not to an `anae-agent/1` run: they have no
`eventId`/`runId`, they are never appended to a run log, and they do not appear
under `/agent/runs/*`. Their names are frozen from M3-03 on; a model statement
alone never produces one.

Transport (unchanged from M3-02): `POST /projects/{sessionId}/agent/draft/tasks`
starts a task, `GET .../agent/draft/tasks/{taskId}/events?after=<sequence>`
streams it as HTTP SSE with `data: <json>` frames and no `id:` line, and
`POST .../agent/draft/tasks/{taskId}/cancel` requests cancellation. `after=N`
returns events with `sequence > N` in order. The task store is process-local and
in memory: a restart, eviction or dropped connection can end the stream without a
terminal event. A client must then mark the draft `STREAM_INTERRUPTED`, keep the
user-visible diagnostics it already received, and never present the draft as
successful.

### 5.1 Envelope

Every task event is one JSON object:

```json
{
  "sequence": 4,
  "type": "execution.completed",
  "timestamp": "2026-12-14T10:00:00Z",
  "payload": { "stage": "execution", "label": "隔离执行完成", "attempt": 1,
               "taskId": "exec-1a2b", "resources": {"wallMs": 118} }
}
```

| Field | Rule |
| --- | --- |
| `sequence` | Starts at 1 and strictly increases within one task; append-only |
| `timestamp` | UTC ISO-8601 seconds (`...Z`), host clock, display/diagnostic only |
| `type` | One of the frozen types below |
| `payload` | Type-specific; readers ignore unknown fields |

Rules: no event after a terminal event; exactly one terminal event per task
(`draft.completed` / `draft.failed` / `draft.cancelled`); `draft.created` is
always followed by `draft.completed`; duplicate or non-increasing sequences from
a reconnecting client must be ignored. Payload `label` is a short server-authored
user-facing description; readers may localize it but must derive stage state from
`type`/`payload.stage`, never from `label` text.

### 5.2 Payload common fields

| Field | Type | Rule |
| --- | --- | --- |
| `stage` | enum | `started` / `context` / `model` / `validation` / `repair` / `execution` / `building` / `done` — the real stage the event proves |
| `label` | string | Short user-facing description authored by the host (zh-CN in the current build) |
| `attempt` | integer | 1-based model call index (`1`, at most `2`); the first attempt is 1 |
| `durationMs` | integer | Optional stage elapsed time measured by the host; never a client estimate |

### 5.3 Events

| Type | When (real host operation) | Payload beyond the common fields |
| --- | --- | --- |
| `draft.started` | Task accepted, before the project context snapshot | — |
| `context.prepared` | Real module catalog + graph + revision snapshot read | `modules` (count), `nodes` (count), `graphRevision`, `definitionRevision`, `durationMs` |
| `model.requested` | Messages handed to the provider adapter | `model` (nullable), `provider` (nullable) |
| `model.completed` | Provider returned the completion, before parsing | `model`, `provider`, `latencyMs` (nullable), `usage` (provider usage object or `null`; same counters as `model.usage` in §2, `null` = not reported and must render as unknown), `stage` (`model`), `phase` (`plan`/`generate`), `attempt` (1 or 2 for a repair call), `finishReason` (provider finish reason or `null`), `reasoningChars` (count only, never the hidden text), `durationMs` |
| `plan.repair.started` | M3-05b: one bounded automatic plan-repair call begins after a plan body/validation failure or empty provider content | `stage` (`plan`), `attempt` (2), `reason`, `detail` (sanitized length/parse fact, nullable), `finishReason`, `reasoningChars` (from the failed first call, nullable), `diagnostics[]` (host validation paths), `durationMs` |
| `plan.repaired` | M3-05b: the repair call produced a plan that passed host validation | `stage` (`plan`), `attempt` (2), `durationMs` |
| `plan.failed` | Plan parsing/validation or the plan model call failed (terminal for the plan stage) | `stage` (`plan`), `error` (`{code,message,retryable,detail?}`), `diagnostics[]`, `durationMs` |
| `validation.started` | Host parses the envelope and re-checks whitelist/parameters/ports | — |
| `validation.failed` | Validation rejected this attempt; may be followed by `repair.started` or a terminal event | `error` (`{code,message,retryable}`), `diagnostics[]`, `operations[]`, `summary`, `durationMs` |
| `repair.started` | A bounded auto-repair attempt begins (new model call) | `diagnostics[]` (the sanitized diagnostics being repaired) |
| `repair.completed` | The repair attempt produced a result (success or another failure) | `outcome` (`created`/`validation_failed`/`execution_failed`/`cancelled`/`timeout`/`limit_exceeded`/`isolation_unavailable`/`internal_error`), `diagnostics[]`, `durationMs` |
| `execution.started` | Isolated execution process started with a host-built task | `taskId`, `mode` (`"build"`), `isolation` (`{mode,verified,warnings[]}`), `limits` (`{wallSeconds,cpuSeconds,jobMemoryBytes,processMemoryBytes,activeProcesses,maxOutputBytes,maxResultBytes,maxTaskBytes}`) |
| `execution.completed` | Isolated run finished **and** host revalidation accepted the candidate | `taskId`, `isolation`, `resources` (`{wallMs,cpuMs,peakMemoryBytes,outputBytes}`), `graphRevision`, `definitionRevision`, `durationMs` |
| `execution.failed` | Isolated run failed, or host revalidation rejected its result | `taskId`, `error` (`{code,message,retryable}`), `diagnostics[]`, `isolation`, `resources` (nullable), `durationMs` |
| `draft.building` | Host builds the final draft record from the verified candidate | — |
| `draft.created` | Draft record stored (always before `draft.completed`) | `draftId`, `draft` (the full public draft record, including the additive `execution` object when present), `elapsedMs` |
| `draft.completed` | Terminal success | `draftId`, `elapsedMs` |
| `draft.failed` | Terminal failure | `error` (`{code,message,retryable}`), `diagnostics[]`, `operations[]`, `summary`, `stopReason`, `elapsedMs` |
| `draft.cancelled` | Terminal cancellation | `elapsedMs` |

Typical successful order:

```text
draft.started → context.prepared → model.requested → model.completed →
validation.started → execution.started → execution.completed → draft.building →
draft.created → draft.completed
```

One bounded repair attempt (budget default 1, hard cap 2 model calls):

```text
draft.started → context.prepared → model.requested → model.completed →
validation.started → validation.failed → repair.started → model.requested →
model.completed → validation.started → execution.started → execution.completed →
draft.building → draft.created → draft.completed
```

Failure/cancel can terminate after any prefix with exactly one of `draft.failed`
or `draft.cancelled`; when the repair budget is exhausted the host emits
`draft.failed` with `error.code = "DRAFT_REPAIR_BUDGET_EXHAUSTED"` (and does not
start another repair). `model.completed.payload.model`/`provider` may be `null`
when a mock/unknown profile did not report them; UI renders "unknown", not a
fabricated value.

### 5.3.1 Plan repair (M3-05b)

The planning stage has its own hard budget: **at most two plan calls** (the
original call plus one repair). The host still parses and validates the repaired
body; nothing is accepted on the model's word.
- M3-05b: the plan prompt includes the exact field table plus the host-computed
  catalog parameter ranges; creation `nodes`/`sharedNodes` may not reuse an
  existing graph node id (`PLAN_NODE_ID_CONFLICT`, repairable); `relations[].layerId`
  may only reference another declared logical layer (not itself, not a node id).

```text
draft.started → context.prepared → plan.started → model.requested →
model.completed → plan.repair.started → model.requested →
model.completed → plan.repaired → plan.validated → plan.created → ...
```

- Repair is triggered by a malformed/incomplete plan, a host validation failure
  (`plan.repair.started.diagnostics` carries the exact field paths), or a
  provider `EMPTY_CONTENT`/`INVALID_RESPONSE` reply. A timeout/rate-limit/
  provider error is not silently retried as a repair.
- `plan.repair.started` is emitted only when the repair call really starts;
  `plan.repaired` only after the second reply passed validation. If the repair
  still fails, `plan.failed` plus `draft.failed` carry its structured code
  (`PLAN_INVALID`, `PLAN_JSON_INVALID`, `PLAN_JSON_MISSING`, `PLAN_EMPTY_CONTENT`,
  …) and diagnostics; no plan or graph write occurs.
- The plan stage's `model.params` on the resulting plan records the call that
  produced the accepted plan (usually `stage: "plan-repair"`), while the
  draft/plan execution usage includes both plan calls. `draft.failed.error`
  may include `detail` (sanitized lengths/parse facts) and the terminal error
  is shown once in the Studio error card.
- Generation keeps its separate bounded repair (`validation.failed` →
  `repair.started` → ...); plan repair and generation repair never combine
  into more than the documented budgets.

### 5.4 UI and timing rules

- Light a stage **only** when its real event arrived: `model` on
  `model.requested`/`model.completed`, `validation` on `validation.*`,
  `repair` on `repair.*`, `execution` on `execution.*`, `building` on
  `draft.building`. A stage must never be lit from the previous stage, a timer,
  or model text.
- Use server timings where provided (`model.completed.latencyMs`,
  `execution.completed.durationMs`, `execution.completed.resources`,
  terminal `elapsedMs`). A client-side clock may be shown as a provisional
  elapsed indicator, but server values win once available.
- A model reply, `summary` or reasoning fragment is **not** evidence of
  execution success. Only `execution.completed` (host revalidation passed) plus
  `draft.created` may be presented as a generated draft; otherwise the UI shows
  the failure/cancel state and diagnostics.
- If the stream ends without a terminal event, enter `STREAM_INTERRUPTED`; keep
  the last real stage visible as interrupted (not completed) and do not offer
  apply for a draft that was never created.
- Terminal events are final: a late event with a higher sequence after a
  terminal event belongs to a broken/reused task and must be ignored.

## 6. Versioning

`anae-agent/1` covers this document and
[`agent-model-provider.md`](agent-model-provider.md). Adding an event type or
an optional payload field is compatible; renaming/removing a field or changing
the meaning of a sequence is a breaking change and bumps the generation string
reported by `GET /settings.contractVersion`. The draft-task layer in §5 is an
additive, separate envelope; adding its types/optional payload fields does not
change the `anae-agent/1` generation string, and its events must never be merged
into a run envelope.

## 7. M3-05 局部编辑任务事件（加性）

局部编辑复用 §5 的草稿任务信封（同一 `draft-task` 流，`draft.created`/`draft.failed`/
`draft.cancelled` 结束），并按真实阶段追加下列事件。全部是加性字段，旧客户端忽略未知类型
不受影响。`draft.started` 新增 `mode: "create" | "edit"`；`model.requested`/`model.completed`
的 `phase` 新增 `"edit-plan"`。

M3-05b：编辑计划阶段同样最多 2 次调用（首轮 + 1 次修复，复用 `plan-repair` 阶段参数）。
解析、校验或**纯** `EDIT_SHARED_IMPACT_UNDECLARED` 预检失败会触发 `edit.plan.repair.started`；
锁、保留、不支持版本等非修复性拒绝直接 `edit.plan.failed`，不交回模型重试。编辑提示词附带
宿主按真实连线与已应用计划计算的「共享影响提示」；修复诊断针对共享影响缺失给出必须补的
`sharedImpact` 对象。

| 事件 | 时机 | 关键载荷 |
| --- | --- | --- |
| `edit.started` | 读取实时图/计划/参考编辑后，发起编辑规划调用前（M3-05a 增 `referenceEdit{editId,state,appliedRevision,targetNodes,missingTargetNodes}` 与 `editHistoryCount`；无有效参考时 `referenceEdit:null`） | `editId`, `requestText`, `graphRevision`, `baseGraphRevision`, `nodeCount`, `hasAppliedPlan`, `appliedPlanId`, `planStale`, `hasPreviousEdit`, `planDifferences` |
| `edit.targets.located` | 编辑计划通过宿主校验后 | `editId`, `intent{summary, editType}`, `targets`（摘要）, `preserve`, `sharedImpact` |
| `edit.dependencies.checked` | 生成**之前**的锁定与共享预检 | `blocked`, `blockers[{code,target,message}]`, `affectedPlanLayers`, `affectedGraphLayers`, `otherAffectedPlanLayers`, `sharedCandidates`, `additiveSharedNodes` |
| `edit.plan.created` | 编辑计划通过校验、预检未阻断 | `editId`, `editPlan`, `summary`, `editType`, `targets`, `preserve`, `sharedImpact`, `notes` |
| `edit.plan.repair.started` | M3-05b：编辑计划解析/校验失败，或纯 `EDIT_SHARED_IMPACT_UNDECLARED` 预检阻断后，开始**唯一一次**修复调用 | `stage:"edit"`, `attempt:2`, `editId`, `reason`, `detail`（脱敏事实）, `finishReason`, `reasoningChars`, `diagnostics[]`（含 `path`、`target`、精确 `suggestion`，共享影响缺失时会列出必须补的 `sharedImpact` 对象）, `durationMs` |
| `edit.plan.repaired` | 修复后的编辑计划通过解析、校验与预检 | `stage:"edit"`, `attempt:2`, `editId`, `durationMs` |
| `edit.plan.failed` | 编辑计划解析/校验/预检失败（修复耗尽或非修复性拒绝，如锁/保留/不支持版本） | `error{code,message,retryable,detail}`, `diagnostics[]`（`EDIT_SHARED_IMPACT_UNDECLARED` 带精确应补对象；非修复项 `repairable:false`） |
| `edit.clarification` | 需要用户澄清，未写工程 | `editId`, `question`, `candidates[{kind,id,label,reason}]`, `summary`, `graphRevision`, `written:false` |
| `edit.render.checked` | 候选隔离构建成功后，宿主用一次性渲染探测候选是否可试听 | `passed`, `error{code,message}`（失败时）, `attempt` |
| `edit.diff.computed` | 候选真实构建完成、语义差异算完 | `editId`, `attempt`, `summary`（计数）, `addedNodes`, `removedNodes`, `changedParameters[{nodeId,parameterId,before,after}]`, `changedEnvelopes`, `addedConnections`, `removedConnections`, `outputChanged` |
| `edit.constraints.checked` | 授权范围、保留与共享影响核对完成 | `editId`, `attempt`, `passed`, `violations[{code,message,path,target,suggestion,repairable}]`, `preserve[{kind,id,ok,reason}]`, `sharedImpact[{nodeId,effect,declared,additive,affectsLayerIds,…}]`, `summary` |

阶段顺序（成功）：

```text
draft.started → context.prepared → edit.started
→ model.requested(edit-plan) → model.completed(edit-plan)
→ edit.targets.located → edit.dependencies.checked → edit.plan.created
→ model.requested(generate) → model.completed(generate)
→ validation.started → [validation.failed → repair.started]* → execution.started → execution.completed
→ edit.render.checked
→ edit.diff.computed → edit.constraints.checked
→ [repair.started(reason=edit_render|edit_scope) → …重试…]*
→ plan.mapping → [plan.partial]
→ draft.building → draft.created → draft.completed
```

- 失败：`draft.failed` 带 `error{code,message,diagnostics,retryable}`；`edit.clarification`
  之后为 `EDIT_CLARIFICATION`；编辑计划无效为 `EDIT_*`；候选不可试听耗尽预算为
  `EDIT_CANDIDATE_UNRENDERABLE`；越权/破坏保留耗尽预算为 `EDIT_SCOPE_VIOLATION`。
- 取消：`draft.cancelled`（与旧流程一致）。
- 事件只来自真实阶段：`edit.dependencies.checked` 之前不会有 `execution.started`；
  `plan.mapping`/`plan.partial` 是"原计划映射重新核对到编辑后候选图"的结果（`evaluatedFor:
  "edit-candidate"`），不代表重新生成了一份 SoundPlan。
- 编辑/应用/丢弃/过期：`edit.applied` 不新增事件类型——应用与丢弃通过草稿接口响应中的
  `edit` 字段与 `GET /agent/edits` 的记录状态体现（`applied`/`discarded`/`expired`）。
