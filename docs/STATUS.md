# ANAE Studio 当前状态

2026-12-30 · M3-05S [开放采样包与混合设计](development/hybrid-sound-sources.md)已接通 SDK 离线检索、区域处理及 Agent v2 索引。独立本地公共领域示例包已验证，官方 CC0 登记表为空。实时扩展、在线安装、真实模型和听评仍待验收。

M3-05S 已在本地接入分阶段测量、信号路径和受击等延迟事件的激励检查。自动复听会在电平差适中时衰减较响版本，保留段内动态。真实模型仅验证了两份已有计划的听评链路，音色仍待听评。

2026-12-18 · M3-05S 统一创作入口已接入自动听音。已适配的音频模型默认启用，其他模型继续文本工作流。CLAP 尚未接入。

2026-12-18 · M3-05S Qwen 3.8 Omni Flash 已接入可选的编辑前听音。当时默认关闭，已验证双音定向修改。复杂质感、人评和 Studio 端到端仍待测。

2026-12-18 · M3-05S 已接入[草稿复测和修改前支路分析](development/m3-05s-acoustic-review.md)。复杂质感修改仍不稳定，听评未通过验收。

2026-12-17 · M3-05S [第三版设计指南](development/sound-design-guide.md) 已接入，三题回归已渲染，双声间隔恢复，听评待做。[混合声源](development/hybrid-sound-sources.md) 仍为提案。

2026-12-17 · M3-05S 已移除按物体选配方的逻辑。三题首轮人评未通过。远处轰鸣偏好开启指导，纸声均未辨认，双声均未分开。[声音设计资料](development/sound-design-references.md)。详见 [实验记录](development/m3-05s-sound-quality.md)。

2026-12-15 · M3-05c 洗衣机真实生成与局部编辑通过，待用户听评。DeepSeek 通过独立加密配置副本运行，原 5199 保留。最终 8 秒、18 节点 16 连线，四声层，水声增益 0.16→0.14，保存重开一致。电机两路先混音后滤波，与计划直连有差异，保留 partial。

2026-12-15 · **M3-05b 真实模型生成与错误反馈：Programmer 自测完成，DeepSeek 部分场景自测通过，独立验收未通过，后续由 M3-05c 修复**（Qwen 仅保留根因复现与修复后部分创建证据；用户新增 DeepSeek profile 后完成 HTTP + 真实浏览器全链路：创建、保存重开、局部修改、连续第二次修改、非预设需求；确定性回归全绿）。[M3-05b 报告](development/m3-05b-real-model.md) · [任务卡](development/tasks/m3-05b-real-model.md)

2026-12-14 · **M3-05a 已交付 Programmer 自测，2026-12-15 独立技术验收通过**（M3-05 首轮独立验收的 I-027/I-028 已修复，新版 Studio 联合对接完成）。M3-04a 独立复验通过，M3-04 技术验收通过（I-019 至 I-021 已关闭）；M3-03 技术验收通过；M3-02g（I-013）已通过定向复验；M3-02f（I-010）与 M3-03a（I-011）保持通过。

2026-12-14 · [M3-05a 联合交付报告](development/m3-05a-integration.md) · [M3-05 交付报告](development/m3-05-iterative-editing.md) · [新前端对接材料](development/m3-05-frontend-handoff.md) · [SoundEditPlan 契约](contracts/sound-edit-plan.md) · [ADR 0014](adr/0014-iterative-local-editing.md)

2026-12-14 · [M3-04a 返修报告](development/m3-04a-sound-planning-repair.md) · [M3-04 交付报告](development/m3-04-sound-planning.md) · [SoundPlan 契约](contracts/sound-plan.md) · [ADR 0013](adr/0013-sound-plan-driven-authoring.md)

2026-12-14 · [本轮证据](PROGRESS.md) · [M3-02g 报告](development/m3-02g-history-save.md) · [定向返修报告](development/m3-02-m3-03-targeted-repair.md) · [M3-03 交付报告](development/m3-03-script-execution.md)

**M2.5 技术验收通过。M3-01 Model Provider 模拟服务技术复验通过，真实云端及本地模型待实测。**
M3-02 两个关键缺陷已按真实 HTTP 反例修复并自测；M3-03 受控脚本执行、有限自动修复、隔离资源限制、
草稿试听与确认应用已实现。真实模型验证见 M3-05b（Qwen 根因复现 + DeepSeek 完整验收）；人工听评未做。尚未合并主线。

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
| M3-05b | 真实模型生成与错误反馈：Qwen 复现默认思考/截断/超时误报与提示词/UI 问题；结构化阶段思考/JSON/超时策略、`READ_TIMEOUT`/`EMPTY_CONTENT`、字段表/范围/关系/既有节点规则、计划与编辑计划各一次有界修复、共享影响提示与精确诊断；进度面板布局/取消命中/单一错误入口。**DeepSeek 真实验收通过**：HTTP 9 请求 42,817 tokens（计划 3/3、编辑计划 1/1 首轮通过；6 次模型调用全部 `stop`/`reasoning=0`），create/edit/save-reopen/连续第二次 edit/non-preset 全部通过（音频非静音/无削波/衰减/上扬）；真实浏览器 4/4；opt-in 真实测试 1/1。Qwen 因额度耗尽未做最终完整复测。确定性：Python 13 组 1188 运行/1185 通过/3 跳过，Node 871/871，浏览器 agent 26/26、agent-draft 12/12、sound-planning 13/13、iterative-editing 22/22（各 +1 环境项），真实 4/4；`vue-tsc`/构建/`git diff --check` 通过。I-035/I-036/I-038 已修复，I-037 已缓解。 |

## 本轮能力边界

- 动态声音**设计**可以完整表达（RPM/Throttle/Load、Material/Speed/Weight、WindSpeed/RainIntensity、事件、状态），但外部参数绑定、外部事件与状态机在受限操作集内仍为 `unsupported`，UI 标「待实现」并给原因；真正的运行时控制留给 M3-10 与 M6。
- 计划是设计目标，不是测量结果。真实音频分析与听感评价属 M3-06 / M3-07。
- 真实模型：M3-05b 已按授权完成两段验证：① Qwen（OMNI / qwen-beijing / qwen3.8-omni-flash）用于根因复现与修复后部分创建，用户告知额度耗尽后停止，未再做 Qwen 最终复测；② DeepSeek（用户新增 `deepseek-flash` profile / 缓存 DPAPI Key / 只读设置副本）完成完整真实链路：创建、保存重开、局部修改、第二次连续修改、非预设需求（HTTP 与真实浏览器），真实模型产物 48 kHz 1.2 s 非静音/无削波/衰减/上扬。显式 opt-in 入口 `tests/real-model/test_configured_provider.py`（默认跳过）与浏览器 `--scenario real-model`（`ANAE_BROWSER_REAL_MODEL=1`，拒绝 Qwen profile）已实跑通过。真实 429/超时/空正文、真实结构编辑与澄清仍由确定性测试覆盖，未在 DeepSeek 上自然触发。
- M3-05/M3-05a 局部编辑不支持整图替换、时间线事件修改、模块替换与工程层移动；动态控制仍 `unsupported`；旧 Studio 已由新版 Studio 取代（旧前端不再修改）。清空创作历史会同时清除已应用 SoundPlan 记录，之后的编辑按当前图节点 id 定位/保留，不再获得逻辑声层 id 提示。
- 模型参数对推理型真实模型仍需按实测调整：M3-05b 默认对结构化阶段关闭思考并启用 JSON 模式（仅文档 preset），用户显式开启思考时覆盖并放大预算；DeepSeek 最终运行计划 3/3、编辑计划 1/1 首轮通过，但更早运行仍出现过首轮字段/关系/共享影响偏差并依赖提示词修正或一次有界修复，不能声称 100% 一次通过。
- 浏览器报告中 1 次有意 409 以 `expectedNetworkErrors/expectedConsoleErrors` 单列记录（仍写入报告，不算作意外错误）。

产品及 SDK 0.3.0，SoundGraph 0.2.0，工程 v4，HTTP v1，执行协议 `anae-execution/1`。详见[版本规则](versioning.md)。

2026-12-18 · M3-05S 已修复重复音频输入与定时噪声触发的计划冲突，两份失败计划已恢复并重开验证，真实新请求的成功率待统计。

2026-12-19 · M3-05S 本地混合实验。将 services/anae-api、packages/anae-core/python 和 work/m3-05s/research/_pydeps 加到 PYTHONPATH，用 .venv/Scripts/python -B scripts/sample-mix-lab.py 复现。4 个本地 PD 候选选出水流、机械和包装纸片段。逐层静音均改变输出，峰值 0.353，SDK 重开和 Studio API 渲染一致。来源在 work/m3-05s/mix/sources.json。角色和包络由实验脚本指定，尚未接入在线规划，未做听感验收。

2026-12-19 · M3-05S 自动选材离线实验已替代四条固定编号。根据本地 45 条来源记录筛出 23 份录音，20 条许可条件不匹配，两条超过 10 MiB。23 份产生 17,722 个重叠窗口。沿用上一节环境，python scripts/sample_intake.py --fetch 可选下载，scripts/sample-mix-lab.py 离线联合选材并按静音差值压低过强声层。work/m3-05s/auto-mix 下有筛选报告、来源、工程及 WAV。两次渲染、保存重开、Studio HTTP 音频相同，sound-plan 170 项通过。仍依赖本地研究表和缓存，尚未接入聊天规划或听感验收。

2026-12-20 · M3-05S。Studio 异步创作草稿接入本地录音。模型可逐层提出听觉目标，宿主联合选材、裁切、变速和绑定。浏览器使用模拟模型，已验证纯合成、纯采样和混合工程的试听、应用和保存。未调用付费模型，真实模型的自主决策与听感待验。见 [任务记录](development/tasks/m3-05s-sound-design.md)。

2026-12-20 · M3-05S。Studio 草稿按计划时长试听，A/B 定位改动窗口，变速选材按频谱估计评分，混音器输入可独立测量。异步草稿共享调用预算。模拟模型浏览器验证 12、6、1.4 秒。未验证真实模型音质。详见[首批记录](development/tasks/m3-05s-sound-design.md)。

2026-12-23 · M3-05S。异步新建采样草稿最多在本地比较三份混音。对照只换一个录音来源，用计划中的峰值、上升时间及选材误差筛选。模拟模型和真实 Studio 已验证换源、保留首选和纯合成路径。没有新增模型请求。听感和真实模型决策仍待验证。详见[任务卡](development/tasks/m3-05s-sound-design.md)。

2026-12-24 · M3-05S。采样换源按时间顺序逐一匹配活动段，避免同一段持续声音重复匹配多个分离动作。新增回归先复现误选，修复后 unittest discover -s tests/sound-plan 共 193 项通过。仅保护测得的活动间隔，不推断语义动作。

2026-12-25 · M3-05S。纯合成自动修订在请求 A/B 复听前检查分离的活动区间，与采样换源共用判定。两段 100 ms 声音相隔 200 ms，合并或漏掉后一段会被拒绝，提前 10 ms 可通过。unittest discover -s tests/sound-plan 全部 194 项通过。未调用真实模型。

2026-12-27 · M3-05S。合成草稿自动修订被拦截时，听音反馈区分测量失败、静音、满幅风险和声音活动丢失。SoundPlan 本地测试 195 项通过，未调用付费模型。
