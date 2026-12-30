# 2026-12-30 · M3-05S 开放采样包与混合设计

基线 d89706d，分支 feat/m3-05s-sample-library。见[工程审计与复验方法](development/hybrid-sound-sources.md)。本地 ANAE-Samples 的 local-demo 1.0.0 包含两段各 3 秒的公共领域 FLAC。生成 96 个可检索窗口，宿主成功解析两个声层，SDK 采样与正弦混合工程经原生引擎渲染，重开后 WAV 字节一致。未向主仓库添加音频、调用付费模型或发布。

Python 3.14 自测 Core 357、SDK 167、SoundPlan 197 项通过。系统 Python 的 AppContainer 启动失败，改用工作区独立运行时副本，未降低隔离。基线同样复现 Core 并发测试错误假设线程顺序，测试改为冲突后按当前修订重试并验证全部成功修订号，未改 Core 实现。尚未完成主观听评、真实 CLAP 推理与跨平台复验。

# 2026-12-15 · M3-05b 真实模型生成与错误反馈（Programmer 自测；DeepSeek 真实验收通过，Qwen 额度耗尽）

M3-05S 复用两份既有合成计划，Qwen 共请求 6 次。前两次无有效结果，随后各完成一次听评和一次比较。A 保留初稿，B 采用修订，1–3 秒 RMS 从 −36.9 变为 −30.7 dBFS。整段 RMS 匹配在这次实验后加入，仅离线验证。证据在本地 work/m3-05s/phase-fast。

2026-12-18 · M3-05S 已移除独立听音按钮。模拟模型配合原生渲染验证了普通创作、受限修订、A/B 复听和候选选择。新版自动流程未做真实云端全链路验收。

2026-12-18 · M3-05S Qwen 音频输入实测 3 次。纯音频盲测正确识别数量、强弱与音高顺序。两次规划通过校验，隔离测试图的第二声分别变化 −6.004 和 −2.996 dB，第一秒 PCM 保持一致。见[复测记录](development/m3-05s-acoustic-review.md)。

2026-12-18 · M3-05S 双声修改保留第一秒 PCM，第二秒 RMS 降低 7.90 dB。五次揉纸修改仅两次生成可应用草稿，详见[实验记录](development/m3-05s-acoustic-review.md)。

2026-12-18 · M3-05S 按规划、编辑、建图与修复阶段加载指导。142 项规划、109 项编辑、25 项编程和 4 项离线分析测试通过。新一轮 DeepSeek 双提示音测得两个活动区间。详见[复验记录](development/m3-05s-sound-quality.md)。

2026-12-17 · M3-05S [第三版设计指南](development/sound-design-guide.md) 已接入，三题回归已渲染，双声间隔恢复，听评待做。[混合声源](development/hybrid-sound-sources.md) 仍为提案。

2026-12-17 · M3-05S 已移除按物体选配方的逻辑。三题首轮人评未通过。远处轰鸣偏好开启指导，纸声均未辨认，双声均未分开。[声音设计资料](development/sound-design-references.md)。详见 [实验记录](development/m3-05s-sound-quality.md)。

2026-12-15 · M3-05c 洗衣机真实生成与局部编辑通过，待用户听评。DeepSeek 通过独立加密配置副本运行，原 5199 保留。最终 8 秒、18 节点 16 连线，四声层，水声增益 0.16→0.14，保存重开一致。电机两路先混音后滤波，与计划直连有差异，保留 partial。

基线 9345945，沿用 `feat/m3-05-iterative-editing`，未提交、未推送、未切换分支、未占用 5199、未触碰 `work/tl-05*`，未进入 M3-06。报告：[m3-05b-real-model.md](development/m3-05b-real-model.md)。

- **真实根因**：当前配置 `options` 全空，混合推理模型默认思考开启；`max_tokens` 不限制思考链，单次计划 194,483 ms、`finish_reason=length`、content 截断（12,162 字符）/reasoning 22,372 字符；等待响应超时又被误标 `CONNECT_TIMEOUT`。计划提示词缺少精确字段表/范围摘要，模型自造字段或越界（`decay=1.6`、`frequency=4800`），生成还把逻辑声层当工程 layer。
- **修复**：`model_params`/`service`/provider 增加结构化阶段策略（思考默认关、JSON 模式仅文档 preset、阶段 maxTokens/超时、`READ_TIMEOUT`、`EMPTY_CONTENT`）；`planning` 增加字段表/示例/范围摘要/工程 layer 规则；计划阶段 Provider 错误 → `plan.failed`，解析/校验/空正文 → 最多 1 次自动修复（`plan.repair.*`）；生成保持独立有限修复。`model.completed` 增加 `finishReason`/`reasoningChars`。
- **UI**：进度卡 `flex:0 0 auto` + 网格行 + 第二行统计，修复 25 px 压缩与竖排；阶段变化不重复滚动、窗口缩放重新定位，取消按钮真实命中；草稿失败只写单一错误入口，按原因给重试/模型设置/详情；计划错误不显示「修正并重新生成」；四语资源补齐。
- **真实证据**（`work/m3-05b/real/20261215-105433/`）：创建任务 4 次请求（路由 1,454 ms；计划 24,140 ms 失败→修复 18,766 ms 通过；生成 11,125 ms 首轮通过），25,448 total tokens；计划 3 层/9 节点/11 连线；候选/渲染 48 kHz 单声道 1.2 s，峰值 10,015、RMS 999.1、前段 1,547.5、尾部 36.2，非静音/无削波/衰减；试听与渲染指标一致；应用图与代码（1,592 字符/21 操作）已落盘。
- **Qwen 边界**：额度耗尽后按用户要求停止全部 Qwen 调用；Qwen 未做最终提示词/修复后版本的完整复测（仅根因复现与修复后部分创建）。
- **DeepSeek 完整真实验收（用户 15:47 在 Studio 新增 DeepSeek profile）**：`profile-7b6e1fd7bf` / Deepseek / `preset=deepseek` / `https://api.deepseek.com/v1` / `deepseek-flash`；副本 `work/m3-05b/settings-deepseek.json`。微探针 234 ms / `stop` / 49 tokens / JSON 模式+思考关闭被接受。最终 HTTP 验收（`work/m3-05b/real/20261215-164827/`）：9 次请求（3 路由 + 6 模型）42,817 tokens，全部 `finish_reason=stop`、`reasoningChars=0`；创建 6 节点/7 连线（峰值 2698、RMS 253.06、前段 387.70、尾部 1.32），编辑仅 `metal-high-res/low-res.decay` 0.6→0.9 / 0.8→1.1（sharedImpact 声明 `affectsLayerIds=[impact, own]`，尾部 1.32→6.24），非预设 520→585 Hz 上扬包络 / 三角波+低通+增益+混响+限幅 6 节点（峰值 15,608、RMS 3,121、尾部 1.83）；保存重开图/计划一致；第二次连续编辑（`real/20261215-165100-edit/`）gain 0.45→0.4，累计 2 条 applied。真实浏览器 `real-model` 4/4（create/edit/save-reopen/nonpreset，`work/m3-05b/real-browser5/`，4 截图）；opt-in 真实测试 1/1（6 次调用 39,804 tokens，`real-model-test/20261215-164936/`）。
- **真实验收中新增并修复的问题**：DeepSeek 首轮出现 `intent.assumptionsNote`、relations 自引用/指向共享节点、`expectedChanges` 字符串数组、`assumptions[].value` 数字、preserve 写工程层/与目标冲突、跨声层 sharedImpact 漏声明、非预设复用 `sine-1` 导致生成冲突。修复：字段表/relations/既有节点 id 规则、`PLAN_NODE_ID_CONFLICT`、共享影响提示（真实连线+已应用计划映射）、编辑计划一次有界修复、`EDIT_SHARED_IMPACT_UNDECLARED` 精确应补对象、preserve 约束；确定性测试覆盖。最终运行上述路径均首轮通过。
- **验证**：Python 13 组 1188 运行/1185 通过/3 跳过（iterative-edit 108、sound-plan 135、agent-provider 84 等；另 opt-in 真实测试 1/1 实跑）；Node 871/871；`vue-tsc`、`npm run build`、`git diff --check` 通过；浏览器 agent 26/26、agent-draft 12/12、sound-planning 13/13（含 M3-05b 3 项）、iterative-editing 22/22（各 +1 环境项），真实 real-model 4/4；0 非预期错误，确定性预期 422/404/409 各 1；截图 13/7/13/30 + 真实 4。I-035/I-036/I-038 已修复，I-037 已缓解。
- **未验证**：Qwen 最终完整复测（额度）；真实 429/超时/空正文/取消、真实结构编辑（增删节点/连线）与澄清、超过 2 次连续局部编辑的更多轮次；人工听评。

# 2026-12-15 · M3-05a 联合技术验收通过

基线 b32e454 加交付。清空后重存仍为零，后续模型请求无清除、丢弃 ID。Python 11 组 1127 运行、1126 通过、1 跳过，Node 868 通过，构建通过。浏览器编辑 1600×900 为 22/23（I-035），1920×1080 为 23/23。agent 27/27、agent-draft 13/13、sound-planning 11/11、audio 4/4，含环境检查。模拟 Provider 配合真实 SDK 与原生引擎。真实模型及人工听评未验证。证据 work/tl-05a-review/。

# 2026-12-14 · M3-05a 历史隔离返修与新版 Studio 联合交付（Programmer 自测，待统一复验）

基线 2c7761f（M3-05 `f8b74c9` + 新版前端 `3043fcc`/`4f7f661`）。未提交、未推送、未切换分支、未占用 5199；`work/tl-05*` 证据保持原样。报告：[m3-05a-integration.md](development/m3-05a-integration.md)。

- **I-027**：按工程身份维护历史代际与清空 ID 墓碑（edits/plans/drafts/conversations/runs）；清空采集磁盘+全部窗口 id、删除文件、递增代际、丢弃全窗口内存记录、标记待处理草稿；旧窗口旧 bundle 的 `PUT`、迟到任务、重启均不复活；未保存工程清空同样失效内存；保存/另存为重键记录。新增 7+1 项真实 HTTP/磁盘/重启/多工程测试。
- **I-028**：`select_reference_edit` 仅接受同工程同对话、`applied`、`appliedRevision ≤ 当前`、目标仍存在且至少一个现存目标的记录；after 值比对给出 `applied`/`modified`；丢弃/失败/过期/新对话/他工程/删目标均无指代；重开、另存为、撤销重做、手改均有真实 Provider 请求断言（10 项）。
- **模型参数**：`model_params.py` 统一默认值/安全上限/优先级（服务端上限 > profile 设置（钳制并上报）> 任务默认）；移除编辑规划写死 1800/0.1；路由/计划/编辑计划/生成传 `stage=`；`model.params` 记录在计划与执行摘要；8 项测试断言实际请求体与钳制上报。
- **I-024**：服务端编辑草稿不再推进原计划生命周期；新前端编辑记录独立（`upsertHistoryEdit`），应用/丢弃/409 不再改 `historyPlans`；原计划仅只读展示且映射按当前图重算。
- **新前端**：显式透传路由 `mode`；编辑卡（意图/单位前后值/结构/保留/共享影响/诊断/代码）；A/B 互斥试听（真实 base/candidate、迟到响应丢弃与 blob 释放）；`edit.*` 阶段时间线；澄清卡；编辑历史（`listAgentEdits` + `edits[]`）；409/`EDIT_LOCKED`/取消/重试；四语资源；保留节点可视化/主题/缩放/导出。
- **契约**：`model.params`（SoundPlan/SoundEditPlan Schema + 样例刷新）、`editDisplay`（草稿加性字段）、`ModelTaskParams`/`SoundEditDisplay` 类型；事件与 HTTP 文档补记。

读数：

| 项 | 结果 |
| --- | --- |
| Python | **1116 运行 / 1115 通过 / 1 跳过**（iterative-edit 100、sound-plan 131、programming 25、project-history 67、script-execution 19、agent-history 86、agent-provider 78、python-core 357、python-sdk 161、anae-api 92） |
| Node / 类型 / 构建 | `npm test` 868 / 868；`vue-tsc --noEmit` 与 `npm run build` 通过；`git diff --check` 干净 |
| 浏览器 `iterative-editing` | 22/22 功能 + 1 环境；30 张截图；0 非预期控制台/网络错误；1 次有意 409 记为 expected |
| 回归 | `agent` 26/26、`agent-draft` 12/12、`sound-planning` 10/10、`audio` 3/3（各 +1 环境项） |

证据：`work/m3-05a/`（`logs/`、`final-*/results-ui.json`、`final-*/fixtures/shots/`、`final2-agent/`）。未验证：真实模型与人工听评、M3-06。

# 2026-12-14 · M3-05 独立验收未通过，待 M3-05a

基线 0a96d33 加本次交付。Python 11 组 1099 运行，1098 通过，1 跳过。Node 862 通过，类型检查和独立构建通过。现有 Studio iterative-editing 7/7、sound-planning 11/11、agent-draft 13/13。模拟 Provider 配合真实 SDK 和原生引擎。独立 HTTP 反例发现清空后编辑回写及新对话携带丢弃记录，详见 issue.md I-027、I-028 与 work/tl-05/。未验证真实模型、人工听评和新版前端。

# 2026-12-14 · M3-04a 独立复验通过，M3-04 技术验收通过（I-019 至 I-021 已关闭）

基线 b48c684 加返修。模拟模型与真实 SDK、原生引擎复测。正常、静音、错接端口的完整声层数分别为 3、0、1，峰值分别为 6025、0、6025。两组异常各修复一次后报告差异。6 份实存历史与 20 份内嵌计划校验通过。两种分辨率各 11/11（含环境检查），试听、应用、撤销、重做、重开通过。agent-draft 13/13。Python 八组 507 运行 506 通过 1 跳过，Node 856 通过，类型与构建通过。证据 work/tl-04a/。真实模型与人工听评未验证。

# 2026-12-14 · M3-04 首轮验收未通过（已由 M3-04a 解决）

3ee46d2。Node 856 通过，Python 1024 运行 1023 通过 1 跳过，类型与构建通过。模拟模型配合真实 SDK 和原生渲染。sound-planning 两次 7/8，agent-draft 13/13，agent 26/27。静音误报阻塞合并。证据 work/tl-04/。真实模型与听评未验证。

# 2026-12-14 · M3-02g 独立复验通过

基线 04b95d2 加本批交付。原反例 work/tl-03r/edit-save-review.py 通过真实 HTTP、TS Client 和 Studio 保存逻辑验证编辑、同路径保存、同步、重试、关闭重开，历史 ok 且保留对话。work/tl-03/history-review.py 复验旧窗口写入被拒，追加保留 2 条，清空保留 0 条。M3-02 与 M3-03 联合技术验收通过。M3-04 未启动。

独立构建 npm run build 通过，npm test 825 通过。unittest discover 执行 project-history 67、agent-history 86、anae-api 92，共 245 运行、244 通过、1 跳过。5298 独立服务 browser-verify agent-draft 共 12 项功能和 1 项环境通过，图修订 2→3 后对话与 19 操作草稿保留。取消 404 仍记 I-012。证据 work/tl-02g/all/results-ui.json、ui.log 与各套件日志。未重跑全量浏览器，未验证真实模型和人工听感。历史写入失败后应在当前服务会话内重试，重启恢复限制见 M3-02g 报告第 7 节。

# 2026-12-14 · M3-02g 同路径编辑保存后的创作历史恢复（I-013）

范围仅 I-013；未提交、未推送、未切分支、未占用 5199。报告：
[m3-02g-history-save.md](development/m3-02g-history-save.md)。

- 根因：正常保存改变工程文件 SHA，历史绑定仍是旧 SHA；保存响应 `history.state=ok`（不校验 SHA）
  与随后的 GET `mismatch` 冲突；前端普通保存又用“保存响应版本 vs 重新 GET 版本”做防御比较，
  且重试从 GET mismatch 出发，导致历史同步与重试失败、重开历史为空。历史文件未损坏或删除。
- 修复：`POST /save` 保存前记录历史绑定与旧文件 SHA，保存后返回
  `history.previousFileShaMatched/needsRelink/fileSha256`；可信保存（旧 SHA 匹配或属于本 session
  打开/保存 SHA 链）时历史版本保持不变，前端用**本地基础版本**写回 bundle，backend 重新绑定新
  SHA；保存后文件 SHA 恰好等于存储 SHA 时绑定直接恢复。外部替换不采纳并在显式清空前拒绝历史写入
  （409 `HISTORY_MISMATCH`），SHA 校验与版本 CAS 均保留。写失败可用同一版本重试。
- 读数：项目历史套件 67 通过（新增同路径编辑保存 6 项、真实 HTTP+TS Client 2 项）；前端
  `agent-save-history` 13 项；浏览器 agent-draft 13/13（新增 `m3-02g.edit-save-relink`）；
  受影响 Python 365 运行、364 通过、1 跳过；Node 825 通过；`vue-tsc`、生产构建、
  `git diff --check` 通过。Tech Leader `work/tl-03r/edit-save-review.py` 原样复跑：
  `sync true after [1]`、`reopened history ok 1`（`work/tl-02g/edit-save-review-recheck.log`）。
- 未重跑全量浏览器组合；M3-03 隔离机制未改动；M3-02f 追加/清空冲突与另存为独立性回归通过。

# 2026-12-14 · M3-02f / M3-03a 独立复验

M3-02f（I-010）和 M3-03a（I-011）复验通过。M3-03 技术验收通过，M3-02g（I-013）待返修，暂缓联合验收。

旧窗口追加消息反例保留 2 条，清空后仍为 0。模拟 AppContainer 不可用，环境变量未设置、0 和 1 均拒绝执行。生产构建、Node 821 项、git diff --check 通过。Python 五组 281 运行、280 通过、1 跳过。5298 默认配置 agent-draft 11 项功能及 1 项环境通过，取消请求 404 延续 I-012。证据 work/tl-03r/。本轮未重跑全量浏览器、真实模型或人工听评。新增 [I-013](../issue.md) 已复现至关闭重开。未提交、未推送，未启动 M3-04。

# 2026-12-14 · M3-02f / M3-03a 联合定向返修（I-010、I-011）

范围严格限定为 Tech Leader 复验的两个阻塞问题；未提交、未推送、未切分支、未占用 5199。
报告：[m3-02-m3-03-targeted-repair.md](development/m3-02-m3-03-targeted-repair.md)。

- I-010（P0）历史并发冲突数据丢失：根因是前端检测到服务器版本变化后重新读取最新版本作 CAS
  令牌，再用过时本地内容整包覆盖；同 ID 只按 ID 去重；清空后 `null` 版本被当作首次写入。
  修复：普通保存只使用本地加载/上次成功写入的基础版本；版本不一致（服务器修改/清空/同 ID 内容
  变化）即拒绝写入并保留本地内容与明确冲突诊断；重试仍不一致继续拒绝，只有服务器回到基础版本
  才写入；首次保存/另存为使用目标版本。UI 提供 Liquid Glass 冲突卡（重试同步 / 另存为新工程）。
  反例修复前后：追加 `sync true 2→1` → `sync false 2→2`；清空 `sync true 0→1` → `sync false 0→0`。
- I-011（P1）隔离不可用默认继续执行：根因是默认从环境变量读取强制开关，未设置时静默降级
  `job_limited` 并产出可应用草稿。修复：产品默认且不可通过普通配置关闭地要求已验证 AppContainer；
  探测失败/未验证/弱模式统一拒绝（同步/异步同一路径），返回明确诊断与建议；不自动修复、不重复
  调用模型、不生成草稿、不改工程、不点亮执行阶段、无进程/staging 残留；`job_limited` 仅测试显式
  构造且 `run_build` 拒绝产出可应用草稿。反例前后：`ok job_limited` → `failed unavailable
  isolation_unavailable`（默认与强制两种配置一致）。
- 定向读数：受影响 Python 357 运行（356 通过、1 跳过：POSIX 向量）；Node 821；浏览器 agent-draft
  12/12（正常 AppContainer 下仍可生成、试听、修正并应用）；`vue-tsc`、生产构建、`git diff --check`
  通过；`work/tl-03` 两份反例复跑结果见 `work/tl-fix/*-recheck.log`。
- 未重跑未受影响的大量套件与完整浏览器组合；I-001/I-012 等 P2 保持原状。

# 2026-12-14 · M3-02e 与 M3-03 独立复验

联合复验未通过，仅返修 I-010 历史冲突与 I-011 隔离失败处理。 [复现与验收条件](../issue.md)。基线 04b95d2 加未提交工作区。未启动 M3-04。

npm run build、npm test 817 项、git diff --check 通过。Python unittest discover 11 组运行 915，913 通过、2 跳过。含隔离与宿主复核 13、历史与 API 52。严格隔离模式下 5298 独立服务匹配 sessions，browser-verify --scenario all 功能 200 项，186 通过、2 失败、8 人工、4 未自动化。失败项 agent.thinking-toggle, agent.stream-reply。控制台及网络各 10 条，含反例和取消 404。草稿专项 11 个功能检查全部通过，含应用前试听、自动修正、另存为、重开音频哈希一致。模拟 Provider，未验证真实模型与人工听感。

本地证据 work/tl-03/ 下 history-review.py、isolation-review.py、对应日志及 all/results-ui.json。历史反例直接调用 Studio 组合函数与真实 HTTP，隔离反例只替换能力探测，使用真实执行服务。主流程强制隔离与默认配置结果分开判定。

# 2026-12-14 · M3-02e 返修 + M3-03 Script Execution（Programmer 自测）

分支 `feat/m3-01-model-provider`（基线 04b95d2）。未提交、未推送、未切分支。报告：
[m3-03-script-execution.md](development/m3-03-script-execution.md)。证据：`work/m3-03-final/`。

- P0 同秒旧历史覆盖：`history.py` 引入持久化 `revision`/`writeId`，CAS/校验/原子写同一临界区（进程内锁 +
  跨进程文件锁）；`savedAt` 仅展示且严格递增；旧文件/旧客户端兼容。固定时钟 initial→new→stale 磁盘为 new；
  覆盖并发 8 线程、跨进程重启、清空后迟到写、清空重建、另存为复制、真实 HTTP 409 与磁盘核对
  （`tests/project-history/test_history_versions.py`）。
- P1 另存为历史同步：保存响应返回目标历史版本；Studio 先绑定真实 `project.path`、再用目标版本 CAS 写入完整内存
  历史（含未落盘对话/草稿/运行记录），保存流程等待历史同步；失败区分“工程已保存/历史待同步”，重试先 GET 并
  合并后 CAS；A 历史不变（`tests/anae-editor/agent-save-history.test.ts`、真实 HTTP、浏览器 `save-as-history-sync`）。
- M3-03 执行架构：ADR 0012 与执行契约；`sandbox.py`（AppContainer lowbox + Job Object + staging + 能力探测）、
  `execution_runner.py`（可信子进程 runner）、`execution.py`（宿主二次校验/预算）、`app.py`（真实阶段事件、自动修复
  循环、`execution` 草稿记录、预览接口、应用复核）、Studio 执行时间线与试听卡片。
- 隔离实测（`tests/script-execution` 13/13：9 项隔离/限额 + 4 项宿主二次校验）：loopback TCP 拒绝、secret/工程文件读拒绝、staging 外写拒绝、
  子进程派生拒绝（WinError 1816）、环境凭据隔离、墙钟/输出/内存/取消/崩溃回收、降级显式标注。
- 读数：Python 915 运行（913 通过、2 跳过：POSIX 向量、真实模型无凭据）；Node 817；`vue-tsc`/生产构建通过；
  浏览器 agent-draft 12/12（M3-02 返修 + M3-03 执行/试听/应用/自动修复/另存为历史）；agent 26/27（仅 I-001）；
全量 201 项 185 通过、4 失败（3 项为 `--sessions` 与实际会话目录不一致的脚本路径检查，匹配目录单独复跑 basic 4/4
通过；1 项 I-001）、8 人工、4 未自动化。真实模型、人工听评未做。
- 已知问题登记于 [issue.md](../issue.md)：I-005 自动修复真实成本、I-006 profile/ACL 保留策略、I-007 宿主侧草稿
  预览、I-008 真实模型 Script Execution 回归、I-009 任务事件并入统一运行统计。

# 2026-12-14 · 开发快照与连续交付安排

5183111 已推送功能分支，包含 Markdown 排版。排版与工程作用域专项共 12 项通过，未重新验收排版浏览器表现。已授权 [M3-02e 返修与 M3-03](development/tasks/m3-03-script-execution.md) 连续开发，普通问题登记在 [issue.md](../issue.md)。

# 2026-12-14 · M3-02d 返修复验未通过，待修复同秒旧写覆盖和另存为历史冲突。M3-03 未启动。

原始跨工程迟到反例复验通过，B 保存请求不含 A。构建通过，Node 801 通过，Python 880 运行、878 通过、2 跳过。隔离服务 5298 全量浏览器功能 196 项，182 通过、1 失败、8 人工、5 未自动化。控制台和网络各记 9 条，含异常路径。audio.monitor-lr 通过。模拟草稿 8/8，19 操作、8 节点、10 连线，早晚 RMS 781/0、峰值 3382，重开 WAV SHA 前缀 6aec8be03e08 一致，重存代码 1561 字符。9000 Hz 被拒并给出 40–2000 Hz，修正生成通过。未做真实模型、人工听评及排版验收。证据 work/tl-r1/all/results-ui.json、access.log 和各套件日志。

1. P0 真实 HTTP 反例。以同一个初始 savedAt 在同一秒按 initial、new、stale 顺序写入，三次 200，磁盘最终为 stale。采用每次写入必变的版本标识，在同一临界区比较并更新，覆盖同秒并发、清空后迟到写和重启。
2. P1 保存 A 的历史，跨秒另存为 B，historyCopied=true。用前端保留的 A 时间提交最新历史，再用失败后置空的版本重试，均为 422 HISTORY_CONFLICT。B 只剩旧副本。首次保存后组合函数 path 仍为空，面板重试依赖该路径。修复保存后身份、目标版本交接、失败重试及等待历史写完，补 Studio 端到端测试，确保未保存的新对话复制到 B，A 不变。
3. P2 agent.thinking-toggle 读取到上轮“深度思考测试”。等待本轮输入匹配的流式请求并验证开关两态。access.log 第 1738 行路由 422 在两次取消后，随后 messages 200，符合错误注入顺序，不能归为开关失败原因。保留异常覆盖，按原卡统一回归。

# 2026-12-14 · M3-02d 返修（Programmer）

Tech Leader 复验不通过后的集中返修：P0 历史跨工程污染（作用域代次 + 异步归属校验 +
后端 CAS/绑定/文件指纹）；P1 草稿往返完整保留（code/operations/真实元数据，重开再保存
1561 字符）；P1 金属碰撞完整验收（8 节点 10 连线，1 s 渲染 early RMS 781、late RMS 0、
peak 3382，确定性 SHA 一致，拒绝 9000 Hz 并显示范围与修正建议，修正再生成成功）。
统一 Agent 入口移除手动切换，由模型路由 chat/project/draft；思考面板有真实阶段、耗时、
取消；校验失败可修正再生成并回传诊断。读数：Python 880 运行（878 通过、2 跳过）、
Node 801、agent-draft 8/8、agent 24/25。真实模型未验证；未提交、未推送。

# 2026-12-14 · M3-02 独立复验未通过，等待 Programmer 集中返修。M3-03 未启动。

基于 4b3e4e8 加工作区交付。npm run build、npm test（796）、git diff --check 通过。Python unittest discover 九组运行 861，860 通过、1 跳过。独立服务 5298 隔离配置，browser-verify 的 agent、agent-draft、audio 分别通过 25、5、3 项，控制台和网络错误均为零。日志 work/tl-*.log，工程与结果 work/tl-review/。未复跑全量浏览器组合，未测试真实模型或人工听评。

[返修与反例](development/tasks/m3-02-sdk-programming.md)。前端组合函数注入延迟客户端，已复现跨工程保存请求污染和同工程草稿代码缺失。模拟 metal-1 仅 3200 Hz 正弦直出。两次独立 SDK 打开并原生渲染 1 秒 48 kHz 单声道 WAV，SHA256 b70c62a3c1dcb62c43a788a9ea1a09a0b1da5e1faaeb6cf805f2fab7dd486a0c。首尾各 100 ms PCM16 RMS 均约 22544，无目标衰减。

# 2026-12-14 · M3-02 工程创作历史与 SDK 编程（Programmer 自测）

分支 `feat/m3-01-model-provider`（基线 `4b3e4e8` 加 Tech Leader 未提交修复）。本轮完成
02a 契约、02b 历史持久化、02c SDK 编程，未提交/未推送。报告：
[m3-02-sdk-programming.md](development/m3-02-sdk-programming.md)。

- 02a：契约草案 + JSON Schema + 25 个正反样例；86 项测试通过（1 跳过）。历史存于工程旁
  `.anae/history/<project-key>/`，工程文件不新增字段；损坏/绑定不符视为无历史。
- 02b：`/projects/{sid}/project-history` 读写清空、另存为后端复制、导入旧对话；Studio
  保存同步历史、刷新自动重开上次工程并恢复对话，未保存工程刷新仍空白；历史列表与清空
  确认；隐私字段拒绝。22 项存储/HTTP 集成测试通过。
- 02c：SDK Skill + 真实模块目录 + 单轮受限操作（≤128，四类白名单）+ 宿主 SDK 校验 + 隔离
  草稿 + 可读 Python + 差异 + 确认应用/撤销/过期拒绝；Agent 面板新增「声音草稿」输入方式
  与草稿卡，脚本视图展示草稿代码。15 项单元测试、5 项浏览器金属碰撞端到端检查通过。
- 读数：Python 861（含 agent-history 86、project-history 22、programming 15、Provider 76）、
  Node 796、`vue-tsc` 与生产构建通过；浏览器 agent-draft 5/5，全量回归见报告。
- 未验证：真实云端/本地模型（无授权凭据）；只读目录真实 ACL 注入；历史版本回滚属 M3-11。

# 2026-12-13 · M3 工程创作历史排期

下一项为 [M3-02](development/tasks/m3-02-sdk-programming.md)。工程历史契约、保存与恢复、SDK 草稿按顺序连续执行。每步自测通过即继续，三步统一交付和验收。04 保存计划，09 留存优化证据，11 提供版本试听和回滚，M5-05 整合桌面工程管理。此次只调整规划，刷新行为未变。

# 2026-12-13 · 工程与对话隔离

新建或切换工程、重新加载页面后，思考面板从空白对话开始。模型配置和工作模式保留。停止保存旧会话指针，新消息首次发送时建立独立会话。服务端旧记录仍按原有内存生命周期保留。

前端构建通过。浏览器点击文件菜单新建工程、忽略缓存刷新，分别确认空面板和模拟模型首条请求只有本次用户消息。Agent 功能 25/25 通过，无控制台或网络错误。M3 任务计划已记录思考面板与画布同步的最终目标。

# 2026-12-13 · M3-01 会话展示复验

发送慢速消息，在首段回复出现后检查本轮提示词仅显示一次、三个进度灯亮起。运行期间只由实时区显示本轮，结束后再刷新历史。完整回复为符合已有计划格式的 JSON 时，展示 SoundPlan 时长、摘要和声层。普通文本保留原样。尚无自动规划和声层执行事件。

重新构建通过。隔离模拟服务的浏览器功能检查 24/24 通过，控制台和网络错误为零。新增计划用例使用模拟数据，未验证真实模型规划能力。

# 2026-12-13 · M3-01 技术复验

Tech Leader 在功能分支独立复验，模拟服务范围通过，真实云端和本地模型待实测。未发现阻塞 M3-02 准备工作的缺陷。未合并主线。

- 前端构建通过，Node 测试 796 项通过。Python 六组共 738 项通过，含 Provider 76 项。
- 调整面板后重新构建，以隔离配置启动 API，浏览器对接模拟 OpenAI 兼容服务。Agent 功能 23/23 通过，环境检查通过，控制台和网络错误均为零。覆盖模型设置、流式增量、多轮上下文、取消保留部分回复、防重复提交、失败恢复和工程不变性。
- 运行 ID 返回后曾追加第二张进度卡。现仅保留一个回复气泡，思考区默认折叠，正文到达后结束思考提示。停止与计时在同一行。浏览器回归新增单气泡和无额外卡片断言。
- 后续用获授权的云端及本地模型各复测能力探测、流式回复、取消与超时，限流用可控服务验证。模拟结果不代表真实模型兼容性。本轮未做视觉截图比对。

# 2026-12-13 · M3-01 Model Provider（Programmer 自测）

分支 `feat/m3-01-model-provider`，基于 M2.5 验收 `76c33be`，并叠加项目负责人提交 `d8cbf8a`。
报告：[M3-01 Model Provider](development/m3-01-model-provider.md)；
合同：[模型 Provider](contracts/agent-model-provider.md)、
[执行事件](contracts/agent-execution-events.md)；架构决定：[ADR 0011](adr/0011-agent-model-provider.md)。
证据在 `work/m3-01-model-provider/`。

- 审计：旧 Agent 原型（services/agent-runtime、services/api、packages/agent-client、
  pilot-agent）只接 Vite 中间件与已退役编辑器，保留为历史参考；现有 Studio 的聊天面板、
  运行光效与模型设置复用，只替换数据来源。固定计时、假思考与假脚本从产品路径删除。
- 后端：`services/anae-api/anae_agent` 新增 Provider 接口、OpenAI 兼容适配器（云端/本地）、
  Mock、BYOK 配置（Windows DPAPI，其他平台仅会话）、会话与运行、SSE 事件、调用统计；
  `app.py` 挂载 `/api/anae/v1/agent/*`。
- 前端：`studio/agent` 新增纯状态模型、API 状态与表单模型；模型设置支持多配置、模板、
  模型列表、测试连接、切换删除、能力标签与脱敏密钥；聊天支持真实流式、停止、多轮、刷新
  恢复、新建对话、增量自动滚动；光效由真实事件驱动；中英日与深浅主题同步。
- 读数：Provider 76 项、前端/客户端 39 项、浏览器 agent 场景 23 项功能通过（0 失败、
  0 控制台错误）；契约 11、Core 357、SDK 161、API 92、验收 41、Node 796 全部通过，
  合计 1534 项；浏览器全量 186 项功能 173 通过、0 失败、8 人工、5 未自动化；
  `vue-tsc`、生产构建、版本一致性、`git diff --check` 通过。
- 用户反馈修复（2026-12-13）：点「添加配置」后表单未滚入窄 Dock 可见区域，表现为无
  反应。现在自动滚动并聚焦名称输入，浏览器场景新增 `agent.model-settings-add` 回归检查。
- 用户反馈补充（2026-12-13 晚）：新增 Qwen 北京模板、未保存配置直接获取模型列表、
  实际请求地址预览与错误诊断；新增深度思考开关与 `model.reasoning` 事件，思考内容在
  聊天面板单独折叠显示；三个工作模式的原有介绍未改。
- 界面与连接返修（2026-12-13 晚第二轮）：模型设置模板选择恢复为 Liquid Glass 菜单，
  深度思考按钮放到发送键右侧并支持逐条消息覆盖；Base URL 自动去掉误粘贴的 /models
  后缀，连接诊断带请求方法与路径，模型列表失败改为提示，保存后滚动回列表并显示确认。
  Provider 测试增至 76 项、前端增至 39 项、Agent 浏览器场景增至 23 项。
- 深度思考改为发送键左侧的 Liquid Glass 开关（上游 Switch 源码逐字复制 + React 挂载，
  主题与三语随界面切换），旧的操作按钮已移除；23/23 Agent 检查与全量 186 项回归通过。
- 未验证：真实云端模型、真实本地 Ollama/LM Studio（本机未运行，未下载、未使用私有密钥、
  未产生费用）；长回复取消延迟只在本机模拟服务上测过。
- 交付状态：Programmer 自测完成，等待 Tech Leader 独立验收。未提交、未推送、未合并主线。

# 2026-12-13 · Tech Leader 独立复验

M2.5 技术通过。基于 dadf661 加 10j、10k 交付，未发现重大阻塞，不再开返修单。[M3 计划待审](development/m3-execution-review.md)。

- 前端 757、契约 11、Core 357、SDK 161、API 92、验收工具 41，合计 1419 项通过。类型检查、生产构建和版本检查通过。
- 真实服务故障注入 8/8。撤销后非法非历史写入被 422 拒绝，重做合法恢复 0.7。
- 八组真实 Studio、HTTP、SDK 对照及音频核对通过。G 记录七种篡改均被拒绝。A–F、H 为 12000 帧，G 为 24000 帧。C/D/E 按旧口径为 4326/27/1285。
- 本地证据 work/tl-jk-review。全浏览器 151 项功能通过引用 Programmer 报告。本次未独立跑整个浏览器套件、声卡听评、系统对话框和远端 CI。C/E 增益与 SDK 底层未知参数校验列入 06 和 02 观察项。

# 2026-12-13 · M2.5-10j / 10k 异常恢复、历史分支与验收证据

分支 `fix/m2-5-studio-closeout`。报告：
[10j 恢复与历史](development/m2-5-10j-recovery-history-repair.md)、
[10k 证据与音频](development/m2-5-10k-evidence-audio-integrity.md)。

- 10j-01：提交结果未知（超时、连接中断、正文读取/解析失败、5xx）不再当作“没改”。Studio 进入
  `recovering`，读取 graph/project/graph/history/graph/events 的一致性快照后一次性采纳；失败则
  `outOfSync`，保留本地数据、暂停写入并提供“重新同步”按钮。未知结果的写入不重发；旧 Session 响应
  丢弃；打开/新建工程可越过恢复。
- 10j-02：`recordHistory:false` 收紧为空历史初始化基线写入；类型非法或历史非空返回
  `INVALID_SCHEMA`（`/recordHistory`），重做分支不会被旧历史覆盖。Core、TS Workspace、SDK、HTTP
  规则一致。
- 10k-01：三入口验收先校验每个入口的必需字段与类型，再按明确入口列表比较；缺入口/字段报
  `MISSING` 并带路径；定义修订按打开/编辑/保存/重开阶段和操作类型断言，新增真实子图创建专项工程；
  资产按解码字节 SHA-256 比较；汇总校验工程数、重名与空结果，CLI 失败返回非零。
- 10k-02：音频分析改为直接分析真实 Studio 下载，按记录参数独立渲染并核对帧数、声道与哈希；
  旧口径与新口径并列，C 4326、D 27、E 1285（旧脚本曾报 17982/27/5342，来自 48000 帧错误窗口）。
- 读数：Node 757、契约 11、Core 357、SDK 161、API 92、验收工具 41，共 1,419 项通过；浏览器
  164 项（151 功能通过、0 失败、4 未自动化、8 人工、1 环境）；八组真实 UI 三入口 8/8；
  真实服务故障注入 8/8；wheel `f977e58e…` 隔离安装通过。

# 2026-12-13 · [10h / 10i 独立复验](development/m2-5-10hi-review.md)

1358 项自动化与 147 项浏览器功能检查通过。额外故障注入和反例未通过，暂缓合并。Programmer 接手 10j、10k。

# 2026-12-13 · [独立复验](development/m2-5-10fg-review.md)

暂缓合并。Programmer 继续处理 10h 分组撤销及 10i 三入口证据。以下为原自测记录。

# 2026-12-13 · M2.5-10h / 10i 事务可靠性返修与验收可信度

分支 `fix/m2-5-studio-closeout`。报告：
[10h 历史与事务](development/m2-5-10h-history-transaction-repair.md)、
[10i 验收可信度](development/m2-5-10i-verification-integrity.md)。

- 10h：修复“一个用户操作包含两次写入、服务端历史按写入截断”导致的部分撤销。Studio 的复合操作
  改为一次原子文档事务；历史深度由服务端返回并在前端镜像；撤销/重做单请求并携带期望修订；冲突或
  历史耗尽时完整重同步。修复前复现的用例 A/B 现在双方深度与修订一致。
- 服务端：`commit`/`apply_graph` 支持 `recordHistory`；`undo`/`redo` 支持期望修订；所有变更响应
  返回 `history`；复合事务在最终文档上校验元数据（布局可以引用同事务新增的节点）。
- 10i：三入口验收拆成图、定义、布局、元数据、资产内容、图修订、定义修订、渲染、保存文件、编辑
  生效十个独立断言，缺证据判 `MISSING`；资产按解码字节 SHA-256 比较；新增 16 项反例测试。
  七组真实 Studio UI 三入口 7/7 通过。
- 音频：C、E 满幅来自测试工程的多层热信号相加（浮点峰值 2.17 / 1.19，导出时在 PCM 边界截断）；
  D 是 −1.0 映射到 int16 −32768 的量化边界，无预削波。详见 10i 报告第 6 节。
- 读数：Node 742、契约 11、Core 345、SDK 160、API 84、验收检查单元测试 16，共 1,358 项通过；
  浏览器 147 项功能通过、0 失败、4 未自动化、8 人工；wheel `f43e5c1d…` 隔离安装通过。

以下保留 10f/10g 与更早的记录。

# 2026-12-13 · M2.5-10f / 10g 事务返修与最终验收

分支 `fix/m2-5-studio-closeout`，基线 `fb7ece4`。报告：
[10f 事务返修](development/m2-5-10f-transaction-repair.md)、
[10g 最终验收](development/m2-5-10g-final-verification.md)、
[M3 准入审计](development/m3-readiness-audit.md)、
[人工验收清单](development/m2-5-manual-acceptance.md)。

- 非有限坐标：`definitionLayouts` 校验改用统一的 `is_finite_number`，正负无穷、NaN、布尔、
  超大整数都在事务内被拒绝，修订与文档不变；Core 新增 16 项边界测试，HTTP 层同步验证。
- 文档撤销/重做：Workspace 改为有序历史（Python 与 TS 同步），新增 `redo()`/`history()`、
  `POST /redo`、`GET /history` 与 `graph.redone` 事件；Studio 删除客户端图快照栈，按用户操作
  分组调用服务端历史，新增“编辑”菜单；`subgraph-delete.undo-redo` 由未自动化改为真实断言并通过。
- 浏览器：嵌套封装改为等待“同一快照里的新定义 + 精确版本的调用节点”，1366 三轮与 1920 一轮
  全部通过；Recorder 强制唯一 ID、六类互斥状态、功能/环境分开统计，新增
  `scripts/browser-stats.py`；干净环境 `--scenario all` 147 通过、0 失败、4 未自动化、8 人工。
- 三入口：新增 `scripts/verify-three-entry-ui.py`，七组工程经真实 Studio 打开、改参数、保存、
  导出下载、重开，与全新 HTTP 服务和 SDK 逐项比较，7/7 通过（下载字节 SHA 与两入口渲染一致）。
- 读数：Node 736、契约 11、Core 333、SDK 160、API 77，共 1,317 项通过；wheel
  `a0788674…` 隔离安装通过；版本一致性通过。

以下保留 10e 与更早的记录。

# 2026-12-12 · Tech Leader 独立复验 10d、10e

[复验结果与返修项](development/m2-5-10de-review.md)。暂缓合并。下方为 Programmer 自测记录。

# 2026-12-12 · M2.5-10e 补全验收

分支 `fix/m2-5-studio-closeout`。报告见 [10e 最终技术验收](development/m2-5-10e-final-verification.md)、
[M3 准入审计](development/m3-readiness-audit.md)。

- 浏览器脚本拆成可独立运行的场景（basic、wire/connections、audio、timeline、layers、materials、
  subgraph-delete/subgraphs、multiple-io、event-ports、nested/nested-subgraphs、persistence、conflict、
  dialogs、definition-layout、framing、drop、output-port、studio、ui、three-entry）。每个场景先重新加载页面，
  数据准备与界面验证分开。
- 十项历史未覆盖：时间线增删、声层、采样参数、删除全部调用、多输入输出、事件端口、嵌套 8 项自动化
  通过；系统保存与打开对话框 2 项人工验收。
- 七组 A–G 工程完成 Studio 页面客户端、HTTP、SDK 三入口对照，图、定义、布局、元数据、素材、修订和
  WAV SHA 全部一致。
- 新增 `tests/anae-api/test_failure_paths.py` 12 项失败路径测试。
- 新发现限制：Studio 撤销栈只记录图命令，删除子图定义后 Ctrl+Z 无效；列入 M3 前置问题。
- 读数：Node 731、契约 11、Core 309、SDK 155、API 75，共 1,281 项通过；浏览器 158 项通过、0 失败、
  13 项未自动化/人工；wheel 隔离安装通过；版本一致性通过。

以下保留 10d 与更早的记录。

# 2026-12-12 · M2.5-10d Studio 交互与工程持久化返修

分支 `fix/m2-5-studio-closeout`，基线 `fb7ece4e675267d07674443fa792a7a6ad1b86b9`。报告见
[10d 返修报告](development/m2-5-10d-studio-repair.md)，证据在 `work/m2-5-closeout/10d/`。

- 子图内部布局：`metadata.set` 增加 `definitionLayouts`（校验、发布、删除清理），TS SDK 与 TS client
  同步，Studio 保存新版本时与 `definition.put` 同一个 edit 提交。提案在
  [proposals/m2-5-10d-definition-layouts.md](development/proposals/m2-5-10d-definition-layouts.md)。
- 连线删除：透明命中层、选中态、右键菜单、Delete/Backspace、Esc/空白取消、键盘可达，删除走
  `graph.apply` 的 `connection.remove`，输入框获得焦点时不误删。
- 控制连线失败根因：`findFreeSpot()` 漏了 OUTPUT 终点卡，1920 下 `lfo-1.controlOut` 被终点卡盖住，
  pointerdown 落到终点卡。已把终点卡加入碰撞列表，并让驱动器在拖线前报出遮挡元素。
- 缩窗取景：`ResizeObserver` 在用户未手动调整视图时重新取景；手动平移后保留视图。
- 拖放落点：显式放置的节点记入 `pinnedNodeIds`，自动分离不再覆盖；锚点为指针减去 (40,20)。
- 端口命中：端口层级最高，命中区 5px，61% 缩放仍有约 10.6 屏幕像素。

| 检查 | 读数 |
| --- | --- |
| Node / 契约 / Core / SDK / API | 731 / 11 / 309 / 155 / 63，共 1,269 项通过 |
| 浏览器 `studio` | 58 通过 / 0 失败 / 8 未自动化；`basic.connection-control`、`subgraph.inner-layout-persist`、`audio.monitor-lr` 转为通过 |
| 浏览器 `ui` | 17 通过 / 0 失败 / 2 项系统对话框人工验收 |
| 隔离场景 `wire` / `definition-layout` / `framing` / `drop` / `output-port` | 13 / 7 / 6 / 4 / 5 全部通过 |

以下保留 10c 及更早的记录。

# 2026-12-12 · Tech Leader 复验 M2.5-10c

本轮在 fa36321 的返修工作树上复验。GitHub 新增的 b000184 只改 README。架构与 SDK 通过，Studio 有条件通过。[当前结论](STATUS.md)优先于下方历史自测和首轮记录。

- Node 728、契约 11、Core 301、SDK 155、API 63，共 1,258 项通过。npm run build 和 scripts/check-version-consistency.py 通过。
- 使用 Zig 0.15.2 与 miniaudio 877ea4a 在独立目录重建 Windows DLL、runner 和 WASM，原生自检零失败，21 条 runner 记录。新 DLL 的 SHA-256 为 9e3b75a7c403a4fd24d9296019854e89a85e03b99cbbfd35e57052793b714ee5。干净副本起初少四份计划，Core 跳过一项。核对 manifest 哈希并纳入 tests/fixtures/native-plans 后，Core 301、SDK 155、API 63 在新构建上均通过。
- 独立 wheel 0.3.0 通过四组命名和组合工程验证。脚本、子图定义、绑定和音频往返一致。scripts/verify-dual-entry.py 的七组工程验证的是 HTTP 与 SDK。浏览器另验 WAV 导出及重开哈希，不将七组计为 UI 三方对照。
- 浏览器首次复跑受会话路径、未跟踪的测试 WAV 和共用调试端口影响。脚本现生成临时素材、分配独立端口、保留已有输出，不再关闭其他会话。最终独立记录 85 条，71 通过、1 失败、2 个已知缺陷、11 条未自动化。输出卡检查被重复登记一次跳过，已移除重复行。按唯一 ID 为 84 项，其中 10 项未覆盖。控制连线在 1366 的单项通过，1920 的组合场景超时，原因待确认。
- 1920×1080 下运行后缩到 1366，输出卡越界。子图内部拖动后保存新版本，definitionLayouts 为空。导出 WAV 与服务端一致，重开哈希稳定。未验证物理声卡、系统文件弹窗或真实听感。
- CI 原方案让 Linux API 任务读取 Windows DLL，手动 Windows 任务也未构建依赖。现由 Windows 任务先构建再跑三组 Python 测试，wheel 单独安装构建依赖。远端绿灯需另核。

## 复跑

按 [README](../README.md) 配置依赖并构建。下列命令使用新的本机证据目录。启动独立 FastAPI 时将 ANAE_SESSIONS_DIR 设为 work/recheck/sessions，ANAE_API_UI_DIR 设为 apps/anae-editor/dist，使用 25205 端口。避免连接创作中的会话。

```powershell
npm.cmd test
npm.cmd run build
python -B scripts/check-version-consistency.py
foreach ($suite in 'contracts','python-core','python-sdk','anae-api') {
  .venv/Scripts/python -B -m unittest discover -s "tests/$suite"
  if ($LASTEXITCODE) { throw $suite }
}
.venv/Scripts/python -B scripts/verify-dual-entry.py --out work/recheck/audio
node scripts/browser-verify.mjs --base http://127.0.0.1:25205 --out work/recheck/ui --sessions work/recheck/sessions --shots work/recheck/shots --width 1920 --height 1080 --scenario all
```

本机日志在 work/tl-final，最终浏览器证据在 work/tl-isolated/browser/results-ui.json。旧证据见[自测报告](development/m2-5-integration-repair-report.md)。

# 2026-12-12 · M2.5 集成返修（Programmer 自测）

返修分支 `fix/m2-5-integration-review`，起点 `fa3632195e702d545d324cefab596b645ff0335d`。
报告见[返修报告](development/m2-5-integration-repair-report.md)，证据在
`work/m2-5-integration-repair/`。

## 代码视图命名缺陷

`_Names.unique` 现在登记全部已分配名称（包括 `_2` 这类后缀）并预留脚本句柄 `anae`/`project`/
`graph`/`subgraph` 与校验黑名单，冲突时按 `base`、`base_2`、`base_3` 探测。扩展审计另外修掉三处
同类问题：子图事件端口属性被校验器误拒、`id`/`class` 这类参数名生成非法关键字、非标识符端口名
生成无法解析的属性。非标识符端口现在明确抛 `UnsupportedCapability`。

复现脚本：`work/m2-5-integration-repair/sdk/repro-code-view.py`。修复前三个工程分别报
AttributeError、InvalidSchema、InvalidGraph，修复后全部往返一致。

## 版本与文档

`anae_sdk.__version__` 从 `0.1.0` 对齐到 `0.3.0`（检查器发现的漂移）。新增
`scripts/check-version-consistency.py`，逐项比对 `VERSION`、`package.json`、`pyproject.toml`、
`anae.__version__`、`anae_sdk.__version__`、Schema 文件名与 `$defs.SchemaVersion.const`、子图
`schemaVersion`、工程格式、HTTP API、前端共享版本模块、CHANGELOG 与文档表格。前端文档页的版本
改为构建期从 `VERSION` 注入（`vite.anae-editor.config.ts` 定义 `__ANAE_VERSION__`）。

SDK 文档页重写安装章节：源码路径、本地 wheel 构建、`--target` 隔离安装、源码目录 pip 安装、原生
DLL 构建与查找、哪些功能不需要 DLL、当前平台支持与限制，并新增“版本对照”表区分产品、SDK、
Schema、生产模块、子图定义、工程格式与 HTTP API。安装问答里“wheel 尚未完成”的说法已删除。

## 安装、测试与 CI

- 采样测试改用 `support.write_test_wav` 生成的临时 WAV，不再依赖
  `examples/python-sdk/out/quick-start.wav`。
- `scripts/build-python-sdk.py` 默认输出改到 `dist/python-sdk`，并在临时副本里构建，源码树不再
  留下 `egg-info` 或 `build` 目录。
- `build.ps1` 支持 `ANAE_ZIG`、`ANAE_MINIAUDIO_DIR`，缺依赖时报错写明版本与下载地址。
- `vite.anae-editor.config.ts` 给开发服务器加了 `/api/anae` 代理，`npm run dev` 配合同端口
  FastAPI 即可用。
- 新增 `.github/workflows/regression.yml`：Node、契约、Python Core、Python SDK、API、wheel 构建
  与隔离安装、版本检查；需要原生 DLL 的渲染断言单独列为手动 Windows 任务，并要求设置
  `ANAE_NATIVE_LIBRARY` 后不得出现跳过。

## 可复跑读数

窗口：Windows 11 10.0.22631、Python 3.12.7、Node 24.18.0、Chrome 159.0.8154.58；原生 DLL
`7e7f90d7…`（与 `build/build.json` 和 `/healthz` 一致）。

```powershell
npm.cmd test
npm.cmd run build
$env:PYTHONPATH = "packages/anae-core/python"
$env:ANAE_NATIVE_LIBRARY = (Resolve-Path work/m2-5-native-engine/build/anae-native.dll).Path
foreach ($suite in 'contracts','python-core','python-sdk','anae-api') {
    python -B -m unittest discover -s "tests/$suite" -v
}
python -B scripts/check-version-consistency.py
python -B scripts/build-python-sdk.py
python -B scripts/verify-dual-entry.py
python -B examples/python-sdk/quick-start.py
```

| 检查 | 本轮结果 |
| --- | --- |
| Node、`vue-tsc`、Vite | 728 通过、0 失败、0 跳过；构建通过 |
| 契约 / Core / SDK / API | 11、301、155、63 项全部通过，无跳过 |
| 版本一致性 | 通过 |
| wheel | `anae_sdk-0.3.0-py3-none-any.whl`（41 文件）；`pip --target` 隔离安装后用 `python -B -S` 复验四组命名往返与组合工程，WAV 逐字节相同 |
| 双入口 | 七个工程在 SDK/HTTP/代码视图三条路径上的图、修订、定义、采样绑定和 WAV 摘要一致 |
| 浏览器 | 见 `work/m2-5-integration-repair/browser/` 与返修报告的浏览器章节 |

## 未完成与风险

远端网络不可用，未核对远端 main、标签与未合并分支，未推送。未在全新机器重建原生 DLL，未做跨平台
原生验证，没有物理声卡与听感验收。子图内部采样槽（定义 0.3.0）仍不能由 Python 高层门面创建，
代码视图对该类定义明确拒绝。

---

以下为上一轮（Tech Leader 独立复验）的记录，保留原文。

候选 `fa3632195e702d545d324cefab596b645ff0335d`。结论和后续分工见[状态](STATUS.md)及[任务表](development/tasks/README.md)。

## SDK 代码视图会改写变量

在工作树根目录设置 PYTHONPATH 为 packages/anae-core/python，或安装本次 wheel，逐组运行下列脚本。三个输入都能正常建图。源码和独立安装包均可复现。

```python
import anae

for ids in (["graph", "g"], ["project", "g"], ["a-b", "a_b", "a_b_2"]):
    p = anae.Project()
    try:
        with p.edit() as graph:
            prev = graph.add("noise.white", id=ids[0])
            for name in ids[1:]:
                node = graph.add("gain", id=name)
                graph.connect(prev, node)
                prev = node
            graph.output(prev)
        print(p.code)
        q = anae.from_code(p.code)
        try:
            assert q.session.read_graph() == p.session.read_graph()
        finally:
            q.close()
    except Exception as error:
        print(ids, type(error).__name__, error)
    finally:
        p.close()
```

- `graph` 覆盖编辑上下文，第二次 add 抛出 AttributeError。
- `project` 覆盖工程句柄，导入报 InvalidSchema。
- `a-b` 和 `a_b` 经转换后分别占用 a_b 和 a_b_2。第三个 ID 又得到 a_b_2，最后一条连接变成自连，导入报 InvalidGraph。
- 定位到 [code.py](../packages/anae-core/python/anae/code.py) 的 _Names.unique。它只按输入名称计数，遗漏了已分配的后缀和脚本自用名称。问题影响导出后重建，未观察到源工程被改写。

另有功能差异。Studio 能编辑带内部采样槽的子图，但代码视图遇到 0.3.0 子图定义、锁定对象或首层非 main 会明确拒绝。HTTP apply 仅支持图差量。以上按原任务边界记录，暂不承诺所有 Studio 工程都能转成代码。

## 可复跑结果

Windows、Node 24.18.0、Python 3.12.7。使用当前工作树已有依赖和 12 月 10 日的原生库。本轮未在全新机器重建 DLL。

```powershell
npm.cmd test
npm.cmd run build
$env:PYTHONPATH = ".migration-local/python;packages/anae-core/python"
$env:ANAE_NATIVE_LIBRARY = (Resolve-Path work/m2-5-native-engine/build/anae-native.dll).Path
python -B examples/python-sdk/quick-start.py
foreach ($suite in 'contracts','python-core','python-sdk','anae-api') {
    python -B -m unittest discover -s "tests/$suite"
}
```

| 检查 | 本轮结果 |
| --- | --- |
| Node、vue-tsc 和 Vite | 726 通过，构建成功 |
| JSON Schema 示例、Core、SDK、API | 分别通过 11、301、127、61 项。首次 SDK 跳过 1 项，生成示例 WAV 后复跑无跳过。上面三个新增反例未计入套件。 |
| wheel | 复制包源码到 work/tl1212-src，运行 scripts/build-python-sdk.py --package-dir work/tl1212-src --out work/tl1212-wheel。通过 pip install --no-index --no-deps --target work/tl1212-installed 安装该 wheel。在安装目录用 python -B -S 读取示例工程，再从代码重建。两次 0.5 秒 WAV 与示例一致。 |
| 新前端 | 使用构建产物、独立会话目录、本地 FastAPI 和静音 headless Chrome。创建 FXChain 后已有一个调用，再插入后共有两个。删除定义被正确拒绝。原脚本只删了第二个调用，补删第一个后定义成功删除，服务端返回空定义列表。 |

示例音频为 48 kHz 单声道 24000 帧。SHA-256 为 `ac77eba7e711c750d08cbecca8c215527aec6cc69f6b5cf26c27d0dd6e8e5823`。本机日志和浏览器复跑脚本位于被 Git 忽略的 `work/tl1212-*`，其中 ui2.mjs 与 ui2.log 是第二轮结果。未测物理声卡、真实模型或跨平台安装。

## 交接与历史证据

- GitHub 地址为 https://github.com/cks-aoba/ANAE_Studio 。验收前工作树干净。integration/frontend-python-sdk 与本地 origin/main 一致，却跟踪 origin/frontend/anae_studio，显示领先 26。已用 git branch --unset-upstream 解除错误跟踪。本地没有同名远端跟踪引用，也没有标签。git ls-remote --heads --tags origin 连接超时，无法确认实时远端。
- 本地记录显示 anae-python-sdk、frontend/anae_studio 的分支尖端已进入候选。origin/anae-core、soundgraph-ir、soundgraph-expand、text-agent 的尖端均非候选祖先，不能仅凭名称删除。旁边的 anae-architecture-migration 和 anae-m2-5-native-dsp 分别有 98、10 条 git status --porcelain 记录，全部保留。
- 当前集成树缺少 PROJECT、STATUS、PROGRESS 和任务索引。本轮补建后三份。历史对照来自相邻 anae-m2-5-native-dsp 的项目文档、首批复验、07–09 交付清单、09 目录提案及 M1-06 后续记录。旧 Web Audio 路径的验证不能替代原生运行时复验。
- 相邻 anae-architecture-migration 的 work/m2-5-acceptance/evidence/m2-5-10-results.json 标明旧基线 04828fe，浏览器 24 项和双入口 36 项属于[此前自测](development/m2-5-10-acceptance-report.md)。本轮未将其计入通过数。
- [网页版本](../apps/anae-editor/src/docs/PythonSdkDocsApp.vue)写死 v0.2.0，[安装问答](../apps/anae-editor/src/docs/pythonSdkContent.ts)仍称 wheel 待开发。根 README 只启动 Vite，服务说明仍指向已退出构建的 web-audio.html。现有 GitHub 工作流仅跑契约相关检查。

## 2026-12-13 · Studio 前端并行补齐

[播放、事件流与脚本编辑](development/studio-controls.md)通过 757 项前端测试、独立操作测试及八组三入口对照。M3-01 仍由 Programmer 实施。

2026-12-13 · [监测区和脚本浮动操作](development/studio-controls.md)完成独立界面验证，未包含并行开发的模型接入。

2026-12-13 · Studio 缩短播放轨道，脚本右上角接入官方 GlassButtonGroup。基于 2d5aad9 独立构建验证，未包含并行的 Agent 开发。

2026-12-13 · 脚本工具组悬停校正通过，详见 [Studio 控件](development/studio-controls.md)。

## 2026-12-14 · M3-04 Sound Planning（Programmer 自测通过，待 Tech Leader 复验）

交付：[报告](development/m3-04-sound-planning.md) · [契约](contracts/sound-plan.md) ·
[Schema](contracts/sound-plan.v1.schema.json) · [ADR 0013](adr/0013-sound-plan-driven-authoring.md)。

基线 `ab0d2e0`。未切分支、未提交推送、未触碰 5199。计划在写任何图操作之前形成并由宿主校验，
生成提示词携带已校验计划，构建后由宿主按真实候选工程核对声层↔节点/连线/参数映射。新增
`envelope.set` 与 `timeline.add`（两者本就是 Core 公共操作，只是未进 Agent 白名单）。

| 套件 | 结果 |
| --- | --- |
| `npm run build` | 通过（`✓ built in 426ms`） |
| `npm test` | 856 通过 / 0 失败 / 0 跳过 |
| Python `tests/sound-plan` | 89 通过 |
| `tests/project-history` | 67 通过 |
| `tests/programming` / `tests/script-execution` | 25 / 19 通过 |
| `tests/agent-provider` / `tests/agent-history` | 76 通过 / 86 运行 85 通过 1 跳过 |
| `tests/python-core` / `tests/python-sdk` / `tests/anae-api` | 357 / 161 / 92 通过 |
| Python 合计 | 972 运行，971 通过，1 跳过 |
| 浏览器 `sound-planning` | 8/8 |
| 浏览器 `agent-draft`（回归） | 13/13 |
| `git diff --check` | 干净 |

证据：`work/m3-04/evidence/`（运行期计划 JSON、应用后工程 WAV、SHA 与电平读数）、
`work/m3-04/browser/*/`（浏览器报告与 4 张计划卡截图）。渲染 48 kHz/mono/1.2 s，峰值
−19.45 dBFS，起始 RMS 829.7 → 尾部 24.8，两次渲染 SHA 相同
（`8118b0e3…`）。

已知问题：I-014（缺省参数曾导致可构建不可渲染，已改为宿主补默认值并上报）、I-015（模拟
Provider 只证明流程）、I-016（外部参数/事件/状态机仍 `unsupported`）、I-017（计划历史配额）、
I-018（计划卡不做画布定位）。真实模型与人评未运行（无授权凭据）。

下一步：Tech Leader 独立复验；M3-05 未启动。
## 2026-12-14 · M3-04a Sound Planning 定向返修（Programmer 自测通过，待 Tech Leader 复验）

[返修报告](development/m3-04a-sound-planning-repair.md) · [映射契约](contracts/sound-plan.md) ·
[历史契约 §4.11](contracts/agent-project-history.md) · [ADR 0013](adr/0013-sound-plan-driven-authoring.md)。

基线 `3ee46d2`。未切分支、未提交推送、未触碰 5199 与 `work/tl-04/`。

- **I-019（P1）已修复**：`map_plan_to_graph` 不再按 id 判定实现，改为核对模块版本、计划声明的每个
  参数值、每条包络的点数/时间点/数值、每条连线两端节点与端口、工程输出端点，以及声层到输出之间
  是否有一条只经过健康节点的通路。共享输出被归零时共享段标 `partial` 并降级所有经由它的声层。
  构建后差异进入同一次修复预算并重检；预算耗尽仍存在差异时 `repair.stopReason=mapping_incomplete`，
  草稿照常生成但如实标 `partial`。同一份复现：control 3/3、peak 6025；silence 0/3 partial、peak 0；
  routing 1 implemented / 2 partial。
- **I-020 已修复**：历史 Schema 与真实序列化对齐（`plans`、`fileSha256`、`message.draft`、完整草稿、
  `graphOperation`），计划正文与映射改为 `$ref` 版本化 SoundPlan 契约；`model.usage` 规范为 camelCase
  并保留旧形状读取分支。`work/tl-04/sessions` 两份实存历史由各 14 条错误降为 0。
- **I-021 判定为自动化缺陷**：应用按钮在面板可视区之下并被输入条覆盖（`elementFromPoint` 命中
  `bottom-dock-bar`），撤销项点击早于玻璃菜单动画。脚本改为先回到底部、点击前做命中测试；
  产品代码未因此改动。

| 套件 | 结果 |
| --- | --- |
| `npm run build` | 通过 |
| `npm test` | 856 通过 / 0 失败 |
| `tests/sound-plan` | 131 通过 |
| `tests/project-history` | 67 通过 |
| `tests/programming` / `tests/script-execution` | 25 / 19 通过 |
| `tests/agent-provider` / `tests/agent-history` | 76 通过 / 86 运行 85 通过 1 跳过 |
| `tests/python-core` / `tests/python-sdk` / `tests/anae-api` | 357 / 161 / 92 通过 |
| Python 合计 | 1014 运行，1013 通过，1 跳过 |
| 浏览器 `sound-planning` | 10/10（1920×1080 与 1600×900） |
| 浏览器 `agent-draft` | 13/13 |
| 浏览器 `agent` | 26/27（既有 I-001 `agent.thinking-toggle`，与本轮前一致） |
| `git diff --check` | 干净 |

证据：`work/m3-04a/`（`review.log` 三变体对照、`browser1920/`、`browser1600/`、`agent-draft/`、
`agent/`、`logs/`）。真实模型与听评仍未运行（无授权凭据）。未启动 M3-05。

## 2026-12-14 · M3-05 Iterative Editing 多轮局部编辑（Programmer 自测通过，待 Tech Leader 复验）

[交付报告](development/m3-05-iterative-editing.md) · [新前端交接](development/m3-05-frontend-handoff.md) ·
[SoundEditPlan 契约](contracts/sound-edit-plan.md) · [ADR 0014](adr/0014-iterative-local-editing.md)。

基线 `main 0a96d33`，分支 `feat/m3-05-iterative-editing`。未提交、未推送；`apps/anae-editor` 未改动；
未触碰 5199 与 `work/tl-04/`。

- **编辑计划与范围核对**：`editplan.py` 新增 SoundEditPlan（`anae-sound-edit-plan/1`）校验/绑定、
  语义差异、拓扑影响分析、`check_edit_scope`（授权范围/保留/共享/锁/输出/时间线/空操作）与
  静态预检；整图替换不是编辑类型。`edit.dependencies.checked` 发现保留声层会被共享路径改变时
  在生成前阻断；`additive` 混音新层经宿主核实后允许并展示影响。
- **局部编辑管线**：路由 `mode=create|edit`；编辑计划 ≤1 次 + 受限局部操作生成/修复 ≤2 次；
  候选可试听探测（不可渲染 → 修复或拒绝）；`edit.*` 事件；草稿 `mode/editId/editPlan/editDiff/
  editScope/editNotes`；原计划正文与 `appliedRevision` 不变，映射按当前图重算；重开后可继续编辑。
- **删除操作**：`node.remove`/`connection.remove` 只在编辑白名单开放；宿主做锁与引用检查
  （删节点须同时删连线、不能删仍被时间线/输出引用的节点、不能与新增同 id）；`run_build` 接受
  调用方白名单；补齐 `validate_operations` 六处缺失 `code` 的既有诊断（此前会抛 TypeError）。
- **历史与隐私**：`edits[]`（意图/计划/修订/语义差异/保留与共享结果/模型用量）服务端合并保存，
  草稿关联 `mode/editId`；原计划生命周期字段在保存时还原；私有字段/未知操作仍拒绝。
- **接口与类型**：`GET /agent/edits`、`GET /agent/edits/{id}`、预览 `side=base|candidate` +
  `X-ANAE-Preview-*` 头、应用/丢弃响应 `edit`、`edit.*` 事件、`edit-plan.ts` 与客户端方法、
  历史/草稿/事件 TS 类型；旧客户端完全兼容。
- **场景 A 结果**：金属碰撞 → 延长高频衰减（仅 `m-high.decay` 0.18→0.6）→ 降该层增益
  （`m-high.gain` 0.45→0.25，decay 保留；先丢弃一次候选）→ 新增低频机械共振层
  （`m-mech` + `w-burst-mech`/`w-mech-mix` + `m-mix.inputs` 2→3，`sharedImpact=additive`）；
  瞬态/低频/既有连线/输出/包络/事件不变；撤销/重做、保存/重开/继续编辑通过。场景 B（手工改
  `metal-low.frequency=500` 保留、`planStale=true`）、C（锁/共享阻断）、D（非金属工程+时间线
  事件不变）、E（无历史工程）、F（整图替换、越权、未知参数、不可试听、重复应用、409、取消、
  跨工程迟到响应、自动修复再违规）均有真实 HTTP + 隔离构建 + 原生渲染断言。
- **音频对照**（48 kHz/mono/1.0 s，`work/m3-05/audio-metrics.json`）：第 2 轮中段能量 +23%、
  0.45–0.95 s +29%；第 3 轮峰值 −13%、RMS −7%；第 4 轮 RMS +7%、中段 +27%、尾段 +56%；
  候选两次渲染一致、应用后工程渲染与候选一致；均非静音/削波。
- **浏览器**（独立端口 25407、独立会话目录、1920×1080）：`iterative-editing` **7/7**（0 控制台/
  0 网络错误，6 张截图）、`sound-planning` **11/11**、`agent-draft` **13/13**。

| 套件 | 结果 |
| --- | --- |
| `tests/iterative-edit`（新） | 74 通过 / 0 失败 |
| `tests/sound-plan` | 131 通过 |
| `tests/programming` | 25 通过 |
| `tests/project-history` | 67 通过 |
| `tests/script-execution` | 19 通过 |
| `tests/agent-history` | 86 运行 / 85 通过 / 1 跳过 |
| `tests/agent-provider` | 76 通过 |
| `tests/python-core` | 357 通过 |
| `tests/python-sdk` | 161 通过 |
| `tests/anae-api` | 92 通过 |
| Python 合计 | **1088 运行，1087 通过，1 跳过** |
| `npm test`（Node/TS） | 862 通过 / 0 失败（新增 6 项） |
| `npm run build` | 通过 |
| `git diff --check` | 干净 |

证据：`work/m3-05/`（`browser-final/` 7/7 + 6 张截图、`reg-sound-planning2/`、`reg-agent-draft2/`、
`audio-metrics.json`、`measure_audio.py`、`logs/` 全量日志）。未验证：真实模型与听评、新前端联调；
未启动 M3-06。
2026-12-18 · M3-05S 修复 Windows icacls 本地编码在 UTF-8 模式下造成的草稿启动异常。改为按字节匹配完整 SID。执行测试 22 项通过，模拟模型配合原生引擎完成建图与听评回归。

2026-12-18 · M3-05S 两次实际失败计划回放。原计划把多个源接入同一输入，自动修正与计划一致性检查冲突。现对可明确转换的一次性声音计划插入独立混音器，为定时噪声安排分离的开关事件，使用现有 plan_operations 生成操作并走宿主校验和隔离构建。两份恢复工程分别为 21 节点 22 连线、23 节点 24 连线。重开后 WAV 逐字节一致，SHA-256 前缀 37e62bde119f4e、36956f6207f1b7。计划为原始模型结果，后续听评使用测试替身。规划 164、编程 25、局部编辑 109 项通过。未据此推断总体成功率或听感。

2026-12-19 · M3-05S 本地混合实验。将 services/anae-api、packages/anae-core/python 和 work/m3-05s/research/_pydeps 加到 PYTHONPATH，用 .venv/Scripts/python -B scripts/sample-mix-lab.py 复现。4 个本地 PD 候选选出水流、机械和包装纸片段。逐层静音均改变输出，峰值 0.353，SDK 重开和 Studio API 渲染一致。来源在 work/m3-05s/mix/sources.json。角色和包络由实验脚本指定，尚未接入在线规划，未做听感验收。

2026-12-19 · M3-05S 自动选材离线实验已替代四条固定编号。根据本地 45 条来源记录筛出 23 份录音，20 条许可条件不匹配，两条超过 10 MiB。23 份产生 17,722 个重叠窗口。沿用上一节环境，python scripts/sample_intake.py --fetch 可选下载，scripts/sample-mix-lab.py 离线联合选材并按静音差值压低过强声层。work/m3-05s/auto-mix 下有筛选报告、来源、工程及 WAV。两次渲染、保存重开、Studio HTTP 音频相同，sound-plan 170 项通过。仍依赖本地研究表和缓存，尚未接入聊天规划或听感验收。

2026-12-20 · M3-05S。Studio 异步创作草稿接入本地录音。模型可逐层提出听觉目标，宿主联合选材、裁切、变速和绑定。浏览器使用模拟模型，已验证纯合成、纯采样和混合工程的试听、应用和保存。未调用付费模型，真实模型的自主决策与听感待验。见 [任务记录](development/tasks/m3-05s-sound-design.md)。

2026-12-20 · M3-05S。Studio 草稿按计划时长试听，A/B 定位改动窗口，变速选材按频谱估计评分，混音器输入可独立测量。异步草稿共享调用预算。模拟模型浏览器验证 12、6、1.4 秒。未验证真实模型音质。详见[首批记录](development/tasks/m3-05s-sound-design.md)。

2026-12-23 · M3-05S。异步新建采样草稿最多在本地比较三份混音。对照只换一个录音来源，用计划中的峰值、上升时间及选材误差筛选。模拟模型和真实 Studio 已验证换源、保留首选和纯合成路径。没有新增模型请求。听感和真实模型决策仍待验证。详见[任务卡](development/tasks/m3-05s-sound-design.md)。

2026-12-24 · M3-05S。采样换源按时间顺序逐一匹配活动段，避免同一段持续声音重复匹配多个分离动作。新增回归先复现误选，修复后 unittest discover -s tests/sound-plan 共 193 项通过。仅保护测得的活动间隔，不推断语义动作。

2026-12-25 · M3-05S。纯合成自动修订在请求 A/B 复听前检查分离的活动区间，与采样换源共用判定。两段 100 ms 声音相隔 200 ms，合并或漏掉后一段会被拒绝，提前 10 ms 可通过。unittest discover -s tests/sound-plan 全部 194 项通过。未调用真实模型。

2026-12-27 · M3-05S。合成草稿自动修订被拦截时，听音反馈区分测量失败、静音、满幅风险和声音活动丢失。SoundPlan 本地测试 195 项通过，未调用付费模型。
