# Agent SDK Programming 契约（M3-02c，草案 v1；M3-03 加性扩展）

模型只产出受限结构化图操作，宿主校验后通过公开 Python SDK 构造草稿；模型生成的任何源码
都不执行。M3-03 起草稿由独立隔离进程构建并由宿主二次校验，执行证据/预览/应用规则见
[agent-script-execution.md](agent-script-execution.md)；完整多轮局部修改属 M3-05，撤销/历史版本属 M3-11。

## 允许的操作（单批 1–128 条，未知操作整批拒绝）

- `{"type":"node.add","node":{id,moduleId,moduleVersion,layerId,parameters}}`
- `{"type":"connection.add","connection":{id,from:{nodeId,portId},to:{nodeId,portId}}}`
- `{"type":"parameter.set","nodeId","parameterId","value"}`
- `{"type":"output.set","output":{nodeId,portId}|null}`

模块、版本、端口和参数范围只来自宿主提供的真实模块目录；SDK 校验失败返回
`DRAFT_INVALID` 与诊断。单轮一次模型生成、不自动重试；宿主已有更严格上限时从严。

## 模型输出

```json
{"summary":"一句话声音设计说明","operations":[ ... ]}
```

## HTTP

### `POST /api/anae/v1/projects/{sessionId}/agent/draft`

请求：`{instruction, conversationId?, profileId?, expectedGraphRevision?}`。
成功返回 `{draft, conversation, events, model, provider, usage, latencyMs}`：

```text
draft = {draftId, conversationId, instruction, summary, operations[], operationCount,
         code, diff, baseGraphRevision, draftGraphRevision, model, provider, usage,
         latencyMs, createdAt, status:"created"}
events = [{type:"agent.started"|"model.requested"|"model.completed"|"draft.created",
           at, payload}]
```

失败：`DRAFT_INVALID`（解析/未知操作/SDK 校验）、`DRAFT_EMPTY`、`DRAFT_OVER_BUDGET`、
`REVISION_CONFLICT`、`PROVIDER_*`。失败不修改工程。

### `POST /api/anae/v1/projects/{sessionId}/agent/drafts/{draftId}/apply`

`{expectedGraphRevision?}`。仅当草稿处于 `created` 且当前修订等于 `baseGraphRevision` 时，
以一次撤销事务应用；返回 `{draftId,status:"applied",revision,graph,receipt,history}`。
过期返回 `REVISION_CONFLICT`；重复应用返回 `DRAFT_NOT_PENDING`。

### `DELETE .../agent/drafts/{draftId}`

标记 `discarded`；不影响工程。

## 隐私与历史

草稿操作、摘要、代码和诊断可写入工程旁历史（draft 记录）；不保存隐藏推理、密钥或原始
请求日志。请求、草稿与基础修订通过会话/历史关联；M3-11 再提供完整版本浏览与回滚。

## M3-03 草稿执行记录 `execution`（加性字段）

草稿记录新增**可选** `execution` 对象；M3-02 旧草稿没有该字段仍可预览/应用/丢弃。该对象是
执行证据，不是工程权威、不是撤销栈。规范形状与停止原因见
[agent-script-execution.md](agent-script-execution.md) §7.2–§7.3；此处只固定公开字段：

```text
execution = {
  taskId, mode,                                    # "exec-…", "build"
  isolation: {mode, verified, warnings[]},         # appcontainer | job_limited
  baseGraphRevision, baseDefinitionRevision, graphId,
  attempts: [ {attempt, repair, outcome, modelLatencyMs, usage, durationMs, diagnostics[]} ],
  repair: {budget, used, stopReason},
  resources: {wallMs, cpuMs, peakMemoryBytes, outputBytes},
  startedAt, finishedAt, durationMs, stopReason,
  codeSha256, graphSha256
}
```

- `attempts` 最多 2 条（硬上限 2 次模型调用）；`repair.budget` 为额外模型调用预算（0–1），
  `used` 已用次数，`stopReason` 为 `completed`/`budget_exhausted`/`not_repairable`/`cancelled`/
  `limit_exceeded`/`isolation_unavailable`/`revision_expired`/`internal_error`。
- `attempts[].usage` 使用 camelCase 计数（`inputTokens`/`outputTokens`/`totalTokens`/
  `reasoningTokens`，与历史 §4.7 同形），`null` 表示未报告；不得补造数值。
- `isolation.detail`（宿主路径/容器 SID 等）是内部诊断，**不得**进入公开草稿、事件或历史。
- `codeSha256`/`graphSha256` 为 64 位小写 hex；`startedAt`/`finishedAt` 为 UTC ISO-8601。
- 事件 `execution.started`/`execution.completed`/`execution.failed` 的 `isolation`/`limits`/
  `resources` 与本对象同名字段一致，见 [agent-execution-events.md](agent-execution-events.md) §5。

## `POST /api/anae/v1/projects/{sessionId}/agent/drafts/{draftId}/preview`

用现有原生引擎从**未应用**的候选工程渲染试听，不写权威工程、不推进修订、不改变草稿状态。

请求：body 可省略或为 `{}`。M3-03 不开放渲染选项，未知字段返回 422 `INVALID_SCHEMA`；
渲染参数固定为工程 `preview` 的默认值（0.5 s、48 kHz、mono）。

成功：`200 audio/wav`（unscaled；浏览器在用户手势后低音量播放），响应头：

| Header | 含义 |
| --- | --- |
| `X-ANAE-Wav-Sha256` | WAV 内容 sha256（小写 hex） |
| `X-ANAE-Frames` | 渲染帧数 |
| `X-ANAE-Graph-Revision` | 渲染所用候选图修订（`graphRevision`） |
| `X-ANAE-Draft-Id` | 被预览的草稿 id |

失败：

| HTTP | code | 场景 |
| --- | --- | --- |
| 404 | `DRAFT_NOT_FOUND` | 草稿不存在，或不属于当前 session（不得用 403 泄露存在性） |
| 409 | `REVISION_CONFLICT` | 草稿基线 `baseGraphRevision`/`baseDefinitionRevision` 与当前会话不一致（草稿置 `expired`） |
| 409 | `DRAFT_NOT_PENDING` | 草稿不是 `created`（已应用/已丢弃/已过期） |
| 422 | `INVALID_SCHEMA` | 请求 body 非空对象或含未知字段 |
| 500 | `INTERNAL` | 渲染/宿主内部失败（不含堆栈/路径） |

规则：预览前必须做与应用相同的基线校验；草稿没有 `execution` 时按 `draft.operations` 在当前
文档上重建候选（缺失 `execution` 不是错误）；预览失败不得标记草稿为已应用，也不得写历史音频。

## `POST /api/anae/v1/projects/{sessionId}/agent/drafts/{draftId}/apply`（增强）

请求：`{expectedGraphRevision?, expectedDefinitionRevision?}`（可选，二者都存在时以宿主会话为准）。

成功返回（在原 `{draftId, status:"applied", revision, graph, receipt, history}` 上**加性**增加完整
草稿记录）：

```text
{ draftId, status: "applied", draft: <应用后的草稿记录，status="applied">,
  graph, revision, receipt, history }
```

`receipt`/`history` 来自同一次 `graph.apply` 事务；若当前 SDK 只暴露 graph，宿主返回 `null` 而**不是**
伪造成败依据（M3-02 已知差距，见 `work/m3-03-audit/audit.md` §4）。应用失败/取消不改变工程、
修订、事件游标与撤销栈。

### 应用时重新校验清单（宿主必须全部通过）

1. **会话身份**：草稿的 `sessionId` 必须等于路由 `sessionId`，否则 404 `DRAFT_NOT_FOUND`。
2. **基线修订**：当前 `graphRevision` 与 `definitionRevision` 必须分别等于草稿的
   `baseGraphRevision`（以及 `execution.baseDefinitionRevision`，旧草稿缺省时只校验图修订）；
   不一致 → 409 `REVISION_CONFLICT`，草稿标记 `expired`，不应用。
3. **草稿状态**：必须是 `created` 且未过期；已应用/已丢弃/已过期 → 409 `DRAFT_NOT_PENDING`。
4. **锁**：以 Core 的节点锁/层锁规则复核目标节点与输出引用；`LOCKED_SCOPE` → 423，草稿保持
   `created` 供用户解锁后重试。
5. **白名单再校验**：用当前实时模块目录与当前图重新执行 `validate_operations`（模块/版本/参数/
   端口/层/结构）；失败 → 422 `DRAFT_INVALID`（带诊断），不应用。
6. **无待提交 UI 脚本改动**：若 Studio 仍有未保存/未应用的脚本或文档改动，拒绝应用并提示先
   保存/丢弃；返回 409 `REVISION_CONFLICT`，不得基于过期文档提交。
7. **一次事务**：通过后以 `command_id = "agent-draft-" + draftId`、`expected_revision`=当前
   `graphRevision`、`record_history=true` 提交**一个** `graph.apply`，撤销一步恢复；重放同
   `command_id` 返回已存结果而非二次应用。

## 修复预算与环境配置（M3-03）

完整上限表与语义见 [agent-script-execution.md](agent-script-execution.md) §4；默认值：

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `ANAE_EXECUTION_REPAIR_BUDGET` | `1` | 自动修复的额外模型调用次数（0–1；硬上限 2 次模型调用） |
| 隔离要求 | 始终开启 | 无关闭开关：只接受已验证 AppContainer，否则拒绝执行（测试可用 `ANAE_EXECUTION_TEST_FORCE_UNAVAILABLE=1` 强制拒绝） |
| `ANAE_EXECUTION_WALL_SECONDS` | `15` | 墙钟上限（秒，≥0.5） |
| `ANAE_EXECUTION_CPU_SECONDS` | `8` | CPU 上限（秒，≥1） |
| `ANAE_EXECUTION_JOB_MEMORY_MB` | `512` | Job 内存（MiB，≥16） |
| `ANAE_EXECUTION_PROCESS_MEMORY_MB` | `384` | 单进程内存（MiB，≥16） |
| `ANAE_EXECUTION_ACTIVE_PROCESSES` | `1` | 活动进程数上限（1 = 禁止派生子进程） |
| `ANAE_EXECUTION_OUTPUT_BYTES` | `262144` | stdout+stderr 字节上限（≥4096） |

预算耗尽时返回 `DRAFT_REPAIR_BUDGET_EXHAUSTED` + 最近诊断，并提供“修正并重新生成”入口；取消、
权限/凭据拒绝、修订过期、资源超限、隔离不可用、结果不一致不自动修复。执行记录、事件与历史
中的 `repair.budget/used/stopReason` 必须如实反映实际发生的调用，不得把预算写成“已修复”。

## M3-05 局部编辑的操作白名单（加性）

创建流程仍使用原有六类操作；**局部编辑模式**在同一白名单上增加两类删除操作，共八类：

- `{"type":"node.remove","nodeId":"…"}`：删除节点。仅当该节点在编辑计划 `targets.removeNodes`
  中声明、未锁定、且它的所有连线已在同一批（或已不存在）、没有时间线事件/输出引用时允许；
  删除输出节点必须同批 `output.set` 指向新输出；不能与 `node.add` 复用同一 id。
- `{"type":"connection.remove","connectionId":"…"}`：删除连线。仅当该连线在
  `targets.removeConnections` 中声明；涉及锁定节点的连线拒绝（`LOCKED_SCOPE`）。

其余规则：

- 宿主校验新增 `enforce_locks=True`：`parameter.set`/`envelope.set`/`connection.add`/
  `connection.remove`/`node.remove`/`output.set`/`timeline.add` 涉及锁定节点或锁定层内节点时
  在隔离构建前就给出 `LOCKED_SCOPE`（`repairable=false`）。
- `validate_operations` 的未知操作/未知参数/非数字/越界/包络非自增/不可自动化的诊断补齐了
  `code` 字段（此前若干分支缺少 `code` 会触发内部错误）；`node.remove`/`connection.remove`
  的 `NODE_IN_USE` 提示要求先删连线或保留节点。
- 隔离执行 `run_build(..., allowed=...)` 使用调用方传入的编辑白名单；创建流程不传，仍为六类。
- 局部编辑不改变「模型只输出受限结构化操作」这一根本约束：宿主仍独立校验、隔离构建、
  二次校验，并在构建后核对真实差异（见 [SoundEditPlan](sound-edit-plan.md) §5）。
