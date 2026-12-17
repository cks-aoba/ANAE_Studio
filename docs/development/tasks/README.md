# 开发任务索引

[当前状态](../../STATUS.md) · [阶段路线](../../ROADMAP.md) · [模块导航](../../MODULES.md) · [分支规则](../branch-policy.md)

## 接下来做什么

本轮由 Tech Leader 调整任务索引、M3/M5 计划、执行顺序和进度记录。依据 M3-01 当前行为及工程读写契约，核对任务依赖与交接链接。

[M3 单人开发顺序和演示目标](../m3-execution-review.md)已更新。M3-01 模拟服务技术复验通过，真实云端及本地模型待实测。

M3-04a 独立复验通过，M3-04 技术验收通过。M3-05a 历史隔离返修与新版 Studio 联合交付已由 Programmer 自测通过，2026-12-15 独立技术验收通过。M3-05b 真实模型生成与错误反馈已完成 Programmer 自测：Qwen 根因复现后，DeepSeek 完成创建、编辑、保存重开、非预设与真实浏览器自测，后续由 M3-05c 修复：[M3-05b 报告](../m3-05b-real-model.md)。[M3-05a 报告](../m3-05a-integration.md) · [M3-05 报告](../m3-05-iterative-editing.md) · [新前端交接](../m3-05-frontend-handoff.md)。[M3-04a 报告](../m3-04a-sound-planning-repair.md) · [M3-02g 报告](../m3-02g-history-save.md)

返修编号沿用主任务号，按小写字母顺延，各主任务独立计数。一次返修涉及多个主任务时分别编号。保留历史编号，不复用已占用后缀。M3-02a 至 c 是原开发子任务，d 为首次返修，e 为同秒写入和另存为，f 为历史冲突，g 为同路径保存。M3-03a 为隔离失败处理。

| 顺序 | 任务 | 范围及通过条件 |
| --- | --- | --- |
| 待听评 | [M3-05c 多声层创作与执行状态](m3-05c-layered-authoring.md) | I-039、I-040 |
| Programmer 自测完成（独立验收未通过，后续由 M3-05c 修复） | [M3-05b 真实模型生成与错误反馈](m3-05b-real-model.md) | 真实配置（OMNI / qwen-beijing / qwen3.8-omni-flash，缓存 Key，设置副本）复现默认思考/截断/超时与计划字段/参数问题；结构化阶段思考/JSON/超时策略、`READ_TIMEOUT`/`EMPTY_CONTENT`、计划字段表与范围摘要、最多一次计划修复；进度卡布局、取消命中与单一错误入口；真实创建 9 节点/11 连线/48 kHz 1.2 s 渲染；确定性回归与 opt-in 真实入口。Qwen 根因复现后，用户新增 DeepSeek profile：HTTP 9 请求 42,817 tokens 完成创建/编辑/保存重开/连续第二次编辑/非预设，真实浏览器 4/4，opt-in 真实测试 1/1；Qwen 因额度未做最终复测。报告：[M3-05b](../m3-05b-real-model.md)。 |
| 技术验收通过（M3-05a） | [M3-05 多轮局部编辑](m3-05-iterative-editing.md) | 局部编辑计划与宿主范围/保留/共享核对、受限增量操作（含节点/连线删除）、可试听探测、A/B 预览、`edits[]` 历史；M3-05a：I-027 历史代际隔离、I-028 指代解析、模型参数优先级统一、I-024 生命周期分离、新版 Studio 编辑卡/A-B/阶段/澄清/历史与 22 项浏览器检查。Programmer 自测通过：[M3-05a 报告](../m3-05a-integration.md) · [M3-05 报告](../m3-05-iterative-editing.md) · [新前端交接](../m3-05-frontend-handoff.md) · [SoundEditPlan 契约](../../contracts/sound-edit-plan.md) · [ADR 0014](../../adr/0014-iterative-local-editing.md)。 |
| 技术验收通过（M3-04a） | [M3-04 Sound Planning](m3-04-sound-planning.md) | 版本化 SoundPlan 契约与宿主校验、计划驱动的受限 SDK 编程、计划↔候选工程映射核对、`plan.*` 事件与 Studio 计划卡、按运行的 `.anae` 历史计划恢复。独立验收发现 I-019（P1 映射误报）、I-020（Schema 偏差）、I-021（试听后应用超时）；M3-04a 已修复前两项、判定第三项为自动化缺陷。Programmer 自测通过：[M3-04a 报告](../m3-04a-sound-planning-repair.md) · [M3-04 报告](../m3-04-sound-planning.md) · [契约](../../contracts/sound-plan.md) · [ADR 0013](../../adr/0013-sound-plan-driven-authoring.md)。 |
| 技术复验通过 | [M3-02 工程创作历史与 SDK 编程](m3-02-sdk-programming.md) | 02a 契约 → 02b 持久化 → 02c SDK 草稿；第二轮 P0 同秒历史覆盖、P1 另存为历史同步已修复并覆盖真实 HTTP/磁盘/浏览器。 |
| 技术复验通过 | [M3-03 Script Execution](m3-03-script-execution.md) | 隔离执行进程（AppContainer + Job Object）、宿主二次校验、结构化诊断与有限自动修复、真实事件执行面板、草稿试听与确认应用。Python 915 运行、Node 817、agent-draft 浏览器 12/12、隔离与宿主复核专项 13/13。 |
| 部分通过 | [M3-01 Model Provider](../m3-01-model-provider.md) | 统一 Provider 接口、BYOK 配置、真实流式对话、执行事件、深度思考与 Studio 集成。Programmer 自测：Provider 76 项、前端 39 项、浏览器 agent 场景 23/23 功能通过，原有 1419 项回归通过。[技术复验](../../PROGRESS.md)通过，真实模型待测。 |
| 已验收 | [M2.5-10j](../m2-5-10j-recovery-history-repair.md) | Programmer 修复丢响应后的状态恢复及旧重做分支。未知结果进入恢复/未同步状态，一致性快照后采纳，不重发写入；`recordHistory:false` 仅空历史基线。独立复验通过。 |
| 已验收 | [M2.5-10k](../m2-5-10k-evidence-audio-integrity.md) | Programmer 修复三入口漏检和音频统计窗口，复跑反例。证据结构校验、定义修订阶段断言、真实下载+独立渲染核对、K01–K30 反例、八组真实 UI 8/8。独立复验通过。 |
| 总览 | [M3-01 至 12](plan/m3.md) | 创作、试听、评价、修改、交付可用声音程序。 |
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

## 10d / 10e 独立复验

Tech Leader 复核布局写入契约、浏览器交互、七组工程及 M3 前置条件。仅更新验收文档，独立服务与日志放在 work/tl-review-10e。

## 10f / 10g 独立复验

Tech Leader 在 fb7ece4 工作树核对事务、浏览器、七组 UI 对照及自动化回归。证据存放 work/tl-1213，更新验收记录。

## 10h / 10i 独立复验

Tech Leader 依托本地原生库、API 与浏览器复测历史边界、失败恢复、三入口及回归。仅更新验收文档与 work/tl-1213-10hi 证据。

## 10j / 10k 收尾与 M3 评审

Tech Leader 用本地原生库、API 和浏览器复验四项问题及核心回归。范围为 docs 和 work/tl-jk-review。M3 只规划，不开发。

## M3-01 技术复验

Tech Leader 复验 Provider、会话、取消、生成状态与回归。使用独立设置、模拟服务和浏览器，仅处理展示问题、测试及验收文档。
本轮修正提示词重复，恢复事件进度灯和 SoundPlan 展示。范围为编辑器、浏览器验证和记录。按会话事件及已有计划校验器复验。
会话隔离修正。编辑器按工程会话清空对话，刷新不恢复旧 ID。浏览器验证新建、强刷和首条模型请求。M3 计划记录思考面板最终验收目标。

[M3-05S 声音设计能力实验](m3-05s-sound-design.md) · 已接入，待听评。
[M3-05S-R 研究交接](m3-05s-research-programmer.md) · 待执行。
