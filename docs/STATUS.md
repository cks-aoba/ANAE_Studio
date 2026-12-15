# ANAE Studio 当前状态

2026-12-14 · **M3-05a 已交付 Programmer 自测，2026-12-15 独立技术验收通过**（M3-05 首轮独立验收的 I-027/I-028 已修复，新版 Studio 联合对接完成）。M3-04a 独立复验通过，M3-04 技术验收通过（I-019 至 I-021 已关闭）；M3-03 技术验收通过；M3-02g（I-013）已通过定向复验；M3-02f（I-010）与 M3-03a（I-011）保持通过。

2026-12-14 · [M3-05a 联合交付报告](development/m3-05a-integration.md) · [M3-05 交付报告](development/m3-05-iterative-editing.md) · [新前端对接材料](development/m3-05-frontend-handoff.md) · [SoundEditPlan 契约](contracts/sound-edit-plan.md) · [ADR 0014](adr/0014-iterative-local-editing.md)

2026-12-14 · [M3-04a 返修报告](development/m3-04a-sound-planning-repair.md) · [M3-04 交付报告](development/m3-04-sound-planning.md) · [SoundPlan 契约](contracts/sound-plan.md) · [ADR 0013](adr/0013-sound-plan-driven-authoring.md)

2026-12-14 · [本轮证据](PROGRESS.md) · [M3-02g 报告](development/m3-02g-history-save.md) · [定向返修报告](development/m3-02-m3-03-targeted-repair.md) · [M3-03 交付报告](development/m3-03-script-execution.md)

**M2.5 技术验收通过。M3-01 Model Provider 模拟服务技术复验通过，真实云端及本地模型待实测。**
M3-02 两个关键缺陷已按真实 HTTP 反例修复并自测；M3-03 受控脚本执行、有限自动修复、隔离资源限制、
草稿试听与确认应用已实现。真实模型与人工听评未验证。尚未合并主线。

| 范围 | 结论 |
| --- | --- |
| M1、M2、M2-R | 历史验收基线。 |
| M2.5-12a、15a、15b | 技术复验通过。 |
| M2.5-10a 至 10k | 集成复验完成，10j/10k 独立复验通过。 |
| M3-01 | 统一模型 Provider、BYOK、真实流式对话、执行事件与 Studio 集成；模拟服务技术复验通过，真实模型待实测。 |
| M3-02 | 工程创作历史与 SDK 编程；第一轮复验问题已修复。第二轮 P0 同秒旧历史覆盖、P1 另存为历史同步已修复：持久化 `revision`/`writeId` 版本与临界区 CAS、目标版本交接与冲突保护；真实 HTTP、磁盘核对与浏览器链路通过。 |
| I-010 | P0 旧窗口保存覆盖同会话新消息/恢复已清空历史：普通保存改用本地基础版本，服务器版本变化即拒绝并保留本地内容与冲突诊断；重试同样受保护；另存为单独使用目标版本。真实 HTTP+TS Client+useAgentChat 反例前后均通过。 |
| I-013 | M3-02g P1 同路径编辑保存后历史被误判外部修改：服务端保存返回可信指纹衔接信息，前端普通保存用本地基础版本写回并重新绑定新 SHA；外部替换不被采纳且需显式清空；写失败可用同一版本重试。Tech Leader 反例复跑 sync true、重开历史 ok。 |
| I-011 | P1 隔离不可用时默认继续执行：产品入口默认且不可关闭地要求已验证 AppContainer，探测失败/弱模式统一拒绝（同步/异步一致），不自动修复、不生成草稿、不改工程、无残留；`job_limited` 仅测试显式构造且不产出可应用草稿。 |
| M3-03 | Script Execution：AppContainer lowbox + Job Object 独立执行进程（禁网/只读授权/禁子进程/资源与墙钟上限）、宿主二次校验、结构化诊断与默认 1 次有限自动修复、真实事件执行面板、草稿原生引擎试听、确认后一次可撤销事务应用。Programmer 自测：Python 915 运行 913 通过 2 跳过，Node 817，agent-draft 浏览器 12/12，隔离与宿主复核专项 13/13。M3-02f（I-010）和 M3-03a（I-011）复验通过。M3-02g（I-013）复验通过，M3-02 与 M3-03 联合技术验收通过。 |
| M3-04 | Sound Planning：版本化 SoundPlan 契约（`anae-sound-plan/1`，Schema 0.1 之外的独立格式版本 `1.0`）、宿主校验（单位/范围/唯一性/引用/真实模块与参数/端口/锁/预算）、**计划驱动**的受限操作生成、计划↔候选工程映射核对（`implemented/partial/missing/unsupported`）、`plan.*` 加性事件、计划卡 UI、按运行的 `.anae` 历史计划恢复。新增 `envelope.set` 与 `timeline.add` 两类早已存在于 Core 的操作。Programmer 自测：Python 972 运行 971 通过 1 跳过，Node 856 通过，浏览器 sound-planning 8/8、agent-draft 13/13，`npm run build` 通过，`git diff --check` 干净。真实模型与听评未验证。 |

| M3-04a | 映射与 Schema 定向返修：映射改为逐项核对真实候选图（模块版本、参数值、包络点、连线两端端口、输出端点、音频通路），共享路径差异降级依赖声层；差异进入同一次修复预算并重检，耗尽后如实 `partial`；历史 Schema 与真实序列化对齐（`plans`/`fileSha256`/`message.draft`/完整草稿），计划正文引用版本化契约；`preview-apply` 判定为自动化缺陷并修正脚本。Programmer 自测：Python 1014 运行 1013 通过 1 跳过，Node 856 通过，浏览器 sound-planning 10/10（两种分辨率）、agent-draft 13/13、agent 26/27（既有 I-001）。I-019/020 已修复，I-021 已判定。真实模型与听评未验证。 |

| M3-05 | Iterative Editing：SoundEditPlan 契约与宿主校验、语义差异与授权范围/保留/共享/锁核对、静态影响预检、受限局部操作（含 `node.remove`/`connection.remove`，仅编辑模式）、同一次修复预算（含不可试听修复）、候选可试听探测、A/B 预览 `side`、`edit.*` 加性事件、`edits[]` 历史与保存合并（原计划正文/`appliedRevision` 不变、映射按当前图重算）、路由 `mode` 与任务 `mode`、`GET /agent/edits`。首轮独立验收未通过（I-027/I-028），由 M3-05a 修复。 |
| M3-05a | 历史隔离返修与新版 Studio 联合交付：**I-027** 历史代际 + 清空 ID 墓碑 + 迟到任务代际校验，清空后内存/磁盘/模型请求/多窗口旧 bundle/重启均不复活旧记录，清空后新编辑与节点定位保留可用；**I-028** `select_reference_edit` 只接受同工程同对话、已应用、目标仍存在、`appliedRevision ≤ 当前` 的记录，并用 after 值区分 `applied`/`modified`，展示历史与指代解析分离；**模型参数**统一为「服务端安全上限 > 用户 profile 设置（越界钳制并上报）> 任务默认值」，路由/计划/编辑计划/生成全部走 `stage` 解析并以真实请求体断言，`model.params` 写入计划与执行摘要；**I-024** 编辑生命周期与原始 SoundPlan 分离（服务端 + 新前端）；新版 Studio 接入编辑卡（真实单位前后值/结构/保留/共享影响/诊断）、A/B 试听（互斥、迟到响应丢弃、释放 blob）、`edit.*` 阶段、澄清、编辑历史（`listAgentEdits`/`edits[]`）、409/锁冲突/取消/重试与 `mode` 透传；`editDisplay`/`model.params` 加性契约与类型；浏览器 `iterative-editing` 扩为 22 项功能检查 + 1 环境项（30 张截图、0 非预期错误、1 次有意 409 记为 expected）。Programmer 自测：Python 1116 运行 1115 通过 1 跳过（iterative-edit 100、sound-plan 131、project-history 67、agent-provider 78 等），Node 868 通过，`vue-tsc` 与构建通过；回归 `agent` 26/26、`agent-draft` 12/12、`sound-planning` 10/10、`audio` 3/3。真实模型与人工听评未验证。 |

## 本轮能力边界

- 动态声音**设计**可以完整表达（RPM/Throttle/Load、Material/Speed/Weight、WindSpeed/RainIntensity、事件、状态），但外部参数绑定、外部事件与状态机在受限操作集内仍为 `unsupported`，UI 标「待实现」并给原因；真正的运行时控制留给 M3-10 与 M6。
- 计划是设计目标，不是测量结果。真实音频分析与听感评价属 M3-06 / M3-07。
- 真实模型（BYOK 云端 / 第三方本地）未获得授权凭据，本轮未运行；模拟 Provider 只证明流程。
- M3-05/M3-05a 局部编辑不支持整图替换、时间线事件修改、模块替换与工程层移动；动态控制仍 `unsupported`；旧 Studio 已由新版 Studio 取代（旧前端不再修改）。清空创作历史会同时清除已应用 SoundPlan 记录，之后的编辑按当前图节点 id 定位/保留，不再获得逻辑声层 id 提示。
- 模型参数对推理型真实模型可能仍需按实测调整阶段预算（`STAGE_DEFAULTS`/`STAGE_LIMITS`）；本轮只用模拟 Provider 验证了参数传递、钳制与上报。
- 浏览器报告中 1 次有意 409 以 `expectedNetworkErrors/expectedConsoleErrors` 单列记录（仍写入报告，不算作意外错误）。

产品及 SDK 0.3.0，SoundGraph 0.2.0，工程 v4，HTTP v1，执行协议 `anae-execution/1`。详见[版本规则](versioning.md)。
