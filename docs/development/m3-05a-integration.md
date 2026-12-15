# M3-05a · 历史隔离返修与新版 Studio 联合交付报告

2026-12-14 · 分支 `feat/m3-05-iterative-editing`（HEAD `b32e454` 上的未提交交付）· 集成基线 `2c7761f`（M3-05 `f8b74c9` + PR #7 main `3043fcc` / `update/frontend` `4f7f661`）· 未提交、未推送、未切换分支，未触碰 5199 与 `work/tl-05*` 证据；未启动 M3-06。

## 1. 任务、基线与范围

本轮按任务卡 M3-05a 的五项要求一次交付：

1. 修复 I-027（清空后历史回写并进入模型请求）与 I-028（新对话沿用已丢弃编辑），覆盖同文件多窗口、迟到任务、其他工程、清空后新记录；
2. 按 `m3-05-frontend-handoff.md` 第 1–6 节把 M3-05 接入新版 Studio，显式透传 `mode`/会话/基准修订，接入 `edit.*`、澄清、取消、锁冲突、409、重试；统一模型参数优先级并断言真实请求；
3. 草稿展示真实目标/前后值/结构差异/保留约束/诊断/代码；A/B 同条件互斥试听；修复 I-024；用 `listAgentEdits`/`getAgentEdit`/`edits[]` 做编辑历史；
4. 保留新版节点可视化、主题、缩放、繁中、WAV/MP3/OGG 导出和 Provider 设置，同步 Schema/类型/契约/交接文档；
5. 新版 Studio 浏览器场景覆盖连续编辑、手改、歧义、清空、取消、试听、应用、撤销重做、重开，并跑回归。

未做：真实模型与人工听评（无授权凭据）、M3-06、完整版本回滚、新前端文件整套替换。

## 2. 交付摘要

| 项目 | 结果 |
| --- | --- |
| I-027 / I-028 | 已修复；真实 HTTP + 磁盘 + 模拟 Provider 实际请求断言（18 项新测试 + 浏览器 6 项） |
| 模型参数优先级 | 统一为「服务端安全上限 > 用户设置（越界钳制并上报）> 任务默认值」；8 项测试断言真实请求体 |
| I-024 | 服务端加保护；新前端编辑生命周期与原始 SoundPlan 完全分离 |
| 新 Studio 对接 | 编辑卡（意图/单位前后值/结构/保留/共享影响/诊断/代码）、A/B 试听、`edit.*` 阶段、澄清卡、编辑历史、错误映射 |
| 契约 | `model.params`（SoundPlan / SoundEditPlan 加性字段）、`editDisplay`（草稿加性字段）、`ModelTaskParams` 类型；2 份 SoundPlan 样例由宿主重算刷新 |
| Python | **1116 运行 / 1115 通过 / 1 跳过**（iterative-edit 100、sound-plan 131、programming 25、project-history 67、script-execution 19、agent-history 86、agent-provider 78、python-core 357、python-sdk 161、anae-api 92） |
| Node / 类型 / 构建 | `npm test` **868 / 868**；`vue-tsc --noEmit` 通过；`npm run build` 通过；`git diff --check` 干净 |
| 浏览器 iterative-editing | **22/22 功能检查**（23 含环境项）通过；30 张截图；0 非预期控制台/网络错误（1 个有意触发的 409 单独记为 expected） |
| 浏览器回归 | `agent` 26/26、`agent-draft` 12/12、`sound-planning` 10/10、`audio` 3/3（均另有 1 环境项，最终脚本） |

## 3. I-027 · 清空后的历史隔离

**复现与根因**（对应 `work/tl-05/clear.log`、`model.log`、`discard.log`）：

- `project_edits`/`project_plans` 是进程内记录；`merge_history_edits` 把客户端 bundle、磁盘 `edits[]`、内存记录并集后写回；`clear_project_history` 只删除历史文件，没有失效内存，也没有代际概念；
- 清空后 `GET /agent/edits` 仍合并内存记录；下一次 `PUT project-history` 便写回磁盘；另一窗口持有的旧 bundle 同理；
- 清空前启动的编辑任务在清空后完成，仍会 `remember_edit`/`remember_plan`；
- `_edit_stage` 直接读取未过滤的记录，旧 `editId` 进入下一次编辑计划提示。

**方案**（`services/anae-api/app.py`）：

- **历史代际**：每个工程身份（canonical path；未保存工程为 `session:<id>`）维护 `history_generations[key]`。内存计划/编辑/草稿带 `historyKey` + `historyGeneration`；所有读取（`edit_history_records`、`session_plans`、`/agent/edits`、`/agent/edits/{id}`、`/agent/plans`、`_edit_stage` 的计划与编辑上下文、`merge_history_edits`）只接受当前代际。
- **清空 ID 墓碑**：`cleared_record_ids[key]` 分 `edits/plans/drafts/conversations/runs` 记录被清除的 id（每类上限 400）。清空前先采集磁盘 bundle 与全部窗口的内存在册 id；随后删除历史文件、递增代际、丢弃该工程身份下**所有会话**的内存计划与编辑；待处理草稿标记 `historyCleared`（仍可丢弃/应用，但不再写历史）。`merge_history_edits` 用墓碑过滤客户端旧 bundle（包括旧窗口的 `PUT`、旧草稿、旧对话与 run），不会把已清记录写回。`GET /agent/edits` 响应增加加性字段 `historyGeneration`，删除响应增加 `historyGeneration`/`clearedEditIds`。
- **迟到任务**：任务开始时捕获代际；`remember_edit`/`remember_plan` 带 `expected_generation`，代际变化即拒绝入库。任务本身仍可完成（或取消），但无法把旧记录注入查询/磁盘/下一轮提示。
- **保存与另存为**：`save` 成功后 `rekey_session_records` 把该会话的实时记录迁到新身份（含首次保存与另存为），旧身份记录不会因路径切换丢失；其他工程不受影响。
- **未保存工程清空**：同样递增代际并丢弃内存记录（`removed: false`），避免 UI 与后续保存不一致。
- **清空后继续编辑**：原已应用 SoundPlan 记录一并被清除，不再作为计划提示；编辑计划按当前图节点 id 定位与保留（提示词明确「没有之前的编辑记录」）。浏览器场景与测试覆盖此流程。
- **保留**：工程文件、图、素材、模型设置、清空后新建记录保持不变。

**验证**（`tests/iterative-edit/test_edit_isolation.py`，18 项中的 7+1 项 + 浏览器检查）：

- 清空后磁盘零记录、`/agent/edits` 为空、`/agent/edits/{id}` 404、已应用计划不再出现；
- 旧窗口带完整旧 bundle `PUT`：`edits[]`、`plans[]`、旧草稿均被丢弃，原计划不被复活；
- 清空后发起编辑：模型实际收到的编辑计划提示不含任何已清除 `editId`/`draftId`，`edit.started.referenceEdit = null`、`editHistoryCount = 0`；
- 清空期间运行中的任务完成后不产生记录；若其产出草稿再保存，草稿不写回；
- 清空后新编辑可正常创建、应用、保存；重开与服务**重启**（同 sessions 目录、新进程）后仍为零记录；
- 清空只影响当前工程，另一工程的计划/编辑仍在。

## 4. I-028 · 指代解析与展示历史分离

**根因**：`_edit_stage` 将 `saved_edits + edit_history_records` 按 `createdAt` 排序取末项，不检查 `status`、`conversationId`、`appliedRevision`，也不检查目标是否仍在图中；丢弃/失败/过期/他工程/旧对话记录都会成为「上一次编辑」。

**方案**：`anae_agent/editplan.py` 新增纯函数 `select_reference_edit(records, graph, conversation_id, current_revision)`，`_edit_stage` 只把它的返回值作为 `last_edit`：

- 仅 `status == "applied"`；必须同一 `conversationId`（无会话/新对话 → 无指代）；`appliedRevision` 为整数且 ≤ 当前 `graphRevision`；
- 目标节点必须仍存在：有缺失目标或没有任何现存目标 → 该记录不可作指代；
- 重新比对记录中 `scopeCheck.diff` 的 after 值：仍与实时图一致 → `state="applied"`，被撤销或手改 → `state="modified"`（仍可作为「刚才那层」的指代，但提示词明确以当前工程为准）；
- 优先级：`stillApplied` 优先，其次 `appliedRevision` 高者，再 `createdAt` 新者；
- 返回精简后的 `{editId, summary, editType, state, appliedRevision, targetNodes, missingTargetNodes, removedTargetNodes, targets, preserve}`，不暴露丢弃/失败记录，也不带入私有文本；
- `edit.started` 增加 `referenceEdit`（id/state/appliedRevision/目标）与 `editHistoryCount`；`planning.py` 提示词说明 `state=applied|modified` 语义。展示历史（`GET /agent/edits`）保持完整。

**验证**（`ReferenceEditIsolationTest` 10 项，全部断言模拟 Provider 实际收到的提示内容）：

- 同对话连续已应用编辑成为指代（`state=applied`）；
- 丢弃候选永不作指代（提示中无其 id、无 `"status":"discarded"`、出现「没有之前的编辑记录」）；已应用记录后又有丢弃候选时仍指向已应用记录；
- 新对话、无 `conversationId`、另一工程（节点 id 相同）均无指代；
- 撤销 → `state=modified`，重做 → `state=applied`；手改目标参数 → `modified`；删除目标节点 → 无指代且提示不含旧 id；
- 保存重开（同对话）仍能解析；另存为后实时记录跟随新身份（重开、保存、继续编辑均有覆盖）。

## 5. 模型生成参数优先级统一

**问题**：`_edit_stage` 固定 `max_tokens=1800, temperature=0.1`，路由/规划/生成也各自写死参数，覆盖 PR #7 模型设置页中的 `temperature`/`maxOutputTokens`/`topP`（设置静默失效）。

**实现**：新增 `services/anae-api/anae_agent/model_params.py`：

- 每个结构化阶段（`router`、`plan`、`edit-plan`、`generate`）定义任务默认值与服务端安全上限：

| 阶段 | 默认 maxTokens / temperature | 安全上限 maxTokens | temperature 范围 |
| --- | --- | --- | --- |
| `router` | 600 / 0.0 | 64–2048 | 0–2 |
| `plan` | 4096 / 0.2 | 256–16384 | 0–2 |
| `edit-plan` | 2400 / 0.1 | 256–16384 | 0–2 |
| `generate` | 6000 / 0.2 | 256–16384 | 0–2 |

- 优先级：**服务端安全上限（硬约束）> 用户 profile 显式设置（越界钳制并记录 `clamped`）> 任务默认值**；`topP`、`thinking` 只来自用户 profile（无任务默认）。
- `service.generate_once(..., stage=...)` 统一解析并发送 `temperature`/`max_tokens`/`top_p`，返回 `params`；路由、规划、编辑规划、异步/同步生成全部改传 `stage=`，移除 1800/0.1 等写死值。
- 实际参数写入 `plan.model.params`、`editPlan.model.params`、`execution.planning.params`、`execution.generation.params`，`clamped` 如实上报；模型参数不再「设置界面可见、服务端静默覆盖」。聊天流式路径（`conversations.py`）继续直接使用 profile 设置，未改动。
- 任务默认值与安全上限集中一处；服务端仍保留必要的成本/截断保护。

**验证**（`tests/iterative-edit/test_model_parameters.py` 8 项）：纯函数默认值/覆盖/上下界；真实 HTTP + 假 Provider 断言路由、计划、编辑计划、编辑生成、创建生成与聊天流式请求体中的 `temperature`/`max_tokens`/`top_p`；profile 超上限（32768）时计划请求被钳制为 16384、`params.clamped` 上报。既有 `test_router_uses_model_output_not_keywords` 的旧断言（路由不发参数）更新为「路由使用阶段默认 600/0.0，且 ≤ 2048 安全上限」。

## 6. I-024 · 编辑生命周期与原始 SoundPlan 分离

- **服务端**：编辑草稿的过期/丢弃/冲突不再调用 `update_plan_status`（`apply`、`preview`、`discard` 仅对创建草稿推进原计划）；编辑应用只推进编辑记录（`appliedRevision`/`appliedAt`/`editPlan.status/planMapping`），原计划正文不可变，仅其 `mapping` 按当前图重算；`merge_history_edits` 继续用内存生命周期覆盖客户端误写的原计划字段。
- **新前端**：`editRecordFromDraft`/`upsertHistoryEdit` 维护编辑展示历史；`draft.created`（`mode=edit`）、`applySoundDraft`、`discardSoundDraft`、409 分支都不再调用 `upsertHistoryPlan`；`livePlan` 仅只读展示原计划；`listAgentEdits` 在打开工程/清空时同步。
- **验证**：既有 `test_edit_pipeline` 断言原计划 `appliedRevision`/层参数不变；`test_edit_isolation` 清空/重开/另存为覆盖；浏览器 `m3-05a.canvas-and-history-sync`、`m3-05a.reopen-history-and-export` 断言原计划在清空后不复活、在编辑生命周期中不改变。I-024 关闭（旧 Studio 已不在本轮范围，见 issue.md）。

## 7. 新版 Studio 前端对接

改动文件：`apps/anae-editor/src/studio/agent/useAgentChat.ts`、`draft-timeline.ts`、`panels/AgentDraftCard.vue`、`panels/AgentRightPanel.vue`、四语 `i18n/{zh-CN,zh-TW,en-US,ja-JP}.ts`、`packages/anae-api-client/src/{edit-plan,index}.ts`。

- **显式路由**：`send()` 把路由返回的 `mode` 透传给 `startSoundDraftTask`（不再依赖服务端 pending route 记忆）；任务仍显式带 `conversationId`、`expectedGraphRevision`。
- **编辑卡**（`AgentDraftCard`）：标题/意图（`data-edit-intent`）、类型徽标、范围结论与受影响声层；参数前后值表（真实目录单位：`decay` 0.18 s → 0.6 s、`gain` 0.45 linear 等；含模块 id 与 min/max）；包络前后点数；结构变更（新增/删除节点、连线、输出）；保留约束逐项 ✓/✗；共享影响声明；违规与诚实提示；沿用原有代码/诊断/执行信息与创建草稿展示。
- **A/B 试听**：`previewSoundDraft(side)` 真实渲染 `base`（当前工程）与 `candidate`（候选），同 duration/sampleRate/channels 条件；`selectPreviewSide` 互斥切换单一 `<audio>` 源；令牌 + side + draftId 校验丢弃迟到响应并释放 blob；切换/清空/应用/丢弃/切工程/开始新草稿都会停止旧音源并 revoke；试听不写工程。
- **真实阶段**：`draft-timeline.ts` 新增 `editRead/editLocate/editDependencies/editRender/editDiff/editConstraints`，仅由真实 `edit.*` 事件驱动；`edit.clarification`、`edit.plan.failed` 映射到计划阶段；`AgentRightPanel` 进度卡同步新阶段标签。
- **澄清**：`edit.clarification` 显示问题与候选项（`[data-edit-clarification]`），点击候选或补充输入继续同一对话；澄清本身不产生草稿/编辑记录。
- **编辑历史**：`[data-edit-history]` 折叠面板显示应用/丢弃/过期记录（意图、状态、revision）；打开工程先取历史 bundle 的 `edits[]` 再以 `listAgentEdits` 刷新；清空历史后立即清空并递增本地令牌，旧响应无法回填；保存/另存为/重开/跨工程均以服务端为准。
- **错误与状态**：`REVISION_CONFLICT` 409 → 草稿标记过期、历史记录 `expired`、错误横幅；`EDIT_LOCKED`、`EDIT_SCOPE_VIOLATION`、`EDIT_CANDIDATE_UNRENDERABLE`、`DRAFT_NOT_PENDING` 等通过既有错误横幅/草稿诊断卡展示；取消走真实 `cancelDraftTask`；「修正并重新生成」沿用 `regenerateDraft`。
- 保留新版节点可视化（`NodeVisualizer`）、渐变曲线、合成器主题（`synth`）、缩放、繁中/英/日、导出与 Provider 设置，未替换新版文件。

## 8. 契约、Schema、类型与样例

- `docs/contracts/sound-plan.v1.schema.json` / `sound-edit-plan.v1.schema.json`：`model.params` 加性可选字段（含 `stage/maxTokens/temperature/topP/*Source/clamped`，允许 null）；`additionalProperties` 保持收紧。
- `docs/contracts/examples/sound-plan-{metal,engine}.v1.json`：由 `work/m3-05a/refresh_samples.py` 走真实宿主函数重算，新增 `model.params: null`。
- 草稿接口加性字段：`editDisplay`（UI 展示用：目标含单位与当前值、声层、保留/影响；全部来自真实图/目录/宿主结论）、`modelParams`（可选）；`SoundEditNodeFieldChange` 增加可选 `unit`/`moduleId`；`AgentSoundDraft` 增加 `editId`/`editDisplay`/`modelParams`。
- `packages/anae-api-client/src/edit-plan.ts`：`ModelTaskParams`、`SoundEditDisplay` 等类型；`index.ts` 相应导出。
- 历史契约字段未破坏：`edits[]`、`scopeCheck`、`editPlan`、`draft.mode/editId` 不变；`model.params` 与 `editDisplay` 均在既有 `additionalProperties` 约束内（历史 Schema 回归 67 项通过）。
- 交接文档 `m3-05-frontend-handoff.md` 增补 M3-05a 落地说明。

## 9. 服务端实现要点

- `app.py`：历史代际/墓碑/迟任务保护（§3）、`_edit_display` 真实单位与当前值、清空失效、`save` 重键、`GET /agent/edits` 合并过滤与 `historyGeneration`、编辑草稿不再推进原计划生命周期、`_edit_stage` 使用 `select_reference_edit` 与 `stage="edit-plan"`、路由/规划/生成 `stage=`。
- `anae_agent/model_params.py`（新）：阶段默认值/安全上限/解析。
- `anae_agent/editplan.py`：`select_reference_edit` 及目标/after 状态核对。
- `anae_agent/service.py`：`generate_once(stage=...)` 解析并返回 `params`；`planning.py`：指代提示词说明 `applied/modified`；`soundplan.py`：模型对象保留 `params`。
- 事件加性：`edit.started` 增 `referenceEdit`/`editHistoryCount`；`edit.plan.created` 的 `editPlan.model.params`；`draft.created` 的 `editDisplay`；其余 `edit.*` 事件不变。

## 10. 自动化测试：Python

命令（工作目录 `work/anae-integration`，独立 `.venv`，不占用 5199）：

```powershell
$env:PYTHONPATH = "$PWD\services\anae-api;$PWD\packages\anae-core\python"
$env:ANAE_NATIVE_LIBRARY = "$PWD\work\m2-5-native-engine\build\anae-native.dll"
foreach ($s in 'iterative-edit','sound-plan','programming','project-history','script-execution','agent-history','agent-provider','python-core','python-sdk','anae-api') {
  .\.venv\Scripts\python.exe -B -m unittest discover -s "tests/$s"
}
```

| 套件 | 结果 | 变化 |
| --- | --- | --- |
| `tests/iterative-edit` | 100 通过 | +18 `test_edit_isolation.py`、+8 `test_model_parameters.py` |
| `tests/sound-plan` | 131 通过 | 样例刷新后一致 |
| `tests/programming` | 25 通过 | — |
| `tests/project-history` | 67 通过 | 路由请求参数断言更新 |
| `tests/script-execution` | 19 通过 | — |
| `tests/agent-history` | 86 运行 / 85 通过 / 1 跳过 | — |
| `tests/agent-provider` | 78 通过 | — |
| `tests/python-core` | 357 通过 | — |
| `tests/python-sdk` | 161 通过 | — |
| `tests/anae-api` | 92 通过 | — |
| **合计** | **1116 运行 / 1115 通过 / 1 跳过** | |

日志：`work/m3-05a/logs/*.log`（最终一轮）；`work/m3-05a/final-*/` 为浏览器证据。

## 11. 自动化测试：Node / 类型 / 构建

```powershell
npm test        # 868 pass / 0 fail（含 audio-export 的 WAV/24/32-bit/MP3/OGG/WebCodecs 用例）
npx vue-tsc --noEmit
npm run build   # dist 构建成功（仅既有 vendor "use client" 警告）
git diff --check
```

Node 868 通过（含 `tests/anae-editor/iterative-edit-contract.test.ts` 6 项、`draft-timeline.test.ts`、`audio-export.test.ts`、`node-visualizer.test.ts`、`agent-save-history.test.ts` 等）；类型检查 0 错误；构建通过；`git diff --check` 无输出。

## 12. 浏览器联合验收（新版 Studio）

命令（独立端口 25361 与独立会话目录，未触碰 5199；`--width 1600 --height 900`，场景内再切三种分辨率）：

```powershell
$env:ANAE_SESSIONS_DIR = "$PWD\work\m3-05a\final-iterative-editing-sessions"
$env:ANAE_AGENT_SETTINGS_FILE = "$PWD\work\m3-05a\final-iterative-editing-settings.json"
$env:ANAE_API_UI_DIR = "$PWD\apps\anae-editor\dist"
$env:ANAE_AGENT_DISABLE_CREDENTIAL_PROTECTION = "1"
# 启动独立 uvicorn（端口 25361）后：
node scripts/browser-verify.mjs --scenario iterative-editing --base http://127.0.0.1:25361 `
  --sessions "$PWD\work\m3-05a\final-iterative-editing-sessions" `
  --out "$PWD\work\m3-05a\final-iterative-editing" `
  --shots "$PWD\work\m3-05a\final-iterative-editing\fixtures\shots" --width 1600 --height 900
```

**结果：22/22 功能检查 + 1 环境项通过**（报告 `work/m3-05a/final-iterative-editing/results-ui.json`，30 张截图在 `fixtures/shots/`）；0 非预期控制台错误、0 非预期网络错误；1 次有意触发的 409 记录在 `expectedNetworkErrors/expectedConsoleErrors`（不是忽略错误）。固定使用确定性假 Provider，其余全部真实：HTTP 服务、真实目录/校验/范围核对、隔离执行、原生引擎渲染、事务、磁盘历史与浏览器 DOM/网络。

新增 16 项检查（原有 6 项保留并适配）：

| 检查 | 验证内容（真实 UI/网络/修订） |
| --- | --- |
| `m3-05a.edit-card-facts` | 意图、类型徽标、`m-high.decay` 前后值 **0.18 s → 0.6 s**（真实目录单位）、模块标签、2 项保留 ✓、共享影响、13 个真实 `edit.*` 阶段全部完成、历史行 `validated` |
| `m3-05a.ab-audition-ui` | 点击「试听原版/试听修改版」：两段真实 blob 音频、切换 `<audio>` 源与按钮状态、页内解析 WAV 尾段 RMS 比为 1.34×、工程修订不变、停止试听后音频与标签释放 |
| `m3-05a.canvas-and-history-sync` | 应用/丢弃后画布 `.node-card` 含 5 个节点；编辑历史 3 行 = applied, discarded, applied |
| `m3-05a.new-conversation-isolated` | 新对话后提示中无任何旧 `editId` 且有「没有之前的编辑记录」；新编辑 gain 0.2→0.3 应用成功；会话 id 与旧会话不同 |
| `m3-05a.manual-edit-continue-ref` | 外部手改 `m-high.gain=0.38`（真实命令）→ resync → 继续编辑：提示含 `"state":"modified"` 与指代 `editId`；新候选 0.42 应用成功，`m-low`/`m-mech` 不变 |
| `m3-05a.clear-history-ui` | 「历史」面板清空：API 编辑 0、历史文件 missing、编辑历史面板消失、计划卡消失；图与修订完全不变 |
| `m3-05a.save-after-clear-no-resurrect` | 清空后保存：bundle `edits=[]`、`plans=[]`；按节点定位的新编辑成功（gain 0.42→0.5）且提示无已清 id；再次保存仅 1 条新编辑、0 计划 |
| `m3-05a.clarification-ui` | 歧义请求显示澄清卡（2 候选）；点击 `node:m-high` 后同流程生成真实草稿；澄清本身不写记录；随后丢弃 |
| `m3-05a.lock-conflict-retry` | 锁定 `m-high` → 草稿错误卡显示 `EDIT_LOCKED`/锁定信息且无记录；解锁后「修正并重新生成」→ 新草稿 gain 0.45 应用；重复 apply 返回 `DRAFT_NOT_PENDING` 且修订不变 |
| `m3-05a.cancel-edit-task` | 结构化 Provider 延迟 3 s 期间点击取消：无草稿、无记录、图仍 gain 0.45 |
| `m3-05a.revision-conflict-409` | 草稿生成后外部改 `m-low.decay=0.6` 再点应用：真实 409；错误横幅可见；草稿过期、历史行 `expired`；外部改动保留、修订不变 |
| `m3-05a.reopen-history-and-export` | 保存并刷新重开：恢复 4 条记录（applied, discarded, applied, expired）、0 计划、图保留 gain 0.45 + m-mech；重开不调用模型；历史无私有字段 |
| `m3-05a.responsive-edit-ui` | 1920×1080 / 1600×900 / 1366×768 无横向溢出、面板在视口内、编辑历史可见 |
| `m3-05a.theme-synth-retro` | `synth` 主题（含渐变曲线/节点可视化）下编辑历史 4 行、无溢出 |
| `m3-05a.locales-edit-ui` | en-US / ja-JP / zh-TW 的 New conversation 与 Local edit history 文案；重载不调用模型；恢复 zh-CN |
| `m3-05a.export-audio-formats` | 通过新导出弹窗生成 WAV/MP3/OGG：`RIFF/WAVE`、`ID3/帧同步`、`OggS` 头有效；1 s 导出大小 96044 / 25344 / 13316 B；文件内不含 `editId/scopeCheck/editPlan/apiKey/authorization` |

保留的原 6 项：`m3-05.create-metal`、`m3-05.edit-round2-decay`、`m3-05.apply-undo-redo`、`m3-05.edit-round3-gain`、`m3-05.edit-round4-structure`、`m3-05.save-reopen-continue`（含保存/重开/继续编辑；撤销/重做后渲染字节一致）。

回归（同一最终脚本，独立端口 25342–25345 与独立数据目录）：

| 场景 | 结果 |
| --- | --- |
| `agent` | 26/26 功能 + 1 环境（I-001 的思考开关改为等待本轮流式请求后通过；主题菜单适配；路由 provider 失败的 422 记为 expected） |
| `agent-draft` | 12/12 功能 + 1 环境（「修正并重新生成」滚动后真实点击；已完成任务清理的 404 记为 expected） |
| `sound-planning` | 10/10 功能 + 1 环境项 |
| `audio` | 3/3（导出改走新导出弹窗后通过） |

日志：`work/m3-05a/final-{iterative-editing,agent,agent-draft,sound-planning,audio}.log` 与 `final-*/results-ui.json`；`agent` 的最终一轮在 `work/m3-05a/final2-agent*`（去掉快速流式下对光效的竞态等待后 26/26）。

## 13. 试听、音频与导出

- 第 2 轮编辑（decay 0.18→0.6）A/B：base 与 candidate 各 1.0 s/48 kHz/mono/16-bit；页内实测尾段（45%–95%）RMS 比 **1.34×**，peak 5505；原有接口级独立渲染（tail RMS 比 1.34×）与 `work/m3-05` 音频测量一致；候选与 base 均非静音/削波。
- 撤销/重做后重新渲染字节与已应用编辑一致（`m3-05.apply-undo-redo`），证明一次应用=一笔可撤销事务且渲染确定。
- 导出（真实浏览器弹窗 + 真实编码）：WAV 16-bit PCM 96044 B（1 s/48 kHz/mono = 96000 数据 + 44 头）；MP3 192 kbps 25344 B；OGG Opus 13316 B；文件头与页结构有效，内容不含任何编辑历史或私有字段。导出时长 1 s、默认格式 WAV 在弹窗中显式选择；未做听评与主观音质评价。
- 所有「能量/RMS/peak」均为客观渲染数值；没有人工听评结论。

## 14. 脱敏请求与响应样例

（模拟 Provider 收到的真实请求体，已去除系统提示与密钥；`fake-chat` 为本地假服务。）

```json
// 编辑计划（stage=edit-plan；默认 profile 未设参数时）
{"model":"fake-chat","messages":[{"role":"system","content":"ANAE-TASK:sound-edit-plan…"},{"role":"user","content":"…上一次有效编辑（… state=applied|modified …）：\n{\"editId\":\"edit-…\",\"state\":\"modified\",…}\n…BEGIN_ANAE_EDIT_CONTEXT…"}],"stream":false,"temperature":0.1,"max_tokens":2400}
// 同一 profile 设置 temperature=0.85, maxOutputTokens=1111, topP=0.35 时
{"model":"fake-chat","messages":[…],"stream":false,"temperature":0.85,"top_p":0.35,"max_tokens":1111}
// 路由（stage=router）
{"model":"fake-chat","messages":[…],"stream":false,"temperature":0.0,"max_tokens":600}
```

```json
// GET /agent/edits（清空后）
{"ok":true,"value":{"edits":[],"historyGeneration":3}}
// DELETE project-history
{"ok":true,"value":{"removed":true,"clearedVersionId":"…","historyGeneration":3,"clearedEditIds":7}}
// 编辑草稿关键字段（脱敏）
{"mode":"edit","editId":"edit-…","editPlan":{"intent":{"summary":"延长高频金属共鸣的衰减","editType":"parameter"},"model":{"route":"edit-plan","params":{"stage":"edit-plan","maxTokens":2400,"temperature":0.1,"maxTokensSource":"default","temperatureSource":"default","clamped":[]}}},"editDiff":{"nodes":{"changed":[{"nodeId":"m-high","changes":[{"field":"parameters","parameterId":"decay","before":0.18,"after":0.6,"moduleId":"anae.modal-resonator","unit":"s"}]}]}},"editScope":{"passed":true,"preserve":[{"kind":"layer","id":"impact-transient","ok":true},{"kind":"layer","id":"metal-low","ok":true}],"display":{…}},"editDisplay":{"intent":{…},"targets":{"parameters":[{"nodeId":"m-high","parameterId":"decay","before":0.18,"expectedValue":0.6,"unit":"s","minimum":0.02,"maximum":5}]}}}
// 修订冲突（过期草稿应用）
HTTP 409 {"ok":false,"error":{"code":"REVISION_CONFLICT","message":"工程在草稿生成后已更新，本次草稿已过期，不能覆盖最新工程。"}}
```

## 15. 未验证项与边界

- **真实模型**：未授权凭据，未运行真实云端/本地模型。模拟 Provider 仅证明流程、校验、范围与参数传递；不代表真实模型的设计质量、澄清判断、首次成功率与成本。`model.params` 让真实配置可审计（`maxTokensSource/temperatureSource/clamped`），但真实模型是否遵循计划仍需实测（I-002/I-008）。
- **人工听评**：未做。A/B 只提供客观渲染与能量指标；听感需用户验收。
- **真实 Provider 的思考/推理模型**：`temperature`/`max_tokens` 对推理模型可能被服务端拒绝或计入思维链；本轮按用户设置与阶段上限透传并在 `clamped` 上报，若真实模型需要不同预算，调整 `STAGE_DEFAULTS/STAGE_LIMITS` 即可（见 I-029）。
- **OGG 依赖浏览器 WebCodecs Opus**：本轮在 Chrome 中实测成功；不支持的浏览器会显示提示并禁用 OGG 导出（代码既有行为）。
- **清空后**：已应用 SoundPlan 记录被清除，编辑计划不再获得逻辑声层 id 提示，需按当前图节点 id 定位/保留（提示词与测试均按此设计）；若未来需要「保留设计记录但不计入历史」，需产品定义。
- **多窗口**：同一 canonical path 由服务端复用同一 session；已覆盖旧窗口陈旧 bundle 的 `PUT` 与迟到任务；两个独立浏览器 profile 同时编辑同一文件的交互仍按现有「单 session 权威 + 409」规则，不提供实时协同。

## 16. 剩余问题与后续工作

已更新 `issue.md`：I-027、I-028 标记已修复（附根因、修复与证据，待 TL 独立复验）；I-024 标记已修复（新前端分离，服务端保护保留）；I-001 记录脚本读取方式已修（最终 agent 26/26，待 TL 复验）。新增：I-029（P2，推理型真实模型的结构化任务 token 预算未实测）、I-030（P3，统一入口 provider 故障落 422 默认状态）、I-031（P3，清空后待处理草稿与节点定位语义）、I-032（P3，`editDisplay`/`model.params` 体积）、I-033（P3，A/B 无用户可调增益）、I-034（P3，浏览器 expected-error 记录约定）。未关闭：I-002/I-008（真实模型）、I-023（创建模式不可渲染草稿探测）等。

后续建议：Tech Leader 独立复验本报告与 `work/m3-05a/` 证据；真实模型与听评另开授权任务；M3-06 分析/优化与完整版本回滚不在本轮。

---

### 附：本轮证据索引

- 报告与命令：本文件；`work/m3-05a/logs/`（最终 Python 十组日志）、`final-*.log`（浏览器）、`final-*/results-ui.json`（检查明细、截图清单、expected 错误）。
- 截图：`work/m3-05a/final-iterative-editing/fixtures/shots/iterative-01..24*.png`（30 张；报告不再混入默认 shots 目录中的旧截图）。
- 复现脚本：`work/m3-05a/patch_*.py`、`fix_*.py`（改动轨迹）；`tests/iterative-edit/test_edit_isolation.py`、`test_model_parameters.py`（可独立复跑）。
- 改动文件：`services/anae-api/app.py`、`anae_agent/{model_params.py,editplan.py,planning.py,service.py,soundplan.py}`、`apps/anae-editor/src/{studio/agent/useAgentChat.ts,studio/agent/draft-timeline.ts,panels/AgentDraftCard.vue,panels/AgentRightPanel.vue,i18n/*.ts}`、`packages/anae-api-client/src/{edit-plan.ts,index.ts}`、`docs/contracts/*`、`scripts/browser-verify.mjs`、测试与文档。
