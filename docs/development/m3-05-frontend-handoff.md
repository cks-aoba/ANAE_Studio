# M3-05 新前端对接材料 · 多轮局部编辑

2026-12-14 · 面向并行开发的新版 Studio 前端。本轮**没有**改动 `apps/anae-editor`；
旧 M3-04 Studio 已通过既有草稿卡/计划卡验证完整流程（见
[交付报告](m3-05-iterative-editing.md)）。本文说明新前端需要接的真实接口、类型、时序、
脱敏样例与展示建议。

权威契约：[SoundEditPlan](../contracts/sound-edit-plan.md)（`anae-sound-edit-plan/1`）、
[SoundPlan](../contracts/sound-plan.md)、[工程创作历史](../contracts/agent-project-history.md)、
[HTTP API](../contracts/anae-http-api.md)、[执行事件](../contracts/agent-execution-events.md)、
[ADR 0014](../adr/0014-iterative-local-editing.md)。

---

## 1. 接口清单

### 1.1 不变的接口（无需改动调用方式）

| 接口 | 说明 |
| --- | --- |
| `POST /api/anae/v1/projects/{sid}/agent/route` | 请求不变；**响应新增 `mode`**（见下） |
| `POST /api/anae/v1/projects/{sid}/agent/draft/tasks` | 请求/响应兼容旧客户端；**新增可选 `mode` 与响应 `mode`** |
| `GET /api/anae/v1/projects/{sid}/agent/draft/tasks/{taskId}/events` | SSE 信封不变；新增 `edit.*` 事件类型 |
| `POST /api/anae/v1/projects/{sid}/agent/draft/tasks/{taskId}/cancel` | 不变；编辑任务同样可取消 |
| `POST /api/anae/v1/projects/{sid}/agent/draft`（同步） | 兼容；**新增可选 `mode`**，`edit` 时走同一编辑管线 |
| `POST .../agent/drafts/{draftId}/apply` | 请求不变；**响应新增 `mode`/`editId`/`edit`**；过期 409、重复应用 422 |
| `DELETE .../agent/drafts/{draftId}` | 不变；**响应新增 `mode`/`editId`/`edit`** |
| `POST .../agent/drafts/{draftId}/preview` | 请求**新增可选 `side`**；响应新增 `X-ANAE-Preview-*` 头 |
| `POST /api/anae/v1/projects/{sid}/preview` | 不变；用于"当前工程"试听（编辑应用后的"改后"声音） |
| `GET /api/anae/v1/projects/{sid}/agent/plans`、`/plans/{planId}` | 不变；计划正文保持原始设计；`mapping` 随编辑更新为当前图 |
| `GET/PUT/DELETE /api/anae/v1/projects/{sid}/project-history` | 请求结构不变；`bundle.edits` 为可选新增数组；`PUT` 响应新增 `edits` 计数 |
| `POST .../commands`、`/undo`、`/redo`、`/save`、`/open` | 不变；编辑应用仍是一笔撤销事务 |

### 1.2 新增接口

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/anae/v1/projects/{sid}/agent/edits` | 列出工程的编辑记录（内存 + 已保存历史），按 `createdAt` 升序 |
| `GET /api/anae/v1/projects/{sid}/agent/edits/{editId}` | 读取一条编辑记录（意图、编辑计划、范围核对、差异、模型用量） |

### 1.3 字段变化明细

**路由** `POST /agent/route` 响应：

```jsonc
{
  "action": "draft",              // chat | project | draft（不变）
  "mode": "edit",                 // 新增：create | edit | null（旧后端/非 draft 为 null）
  "instruction": "把高频层的衰减延长一点。",
  "reason": "在已有声音上做局部修改",
  "context": "", "model": "…", "provider": "…", "usage": {…}, "latencyMs": 320
}
```

- 新前端可把 `mode` 原样传给 `startSoundDraftTask`；**不传也没关系**：服务端按
  `(sessionId, instruction)` 记住最近一次路由结论（120 秒内），旧前端正是靠这一点工作。
- 显式 `mode` 优先级最高；都没有时默认 `create`。

**草稿任务** `POST /agent/draft/tasks`：

- 请求新增可选 `mode: "create" | "edit"`；
- 响应新增 `mode`（任务实际使用的管线）；
- 事件流沿用 `{sequence, type, timestamp, payload}`；`edit.*` 事件见 §3；
- `draft.created` 的 payload 在创建模式字段之外新增：`mode`、`editId`、`editPlan`、
  `editScope`；`draft` 对象新增：`mode`、`editId`、`editPlan`、`editDiff`、`editScope`、
  `editNotes`、`planId`（编辑草稿的 `plan` 是原始已应用 SoundPlan，`mapping` 是重新核对到
  编辑后候选图的结果）。

**应用** `POST .../apply` 响应（编辑草稿）：

```jsonc
{
  "draftId": "draft-…", "status": "applied",
  "revision": { "graphId": "…", "graphRevision": 4, "definitionRevision": 1 },
  "graph": { … }, "receipt": { … }, "history": { … },
  "appliedAt": "2026-12-14T10:00:03Z",
  "plan": { "planId": "plan-…", "layers": [ … 原始设计 … ], "mapping": { … 当前映射 … } },
  "mapping": { … 重新核对到编辑后图的映射 … },
  "mode": "edit", "editId": "edit-…",
  "edit": {
    "editId": "edit-…", "status": "applied",
    "appliedRevision": 4, "appliedAt": "2026-12-14T10:00:03Z",
    "editType": "parameter", "editPlan": { … }, "scopeCheck": { … }
  }
}
```

- 过期：HTTP **409** `{ok:false,error:{code:"REVISION_CONFLICT",…}}`；
- 重复应用/已丢弃：HTTP **422** `REVISION_CONFLICT` 以外的 `DRAFT_NOT_PENDING`；
- 一次确认只产生一笔撤销事务；编辑记录 `status` 变 `applied`，原 SoundPlan 正文与
  `appliedRevision` **不变**。

**丢弃** `DELETE .../drafts/{draftId}` 响应：

```jsonc
{ "draftId": "draft-…", "status": "discarded", "mode": "edit",
  "editId": "edit-…", "edit": { "editId": "edit-…", "status": "discarded" } }
```

**预览（A/B 试听）** `POST .../drafts/{draftId}/preview`：

```jsonc
// 请求体（全部可选；默认 durationSeconds=1.0, sampleRate=48000, channels=1）
{ "durationSeconds": 1.0, "sampleRate": 48000, "channels": 1, "side": "base" }
```

- `side: "base"` 渲染当前工程（修改前），`side: "candidate"`（默认）渲染草稿候选（修改后）；
- 两侧用**同一** duration / sampleRate / channels，渲染来自同一原生引擎与同一工程种子；
- 响应头：`X-ANAE-Preview-Side: base|candidate`、`X-ANAE-Preview-Sample-Rate`、
  `X-ANAE-Preview-Channels`、`X-ANAE-Preview-Duration-Seconds`、
  `X-ANAE-Wav-Sha256`、`X-ANAE-Frames`、`X-ANAE-Graph-Revision` 等；
- 预览不写工程；工程在草稿生成后被修改时返回 **409** `REVISION_CONFLICT`；
  草稿已应用/已丢弃/已过期时返回 **422** `DRAFT_NOT_PENDING`（过期后的首次预览返回 409 并标记过期）；
- 编辑应用后用 `POST /projects/{sid}/preview`（同样参数）试听"改后"声音；同一候选在应用前后
  的渲染字节一致（浏览器场景已验证）。

**错误码与 HTTP 状态**（`GET`/`POST` 同步路径）：

| 码 | HTTP | 说明 |
| --- | --- | --- |
| `EDIT_CLARIFICATION` | 422（任务流中以 `draft.failed` 返回） | 需要用户澄清，未写工程 |
| `EDIT_LOCKED` | 422 / 423（取决于入口；任务流 `draft.failed`） | 目标或修改涉及锁定内容 |
| `EDIT_SCOPE_VIOLATION` | 422 | 修复预算耗尽仍有越权/破坏保留的差异，未生成草稿 |
| `EDIT_SHARED_IMPACT_ON_PRESERVED` | 422 | 生成前阻断：会改变要求保留的声层 |
| `EDIT_SHARED_IMPACT_UNDECLARED` | 422 | 生成前阻断：影响其他声层但未声明 |
| `EDIT_CANDIDATE_UNRENDERABLE` | 422 | 候选无法由原生引擎渲染（如共振器没有音频输入）；修复预算耗尽后不生成草稿 |
| `EDIT_PLAN_INVALID` / `EDIT_INVALID` / `EDIT_UNSUPPORTED_VERSION` | 422 / 409 | 编辑计划不可用 |
| `REVISION_CONFLICT` | 409 | 工程在草稿生成后已更新（过期） |
| `DRAFT_NOT_PENDING` | 422 | 草稿已应用、已丢弃或已过期 |
| `DRAFT_NOT_FOUND` 等既有码 | 404 | 不属于本会话的草稿（跨工程隔离） |

> 任务流中的失败统一以最后一个 `draft.failed` 事件携带
> `payload.error = {code, message, diagnostics[], retryable}`。

---

## 2. TypeScript 类型

全部在 `packages/anae-api-client`（`src/edit-plan.ts` + `src/index.ts`），构建产物同步导出。
新前端**不应**用 `any` 或手工拼请求；需要的字段都在下列类型中。

### 2.1 `src/edit-plan.ts`（`export * from "./edit-plan.ts"`）

- 常量：`SOUND_EDIT_PLAN_SCHEMA_VERSION = "1.0"`、`SOUND_EDIT_PLAN_CONTRACT`、
  `SOUND_EDIT_VIOLATION_CODES`；
- 枚举：`SoundEditType`、`SoundEditStatus`、`SoundParameterChange`、`SharedImpactEffect`；
- 计划：`SoundEditPlan`（含 `intent` / `clarification` / `targets` / `preserve` /
  `sharedImpact` / `expectedChanges` / `constraints` / `assumptions` / `model` /
  `planMapping` / `scopeCheck`）、`SoundEditTargets`、`SoundEditPreserve`、
  `SoundEditSharedImpactDeclaration`、`SoundEditExpectedChange`、`SoundEditClarification` 等；
- 结果：`SoundEditScope`、`SoundEditDiff`、`SoundEditViolation`、
  `SoundEditPreserveResult`、`SoundEditSharedImpactResult`、`SoundEditNote`；
- 历史：`ProjectHistoryEditRecord`；
- 读取器（只做显示防护，非安全边界）：
  - `parseSoundEditPlan(value): Result<SoundEditPlan>`；
  - `editPlanNeedsClarification(plan)`；
  - `soundEditPlanFromDraftPayload(payload)` / `soundEditScopeFromDraftPayload(payload)` /
    `soundEditDiffFromDraftPayload(payload)` / `soundEditIdFromDraftPayload(payload)`；
  - `editPlanSummaryLine(plan)`。

### 2.2 `src/index.ts` 增量

- `AgentRouteResult.mode?: "create" | "edit" | null`；
- `AgentDraftTaskStart.mode?: "create" | "edit"`；
- `startSoundDraftTask` 请求新增 `mode?`；`createSoundDraft` 请求新增 `mode?`；
- `AgentSoundDraft` 新增 `mode?`、`editId?`、`editPlan?`、`editDiff?`、`editScope?`、
  `editNotes?`、`planId?`；`AgentSoundDraft.mapping` 对编辑草稿是"重新核对到候选图"的映射；
- `AgentDraftRepair` 新增 `mode?`、`scope?: {passed, violations, preserveFailed}`；
  `AgentDraftPlanning.source` 可为 `"edit-plan"`；
- `AgentDraftTaskEvent.type` 新增：`edit.started`、`edit.targets.located`、
  `edit.dependencies.checked`、`edit.plan.created`、`edit.plan.failed`、
  `edit.clarification`、`edit.render.checked`、`edit.diff.computed`、
  `edit.constraints.checked`；
- `AgentDraftCreated`、`AgentDraftApplied` 新增编辑字段；
- `previewSoundDraft(sid, draftId, {durationSeconds?, sampleRate?, channels?, side?})`；
- `ProjectHistoryBundle.edits?`、`ProjectHistoryDraft.mode?/editId?`、
  `ProjectHistorySaved.edits?`；
- `AneApiClient` 新增：`listAgentEdits(sessionId)`、`getAgentEdit(sessionId, editId)`。

类型测试：`tests/anae-editor/iterative-edit-contract.test.ts`（示例解析、读取器、摘要行、
载荷提取、历史类型、客户端方法）。

---

## 3. 调用顺序

### 3.1 一轮编辑（推荐：新前端）

```text
用户输入
  │
  ├─ POST /agent/route {text, conversationId}
  │      ← {action:"draft", mode:"edit"|"create", instruction, reason, ...}
  │
  ├─ mode === "edit" 时：
  │   POST /agent/draft/tasks {instruction, conversationId, expectedGraphRevision, mode}
  │      ← {taskId, conversationId, sessionId, mode:"edit"}
  │
  ├─ GET /agent/draft/tasks/{taskId}/events  (SSE，按 sequence 追加)
  │      事件顺序（成功）：
  │        draft.started → context.prepared
  │        → edit.started
  │        → model.requested/edit-plan → model.completed/edit-plan
  │        → edit.targets.located
  │        → edit.dependencies.checked          // 阻断时可在此结束
  │        → edit.plan.created
  │        → model.requested/edit-program → model.completed/edit-program
  │        → validation.started → [validation.failed → repair.started]*
  │        → execution.started → execution.completed
  │        → edit.render.checked                 // 候选能否真正试听（一次性渲染探测）
  │        → edit.diff.computed → edit.constraints.checked
  │        → [repair.started → …重试…]*         // 不可试听/越权/破坏保留：同一次修复预算
  │        → plan.mapping                        // 原计划映射重新核对到候选图
  │        → plan.partial                        // 仅当原计划现在与候选图有差异
  │        → draft.building → draft.created → draft.completed
  │
  │      失败：draft.failed {error:{code,message,diagnostics,retryable}}
  │            （clarification 之前有 edit.clarification；取消为 draft.cancelled）
  │
  ├─ 展示：edit.plan.created.editPlan / draft.created.draft（含 editPlan/editDiff/editScope）
  │        A/B 试听：preview {side:"base"} 与 {side:"candidate"}
  │
  └─ 用户确认：
      POST /agent/drafts/{draftId}/apply {expectedGraphRevision}
        ← {status:"applied", revision, graph, edit:{…}, mode:"edit", …}
      或 丢弃：DELETE /agent/drafts/{draftId} → edit.status="discarded"
      撤销/重做：POST /undo、/redo（一笔事务）
```

- **取消**：`POST /agent/draft/tasks/{taskId}/cancel`；任务以 `draft.cancelled`（或
  `draft.failed` + `CANCELLED`）结束，不生成草稿、不写工程。
- **过期**：应用/预览前客户端可先比对 `expectedGraphRevision`；服务端以真实修订为准返回 409，
  客户端应刷新工程并**不要**自动重试旧草稿（可提示用户重新生成）。
- **重试/修复**：同一次任务内自动进行，事件里 `repair.started.reason` 为 `edit_scope`
  （范围/保留）或 `validation`（参数/端口等）；`execution.repair` 记录预算与停止原因。
- **编辑计划失败不自动重试**：编辑计划只允许 1 次规划调用；失败后由用户重新发起。
- **新对话**：新 conversationId 不继承旧聊天，但当前工程仍是权威基线；`edit.started` 的
  `hasAppliedPlan`、`planStale` 与 `edit.targets.located` 可用于解释"为什么这么改"。

### 3.2 连续编辑的时序要点

- 第二轮必须等第一轮 **应用成功**（`edit.status === "applied"`、`graphRevision` 已更新）后再发；
  未应用/已丢弃的草稿不会成为基线。
- 用户在画布手工改过工程后，`edit.started.planStale === true`（且 `planDifferences` 非空）：
  编辑仍以当前图为基线；新前端应把"已应用计划与当前工程有差异"作为提示，而不是阻止编辑。
- 保存历史：旧客户端照常 `PUT /project-history` 提交 `bundle`（不需要带 `edits`）；服务端合并
  `edits[]`、给对应草稿标 `mode/editId`、并保护原计划生命周期。新前端可直接在
  `bundle.edits` 中携带可见记录（服务端仍以内存/磁盘记录为准合并去重）。

---

## 4. 脱敏样例

> 以下数据来自**确定性模拟 Provider** 的真实运行（`tests/iterative-edit`、浏览器场景
> `iterative-editing`）并做截断/脱敏；真实模型的行为与质量未经授权验证。示例中的
> `session-…`、`conv-…`、`plan-…`、`edit-…` 均为占位值。

### 4.1 正常参数修改（第二轮：只延长高频共鸣）

`edit.plan.created`（截断）：

```jsonc
{
  "stage": "edit", "label": "局部编辑计划已通过校验",
  "editId": "edit-33f78cb4ece54f59",
  "editType": "parameter",
  "summary": "延长高频金属共鸣的衰减，保留撞击瞬态",
  "targets": {
    "layers": [], "nodes": [],
    "parameters": [{ "nodeId": "m-high", "parameterId": "decay",
      "change": "higher", "expectedValue": 0.6, "reason": "让高频金属余振拖得更长" }],
    "envelopes": [], "newNodes": [], "removeNodes": [],
    "newConnections": [], "removeConnections": [], "output": null
  },
  "preserve": {
    "layers": [
      { "layerId": "impact-transient", "nodeIds": ["m-burst"], "reason": "保留撞击瞬态" },
      { "layerId": "metal-low", "nodeIds": ["m-low"], "reason": "低频层保持不变" }
    ],
    "nodes": [], "parameters": [], "connections": []
  },
  "sharedImpact": [],
  "notes": [],
  "editPlan": { "schemaVersion": "1.0", "editId": "edit-33f78cb4ece54f59",
    "appliedPlanId": "plan-a6f1d1b7b2404f19", "baseGraphRevision": 2,
    "status": "validated", "…": "…" }
}
```

`draft.created.draft`（截断；`diff` 为既有草稿差异格式）：

```jsonc
{
  "draftId": "draft-96d99c6df8544717", "mode": "edit", "editId": "edit-33f78cb4ece54f59",
  "status": "created", "baseGraphRevision": 2, "draftGraphRevision": 3,
  "summary": "…", "operationCount": 1,
  "operations": [{ "type": "parameter.set", "nodeId": "m-high",
                   "parameterId": "decay", "value": 0.6 }],
  "diff": { "addedNodes": [], "removedNodes": [],
            "changedParameters": [{ "nodeId": "m-high", "parameterId": "decay",
                                    "before": 0.18, "after": 0.6 }],
            "outputChanged": false },
  "editPlan": { "…": "…" },
  "editDiff": {
    "empty": false,
    "nodes": { "added": [], "removed": [],
      "changed": [{ "nodeId": "m-high", "changes": [{ "field": "parameters",
        "parameterId": "decay", "before": 0.18, "after": 0.6 }] }] },
    "connections": { "added": [], "removed": [], "changed": [] },
    "output": { "changed": false, "before": { "nodeId": "m-out", "portId": "audioOut" },
                "after": { "nodeId": "m-out", "portId": "audioOut" } },
    "counts": { "addedNodes": 0, "removedNodes": 0, "changedNodes": 1,
      "changedParameters": 1, "changedEnvelopes": 0, "addedConnections": 0,
      "removedConnections": 0, "changedConnections": 0, "changedLayers": 0,
      "outputChanged": 0, "addedTimelineEvents": 0, "removedTimelineEvents": 0,
      "changedTimelineEvents": 0 }
  },
  "editScope": {
    "passed": true, "violations": [],
    "preserve": [
      { "kind": "layer", "id": "impact-transient", "ok": true, "reason": "" },
      { "kind": "layer", "id": "metal-low", "ok": true, "reason": "" }
    ],
    "sharedImpact": [],
    "affectedNodeIds": ["m-high", "m-mix", "m-out"],
    "affectedLayerIds": ["metal-high"], "affectedGraphLayers": ["main"],
    "summary": { "changedParameters": 1, "violations": 0, "preserveChecked": 2,
      "preserveFailed": 0, "affectedPlanLayers": ["metal-high"] }
  },
  "plan": { "planId": "plan-a6f1d1b7b2404f19", "layers": [ … 原始设计，decay 仍为 0.18 … ] },
  "mapping": { "graphRevision": 3, "summary": { "implemented": 2, "partial": 1, "total": 3 },
               "layers": [ …, { "layerId": "metal-high", "status": "partial",
                 "parameterTargets": [{ "nodeId": "m-high", "parameterId": "decay",
                   "plannedValue": 0.18, "actualValue": 0.6 }],
                 "reason": "参数 metal-high.decay：计划 0.18，实际 0.6" } ] },
  "execution": { "hostVerified": true, "planning": { "calls": 1, "source": "edit-plan" },
    "generation": { "calls": 1, "budget": 2, "repairCalls": 0 },
    "repair": { "budget": 1, "used": 0, "stopReason": "completed", "mode": "edit",
                "scope": { "passed": true, "violations": [], "preserveFailed": 0 } } }
}
```

`edit.constraints.checked`：

```jsonc
{ "stage": "constraints", "label": "核对允许范围与保留约束",
  "editId": "edit-33f78cb4ece54f59", "attempt": 1, "passed": true,
  "violations": [],
  "preserve": [ { "kind": "layer", "id": "impact-transient", "ok": true, "reason": "" }, … ],
  "sharedImpact": [], "summary": { "changedParameters": 1, "violations": 0, … } }
```

`GET /agent/edits` 中的记录（应用后，截断）：

```jsonc
{ "editId": "edit-33f78cb4ece54f59", "status": "applied", "editType": "parameter",
  "baseGraphRevision": 2, "appliedRevision": 3, "appliedAt": "2026-12-14T…Z",
  "instruction": "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
  "summary": "延长高频金属共鸣的衰减，保留撞击瞬态",
  "planId": "plan-a6f1d1b7b2404f19", "draftId": "draft-96d99c6df8544717",
  "editPlan": { "…": "…", "planMapping": { "graphRevision": 3, "summary": {
    "implemented": 2, "partial": 1, "total": 3 } } },
  "scopeCheck": { "passed": true, "violations": [], "preserve": [ … ],
    "sharedImpact": [], "diff": { … }, "summary": { … } },
  "model": { "model": "fake-chat", "provider": "…", "route": "edit-plan",
             "latencyMs": 0, "usage": { "inputTokens": 340, "outputTokens": 200,
                                         "totalTokens": 540 }, "synthetic": true },
  "provider": "…", "usage": { … }, "latencyMs": 0 }
```

### 4.2 正常结构修改（第四轮：新增低频机械共振层）

`edit.constraints.checked` / `editScope` 关键片段：

```jsonc
{
  "passed": true, "violations": [],
  "preserve": [
    { "kind": "layer", "id": "impact-transient", "ok": true },
    { "kind": "layer", "id": "metal-low", "ok": true },
    { "kind": "layer", "id": "metal-high", "ok": true }
  ],
  "sharedImpact": [{
    "nodeId": "m-mix", "effect": "additive", "declared": true, "additive": true,
    "affectsLayerIds": ["impact-transient", "metal-high", "metal-low"],
    "affectsGraphLayers": [], "reason": "只增加一个混音输入，不改变已有输入的增益与路由"
  }],
  "summary": { "addedNodes": 1, "removedNodes": 0, "changedNodes": 1,
    "changedParameters": 1, "addedConnections": 2, "removedConnections": 0,
    "preserveChecked": 3, "preserveFailed": 0, "affectedPlanLayers": [] }
}
```

`editDiff` 关键片段：

```jsonc
{
  "nodes": { "added": [{ "nodeId": "m-mech", "moduleId": "anae.modal-resonator",
      "moduleVersion": "0.1.0", "layerId": "main",
      "parameters": { "frequency": 130, "decay": 0.7, "gain": 0.4 } }],
    "removed": [],
    "changed": [{ "nodeId": "m-mix", "changes": [{ "field": "parameters",
      "parameterId": "inputs", "before": 2, "after": 3 }] }] },
  "connections": { "added": [
      { "connectionId": "w-burst-mech",
        "from": { "nodeId": "m-burst", "portId": "audioOut" },
        "to": { "nodeId": "m-mech", "portId": "audioIn" } },
      { "connectionId": "w-mech-mix",
        "from": { "nodeId": "m-mech", "portId": "audioOut" },
        "to": { "nodeId": "m-mix", "portId": "in3" } }],
    "removed": [], "changed": [] },
  "counts": { "addedNodes": 1, "changedNodes": 1, "changedParameters": 1,
    "addedConnections": 2, "removedNodes": 0, "removedConnections": 0 }
}
```

### 4.3 需要澄清（`edit.clarification` + `draft.failed`）

```jsonc
// SSE 事件
{ "sequence": 9, "type": "edit.clarification",
  "payload": {
    "stage": "edit", "label": "需要澄清修改目标", "editId": "edit-…",
    "question": "你要调低的是「低频金属模态」还是「高频金属模态」？",
    "candidates": [
      { "kind": "layer", "id": "metal-low", "label": "低频金属模态",
        "reason": "较慢衰减的低频共鸣" },
      { "kind": "layer", "id": "metal-high", "label": "高频金属模态",
        "reason": "明亮的高频细节" }
    ],
    "summary": "不确定调哪一层", "graphRevision": 2, "written": false } }

{ "sequence": 10, "type": "draft.failed",
  "payload": { "stage": "failed",
    "error": { "code": "EDIT_CLARIFICATION", "message": "你要调低的是…？",
      "diagnostics": [{ "severity": "info", "code": "EDIT_CLARIFICATION",
        "path": "$.clarification", "message": "…", "repairable": false }],
      "retryable": false },
    "diagnostics": [ … ] } }
```

无 `draft.created`、无 `execution.started`、无生成调用；工程/历史不变；`GET /agent/edits`
仍为空。UI 建议：显示问题与候选按钮，点击后把候选名称填入输入框让用户确认再发送。

### 4.4 锁定冲突（`EDIT_LOCKED`）

```jsonc
{ "type": "draft.failed", "payload": { "error": {
  "code": "EDIT_LOCKED", "message": "声音编辑计划没有通过宿主校验。",
  "diagnostics": [{ "severity": "error", "code": "EDIT_LOCKED",
    "path": "$.targets.parameters[0]",
    "message": "节点 m-high 或它所在的层已锁定，不能修改参数 decay。",
    "suggestion": "先解锁，或选择未锁定的节点。", "repairable": false }],
  "retryable": false } } }
```

无 `edit.plan.created`、无 `execution.started`、无生成调用；工程与历史不变。

### 4.5 修订过期（409）

```jsonc
// POST …/agent/drafts/{draftId}/preview {side:"candidate"}  → HTTP 409
{ "ok": false, "error": { "code": "REVISION_CONFLICT",
  "message": "工程在草稿生成后已更新，本次草稿已过期，不能试听。" } }

// POST …/apply  → HTTP 409
{ "ok": false, "error": { "code": "REVISION_CONFLICT",
  "message": "工程在草稿生成后已更新，本次草稿已过期，不能覆盖最新工程。" } }
```

- 草稿被标记 `expired`，编辑记录 `status = "expired"`；工程保留用户的手工修改；
- 之后再次预览/应用该草稿：HTTP **422** `DRAFT_NOT_PENDING`；
- 客户端应刷新工程并以新修订重新发起编辑（不要重放旧操作）。

### 4.6 自动修复（越权改动被修复为合法局部编辑）

```jsonc
// 第一次生成：多改了一个未声明参数 → 构建后范围核对失败
{ "type": "edit.constraints.checked", "payload": {
  "editId": "edit-…", "attempt": 1, "passed": false,
  "violations": [
    { "code": "EDIT_PARAMETER_CHANGE_UNAUTHORIZED",
      "message": "候选工程修改了未声明的参数 metal-low.gain（0.7 → 0.1）。",
      "path": "$.targets.parameters", "target": "metal-low.gain",
      "suggestion": "在 targets.parameters 中声明要修改的每个参数，其他参数保持不变。",
      "repairable": true },
    { "code": "EDIT_PRESERVE_VIOLATION",
      "message": "要求保留的声层 metal-low 被改变：…",
      "path": "$.preserve.layers", "target": "metal-low", … }
  ],
  "preserve": [ { "kind": "layer", "id": "metal-low", "ok": false,
                  "reason": "声层 metal-low 的节点 metal-low 的参数被修改。" } ],
  "sharedImpact": [], "summary": { "changedParameters": 2, "violations": 2, … } } }

{ "type": "repair.started", "payload": {
  "stage": "repair", "label": "候选超出局部编辑范围，按诊断修正",
  "attempt": 1, "nextAttempt": 2, "budget": 1, "reason": "edit_scope",
  "diagnosticCount": 2 } }

// 第二次生成：只改声明参数 → 通过
{ "type": "repair.completed", "payload": { "attempt": 2, "outcome": "repaired" } }
{ "type": "draft.created", "payload": { "draft": { "execution": { "repair": {
  "budget": 1, "used": 1, "stopReason": "completed", "mode": "edit",
  "scope": { "passed": true, "violations": [], "preserveFailed": 0 } },
  "generation": { "calls": 2, "budget": 2, "repairCalls": 1 } } } } }
```

预算耗尽仍有越权/破坏保留的差异：`draft.failed`，`error.code = "EDIT_SCOPE_VIOLATION"`，
`diagnostics` 为具体违规；**不生成草稿**、不写工程；`GET /agent/edits` 为空；
`edit.diff.computed` 与 `repair.started(reason="edit_scope")` 仍会出现（真实发生）。

### 4.7 用户取消

```jsonc
{ "type": "draft.cancelled", "payload": { "stage": "cancelled", "label": "已取消",
  "elapsedMs": 812 } }
```

无草稿、无工程写入、无编辑记录。

### 4.8 工程切换 / 跨工程迟到响应

- 草稿与编辑记录都绑定 `sessionId`；工程 B 的会话访问工程 A 的 `draftId`：
  `POST /projects/{B}/agent/drafts/{A 的 draftId}/apply` → HTTP **404**；
  `GET /projects/{B}/agent/edits` 看不到 A 的记录；B 的图不受影响。
- 生成期间切换工程：新前端应取消旧任务（`POST /tasks/{id}/cancel`）并忽略旧事件流；
  服务端对迟到结果只写回其原会话的内存/历史，不触碰新工程。
- 新对话（新 conversationId）不继承旧聊天；当前工程仍是基线。不同工程的历史严格隔离。

### 4.9 成功应用

见 §1.3 的 `apply` 响应；随后：

```jsonc
// POST /undo → 修订 +1，m-high.decay 回到 0.18；POST /redo → 回到 0.6（一笔事务）
// 保存后 GET /project-history：
{ "ok": true, "value": {
  "status": { "state": "ok", "versionId": "hw-…", "revision": 1, … },
  "bundle": {
    "format": "anae-project-history", "version": 1,
    "conversations": [ … ], "runs": [ … ],
    "drafts": [ { "draftId": "draft-96d99c6df8544717", "mode": "edit",
                  "editId": "edit-33f78cb4ece54f59", "status": "applied", … }, … ],
    "plans": [ { "planId": "plan-a6f1d1b7b2404f19", "status": "applied",
                 "appliedRevision": 2, "mapping": { "graphRevision": 3, … },
                 "plan": { … 原始设计 … } } ],
    "edits": [ { "editId": "edit-33f78cb4ece54f59", "status": "applied",
                 "editPlan": { … }, "scopeCheck": { … }, … }, … ],
    "checkpoints": [] } } }
```

隐私：`edits[]` 不包含 `reasoning`/`apiKey`/`authorization`/原始请求与响应；历史写入会拒绝
带敏感字段的编辑记录（422 `HISTORY_INVALID`）。

---

## 5. UI 对接建议

旧 M3-04 Studio 只用既有草稿卡与计划卡完成了验证，但展示能力有限。新前端建议：

### 5.1 本轮修改意图（放在草稿卡顶部）

- 来源：`edit.plan.created.payload.editPlan.intent` 或 `draft.editPlan.intent`；
- 展示 `summary`（一句话）、`editType` 的中文标签（参数调整 / 包络调整 / 结构修改 / 需要澄清）、
  用户原话 `requestText`；可用 `editPlanSummaryLine(plan)` 生成摘要行；
- `notes`：如 `EDIT_PARAMETER_UNDER_ENVELOPE`（参数当前由包络控制，改静态值可能不改变听感）
  以提示条显示，不要当错误。

### 5.2 涉及声层 / 目标

- 来源：`editPlan.targets` 与 `editPlan.preserve`；逻辑声层名称可对照当前计划（`plan.layers`）
  或映射（`mapping.layers`）；`targets.layers` 已带宿主解析的 `nodeIds`；
- 目标参数：`targets.parameters[{nodeId, parameterId, change, expectedValue}]`；节点名可显示
  `nodeId` + 模块名（`plan.layer.nodes` 或图中节点）；
- 保留清单：`editScope.preserve`（`{kind, id, ok, reason}`）逐项打勾/打叉；失败项高亮；
- 共享影响：`editScope.sharedImpact`：
  - `additive`：显示"仅新增输入/容量，不改变已有声层"；
  - `modifies`：列出 `affectsLayerIds` 与 `reason`，明确提示"会同时改变这些声层"；
- `edit.constraints.checked.violations` 若在草稿创建前出现（生成前阻断/修复前），可作为
  进度说明；最终草稿以 `editScope` 为准。

### 5.3 参数修改前后值

- 来源：`draft.editDiff`（语义差异）或 `editScope.diff`；
- 逐条展示 `nodes.changed[].changes[]`：`field`、`parameterId`、`before` → `after`；
- 结构变化：`nodes.added`（nodeId/moduleId/参数）、`nodes.removed`、
  `connections.added/removed`、`output.changed`；
- 同时可显示既有 `draft.diff`（`graph_diff` 形状）以复用旧组件；`editDiff` 多了包络前后值、
  层/时间线变化与更精确的计数；
- 空操作被宿主拒绝，不会出现"没有任何差异"的草稿。

### 5.4 原版与候选试听（A/B）

- 同一草稿请求两次 `previewSoundDraft(sid, draftId, {side:"base"|"candidate", durationSeconds, sampleRate, channels})`；
- 两侧参数一致时，duration / sampleRate / channels 相同；UI 用同一播放器切换两条 WAV 即可，
  注意分别保留 URL 并在切换/丢弃/应用后释放；
- 候选试听**不写工程**；应用后可用 `POST /projects/{sid}/preview` 试听"改后"结果（与候选
  预览字节一致，已验证）；
- 失败/过期：预览返回 409（过期）或 422（已非待定），应显示明确错误而不是继续播放旧草稿；
- 若用户点了"试听草稿"而草稿已应用/丢弃，禁用按钮并提示。

### 5.5 约束保护结果

- `editScope.preserve` 逐项展示；`passed === false` 的草稿不会出现（宿主不生成）；
- `summary.preserveChecked / preserveFailed`；`violations` 在 `draft.failed` 里展示
  `code/message/suggestion`，并把 `diagnostics` 按 target 关联到声层/节点/参数高亮。

### 5.6 澄清问题

- `edit.clarification`（事件）或 `draft.failed.error.code === "EDIT_CLARIFICATION"`；
- 展示 `question` + `candidates`（kind/label/reason）；点击候选项可把候选 `label` 填入输入框
  供用户确认后发送（新请求仍是 `mode:"edit"`）；不要自动替用户选择、不要在澄清时写入工程；
- 无候选（`candidates: []`）时给出输入提示与示例（"把高频层的衰减延长"）。

### 5.7 错误及重新生成

- 错误码到文案见 §1.3；`EDIT_CLARIFICATION` → 澄清卡；`EDIT_LOCKED` → 解锁提示（指向锁定对象）；
  `EDIT_SHARED_IMPACT_ON_PRESERVED` → 说明"会改变要求保留的声层 X"，建议改目标节点或新建独立节点；
  `EDIT_SCOPE_VIOLATION` → 展示 violations 并允许用户重新生成；
  `EDIT_CANDIDATE_UNRENDERABLE` → 说明候选无法试听（常见原因：新增的共振器/滤波器没有音频输入），
  展示宿主建议（接激励源或改用自带声源的模块），允许用户重新生成；
  `EDIT_PLAN_INVALID` → 允许重新生成；`REVISION_CONFLICT` → 刷新工程后重新生成；
  `CANCELLED` → 保留已输入内容；
- "重新生成" = 用同一 instruction 重新 `POST /agent/draft/tasks {mode:"edit"}`（新任务、新
  `editId`）；旧草稿仍按原状态处理（过期/丢弃/仍待定），不要复用旧 `draftId` 应用；
- 新前端可在任务开始前展示 `edit.*` 阶段（理解意图 / 定位目标 / 核对锁定与依赖 / 生成计划 /
  构建候选 / 对比差异 / 核对保留约束 / 自动修复），事件来源真实：`edit.dependencies.checked`
  之前不应显示"已开始构建"。

### 5.8 应用与丢弃

- 应用前展示 `editDiff`、保留结果、A/B 试听结果与共享影响提示；
- 应用成功：用响应 `revision`/`graph` 刷新画布与 `expectedGraphRevision`，用 `edit` 更新编辑
  记录；`draft` 标记已应用；撤销/重做按钮按既有事务刷新；
- 丢弃：`DELETE .../drafts/{id}` 后隐藏草稿，`edit.status` 变 `discarded`，工程与画布不变；
- 旧修订：应用/预览前可先比较 `expectedGraphRevision`；一旦 409，刷新工程并禁用旧草稿，
  提示"工程已更新，请重新生成"。

### 5.9 计划卡与历史

- 原 SoundPlan 是**原始设计记录**：`plan.layers` 不变；它的 `mapping` 在编辑应用后描述当前图
  （有意改动的声层会显示 `partial` 与原因），`editPlan` 才是本轮修改的说明；
- 计划历史接口 `GET /agent/plans` 仍返回原始计划（含最新映射）；
- 编辑历史 `GET /agent/edits` 返回每轮意图、编辑计划、差异、保留/共享核对与应用修订；
  新前端可用它渲染"修改历程"（每轮：用户需求 → 目标 → 前后差异 → 保留结果 → 是否应用）；
- 历史 `bundle.edits[]` 是持久化记录；`draft.editId` 关联草稿；`draft.mode` 区分创建/编辑草稿；
- 保存时若新前端提交 `bundle.edits`，服务端仍会与内存/磁盘记录合并去重（内存/磁盘优先），
  并保护原计划的 `status`/`draftId`/`appliedRevision` 不被编辑草稿生命周期改写。

### 5.10 旧 M3-04 Studio 的已知表现（本轮不改动旧前端）

- 计划卡只认识 `SoundPlan`；编辑草稿复用了原计划卡，所以应用/丢弃编辑草稿时旧前端会把原
  计划的 `appliedRevision`/状态改写成该轮编辑的值——服务端在保存历史时会还原原计划的
  `status`/`draftId`/`appliedRevision`，只保留更新后的映射；新前端应直接使用 `edits[]` 与
  `edit` 字段，不再让计划卡承担编辑生命周期；
- 旧草稿卡只显示 `changedParameters` 的 `nodeId.parameterId` 标签与新增节点 id，不显示
  before/after、保留结果、共享影响与 A/B；新前端用 `editDiff`/`editScope` 补齐；
- 旧前端不显示澄清卡（错误消息里有问题文本）、不显示编辑历史；新前端按 §5.6/§5.9 实现。

---

## 6. 验收步骤（新前端可照此手测）

1. 配置本地模拟 Provider（或真实模型），新建工程；
2. 输入"帮我制作一声清脆的金属碰撞音效…"→ 创建模式（`mode:"create"`）→ 应用；
3. 输入"保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。"→ 路由返回 `mode:"edit"`；
   任务流出现 `edit.plan.created`、`edit.diff.computed`、`edit.constraints.checked`；
   草稿显示参数 0.18→0.6、保留项通过、A/B 试听尾部能量变大；应用后修订 +1、其他节点不变；
4. 输入"把刚才那层的音量降低一点，其他设置保持刚才的结果。"→ 草稿只改该层 gain，上一轮
   decay 0.6 保留；先丢弃一次候选确认工程不变，再重新生成并应用；
5. 输入"再加一点低频机械震动，让撞击更有重量。"→ `editType:"structure"`；
   `sharedImpact` 显示 `m-mix` additive；应用后新增节点与连线、既有节点/连线不变；
6. 撤销/重做各一次；保存、关闭、重开，确认编辑记录、原计划、图都在；重开后继续一轮编辑；
7. 构造 409（生成草稿后手工改参数再应用）、澄清（"把那个声音调低一点。"）、锁定（锁一个
   目标节点再改它），核对错误码、无写入与可重新生成。

---

## M3-05a 落地说明（2026-12-14，新版 Studio 已接入）

本交接材料第 1–6 节所述接口与类型已在新版 Studio 落地，交付报告见
[m3-05a-integration.md](m3-05a-integration.md)。实现要点与对第 6 节「需适配点」的回应：

- **显式 `mode`**：`useAgentChat.send()` 将 `route.mode` 透传为 `startSoundDraftTask` 的 `mode`，不再依赖服务端 pending route 记忆；任务始终带 `conversationId` 与 `expectedGraphRevision`。
- **编辑卡**：`AgentDraftCard` 渲染 `editPlan`/`editScope`/`editDiff`/`editNotes`/`editDisplay`；优先使用 `editDisplay` 中的真实单位与当前值（`decay` 显示 `0.18 s → 0.6 s`），并展示结构变更、保留逐项 ✓/✗、共享影响、违规与诚实提示；原创建草稿展示保留。
- **A/B 试听**：`previewSoundDraft(side)` 渲染真实 base/candidate；`selectPreviewSide` 互斥切换单 `<audio>`；令牌 + side + draftId 校验丢弃迟到响应并 revoke；停止/切换/清空/应用/丢弃/切工程/新任务都释放旧音源；试听不写工程（服务端 `side` 与 `X-ANAE-Preview-*` 头沿用）。
- **编辑阶段**：`draft-timeline.ts` 新增 `editRead/editLocate/editDependencies/editRender/editDiff/editConstraints`，只由真实 `edit.*` 事件驱动；`edit.clarification` 显示澄清卡（候选按钮 + 补充输入继续）。
- **编辑历史**：`listAgentEdits` + 历史 bundle `edits[]`；`[data-edit-history]` 折叠列表；清空/切工程/保存/另存为/重开均以服务端为准，清空后旧响应不能回填（本地令牌）。
- **I-024**：编辑草稿的 `draft.created`/`apply`/`discard`/409 不再调用 `upsertHistoryPlan`；`upsertHistoryEdit` 维护独立记录；原 SoundPlan 只读展示。
- **错误**：`REVISION_CONFLICT` 409 → 草稿过期 + 历史 `expired` + 错误横幅；`EDIT_LOCKED`/`EDIT_SCOPE_VIOLATION`/`EDIT_CANDIDATE_UNRENDERABLE` 走错误横幅与草稿诊断；「修正并重新生成」保留。
- **新增加性字段**：`draft.editId`、`draft.editDisplay`、`draft.modelParams`、`plan.model.params`、`editPlan.model.params`、`GET /agent/edits` 的 `historyGeneration`、删除历史的 `historyGeneration`/`clearedEditIds`、`edit.started.referenceEdit`/`editHistoryCount`、`SoundEditNodeFieldChange.unit/moduleId`。旧字段与语义未破坏。
- **测试入口**：`tests/iterative-edit/test_edit_isolation.py`（18）、`test_model_parameters.py`（8）、`tests/anae-editor/*`（Node 868）；浏览器 `--scenario iterative-editing`（22 项功能 + 1 环境，41 张截图）。
