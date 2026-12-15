# ANAE SoundEditPlan 契约 · v1

> 状态：M3-05 实施。契约代号 `anae-sound-edit-plan/1`，格式版本 `schemaVersion: "1.0"`。
> 机器可读定义：[`sound-edit-plan.v1.schema.json`](sound-edit-plan.v1.schema.json)（`$id: urn:anae:contract:sound-edit-plan:v1`）。
> 实现在 `services/anae-api/anae_agent/editplan.py`；TypeScript 视图在
> `packages/anae-api-client/src/edit-plan.ts`；公开样例在
> [`examples/sound-edit-plan-{metal,structure,clarify}.v1.json`](examples/)。
> 关联：[SoundPlan 契约](sound-plan.md)、[工程创作历史契约](agent-project-history.md)、
> [ADR 0014](../adr/0014-iterative-local-editing.md)。

## M3-05b · 编辑计划提示词、共享影响与参数

编辑计划提示词附带 `SoundEditPlan 允许字段` 摘要（禁止自造 `editId`、`status`、
`appliedRevision`、`scopeCheck`、`planMapping` 等宿主字段）、合法形状示例与目录范围
摘要，并继续由宿主完整校验、范围/保留/共享/锁核对。真实模型验证补充：

- **共享影响提示**：宿主按当前工程真实连线与已应用计划映射，计算每个位于多条逻辑声层
  输出路径上的节点及 `affectsLayerIds`，写进编辑提示词；修改/删除这些节点必须在
  `sharedImpact` 声明（`effect=modifies` 或 `additive`）。
- **preserve 约束**：`preserve.layers` 只能写逻辑声层 layerId（不是工程 layer `main`）；
  不得把 `targets` 中的节点/参数同时写进 preserve。
- **输出形状**：`expectedChanges` 必须是对象数组 `{target,before,after,reason}`；
  `assumptions[].value` 必须是字符串。
- **有限修复**：编辑计划解析/校验失败，或仅因 `EDIT_SHARED_IMPACT_UNDECLARED` 预检被拒时，
  最多 1 次自动修复（`edit.plan.repair.started` / `edit.plan.repaired`）；诊断会给出必须
  补的 `sharedImpact` 对象（含 nodeId、affectsLayerIds）。锁/保留/不支持版本等非修复项
  不交回模型，直接 `edit.plan.failed`。
- `model.params` 增加 `thinking`、`thinkingSource`、`timeoutMs`、`timeoutSource`、
  `jsonMode` 加性字段；`maxTokensSource` 增加 `default-thinking`。编辑阶段默认关闭思考
  并使用 JSON 模式，超时见 `agent-model-provider.md` 的阶段策略表。

## 1. 定位

SoundEditPlan 描述**一轮局部修改**：用户想改什么、允许改哪些对象、明确要求保留什么、
修改共享结构会影响谁、预期发生什么变化。它**不是**第二套工程表示：

- 工程实际状态始终由 SoundGraph（工程文档）决定；
- 编辑计划只做目标、约束与差量的声明；
- 宿主用 `check_edit_scope` 把**真实候选工程**与**真实当前工程**做语义对比，
  超出声明范围的差异一律拒绝；模型自报的范围不算数；
- 原始 SoundPlan 记录保持不可变；编辑完成后，宿主把原计划的映射**重新核对**到新工程，
  并把结果放进编辑记录（`editPlan.planMapping`），不篡改原计划正文或原始修订。

## 2. 输入边界：没有整图替换

`intent.editType` 只能是 `parameter`、`envelope`、`structure`、`clarify`。
没有 `replace`：局部编辑不能重建整个工程。模型若返回整图替换的操作批次，
宿主会按「未声明的新增/删除」拒绝（`EDIT_*_UNAUTHORIZED` / `EDIT_NEW_NODE_UNDECLARED`），
修复预算耗尽后不生成草稿、不写工程。

## 3. 字段

### 3.1 `intent`

| 字段 | 说明 |
| --- | --- |
| `summary` | 必填，一句话说明本轮修改 |
| `editType` | `parameter` / `envelope` / `structure` / `clarify` |
| `requestText` | 用户原话，**由宿主写入**，不采信模型复制 |

### 3.2 `clarification`

信息不足以唯一确定目标时使用：`{"needed": true, "question": "...", "candidates": [{kind, id, label, reason}]}`。
此时 `editType` 必须是 `clarify`，`targets` 必须为空；宿主发出 `edit.clarification` 事件并以
`EDIT_CLARIFICATION` 失败收尾，**不调用生成、不写工程**。

### 3.3 `targets`（本轮允许改什么）

| 字段 | 说明 |
| --- | --- |
| `layers` | 逻辑声层 id（来自已应用 SoundPlan；没有计划时用节点定位）；宿主解析出节点 |
| `nodes` | 目标节点（真实存在） |
| `parameters` | `{nodeId, parameterId, change, expectedValue?, reason}`；改哪个参数必须逐个列出 |
| `envelopes` | `{nodeId, parameterId, expectedPoints?, reason}`；只能用于 `automatable=true` 的参数 |
| `newNodes` | `{nodeId, moduleId, moduleVersion, layerId?, purpose}`；模块必须来自真实目录 |
| `removeNodes` | `{nodeId, reason}`；不允许与新增节点同 id |
| `newConnections` | `{connectionId, from, to, reason}`；端口方向必须匹配 |
| `removeConnections` | `{connectionId, reason}` |
| `output` | 要改的输出端点，或 `null` |

`targets` 即授权范围：候选工程里任何不在其中的新增、删除、参数/包络变化、模块变化、
层变化、时间线变化都会被判违规。等价实现（例如计划外辅助节点）**不被接受**：
局部编辑只做声明过的事。

### 3.4 `preserve`（明确要求保留什么）

| 字段 | 含义 |
| --- | --- |
| `layers` | 逻辑声层：其节点自身的模块/参数/包络不变，输入连线不变，到输出的路径仍存在且只经过未修改的节点/连线 |
| `nodes` | 节点：模块/参数/包络/层不变，输入连线不变 |
| `parameters` | 指定参数数值不变 |
| `connections` | 指定连线端点不变 |

保留判定在**真实候选工程**上做。被保留声层的路径经过被修改的共享节点（如共享输出增益、
共享混音增益）会判 `EDIT_PRESERVE_VIOLATION`；新增输入接到共享混音（已声明为 additive、
只增加容量/输入）不改已有信号，不算破坏保留。

### 3.5 `sharedImpact`（共享结构影响）

`[{nodeId, effect: "additive" | "modifies", affectsLayerIds, reason}]`。

- `modifies`：会改变已有信号或路径（如共享输出增益、共享效果参数）。所有经过它的声层都受影响；
  若其中有被保留的声层，宿主在**生成前**就阻断（`EDIT_SHARED_IMPACT_ON_PRESERVED`）。
- `additive`：只增加输入/混音容量，不改变已有输入的路由与增益。宿主会核实：该节点确为共享节点、
  只新增了连线、只改了容量类参数（当前为 `anae.mixer.inputs`）、没有删改既有连线；
  核实通过才按 additive 处理，否则按 modifies 判定。
- 修改会影响目标之外的声层，却未在 `sharedImpact` 中声明时，判 `EDIT_SHARED_IMPACT_UNDECLARED`
  （进入修复预算）。

### 3.6 其余字段

- `expectedChanges`：`[{target, before?, after?, reason?}]`，给用户看的预期变化；
- `constraints`：`{hard: [...], soft: [...]}`，用户明确要求与偏好；
- `assumptions`：`[{field, value, reason?}]`，模型自行补全的假设，与 `constraints` 分开；
- 宿主字段（只能宿主写）：`editId`（`edit-<16 hex>`）、`editRevision`、`createdAt`、`status`、
  `project`、`conversationId`、`requestId`、`taskId`、`runId`、`baseGraphRevision`、
  `baseDefinitionRevision`、`draftId`、`appliedRevision`、`appliedAt`、`appliedPlanId`、`model`（M3-05a 起含加性 `params`：`{stage, maxTokens, temperature, topP, maxTokensSource, temperatureSource, clamped}`，优先级同 SoundPlan 的 `model.params`）、
  `diagnostics`、`scopeCheck`、`planMapping`。模型写了也会被丢弃。

## 4. 宿主校验（`validate_edit_plan`）

校验对象：真实模块目录、当前真实图、已应用 SoundPlan（仅用于解析逻辑声层）。检查内容：

1. 结构、枚举、长度上限、标识符形状；
2. 逻辑声层存在且在当前图中有节点；节点/参数/包络/模块/端口真实存在；
3. 参数 `expectedValue` 在目录范围内；包络点严格递增且在范围内；
4. 新增节点 id 不重复、不与已有/删除节点冲突；新连线端口方向与存在性；
5. 锁定：目标节点、目标声层含锁定节点、新增/删除/连线涉及锁定节点 → `EDIT_LOCKED`；
6. `preserve` 与 `targets` 自相矛盾 → `EDIT_PRESERVE_CONFLICT`；
7. 估算图操作数 ≤ 128；计划体积 ≤ 128 KiB；
8. `clarify` 计划不得同时声明 targets。

校验失败以 `EditPlanError` 返回，带结构化诊断（`code`/`path`/`message`/`suggestion`/`repairable`）。

## 5. 范围核对（`check_edit_scope`）

输入：当前图、候选图、已校验的编辑计划、已应用 SoundPlan。先做**语义差异**
（`semantic_diff`：按 id 比较模块/版本/层/锁定、逐参数值（容差 1e-6）、包络点、连线端点、
输出、层、时间线；忽略序列化顺序与时间戳），再逐项判定：

| 违规码 | 场景 |
| --- | --- |
| `EDIT_PARAMETER_CHANGE_UNAUTHORIZED` | 改了未声明的参数 |
| `EDIT_ENVELOPE_CHANGE_UNAUTHORIZED` | 改了未声明的包络 |
| `EDIT_NEW_NODE_UNDECLARED` / `EDIT_NEW_NODE_MISMATCH` | 新增节点未声明或模块不符 |
| `EDIT_NODE_REMOVAL_UNAUTHORIZED` | 删除未声明节点 |
| `EDIT_NEW_CONNECTION_UNDECLARED` / `EDIT_NEW_CONNECTION_MISMATCH` | 新增连线未声明或端点不符 |
| `EDIT_CONNECTION_ENDPOINT_UNAUTHORIZED` | 新连线端点是未授权的既有节点 |
| `EDIT_CONNECTION_REMOVAL_UNAUTHORIZED` | 删除未声明连线 |
| `EDIT_CONNECTION_CHANGE_NOT_ALLOWED` | 原地改既有连线端点（应删旧+新增） |
| `EDIT_MODULE_CHANGE_NOT_ALLOWED` / `EDIT_LAYER_CHANGE_NOT_ALLOWED` | 改已有节点模块/工程层 |
| `EDIT_OUTPUT_CHANGE_UNAUTHORIZED` / `EDIT_OUTPUT_CHANGE_MISMATCH` | 未声明或与声明不符地改输出 |
| `EDIT_TIMELINE_CHANGE_NOT_ALLOWED` | 局部编辑改时间线事件 |
| `EDIT_LOCKED` | 改了/删了锁定内容或涉及锁定节点的连线/输出 |
| `EDIT_PRESERVE_VIOLATION` | 保留约束不成立 |
| `EDIT_SHARED_IMPACT_UNDECLARED` | 影响其他声层但未声明共享影响 |
| `EDIT_SHARED_IMPACT_ON_PRESERVED` | 修改会影响要求保留的声层/节点 |
| `EDIT_NO_CHANGE` | 候选与当前完全一样（空操作） |

影响分析的口径（`_impact_analysis`）：改一个叶子节点只影响它自己和它的下游；
改共享节点/输出影响所有经过它的声层；新增/删除连线改变目标节点的输入；
additive 共享节点不影响已有信号。

`check_edit_scope` 返回 `{passed, violations, diff, preserve, sharedImpact, summary,
affectedNodeIds, affectedLayerIds, affectedGraphLayers}`。`scope_diagnostics` 把违规翻译成
生成步骤可用的修复诊断。

## 6. 生命周期

| 阶段 | 宿主行为 |
| --- | --- |
| 校验 | `status: "validated"`；`edit.dependencies.checked`（锁定/共享预检） |
| 生成前阻断 | 预检发现保留冲突或未声明共享影响 → 不发 `edit.plan.created`，不发 `sound-edit-program` 调用 |
| 构建后核对 | 失败 → 用同一修复预算（1 次）重试；预算耗尽 → `EDIT_SCOPE_VIOLATION`，不生成草稿 |
| 草稿 | `draft.mode="edit"`、`editId`、`editPlan`、`editDiff`、`editScope`、`editNotes` |
| 应用 | 一次工程事务；`edit.status="applied"`、`appliedRevision`/`appliedAt`；原 SoundPlan 正文与 `appliedRevision` 不变，映射更新为当前图；编辑草稿的过期/丢弃/冲突不推进原 SoundPlan 生命周期（I-024，M3-05a） |
| 丢弃/过期 | `edit.status="discarded"` / `"expired"`；旧修订试听/应用返回 409 |
| 指代解析 | M3-05a：展示历史（`GET /agent/edits`）完整保留；模型只收到 `select_reference_edit` 选出的**一条**参考：`status=applied`、同 `conversationId`、`appliedRevision ≤ 当前图`、目标节点仍存在，且记录后的 after 值与实时图一致为 `state=applied`、被撤销/手改为 `state=modified`；丢弃/失败/过期/新对话/他工程/目标已删均不进入模型提示 |
| 展示字段 | `model.params`（加性）记录本次编辑规划调用实际参数；草稿响应含 `editDisplay`（宿主从真实目录/图计算：目标单位与前后值、声层、保留、共享影响），见 `agent-sdk-programming.md`/`anae-http-api.md` |

## 7. 版本与兼容

- 未知 `schemaVersion` 的计划不被猜测；历史中的旧记录按原样只读保留；
- 新增字段一律可选；旧历史没有 `edits` 仍然合法可读；
- 本契约自 M3-05 起新增，不存在「旧版本计划」需要迁移；
- M3-04 客户端不读取 `edits`/`editPlan`，忽略未知字段不受影响（加性变更）。
