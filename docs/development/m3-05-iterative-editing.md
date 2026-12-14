# M3-05 交付报告 · Iterative Editing 多轮局部编辑

2026-12-14 · Programmer 自测通过，待 Tech Leader 独立复验

基线 `main 0a96d33`，分支 `feat/m3-05-iterative-editing`（从 main 创建，保留了 Tech Leader
未提交的 M3-05 任务卡、任务索引与阶段计划改动）。未提交、未推送、未合并、未切换其他分支；
未触碰 5199 服务与协作者的前端分支；`apps/anae-editor/src` 与 `vendor-liquid-glass` 未改动。

## 1. 一句话结论

Agent 现在可以在**同一个已有声音工程**上连续做局部修改：每轮先产出可核对的
`SoundEditPlan`（意图、目标、保留约束、共享影响），只生成受限的增量操作，宿主用真实候选图
与当前图做语义差异核对并保护锁定/保留/共享结构，失败不写工程；原始 SoundPlan 保持可追溯，
新映射、差异、语义核对与编辑记录通过现有草稿/试听/应用/撤销/历史链路与新的 `edits[]` 交付，
并附新前端对接材料。真实模型的多轮理解仍未验证（无授权凭据）。

## 2. 实际完成的功能

- **局部编辑管线**：路由区分 `create` / `edit`；编辑模式先做一次编辑计划调用（≤1 次），
  经宿主校验、锁定与共享预检、受限操作生成、隔离构建、可试听探测、语义差异 + 授权范围 +
  保留约束 + 共享影响核对；违规进入同一次修复预算（生成+修复 ≤2 次），耗尽不生成草稿。
- **四种编辑类型**：参数调整、包络调整、局部结构编辑（新增/删除节点与连线、改输出）、
  以及澄清（`clarify`，只回问题与候选，不写工程、不生成）。整图替换不是编辑类型，被类型与
  范围核对双重拒绝。
- **四类保留约束**：逻辑声层、节点、参数、指定连线；在真实候选图上核对（含路径与输入连线）。
- **共享结构保护**：拓扑+逻辑声层影响分析；`additive`（只加混音输入/容量）与 `modifies`；
  影响保留声层时在生成前阻断；共享改动影响其他声层必须声明。
- **多轮连续修改**：以当前真实图/修订为基线；上一轮与用户手工修改都保留；已应用计划只做定位
  提示并在过时（`planStale`）时明确提示；重开后仍可继续修改。
- **草稿与确认**：复用草稿卡/试听/应用/丢弃；编辑草稿带 `mode:"edit"`、`editId`、`editPlan`、
  `editDiff`、`editScope`、`editNotes`；应用仍是一笔撤销事务；过期/重复应用正确拒绝。
- **A/B 试听**：草稿预览新增 `side=base|candidate`（同采样率/声道/时长），成功后再应用时
  工程渲染与候选预览字节一致。
- **历史**：新增 `edits[]`（意图、编辑计划、基准/应用修订、语义差异、保留与共享核对、模型用量）；
  服务端保存时自动并入（旧前端无需改动），并保护原计划生命周期字段；编辑草稿与记录关联。
- **可试听性**：编辑候选在成为草稿前用一次性渲染探测；无法渲染（如共振器无音频输入）会作为
  可修复诊断回到生成步骤。
- **接口与类型**：`GET /agent/edits`、`GET /agent/edits/{id}`、路由/任务/预览/应用/历史字段增量；
  `packages/anae-api-client` 新增 `edit-plan.ts` 与客户端方法；`edit.*` 事件。
- **可执行入口**：确定性模拟 Provider（`tests/iterative-edit` 74 项 + 浏览器 `iterative-editing`
  场景 7 项）、服务端 Mock Provider（`mock_tasks` 支持编辑任务，便于无 Key 手动体验）、
  真实模型（无凭据未运行）。

## 3. 技术实现与架构

```text
用户消息 → POST /agent/route（action=draft, mode=create|edit）
  edit → 读取实时图/修订/锁 + 已应用计划（映射按当前图重算）
       → 编辑计划模型调用（≤1）→ validate_edit_plan
       → preview_impact（锁定/共享/保留预检；阻断则不生成）
       → 受限局部操作生成（1）+ 同一次修复预算（1）
       → validate_operations（编辑白名单+锁）→ 隔离构建（AppContainer）→ 宿主二次校验
       → 可试听渲染探测 → semantic_diff + check_edit_scope
       → 差异/范围/保留/共享核对（失败→修复→重试；仍失败→不生成草稿）
       → 草稿（editPlan/editDiff/editScope）+ 原计划映射重核对
       → A/B 试听 → 应用（一笔事务）→ 撤销/重做 → 保存/重开继续编辑
```

关键模块：

| 模块 | 职责 |
| --- | --- |
| `services/anae-api/anae_agent/editplan.py`（新） | `SoundEditPlan` 校验与宿主字段绑定；`semantic_diff`；`_impact_analysis`；`check_edit_scope`（授权范围/保留/共享/锁/空操作/输出/时间线）；`preview_impact`；`scope_diagnostics`；`targets_summary` |
| `services/anae-api/anae_agent/planning.py` | `EDIT_PLAN_SKILL`、`EDIT_GENERATION_SKILL`、编辑计划/编辑生成提示（实时图、应用计划与 stale、上一次编辑、最近对话）、`parse_edit_plan_reply` |
| `services/anae-api/anae_agent/programming.py` | 编辑白名单（+`node.remove`/`connection.remove`）；锁定检查；删除操作的 `NODE_IN_USE`/`IN_NODE` 校验；路由 `mode` 分类；补齐缺失 `code` 的诊断；`graph_diff` 增包络前后值/删除包络 |
| `services/anae-api/anae_agent/execution.py` | `run_build(..., allowed=...)` 使用调用方白名单（创建仍六类） |
| `services/anae-api/anae_agent/history.py` | `edits[]` 校验/规范化/上限；`draft.mode/editId`；`node.remove`/`connection.remove` 历史操作类型 |
| `services/anae-api/app.py` | `_edit_stage`、编辑管线分支、`_candidate_render_probe`、编辑记录内存表与生命周期、`merge_history_edits`（合并 + 草稿关联 + 原计划生命周期保护）、编辑记录/`edits` 端点、预览 `side`、应用与丢弃响应、`edit.*` 事件、路由记忆 `(sessionId, instruction)` |
| `docs/contracts/sound-edit-plan.v1.schema.json`（新） | 编辑计划 Schema（`urn:anae:contract:sound-edit-plan:v1`），被历史 Schema 引用 |
| `docs/contracts/schemas/agent-project-history.v1.schema.json` | 根 `edits[]`、`editRecord`、草稿 `mode`/`editId`、可删除操作类型 |
| `packages/anae-api-client/src/edit-plan.ts`（新）+ `index.ts` | 编辑计划/范围/差异/记录类型、读取器、历史与草稿类型、客户端方法、事件类型 |
| `scripts/browser-verify.mjs` | Fake Provider 支持编辑任务；新增 `iterative-editing` 场景（7 项） |
| `services/anae-api/anae_agent/mock_tasks.py` | Service Mock Provider 的确定性编辑计划/操作回复（无 Key 手动体验入口） |

设计决定见 [ADR 0014](../adr/0014-iterative-local-editing.md)；契约见
[SoundEditPlan](../contracts/sound-edit-plan.md)。

## 4. 实际修改文件

- Python 服务：`services/anae-api/app.py`、`anae_agent/{editplan.py(新),planning.py,programming.py,execution.py,history.py,mock_tasks.py}`
- 契约与 Schema：`docs/contracts/sound-edit-plan.md`(新)、`sound-edit-plan.v1.schema.json`(新)、
  `examples/sound-edit-plan-{metal,structure,clarify}.v1.json`(新)、`schemas/agent-project-history.v1.schema.json`、
  `sound-plan.md`、`agent-sdk-programming.md`、`agent-execution-events.md`、`anae-http-api.md`、`../versioning.md`
- TypeScript：`packages/anae-api-client/src/{edit-plan.ts(新),index.ts}`
- 测试：`tests/iterative-edit/{edit_support.py,test_edit_contract.py,test_edit_pipeline.py,test_edit_schema.py}`(新，74 项)、
  `tests/agent-provider/support.py`（Fake Provider 支持编辑任务）、`tests/anae-editor/{iterative-edit-contract.test.ts(新),studio-p0-store.test.ts}`、
  `tests/agent-history/test_contract_samples.py`（顶层可选 `edits`）
- 浏览器：`scripts/browser-verify.mjs`
- 文档：`docs/adr/0014-iterative-local-editing.md`(新)、`docs/development/m3-05-frontend-handoff.md`(新)、
  本报告、任务卡、任务索引、阶段计划、`STATUS/PROGRESS/MODULES/issue.md`
- 证据：`work/m3-05/`（`browser-final/` 场景报告与 6 张截图、`reg-sound-planning2/`、`reg-agent-draft2/` 回归、
  `audio-metrics.json`、`logs/` 全量测试日志、
  `measure_audio.py`、`patch_*.py` 过程脚本）

## 5. 是否改动现有前端

**没有改动** `apps/anae-editor/src`、`apps/anae-editor/vendor-liquid-glass` 及旧 UI 实现、
CSS、主题、i18n、布局。核验流程完全通过旧 Studio 既有入口完成：草稿卡（差异/试听/应用/丢弃）、
计划卡（映射状态）、编辑菜单（撤销/重做）、保存与重开。旧前端的局限与最小适配建议已单独列在
[交接材料 §5.9](m3-05-frontend-handoff.md#59-计划卡与历史)（例如旧计划卡把编辑生命周期
写回原计划，服务端保存时还原；旧草稿卡不显示前后值/保留结果/编辑历史，新前端用
`editDiff`/`editScope`/`edits[]` 补齐）。**没有新前端分支合并或覆盖。**

## 6. 公共接口与兼容性变化

| 变化 | 兼容性 |
| --- | --- |
| `/agent/route` 响应 `mode`（可选） | 加性；旧客户端忽略 |
| `/agent/draft/tasks` 请求 `mode`（可选）、响应 `mode` | 加性；不传时按路由记忆/`create` 回退 |
| 草稿记录 `mode`/`editId`/`editPlan`/`editDiff`/`editScope`/`editNotes`、`draft.created` 载荷 | 加性；创建草稿不含或为默认 |
| `edit.*` 事件 | 加性；同一草稿任务信封，旧客户端忽略未知类型 |
| `POST .../preview` 的 `side`、`X-ANAE-Preview-*` 头 | 加性；默认 `candidate` 与旧行为一致 |
| 应用/丢弃响应 `edit`/`mode`/`editId` | 加性 |
| `GET /agent/edits`、`/agent/edits/{id}` | 新增 |
| 历史 `edits[]`、草稿 `mode`/`editId` | 加性、可选；旧历史仍合法可读 |
| `node.remove`/`connection.remove` 操作类型 | 仅编辑模式开放；创建流程白名单不变 |
| 错误码 `EDIT_*`、`EDIT_CANDIDATE_UNRENDERABLE` | 新码；任务流走 `draft.failed`，同步路由 422/423/409 |
| `validate_operations` 若干诊断补齐 `code` | 修复既有隐性缺陷（此前会抛 TypeError） |
| 历史 Schema 计划正文引用未变 | 新增 `editPlan` 引用 `urn:anae:contract:sound-edit-plan:v1`，校验需注册该 URN（测试/校验脚本已注册） |

旧 M3-02/03/04 行为保持：创建流程仍使用完整 SoundPlan（`plan.*` 事件与映射核对不变）；
`tests/sound-plan` 131 项、`tests/script-execution` 19 项、`tests/project-history` 67 项、
浏览器 `sound-planning` 11/11、`agent-draft` 13/13 全部通过。

## 7. 多轮编辑前后的真实工程差异

确定性 Provider + 真实 HTTP + 真实隔离构建 + 真实原生引擎（场景 A，完整记录见
`work/m3-05/browser-final/`、`work/m3-05/audio-metrics.json`）：

| 轮次 | 请求 | 语义差异（宿主核对） | 保留结果 | 应用后修订 |
| --- | --- | --- | --- | --- |
| 1 创建 | 清脆金属碰撞 | 新增 5 节点/5 连线/1 包络/输出 | — | 2 |
| 2 参数 | 保留撞击瞬态，只延长高频衰减 | 仅 `m-high.decay` 0.18→0.6（`changedNodes=1`，无结构/包络/输出/时间线变化） | impact-transient ✓、metal-low ✓ | 3 |
| 3 参数 | 把刚才那层音量降低，其他保持 | 仅 `m-high.gain` 0.45→0.25（第 2 轮 decay 0.6 保留；先丢弃一次候选未写工程） | impact-transient ✓、metal-low ✓ | 6（丢弃后重新生成应用；2→3 撤销、3→4 重做、4→5 撤销、5→6 重做后） |
| 4 结构 | 加一层低频机械震动，保留金属声 | 新增 `m-mech`（anae.modal-resonator）+ 2 条连线（`w-burst-mech`、`w-mech-mix`） + `m-mix.inputs` 2→3；原 5 节点参数、5 条连线、输出逐一不变 | 三个原声层 ✓；共享 `m-mix` 声明为 `additive` 且宿主核实 | 7 |

保存/重开后再继续编辑（第 5 轮）：重开后 `edit records=4`、原计划、图（decay 0.6、gain 0.25、
`m-mech`）全部恢复且不调用模型；继续把 `m-high.gain` 降到 0.2 → 应用成功，decay 0.6 与
`m-mech` 保持，编辑记录 5 条。

非金属场景与反例由 `tests/iterative-edit/test_edit_contract.py` / `test_edit_pipeline.py`
覆盖（见 §10、§11）。

## 8. 非目标内容保持不变的证据

- **逐字段比较**：`test_round_two...` 对应用前后的每个非目标节点、连线做 JSON 逐字段相等断言；
  `test_round_three...` 断言 `metal-low` 参数与连线不变；`test_round_four...` 对既有节点（除
  `m-mix.inputs` 容量）与既有连线、输出逐一相等断言；浏览器场景同样逐项比较；
- **保留约束**：`editScope.preserve` 逐项 `ok:true`（impact-transient / metal-low / metal-high），
  `preserveFailed=0`；被保留声层的路径与输入连线在候选图上核对；
- **事件与包络**：`test_existing_events_and_envelopes_are_preserved` 在带真实时间线事件的工程上
  只改音高：事件目标、门限节点、连线、输出不变，`changedTimelineEvents=0`、`changedEnvelopes=0`；
  金属轮次中 `m-out` 包络与时间线不变；
- **素材/子图/元数据**：本轮受限操作与语义差异不包含素材资产、子图定义或工程元数据修改；
  事件/状态、公开参数映射不支持局部修改（明确拒绝或不在允许操作内，见 §14）；
- **锁**：`test_locked_target_is_refused_before_any_generation_or_write` 锁定目标节点后编辑失败于
  计划校验，无生成调用、无构建、工程与历史不变；锁定节点的新连线/删除/改参数均被拒绝
  （`test_edit_operations_cannot_rebuild_or_touch_a_locked_node`、单元测试）；
- **原计划**：应用编辑后 `GET /agent/plans/{原planId}` 的 `appliedRevision` 仍为 2、层参数仍为
  原始 0.18；历史 `plans[]` 同样；仅 `mapping` 更新为当前图（`graphRevision` 前进）。

## 9. 真实音频渲染对照

真实原生引擎（AppContainer 隔离构建 + 原生渲染），48 kHz / 单声道 / 1.0 s；确定性检查：
同一候选连续两次预览字节相同、应用后工程渲染与候选预览字节相同（各轮均为 true）。
指标来自 `work/m3-05/audio-metrics.json`（`work/m3-05/measure_audio.py` 可复跑）：

| 轮次 | 侧 | WAV 字节 | Peak（PCM16） | RMS(0–1s) | Early(0–0.15s) | Mid(0.35–0.65s) | 0.45–0.95s | 静音 | 削波 | SHA-256(前16) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2 延长高频衰减 | base | 96 044 | 7460 | 0.014325 | 0.036784 | 0.000182 | 0.000035 | 否 | 否 | 2ffe82624bf8ba6b |
| 2 延长高频衰减 | candidate | 96 044 | 6605 | 0.014293 | 0.036633 | **0.000224 (+23%)** | **0.000045 (+29%)** | 否 | 否 | 79504f506761fceb |
| 3 降该层增益 | base | 96 044 | 6605 | 0.014293 | 0.036633 | 0.000224 | 0.000045 | 否 | 否 | 79504f506761fceb |
| 3 降该层增益 | candidate | 96 044 | **5736 (−13%)** | **0.013267 (−7%)** | 0.034014 (−7%) | 0.000196 (−13%) | **0.000038 (−15%)** | 否 | 否 | bf8a6a5a7592c114 |
| 4 加低频共振层 | base | 96 044 | 5736 | 0.013267 | 0.034014 | 0.000196 | 0.000038 | 否 | 否 | bf8a6a5a7592c114 |
| 4 加低频共振层 | candidate | 96 044 | 5475 (−5%) | **0.014189 (+7%)** | 0.036365 (+7%) | **0.000249 (+27%)** | **0.000060 (+56%)** | 否 | 否 | 3d109f4bb9b123b2 |

解读与边界：

- 第 2 轮目标参数是"高频模态衰减"，碰撞能量集中在起音，整体峰值略降（相位叠加变化）；
  0.35 s 之后的中段能量 +23%、0.45–0.95 s 尾段 +29%，符合"延长共鸣"的预期方向；
  浏览器场景在 0.45–0.95 s 窗口测得 1.34×；Python 集成测试断言该比值 >1.2×、且大于 0.5×
  的整段 RMS 没有变成静音；
- 第 3 轮只降低 `m-high.gain`：峰值 −13%、RMS −7%、中/尾段 −13%/−15%，非目标层参数不变；
- 第 4 轮新增低频共振层：RMS +7%、中段 +27%、尾段 +56%、0.65–0.95 s 由 0 变非零（新增低频
  余振），同时既有节点/连线/输出不变；
- **没有做**：听评结论、M3-06 频谱/响度分析、语义评价；上述只是客观渲染指标与结构核对的
  一致性证据，不能证明"更好听"或真实模型的理解质量。

## 10. 锁定、并发和旧修订反例

| 反例 | 结果（均有自动化断言） |
| --- | --- |
| 修改锁定节点参数/包络、删除锁定节点、给锁定节点加/删连线 | 计划校验 `EDIT_LOCKED`（无生成/构建/写入）；隔离构建前 `LOCKED_SCOPE` 兜底 |
| 锁定层内节点作为 target | `EDIT_LOCKED` |
| 共享输出/混音增益影响被保留声层 | 生成前阻断 `EDIT_SHARED_IMPACT_ON_PRESERVED`；无生成调用、无写入 |
| 影响其他声层未声明 `sharedImpact` | 生成前阻断 `EDIT_SHARED_IMPACT_UNDECLARED`（或构建后判违规进入修复） |
| `additive` 声明与真实拓扑不符（改了非容量参数/删既有连线） | 按 `modifies` 判定，影响保留层时被拒绝 |
| 删除无关声层/整图替换 | 未声明删除 `EDIT_NODE_REMOVAL_UNAUTHORIZED`、新增未声明 `EDIT_NEW_NODE_UNDECLARED`；修复后仍违规 → `EDIT_SCOPE_VIOLATION`，无草稿 |
| 保留 id 交换混音器端口 / 改未声明参数 / 改未声明包络 | 语义差异判 `EDIT_CONNECTION_CHANGE_NOT_ALLOWED` / `EDIT_PARAMETER_CHANGE_UNAUTHORIZED` / `EDIT_ENVELOPE_CHANGE_UNAUTHORIZED` |
| 删除仍被连线的节点、删输出节点、引用不存在节点/模块/端口、越界参数 | 宿主校验诊断；可修复则进入同一次修复预算，否则失败且工程不变 |
| 候选无法渲染（共振器无音频输入） | `EDIT_CANDIDATE_UNRENDERABLE` → 修复成功（第 4 轮测试）或失败不生成草稿 |
| 空操作 | `EDIT_NO_CHANGE` |
| 生成后用户手工改工程（修订过期） | 预览/应用 409 `REVISION_CONFLICT`；草稿 `expired`、编辑记录 `expired`；工程保留手工修改；再次使用 422 `DRAFT_NOT_PENDING` |
| 同一草稿重复应用 | 第二次 422 `DRAFT_NOT_PENDING`，只产生一次提交 |
| 快速连续/任务取消 | 取消后 `draft.cancelled`，无草稿、无写入、无编辑记录；生成期间修订变化报 `REVISION_CONFLICT` |
| 跨工程/迟到响应 | 草稿与编辑记录绑定 sessionId；A 的草稿在 B 中 apply → 404；B 的图/历史无痕；B 的 edits 为空 |
| 自动修复再次违反约束 | 修复预算耗尽 → `EDIT_SCOPE_VIOLATION`，工程/修订/历史不变 |
| 未授权共享节点修改（新增连线终点是未授权既有节点） | `EDIT_CONNECTION_ENDPOINT_UNAUTHORIZED`；从既有节点引出新分支（源不变）允许 |
| 清除/替换工程元数据、改模块、移动层、改时间线事件 | `EDIT_MODULE_CHANGE_NOT_ALLOWED`/`EDIT_LAYER_CHANGE_NOT_ALLOWED`/`EDIT_TIMELINE_CHANGE_NOT_ALLOWED`（生成提示也不引导这些操作） |

## 11. 自动化测试命令与结果

```powershell
$env:PYTHONPATH = "$PWD\services\anae-api;$PWD\packages\anae-core\python"
$env:ANAE_NATIVE_LIBRARY = (Resolve-Path 'work\m2-5-native-engine\build\anae-native.dll').Path
foreach ($s in 'iterative-edit','sound-plan','programming','project-history','script-execution',
               'agent-history','agent-provider','python-core','python-sdk','anae-api') {
  .\.venv\Scripts\python.exe -B -m unittest discover -s "tests/$s"
}
npm test
npm run build
node scripts/browser-verify.mjs --base http://127.0.0.1:25407 --scenario iterative-editing ...
```

| 套件 | 结果 |
| --- | --- |
| `tests/iterative-edit`（新） | **74 通过 / 0 失败**（校验/差异/范围/预检 40、真实 HTTP+隔离构建+渲染 25、Schema 9） |
| `tests/sound-plan` | 131 通过 |
| `tests/programming` | 25 通过 |
| `tests/project-history` | 67 通过 |
| `tests/script-execution` | 19 通过 |
| `tests/agent-history` | 86 运行 / 85 通过 / 1 跳过（既有跳过） |
| `tests/agent-provider` | 76 通过 |
| `tests/python-core` | 357 通过 |
| `tests/python-sdk` | 161 通过 |
| `tests/anae-api` | 92 通过 |
| Python 合计 | **1088 运行，1087 通过，1 跳过** |
| `npm test`（Node/TS） | **862 通过 / 0 失败**（新增 `iterative-edit-contract` 6 项） |
| `npm run build`（vue-tsc + vite） | 通过 |
| `git diff --check` | 干净 |

失败项：无。新增测试分布：

- `test_edit_contract.py`（40）：计划校验（未知层/节点/参数/模块/端口、越界、锁、保留冲突、
  空目标、包络可自动化与顺序、新节点 id 复用、clarify、目标与保留互斥、宿主字段剥离）；语义差异
  （乱序/浮点噪声/结构/输出/时间线）；范围核对（声明参数通过、未声明参数/节点/连线、整图替换、
  端口交换、声明删除、锁、共享保留、additive、未授权终点、时间线、空操作、输出）；
  影响预检（叶子/共享输出/未声明/additive）；
- `test_edit_pipeline.py`（25）：场景 A 四轮 + 应用/撤销/重做 + 丢弃/重新生成 + 保存/重开/继续编辑；
  场景 B 手工修改保留与 stale 计划；锁定；共享阻断与声明共享输出；事件/包络保留；无可试听性
  修复与拒绝；无历史工程按节点编辑；澄清；整图替换拒绝；越权修复成功/耗尽；未知参数修复；
  重复应用；过期 409；取消；路由 `mode` 分类与跨工程迟到响应；历史 Schema 校验与重开；
  私有字段拒绝；
- `test_edit_schema.py`（9）：三份公开示例 Schema + 语义校验、宿主绑定计划与映射/范围结果、
  未知字段/替换类型/时钟/上限反例；
- `tests/anae-editor/iterative-edit-contract.test.ts`（6）：示例解析、读取器拒绝、摘要行、
  载荷提取、历史记录类型、客户端方法；
- 浏览器 `iterative-editing`（7）：见 §12。

## 12. 浏览器验证证据

独立服务：`127.0.0.1:25407`（`work/m3-05/sessions3`、独立设置文件 `agent-profiles3.json`、
构建产物 `apps/anae-editor/dist`）；确定性 Fake Provider；1920×1080；未触碰 5199。

| 场景 | 结果 | 证据 |
| --- | --- | --- |
| `iterative-editing`（新） | **7/7**（6 功能 + 1 环境；0 控制台错误、0 网络错误） | `work/m3-05/browser-final/results-ui.json`、`fixtures/shots/iterative-01…06*.png`（6 张） |
| `sound-planning`（回归） | **11/11**（10 功能 + 1 环境） | `work/m3-05/reg-sound-planning2/` |
| `agent-draft`（回归） | **13/13** | `work/m3-05/reg-agent-draft2/` |

`iterative-editing` 检查项：

1. `m3-05.create-metal`：创建金属碰撞（5 节点/5 连线）并应用（修订 2）；
2. `m3-05.edit-round2-decay`：编辑请求→草稿卡显示 `m-high.decay`；计划卡该层标"部分实现"；
   编辑记录语义差异只有 `decay 0.18→0.6`、保留项全通过；A/B 预览头 `base`/`candidate`、同格式、
   尾段能量比 1.34×、峰值 5505、预览不写工程；
3. `m3-05.apply-undo-redo`：界面应用（命中测试点击）→ 修订 2→3；非目标节点与连线逐一不变；
   `编辑→撤销` 恢复 decay 0.18、`重做` 恢复 0.6；重做后渲染与已应用渲染字节相同；
4. `m3-05.edit-round3-gain`：丢弃一次候选（工程不变、记录 `discarded`）→ 重新生成→应用：
   gain 0.45→0.25、decay 保持 0.6、低频层不变、连线不变；
5. `m3-05.edit-round4-structure`：新增 `m-mech` + 2 条连线 + 混音输入 2→3，`sharedImpact` 为
   additive；既有节点/连线/输出不变；
6. `m3-05.save-reopen-continue`：保存 → 历史含 4 条应用编辑、4 个编辑草稿（含 `editId`）、原计划；
   重开后图/编辑/计划恢复且不调用模型；继续编辑 gain→0.2 应用成功，前几轮修改保留（记录 5 条）。

截图：`iterative-01-created`、`-02-edit-round2`、`-03-applied`、`-04-round3`、`-05-round4`、
`-06-reopened-continued`（另有 5 张既有保存/渲染截图）。

## 13. 新版前端对接说明

见 [docs/development/m3-05-frontend-handoff.md](m3-05-frontend-handoff.md)：接口清单（不变/新增/
字段变化/错误码）、TypeScript 类型与读取器、完整调用时序、9 类脱敏样例（参数修改、结构修改、
澄清、锁定冲突、修订过期、自动修复、取消、工程切换/迟到响应、成功应用）、逐项 UI 展示建议
（意图/目标/前后值/结构变化/A-B 试听/保留结果/共享影响/澄清/错误与重新生成/应用丢弃/计划卡
与历史）、旧前端已知表现与最小适配点、手测验收步骤。

最小前端适配点（全部为加性；本轮没有实现）：显示 `editPlan`/`editDiff`/`editScope`；A/B 试听
传 `side`；展示澄清问题与候选；展示 `edits[]` 修改历程；应用/丢弃后按 `edit` 响应与修订刷新；
错误码到文案（含 `EDIT_CANDIDATE_UNRENDERABLE`、`EDIT_SHARED_IMPACT_ON_PRESERVED`）。

## 14. 未验证内容与剩余风险

- **真实模型未运行**（无授权凭据，未读取任何私人 Key）：多轮意图理解（"刚才那层"、保留要求）、
  编辑计划质量、共享影响判断、定位歧义识别都只由确定性 Provider 的脚本回复验证了管线，不能
  宣称真实模型具备稳定的多轮设计能力；真实调用成本/时延未测；
- **未做听评**：结构一致与客观 RMS/峰值方向不等于听感；没有 Audio Analyzer/Audio Evaluator；
- **新前端未联调**：新前端由协作者并行开发，本轮只交付接口、类型与交接材料；
- 边界/不支持：动态控制（外部参数/事件/状态绑定）仍 `unsupported`；局部编辑不支持改时间线
  事件、改模块、移动工程层、整图替换；物理素材/子图保护仅在"不允许的改动被范围核对拒绝"层面
  成立，未做素材引用完整性专项；
- 旧前端两个表现（原计划卡生命周期被编辑草稿改写、无前后值/保留/A-B/澄清 UI）由服务端保护与
  交接材料缓解，但旧 UI 本身未修；
- 真实编辑计划只有 1 次规划调用：模型若一次给不出合法计划或正确保留约束，本轮失败、需用户
  重新发起（与创建流程预算一致，未放宽）；
- 可试听性探测只覆盖渲染成功，不判断响度/听感是否符合预期；静音但可渲染的候选不会被此探测拦截
  （由计划/保留/差异与用户试听判断）。

## 15. 项目负责人可实际体验的操作步骤

**A. 一键自动化（确定性 Provider，已执行通过）**

```powershell
cd D:\Intern\ANAE\sonic-kiln-starter\work\anae-integration
# 终端 1：隔离 API（独立端口/会话目录/设置文件）
$env:ANAE_NATIVE_LIBRARY = (Resolve-Path 'work\m2-5-native-engine\build\anae-native.dll').Path
$env:ANAE_SESSIONS_DIR = (Resolve-Path 'work\m3-05\sessions3').Path
$env:ANAE_AGENT_SETTINGS_FILE = (Join-Path (Resolve-Path 'work\m3-05').Path 'agent-profiles3.json')
$env:ANAE_API_UI_DIR = (Resolve-Path 'apps\anae-editor\dist').Path
$env:PYTHONPATH = (Get-Location).Path + '\packages\anae-core\python'
.\.venv\Scripts\python.exe -B -m uvicorn app:create_app --factory --app-dir services/anae-api --host 127.0.0.1 --port 25407
# 终端 2（等 health 就绪）
node scripts/browser-verify.mjs --base http://127.0.0.1:25407 --scenario iterative-editing `
--sessions work/m3-05/sessions3 --out work/m3-05/browser-final --width 1920 --height 1080
```

**B. 在现有 Studio 里手动体验（无真实 Key 时用 Mock Provider）**

1. 用上面的命令启动隔离服务（或复用 `work/m3-05/browser-final` 里保存的工程）；浏览器打开
   `http://127.0.0.1:25407/`；
2. 在右侧「模型设置」新增/激活 Mock Provider（`kind=mock`，无需 Key）；模型回复由
   `mock_tasks` 确定性生成；
3. 输入「帮我制作一声清脆的金属碰撞音效」→ 生成草稿 →「试听草稿」→「应用到工程」；
4. 输入「保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。」→ 草稿卡显示改动参数标签，
   计划卡对应层显示"部分实现"，试听候选用 `preview?side` 试听前后（或在网络面板调用
   `POST .../preview {"side":"base"}`）；「应用到工程」后撤销/重做各一次；
5. 继续输入「把刚才那层的音量降低一点，其他设置保持刚才的结果。」→ 先「丢弃」一次候选确认
   工程不变，再重新生成并应用；
6. 输入「再加一点低频机械震动，让撞击更有重量。」→ 应用后确认新增节点与两条连线、原节点不变；
7. 保存（编辑器里另存/保存）、关闭、重开该工程；在 `GET /api/anae/v1/projects/{sid}/agent/edits`
   查看编辑记录；重开后继续一轮修改；
8. 想验证"需要澄清"：输入「把那个声音调低一点。」（Mock 会返回澄清；或真实模型给出候选）→
   应看到 `edit.clarification`/`draft.failed`，工程不变；
9. 真实模型：在模型设置里配置自己的 Provider 后重复 3–7；本轮未执行真实模型验证。

**C. 真实模型测试入口**

配置真实 Provider（BYOK）后运行同一 `iterative-editing` 场景需替换 Fake Provider；本轮未提供
真实模型自动跑法（避免读取/写入私人凭据）。可手动按 B.9 执行；结果需单独记录，不能与确定性
结果混同。
