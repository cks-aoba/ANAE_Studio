# ANAE Studio 文件导航

[当前状态](STATUS.md) · [路线](ROADMAP.md) · [按编号找任务](development/tasks/README.md) · [架构](ARCHITECTURE.md) · [版本](versioning.md)

## 从需求找到代码

| 需要改什么 | 目录与入口 | 对应验证 |
| --- | --- | --- |
| Studio 画布、面板与状态 | [前端](../apps/anae-editor/src/) 的 migration/migration.ts 挂载 studio/StudioShell.vue。状态在 studio/store，画布在 canvas，面板在 panels，SDK 网页文档在 docs。 | tests/anae-editor、scripts/browser-verify.mjs |
| HTTP 类型与请求 | [anae-api-client](../packages/anae-api-client/src/) | tests/anae-editor，核对 [HTTP 契约](contracts/anae-http-api.md) |
| 会话、修订、保存、渲染 | [FastAPI](../services/anae-api/app.py) | tests/anae-api |
| Python 作者接口和代码视图 | [anae](../packages/anae-core/python/anae/) | tests/python-sdk、examples/python-sdk |
| SDK 会话和模块目录 | [anae_sdk](../packages/anae-core/python/anae_sdk/) | scripts/verify-dual-entry.py |
| 图校验、事务和执行计划 | [anae_core](../packages/anae-core/python/anae_core/) | tests/python-core |
| DSP、宿主接口与构建 | [native-engine](../packages/native-engine/) 的 src、include、build.ps1、selfcheck.ps1 | 本机原生自检及 SDK 渲染 |
| 公共协议和图表示 | [文档与 Schema](contracts/)、packages/contracts、packages/soundgraph、packages/plugin-sdk | tests/contracts、包内测试 |
| Agent 脚本执行与隔离（M3-03） | [sandbox.py](../services/anae-api/anae_agent/sandbox.py)、[execution.py](../services/anae-api/anae_agent/execution.py)、[runner](../services/anae-api/anae_agent/execution_runner.py)、[时间线](../apps/anae-editor/src/studio/agent/draft-timeline.ts) | tests/script-execution、tests/project-history、浏览器 agent-draft；契约见 docs/contracts/agent-script-execution.md |
| 声音设计计划（M3-04 / 04a） | 契约校验与映射 [soundplan.py](../services/anae-api/anae_agent/soundplan.py)、Skill 与提示词 [planning.py](../services/anae-api/anae_agent/planning.py)、管线 [app.py 的 `_plan_stage`](../services/anae-api/app.py)、计划卡 [AgentSoundPlanCard.vue](../apps/anae-editor/src/panels/AgentSoundPlanCard.vue)、类型 [sound-plan.ts](../packages/anae-api-client/src/sound-plan.ts)、确定性服务端回答 [mock_tasks.py](../services/anae-api/anae_agent/mock_tasks.py) | tests/sound-plan、tests/project-history、浏览器 sound-planning；契约见 docs/contracts/sound-plan.md，决策见 docs/adr/0013-sound-plan-driven-authoring.md。映射核对（模块/参数/包络/连线端点/输出/音频通路）与历史 Schema 一致性由 tests/sound-plan/test_mapping_verification.py 与 test_history_schema.py 固化 |
| 多轮局部编辑（M3-05 / M3-05a） | 编辑计划与范围核对/指代解析 [editplan.py](../services/anae-api/anae_agent/editplan.py)、阶段参数解析 [model_params.py](../services/anae-api/anae_agent/model_params.py)、提示词 [planning.py](../services/anae-api/anae_agent/planning.py)、管线/历史代际/编辑记录 [app.py](../services/anae-api/app.py)、历史合并 [history.py](../services/anae-api/anae_agent/history.py)、新前端编辑卡与 A/B 试听 [AgentDraftCard.vue](../apps/anae-editor/src/panels/AgentDraftCard.vue)、状态 [useAgentChat.ts](../apps/anae-editor/src/studio/agent/useAgentChat.ts)、阶段 [draft-timeline.ts](../apps/anae-editor/src/studio/agent/draft-timeline.ts)、契约 [sound-edit-plan.md](contracts/sound-edit-plan.md)、类型 [edit-plan.ts](../packages/anae-api-client/src/edit-plan.ts)、交接 [m3-05-frontend-handoff.md](development/m3-05-frontend-handoff.md)；测试 tests/iterative-edit（100 项）、tests/anae-editor/iterative-edit-contract.test.ts、浏览器 `iterative-editing`（22 项功能）；决策见 ADR 0014，报告 [m3-05a-integration.md](development/m3-05a-integration.md) |
| 模型 Provider、BYOK 与 Agent 对话（M3-01） | [后端](services/anae-api/anae_agent/)、[路由](services/anae-api/app.py)、[Studio 状态](apps/anae-editor/src/studio/agent/)、[聊天面板](apps/anae-editor/src/panels/AgentRightPanel.vue)、[模型设置](apps/anae-editor/src/panels/ModelSettingsPanel.vue)、[Client](packages/anae-api-client/src/) | tests/agent-provider、tests/anae-editor/agent-*.test.ts、`browser-verify.mjs --scenario agent`；合同见 docs/contracts/agent-model-provider.md 与 agent-execution-events.md |
| Agent 历史原型（superseded） | packages/agent-client、packages/agent-tools、services/agent-runtime、services/api、apps/anae-editor/src/pilot-agent.ts | tests/agent、服务内测试和 benchmarks/clap。不再接产品入口，保留回归参考。 |
| 旧 TypeScript 与浏览器参考 | packages/anae-core/src、packages/sdk、packages/renderer-webaudio、旧 App.vue | 对照和历史回归。当前首页使用 StudioShell。 |
| 自动化、样例、交付 | [scripts](../scripts/)、[examples](../examples/)、[tests](../tests/)、.github/workflows | [开发指南](../CONTRIBUTING.md) |

## 存放规则

- 正式源码、测试、固定夹具和复跑脚本进 Git。报告写入 docs/development，任务卡放入 docs/development/tasks/plan。
- 每轮日志、截图、临时工程和临时安装目录放在 work/任务号/运行号 下。复验后只留结论、关键证据和生成方法。测试使用隔离会话与临时浏览器配置。
- 本地依赖放在 .venv、node_modules 和 .migration-local。dist 为构建输出。work/m2-5-native-engine/build 目前提供本机 DLL，清理前确认可重建。
- 不提交密钥、私有素材、个人规则、模型缓存或恢复目录。清理前核对 Git 跟踪、链接目标和仍在运行的进程。不得整体删除 work。
