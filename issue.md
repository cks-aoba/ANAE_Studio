# ANAE Studio 待处理问题

2026-12-14 · 基线 5183111（第二轮返修与 M3-03 交付基于 04b95d2 工作区）· 以下条目尚未发布到 GitHub Issues，可按编号独立认领。认领时补负责人，关闭时附提交和复验结果。若影响工程安全或主流程，升级到当前任务卡。

## I-001 · P2 · 深度思考开关测试读到上一轮请求

状态：待认领。2026-12-14 复跑仍可见：agent 场景 26/27，`agent.thinking-toggle` 读到上一条消息的请求（`enable_thinking:false`、`lastInput:null`），单独复跑时 `agent.stream-reply` 曾时序失败一次、复跑通过。运行 scripts/browser-verify.mjs 的 agent 场景，发送第二条消息时已有聊天气泡，按总数至少一条等待会提前结束。按本轮文本和流式请求匹配，分别验证开启和关闭。错误注入阶段的 422 单独核对。若真实开关失效，按用户影响升级。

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

状态：服务端已保护（`merge_history_edits` 在保存时还原原计划的 `status`/`draftId`/
`appliedRevision`，只保留当前映射），旧 UI 未改。旧前端在应用/丢弃/过期编辑草稿时按 `livePlan`
更新 `historyPlans`，会把原计划的 `appliedRevision`/状态/`draftId` 改成该轮编辑的值。新前端应
直接使用 `edits[]` 与响应 `edit` 字段，不再让计划卡承担编辑生命周期（见交接材料 §5.9）。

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

2026-12-14 待 M3-05a。创建并应用编辑，保存，PUT 不带 edits，DELETE project-history 成功。GET 历史为零，但 GET agent/edits 仍有旧 ID。再 PUT 不带 edits，旧 ID 回写。另一组在清空后发起编辑，模拟 Provider 收到已清除 ID。检查 app.py clear_project_history、project_edits、merge_history_edits 和编辑上下文。覆盖同文件多会话和迟到任务，保留其他工程及清空后新记录。证据 work/tl-05/clear.log、model.log。

## I-028 · P1 · 新对话沿用已丢弃编辑

2026-12-14 待 M3-05a。丢弃候选后另起不带 conversationId 的编辑请求，模拟 Provider 的上一次编辑记录仍含该 ID 和 discarded。app.py 直接按 createdAt 取末项。分离历史展示与指代解析，仅用当前工程、同一对话、已应用且与当前图一致的记录。补同对话正例、新对话、撤销、过期和重开反例。证据 work/tl-05/discard.log。
