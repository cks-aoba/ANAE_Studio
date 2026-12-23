# ANAE 版本规则

ANAE 有**五类互不相同的版本号**，不要同步升：

| 版本 | 当前值 | 什么时候改 |
| --- | --- | --- |
| ANAE 产品 / Python SDK 发行版 | **0.3.0** | 新功能、API 扩展、发行打包；遵循语义化版本。`VERSION`、`package.json`、`pyproject.toml`、`anae.__version__`、`anae_sdk.__version__` 同步 |
| SoundGraph 执行图 schema | **0.2.0** | 只有图的公共形状发生**破坏性变化**才升，并附迁移规则与旧读者矩阵 |
| 子图定义 `schemaVersion` | **0.3.0** | 定义内部第一次出现采样槽时定为 0.3.0；0.2.0 定义继续可读，升版须附迁移规则 |
| v4 工程文件格式 | **v4** | 只有工程封装字段变化才升，并保留旧文件读取 |
| HTTP API | **v1** | 路径前缀 `/api/anae/v1`；破坏性字段变化才升 |

生产模块目录不算版本线：当前 28 个定义、27 个模块 ID（`sample.player` 同时有 0.1.0
与 0.2.0），模块自身版本写在 `id@version` 里。

`python -B scripts/check-version-consistency.py` 读取每个声明所在文件，逐项比对上面
这些值（含前端文档页读取的共享版本模块），任何一处漂移都会让检查失败；CI 与测试套件
都会跑它。

M3-04 的 SoundPlan 与 M3-05 的 SoundEditPlan 使用版本化契约 （`schemaVersion: "1.0"` 与 `$id` URN：`urn:anae:contract:sound-plan:v1`、`urn:anae:contract:sound-edit-plan:v1`），只做加性演进；未知版本按只读保留。

M3-01 新增的 Agent 合同使用自己的代际字符串 `anae-agent/1`，M3-03 的执行任务协议使用 `anae-execution/1`（见[执行契约](contracts/agent-script-execution.md)）（见
[模型 Provider](contracts/agent-model-provider.md)），不属于上面五条版本线，也不随产品
版本升级；只有事件或 API 的破坏性变化才改它。

## 为什么 0.2.0 看起来“很久”

`0.2.0` 同时出现在两个地方，容易混淆：

1. **SoundGraph schema 0.2.0**：这是公共 IR 契约，从 M2 起保持稳定；M2-R/M2.5 的迁移、
   子图、采样、包络、编辑器都**没有改变图的公共形状**，所以不应为了“时间久了”升它。
   下次升它应是因为确实要加/改公共字段，并同时更新 JSON Schema、TS 类型、旧读者兼容矩阵。
2. **Python 包版本**：之前 `anae.__version__` 也是 `0.2.0`，这次随 Python SDK 打包升到
   **0.3.0**，与产品版本一致。

## 当前发行线 0.3.0

- 新增 `anae` 高层门面、图 ↔ 代码视图、完整声音设计（子图/采样/包络/图层）、
  代码编辑器 HTTP 后端与 `anae-sdk` wheel。
- 不改变既有 Core 规则、错误码、HTTP/TS/C ABI 契约；SoundGraph schema 仍 `0.2.0`，
  v4 工程格式不变。
- 原生引擎按平台单独构建，不随 wheel 分发；通过 `ANAE_NATIVE_LIBRARY` 或
  `library_path=` 指定。

## 后续版本

M3 至 M6 是开发阶段。每次发行依据实际兼容性和交付范围单独定版。M6 之后按[路线图](ROADMAP.md)验收 V1.0 桌面产品。
