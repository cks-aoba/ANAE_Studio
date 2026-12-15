# ANAE Studio 项目说明

2026-12-12 · [当前状态](STATUS.md) · [路线图](ROADMAP.md) · [任务索引](development/tasks/README.md)

## 产品定位

ANAE 是面向程序化声音设计的音频引擎。声音程序用 SoundGraph 表示：版本化的 DSP 模块、三种类型的连线、参数与参数包络、时间线事件、图层、子图定义和输出。目标用户是游戏音效、影视、交互产品的声音设计师，以及想用 Python 或自然语言写声音的开发者。

Studio 是可视化编辑入口，Python SDK 是脚本入口，Agent 是后续的第三个入口。三个入口改同一份工程文档，也遵守 Core 的同一套校验、修订和错误码。

## 当前架构

```text
ANAE Studio Web
        ↓
TypeScript API Client
        ↓
FastAPI
        ↓
Python SDK / Core
        ↓
C++ Native Engine
```

工程文档是唯一的权威。浏览器只提交命令，服务端通过 SDK 应用命令，返回的修订和事件是权威结果；同一个工程文件用 SDK 打开或用 HTTP 打开，渲染出的 WAV 字节相同。细节见[架构](ARCHITECTURE.md)。

## 开发入口

[模块与文件](MODULES.md) · [阶段路线](ROADMAP.md) · [当前验收](STATUS.md) · [任务卡](development/tasks/README.md)

M3 开始验证可交互的运行时声音资产。M5 沿用 Vue 与 TypeScript，使用 Electron 发行桌面端。浏览器用于本地开发和验证。

## 已知限制

- 代码视图覆盖图、图层、包络、内嵌采样、0.2.0 子图定义和时间线触发。遇到锁定对象、首图层不是 `main`、子图定义 `schemaVersion 0.3.0`（内部采样槽）时抛 `UnsupportedCapability`，不生成会丢信息的代码。
- 子图内部的采样槽只能由 Studio 建立；Python 高层门面的子图构建器明确拒绝。
- 代码图的 `apply` 只接受图差量；子图定义、嵌入素材和布局变更可以预览，应用时返回 422。
- HTTP 服务是单进程单 worker，会话锁和所有权锁都在进程内。
- 声音规划能**表达**外部连续参数、外部事件与状态转换，但受限操作集没有对应绑定，这些能力在
  计划与 UI 中标为 `unsupported`／待实现；真正的运行时控制属 M3-10 与 M6。计划里的声学数值
  是设计目标，不是测量结果（M3-06 才做真实分析）。
- 28 个模块版本中有 3 个与冻结的 Web Audio 参考存在已登记的容差差异（square 3 LSB、fm 4 LSB、envelope-automation 5 LSB），其余在 1 LSB 容差内。
- 原生渲染只在 Windows x64 完整验证；Linux/macOS 需要自行构建原生库。
- 本轮没有物理声卡、真实模型和跨平台安装环境，听感结论未经验证，只记录 PCM 与波形读数。

## 当前验收范围

- M2.5、M3-02 工程历史与 SDK 编程、M3-03 隔离执行通过技术验收。M3-01 模拟服务通过。
- M3-04 Sound Planning 与 M3-04a 定向返修已通过技术验收：结构化设计计划、宿主校验、计划驱动的
  受限 SDK 编程、计划↔候选工程映射核对、计划卡 UI 与按运行的历史恢复。
- M3-05a 历史隔离返修与新版 Studio 联合交付已交付 Programmer 自测：I-027/I-028 修复（代际与
  指代解析）、模型参数优先级统一、I-024 生命周期分离、新版 Studio 编辑卡/A/B 试听/编辑历史/
  澄清/错误处理，浏览器 22/22 功能项与 41 张截图。待 Tech Leader 统一复验。
- 真实模型、人工听评、PyPI 公开发行、平台原生 DLL 轮子与 GitHub Release 尚待验证或实施。
- M3-06 Audio Analyzer 及后续评价、优化尚未启动。

## 后续阶段

M3 做 Agent 管线：M3-01 先统一模型 Provider、BYOK 与真实对话，之后做 SDK 编程、隔离子
进程执行、draft → diff → 确认流程。M4 之后做发行：PyPI 包与平台轮子、发布流程、社区模块库。
阶段划分见[路线图](ROADMAP.md)。

## 版本规则

产品与 Python SDK 发行版当前 **0.3.0**；SoundGraph Schema **0.2.0**；子图定义 `schemaVersion` **0.3.0**；工程文件格式 **v4**；HTTP API **v1**。这五条版本线各管一件事，不随任务编号升版。`scripts/check-version-consistency.py` 逐项比对它们和文档里的声明。规则见[版本规则](versioning.md)。

## 分支规则

遵循[单主线与任务分支流程](development/branch-policy.md)。

## 开发与验收流程

1. Tech Leader 在任务卡写清目标、允许修改的路径、依赖和验收办法，并把执行计划交给 Programmer。
2. Programmer 实现、自测、把可复跑证据放到 `work/`，在任务卡和 [PROGRESS](PROGRESS.md) 记录实际读数。
3. Programmer 只能把本轮任务标到「Programmer 自测通过，待 Tech Leader 复验」。
4. Tech Leader 独立复验并记录结果，项目负责人做最终验收。
5. 合并、推送和发布按另行授权执行。

公共接口变更走同一条流程：先评审，再同步更新 Schema、类型、示例、契约测试和文档。
