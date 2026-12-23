# SoundPlan 契约 v1（M3-04）

2026-12-14 · 状态：Programmer 实现中，待 Tech Leader 复验

一份 **SoundPlan** 描述「这次应该做成什么样的声音」，是 Agent 在写任何图操作之前
的设计意图。它不是工程真源：工程文档（`.soundgraph`）仍然是工程内容的唯一权威，
SoundGraph 仍然是可执行声音程序的公共表示，SoundPlan 只是绑定到某个基础修订的一次
**提议**。

```text
用户需求 → 意图路由 → 读取工程与真实模块目录 → SoundPlan（模型）
        → 宿主校验 → 受限图操作生成（模型，输入是已校验计划）
        → 宿主操作校验 → 隔离执行 → 计划↔候选工程映射核对
        → 草稿（试听/差异/应用）→ 用户确认 → 写入工程 + 保存计划
```

契约代号 `anae-sound-plan/1`，格式版本 `schemaVersion: "1.0"`。这里有两个互不相干的
版本号：

| 字段 | 含义 | 谁决定 |
| --- | --- | --- |
| `schemaVersion` | 计划**格式**版本，只有破坏性形状变化才升 | 契约 |
| `planRevision` | 某一份计划内容的**修订**号（同一 `planId` 的第几次写入） | 宿主 |

## M3-05b · 模型字段表、范围摘要与一次计划修复

真实模型验证发现：只描述设计目标不足以让模型写出宿主可接受的 `SoundPlan`；
模型会自造 `id`/`type`/`params`/`amplitudeEnvelope` 等字段，或写出目录范围外的
参数（例如 `anae.modal-resonator.frequency` > 2000 Hz）。计划提示词现已包含：

- `SoundPlan 最小字段表`（与 `soundplan.py` 的允许键集合一致，列出宿主会拒绝的
  常见自造字段）与一个合法形状示例；`schemaVersion` 仍由宿主默认/校验。
- 数值与枚举约束（pitch 范围非负、`amplitude.envelope` 枚举、assumptions 值为
  字符串、无音高层可省略 `pitch` 等）。
- 由**真实模块目录**动态生成的 `目录参数范围摘要`（不是固定配方）。
- 生成提示词另附当前工程真实 layer id 与**既有节点 id**，明确逻辑声层不是
  SoundGraph layer，`node.add.layerId` 只能取工程 layer（通常为 `main`），且禁止对
  既有节点 id（如 `sine-1`）再次 `node.add`。
- 计划中的 `nodes`/`sharedNodes` 只能声明**新增**节点；与当前工程已有节点 id 冲突会报
  可修复的 `PLAN_NODE_ID_CONFLICT`，避免问题拖到生成阶段耗尽修复预算。
- `layers[].relations[].layerId` 只能引用本计划 `layers` 中声明的其他逻辑声层；不能引用
  自己，也不能引用 `sharedNodes`/`nodes` 的 id（如 `mix`）。

解析失败使用独立错误码：`PLAN_EMPTY_CONTENT`、`PLAN_JSON_MISSING`、
`PLAN_JSON_INVALID`、`PLAN_NOT_OBJECT`、`PLAN_WRONG_KIND`；宿主校验失败仍为
`PLAN_INVALID` 并带字段路径诊断。计划阶段最多调用 **2 次**：首轮失败后发
`plan.repair.started`，把上一轮正文与宿主诊断交给 `plan-repair` 阶段（思考关闭、
JSON 模式、6000 tokens）；修复后仍须完整解析与校验，通过则发 `plan.repaired`
并继续，失败则 `plan.failed` + `draft.failed`，不写工程。

`model.params` 在既有字段外增加 `thinking`、`thinkingSource`、`timeoutMs`、
`timeoutSource`、`jsonMode`；`maxTokensSource` 新增 `default-thinking`（仅在用户
显式开启思考、宿主自动放大预算时出现）。这些字段均为加性字段。

## 1. 身份与状态（宿主决定，模型不得伪造）

模型输出里出现下列字段一律被丢弃，由宿主重建：

`planId`、`planRevision`、`createdAt`、`status`、`project`、`draftId`、
`appliedRevision`、`appliedAt`、`taskId`、`runId`、`support`、`diagnostics`、
`mapping`、`model`。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `planId` | `plan-[0-9a-f]{16}` | 宿主生成，全局唯一 |
| `schemaVersion` | `"1.0"` | 格式版本 |
| `planRevision` | int ≥ 1 | 计划修订 |
| `createdAt` | ISO-8601 UTC | 计划写入时间 |
| `project.sessionId` / `project.graphId` / `project.fileName` | string | 工程身份 |
| `conversationId` | string \| null | 会话关联 |
| `requestId` | string \| null | 用户请求关联（`req-…`） |
| `taskId` | string \| null | 草稿任务（`draft-task-…`） |
| `runId` | string \| null | Agent 运行 |
| `baseGraphRevision` / `baseDefinitionRevision` | int ≥ 0 | 计划所基于的修订 |
| `draftId` | string \| null | 由该计划生成的草稿 |
| `appliedRevision` / `appliedAt` | int \| null / ISO \| null | 应用后的工程修订与时间 |
| `status` | `validated` \| `applied` \| `discarded` \| `expired` | 计划生命周期 |
| `model` | `{model, provider, route, latencyMs, usage, synthetic, params?}` | 真实调用信息，`null` 表示未报告；`params`（M3-05a 加性可选）记录本次调用实际使用的生成参数：`{stage, maxTokens, temperature, topP, maxTokensSource, temperatureSource, topPSource, clamped}`，来源优先级为「服务端安全上限 > 用户 profile 设置（越界钳制并记入 `clamped`）> 任务默认值」 |

`model.usage` 用 camelCase 计数（`inputTokens`/`outputTokens`/`totalTokens`/`reasoningTokens`），
`null` 表示该 provider 没有报告。M3-04 曾把 Provider 适配器的原始形状
（`input_tokens`/`output_tokens`/`reported`/`synthetic`）写进计划，M3-04a 起由宿主编成规范计数；
**旧计划仍保留原键，读取端必须同时接受两种形状**（Schema 的 legacy 分支）。
`model.synthetic` 为 `true` 表示计数来自确定性 Mock Provider，不是真实账单。

`status` 只由宿主推进：校验通过即 `validated`；用户应用为 `applied`；丢弃或草稿过期
为 `discarded` / `expired`。被拒绝或取消的计划**不持久化**，只在事件里出现
（`plan.failed` / `plan.cancelled`）。

## 2. 设计目标 `intent`

```jsonc
{
  "summary": "一句话设计摘要（≤400）",
  "requestText": "用户原话（≤4000；可选，宿主总是用真实指令覆盖）",
  "designType": "oneshot" | "procedural",
  "durationSeconds": 0.02…60 | null,
  "sources": ["metal"],                        // ≤6
  "material": "steel",
  "physicalBehavior": "被硬物短促敲击后自由衰减",
  "useCase": "游戏交互反馈",
  "style": "清脆、明亮",
  "spatial": "近场，少量房间感",
  "constraints": [{"kind": "hard"|"soft", "text": "…", "source": "user"|"model"}],  // ≤12
  "assumptions": [{"field": "material", "value": "steel", "reason": "用户只说了金属"}]  // ≤8
}
```

`constraints.source` 与 `assumptions` 分开表达：前者是「明确要求」（用户或模型提出的
约束条款），后者是「模型补全的假设」。**禁止把假设写成已测得的声学事实**——数值目标放
在 `targets`，措辞明确是设计目标。

## 3. 声学目标 `targets`（可选字段，按需选用）

全部字段可省略；单位写进字段名，数值必须是有限值并落在声明范围内。

| 字段 | 范围 | 单位 |
| --- | --- | --- |
| `fundamentalHz` | 20–8000 | Hz |
| `pitchMotion` | `steady`/`rising`/`falling`/`oscillating`/`random` | — |
| `pitchRangeSemitones` | 0–48 | semitone |
| `spectrum.lowHz` / `spectrum.highHz` | 20–20000，low < high | Hz |
| `spectrum.centroidStartHz` / `centroidEndHz` | 20–20000 | Hz |
| `noiseRatio` | 0–1 | ratio（噪声成分占比） |
| `inharmonicity` | 0–1 | ratio（非谐波程度） |
| `attackMs` / `decayMs` / `sustainMs` / `releaseMs` | 0–30000 | ms |
| `peakDbfs` | −60–0 | dBFS |
| `distanceMeters` | 0–200 | meters |
| `space` | `{kind, wetRatio}`，kind ∈ `dry`/`room`/`hall`/`outdoor`/`custom` | wetRatio 0–1 |
| `randomness` | `{kind, seed, timingJitterMs, levelJitterDb, pitchJitterSemitones}`，`kind=seeded` 必须有 `seed` | ms / dB / semitone |

这些是**设计目标**，不是测量结果。真实音频分析属 M3-06。

## 4. 声层 `layers`

一个计划可以有 1–8 个逻辑声层；简单声音可以只有一层。**禁止在生产代码里按关键词
硬编码声层配方** —— 声层由模型按需求生成。

```jsonc
{
  "layerId": "metal-resonance",          // ^[a-z][a-z0-9-]{1,31}$，计划内唯一
  "name": "金属共振",
  "role": "不同频率的非谐波模态共振",
  "designNote": "可见的设计说明",
  "sourceType": "modal resonance",
  "pitch": {"fundamentalHz": 420, "motion": "falling", "rangeSemitones": 0},
  "timbre": "明亮、金属感",
  "spectrumHz": {"lowHz": 300, "highHz": 9000},
  "transientMs": {"attackMs": 1, "decayMs": 700},
  "amplitude": {"peakDbfs": -6, "envelope": "percussive"},
  "time": {"startSeconds": 0, "durationSeconds": 1.2, "loop": false},
  "relations": [{"layerId": "impact-transient", "kind": "feeds"}],
  "candidateModules": ["anae.modal-resonator@0.1.0"],
  "nodes": [{"nodeId": "metal-low", "moduleId": "anae.modal-resonator",
             "moduleVersion": "0.1.0", "parameters": {"frequency": 420}}],
  "sharedNodeIds": ["metal-mix"],
  "support": "wired" | "partial" | "unsupported",   // 宿主决定
  "supportReason": "…"
}
```

- `relations.kind` ∈ `feeds` / `layers` / `modulates` / `decorates` / `shares-bus`。
- `candidateModules` 必须写成 `id@version` 且来自真实目录。
- `nodes` 是这一层的**候选节点提议**：`nodeId` 稳定、计划内唯一，最多每层 12 个。
  逻辑声层与 SoundGraph 的 `layer`（工程层）**不要求一一对应**。
- 多个声层可以共用 `sharedNodes`（混音器、总线、后处理），引用写进 `sharedNodeIds`。
- `nodes[].envelopes` 是 `{参数 id: [{timeSeconds, value}…]}`；时间点必须严格递增，
  值必须落在参数范围内，且只有 `automatable: true` 的参数允许包络。

## 5. 图提议 `sharedNodes` / `connections` / `output`

```jsonc
"sharedNodes": [{"nodeId": "metal-mix", "moduleId": "anae.gain",
                 "moduleVersion": "0.1.0", "parameters": {"gain": 0.6}}],
"connections": [{"connectionId": "wire-low-mix",
                 "from": {"nodeId": "metal-low", "portId": "audioOut"},
                 "to": {"nodeId": "metal-mix", "portId": "audioIn"}}],
"output": {"nodeId": "metal-mix", "portId": "audioOut"}
```

端口必须真实存在于该模块定义中。声明了节点就必须给出 `output`。

## 6. 时间行为 `timeline`

```jsonc
"timeline": [
  {"stageId": "charge",  "label": "低频蓄力",       "startSeconds": 0.0, "endSeconds": 1.5, "layerIds": ["power-base"]},
  {"stageId": "ignite",  "label": "动力启动",       "startSeconds": 1.5, "endSeconds": 3.0, "layerIds": ["power-base", "drive"]},
  {"stageId": "cruise",  "label": "进入稳定运行",   "startSeconds": 3.0, "endSeconds": 5.0, "layerIds": ["cruise"]}
]
```

宿主校验：`startSeconds` 单调递增、`endSeconds > startSeconds`、阶段与声层时间不得
超出 `intent.durationSeconds`、`stageId` 唯一、`layerIds` 引用真实存在。

## 7. 动态行为

`designType` 由模型按需求判断（用户也可以明说）。**不要求用户手动选择模式。**

- `oneshot`：一次性音效，用 `intent.durationSeconds` + 包络 + 阶段描述。
- `procedural`：程序化动态资产。必须给出 `procedural` 段与至少一个 `controls`。

```jsonc
"controls": [{
  "controlId": "rpm", "label": "RPM", "kind": "continuous",   // continuous|event|state
  "unit": "rpm", "minimum": 700, "maximum": 7000, "default": 900,
  "smoothingMs": 120, "mappingText": "基频 30–220 Hz 随 RPM 线性上升",
  "affectsLayerIds": ["engine-base", "mechanical"]
}],
"procedural": {
  "continuous": true,
  "previewSeconds": 5.0,                 // 离线试听窗口（0.5–10）
  "previewConditions": [{"controlId": "rpm", "value": 3000}],
  "states": [{"stateId": "idle", "label": "怠速"}],            // ≤6
  "transitions": [{"from": "idle", "to": "accel", "seconds": 0.8}],  // ≤8
  "events": [{"eventId": "step", "label": "脚步触发", "controlId": null, "description": "…"}],
  "random": {"kind": "seeded", "seed": 11}
}
```

**持续运行时长 ≠ 试听窗口。** 程序化引擎不能因为试听用 5 秒 WAV 就按 5 秒一次性音效
设计；`previewSeconds` 只描述离线试听。

## 8. `support`：宿主对能力的诚实声明

`support` 由宿主写入，模型不能抬高：

```jsonc
"support": {
  "host": "anae-sound-plan/1",
  "contract": "anae-sound-plan/1",
  "features": {
    "nodeAndConnectionGraph": {"support": "wired", "detail": "…"},
    "staticParameters":      {"support": "wired", "detail": "…"},
    "parameterEnvelopes":    {"support": "wired", "detail": "…"},
    "scheduledEvents":       {"support": "wired", "detail": "…"},
    "internalModulation":    {"support": "partial", "detail": "…"},
    "externalContinuousControls": {"support": "unsupported", "detail": "…"},
    "externalEvents":             {"support": "unsupported", "detail": "…"},
    "stateTransitions":           {"support": "unsupported", "detail": "…"},
    "deterministicSeed":          {"support": "partial", "detail": "…"}
  },
  "unsupported": [{"feature": "externalContinuousControls", "reason": "…"}]
}
```

`externalContinuousControls`、`externalEvents`、`stateTransitions` 目前是
**不支持**：受限操作集里没有对外公开参数或事件入口。计划仍然可以写这些控制量（它们是
设计目标），但 `controls[].support` 会被宿主标成 `unsupported` 并给出原因，UI 必须显示
「待实现」，不得声称已实现实时控制。

## 9. 映射 `mapping`（宿主核对候选工程后写入）

```jsonc
"mapping": {
  "checkedAt": "2026-12-14T…Z",
  "graphRevision": 12,
  "draftId": "draft-…",
  "layers": [{
    "layerId": "metal-resonance",
    "status": "implemented" | "partial" | "missing" | "unsupported",
    "nodeIds": ["metal-low"],
    "missingNodeIds": [],
    "connectionIds": ["wire-low-mix"],
    "missingConnectionIds": [],
    "parameterTargets": [{"nodeId": "metal-low", "parameterId": "frequency",
                          "plannedValue": 420, "actualValue": 420, "status": "matched"}],
    "outputPath": true,
    "reason": ""
  }],
  "shared": {"nodeIds": ["metal-mix"], "status": "implemented"},
  "controls": [{"controlId": "rpm", "layerIds": ["engine-base"],
                "status": "unsupported", "wiredNodeIds": [], "reason": "…"}],
  "summary": {"implemented": 3, "partial": 0, "missing": 0, "unsupported": 0, "total": 3},
  "unmappedNodeIds": []
}
```

`unmappedNodeIds` 也是宿主写入：候选工程里存在、但计划没有声明归属的节点（例如模型自己
加的辅助增益）。它让「多出来的东西」可见，而不是悄悄忽略。

判定规则（宿主按真实候选图核对，**不相信模型的声明**）：

| 状态 | 条件 |
| --- | --- |
| `implemented` | 该层所有声明节点都存在、模块与版本一致、**声明的每个参数值与包络点都一致**、该层声明的连线两端节点与端口都与计划一致、所有节点都在通往输出的音频路径上，且工程输出端点等于计划输出 |
| `partial` | 有节点但存在以下任一差异：缺节点、模块或版本不符、参数值不符、包络点数/时间点/数值不符、连线缺失或端点不符、节点没接到输出、输出端点不符、路径经过未按计划落实的节点（典型是共享总线） |
| `missing` | 该层的节点在候选工程里一个都不存在 |
| `unsupported` | 计划层本身标注当前 SDK 无法实现 |

数值比较有明确容差：参数与包络的绝对差不超过 `1e-6`（相对误差同量级）即视为一致。
**不能仅凭节点或连线 id 存在就判定实现**——保留 id、改掉参数或端点必须被识别为差异。

`mapping.shared` 单独给共享节点与输出路径的核对结果（`implemented`/`partial`/`missing`），
并带 `reason` 与 `parameterTargets`。共享路径有问题时，**所有经由它到输出的声层同步降级**；
计划没有声明共享节点时该段为 `implemented`（无事可核对，不是缺失）。

`mapping.layers[].pathConnectionIds` 是该层实际使用的音频通路，
`connectionIds` 是计划声明且端点一致的该层连线，`missingConnectionIds` 是后者中缺失或端点不符的部分。
`mapping.output` 对照计划输出端点与工程实际输出端点。

结构映射只能证明工程结构是否落实，**不能替代音频分析与主观听评**。

## 10. 事件

沿用 `anae-agent/1` 事件信封（`sequence` / `type` / `timestamp` / `payload`）。M3-04
新增（全部加性）：

| 事件 | 何时发出 | 关键 payload |
| --- | --- | --- |
| `plan.started` | 规划模型调用**之前** | `stage:"plan"`, `label`, `attempt` |
| `model.requested` / `model.completed` | 规划调用带上 `phase:"plan"`；生成调用 `phase:"generate"`（缺省视为 generate） | `phase`, `model`, `provider`, `usage`, `latencyMs` |
| `plan.validated` | 宿主校验通过 | `planId`, `planRevision`, `layerCount`, `controlCount`, `designType`, `diagnostics: []`, `durationMs` |
| `plan.created` | **只有校验成功后** | `plan`（完整对象）, `layerCount`, `designType`, `planId` |
| `plan.failed` | 校验失败/规划失败 | `error:{code,message,retryable}`, `diagnostics` |
| `plan.cancelled` | 规划阶段取消 | `stage:"plan"` |
| `plan.mapping` | 候选工程映射核对完成 | `planId`, `checkedAt`, `graphRevision`, `summary`, `layers`, `controls` |
| `plan.partial` | 映射后存在非 `implemented` 的声层 | `planId`, `summary`, `incomplete:[{layerId,status,reason}]` |
| `draft.created` / `draft.completed` | 既有事件，`draft.created` payload **加性**增加 `plan`、`mapping` | — |

顺序与终态：`plan.created` 一定在 `execution.started` 之前；`plan.mapping` 一定在
`execution.completed` 之后、`draft.created` 之前；模型开始输出文本**不代表**规划完成，
生成计划**不代表**工程已修改，`draft.created` **不代表**已应用。

## 11. HTTP

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/anae/v1/projects/{sessionId}/agent/draft/tasks` | 既有入口；M3-04 起该流程包含规划阶段。可传 `candidatePlan`（见 §12）与 `planRequired:false`（仅供普通聊天/问答，不用于创作） |
| `GET` | `/api/anae/v1/projects/{sessionId}/agent/plans` | 列出本项目持久化的计划（按运行/时间） |
| `GET` | `/api/anae/v1/projects/{sessionId}/agent/plans/{planId}` | 单份计划（含 `mapping`） |

失败码（加性）：

| code | HTTP | 场景 |
| --- | --- | --- |
| `PLAN_INVALID` | 422 | 形状/类型/范围/引用/端口/参数不合法 |
| `PLAN_UNSUPPORTED_VERSION` | 409 | `schemaVersion` 不是 `1.0` |
| `PLAN_OVER_BUDGET` | 422 | 声层/节点/连线/包络数量或体积超限 |
| `PLAN_UNKNOWN_MODULE` | 422 | 引用了目录里不存在的模块或版本 |
| `PLAN_LOCKED` | 423 | 计划要写已锁定的节点或层 |
| `PLAN_MAPPING_INCOMPLETE` | 200 + 事件 | 计划已通过校验但候选工程没有完全落实（不阻断草稿，如实标记） |
| `PLAN_CANCELLED` | 499/取消事件 | 规划阶段被取消 |

## 12. 模型调用预算

| 阶段 | 上限 | 说明 |
| --- | --- | --- |
| 意图路由 | 1 | 既有 `/agent/route`，本阶段不变 |
| 规划 | 1 | **本轮新增的唯一一次独立调用** |
| 生成 | 1 | 输入是已校验的 SoundPlan + 当前工程 + 真实目录 |
| 自动修复 | ≤1 | 修的是「图操作」，**不重新规划**；与生成合计 ≤2 |

修复的触发点有两个，都受同一个预算约束：

1. **构建前**：首次尝试的操作批次与计划结构不一致（节点/模块/参数/包络/连线端点/输出）→ 带上诊断重试一次。
2. **构建后**：宿主按真实候选工程核对出差异（见 §9）→ 把差异作为诊断再重试一次。

修复轮不再被构建前门禁拦截（模型可能因此改动节点 id），最终由构建后的映射判定。
预算耗尽后仍存在差异时，草稿照常生成，但映射与 `plan.partial` 如实标注，`repair.stopReason`
为 `mapping_incomplete`，**不返回完整成功**。

- 允许 `POST .../draft/tasks` 带 `candidatePlan`：意图路由在信息充分时可以顺带返回候选
  计划，宿主若能用当前目录/工程/修订完整校验通过就直接复用，**不再发起规划调用**；否则
  补一次专用规划调用。两种情况都只算「规划 ≤ 1」。
- 不允许隐藏重试。每次调用的 `provider`、`model`、`latencyMs`、`usage` 都要记录；预算
  与真实调用次数写入 `execution.modelCalls` / `execution.planning`。
- 取消在任一步都生效，且不得改写工程。

## 13. 持久化与隐私

计划属于**当前工程的创作历史**，存放在既有 `.anae/history/<project-key>/project-history.v1.json`
的 `plans` 数组（格式 v1 的加性字段），不新建全局历史系统，不进 `.soundgraph`，也不进
默认声音资产导出。

- 计划按运保存：`planId` / `planRevision` / `draftId` / `mapping` / `status` /
  `appliedRevision`。
- 旧工程没有 `plans` 时正常打开；未知 `schemaVersion` 的计划安全降级为「只读、不可
  应用」，不阻断工程。
- 历史回看不得重新调用模型、不得重放历史操作、不得自动修改当前工程，也不得把旧草稿当
  成可直接应用。
- 不持久化：模型隐藏思维链、凭据、原始网络日志、请求头。

## 14. 兼容策略

- SoundPlan v1 是本轮新增契约，没有旧版本读者；未知 `schemaVersion` 一律拒绝，不做
  猜测性升级。
- 对 M3-02/M3-03 的既有形状只做**加性**扩展：`draft.plan`、`draft.mapping`、
  `draft.created.payload.plan/mapping`、历史 `plans`。没有计划字段的旧草稿仍可预览、
  应用、丢弃。
- 受限操作集从 4 类扩到 6 类（新增 `envelope.set`、`timeline.add`）。两类都早已是 Core
  `graph.apply` 的公共操作（`anae_core/core.py` 的 `OPERATION_KEYS`），本轮只是把它们
  纳入 Agent 白名单；单批 ≤128 条的上限不变。
- `anae-agent/1` 事件代号不变：本轮全部是加性事件与加性 payload 字段。

## 参考

- 实现：`services/anae-api/anae_agent/soundplan.py`（校验/映射/能力），
  `services/anae-api/anae_agent/planning.py`（Skill 与解析）
- Schema：[sound-plan.v1.schema.json](sound-plan.v1.schema.json)
- 类型：[packages/anae-api-client/src/sound-plan.ts](../../packages/anae-api-client/src/sound-plan.ts)
- 决策：[ADR 0013](../adr/0013-sound-plan-driven-authoring.md)

## M3-05 之后：原计划与局部编辑的关系

- SoundPlan 仍是"一次创作的设计提案"，应用后正文与 `appliedRevision` 保持不可变；
- 局部修改由 [SoundEditPlan](sound-edit-plan.md) 表达，不重新生成 SoundPlan；
- 每次编辑成功后，宿主把原计划的映射按**编辑后的候选图**重新核对，写入编辑记录的
  `editPlan.planMapping` 与草稿 `mapping`；`plan.mapping` 事件带 `editId` 与
  `evaluatedFor: "edit-candidate"`，`plan.partial` 如实说明原计划与当前图的差异；
- 若用户手工改过工程，编辑上下文中的计划标 `stale: true`，目标定位以当前真实图为准；
- `GET /agent/plans` 仍返回原计划（映射为当前图）；完整修改历程在 `GET /agent/edits` 与历史
  `edits[]` 中。映射只证明结构对应，不证明听感；`targets.parameters` 在参数被包络自动化时
  只改静态值可能不改变听感，宿主会给出 `EDIT_PARAMETER_UNDER_ENVELOPE` 非阻断提示。

### Studio local recording hints (private planner extension)

When the host enables a trusted v2 library via ANAE_SAMPLE_LIBRARY, the asynchronous creation planner may include sampleTarget on at most four layer nodes of type anae.sample-player. Example for a node alongside parameters and envelopes

    "sampleTarget": {"attack":0.8,"brightness":0.2,"motion":0.4,"flatness":0.7,"speed":0.8}

Attack, brightness, motion and optional flatness are finite numbers in [0,1]. Speed is in [0.5,1.5] and changes pitch and duration together. No extra keys, paths, URLs, or asset references are accepted in the target. The host consumes the hint before public v1 validation. It projects the validated plan to graph operations and verifies the isolated build. The host then resolves distinct recordings, verifies PCM hashes and freezes WAV assets for preview and confirmation. Confirmation commits graph.apply, asset.put and metadata.set in one revision-checked SDK transaction. The embedded asset name encodes the source SHA-256 prefix, start frame, frame count and speed. The local index retains provenance. Draft operations alone describe only the graph. Public SoundPlan v1 and HTTP types remain unchanged. Recorded audio remains excluded from cloud review.

The brightness target describes high-band energy at the requested speed. New local v2 indexes include an optional eleven-point brightness_curve sampled at 0.5–1.5x. The host interpolates this estimate before joint source assignment. Existing indexes without the curve retain original-speed scoring until rebuilt.

### Local recording comparison

For asynchronous creation, the host compares up to three mixes using the same validated graph and different embedded clips. Alternatives replace one recording at a time. A plan longer than the 10 s analysis range retains the initial selection. Candidate measurements never leave the host. Only the selected bundle is retained for preview and confirmation. No public fields or extra model calls are required.

Selection rejects missing renders, digital silence and full-scale samples within the measured range. Relative activity windows and active timeline stages of the first viable mix guard against loss. The host compares optional peakDbfs and attackMs with the rendered peak and a rise-time proxy (first crossings of 10% and 70.8% of global absolute peak). These are heuristics, not semantic or perceptual evaluation. If neither target is supplied, selection stops at the first viable mix.
