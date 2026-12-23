# M3-05 · Iterative Editing 多轮局部编辑

2026-12-14 · M3-05a 联合技术验收通过。基线 main 0a96d33，依赖 M3-03 与 M3-04a。建议分支 feat/m3-05-iterative-editing。返修从 M3-05a 起。一次交付。

## 用户目标与前端分工

用户在统一 Agent 输入框中连续修改同一声音，能先试听和检查差异，再决定是否应用。M3-05 首轮使用旧 Studio。M3-05a 已解除前端冻结，按文末联合任务执行。

## 实施范围

- 阅读 docs/contracts 下 agent-sdk-programming、agent-script-execution、agent-project-history、sound-plan、agent-execution-events 和 anae-http-api。检查 services/anae-api/app.py 与 anae_agent 下路由、programming.py、planning.py、soundplan.py、执行和历史实现。可改这些模块、packages/anae-api-client、相关 tests、scripts/browser-verify.mjs 与文档。优先复用 packages/anae-core/python 公开能力。核心缺口先举证，避免新增工程系统。
- 当前工程文档是唯一真源。用实时图、修订、同工程同会话已应用的计划和真实映射定位目标。历史缺失时允许按当前图明确选定目标。手工改动优先。未应用、丢弃及其他工程草稿不得作为已应用基线。目标有歧义时澄清，无法满足约束时明确说明。
- 模型仅提议受限增量操作。宿主独立确定可改范围，检查锁、共享依赖、引用及预算。对实际 SDK 候选与原图做语义差异核对。不得放任模型自报范围、重建全图、改无关字段或绕过锁。至少支持参数、包络和一种局部结构编辑。共享节点可能影响其他层时隔离改动或停止澄清。
- 复用 M3-03 隔离执行和有限修复、M3-04a 计划映射核对、现有草稿代码、差异、试听、应用、丢弃及事务。修复后重验，不能扩大范围。过期预览和应用返回 409，拒绝重复写入。一次确认只产生一笔撤销事务。按现有历史契约记录修订、目标、结果和关联，保留旧工程兼容与隐私保护。
- 公共字段优先可选增量，同步契约、Schema、类型、样例和测试。新前端交接文档 docs/development/m3-05-frontend-handoff.md 列明现有调用顺序、事件、字段、错误、脱敏样例、需适配点及验收步骤。

## 验收与交付

1. 金属碰撞连续应用两轮，先只延长高频共鸣，再只降低该层增益。保持瞬态、其他层、素材、事件和锁不变。验证第二轮继承首轮及最新手工编辑。另测非金属工程的一次局部结构修改。
2. 用真实 HTTP、SDK、引擎和现有 Studio 验证试听不写入、应用、撤销重做、保存重开继续编辑。提供前后图差异、音频证据、修订及历史。覆盖越界、锁冲突、共享路径、歧义、旧修订、取消、重复应用、跨工程迟到响应与失败无写入。
3. 回归 Python、Node、类型、构建及浏览器 sound-planning、agent-draft 和新增多轮场景。独立端口、独立数据目录，不碰 5199。区分模拟和真实模型、客观渲染与人工听评。
4. 更新 docs/development/m3-05-iterative-editing.md、进度和 issue.md。交付命令、结果、未验证项和前端交接材料。P2/P3 登记。暂不做 M3-06 分析、自动优化、完整版本回滚或新前端合并。由 Tech Leader 复验后提交推送。

## 实施记录 · Programmer 自测通过，独立复验见文末

基线 `main 0a96d33`，分支 `feat/m3-05-iterative-editing`；未提交、未推送、未合并；
`apps/anae-editor` 与协作者分支未改动。完整报告见
[m3-05-iterative-editing.md](../m3-05-iterative-editing.md)，新前端材料见
[m3-05-frontend-handoff.md](../m3-05-frontend-handoff.md)。

### 实现

- `anae_agent/editplan.py`（新）：SoundEditPlan 校验/绑定、语义差异、影响分析、范围/保留/
  共享/锁/输出/时间线核对、静态预检、修复诊断；
- `app.py`：路由 `mode`（`create`/`edit`）、编辑规划 stage（≤1 次）、受限局部操作 + 修复预算、
  隔离构建、候选可试听探测、范围核对、`edit.*` 事件、编辑记录与生命周期、`edits` 端点、
  预览 `side`、历史合并与原计划生命周期保护；
- `planning.py`：编辑计划/编辑生成 Skill 与提示词（实时图、已应用计划+stale、上一次编辑、
  最近对话）；`programming.py`：编辑白名单（+`node.remove`/`connection.remove`）、锁检查、
  删除操作的引用检查、路由 `mode`、补齐缺失 `code` 的既有诊断；`execution.py`：`run_build`
  接受调用方白名单；`history.py`：`edits[]`、草稿 `mode/editId`、可删除操作类型；
  `mock_tasks.py`：Mock Provider 的确定性编辑回复；
- 契约：`sound-edit-plan.md` + `sound-edit-plan.v1.schema.json` + 三份示例；历史 Schema 增加
  `edits[]`/`editRecord`/`draft.mode`/`editId`；SDK 编程/执行事件/HTTP/SoundPlan/版本规则加性更新；
  ADR 0014；
- 类型：`packages/anae-api-client/src/edit-plan.ts` + `index.ts`；
- 测试：`tests/iterative-edit`（74 项：40 校验/差异/范围/预检 + 25 真实 HTTP/隔离构建/渲染 +
  9 Schema）、`tests/anae-editor/iterative-edit-contract.test.ts`（6 项）、Fake Provider 编辑支持；
- 浏览器：`browser-verify.mjs` 新增 `iterative-editing` 场景（7 项）。

### 验收读数

- 场景 A：金属碰撞连续 3 轮局部修改（延长高频衰减 → 降该层增益 → 新增低频机械共振层），
  保留瞬态/其他声层/事件/包络；丢弃候选、重新生成、应用、撤销/重做、保存/关闭/重开、
  重开后继续编辑全部通过；原计划 `appliedRevision` 与正文不变，映射按当前图重算。
- 场景 B：轮间手工改非目标节点（metal-low.frequency 500）保留；计划 `planStale=true`；
  第 3 轮 `decay 0.6` 继承；撤销回到手工修改后状态。
- 场景 C：锁定目标 `EDIT_LOCKED`（无生成/构建/写入）；共享输出影响保留声层生成前阻断
  `EDIT_SHARED_IMPACT_ON_PRESERVED`；声明 `modifies` 且无保留时允许并展示影响；`additive`
  混音新层经宿主核实后允许。
- 场景 D：非金属工程（正弦+门+触发事件）的局部参数修改；事件/连线/输出不变。
- 场景 E：无 Agent 历史的工程按显式节点编辑成功。
- 场景 F：整图替换拒绝、越权修复成功/耗尽、未知参数修复、不可试听结构修复/拒绝、
  锁定删除拒绝、删除未声明节点、端口交换、空操作、重复应用、过期 409、取消、跨工程迟到
  响应均无错误写入。
- 音频（48 kHz/mono/1.0 s）：第 2 轮中段能量 +23%、0.45–0.95 s +29%；第 3 轮峰值 −13%、
  RMS −7%；第 4 轮 RMS +7%、中段 +27%、尾段 +56%；候选可复现且应用后工程渲染与候选一致。
- Python：**1088 运行 / 1087 通过 / 1 跳过**（iterative-edit 74、sound-plan 131、programming 25、
  project-history 67、script-execution 19、agent-history 86、agent-provider 76、python-core 357、
  python-sdk 161、anae-api 92）；Node/TS：**862 通过**；`npm run build` 通过；`git diff --check` 干净。
- 浏览器（独立端口 25407、独立会话目录）：`iterative-editing` **7/7**；
  `sound-planning` **11/11**；`agent-draft` **13/13**。

### 未完成 / 遗留

- 真实模型与听评未运行（无授权凭据）；新前端未联调（只交付接口、类型与交接材料）；
  动态控制/时间线局部修改/整图替换不在本轮范围；旧前端两个表现由服务端保护与交接材料缓解；
  I-023（创建模式仍可能产出不可渲染草稿）与 I-024（旧计划卡生命周期）登记在 issue.md。


## M3-05a · 历史隔离返修与新版 Studio 联合交付

已完成。集成基线 2c7761f，包含 M3-05 f8b74c9 和 PR #7 合并后的 main 3043fcc（update/frontend 4f7f661）。继续 feat/m3-05-iterative-editing。以下要求取代此前的前端冻结与分开交付安排。按顺序连续完成，统一验收，不启动 M3-06。

1. 修复 issue.md I-027、I-028。清空后服务端和客户端的历史、上下文、重试队列及迟到任务不能把旧记录带回查询、模型请求或磁盘。覆盖同文件多窗口和不同工程。保留工程、素材、设置和清空后新记录。展示历史与指代解析分离，仅同一工程同一对话已应用且当前图仍有效的结果可作指代依据。覆盖丢弃、撤销重做、手改、过期、新对话、保存重开。核验真实 HTTP、磁盘和模拟 Provider 收到的请求。
2. 对照 docs/development/m3-05-frontend-handoff.md 第 1 至 6 节和实际 API Client。允许修改 apps/anae-editor/src 下 Agent、面板、工作台、播放、工程状态和四语资源等必要文件。沿用统一输入，显式透传路由 mode、会话、基准修订，处理 edit.*、澄清回复、取消、锁冲突、409 和重试。禁止猜测已成功。复查 app.py 编辑规划固定 max_tokens=1800 和 temperature=0.1 对 PR #7 模型设置的覆盖，统一配置优先级与安全上限并断言实际请求。
3. 草稿展示真实目标、参数前后值、结构差异、保护约束、诊断及代码。通过现有 preview 的 base/candidate 同条件互斥试听，避免迟到音频串播，试听不改工程。确认一次只写一笔事务。修复 I-024，编辑生命周期和原始 SoundPlan 分离。用 listAgentEdits/getAgentEdit 和 edits[] 展示、恢复、去重、清除历史；校验保存、另存为、CAS、重开、跨工程隔离与旧格式。
4. 保留新版节点可视化、渐变曲线、合成器主题、缩放、繁中、WAV/MP3/OGG 导出和 Provider 设置。验证动态效果跟随真实状态。音频导出按实际支持情况测试格式与内容，不得夹带私人历史。禁止整套替换新版文件。同步 Schema、类型、契约和前端交接文档。
5. 新版 Studio 走统一输入，连续生成金属碰撞、延长高频共鸣、降低该层增益、增加低频层；覆盖手改保留、非金属例、歧义、清空、取消、试听、应用、撤销重做、保存重开再编辑。新增浏览器断言检查实际 UI、网络请求和修订，不能仅靠 API 旁路。两种分辨率及缩放主题检查。运行受影响 Python、Node、类型、构建、agent、agent-draft、sound-planning、iterative-editing。独立端口与会话，不动 5199。报告 docs/development/m3-05a-integration.md 提供命令、截图、音频、脱敏请求及剩余问题，区分模拟与真实模型、客观指标与听评。普通问题登记，交 Tech Leader 统一复验。

### M3-05a 实施记录 · Programmer 自测通过，2026-12-15 独立技术验收通过

基线 `2c7761f`（M3-05 `f8b74c9` + 新版前端 `3043fcc`/`4f7f661`），分支
`feat/m3-05-iterative-editing`，未提交、未推送、未切分支。报告：
[m3-05a-integration.md](../m3-05a-integration.md)。

**交付**

- I-027：历史代际 + 清空 ID 墓碑（edits/plans/drafts/conversations/runs）+ 迟到任务代际校验 + 保存/另存为重键；清空后磁盘/查询/模型请求/旧窗口 `PUT`/重启均不复活；新记录与工程保留；`DELETE` 返回 `historyGeneration`/`clearedEditIds`，`GET agent/edits` 返回 `historyGeneration`。
- I-028：`editplan.select_reference_edit` 仅接受同工程同对话、已应用、`appliedRevision ≤ 当前`、目标仍存在的记录；after 值比对给出 `applied`/`modified`；展示历史完整；`edit.started` 暴露 `referenceEdit`/`editHistoryCount`。
- 模型参数：`anae_agent/model_params.py` 统一阶段默认值/安全上限/优先级；路由、计划、编辑计划、生成全部 `stage=`；`model.params` 写入计划与执行摘要；移除编辑规划固定 1800/0.1；聊天流式继续用 profile 设置。
- I-024：服务端编辑生命周期与原始 SoundPlan 分离；新前端 `upsertHistoryEdit`，应用/丢弃/409 不再改写 `historyPlans`。
- 新 Studio：`mode` 透传、编辑卡（真实单位前后值/结构/保留/共享影响/诊断/代码）、A/B 互斥试听与 blob 释放、`edit.*` 阶段、澄清卡、编辑历史、409/锁冲突/取消/重试；保留节点可视化、主题、缩放、繁中、WAV/MP3/OGG 导出与 Provider 设置。
- 契约：`model.params`（两份 Schema + 样例）、`editDisplay`、`ModelTaskParams`/`SoundEditDisplay`、事件/HTTP/历史文档加性说明；交接文档补 M3-05a 落地说明。

**验证**

- Python：1116 运行 / 1115 通过 / 1 跳过（iterative-edit 100、sound-plan 131、programming 25、project-history 67、script-execution 19、agent-history 86、agent-provider 78、python-core 357、python-sdk 161、anae-api 92）。
- Node：868 / 868；`vue-tsc --noEmit`、`npm run build`、`git diff --check` 通过。
- 浏览器（独立端口/会话目录）：`iterative-editing` 22/22 功能 + 1 环境（30 张截图；0 非预期控制台/网络错误；1 次有意 409 记为 expected）；回归 `agent` 26/26、`agent-draft` 12/12、`sound-planning` 10/10、`audio` 3/3（各 +1 环境项）。
- 证伪项：清空后旧 bundle 回写、迟到任务注入、旧窗口/重启恢复、新对话/丢弃/过期/新工程指代、手改后 `modified`、删目标、锁冲突、取消、409、重复应用、重开/另存为，均有真实 HTTP/磁盘/模拟 Provider 请求或浏览器断言。

**未完成 / 遗留**

- 真实模型与人工听评未运行（无授权凭据）；M3-06 未启动。
- 清空历史同时清除已应用 SoundPlan 记录；之后编辑按节点 id 定位/保留（已文档化并按此测试）。
- 新登记问题见 `issue.md`（推理型模型参数预算、`editDisplay`/`model.params` 体积、清空后待处理草稿生命周期、A/B 无用户可调增益、浏览器 expected-error 约定）；I-001 已在本轮脚本中稳定（wait 本轮流式请求），已复验后关闭。
