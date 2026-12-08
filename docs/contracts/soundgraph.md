# SoundGraph Specification

当前公开版本为 0.2.0，兼容读取路径保留 0.1.0。下文的升级设计待人工评审，候选字段和操作尚未实现。 [当前类型与 Schema](README.md) · 编辑器文件格式

## 当前数据与执行约定

| 数据 | 当前形状 |
| --- | --- |
| SoundGraph | `schemaVersion`、`graphId`、`revision`、`seed`、`layers`、`nodes`、`connections`、`timeline`、一个可空的 `output`。 |
| 模块与实例 | `NodeDefinition` 列出输入、输出和参数。实例通过 `moduleId` 和 `moduleVersion` 引用模块，保存 `id`、数值参数、可选包络和锁。端点以节点 ID 和端口 ID 定位。 |
| 信号 | `audio`、`control` 或 `event`，方向由定义里的输入和输出列表表示。仅同类端口可连。公共校验每个输入最多一个来源，禁止有向图成环。 |
| 参数和时间 | 参数使用数值与单位，带默认值、范围和是否可自动化。包络为按秒递增的线性点列。当前图验证接受指向事件输入的 `trigger`。同刻事件保留项目顺序。 |
| 配套数据 | `.soundgraph` 封装 1／2 保存图、布局和节点显示名。素材绑定按节点 ID 定位身份。封装 2 可嵌入音频字节，`sampleId` 仍是编辑器会话句柄。 |

Core 持有可编辑快照。SDK 验证当前修订后交给渲染器。Web Audio 接口接受固定长度试听或渲染请求，适配器从声音图生成自己的信号描述并调度。导出 PCM WAV 的设置属于渲染请求。 [校验源码](../../packages/soundgraph/src/index.ts) · [SDK](../../packages/sdk/src/index.ts) · [Web Audio](../../packages/renderer-webaudio/src/index.ts)

0.2.0 类型与 Schema 允许定时 `parameter.set` 事件，当前执行路径不提供调度自动化：图校验返回 `UNSUPPORTED_CAPABILITY` 与「Timeline parameter.set is not executable in this version; use an envelope or trigger events.」，工程文件也会在打开时被同一诊断拒绝。可执行的时间控制目前是包络与触发事件，Gate 消费 `trigger`。同刻触发按工程顺序执行。导出窗口、声源发声时长和效果尾音分别核对。 [时间线测试](../../tests/anae-editor/timeline.test.ts) · M2-R 审查

## M2-R 待评审范围

先用 0.2.0 对照可执行图和公共编写能力。SDK 按稳定 ID 和真实拓扑查询层、子图、控制源、目标与输出路径。共享关系以同一源及两条实际线路为依据。现有调幅、事件和包络通过确定性的组合操作产生普通图结构。需要保存的新增语义和无法表达的运行行为以失败图举证，然后评审 IR 或工程格式。子图保存衔接 ADR 0005，不同图、工程封装、模块和插件版本分别核对。 ADR 0007 · 正式子图工程提案

M2-R 子图目标包括 Audio、Control、Event 各自的零个或多个输入与输出，输入和输出均有显式内部映射。公开参数单独定义，可以直接或线性映射到多个参数。端口用稳定 ID 保存连接，校验方向、信号类别及声道、调制或事件兼容。每个必选输入在执行前检查，可选输入按端口定义的逻辑运行；默认一个输入一个来源，多个来源使用定义明确的合并语义。

### 子图定义 0.2.0（候选，2026-12-06）

M2-R-07／08 在隔离工作区把子图定义单独升到 `schemaVersion: "0.2.0"`，`SoundGraph` 执行图仍是 0.2.0。定义字段：`inputs[]`（`id`、`kind`、`displayName?`、`description?`、`required?`、`channels?`、`targets: Endpoint[]`）、`outputs[]`（`id`、`kind`、`displayName?`、`description?`、`channels?`、`source: Endpoint`）、`parameters[]`、`nodes[]`、`connections[]`。端口 ID 稳定且互不重复，显示名只是元数据；audio 输入默认必选，control／event 默认可选；执行准备拒绝未接必选端口，编辑与读取放行。0.1.0 定义读取时适配成“零输入、单音频输出”的端口视图，保存不自动改写版本。`PortDefinition.channels`（`mono`／`stereo`／`input`）是加性运行时字段，只用于模块与端口声明校验，不写入 `.soundgraph`。

M2-R-07a 补充两条执行一致性规则。第一，一个内部输入只接受一个来源：两个外部输入绑定同一内部目标会在定义校验阶段被拒绝，消息同时指出两个外部端口和内部目标；一个外部输入映射多个不同内部目标仍然允许。第二，声明为可选的音频输入必须指向有可执行未连接行为的内部端口：当前经验证只有 mixer 的空槽把缺失来源当作静音（且至少还要有一路已连接），其余音频输入、包括滤波器和增益，缺少真实来源没有默认行为，因此把这类目标声明为可选会在定义校验阶段被拒绝并点名外部端口；可选控制／事件输入仍按“无调制／无触发”执行。声道声明目前只校验声明之间的兼容（单→双上混允许、双→单要求显式下混），尚无逐端口立体声 WAV 证据，等 M2-R 的立体声验证后再扩大支持声明。

工程封装保留 v4：旧读取器对 0.2.0 定义实测明确拒绝（`subgraphDefinitions[i].schemaVersion must be 0.1.0`），不产生工程值、不覆盖源文件；新读取器同时接受 0.1.0／0.2.0。字段、迁移和回退理由见 端口映射与旧定义迁移提案，旧读取器读数见 [old-reader-result.json](../../work/m2-r-07-09/legacy-reader/old-reader-result.json)。评审通过前这些内容按候选登记，不写入 Schema 与正式契约。

定义按精确版本引用并解析嵌套与素材依赖。展开可反查完整实例路径、定义版本和局部节点。递归和非法循环应拒绝。实例自动化、参数及运行状态独立。先保留 0.2.0 执行图，新增版本化定义和迁移规则。现行零输入、单音频输出是旧定义的兼容基线。 端口、控制、事件与版本提案

## 升级结构草案

SoundGraph 是 ANAE 的图形编程语言。它的端口、连线、参数和时间规则定义程序语义。可序列化图是这门语言的公共**中间表示（IR）**，供 Studio、Agent、编译器和不同宿主读取。程序、界面、执行计划和运行状态分别有明确的持有者。 [架构指导思想](../ARCHITECTURE.md#架构指导思想)

| 数据 | 责任与寿命 | 相对现状的提议 |
| --- | --- | --- |
| `SoundGraph` | 稳定节点、精确模块版本、连接、时序、种子、输出及编辑权限语义。 | 保留已知字段。支持针对版本化复合模块的节点实例，增加具名资源绑定和可选图级公开参数引用。 |
| `SoundAsset` | 可复用的定义。用 ID 与版本定位，持有图、公开接口、依赖、资源清单和可序列化元数据。 | 新增发布边界。工程内嵌定义可以随文件保存，外部依赖通过精确版本解析。 |
| 编辑器工程封装 | 布局、视图、显示名称，以及本地嵌入资产字节。 | 继续由应用维护。绑定迁移后按稳定资源 ID 定位。独奏、撤销栈、画布滚动和运行实例由宿主内存管理。 |
| `ExecutionPlan` | 编译后的只读拓扑和路由、参数槽、调度事件及资源描述。可按快照身份复用。 | 首版为进程内数据，不作为工程文件或跨语言 ABI。 |
| `SoundInstance` | 一次运行的参数、随机状态、播放时钟、待处理事件、节点和后端资源。 | 多个实例可共享只读计划，每个实例持有自己的可变状态和停止句柄。 |

资源绑定建议使用 `{ nodeId, slotId, resourceId }`。资源清单用稳定身份、内容哈希和类型描述依赖。宿主负责提供可读数据和解码能力。模块、资源和公开参数的 ID 有各自作用域。公共值只使用可序列化数据，UI、模型供应商接口、浏览器节点、函数与缓冲状态留在各自宿主。

### 端口与调制

端口描述应提供稳定 ID、方向、信号分类、单位及更新语义。音频端口增加声道能力，例如单声道、立体声或跟随输入。首版端口连接沿用一个来源，混音通过多个显式输入完成。实例参数改变有效输入时，SDK 和验证使用同一个实例能力查询。旧端口通过模块版本绑定到现有语义，保留 Web Audio 声道行为。

| 类型 | 约定 | 首版 |
| --- | --- | --- |
| Audio Signal | 连续采样，按采样率更新，声明声道。 | 支持现有单／双声道音频。 |
| Control Signal | 连续控制值，描述单位、范围、调制目标和更新速率。控制速率逐处理块更新，音频速率逐采样更新。 | 兼容旧 LFO 到 Gain 的乘性调制。新的调制目标和后端速率能力分批验收。 |
| Scalar Value | 构图或实例设置时提供的值，可用于配置与公开参数。 | 首版通过公开参数赋值；通用标量连线后续验证。 |
| Trigger / Event | 有位置的一次事件。相对实例起点记秒，同刻顺序稳定。 | 沿用时间线开门／关门。节点间事件传播留到后续。 |
| Gate | 有初始值与持续状态的开关信号。 | 旧 Gate DSP 节点继续接受事件。通用 Gate 端口留给持续实例阶段。 |

端口校验同时检查方向、信号种类和模块声明的单位、声道、更新速率。不同类型的桥接使用显式转换节点或已披露的适配策略。例如 `MonoToStereo` 与 `TriggerToGate` 各有确定语义。模块级配置的参数设置、处理块级调制和采样级调制分别由配置、调制路由和运行能力检查负责。当前的 Web Audio `AudioParam` 速率可作为实现依据，声道和速率约定由 ANAE 自己的公开描述固定。 [Web Audio AudioParam 规范](https://www.w3.org/TR/webaudio-1.0/#AudioParam)

### 子图与发现

建议新增数据式 `SubgraphDefinition`，包含模块 ID、版本、可编辑内部图、输入／输出绑定、公开参数和精确的依赖。调用图继续用 `moduleId@moduleVersion` 引用它。注册表能区分原生 DSP 定义和子图定义，并给 SDK 返回同样可读的外部端口及参数。UI 可从定义打开子图。首版可通过导入定义、公共查询和放置现有实例完成闭环，后续再提供选择多个节点自动封装和可视化展开。

首版可限制为最多一个音频输入和一个音频输出，以基本节点组成一层子图。外部输入绑定到一个尚未连线的兼容内部端口，输出指向一个有效内部输出。需要扇出时使用内部合法节点，验证同时检查外部端口的方向、绑定冲突和可达性。目录中的精确版本依赖先解析完整性，再检查定义间循环及展开深度。每份实例从自己的路径得到局部节点和事件 ID，使用元组编码避免字符串拼接冲突。编译结果保留源码路径，供错误定位和编辑器显示，不把展开的内部 ID 写回调用工程。后续可增加嵌套、多端口和插槽式资源。 [Shader Graph Sub Graph 参考](https://docs.unity3d.com/Packages/com.unity.shadergraph@17.0/manual/Sub-graph.html)

### 公开参数

公开描述包含稳定 ID、名称、用途、类型、单位、默认值、范围，另附映射、可自动化、可实时改动及平滑能力。映射以内部节点路径和参数 ID 定位。应用或 SDK 浏览时可列出参数，游戏对象以后只需写 `rpm`、`load` 或 `wear` 等公开 ID。

首版采用有限数值和线性映射。一个参数可映射多个目标。映射两端以及默认值必须落在目标约束内。重复写同一目标、目标缺失、覆盖已有同目标自动化与越权变动都返回具体错误。图上的公开值作为实例节点参数存储，编译/实例化生成隔离覆盖值。项目宏与子图公开参数复用描述和映射规则。图上修改走原子命令和撤销。实例初始覆盖只影响单次运行。曲线映射、运行中更新和平滑先留接口语义，首版能力明确报告为待支持。

短音用例由 `osc → level → envelope → output` 组成。现有图需要在 `osc.frequency` 和 `level.gain` 上分别设值。拟议子图的模块 ID 可为 `anae.example.energy-pulse@0.1.0`。它公开 `pitchHz` 映射到 `osc.frequency`，公开 `intensity` 将 0–1 映射到 `level.gain` 的 0–0.6。衰减曲线留在 `envelope` 节点。宿主图中的两个调用点可以共用该定义，各自保存公开参数和独立运行状态。

### 验证、编译与执行

1. 读入并按版本校验结构。以同一份模块、端口和参数描述验证语义，识别缺失依赖、无效映射和受保护编辑。保留图可编辑但暂未连输出的状态。
2. 开始执行时解析精确版本与资源，展开子图，绑定实例有效端口。验证输出可达、图和定义都无环，按拓扑处理。生成只读计划，包含规范化节点、路由、参数槽、种子策略、稳定时序和后端能力需求。现有图级 DAG 规则保留。以后支持反馈时要定义延迟、初始状态和执行周期。内建 Delay 中的回授作为该节点的私有实现继续使用。
3. Web Audio 适配器在计划上验证能力，复用现有振荡、效果和 WAV 编码。计划共享的键可取快照内容身份、准确依赖及影响拓扑的配置。后端能力相关部分另外纳入采样率、声道和能力版本。相同图 ID 和修订号可能来自不同工程，缓存应能区分。
4. 由宿主管理实例创建、结束与释放。实例的值和事件在创建时隔离。每个后端拥有内部节点及缓冲区，停止和释放可重复调用并有可观察结果。旧试听适配器保留单次播放手感和保护增益。离线渲染长度仍是调用者的选项。种子显式传入时，应在相同后端和配置下重现。旧图保留既有随机序列与同刻事件次序。

Web Audio 是首个实际后端。后续 Runtime 以能力报告和后端对照样例验证 Native DSP、WASM 或宿主集成。游戏实例执行确定性的 DSP，可由宿主通过公开参数驱动。实时路径须独立验证参数平滑、采样率、缓冲区、音频线程分配与阻塞约束。程序设计阶段可接入 Agent。Faust 或语言迁移须经单独技术验证与 ADR。

### 包内原型记录（未批准）

- M2-45b／M2-27b 在 `packages/soundgraph/src/subgraph.ts` 验证了零输入单输出子图：调用节点暂存于 `SoundGraph.nodes`，展开节点使用 `sg-<调用>-<局部>-<hash>`、连接使用 `sgc-…` 的稳定合法 ID；节点、连线、宏目标、宿主连线和最终输出共用 `subgraphNodeId`／`subgraphConnectionId`。展开结果通过 0.2.0 JSON Schema，直连输出会重写到内部输出端点。
- 公开参数首版是有限数值和线性映射 `internal = offset + scale × public`；`pitchHz` 映射频率，`intensity` 同时映射增益参数和包络首点。首次展开补默认值；部分编辑只生成调用方提供参数的目标操作，未提供的强度和包络保持不变。宏修改转换成现有 `parameter.set`／`envelope.set` 批次，锁定目标时整批拒绝。
- 正式保存候选：调用节点留在 SoundGraph、工程包装 sidecar（推荐过渡）、或 SoundGraph 0.3.0 一等子图节点。M2-46 已实测 sidecar 候选：`format=anae-subgraph-candidate`、`fileVersion=3`、携带调用宿主图、布局和所需定义，读取时展开；保存重开后 WAV 逐字节一致。
- M2-46b 在打开阶段校验原始图字段、有限数值参数、连线和时间线，`null` 参数、缺字段和损坏空图被拒绝；合法空画布／无输出草稿保留。M2-47 把读写器移到 `apps/anae-editor/src/subgraph-project.ts`，只在 `?trial=subgraph` 试用入口识别；默认入口遇到候选文件会提示切换。试用时调用图保留在画布，合成模块描述供 SDK 编辑，试听／时长／导出展开后走执行计划，保存仍写调用图和定义目录。
- 旧 0.1.0／0.2.0 工程无子图字段时继续按现有路径读取，不自动迁移；未知候选版本、缺失定义或版本不匹配拒绝读取且保留当前工程。

### v4 正式工程格式

- v4 使用 `format: "anae-project"`、`fileVersion: 4` 的工程包装，字段为 `graph`（调用图与宿主节点）、`layout`、`nodeNames`、`sampleBindings`、`assets`、`subgraphDefinitions`。调用节点精确引用内嵌定义；展开图按需生成，不保存为作者数据。
- 兼容矩阵：v1／v2 沿用默认读写路径；v3 试用候选从子图试用入口读取并保持试用保存；v4 从普通入口读取并另存为 v4；未知版本拒绝读取并保留当前工程。v4 不自动降级到 v3。
- 名称、布局、素材绑定和素材字节按 v2 字段无损保留；调用 ID、公开参数、定义版本和布局在 v3 → v4 迁移中保持不变。变更仅限工程包装，公共 SoundGraph 仍为 0.2.0，SDK 入口不变。
- 变体种子和候选轨迹不进入首版 v4；采纳后的参数已写入调用节点。若以后保留变体历史，应作为可选、无运行语义的编辑器元数据另议。
- 迁移校验：v3 中残留采样节点但没有素材字节／绑定的文件拒绝迁移，诊断带节点路径；v4 深度校验名称、布局、绑定、素材编码和引用，v2 的缺失素材恢复行为保留。只读样例和测试见 ADR 0005。
- 子图首版只允许零外部输入、单音频输出、同层、两个公开数值参数，不含采样、嵌套和事件依赖；被调用定义内部出现采样节点时展开、迁移和 v4 读取都拒绝。顶层采样按普通工程规则工作。用户从选区封装的定义沿用这一边界。
- 完整提案、字段、打开／保存／另存矩阵、Studio 与第三方工具影响、审批和回退见 ADR 0005；只读迁移测试见 `tests/anae-editor/formal-project.test.ts`。

## 版本与迁移

图 Schema 仍使用 0.2.0，不为编辑器布局、名称、素材绑定或子图目录扩张。v4 工程包装使用 `fileVersion: 4`（`format: "anae-project"`），v3 保留为试用候选格式。图、封装、模块、插件 API 和命令流分别评审，实施阶段确定哪些一同变更。既有封闭 Schema 与示例不改写。0.1.0 与 0.2.0 的读入转换须保持模块版本、输出、端口、时序、参数、锁、素材身份和工程修订。以旧版进入的命令兼容会话保留现有规则。 ADR 0005

迁移器输出新数据与诊断，损坏文件保留当前工程。无法验证的旧 `sampleId` 或缺失字节继续呈现缺素材。导出旧版只在语义能完整表示时允许。实施前准备基于相同浏览器、采样率和种子的旧工程 WAV 对照。版本、接口声明、Schema、示例、契约测试和消费者迁移说明在同一评审中更新。 分阶段迁移和验收

## 第二批候选：事件连线、子图事件边界与嵌套（M1-06／M2-R-11／M2-R-12）

- **M1-06 事件语义**：`anae.event-source@0.1.0` 是确定性定时生产者（`atSeconds`、`intervalSeconds`、`count`，输出无载荷 `event`）。Gate 同时消费 `graph.timeline` trigger 与事件连线；同刻顺序为时间线先、连线后（后者生效）；重复/分发/停播/复播按同一图快照重新编译。事件 payload 不支持：时间线事件出现 `payload`/`data` 字段时返回 `UNSUPPORTED_CAPABILITY`。SoundGraph 0.2.0 与工程 v4 不改；能力查询新增加性 `ExecutionCapabilities.nodeEvents`（`eventData.status: "unsupported"`）。
- **M2-R-11 子图事件边界**：事件输入/输出端口通过既有端口映射展开；宿主事件连线与指向 call 事件输入的 timeline trigger 在展开时重写为内部事件目标，多目标按端口 targets 顺序生成稳定 `sge-` 事件 id。展开后是普通节点/连线/timeline，渲染器不需要子图专用分支。
- **M2-R-12 嵌套与精确版本**：定义可按 `id@version` 精确引用其他定义，展开支持任意深度（默认 maxDepth 8、每定义 400 节点、总展开 2000 节点）。展平算法保持 `subgraphNodeId` 单层展开 ID 不变；新增 `expandSubgraphsWithSources` 返回 `SubgraphNodeSource[]`（展开节点 → 定义版本、实例路径、局部节点 ID），用于诊断与查询。参数/控制/事件/自动化沿实例树复合；递归与循环返回 `INVALID_GRAPH`，超限返回 `UNSUPPORTED_CAPABILITY`。
- 以上均为候选：待 Developer A 评审 `anae.event-source` 定义、事件能力字段、`SubgraphNodeSource` API 与嵌套限制值；评审通过前不改现有已批准字段语义。

## 第二批候选：子图内部采样（M2-R-13a）

- 子图定义新增 **0.3.0**：在 0.2.0 字段基础上增加可选 `samples: readonly { localNodeId: Id; assetId: Id; name?: string }[]`，用于声明定义内部 `anae.sample-player` 节点引用的内容素材。0.1.0／0.2.0 的读取、保存与语义不变；0.2.0 定义中出现 sample-player 仍拒绝，0.3.0 定义必须为每个内部 sample-player 声明一条 samples 条目。
- `assetId` 是内容身份（沿用 05f 的内容校验），素材字节与 assets 仍存于工程 v4 的 `assets`；定义只携带引用与传递依赖，工程封装**保持 v4**（旧读取器对 0.3.0 定义明确拒绝，不会静默丢字段；实测 0.2.0+samples 会被上一批读取器静默丢弃，因此不采用“0.2.0 + 可选字段”方案）。
- 展开时按每个展开节点的定义来源注入会话 handle（`ExpandSubgraphOptions.sampleHandles`，key 为 `definitionId@version\0localNodeId`），引擎以 handle 解析素材；同一不可变 PCM 的两个实例各自持有独立 buffer source、参数与播放状态。素材缺失／未知 assetId／定义版本与 sample 声明不匹配在打开或执行准备阶段给出定位诊断。
- 候选 API 变化：`ExpandSubgraphOptions.sampleHandles`；`openTrialEngine(graph, catalog, bindings, sampleAssets)` 第 4 参（向后兼容）；`SubgraphNodeSource` 保持 12 的字段，采样来源通过定义 0.3.0 的 samples 条目关联。均为候选，待 Developer A 评审后再进入公共契约。
- 未覆盖：`anae.sample-player@0.2.0` transport（start/stop/loop/retrigger）未实现，13b 需评审后再补；嵌套定义的素材依赖闭包未完成（M2-R-12 遗留）。

## 第二批收尾候选：嵌套深度、采样 transport 与会话素材（12a／13b／13c）

- **M2-R-12a 深度语义**：嵌套深度按实际实例深度 + 定义子树高度判定，与定义目录顺序、缓存复用和兄弟实例共用依赖无关；默认 `maxDepth 8`（含根的 9 层链在边界内，10 层链在两种目录顺序下都拒绝）。展平缓存只保存与实例深度无关的子树结果，使用时重新核对整条子树。
- **M2-R-13b 采样 transport**：新增 `anae.sample-player@0.2.0`（`start`/`stop` event 输入、`loop` 0/1 参数）。无 start 连线时保持 0.1.0 的自动开始行为；start 触发播放、stop 停止、loop 循环到 stop 或渲染窗口结束、再次 start 复播；同刻顺序沿用 M1-06（时间线先、连线后）。0.1.0 定义与旧 v4 工程保持原行为；同一 PCM 的多个实例状态相互独立。
- **M2-R-13c 会话素材规则**：打开 v4 工程时，宿主采样绑定与 0.3.0 定义内部 `samples[]` 只从本文件 embedded assets 解析，不读取会话中其他工程留下的素材缓存；缺素材在冷/热会话给出同一诊断（打开提示 + 渲染定位 `INVALID_GRAPH`）。另存 v4 时按全部定义（含多层嵌套）的 `samples[]` 闭包嵌入 assets。候选纯函数 `resolveFormalProjectSampleUsage(project, resolvedAssets)` 位于编辑器工程模块，供打开路径、证据渲染装置和测试共用。M2-R-13d 补充：v4 内嵌素材的**声明 ID 是文件内别名**，解析范围是本文件已核对素材；查找顺序为“本文件声明 ID → 本文件内容 ID”，同一内容被多个声明 ID 引用时只登记一个内容 ID，另存时槽与 binding 归一为内容 ID；不读取会话素材缓存，真正缺素材的冷/热诊断保持一致。

## 第三批候选：公共子图文档、v4 公共读写与统一目录（M2-R-14，2026-12-06）

- **文档模型**：`SubgraphDocument = { graph, subgraphDefinitions, assets?, layout?, nodeNames?, sampleBindings? }`
  是公共作者文档；`V4Project` 是批准包装 `format: "anae-project"`、`fileVersion: 4`。定义仍是精确 `id@version`，
  展开图按需生成、不保存为作者数据。
- **定义版本语义**：实例使用中的定义只允许 description 与端口 displayName/description 原地修改；端口/映射/参数/节点/采样槽
  等结构变更返回 `LOCKED_SCOPE` 并要求新版本。`planDefinitionUpgrade` 给出受影响 call、不可兼容项（带 `path`）和显式
  `graph.apply` 操作；`call.upgrade` 把版本切换纳入同一原子文档提交，恢复 output 与 timeline。已有实例不会静默升级。
- **v4 公共读写**：`parseV4Project` 先按字段白名单拒绝未知字段（避免旧读取器静默丢字段），再按精确版本校验定义、
  宿主图与 metadata 引用；v1/v2 与 v3 试用格式返回 `UNSUPPORTED_CAPABILITY` 边界诊断，读取/迁移仍归 M2-R-10 宿主。
  内部 `samples[]` 引用未内嵌素材时给出定位警告但不阻止读（执行准备再定位缺素材），与 13c/13d 规则一致。
  `serializeV4Project` 要求定义 `samples[]` 的素材闭包已内嵌，否则拒绝保存（避免丢声音）；输出是现有编辑器可读的
  v4（Chrome `formal` 模式实跑验证）。
- **素材解析公开形态**：`resolveV4ProjectSamples(project, resolvedAssets)` 只从本文件已核对素材解析，顺序为
  “本文件声明别名 → 内容标识”，选中素材按内容身份登记；返回注入 handle 的宿主节点、remappedDefinitions、
  `definitionId@version\0localNodeId` → handle 表、以及 `missingBinding`/`missingInternalSamples`。
  公共解码器支持 PCM16 WAV；MP3 等容器由宿主通过 `options.decode` 提供解码结果。
- **统一目录**：`listUnifiedModuleCatalog` 从同一入口发现内建模块、插件清单模块（声明 backend/realtime/offline/category）
  和子图定义（结构、内部节点/连线、精确依赖、采样内容 ID），分 `structure/declared/measured/labels` 四层。
  `measured` 与 `listModuleCatalog`/`queryModuleBehavior` 同一答案；子图条目固定 `structural`，不得冒充实测。
  结果深拷贝 + 深冻结。
- **执行**：`prepareSubgraphDocumentExecution` 注入定义内采样与顶层绑定的会话 handle，严格展开 required 输入与样本，
  生成公共 `ExecutionPlan`；`renderSubgraphDocument`/`startSubgraphDocumentPreview` 接受结构化 plan renderer，
  SDK 不新增对渲染包的依赖。以上均为候选，提案见
  M2-R-14 提案。

**M2-R-14a 兼容补充（候选）**：公共 v4 读取接受已批准的 0.1.0 定义冻结形状（顶层 `output:{nodeId,portId}`、`outputs[]` 无 `source`）与端点 `targets:[{nodeId,portId}]`，读取时按 soundgraph 归一语义转成统一 0.2.0 端口视图（0.3.0 保留 `samples[]`/schemaVersion）；公共写出以归一形状为规范，0.1.0 定义语义等价升级为 0.2.0（字节会变），未知字段仍拒绝。展开图与原文逐字段相同，现有 app reader 仍可读写出结果。

## 第三批返修候选：v4 旧定义形状保留与可选布局（M2-R-14c／10a，2026-12-06）

- **默认另存保留旧定义格式**：批准 v4 可包含 0.1.0/0.2.0/0.3.0 定义。公共 reader 返回统一端口运行时视图，同时把
  原始定义形状作为 in-memory provenance（`definitionFormats`）保留；默认 `serializeV4Project`/`documentToV4Project`
  对未迁移定义按原 schemaVersion 与字段形状写出（0.1.0 顶层 `output`、`outputs[]` 无 `source`，0.2.0/0.3.0 原样，
  0.3.0 保留 `samples[]`）。只有显式 `migrateDocumentDefinitions(document)` 才把 0.1.0 归一为语义等价 0.2.0。
  provenance 不写入文件；定义被原地 presentation 编辑时安全合并回原形状，结构修改要求显式新版本（14b 版本锁）。
  已发布旧读者 `50cc31d7`/固定读者 `2a0de26` 对 0.1.0 原文与公共另存均接受；当前 reader 展开图/素材/WAV 一致。
- **可选 `definitionLayouts`（10a）**：v4 顶层可选
  `definitionLayouts: Record<"definitionId@version", Record<localNodeId, {x, y}>>`，用于保存子图内部节点布局。
  reader 严格校验并保留，writer 仅在非空时写出，不含该字段的文件默认写回不新增；严格未知字段策略不变。
  已发布旧读者接受含该字段文件但其自身另存丢弃该字段（additive 兼容；旧版另存丢布局为已知边界）。
- 以上为候选，待 Developer A 评审默认保留/显式迁移语义、provenance 公共形态与布局字段；提案见
  M2-R-14 提案 §11/§12。

## 第三批评审结论

Developer A 已批准第三批有关公共 SDK、版本与撤销、v4 默认另存和内部布局的条款。旧版 Studio 打开原本兼容的工程后再次另存会丢失子图内部布局。以批准记录和 14d、14e 的补充约定为准。 评审记录
