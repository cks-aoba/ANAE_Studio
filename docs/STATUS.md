# ANAE Studio 当前状态

2026-12-12 · [本轮证据](PROGRESS.md) · [下一步](development/tasks/README.md) · [路线图](ROADMAP.md) · [文件导航](MODULES.md)

**M2.5 架构和 SDK 返修通过技术复验，Studio 有条件通过。** 当前版本可作为后续返修基线。完整交互验收未关闭，暂不发布。下一阶段为 [M3](development/tasks/plan/m3.md)，本次只完成规划。

| 范围 | 结论 |
| --- | --- |
| M1、M2、M2-R | 历史验收基线，含事件、控制及子图工程语义。 |
| M2.5-12a、15a | 代码生成、独立安装及版本一致性通过。SDK 仍不支持所有 Studio 文档结构，见[已知限制](PROJECT.md)。 |
| M2.5-15b | 本机 Windows 重新构建原生引擎、自检与套件通过。已修复 CI 依赖顺序，托管环境运行结果另核。 |
| M2.5-10a | 保存重开、导出、素材与子图版本升级通过。内部布局、缩窗取景、控制连线复验及十项未覆盖场景转入 10d。 |
| M2.5-10b、10c | [分支归档与协作流程](development/branch-policy.md)和本轮复验已记录。 |

产品及 SDK 0.3.0，SoundGraph 0.2.0，工程 v4，内部采样槽定义 0.3.0，HTTP v1。详见[版本规则](versioning.md)。
