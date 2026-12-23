# ANAE Studio 待处理问题

2026-12-14 · 基线 5183111（第二轮返修与 M3-03 交付基于 04b95d2 工作区）· 以下条目尚未发布到 GitHub Issues，可按编号独立认领。认领时补负责人，关闭时附提交和复验结果。若影响工程安全或主流程，升级到当前任务卡。

## I-001 · P2 · 深度思考开关测试读到上一轮请求

状态：**2026-12-14 M3-05a 已修脚本读取方式，12 月 15 日独立复验通过并关闭**。原现象：agent 场景 26/27，`agent.thinking-toggle` 读到上一条消息的请求（`enable_thinking:false`、`lastInput:null`），`agent.stream-reply` 曾时序失败。修复：开关检查等待**本轮**携带该文本的流式聊天请求再断言 `enable_thinking`；`stream-reply` 不再等待快速流式下可能已结束的光效（光效由 `agent.aura-lifecycle` 慢速流单独覆盖）；错误注入阶段统一入口失败产生的 422 与完成后清理草稿的 404 登记为 expected 错误，仍写入报告。最终脚本 agent 26/26、0 非预期控制台/网络错误。证据：`work/m3-05a/final2-agent/`。真实模型下开关行为未验证（I-002），若真实开关失效按用户影响升级。

## I-002 · P2 · 真实模型创作回归

状态：待授权测试条件。使用 tests/real-model 和 Studio，分别验证云端与本地模型的金属、木头、水滴需求，记录首次成功率、路由耗时、修正成本、实际听评。只提交脱敏结果。模拟草稿通过不能证明真实模型效果。

## I-003 · P3 · 工程移动后的历史重绑

状态：待产品评估。移动文件或外部修改后，当前采用隔离策略。若增加手动重绑，须显示来源与目标、明确确认，验证错误匹配不覆盖历史。

## I-004 · P3 · 左右声道监测组合回归观察

状态：观察。上一轮曾波动，最近一次全量 audio.monitor-lr 通过。若再次复现，记录媒体时钟和通道读数，核实播放准备与断言时机。

## I-005 · P2 · 自动修复的额外模型调用成本与限流

状态：待真实模型评估。M3-03 默认允许一次额外模型调用（硬上限两次模型调用），用于参数越界/类型错误等可修复
错误。每次尝试的耗时、模型用量与停止原因已记录在草稿 `execution.attempts/repair`，但真实模型的 token 成本、
限流、超时与费用尚未实测；模拟 Provider 只验证了流程。验收条件：有授权模型下记录首次成功率、修复率、
每任务 token 与耗时，并确认预算耗尽时不再发起请求。

## I-006 · P3 · AppContainer profile 与运行时 ACL 的重启保留策略

状态：已实施（安全影响低），待产品确认。为避免对大型 Python 安装重复继承 ACL 传播（单次可达数十秒）并保证
秒级重启，服务默认跨重启保留稳定命名的 AppContainer profile 与 Python 运行时只读 ACL；staging 目录仍逐次
回收。异常终止后不会自动清理，可用 `ANAE_EXECUTION_CLEANUP_PROFILE=1` 强制清理。验收条件：确认保留范围仅
限只读运行时、不含用户工程/凭据；如需卸载清理，提供显式清理入口。

## I-007 · P3 · 草稿试听在宿主进程内渲染

状态：已实施（有明确信任边界）。草稿试听由宿主用原生引擎从“当前文档 + 已校验操作”重建候选图后渲染，不执行
模型源码、不写工程；未放入隔离进程。若未来草稿包含宿主不可安全渲染的能力或需要跨进程二进制传输，再迁移到
隔离渲染。验收条件：确认预览不改变修订/历史、失败不影响工程。

## I-008 · P2 · 真实模型 Script Execution 回归

状态：待授权测试条件。使用 `tests/real-model` 与 Studio，分别用云端与本地模型验证金属、木头、水滴、电子
提示音的首次成功率、自动修复率、诊断准确性、耗时与听评。只提交脱敏结果。模拟 Provider 通过不代表真实模型
创作质量。

## I-009 · P3 · 任务事件并入统一运行/用量统计

状态：待 M3-11。M3-03 的草稿任务事件仍为任务级事件流（含真实阶段、耗时、模型用量），未注册为统一 `Run`
对象，因此不进入 `/agent/stats` 的运行/用量统计，也尚未提供完整历史版本浏览与回滚。验收条件：M3-11 统一
事件与统计后，任务事件带 runId 并可在历史中回看版本。

## I-010 · M3-02f · P0 · 旧窗口保存会覆盖同一对话的新消息或恢复已清空历史

状态：**2026-12-14 已修复，Tech Leader 独立复验通过。**

根因：`mergeServerHistory` 只按会话 ID 去重；`handleProjectSaved` 在检测到服务器版本变化后，
重新读取服务器最新版本并作为 CAS 令牌，再用过时本地内容整包覆盖；历史清空时版本为 `null`，
也被当作“首次写入”放行，从而复活已删除内容。

修复：普通保存只使用本地加载/上次成功写入的基础版本；目标版本与本地基础版本不一致（服务器
已修改/清空/同 ID 内容变化/读取不一致）时拒绝写入并保留本地内容与明确冲突诊断；重试读取当前
版本，仍不一致则继续拒绝，只有服务器回到本地基础版本（如临时写错误）才写入；首次保存与另存为
使用目标工程版本，另存为不改源历史；历史失败不影响工程、修订与撤销。

反例前后：
- 追加消息：修复前 `sync true, server 2→1`；修复后 `sync false, server 2→2`，磁盘最终 2 条。
- 清空历史：修复前 `sync true, server 0→1`；修复后 `sync false, server 0→0`。
- 同 ID 草稿状态变化、冲突后重试、临时失败重试、普通保存、另存为均有自动化覆盖。

证据：`tests/anae-editor/agent-save-history.test.ts` 9 项、`tests/project-history/test_history_conflict_api.py`
5 项（真实 HTTP + TS Client + useAgentChat + 磁盘内容）；`work/tl-03/history-review.log` 复跑结果。

## I-011 · M3-03a · P1 · 默认配置在 AppContainer 不可用时继续构建

状态：**2026-12-14 已修复，Tech Leader 独立复验通过。**

根因：`ExecutionSandbox` 默认从环境变量读取“是否强制隔离”，未设置时 AppContainer 探测失败会
静默降级为 `job_limited` 并继续执行；`ExecutionService.run_build` 只在 `mode=unavailable` 时
拒绝，`job_limited` 仍能返回成功并生成可应用草稿。

修复：产品入口默认且不可关闭地要求已验证 AppContainer；探测失败/未验证/弱模式一律拒绝执行，
返回明确诊断与恢复建议；同步草稿接口与异步草稿任务共用同一 `run_build` 拒绝路径；隔离失败
不自动修复、不重复调用模型、不产生草稿、不改工程、不启动执行进程（`execution.started` 不会
在没有隔离时点亮）且无 staging 残留；`job_limited` 只能由测试显式构造，且 `run_build` 也拒绝
用它生成可应用草稿（`EXECUTION_ISOLATION_UNVERIFIED`）。

反例前后（`work/tl-03/isolation-review.log`）：
- 修复前默认：`ok job_limited False completed`；修复后：`failed unavailable False isolation_unavailable`。
- 修复前强制标记：`failed unavailable ...`；修复后保持拒绝。
- AppContainer 正常时仍生成、试听、修正并应用声音程序（浏览器 agent-draft 12/12）。

证据：`tests/script-execution/test_isolation_required.py` 6 项、`tests/project-history/test_isolation_refusal_api.py`
2 项（真实 HTTP 异步/同步接口、单次模型调用、无草稿、无工程修改、无 staging 残留）、
`tests/script-execution` 其余隔离/限额/宿主复核 13 项回归通过。

## I-012 · P2 · 组合场景的 Agent 状态等待与取消响应

agent.stream-reply 等待光效失败，后续增量回复和光效生命周期通过。检查 I-001 与下一用例间的状态隔离，另核对草稿任务取消 404 是否来自已结束任务。保留失败证据，不阻塞主线。

## I-013 · M3-02g · P1 · 修改声音工程后保存原文件，历史被误判为外部修改

状态：**2026-12-14 已通过 Tech Leader 定向复验。**2026-12-14，基线 04b95d2 加本轮工作区。真实 HTTP + TypeScript Client + useAgentChat 组合测试，脚本和日志见 work/tl-03r/edit-save-review.py 和同名 .log。运行时 PYTHONPATH 包含 .migration-local/python、packages/anae-core/python、services/anae-api、tests/project-history。

工程已保存且含一条对话，追加 anae.sine 并切换输出，保存原路径。保存响应 history.state=ok，随后 GET 为 mismatch。handleProjectSaved 和 retryProjectHistory 均返回 false，关闭重开 HTTP 200，历史 mismatch 且对话为 0。未证明历史文件物理删除。

工程写入后文件 SHA 变化，历史仍绑定原 SHA，useAgentChat.ts 在 PUT 前重新 GET，history.py 将其视作外部替换。请在可信保存流程内校验旧绑定和本地基础版本，安全衔接新文件指纹及历史版本。防止并发覆盖和已清空历史恢复，不得移除指纹校验。补同路径实际编辑、重试、重开、外部替换、冲突及另存为测试。


修复：服务端保存响应新增可信判定与指纹衔接字段（`previousFileShaMatched`/`needsRelink`/
`fileSha256`），可信保存时历史版本保持不变、由前端用本地基础版本写回并重新绑定新 SHA；外部替换
不被采纳并在显式清空前拒绝历史写入；前端普通保存不再把自身保存造成的 GET mismatch 当冲突，
写失败可用同一版本重试。证据：`tests/project-history/test_history_resave_api.py`（6 项）、
`tests/project-history/test_history_conflict_api.py`（+2 项）、
`tests/anae-editor/agent-save-history.test.ts`（13 项）、浏览器 `m3-02g.edit-save-relink`
（agent-draft 13/13）、`work/tl-02g/edit-save-review-recheck.log`。

## I-014 · M3-04 · P2 · Agent 节点缺省参数会生成“能构建但不能渲染”的草稿

状态：**2026-12-14 已修复（M3-04 自查）。**

现象：浏览器专项里 `preview` 返回 422 `INVALID_GRAPH: node mock-body is missing parameter 'gain'`，
但同一草稿的隔离构建与宿主复核却通过。根因：原生引擎（`packages/native-engine/src/engine.cpp`）
要求节点显式给出模块声明的每一个参数，而 Core 的 `validate_node` 只校验**已给出**的参数，所以
缺参节点能通过 `graph.apply`、能落盘、能通过宿主操作校验，却在渲染时才失败。
受影响的只是「草稿看着成功、试听却失败」这条路径，工程权威数据没有损坏。

修复：宿主在操作校验前用真实目录为每个 `node.add` 补齐模块声明的缺省参数
（`programming.fill_module_defaults`），把补齐内容写进 `execution.defaultsApplied` 如实上报，
不静默改值；`soundplan.plan_operations(plan, catalog)` 做同样补齐，使「计划推导出的必备操作」
与最终渲染一致。证据：`tests/sound-plan` 89 项、浏览器 `m3-04.preview-apply`（WAV 96044 字节，
修订 1→2）。后续若希望改为严格拒绝而不是补默认值，需要同时修改 `validate_node` 与计划校验。（M3-05 另发现「参数齐全但缺音频输入源」的同类问题，见 I-023。）

## I-015 · P2 · 模拟 Provider 的结构化回答只证明流程，不证明模型设计能力

状态：已知限制，写入验收口径。`services/anae-api/anae_agent/mock_tasks.py` 与
`scripts/browser-verify.mjs` 里的确定性回答从**提示词里的真实模块目录**推导计划（模块选择取请求
文本的哈希），再从**已校验计划**推导图操作。它让浏览器与 HTTP 套件能跑完整条链路，也顺带证明
「不同请求得到不同结构」，但它不是模型设计质量的证据。M3-05 起同一确定性回复也覆盖编辑计划/局部操作（`mock_tasks`），只用于证明局部编辑管线与宿主核对，不代表模型理解多轮意图。样例只能是 `Support: unsupported` 规划
能力的反例；真实模型评测仍按 I-002 的授权条件执行。

## I-016 · P3 · 动态控制能力仍为 unsupported（留给 M3-10 / M6）

状态：按设计保留，UI 已如实显示「待实现」。SoundPlan 可以表达 RPM / Throttle / Load /
Material / Speed / Weight / WindSpeed / RainIntensity 等外部控制量、事件和状态转换，但受限操作集
没有公开参数绑定或外部事件入口，宿主因此把它们标成 `support: "unsupported"` 并在计划与计划卡里
写明原因。当前能真落图的是：静态参数、参数包络（`envelope.set`）、工程内 LFO 调制、工程内定时
触发（`event-source` + `timeline.add`）。M3-10 的 Runtime Authoring 与 M6 的运行时接入才提供
真正的外部控制。

## I-017 · P3 · 计划历史的配额与体积上限

状态：待 M3-11 评估。历史 `plans` 每工程最多 24 条、单条记录 ≤ 64 KiB，整包仍受
`MAX_FILE_BYTES` 2 MiB 限制。连续创作次数多、计划较大的工程可能先撞上整体上限（保存返回
413 并保留旧历史，不破坏工程）。可选做法：把 `plans` 拆到独立文件、压缩历史、或按运行只保留
最近 N 条并保留引用。

## I-018 · P3 · 计划卡不做画布定位

状态：按设计推迟到 M3-11。计划卡只以文本显示候选节点 id 与映射结果，不提供「在画布中定位」，
因为未应用的候选节点不属于当前权威工程；逐个节点画布动画与版本比较属 M3-11。

## I-019 · P1 · SoundPlan 错报

状态：**2026-12-14 已由 M3-04a 修复，Tech Leader 复验通过。**

根因：`map_plan_to_graph` 只看 id 是否存在。共享节点只核对了节点列表，参数与包络从未比较；连线只
判断 id 在候选图里存在，没有比对 `from`/`to` 的节点与端口；也没有核对输出端点与「声层到输出」的
音频通路。于是保留 id 把 `metal-out` 增益与包络归零（渲染 peak 0）、或交换混音器目标端口，都仍
报 3/3 implemented。

修复：映射改为逐项核对真实候选图——模块 id 与版本、计划声明的每个参数值、每条包络的点数/时间点/
数值（容差 1e-6）、每条连线的两端节点与端口、工程输出端点，以及每个声层到输出之间是否存在一条只
经过健康节点的通路。共享输出被破坏时共享段标 `partial` 并写明原因，所有经由它的声层同步降级。
构建后核对出的差异进入既有的同一次修复预算并重检；预算耗尽仍存在差异时草稿照常生成，但映射、
`plan.partial` 与 `repair.stopReason=mapping_incomplete` 如实标注，不再出现「静音却完整成功」。
等价实现（额外辅助节点、浮点尾差、计划未声明的参数、顺序不同）仍判实现。

证据：`work/m3-04a/review.py`（同一份 Tech Leader 复现形状）修复后 control 3/3、peak 6025；
silence 0 implemented / 3 partial、peak 0、`repair.used=1`、`plan.partial` 已发；routing 1 implemented /
2 partial 并写明 `metal-mix.in1 → in2`。`tests/sound-plan/test_mapping_verification.py` 26 项、
`test_planning_pipeline.py` 新增 5 项真实 HTTP/隔离构建/原生渲染回归、浏览器
`m3-04.partial-mapping-shown` 在真实 Studio 里验证计划卡标「部分实现」并写出共用输出路径原因。

## I-020 · P2 · Schema 偏差

状态：**2026-12-14 已由 M3-04a 修复，Tech Leader 复验通过。**

根因：公开的历史 Schema 停在 M3-02b 形状——根缺 `plans`，`project` 缺 `fileSha256`，`message` 缺
`draft` 且状态词只允许三个终态词，`draft` 缺 M3-02c/M3-03 的字段；计划里的 `model.usage` 保存的是
Provider 适配器的原始计数（`input_tokens`/`output_tokens`/`reported`/`synthetic`），与 SoundPlan 契约的
camelCase 四键不一致。

修复：Schema 与真实序列化对齐（`plans[]`、`planRecord`、`fileSha256`、`message.draft` 与草稿状态词、
完整 `draft`、`graphOperation`）。计划正文与映射改为 `$ref` 到版本化 SoundPlan 契约
（`urn:anae:contract:sound-plan:v1`），校验用 JSON Schema 注册表装配，不复制第二份计划 Schema。
宿主在写入计划前把 `model.usage` 规范为 camelCase，新增 `model.synthetic` 标明 Mock 计数；旧计划
保留下划线形状，Schema 提供 legacy 分支、TS 读取端同时接受两种形状。新增成员全部可选，旧文件仍合法。

证据：`work/tl-04/sessions` 两份实存历史由各 14 条 Schema 错误降为 **0**，4 条嵌入计划与映射同时
通过 SoundPlan 契约；`tests/sound-plan/test_history_schema.py` 11 项（真实 `write_history` 写盘后校验、
首次保存/重开再保存/另存为、嵌入计划单独校验、隐私与未知操作反例、未知计划版本只读保留）；
`tests/agent-history` 86 项保持通过。

## I-021 · 自动化缺陷 · 试听后应用超时

状态：**2026-12-14 判定并修复（自动化脚本，非产品缺陷），Tech Leader 复验通过。**

根因：`sound-planning` 场景先在计划卡里展开/折叠，把思考面板滚离底部（`scrollTop=28`，最大 101）；
面板按设计不再强制回到底部，于是草稿卡的「应用到工程」按钮位于面板可视区之下（y∈[873,898]，
面板可视区 y∈[111,850]），点击坐标落点是被输入条 `DIV.bottom-dock-bar` 覆盖的位置，
所以预览 200 之后没有 apply 请求、修订停在 1。同一场景里撤销/重做一项则是点击早于玻璃菜单的
展开动画结束。

修复：脚本新增 `revealPanelBottom`（优先点应用自己的 `.scroll-bottom-btn`，否则滚到底并轮询确认）
与 `clickWhenHittable`（滚动后重新测量、用 `document.elementFromPoint` 命中测试，被遮挡就明确报错
而不是伪造点击）；菜单项等待 `.lg-morph-shell:not(.closing)` 结束并做命中测试。产品代码未因此改动。

证据：1920×1080 与 1600×900 各跑一次 `sound-planning`，均为 10/10；`m3-04.preview-apply` 记录命中
位置（1669,819 / 1349,639）与「修订 1→2、计划已应用」；新增 `m3-04.apply-undo-redo`（2→3→4，撤销
移除草稿节点、重做恢复）与 `m3-04.save-reopen-plan`（保存后重开，计划只读恢复且不调用模型）。

## I-022 · P3 · 映射容差是固定常量

状态：待产品评估。M3-04a 的参数与包络比较使用固定容差（绝对/相对 1e-6）。目前所有模块参数都是
线性标量，这个量级足够；若将来出现需要按参数类型或单位放宽的场景（例如以 dB 表示、或由引擎内部
量化到 16 bit 的参数），应改为按参数定义携带容差，而不是全局调大。

## I-023 · P2 · 创建模式仍可能产出“能构建但不能试听”的草稿（缺音频输入源）

状态：M3-05 已为**编辑模式**加宿主可试听探测（`EDIT_CANDIDATE_UNRENDERABLE`，修复预算内可修，
耗尽不生成草稿），创建模式未改。现象：带全部参数的 `anae.modal-resonator` 节点若没有音频输入，
隔离构建与宿主复核通过、草稿可生成甚至可应用，但 `preview` 才以 `UNSUPPORTED_CAPABILITY:
Connect exactly one audio source to …audioIn` 失败（M3-05 第四轮设计自查发现）。I-014 只覆盖了
缺参数，未覆盖缺输入源。建议：把同一渲染探测用于创建模式（或让 Core/SDK 的图校验在草稿构建前
拒绝无输入源的音频节点）；需评估对既有创建用例的影响。证据：M3-05 报告 §14、
`test_unrenderable_structure_is_repaired_by_adding_its_excitation`。

## I-024 · P3 · 旧 M3-04 Studio 计划卡把编辑生命周期写回原计划

状态：**2026-12-14 已修复（M3-05a），12 月 15 日独立复验通过。**

根因与修复：
- 服务端：`merge_history_edits` 在保存时还原原计划生命周期字段；编辑草稿的 `apply`/`preview`/
  `discard` 不再对原计划调用 `update_plan_status`；编辑记录自身携带 `appliedRevision`/
  `appliedAt`/`editPlan.status/planMapping`，原计划正文不变、映射按当前图重算。
- 新前端：`useAgentChat` 用 `upsertHistoryEdit`/`editRecordFromDraft` 维护展示历史；编辑草稿的
  `draft.created`、应用、丢弃、409 过期分支都不再调用 `upsertHistoryPlan`；原计划卡只读展示。
- 旧前端已由新版 Studio 取代，不再修改；其历史问题随旧 UI 退出。

证据：`tests/iterative-edit/test_edit_pipeline.py` 原计划 `appliedRevision`/层参数不变断言；
`tests/iterative-edit/test_edit_isolation.py` 清空/重开/另存为；浏览器 `m3-05a.canvas-and-history-sync`、
`m3-05a.reopen-history-and-export`、`m3-05a.clear-history-ui`（清空后不复活计划）。

## I-025 · P3 · 浏览器验证报告的截图清单指向旧证据目录

状态：**2026-12-14 已修复（M3-05 顺带）**。`scripts/browser-verify.mjs` 汇总报告时只读取默认
`work/m2-5-integration-repair/screenshots`，场景自己写到 `<out>/fixtures/shots` 的截图不在清单里
（旧场景一直如此）。现在同时包含 `<out>/fixtures/shots` 下的截图；`iterative-editing` 报告列出
6 张场景截图。仅影响证据索引，不影响检查结果。

## I-026 · P3 · `validate_operations` 六处诊断缺 `code` 字段（已修复）

状态：**2026-12-14 已修复（M3-05 自查）**。`programming.py` 的 `parameter.set`（未知参数、非数字、
越界）与 `envelope.set`（未知参数、不可自动化、包络值越界）调用 `_diagnostic` 时缺省了必填
`code`，命中这些分支会抛 `TypeError`（之前用例只覆盖了 `node.add` 的同类错误，因此未暴露）。
已补齐 `UNKNOWN_PARAMETER`/`INVALID_VALUE`/`OUT_OF_RANGE`/`NOT_AUTOMATABLE`；新增
`test_unknown_parameter_in_generated_ops_is_repaired_or_reported` 覆盖修复路径。

## I-027 · P1 · 清空后编辑历史回写并进入模型请求

状态：**2026-12-14 已修复（M3-05a），12 月 15 日独立复验通过。**

根因：清空只删历史文件；`project_edits`/`project_plans` 内存记录与 `merge_history_edits` 的客户端
bundle 并集在清空后仍可回写；`GET /agent/edits` 与 `_edit_stage` 直接读取未过滤记录；清空前启动的
任务完成时仍会登记记录。

修复（`services/anae-api/app.py`）：
- 每个工程身份维护 `history_generations`；内存计划/编辑/草稿带 `historyKey/historyGeneration`，所有
  读取按当前代际过滤；`DELETE project-history` 采集磁盘 + 全窗口内存 id、删除文件、递增代际、丢弃
  全窗口内存记录、标记待处理草稿，并返回 `historyGeneration`/`clearedEditIds`；未保存工程清空同样
  失效内存；`save`/另存为重键记录；
- `cleared_record_ids` 墓碑过滤客户端旧 bundle 的 edits/plans/drafts/conversations/runs，旧窗口
  `PUT` 不能复活；任务开始时捕获代际，`remember_edit`/`remember_plan` 拒绝跨代记录；
- 展示历史仍完整，但模型上下文只来自当前代际与 `select_reference_edit`（见 I-028）。

验证（`tests/iterative-edit/test_edit_isolation.py`，真实 HTTP + 磁盘 + 模拟 Provider 实际请求 +
同 sessions 目录新进程重启）：清空后 `GET agent/edits` 空、历史文件 missing、`/agent/edits/{id}` 404；
旧 bundle `PUT` 后 edits/plans/旧草稿不复活；清空后编辑的提示不含任何已清除 id 且
`referenceEdit=null`；清空期间运行中的任务不写记录；清空后新编辑可应用/保存/重开；另存为保留
实时记录；另一工程不受影响。浏览器 `m3-05a.clear-history-ui`、`m3-05a.save-after-clear-no-resurrect`、
`m3-05a.reopen-history-and-export`。

## I-028 · P1 · 新对话沿用已丢弃编辑

状态：**2026-12-14 已修复（M3-05a），12 月 15 日独立复验通过。**

根因：`_edit_stage` 把 `saved_edits + edit_history_records` 按 `createdAt` 排序取末项，从不检查
`status`、`conversationId`、`appliedRevision` 或目标是否仍在图中。

修复：新增 `editplan.select_reference_edit`：仅接受同一工程、同一 `conversationId`、`status=applied`、
`appliedRevision ≤ 当前 graphRevision`、目标节点仍存在（有缺失或零现存目标即排除）的记录；记录后的
after 值与实时图一致为 `state=applied`，被撤销/手改为 `state=modified`；按 `stillApplied`、
`appliedRevision`、`createdAt` 排序取一条；提示词只收到这一条参考与实时图（已应用计划仅作 stale
hint），`edit.started` 暴露 `referenceEdit`/`editHistoryCount`。展示历史不受影响。

验证（`ReferenceEditIsolationTest` 10 项，断言模拟 Provider 实际提示）：同对话已应用正例；丢弃候选
不作指代；已应用记录后丢弃新候选仍指向已应用；新对话/无会话/他工程（同节点 id）无指代；撤销 →
`modified`、重做 → `applied`；手改目标 → `modified`；删目标 → 无指代；保存重开仍解析；另存为保留。
浏览器 `m3-05a.new-conversation-isolated`、`m3-05a.manual-edit-continue-ref`、`m3-05a.clarification-ui`。

## I-029 · P2 · 推理型真实模型的结构化任务 token 预算未实测

状态：待授权测试条件。M3-05a 将路由/计划/编辑计划/生成的默认值与安全上限集中到
`anae_agent/model_params.py`（router 600/0.0、plan 4096/0.2、edit-plan 2400/0.1、generate 6000/0.2；
上限 2048/16384/16384/16384），并按「服务端上限 > 用户 profile 设置（钳制并上报）> 默认」解析。
推理型模型（DeepSeek thinking、Qwen enable_thinking 等）可能把思维链计入输出 token，真实场景下
计划/编辑计划的 2400–4096 是否足够、钳制到 16384 是否符合服务商限制尚未验证。验收条件：有授权模型
下记录各阶段 finish_reason、usage、截断率与 `params.clamped` 分布，按实测调整阶段默认/上限；不得
静默覆盖用户设置。

## I-030 · P3 · 统一入口 provider 故障映射为 422 默认状态

状态：观察（既有行为，M3-05a 未改）。`POST /agent/route` 在 Provider 故障时返回
`PROVIDER_ERROR`，但 `STATUS` 未列出该码，`_failure_status` 落到默认 422，日志/监控会显示为
"Unprocessable Entity" 而非上游不可用。前端会回退到聊天流式路径并正确展示模型错误，用户可见行为
无碍；建议把 `PROVIDER_ERROR`/超时映射到 502/504，并同步 HTTP 契约错误表。浏览器场景已把该 422 与
完成后清理草稿的 404 记为 expected，不算作非预期错误。

## I-031 · P3 · 清空创作历史后的待处理草稿与节点定位语义

状态：待产品确认。M3-05a 的清空会丢弃内存编辑/计划记录（保证不复活），但用户清空前已生成的待处理
草稿仍可应用/丢弃，只是不再写历史记录（`historyCleared`）。同时已应用 SoundPlan 记录被清除，之后
的编辑计划不再获得逻辑声层/参数提示，需按当前图节点 id 定位与保留（提示词、测试与报告均按此设计）。
若产品希望清空时同时让待处理草稿失效（或保留 SoundPlan 作为只读设计记录但不计入历史），需明确
交互与 API 语义。

## I-032 · P3 · `editDisplay` 与 `model.params` 增大草稿/计划/历史记录体积

状态：观察（加性字段，旧记录兼容）。`editDisplay` 重复了编辑计划目标与 diff 中的部分信息（为让
UI 拿到真实单位与当前值），`model.params` 写入计划/编辑计划/执行摘要；历史 50 条上限与 64 KiB 单条
上限下当前样本远低于上限（金属样例约 4–8 KiB）。若目标数量接近预算上限（12 参数/层、8 层），需
复核记录体积与带宽；必要时让 `editDisplay` 只出现在未应用草稿的响应中而不落盘，或改为精简键。

## I-033 · P3 · A/B 试听响度仅按同条件渲染，无用户可调增益

状态：待产品评估。A/B 试听对 base 与 candidate 使用相同 duration/sampleRate/channels 渲染（本轮
1.0 s/48 kHz/mono），响度差异来自真实参数变化（decay 0.18→0.6 时尾段 RMS 1.34×），不做响度归一化，
也没有用户可调监听增益。若后续需要「响度匹配」对比，应在同条件渲染之后再做感知响度估计（属 M3-06
分析能力），当前不引入。

## I-034 · P3 · 浏览器报告对有意触发错误的记录约定

状态：已实施。`browser-verify.mjs` 新增 `expectedErrors` 机制：场景可登记预期状态码/URL/控制台文本，
命中的错误单列在 `expectedNetworkErrors`/`expectedConsoleErrors`，仍写入报告，但不计为
`networkErrors`/`consoleErrors`。本轮登记 3 类：编辑过期应用的 409（有意验证）、统一入口 provider
故障的 422（错误恢复路径）、已完成草稿任务清理的 404。矩阵新增 `requestBody` 摘要便于定位失败请求。
约束：只有确实由断言主动触发的拒绝才可登记 expected；不得用它掩盖意外错误。

## I-035 · P2 · 取消按钮在历史栏下被遮挡

状态：**已修复（M3-05b，待 Tech Leader 复验）**。

原复现：2026-12-15 独立复验，1600×900 连续编辑后 m3-05a.cancel-edit-task 点击中心命中 BUTTON.history-toggle，取消按钮纵向范围 127–158，面板从 139 开始；1920×1080 复跑成功。证据 work/tl-05a-review/。

根因（M3-05b 实测）：`.thinking-stream` 是纵向 flex 容器，进度卡加 `overflow:hidden` 后自动最小高度为 0，卡片被测得仅 **25 px**，阶段列表被裁剪到卡外；取消按钮随卡片位于滚动视口之外（实测中心命中 `DIV.thinking-stream` / `BUTTON.btn-collapse`）。M3-05b 初版自动滚动修复又在阶段变化时重复滚动，在命中测试与真实 mousedown 之间移动按钮，使取消点击落空、任务跑完并写入记录；最终改为仅在任务开始时（flush post）滚动一次并在窗口缩放时重新定位。

修复：进度卡 `flex: 0 0 auto`、网格行布局（标记/标签/耗时 + 第二行统计）、`overflow-wrap:anywhere`；仅在任务开始时（`flush: "post"`）滚动一次并在窗口缩放时重新定位，阶段变化不再移动按钮；取消按钮保留 `data-action="cancel-draft"` 与真实点击路径。回归：浏览器 `sound-planning` 在 1920×1080、1600×900、1366×768 检查卡片位于视口内、标签不竖排、无横向溢出、取消中心 `elementFromPoint` 命中按钮本身，并真实取消成功；`iterative-editing` 的 `m3-05a.cancel-edit-task` 在 1600×900 通过（真实任务取消，未写记录/未改图）。截图见 `work/m3-05b/final-sound-planning/fixtures/shots/m3-05b-01-progress-layout.png`；报告见 `docs/development/m3-05b-real-model.md` §11–§12。

## I-036 · P1 · 真实模型结构化输出失败、进度面板挤压与重复报错

状态：**已修复并在 DeepSeek 上真实复验（Qwen 因额度耗尽未复测；保留复现证据）**。

现象与根因：用户真实配置（OMNI / qwen-beijing / qwen3.8-omni-flash，`options` 全空）下，模型默认思考开启且 `max_tokens` 不限制思考链，计划调用 194,483 ms 后 `finish_reason=length`、正文截断；修复前 Studio 计划 90,109 ms 报 `CONNECT_TIMEOUT`（等待响应超时被误标）；计划/生成提示词缺少精确字段表、参数范围与工程 layer 规则，模型自造字段/越界参数/把逻辑声层当工程 layer；前端进度卡被 flex 压缩为 25 px、取消按钮被滚动/吸顶栏遮挡、`draft.failed` 同时写入 `draftError` 与 `agentError` 造成重复错误。

修复：结构化阶段默认关思考 + JSON 模式（仅文档 preset）+ 阶段预算/超时；`READ_TIMEOUT`/`EMPTY_CONTENT` 独立语义；计划字段表/合法示例/目录范围摘要/工程 layer 规则；计划阶段最多一次自动修复（`plan.repair.*`）与 `plan.failed`；进度卡布局/取消命中/单一错误入口/按原因操作/四语；详见 `docs/development/m3-05b-real-model.md` 与 `docs/contracts/agent-model-provider.md` §2.1、`agent-execution-events.md` §5.3.1。

验证与边界：Qwen 修复后真实创建到应用/渲染通过（计划一次修复、生成首轮通过，9 节点/11 连线）；用户随后告知 Qwen 额度耗尽并停止调用。用户新增 DeepSeek profile（`deepseek-flash`）后完成完整真实验收：HTTP 9 次请求 42,817 tokens（计划 3/3、编辑计划 1/1 首轮通过；6 次模型调用全部 `finish_reason=stop`、`reasoningChars=0`），真实浏览器 4/4（创建、局部编辑、保存重开、非预设），opt-in 真实测试 1/1；证据 `work/m3-05b/real/20261215-164827/`、`real-browser5/`、`real-model-test/20261215-164936/`。确定性回归全绿。Qwen 最终提示词/修复后版本的完整复测因额度未做。

## I-037 · P2 · 真实模型首次计划通过率与延迟（自动修复掩盖）

状态：**已缓解（真实复测通过），观察项**。

M3-05b 真实运行中，Qwen 首轮计划在保留事件证据的 3/3 次出现自造字段/越界参数而触发自动修复（如 `decay=1.6 > 1.2`、`frequency=4800 > 2000`）；自动修复均成功但增加约 18–19 s 延迟。DeepSeek 早期运行也出现过首轮计划问题（`assumptionsNote`、relations 自引用/未知层、编辑计划 schema/共享影响/节点冲突）并暴露了提示词缺口；补全字段表、relations/既有节点 id 规则、目录范围摘要与共享影响提示后，最终 HTTP 运行计划 3/3、编辑计划 1/1 首轮通过（模型调用合计 21.4 s，6 次全部 `stop`）。仍不能保证 100% 一次通过；保留有限 1 次修复与真实错误反馈。证据 `work/m3-05b/real/20261215-164827/` 与报告 §5.2、§14。

## I-038 · P2 · 真实编辑计划的 preserve/sharedImpact/节点 id 冲突

状态：**已修复并在 DeepSeek 上真实复验**。

真实模型在编辑/创建计划中暴露：`expectedChanges` 写成字符串数组、`assumptions[].value` 写成数字、`preserve.layers` 写工程层 `main` 或与修改目标重叠、修改位于其他声层输出路径上的共鸣器却未声明 `sharedImpact`；创建计划复用工程已有节点 id（`sine-1`）导致生成阶段 `node.add` 冲突耗尽修复预算。

修复：编辑字段表/示例补充 `expectedChanges` 对象数组、`assumptions[].value` 字符串、preserve 只用逻辑声层且不与 targets 重叠；计划字段表补充 relations 只能引用其他逻辑声层；`validate_plan` 新增可修复 `PLAN_NODE_ID_CONFLICT`，生成提示词列出既有节点 id；宿主按真实连线 + 已应用计划映射计算「共享影响提示」（`shared_impact_requirements`），编辑计划最多 1 次修复并针对 `EDIT_SHARED_IMPACT_UNDECLARED` 给出必须补的 `sharedImpact` 对象；锁定/保留等非修复项不重试。确定性测试覆盖：节点冲突、共享提示、编辑计划 schema 修复、共享影响精确修复（`tests/iterative-edit` 108、`tests/sound-plan` 135）。真实复验：HTTP 编辑计划声明两个共鸣器的 `sharedImpact` 并首轮通过（范围核对 `passed`，preserve 20 项通过）；非预设计划首轮通过；真实浏览器编辑/保存重开/非预设 4/4；第二次连续编辑（gain 0.45→0.4）累计 2 条 applied 编辑记录。证据 `work/m3-05b/real/20261215-164827/`、`real/20261215-165100-edit/`、`real-browser5/`。

## I-039 · P1 · 多声层运行声规划失败且错误分类不准

洗衣机需求返回 previewConditions 的 conditionId/description/label，缺 controlId/value，transitions 用 fromStateId/toStateId/transitionId/label。模拟响应经真实 HTTP 复现 plan.repair.started 后 PLAN_INVALID。UI 将宿主校验误归为不完整正文。见 work/tl-05b/probe.log。

## I-040 · P1 · 草稿工作中显示准备就绪，光环和阶段反馈缺失

AgentRightPanel 空态仅看 working 与 turns，useAgentChat 的 working 依赖聊天阶段。路由、草稿未完整驱动 working 光效。用户已报告，待 M3-05c 浏览器验证。
2026-12-15 I-039、I-040 已由 M3-05c 修复，详见 docs/development/m3-05c-layered-authoring.md。


## I-041 · P1 · 复杂质感的多支路局部修改不稳定

2026-12-18，Tech Leader 跟进。用户同时要求削弱铺底和增强短促细节时，模型可能只改细节、原样写回或超出包络预算。保留范围和点数校验。固定相同输入图复测，比较两路差分、活动窗反差与听评，加入持续背景反例。见[实验记录](docs/development/m3-05s-acoustic-review.md)。

2026-12-20 · M3-05S P2。采样草稿的 Python 展示和历史图操作不包含宿主冻结的 WAV。单独运行脚本无法还原录音。当前请确认应用后保存 SoundGraph。后续给脚本视图增加绑定说明，并验证历史草稿的安全重建。
