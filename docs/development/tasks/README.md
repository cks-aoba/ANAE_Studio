# 开发任务索引

[当前状态](../../STATUS.md) · [阶段路线](../../ROADMAP.md) · [模块导航](../../MODULES.md) · [分支规则](../branch-policy.md)

## 接下来做什么

Programmer 统一负责前端、SDK、服务和测试。Tech Leader 独立复验。下一阶段是 M3。下表为规划，新增公共字段先交契约评审。

| 顺序 | 任务 | 范围及通过条件 |
| --- | --- | --- |
| 当前 | M2.5-10d · Studio 收尾 | 在 apps/anae-editor、scripts/browser-verify.mjs 和 tests 中复验两种窗口下的控制连线命中、缩窗取景及单线删除。子图布局先提 definitionLayouts 事务方案，评审后同步 Core、HTTP、类型与测试，验证重开及撤销。 |
| 当前 | M2.5-10e · 补全验收 | 分场景独立工程验证时间线添加和删除、声层、采样参数、删除全部调用、多输入输出、事件端口、嵌套、系统保存和导入弹窗。七组工程补浏览器对照，核对托管 CI 和真实设备。 |
| 下一阶段 | [M3-01 至 12](plan/m3.md) | Agent 自主创作、试听、评价与修改。先定评测和动态接口，再接模型与分析器。 |
| 规划 | [M4-01 至 07](plan/m4.md) | 图片和参考音频指导声音设计。 |
| 规划 | [M5-01 至 10](plan/m5.md) | Electron 桌面创作、协同与交付。 |

## M2.5 交付记录

[架构迁移](plan/m2-5-architecture-migration.md) · [脚本门面](plan/m2-5-11-python-sdk-facade.md) · [声音设计](plan/m2-5-13-sound-design-expressiveness.md) · [代码后端](plan/m2-5-14-python-editor-backend.md)

2026-12-12 · [当前状态](../../STATUS.md) · [验收证据与复现步骤](../../PROGRESS.md) · [返修报告](../m2-5-integration-repair-report.md)

本轮验收范围为 `fa36321`、历史交付和公共契约。Tech Leader 运行构建、分套件测试、wheel 安装及
浏览器复验，记录结果并解除错误的本地分支跟踪。负责人指定由原开发者返修，本轮由 Programmer 一并
承担前端、后端、Python SDK、测试与工程文档。

状态词表：

| 状态 | 含义 |
| --- | --- |
| 待实施 | 任务卡已写，尚未开始 |
| 实施中 | 有人在做 |
| 已实现 | 代码完成，没有自测证据 |
| Programmer 自测通过 | 实现完成、自测有读数，等复验 |
| 待 Tech Leader 复验 | 已交付给 Tech Leader，尚未给结论 |
| 正式验收通过 | Tech Leader 复验并记录，项目负责人确认 |

| 顺序 | 任务 | 负责人及分支 | 状态 | 允许修改的范围与验收条件 |
| --- | --- | --- | --- | --- |
| P1 | [M2.5-12a](plan/m2-5-12-code-view.md) 代码视图命名缺陷 | Programmer · `fix/m2-5-integration-review` | 技术复验通过 | 在 `packages/anae-core/python/anae/code.py` 为生成变量保留上下文名称，检查最终名称唯一性。补 `tests/python-sdk` 和 `tests/anae-api`。三个复现用例都须保持原 ID、连接、输出和 WAV 一致，并覆盖子图及 HTTP 预览。 |
| P2 | [M2.5-15a](plan/m2-5-15-python-sdk-packaging.md) 版本与前端 SDK 文档 | Programmer · `fix/m2-5-integration-review` | 技术复验通过 | 更新 `apps/anae-editor/src/docs` 和 `tests/python-sdk`。让页面读取发行版本，核对 VERSION、package.json、pyproject.toml 和 `anae.__version__`。构建后 `/python-sdk.html` 须显示 0.3.0，并说明 wheel 安装与单独配置原生库。保留模块和图的版本。 |
| P2 | M2.5-15b 安装、测试与工程文档 | Programmer · `fix/m2-5-integration-review` | 技术复验通过 | 在 `tests/python-sdk` 用临时 WAV 消除对示例输出的依赖。检查 `services/anae-api/README.md`、根 README、docs 下的架构和路线图。新检出应能按说明启动 API 和首页、安装 wheel 并运行采样测试。将 SDK 和构建回归纳入 `.github/workflows`，明确列出缺 DLL 的跳过项。 |
| P1 | [M2.5-10a](../m2-5-10-acceptance-report.md) 新前端完整集成复验 | Programmer · `fix/m2-5-integration-review` | 转 10d、10e | 在 `tests` 与 `scripts` 下提交可复跑脚本。覆盖新建、编辑、撤销重做、保存重开、试听停止、导出、冲突、子图采样与升级。对普通和组合工程分别比对浏览器、HTTP、SDK 的修订与 WAV。补运行时和冻结音频差异记录，复查主题、面板和左右声道显示。 |
| 管理 | M2.5-10b 项目管理与 Git 状态整理 | Programmer 盘点 · Tech Leader 决定分支处置 | 技术复验通过 | `docs/PROJECT.md`、`docs/STATUS.md`、`docs/PROGRESS.md` 与分支盘点表已补。远端历史分支已整理。 |

M2.5-10c 独立复验已记录到 [PROGRESS](../../PROGRESS.md)。
