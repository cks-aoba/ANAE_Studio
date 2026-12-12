# ANAE Studio 路线图

2026-12-12 更新 · [进度](STATUS.md) · [任务索引](development/tasks/README.md) · [模块导航](MODULES.md)

| 阶段 | 里程碑 | 可验收成果 |
| --- | --- | --- |
| M1 | ANAE Core | 基础引擎与工程内核，支持经过校验的编辑和修订。 |
| M2 | SoundGraph IR | 用统一的声音程序表示描述模块、连线、时间和输出。 |
| M2-R | SoundGraph Engineering | 子图、控制、事件和工程语义完整，展开前后行为可比较。 |
| M2.5 | Architecture Migration | C++ 执行声音，Python SDK 与 Core 管理工程，TypeScript 连接 Studio。 |
| [M3](development/tasks/plan/m3.md) | Agent-Native Sound Design | Agent 自主编程、试听和评价，通过结构修改及参数优化交付可用声音。 |
| [M4](development/tasks/plan/m4.md) | Multimodal Sound Design | 图片理解、参考音频与声音迁移共同指导创作。 |
| [M5](development/tasks/plan/m5.md) | ANAE Studio | Electron 桌面产品提供完整创作体验和人机协同。 |
| M6 | SoundGraph Runtime & Integration | 在 Unity、Godot 与真实游戏中验证动态声音资产、宿主接口、资源和运行性能。 |
| V1.0 | ANAE Studio 正式发行 | 稳定的完整桌面产品及基础开放生态。验证升级兼容、安装恢复、SDK 文档和示例。 |
| M7 | Domain-Specific AI Models | 研发 SoundGraph-LLM 和 SoundGraph-Eval，沿用 M3 基准评测。 |
| M8 | Commercial Release | Steam 商业发行、官方本地模型及持续升级。 |
| M9 | Professional Audio Ecosystem | DAW、影视、专业中间件、企业服务及资产生态。视频理解与影视时间轴同步留在这一阶段。 |

## 阶段之间如何衔接

M2.5 完成后优先进入 M3。M3 从第一批用例开始区分音效直出和程序化音效，提前用 Godot 演示外部参数、事件和状态。正式插件和多引擎验证归 M6。

M3 让 Agent 根据试听和评价修改作品。M4 引入图片和参考音频来描述目标。M5 保留 Vue、TypeScript 和本地浏览器开发方式，发行 Electron 桌面端，取消公开 Web 版。

[发行版本](versioning.md)与任务编号独立。V1.0 是 M6 之后的产品验收节点。后续阶段编号不决定软件版本。
