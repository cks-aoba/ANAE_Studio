# Plugin SDK Specification

当前插件清单和 Plugin API 版本为 0.1.0。下文的扩展契约是评审草案。 [公共类型](../../packages/contracts/src/index.ts) · [注册表实现](../../packages/plugin-sdk/src/index.ts)

## 当前入口

`PluginManifest` 声明插件 ID、版本、API 版本、类别、描述、后端 ID、实时和离线能力，以及模块定义。模块包括精确 ID 和版本、输入输出与参数。可信宿主调用 `createPluginRegistry()` 和 `register()`。注册检查模块定义、重复 ID 及选定后端的双模式能力。SDK 使用注册后的定义查询模块。

当前 Web Audio 入口验证了三种波形插件。注册表的绑定可以携带宿主类型，但这条真实渲染链路只从插件工厂取 `OscillatorNode`。内建效果仍由 Web Audio 内建实现处理。依赖解析、社区安装、通用效果插件和其他后端各自待验证。 [波形插件](../../apps/anae-editor/src/oscillator-plugin.ts) · [注册与发现测试](../../tests/engine-lab/module-discovery.test.ts)

## 模块和声音资产

| 内容层级 | 含义 | 建议入口 |
| --- | --- | --- |
| L0 基础 DSP | 振荡器、噪声、增益、滤波与路由等。允许另补 Random 和 Math 原语。 | 通过可信宿主注册版本化模块及其后端绑定。 |
| L1 复合模块 | 用基础节点或合法子图实现的可复用模块。 | 读入可验证的子图定义，按模块 ID 和版本发现。 |
| L2 完整声音资产 | 具名、可渲染和可复用的声音程序，附参数示例。 | 用稳定资产 ID 及版本引用，经过实际渲染、评价和人工试听后纳入声音库。 |

原生高级 DSP、采样和物理建模可以作为模块或扩展后端提供，并声明所需能力。Agent 生成的声音程序先经校验、试听与评审，再进入官方库。

## 机器可读描述与授权

M2-R 优先试验按模块 ID、版本和被选后端查询行为。首轮核对持续／瞬态／触发、自然结束、调制模式与目标、控制范围和声道。可实测能力随模块与后端的渲染测试发布，合成用途和听感说明另附条件。子图声明或推导同样的行为信息。首轮发布方式先评估能否保留现有 0.1.0 清单读取。 模块行为任务

### 模块目录状态（候选，2026-12-06）

M2-R-09 从宿主实际注册入口枚举模块；M1-06 与 M2-R-13b 后共 28 个注册定义 / 27 个模块 ID（24 个内建 + 3 个随附波形插件，后端家族 `webaudio`；`anae.event-source` 为 M1-06 新增，`anae.sample-player` 有 0.1.0 与 0.2.0 两个版本），写入公共行为记录，并新增 `listModuleCatalog(definitions, backendId, conditions?)` 逐模块转出 `queryModuleBehavior` 的状态。语义约定：`verified` 必须存在与后端家族、执行路径、运行模式、采样率、声道都匹配的测量；`limited` 也必须有匹配测量，并附带证据 ID、测量范围和限制；只有源码依据返回 `unverified`，不借用其他路径或条件的证据。M2-R-09a 起目录区分**执行路径**：`legacy`（旧渲染入口，运行时 backend id `webaudio`）与 `plan`（计划适配器，运行时 backend id `webaudio-plan`）。查询可直接用路径的运行时 id，或用家族 id 加 `conditions.path`；其他路径的测量返回 `unverified / path-not-covered`。M2-R-09b 起，运行时 id 已隐含路径时显式路径必须一致，冲突返回 `unverified / path-conflict` 及可定位 `diagnostic`，不返回任何验证结论；目录条目的 `diagnostic` 字段同步透出。当前 `plan` 路径的 10 个有数值证据定义中 9 个 `verified`、`anae.sample-player@0.2.0` 为 `limited`（start/stop/loop transport 已实测，实时试听等未测）；18 个定义在两条路径上都未测，`legacy` 路径 28 个定义全部未测。逐模块用途、端口、参数、时间行为、控制／事件能力、执行路径和证据等级见 DSP 模块目录矩阵。M1-06 新增 `ExecutionCapabilities.nodeEvents`（支持节点事件连线，事件 payload 不支持）与 `anae.event-source` 行为记录；M2-R-11 起事件可跨子图边界；模块定义描述是否补齐与子图调用节点是否生成目录记录留待评审与后续任务。

建议提供统一的模块描述视图。必需内容包括精确模块 ID、版本、功能、输入输出、参数类型和单位、默认值和约束、自动化及调制能力、后端能力要求。允许经 Schema 校验的标签、场景、示例和限制。标签与场景放在独立描述字段或版本化附录，避免让领域术语进入 Core 的验证规则。

同一描述供注册、验证、Studio 参数控件、SDK 文档、测试和 Agent 查询使用。SDK 的通用查找、连线、改参、渲染与分析工具覆盖新增模块，避免为每个模块增加工具。模块实际端口变化时供同一个实例查询。子图的拓扑、参数映射和依赖用数据承载。原生执行工厂由可信宿主注册，Agent 工具只处理经过许可的模块引用和结构化操作。

## 后端与兼容

M2-R 让内建节点、第三方插件和子图共用模块发现。子图身份按精确 ID 与版本查询，端口、参数映射和素材依赖优先从定义推导，另提供时间行为、控制、事件、生命周期和实际后端能力。功能描述和主观标签分别展示。只有与模块、版本、后端和运行条件匹配的证据才可标为已验证。嵌套子图引用经登记的插件模块时，沿用相同的类型检查、声明范围和运行能力检查。 统一目录与 SDK

保留 0.1.0 波形插件和现有 `createNode` 调用。计划阶段由适配器将原定义与后端绑定解析到精确版本。子图的能力需求从依赖推导，不能仅凭描述字段声明某个后端可运行。通用原生效果工厂和跨语言 ABI 在有实际后端用例后评审。二进制兼容性、资源权限、实时线程及钩子生命周期按宿主测试。

新的清单字段若会被旧版封闭 Schema 拒绝，应发布独立契约版本。签署同一变更时同步 Schema、类型、样例和测试。验证传统波形注册、子图查询、依赖解析失败、兼容性诊断、实际声音及卸载资源。 [SoundGraph 规范草案](soundgraph.md) · ADR 0004

## 统一目录候选：内建、插件与子图（M2-R-14，2026-12-06）

M2-R-14 增加公共 `listUnifiedModuleCatalog({ modules?, plugins?, subgraphDefinitions?, backendId?, conditions?, behaviors? })`，
从同一入口按精确 `id@version` 发现三类模块，并保持四层信息分离：

- `structure`：端口、参数、内部结构（子图节点/连线数、精确依赖、采样内容 ID）；
- `declared`：插件 `PluginManifest` 声明的 backend ID、realtime/offline、category；内建与子图未声明时返回 `null`/空数组，不推断；
- `measured`：与 `listModuleCatalog`/`queryModuleBehavior` 同一答案（状态、证据 ID、测量范围、限制、diagnostic、behavior）；
  子图条目固定为 `status: "structural"`，`evidenceIds` 为空、`behavior` 为 `null`，不得伪造或借用实测证据；
- `labels`：description、behavior role 与主观标签（`builtin`/`plugin`/`subgraph` 及插件 category）。

目录默认内建模块清单是宿主注册表的只读镜像（24 个模块 ID / 25 个版本定义 + 随附波形插件 3 个），插件模块经
manifest 声明；子图条目从定义推导。评审问题包括镜像归属（建议 M2-R-10 起由应用改为从公共列表注册）与
`structural` 状态命名。提案见 M2-R-14 提案。

## 第三批评审结论

Developer A 已批准第三批有关公共 SDK、版本与撤销、v4 默认另存和内部布局的条款。旧版 Studio 打开原本兼容的工程后再次另存会丢失子图内部布局。以批准记录和 14d、14e 的补充约定为准。 评审记录
