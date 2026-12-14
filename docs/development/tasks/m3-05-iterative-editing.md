# M3-05 · Iterative Editing 多轮局部编辑

2026-12-14 · M3-05 独立验收未通过，待 M3-05a 修复历史清空与上下文隔离。基线 main 0a96d33，依赖 M3-03 与 M3-04a。建议分支 feat/m3-05-iterative-editing。返修从 M3-05a 起。一次交付。

## 用户目标与前端分工

用户在统一 Agent 输入框中连续修改同一声音，能先试听和检查差异，再决定是否应用。另一位协作者正基于 M3-04 改版前端。先在现有 Studio 验证，再单独对接新版。保持 apps/anae-editor 原样，不切换或合入协作者分支。确需界面适配时单列最小补丁与原因，先交付可独立验证的接口和用例，不重做面板。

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


## M3-05a · 清空历史与编辑上下文隔离

按 issue.md I-027、I-028 一次交付。沿用原任务开发范围，冻结前端。修复服务端历史清空、活动记录和模型上下文选择，覆盖清空后重存、重启、迟到任务、跨窗口、新对话、丢弃和同会话有效编辑。核对真实请求体、磁盘内容与工程修订。保证正常多轮编辑、保存重开不回退。更新契约、前端交接说明及报告，禁止提交私人数据。
