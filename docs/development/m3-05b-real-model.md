# M3-05b · 真实模型生成与错误反馈交付报告

2026-12-15 · 分支 `feat/m3-05-iterative-editing`（基线 `9345945`；未提交、未推送、未切换分支、未触碰 5199 与 `work/tl-05*`；未启动 M3-06）。真实调用分两段，均按用户明确授权、只读复制设置、隔离服务/会话执行，未输出、记录或提交明文 Key / 请求头 / 隐藏推理 / 私人历史：

1. **Qwen（根因复现）**：Studio 原配置 `profile-c115a18fcf` / OMNI / `qwen-beijing` / `qwen3.8-omni-flash`。用户告知额度耗尽后立即停止，此后未再调用 Qwen。
2. **DeepSeek（完整验收）**：用户在 Studio「模型设置」新增 `profile-7b6e1fd7bf` / Deepseek / `preset=deepseek` / `baseUrl=https://api.deepseek.com/v1` / `modelId=deepseek-flash`（缓存 DPAPI Key），设置副本为 `work/m3-05b/settings-deepseek.json`。真实创建、一次局部修改、第二次连续修改、保存重开、非预设需求与真实浏览器场景全部完成。

## 1. 一句话结论

Qwen 的真实失败由「混合推理模型默认开启思考 + `max_tokens` 不限制思考链 + 等待响应超时误报 `CONNECT_TIMEOUT` + 计划提示词缺少精确字段表/范围/工程 layer 规则 + 前端进度卡 flex 压缩/取消遮挡/重复报错」叠加造成。修复后，把同一套 Provider/校验/隔离执行/原生渲染/Studio 用于用户缓存好的 DeepSeek，完成了 **HTTP 与真实浏览器** 全链路：创建（计划→草稿→试听→应用）、保存重开、一次局部修改、第二次连续修改、非预设需求；最终 HTTP 验收 9 次请求（3 路由 + 6 模型调用）共 42,817 tokens，6 次模型调用全部 `finish_reason=stop`、`reasoningChars=0`，产物音频非静音、无削波、带衰减/上扬；真实浏览器 4/4 功能检查通过。真实模型仍显示首次计划偶尔触发一次修复（Qwen/DeepSeek 都出现过），因此保留有限修复与明确错误反馈，不声称模型一次通过率 100%。

## 2. 根因

### 2.1 Qwen 侧（有直接证据）

1. **默认思考开启 + 输出截断**：原配置 `options` 全空；`qwen3.8-omni-flash` 默认开启思考。计划首轮 194,483 ms、`finish_reason=length`、`content` 12,162 字符截断、`reasoning_len=22,372`。Qwen 文档说明 `max_tokens` 限制最终答案而不限制思考链。参考（2026-12-15 查阅）：[Qwen 深度思考](https://docs.qwencloud.com/developer-guides/text-generation/thinking)、[流式输出](https://docs.qwencloud.com/developer-guides/run-and-scaling/streaming)、[OpenAI 兼容 API](https://platform.qianwenai.com/docs/api-reference/chat/openai-responses)。
2. **超时被误报**：等待响应超时旧代码抛 `CONNECT_TIMEOUT`（「连接模型服务超时」）；真实 Studio 在 90,109 ms 失败为 `CONNECT_TIMEOUT`，且没有 `plan.failed`，UI 无法按响应超时/计划失败解释。
3. **提示词缺少宿主契约**：模型自造 `intent.type`、`controlMappingNotes`、`validationChecklist`、`amplitudeEnvelope`、`id`、`implementation`、`pitchRange` 等字段，写出越界参数（`decay=1.6 > 1.2`、`frequency=4800 > 2000`、`pitch.fundamentalHz=0`、`amplitude.envelope="impulsive"`），生成阶段还把**计划逻辑声层**当工程 layer（`UNKNOWN_LAYER`）。

### 2.2 DeepSeek 真实编辑/创建暴露的模型—契约缺口

1. 计划输出：`intent.assumptionsNote` 自造字段；`layers[].relations[].layerId` 指向自身或共享节点 `mix`（应为其他**逻辑声层**）；重复使用工程已有节点 id（`sine-1`），导致生成阶段 `node.add` 冲突、修复预算耗尽。
2. 编辑计划输出：`expectedChanges` 写成字符串数组（应为 `{target,before,after,reason}` 对象）；`assumptions[].value` 写成数字（契约要求字符串）；`preserve.layers` 写工程 layer `main` 或把修改目标同时写进 preserve（`EDIT_PRESERVE_CONFLICT`）；修改的共鸣器位于上游 `impact` 声层的输出路径上却未在 `sharedImpact` 声明（`EDIT_SHARED_IMPACT_UNDECLARED`）。
3. 根因：原提示词只有目标描述；编辑计划虽有共享规则，但没有从**当前工程真实连线 + 已应用计划映射**推导的跨声层路径提示；错误诊断只给文字，没有给出模型应补的 `sharedImpact` 对象；计划阶段没有拒绝「与既有节点 id 冲突」的新增节点，问题被推迟到生成修复。

### 2.3 宿主与 UI 侧（有实测复现）

1. **进度卡被 flex 压缩**：`.thinking-stream` 为纵向 flex 容器，进度卡加 `overflow:hidden` 后自动最小高度为 0，实测卡片仅 **25 px**，阶段列表被裁到卡外；取消按钮落在滚动视口外（点击中心命中 `BUTTON.history-toggle` / `DIV.thinking-stream` / `BUTTON.btn-collapse`），即 I-035 的真实来源。
2. **滚动定位与点击竞态**：M3-05b 初版自动滚动在阶段变化时重复滚动，按钮在 `elementFromPoint` 命中后、真实 `mousePressed` 前移动，取消点击落空并写入一条 `validated` 记录；最终改为任务开始时（flush post）滚动一次并在窗口缩放时重新定位。
3. **重复错误**：`draft.failed` 同时写 `draftError` 与 `agentError`；任务启动异常也同时写两者，出现错误卡 + 全局错误条重复。
4. **不可执行操作**：旧错误卡只有「重新生成」；计划失败时诊断不能当操作修复列表使用，空正文/超时也没有模型设置入口或原因解释。

## 3. 原始配置复现与 DeepSeek 接入（脱敏）

### 3.1 Qwen（根因复现）

配置：`profile-c115a18fcf`，OMNI，`kind=cloud`，`preset=qwen-beijing`，`baseUrl=https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1`，`modelId=qwen3.8-omni-flash`，`options` 全空，`protectedKey` 为 DPAPI 密文。证据在 `work/m3-05b/`（`probe_reachability.py`、`diag_provider.py`、`diag_plan_variant.py`、`repro_studio_task.py`、`diag-plan-*`、`repro-task.json`）。

| 复现 | 结果（脱敏） |
| --- | --- |
| 可达性 `Reply with OK.` | 1.95 s；`content=OK`；`finish_reason=stop`；usage 56/26；`reasoning_len=81`（默认思考开启） |
| 默认参数计划（150 s） | 超时，无结果 |
| 默认参数计划（300 s） | **194,483 ms**；`finish_reason=length`；usage 4105/11137/15242；content 12,162 字符截断；reasoning 22,372 字符；解析失败 |
| 思考关闭 `off` | 28,172 ms；`stop`；content 3,620；output 1,352；reasoning 0；JSON 非法（`Expecting ',' delimiter`） |
| 思考关闭 + JSON 模式 `off-json` | 33,187 ms；`stop`；content 5,940；output 1,716；reasoning 0；JSON 可解析但宿主校验失败 |
| 修复前真实 Studio 任务 | 路由成功（6.2 s）；计划 **90,109 ms** 后 `draft.failed / CONNECT_TIMEOUT`；无 `plan.failed`/`plan.created`/`draft.created` |

### 3.2 DeepSeek（完整验收）

用户保存后复核设置：新增 profile `profile-7b6e1fd7bf`（名称 Deepseek、`kind=cloud`、`preset=deepseek`、`baseUrl=https://api.deepseek.com/v1`、`modelId=deepseek-flash`、`options` 全空、`protectedKey` 为 DPAPI 密文），activeProfileId 已切到该 profile。`work/m3-05b/settings-deepseek.json` 仅作副本；原文件未改写。微探针（`work/m3-05b/probe_deepseek.py`，生产 `AgentService.generate_once`，stage=plan）：

- 234 ms；content `{"ok": true}`（12 字符）；`finish_reason=stop`；`reasoningChars=0`；usage 44/5/49；`params`: `thinking=false, jsonMode=true, maxTokens=4096, timeoutMs=180000`。证明 `deepseek-flash` 接受 `thinking: {type:"disabled"}` 与 `response_format: {"type":"json_object"}`。

## 4. 修复前后脱敏对照

| 维度 | 修复前 | 修复后（真实 DeepSeek 最终运行） |
| --- | --- | --- |
| 结构化阶段思考 | Qwen 未发送/默认开启；reasoning 22,372 字符 | 默认 `thinking=false`（Qwen 发 `enable_thinking=false`；DeepSeek 发 `thinking:{type:"disabled"}`）；`reasoningChars=0`；用户显式开启时覆盖并放大预算 |
| JSON 输出 | 未请求 `response_format`；JSON 非法/自造字段 | 文档化 preset（openai/qwen/qwen-beijing/deepseek）发送 `response_format={"type":"json_object"}`；`jsonMode=true`；DeepSeek 全部模型调用 `finish_reason=stop` |
| 阶段预算/超时 | plan 4096 / 90 s；等待响应误报 `CONNECT_TIMEOUT` | plan 4096 / 180 s；plan-repair 6000 / 180 s；edit-plan 3000 / 120 s；plan-repair（编辑计划修复复用）6000 / 180 s；generate 6000 / 240 s；等待响应 `READ_TIMEOUT` |
| 计划提示词 | 只有目标描述 | 精确字段表 + 合法示例 + 数值/枚举/relations 约束 + 动态目录范围摘要 + 既有节点 id 冲突规则（`nodes` 只能新增，禁复用 `sine-1` 等） |
| 编辑计划提示词 | 有共享规则但无路径事实 | 宿主按真实连线与已应用计划计算「共享影响提示」，列出每个跨声层节点与 `affectsLayerIds`；明确 preserve 只能写逻辑声层、不能与 targets 重叠；`expectedChanges` 对象数组、`assumptions[].value` 字符串 |
| 计划/编辑计划修复 | 无计划修复；编辑计划一次失败即终止 | 各最多 **1 次**自动修复（计划预算 2 次调用）；诊断含字段路径；`EDIT_SHARED_IMPACT_UNDECLARED` 的诊断直接给出应补的 `sharedImpact` 对象（nodeId/effect/affectsLayerIds/reason）；锁定/保留/版本等非修复项不交回模型重试 |
| 计划节点冲突 | 生成阶段才报 `节点 id 已存在`，预算耗尽 | `validate_plan` 新增可修复 `PLAN_NODE_ID_CONFLICT`；生成提示词列出既有节点 id 并禁止再 `node.add` |
| 生成 layer | 逻辑声层当工程 layer → `UNKNOWN_LAYER` | 生成提示词附工程真实 layer id 与既有节点 id；`node.add.layerId` 只能取工程 layer |
| 模型空正文 | 空字符串/`INVALID_RESPONSE`；无明确 UI | `EMPTY_CONTENT`（502，可重试，脱敏 detail）；计划阶段空正文也获一次修复 |
| 进度面板 | 卡片 25 px；阶段竖排；取消在室口外/被遮挡 | `flex:0 0 auto`、网格行 + 第二行统计、`overflow-wrap:anywhere`；任务开始滚动一次 + resize 重定位；取消按钮真实命中 |
| 错误展示 | 错误卡 + 全局条重复；单一按钮 | 单一错误入口；按原因给标题/解释/操作（重试、模型设置、详情）；计划错误不冒充「修正并重新生成」；详情含错误码、阶段、脱敏 detail、宿主诊断 |
| 事件 | 计划失败无 `plan.failed`、无修复事件、无 finish/推理计数 | 新增 `plan.repair.started/repaired/failed`、`edit.plan.repair.started/repaired`；`model.completed` 增 `finishReason`、`reasoningChars`（仅计数） |

## 5. 实际 token / thinking / finish_reason / 正文 / 耗时

### 5.1 Qwen 单变量诊断（根因证据）

| 变体 | 延迟 | finish_reason | content | reasoning | usage in/out/total | 宿主结果 |
| --- | --- | --- | --- | --- | --- | --- |
| 默认 | 194,483 ms | `length` | 12,162 字符（截断） | 22,372 字符 | 4,105 / 11,137 / 15,242 | JSON 不可解析 |
| `off` | 28,172 ms | `stop` | 3,620 字符 | 0 | 未完整记录 | JSON 非法 |
| `off-json` | 33,187 ms | `stop` | 5,940 字符 | 0 | output 1,716 | JSON 可解析，宿主校验失败 |

### 5.2 DeepSeek 最终 HTTP 验收（主证据：`work/m3-05b/real/20261215-164827/`）

| # | 场景/调用 | 延迟 | finish_reason | reasoningChars | input | output | total |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 创建·路由 | 734 ms | `stop` | 0 | 786 | 91 | 877 |
| 2 | 创建·`plan`（首轮通过） | 7,281 ms | `stop` | 0 | 6,258 | 1,492 | 7,750 |
| 3 | 创建·`generate`（首轮通过） | 1,515 ms | `stop` | 0 | 5,616 | 678 | 6,294 |
| 4 | 编辑·路由 | 890 ms | `stop` | 0 | 1,053 | 114 | 1,167 |
| 5 | 编辑·`edit-plan`（首轮通过，含 sharedImpact） | 2,250 ms | `stop` | 0 | 6,522 | 777 | 7,299 |
| 6 | 编辑·`generate` | 811 ms | `stop` | 0 | 4,848 | 79 | 4,927 |
| 7 | 非预设·路由 | 468 ms | `stop` | 0 | 791 | 55 | 846 |
| 8 | 非预设·`plan`（首轮通过） | 3,079 ms | `stop` | 0 | 6,263 | 1,176 | 7,439 |
| 9 | 非预设·`generate` | 1,937 ms | `stop` | 0 | 5,491 | 727 | 6,218 |
| 合计 | 9 次请求（3 路由 + 6 模型） | 模型 21,448 ms + 路由 2,092 ms = **23,540 ms** | 全部 `stop` | 0 | **37,628** | **5,189** | **42,817** |

- 计划阶段 `model.params`（创建）：`stage=plan, maxTokens=4096, temperature=0.2, thinking=false, jsonMode=true, timeoutMs=180000, maxTokensSource=default, thinkingSource=default, timeoutSource=default`。
- 生成正文：创建 14 个操作、可读代码 1,110 字符；编辑 2 个操作、代码 1,121 字符；非预设 14 个操作、代码 1,033 字符。
- 另有 `tests/real-model/test_configured_provider.py` opt-in 真实测试（create/edit/nonpreset，6 次模型调用，39,804 tokens；证据 `work/m3-05b/real-model-test/20261215-164936/`）通过；真实浏览器 4 项场景通过（其模型调用由浏览器直接发起，usage 未单独汇总）。第二次连续编辑（`work/m3-05b/real/20261215-165100-edit/`）2 次模型调用 6,343 + 4,542 = 10,885 tokens，`finish_reason=stop`。
- 成本：以上为 Provider 返回的 usage 计数；未取得账单金额。真实调用次数未精确汇总：Qwen 根因复现阶段约 24 次；DeepSeek 另有调试轮次、最终 HTTP、opt-in、真实浏览器与第二轮编辑（浏览器侧 usage 未单独汇总；部分超时调用 usage 不可得）。

## 6. 修改文件

服务端：

- `services/anae-api/anae_agent/model_params.py`：结构化阶段默认思考关/JSON 模式/超时；用户显式思考覆盖与放大预算；`thinking`/`thinkingSource`/`timeoutMs`/`timeoutSource`/`jsonMode`；`default-thinking`。
- `services/anae-api/anae_agent/providers/{openai_compatible,registry}.py`：JSON 模式仅文档 preset；`READ_TIMEOUT` 带秒数；`EMPTY_CONTENT`/`INVALID_RESPONSE` 脱敏分类；内容数组拼接；按阶段超时创建 Provider。
- `services/anae-api/anae_agent/service.py`：`generate_once` 按阶段解析并发送真实思考/JSON/超时；返回 `finishReason`/`reasoningChars`。
- `services/anae-api/anae_agent/{errors,programming}.py`：`EMPTY_CONTENT`（502 可重试）；`detail` 脱敏事实。
- `services/anae-api/anae_agent/planning.py`：`PLAN_MODEL_SCHEMA`/示例/范围约束/目录摘要/relations 与既有节点规则；`build_plan_repair_prompt`；`EDIT_PLAN_MODEL_SCHEMA`/示例/preserve 规则；`shared_impact_requirements` 与 `_shared_impact_hint`（按真实连线与已应用映射）；`build_edit_plan_repair_prompt`；生成提示词工程 layer id 与既有节点 id 列表。
- `services/anae-api/anae_agent/soundplan.py`：新增可修复 `PLAN_NODE_ID_CONFLICT`（计划 nodes/sharedNodes 不得复用当前工程已有节点 id）。
- `services/anae-api/app.py`：计划 Provider 错误 → `plan.failed`；计划解析/校验/空正文 → 1 次修复；编辑计划解析/校验/共享影响预检 → 1 次修复（锁定/保留等非修复项不重试）；`EDIT_SHARED_IMPACT_UNDECLARED` 诊断给出精确应补对象；编辑计划 Provider 错误 → `edit.plan.failed`；`model.completed` 增 `finishReason`/`reasoningChars`；错误状态映射。

前端：

- `apps/anae-editor/src/studio/agent/useAgentChat.ts`：`draftError` 结构化（`code/stage/detail/retryable`）；草稿失败只写单一入口。
- `apps/anae-editor/src/studio/agent/draft-timeline.ts`：`context.prepared` 合并统计；`plan.repair.*`、`edit.plan.repair.*` 真实事件驱动；尝试次数/耗时/诊断详情（上限 3 行）。
- `apps/anae-editor/src/panels/AgentRightPanel.vue`：进度卡网格布局与 flex 修复；任务开始/缩放时滚动定位；单一错误卡按原因操作；详情折叠。
- `apps/anae-editor/src/i18n/{zh-CN,zh-TW,en-US,ja-JP}.ts`：错误标题/解释/重试/模型设置/详情等 17 个 key。
- `packages/anae-api-client/src/edit-plan.ts`：`ModelTaskParams` 加性字段。

契约/文档：

- `docs/contracts/sound-plan.v1.schema.json`、`sound-edit-plan.v1.schema.json`：`model.params` 新字段；`maxTokensSource` 增加 `default-thinking`。
- `docs/contracts/{agent-model-provider,agent-execution-events,sound-plan,sound-edit-plan,anae-http-api}.md`：结构化阶段策略、JSON 模式、`EMPTY_CONTENT`/`READ_TIMEOUT`、`plan.repair.*`、`edit.plan.repair.*`、字段表/范围/共享提示与精确诊断、真实证据边界。

测试/脚本：

- 新增 `tests/agent-provider/test_structured_responses.py` 6 项：仅推理、长度截断、null 内容、内容数组、JSON 模式 preset 边界、思考开关请求体。
- 新增 `tests/iterative-edit/test_plan_repair.py` 3 项：非法计划一次修复、空正文一次修复、预算耗尽不写工程。
- 新增 `tests/real-model/test_configured_provider.py`：默认跳过的缓存配置真实验收入口（create/edit/nonpreset），已用 DeepSeek 实跑通过。
- 扩展 `test_model_parameters.py`（10 项）、`test_edit_pipeline.py`（编辑计划 schema 修复、共享影响精确修复、空正文 Provider 失败等）、`test_planning_pipeline.py`（计划修复预算）、`test_sound_contract.py`（字段表/范围/relations/节点冲突/生成既有 id/共享提示）、`tests/anae-editor/draft-timeline.test.ts`（计划/编辑计划修复事件）。
- `scripts/browser-verify.mjs`：M3-05b 三项新检查（进度布局/真实取消命中、单一错误与重试、缩放）；**新增 opt-in `real-model` 场景**（`ANAE_BROWSER_REAL_MODEL=1`，不启动 fake provider，拒绝 Qwen profile，真实创建/编辑/保存重开/非预设）；`agent-draft` 的 apply 点击改为滚动+命中测试；离线字体快速失败；真实场景失败诊断。
- `work/m3-05b/`（git 忽略）：`real_acceptance.py`、`deepseek_edit_only.py`、`probe_deepseek.py`、`settings-deepseek.json`、各次证据与日志。

## 7. 真实金属 SoundGraph

### 7.1 创建（DeepSeek 最终 HTTP 运行）

计划 `plan-734f6ad5a7f44950`：`oneshot`，3 个逻辑声层 `impact` / `metal-high` / `metal-low`，3 个计划节点 + 3 个共享节点。应用后工程图（`sceneA-graph.json`）：

| 节点 | 模块 | 关键参数 |
| --- | --- | --- |
| `mix` | `anae.mixer` | `inputs=3` |
| `room` | `anae.reverb` | `tailSeconds=0.6`, `wet=0.12` |
| `limiter` | `anae.limiter` | 默认 |
| `impact-burst` | `anae.noise-burst` | `duration=0.012` |
| `metal-high-res` | `anae.modal-resonator` | `frequency=1900`, `decay=0.6`, `gain=0.45` |
| `metal-low-res` | `anae.modal-resonator` | `frequency=620`, `decay=0.8`, `gain=0.35` |

7 条连线：`impact-burst→metal-high-res`、`impact-burst→metal-low-res`、`impact-burst→mix(in3)`、`metal-high-res→mix`、`metal-low-res→mix(in2)`、`mix→room`、`room→limiter`；输出 `{nodeId:"limiter", portId:"audioOut"}`。音频（候选试听与原生渲染一致）：48 kHz 单声道 16-bit 57,600 帧（1.2 s）；峰值 2,698（−21.69 dBFS）；RMS 253.06；前段（5%–25%）387.70；后段（50%–100%）1.32；非静音、无削波、尾部衰减。

### 7.2 局部编辑（真实）

编辑计划 targets：`metal-high-res.decay` 0.6→0.9、`metal-low-res.decay` 0.8→1.1；`sharedImpact` 声明两节点 `effect=modifies`，`affectsLayerIds=["impact","metal-high"]` / `["impact","metal-low"]`；preserve 保留瞬态、mix、room、limiter 等。编辑差异仅 2 个参数：节点数 6→6、连线不变、输出不变、源码/范围核对 `passed`（preserve 20 项通过）；音频：峰值 2,698→2,622，RMS 253.06→269.59，前段 387.70→454.39，尾部 1.32→**6.24**（衰减延长）。A/B 试听 base/candidate 指标与编辑前/候选一致；应用 revision 2；编辑记录 `applied`。

### 7.3 第二次连续编辑（真实，浏览器保存工程上）

在真实浏览器保存并重开的工程（7 节点，含默认 `sine-1`）上执行「再把高频金属共鸣的音量稍微降低一点，其他保持不变。」：编辑计划 targets `metal-high-res.gain` 0.45→0.4，1 个操作；差异仅 `metal-high-res.gain`；节点 7→7、连线不变、输出不变；scope passed；音频峰值 2,700→2,667、RMS 262.35→259.97；编辑记录累计 2 条均为 `applied`。证据：`work/m3-05b/real/20261215-165100-edit/`。

### 7.4 非预设需求（真实）

指令：「制作一个短促、柔和、有轻微上扬音高的科幻界面确认音，避免尖锐刺耳。」计划 `designType=oneshot`、时长 0.45 s、`pitchMotion=rising`、`pitchRangeSemitones=2`；`tone` 层：`tone-osc`（`anae.triangle`，基频 520 Hz，**频率包络 520→585 Hz**，0.12 s 起）、`tone-lp`（`anae.lowpass` 3,200 Hz / −6 dB）、`tone-gain`（`anae.gain` 0.55，增益包络 0→0.55→0.32→0.18→0）；共享 `mix`/`room`/`out-lim`。生成 14 个操作、代码 1,033 字符；应用后 6 节点/输出 `out-lim`；原生渲染 48 kHz 1.2 s、峰值 15,608（−6.44 dBFS）、RMS 3,121.05、前段 6,075.3、尾部 1.83，非静音/无削波；**没有**关键词分支、固定图或模板，所有节点/参数来自真实目录与模型。证据：`sceneC-*`。

## 8. Python 代码与音频路径

主证据目录：`work/m3-05b/real/20261215-164827/`。

- 代码：`sceneA-code.py`（1,110 字符 / 14 操作）、`sceneB-code.py`（1,121 字符 / 2 操作）、`sceneC-code.py`（1,033 字符 / 14 操作）。
- 计划/草稿/图/事件：`sceneA-plan.json`、`sceneA-draft.json`、`sceneA-graph.json`、`sceneA-events.json`、`sceneB-*`、`sceneC-*`；保存/重开证据：`sceneA.soundgraph`、`sceneA.history.json`。
- 音频：`sceneA-preview-candidate.wav`、`sceneA-render.wav`（2,698 峰值）；`sceneB-preview-base.wav`、`sceneB-preview-candidate.wav`、`sceneB-render-after.wav`（尾部 6.24）；`sceneC-preview.wav`、`sceneC-render.wav`（峰值 15,608）。全部 48 kHz 单声道 16-bit 1.2 s。
- 真实浏览器证据：`work/m3-05b/real-browser5/`（`results-ui.json`、`fixtures/shots/real-01..04*.png`）；真实编辑第二轮：`work/m3-05b/real/20261215-165100-edit/`；opt-in 测试：`work/m3-05b/real-model-test/20261215-164936/`。
- 生成代码开头（真实输出）：

```python
with project.edit() as graph:
    mix = graph.add('mixer', id='mix', inputs=3)
    room = graph.add('reverb', id='room', tailSeconds=0.6, wet=0.12)
    limiter = graph.add('limiter', id='limiter')
    impact_burst = graph.add('noise.burst', id='impact-burst', duration=0.012)
    metal_high_res = graph.add('modal-resonator', id='metal-high-res', frequency=1900, gain=0.45)
    metal_low_res = graph.add('modal-resonator', id='metal-low-res', frequency=620, decay=0.8, gain=0.35)
    graph.connect(impact_burst, metal_high_res, id='wire-impact-high')
    ...
    graph.output(limiter)
```

## 9. 多轮编辑

- **真实**：创建（第 1 轮）→ 同对话局部编辑（第 2 轮：延长双模态共鸣 decay，sharedImpact 已声明）→ 保存、重开、编辑记录与计划恢复 → 第二次连续编辑（第 3 轮：降低高频共鸣 gain，0.45→0.4，累计 2 条 `applied` 编辑记录）。第一轮编辑在真实浏览器（`m3-05b.real-edit-ui`）与 HTTP（`sceneB`）均完成；第二轮连续编辑在真实浏览器保存工程上完成（`20261215-165100-edit`）。
- 修复过程中真实模型曾出现并已修复的编辑计划问题：`expectedChanges` 字符串数组、`assumptions[].value` 数字、`preserve` 写工程层 `main`/与目标冲突、跨声层 `sharedImpact` 漏声明；最终运行均首轮通过；确定性测试覆盖这些修复场景。
- **确定性**：`tests/iterative-edit` 108 项通过（含 4 轮连续编辑、手改、歧义澄清、锁冲突、409、取消、保存重开、范围/保留/共享/锁、编辑计划修复预算）；浏览器 `iterative-editing` 22/22 功能检查通过（30 张截图）。

## 10. 非预设需求

- **真实 HTTP**：见 §7.4；`sceneC` 通过（计划、生成、应用、渲染非静音/无削波、上扬包络）。
- **真实浏览器**：`m3-05b.real-nonpreset-ui` 通过；新建工程上真实生成「短促、柔和、有轻微上扬音高的科幻界面确认音」→ 草稿代码/试听/应用；摘要「按计划建立柔和上扬确认音：新增 tone-sine、tone-lowpass、tone-gain，连接并设置频率与增益包络，输出到 tone-gain」；4 节点；原生渲染 57,600 帧 @ 48 kHz，峰值 18,374、RMS 4,824.5，非静音/无削波。
- 过程中发现：浏览器新工程含默认 `sine-1`，真实模型曾计划新增同名节点导致生成修复耗尽；通过既有节点 id 提示 + `PLAN_NODE_ID_CONFLICT` 可修复计划错误 + 生成禁止复用既有 id 解决，随后真实运行首轮通过。

## 11. 截图

- 真实浏览器（`work/m3-05b/real-browser5/fixtures/shots/`，1600×900、UI 缩放 1.25、浅色、系统字体回退）：
  - `real-01-created.png`：真实创建后的计划卡、草稿/代码/差异与已应用图；
  - `real-02-edited.png`：真实局部编辑卡、参数前后值、A/B 试听与范围核对；
  - `real-03-reopened.png`：保存重开后恢复的图/历史；
  - `real-04-nonpreset.png`：非预设确认音的草稿与应用结果。
- 确定性 M3-05b 新检查（`work/m3-05b/final2-sound-planning/fixtures/shots/`）：`m3-05b-01-progress-layout.png`、`m3-05b-02-single-error.png`、`m3-05b-02-single-error-dark.png`、`m3-05b-03-retry-recovered.png`、`m3-05b-04-scale-0_9.png`、`m3-05b-04-scale-1_5.png`。
- 既有回归截图：`work/m3-05b/final2-{agent,sound-planning,iterative-editing}/fixtures/shots/`、`final3-agent-draft/fixtures/shots/`。

## 12. 测试结果

### 12.1 Python

**默认确定性全量：13 组 1188 运行 / 1185 通过 / 3 跳过**（跳过为 `agent-history` 1 项旧跳过 + `real-model` 2 项真实入口默认跳过）：

| 套件 | 运行 | 结果 |
| --- | --- | --- |
| iterative-edit | 108 | OK（含计划修复 3 项、编辑计划修复/共享影响修复等） |
| sound-plan | 135 | OK（含节点冲突、共享影响提示、字段表/范围/relations） |
| agent-provider | 84 | OK（含 6 项响应形态/JSON 模式/空正文） |
| project-history | 67 | OK |
| anae-api | 92 | OK |
| programming | 25 | OK（非 HTTP 单测；HTTP 面在 `tests/anae-api`） |
| script-execution | 19 | OK |
| agent-history | 86 | OK（1 跳过） |
| python-core | 357 | OK |
| python-sdk | 161 | OK |
| contracts | 11 | OK |
| verification | 41 | OK |
| real-model | 2 | 默认跳过（旧真实测试 + opt-in 入口；opt-in 实跑见下） |

新增/更新断言摘要：

- `test_structured_responses.py` 6/6：仅推理→`EMPTY_CONTENT` 且不泄漏推理文本、空正文+length→`EMPTY_CONTENT`、null+stop→`INVALID_RESPONSE`、内容数组拼接、JSON 模式仅文档 preset、思考开关进入 Qwen 请求体。
- `test_plan_repair.py` 3/3：非法计划一次修复、空正文一次修复、预算耗尽不写工程（恰好 2 次计划调用）。
- `test_edit_pipeline.py` 新增/更新：编辑计划 schema 修复（expectedChanges/assumptions）、共享影响精确修复（诊断要求逐条对象 + 修复后范围核对通过）、空正文 Provider 失败、锁测试保持非修复；108 项全绿。
- `test_model_parameters.py` 10/10：阶段默认、显式思考放大预算/超时、profile 上限、真实请求体 `enable_thinking=false`/`response_format`。
- `test_sound_contract.py`：`PLAN_NODE_ID_CONFLICT` 可修复冲突、字段表/范围/relations 规则、生成既有节点 id、共享影响提示与 `shared_impact_requirements`、编辑计划 repair prompt。
- **显式真实模型入口**：`ANAE_REAL_MODEL_ACCEPTANCE=1 ANAE_REAL_MODEL_SETTINGS=work/m3-05b/settings-deepseek.json` 运行 `tests/real-model/test_configured_provider.py` → **1/1 通过**（6 次模型调用，39,804 tokens；create + save/reopen + edit + nonpreset；证据 `work/m3-05b/real-model-test/20261215-164936/`）。默认不运行、不使用私有凭据。

### 12.2 Node / 类型 / 构建

- `npm test`：**871 / 871 通过**（新增 `edit.plan.repair` 时间线测试）。
- `npx vue-tsc --noEmit`：通过；`npm run build`：通过（318 modules）。
- `git diff --check`：干净。

### 12.3 浏览器

| 场景 | 功能检查 | 总检查（含环境项） | 截图 | 单列的预期错误 |
| --- | --- | --- | --- | --- |
| `agent` | 26 / 26 | 27 / 27 | 13 | 1 次 422（有意） |
| `agent-draft` | 12 / 12 | 13 / 13 | 7 | 1 次 404（有意） |
| `sound-planning`（含 3 项 M3-05b 检查） | 13 / 13 | 14 / 14 | 13 | 无 |
| `iterative-editing` | 22 / 22 | 23 / 23 | 30 | 1 次 409（有意） |
| **`real-model`（opt-in，真实 DeepSeek）** | **4 / 4** | 5 / 5 | 4 | 无 |

- 真实浏览器 `real-model` 4 项：`m3-05b.real-create-ui`、`m3-05b.real-edit-ui`、`m3-05b.real-save-reopen-ui`、`m3-05b.real-nonpreset-ui`；0 非预期控制台/网络错误；场景拒绝 Qwen profile 与非真实/无 Key profile，未启动 fake provider。证据：`work/m3-05b/real-browser5/`。
- 确定性 M3-05b 断言：进度卡在 1920×1080/1600×900/1366×768 位于视口内、标签宽度 >60 px 且行数 ≤2、统计在第二行、无横向溢出、取消中心 `elementFromPoint` 命中按钮并真实取消；单一错误卡（`PLAN_INVALID` + 诊断「必填」）、无 `.error-banner`、重试/模型设置/详情可用、点击重试恢复；0.9/1.5 缩放无溢出。
- 说明：`agent-draft` 的 apply 点击改为滚动到底 + 命中测试后通过（此前盲点坐标在草稿卡超出折叠区时落空，属自动化缺陷，不是产品写失败）。

## 13. 成本与未验证

- DeepSeek 最终 HTTP：9 次请求 42,817 tokens（模型 39,927 + 路由 2,890）；opt-in 真实测试：6 次模型调用 39,804 tokens；第二轮真实编辑：10,885 tokens；真实浏览器与其它调试运行另计（浏览器 usage 未单独汇总）。Qwen 复现阶段约 24 次请求，部分超时调用 usage 不可得。未取得金额账单。
- 未验证/证据边界：
  1. **Qwen 的最终完整验收**：用户告知额度耗尽后停止，未在最终提示词/编辑修复下重跑；保留的是修复前完整复现与修复后部分创建证据。
  2. **DeepSeek 真实异常样本**：429、超时、空正文/仅推理、截断、拒绝等未在真实 DeepSeek 上触发（由确定性测试覆盖协议、UI 与修复预算）；真实运行中观察到的是计划/编辑计划结构问题（已修复/有界修复）与非预设节点 id 冲突。
  3. **真实结构编辑/澄清/锁冲突**：真实完成的是参数编辑（decay、gain）；真实节点增删/连线修改、歧义澄清、锁冲突仅确定性测试覆盖（浏览器 `iterative-editing` 与 `tests/iterative-edit`）。
  4. **真实模型首次计划通过率**：最终 HTTP 运行 3/3 首轮通过、真实浏览器 3 个创建/编辑计划也完成；但更早的 DeepSeek 运行出现 `assumptionsNote`、relations 自引用/未知层、编辑计划 schema/共享影响/节点冲突等首轮失败并依赖修复或后续修正；不能声称 100% 一次通过。
  5. **人工听评**：只报告仪器指标（峰值/RMS/前段/尾部/静音/削波），未做听感评价。
  6. **更多轮次/结构调整的真实编辑**：真实完成创建 + 2 次连续参数编辑（共 3 轮，累计 2 条 applied 编辑记录）；第 3 次以上连续编辑与结构编辑由确定性 4 轮场景覆盖，未在本轮真实模型上运行。
  7. 浏览器测试环境阻止 Google Fonts 外链，截图使用系统字体回退；真实联网字体排版可能略异。

## 14. 剩余问题

1. **真实模型输出波动**：DeepSeek 仍会在首轮写出计划字段/关系/编辑记录偏差（见 §2.2）。当前通过字段表、范围摘要、共享影响提示、精确修复诊断、`PLAN_NODE_ID_CONFLICT` 与各 1 次自动修复缓解；若要求更低失败率，可考虑在真实复测后增加更短字段表或按目标裁剪目录，但不得用关键词/固定图绕过模型。
2. **修复预算语义**：计划与编辑计划各最多 2 次调用；生成修复仍为 1 次。锁定/保留/不支持版本等非修复项不交回模型；共享影响缺失可修复。若第二次仍失败，UI 给结构化错误并要求用户手动重试；记录与诊断已清晰。
3. **真实模式覆盖**：Qwen 因额度耗尽未做最终复测；真实 429/超时/空正文/取消与真实结构编辑仍建议额度恢复后补跑。真实浏览器 opt-in 场景需要 `ANAE_BROWSER_REAL_MODEL=1` 与 DeepSeek profile；默认 CI 不消耗额度。
4. **证据与环境**：DeepSeek profile 是用户配置的 `deepseek-flash`（本报告以实际配置为准，未改写模型名/端点）；settings 副本与真实日志只保存在 git 忽略的 `work/m3-05b/`，未提交任何 Key/请求头/推理文本。
5. **I-001**：`agent` 场景既有环境项按原状保留；本轮功能项 26/26 通过。
6. **应用后的状态提示残留（观察项，未修）**：真实浏览器在应用创建/编辑草稿成功后，底部偶见「已同步最新工程状态，请重试。」（`real-01-created.png`、`real-02-edited.png`）；apply 实际成功、图/历史/编辑记录正确、网络与控制台 0 错误，疑为既有 projectStore 状态文案残留，不影响本报告验收结论，建议后续单独排查。

## 15. 操作步骤（复跑）

仓库根 `D:\Intern\ANAE\sonic-kiln-starter\work\anae-integration`，PowerShell：

```powershell
$env:ANAE_NATIVE_LIBRARY = (Resolve-Path 'work\m2-5-native-engine\build\anae-native.dll').Path
$env:PYTHONPATH = "$PWD\services\anae-api;$PWD\packages\anae-core\python"
# 复制用户设置（不修改原文件、不打印 Key）：当前 active profile 需为 DeepSeek
Copy-Item "$env:LOCALAPPDATA\ANAE\agent-profiles-v1.json" work\m3-05b\settings-deepseek.json -Force
```

确定性回归（不联网）：

```powershell
foreach ($s in 'iterative-edit','sound-plan','agent-provider','project-history','anae-api','programming','script-execution','agent-history','python-core','python-sdk','contracts','verification') {
  .\.venv\Scripts\python.exe -B -m unittest discover -s "tests/$s"
}
npm test; npm run build
# 浏览器：隔离服务（假 Provider、禁用凭据保护、独立 sessions/out）
# 见 work/m3-05b/final2-*-browser.log / final3-agent-draft-browser.log
# 真实浏览器场景：隔离服务使用 settings-deepseek.json + 真实 DeepSeek profile，然后：
$env:ANAE_BROWSER_REAL_MODEL = "1"
node scripts/browser-verify.mjs --scenario real-model --base "http://127.0.0.1:25511" --sessions work\m3-05b\deepseek-browser5-sessions --out work\m3-05b\real-browser5 --shots work\m3-05b\real-browser5\fixtures\shots --width 1600 --height 900
```

真实模型显式验收（默认跳过，会消耗 DeepSeek 额度；当前 active profile 若不是 DeepSeek 会拒绝运行，避免误用 Qwen）：

```powershell
$env:ANAE_REAL_MODEL_ACCEPTANCE = "1"
$env:ANAE_REAL_MODEL_SETTINGS = "$PWD\work\m3-05b\settings-deepseek.json"
$env:ANAE_REAL_MODEL_SCENES = "create,edit,nonpreset"   # 可只用 create 控制成本
.\.venv\Scripts\python.exe -B -m unittest discover -s tests/real-model -p "test_configured_provider.py" -v
```

该测试会启动隔离服务（独立端口/会话目录、`ANAE_AGENT_DISABLE_CREDENTIAL_PROTECTION=0` 使用 DPAPI），断言真实创建→计划/修复→草稿→试听→应用→渲染、保存→历史→重开、同对话局部编辑、非预设创建；证据写入 `work/m3-05b/real-model-test/<时间戳>/`。

真实 HTTP 三段验收脚本（本次主证据）：

```powershell
# 启动隔离服务（端口 25512，ANAE_SESSIONS_DIR=work\m3-05b\deepseek7-sessions，
# ANAE_AGENT_SETTINGS_FILE=work\m3-05b\settings-deepseek.json，ANAE_NATIVE_LIBRARY，PYTHONPATH）
.\.venv\Scripts\python.exe -B work\m3-05b\real_acceptance.py http://127.0.0.1:25512
# 证据在 work\m3-05b\real\<stamp>\；第二轮连续编辑可用 deepseek_edit_only.py <base> <project> "<instruction>"
```

---

**交付状态**：Programmer 自测完成；Qwen 根因证据保留，DeepSeek 完整真实链路（HTTP + 真实浏览器 + opt-in 测试）已验证，包括创建、保存重开、一次局部修改、第二次连续修改与非预设需求；确定性回归全绿。未提交、未推送、未切换分支、未触碰 5199 与 `work/tl-05*`，未进入 M3-06；Qwen 未再调用。
