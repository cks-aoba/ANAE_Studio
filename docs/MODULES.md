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
| Agent 原型 | packages/agent-client、packages/agent-tools、services/agent-runtime、services/api | tests/agent、服务内测试和 benchmarks/clap。M3 开始时先评估复用范围。 |
| 旧 TypeScript 与浏览器参考 | packages/anae-core/src、packages/sdk、packages/renderer-webaudio、旧 App.vue | 对照和历史回归。当前首页使用 StudioShell。 |
| 自动化、样例、交付 | [scripts](../scripts/)、[examples](../examples/)、[tests](../tests/)、.github/workflows | [开发指南](../CONTRIBUTING.md) |

## 存放规则

- 正式源码、测试、固定夹具和复跑脚本进 Git。报告写入 docs/development，任务卡放入 docs/development/tasks/plan。
- 每轮日志、截图、临时工程和临时安装目录放在 work/任务号/运行号 下。复验后只留结论、关键证据和生成方法。测试使用隔离会话与临时浏览器配置。
- 本地依赖放在 .venv、node_modules 和 .migration-local。dist 为构建输出。work/m2-5-native-engine/build 目前提供本机 DLL，清理前确认可重建。
- 不提交密钥、私有素材、个人规则、模型缓存或恢复目录。清理前核对 Git 跟踪、链接目标和仍在运行的进程。不得整体删除 work。
