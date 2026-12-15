# ANAE 工程创作历史契约 · v1

> **状态：草案 v1（M3-02a 交付），由 M3-02b 实施。**
> 本文件定义“工程创作历史”的工程身份、工程旁存储布局、数据格式、读写规则、保存失败与迁移策略，以及 02b 所需的最小接口。02a 只交付本契约、JSON Schema
> [`schemas/agent-project-history.v1.schema.json`](schemas/agent-project-history.v1.schema.json)、合成样例与纯标准库测试（见
> [样例与测试](#7-合成样例与验收矩阵)），**没有接入生产读写**：`apps/anae-editor`、`services/anae-api`、`packages/anae-core` 的现有打开、保存、会话和工程文件格式保持原样。
> 02b 以本文件为准；实施中发现契约需要调整时，先记录偏差并回写本文件“变更记录”，不得静默绕过。

关联文档：M3 操作表
[plan/m3.md](../development/tasks/plan/m3.md)「工程创作历史」、
[M3-02 联合任务](../development/tasks/m3-02-sdk-programming.md)、
[M3-02a 细则](../development/tasks/m3-02a-project-history.md)、
工程 HTTP 契约 [anae-http-api.md](anae-http-api.md)、
模型 Provider 契约 [agent-model-provider.md](agent-model-provider.md)、
执行事件契约 [agent-execution-events.md](agent-execution-events.md)。

开工基线（2026-12-13）：分支 `feat/m3-01-model-provider`，HEAD `4b3e4e8`，工作区含 M3-01/M3-02 文档改动，保留不动。

## 0. 术语与不变量

| 术语 | 含义 |
| --- | --- |
| 工程文件 | `.soundgraph`（或旧的 `.soundgraph.json`），`format: "anae-project"`、`fileVersion: 4` 的 v4 工程；**声音程序唯一权威来源**。 |
| canonical project path | 工程文件的规范化绝对路径：解析真实路径后按文件系统大小写规则归一（见 §2.1）。 |
| project-key | `ph-` + `sha256(UTF-8(canonical path))` 前 16 个 hex 字符，用作历史目录名（见 §2.2）。 |
| history bundle | 工程旁的 `project-history.v1.json`，记录用户可见的创作过程（会话、运行、草稿、预留检查点）。 |
| 归属（binding） | 一条历史是否属于当前工程：project-key、canonical path、graphId 与当前工程会话一致。 |
| run | 一次模型调用（对应 M3-01 `run-…`）；本契约只存最小执行摘要。 |
| draft | 一次宿主校验过、展示给用户的受限编辑提案；应用与否是普通工程事务。 |
| checkpoint | M3-11 的历史检查点；v1 预留，必须为空。 |

不变量（02b 及以后所有实现必须保持）：

- **I1 工程权威**：工程文件是声音程序唯一权威。历史缺失、损坏、只读都不影响工程打开、渲染、保存。
- **I2 历史分离**：历史只存工程旁 `.anae/`；`.soundgraph` 不新增任何历史字段，Core/SDK/Runtime 离开 `.anae` 仍可独立使用工程。
- **I3 归属唯一**：历史身份由 canonical path 决定；无法确认归属时视为“无历史”；**绝不把 A 的历史显示给 B**。
- **I4 隐私最小化**：只存用户可见文本、结构化方案、执行证据和版本引用；排除隐藏推理、API key、请求/响应头、原始网络日志、附件内容。
- **I5 读取无副作用**：读取永不修改、删除、修复历史文件；损坏/未知版本/绑定不符/超大文件都返回“无历史 + 诊断”，工程照常打开。
- **I6 写入原子且不越界**：临时文件 + `os.replace` 原子替换，失败保留旧文件；禁止整目录递归删除；清空只允许删除/截断当前 key 的历史文件。
- **I7 保存优先**：工程保存成功但历史写失败时，工程保留、历史标记待重试，不回滚工程；工程保存失败时不写历史。
- **I8 版本化**：格式带 `version`；未知版本只读忽略，不猜测、不静默迁移、不改写。
- **I9 回看 ≠ 模型上下文**：历史用于 UI 回看/审计；重开不自动执行、播放或发送模型请求，新对话首条请求不带旧上下文。
- **I10 不伪造**：`checkpoints` 在 v1 必须为空；任何未发生的操作、未产生的评价/检查点都不得写入。

## 1. 目标与非目标

**目标**：用户将来打开工程时能找回该工程的创作过程；单独交付声音资产时默认不携带隐私历史；同目录多工程、另存为、移动/复制工程文件相互隔离；历史异常不阻塞工程；给 02b 一份可直接实现、可验收的契约与样例。

**非目标（留给后续任务）**：完整历史浏览/版本回滚/恢复检查点（M3-11）；SoundPlan 持久化（M3-04）；评价与优化记录（M3-07/08）；跨工程历史索引；云同步/加密（本版依赖操作系统文件权限）；把历史自动注入模型上下文（如需，由 M3-02c 起另行设计并评审，不得顺手开启）。

## 2. 身份与归属

### 2.1 canonical project path（规范化绝对路径）

历史身份**只**由工程文件路径推导，不依赖文件名、graphId、临时 `sessionId`、Studio 的“上次对话”或 localStorage。

算法（必须与 M2.5-08a 的工程路径身份一致，见 `services/anae-api/app.py` 的 `canonical_path` 与 anae-http-api.md「Project path identity and ownership」）：

1. 输入是服务端已解析的工程路径（API 边界可先展开 `~`；**落盘的 `project.path` 必须是绝对路径**）。
2. 解析真实路径：绝对化、解析符号链接/Windows 联接点、消除 `.`/`..`、相对路径按服务端工作目录或 `ANAE_SESSIONS_DIR` 解析（同 `app.py::resolve_path`）。
3. 按文件系统大小写规则归一：Windows 用 `os.path.normcase`（小写、`\` 分隔）；POSIX 不变。
4. 以 UTF-8 编码得到用于哈希的字节串。

等价写法：`os.path.normcase(os.path.realpath(os.path.abspath(path)))`（Windows 上 `str(Path(path).expanduser().resolve(strict=False))` 再 `normcase` 等价）。`relative`、`a/../b`、大小写不同、`\` 与 `/` 混写、`Path` 对象等写法必须收敛到同一个 canonical path；因此 `one.soundgraph.json` 与 `./one.soundgraph.json` 是同一身份（与工程会话的 canonical 身份一致）。

**服务端持有唯一权威**：Studio 不得自行猜测 key 或拼接历史路径；02b 中“把历史写到哪”完全由服务端根据 session 的工程路径计算。

### 2.2 project-key

```text
canonical = canonical_project_path(project_path)          # §2.1，UTF-8 字符串
digest    = sha256(canonical.encode("utf-8")).hexdigest()  # 64 个 hex 字符
project-key = "ph-" + digest[:16]                          # 19 个字符
```

- 固定格式：`^ph-[0-9a-f]{16}$`；18 位小写 hex 前缀（64 bit）。不包含 `/`、`\`、`..`、空白或大小写变体，**不得**把客户端提供的 key 当作路径段使用。
- 碰撞：64 bit 前缀对本机工程数量足够；v1 不实现碰撞合并。真正的归属校验同时检查 canonical path 与 graphId，因此即使发生碰撞也不会把另一工程的历史判定为“确认”。
- 同一目录下两个工程文件（`metal.soundgraph`、`wood.soundgraph`）必须得到不同 key；同名文件在不同目录、`.soundgraph` 与 `.soundgraph.json` 也必须是不同身份（路径不同）。
- 固定测试向量（`tests/agent-history/test_identity_rules.py` 实际校验）：

| 平台 | 工程路径（canonical 前） | canonical path | project-key |
| --- | --- | --- | --- |
| Windows | `C:\Projects\ANAE Demo\metal.soundgraph` | `c:\projects\anae demo\metal.soundgraph` | `ph-f015997e649b3de6` |
| Windows | `C:\Projects\ANAE Demo\wood.soundgraph` | `c:\projects\anae demo\wood.soundgraph` | `ph-4cecdf9db76bf731` |
| Windows | `C:\项目\金属 碰撞.soundgraph` | `c:\项目\金属 碰撞.soundgraph` | `ph-ff08979912d054f9` |
| POSIX | `/projects/ANAE Demo/metal.soundgraph` | 原样（大小写保留） | `ph-7a6a88263ee61ca3` |
| POSIX | `/srv/anae/金属.soundgraph` | 原样 | `ph-69fcb0d5b76dc80f` |

### 2.3 工程文件、图身份、会话与历史的对应关系

| 对象 | 现存储位置 | 生命周期 | 与历史的关系 |
| --- | --- | --- | --- |
| 工程文件（图、定义、布局、素材绑定） | `.soundgraph` v4，SDK `write_text_atomic` 原子写 | 永久，用户保存 | 权威；历史**只**引用它，不复制图 |
| `graphId` | 工程文件内 `graph.graphId`，随保存持久 | 由工程文件决定 | 历史 `project.graphId` 必须与会话当前 graphId 一致才确认归属 |
| `graphRevision` | 工程文件内（SDK 持久化） | 随提交递增 | 历史不存 bundle 级修订 watermark；`draft.baseGraphRevision` 仅作顾问信息（§4.6） |
| `definitionRevision` | 会话内存，重开重置（anae-http-api.md） | 会话级 | 与历史无关 |
| `sessionId` | 服务端进程内，关闭/重开即失效 | 会话级 | 绝不作历史身份；重开工程会得到新 session |
| conversation / message / run / draft | M3-01 服务端内存（重启丢失） | 进程级 | 02b 在工程保存/清空时写入历史，使它们在重开后可见 |
| 历史 bundle | 工程旁 `.anae/history/<key>/project-history.v1.json` | 与工程目录同生命周期 | 回看记录；不是工程权威、不是备份、不是模型上下文 |
| checkpoints | v1 无（预留） | — | M3-11 用新版本扩展，v1 必须为 `[]` |

现状审计（02a 只读核对，02b 才改）：

- `apps/anae-editor/src/studio/store/projectStore.ts`：`bootstrap()` 每次启动创建 starter 工程；`openProjectPath()` 走 `POST /projects/open`；`saveProject()`/`saveProjectAs()` 最终都调用 `persistProjectFile()` → `POST /projects/{sid}/save`，成功后才更新 `projectPath`；规范化函数 `normalizeProjectPath()` 只在客户端补 `.soundgraph` 后缀，不做 canonical 化（canonical 由服务端做）。
- `apps/anae-editor/src/studio/agent/useAgentChat.ts`：会话只把 conversation id 放进 localStorage（`anae.agentConversationId`），消息内容存服务端内存；刷新/重启会丢（M3-01 过渡行为）。
- M3-05a：`GET /agent/edits` 与历史合并按工程身份的历史代际/清空墓碑过滤；`DELETE project-history` 递增代际并丢弃内存记录（返回 `historyGeneration`/`clearedEditIds`）；`edits[]` 的展示历史与模型指代解析分离（`select_reference_edit`）。证据：tests/iterative-edit/test_edit_isolation.py。
- `services/anae-api/app.py`：`POST /projects`、`POST /projects/open`（canonical path 幂等复用 + `reused`）、`POST /projects/{sid}/save`（canonical path 所有权，跨会话 423 `LOCKED_SCOPE`）、`ANAE_SESSIONS_DIR` 路径根与逃逸拒绝。
- `packages/anae-core/python/anae_core/project_v4.py` 与 `anae_sdk/project_io.py`：v4 严格读写，未知字段拒绝；SDK 原子写（临时文件 + `os.replace`）。历史**不得**改动这两个模块的格式与行为。

### 2.4 生命周期与归属判定矩阵（正反例）

| 场景 | 工程文件 | 历史目录/文件 | Studio 行为 | 依据 |
| --- | --- | --- | --- | --- |
| 新建、未保存 | 不存在（内存 starter） | **不写**任何 `.anae` | 会话仅在内存；刷新后空白；首次保存才绑定 | §3、§5.3 |
| 首次保存 | 写到用户选择的路径 | 保存成功后用**保存响应返回的 canonical path** 绑定并写历史 | 保存后历史开始持久；刷新可恢复 | §6.1 |
| 打开已保存工程 | 读取 v4 | 由 session path 计算 key，读取对应文件 | 只显示绑定确认的历史；读不到时空白 + 非阻塞提示 | §5.1 |
| 刷新页面 | 重新 `POST /projects/open`（同一 canonical path 复用 session 或新建） | 重读该 key | 已确认归属才恢复；不得自动发模型请求/播放 | §5.1、I9 |
| 服务重启 | 重新 open | 重读该 key | 会话/运行内存副本丢失，历史（若已保存过）可恢复 | §5.1 |
| 工程改名 | 新路径 | 旧路径 key 的历史留在原目录 | 新路径=新身份，显示空白；旧历史不自动跟随 | §2.1、I3 |
| 移动/复制工程文件 | 新路径 | 不复制/不跟随 | 视为新工程；用户可重新对话或（将来）手动迁移 | I3 |
| 另存为 | 先保存到新路径 | 以新 session 路径写入/复制一份 rebind 后的历史 | 新工程从本次保存时的历史开始，之后两边独立 | §2.4.1 |
| 同目录双工程 | 两个文件 | 两个 key，互不读取 | 切换工程显示各自历史 | §2.2 |
| 同路径两个标签页 | 服务端一个 canonical 会话（`reused:true`） | 同一 key | 历史写入以 session 为准；保存冲突返回 423；历史 stale 写 409 | §5.5 |
| 外部覆盖工程文件（graphId 变化） | 文件被换成另一个工程 | 旧历史仍在磁盘 | graphId 不符 → 无历史（宁缺勿错）；不自动重绑 | §5.1 |
| `.anae` 被删除 | 不变 | 无 | 空历史；工程照常 | §3 |
| 历史损坏/未知版本 | 不变 | 文件保留 | 空历史 + 提示；绝不删除/修复 | §5.1 |
| 只读目录/卷不可写 | 工程可正常打开、另存 | 历史不可用 | HISTORY_UNAVAILABLE 提示 + 工程继续；保存工程不受影响 | §5.4 |
| 无法确认归属 | — | — | 视为无历史 | I3 |

**2.4.1 另存为规则**：先保存工程文件（新路径）；保存成功后，服务端把源 key 的历史复制并重绑到新 key（重算 `project/path/fileName/graphId`，分配新的 `revision`/`writeId`），并在**保存响应**里返回目标工程的历史版本（`history.copied/versionId/revision`）。Studio 随即用这个目标版本以 CAS 写入当前内存中的完整历史（包含尚未落盘的对话、草稿与运行记录），因此 B 包含截至该次保存的全部历史。源工程历史保持原样。写入失败不回滚工程；Studio 明确显示“工程已保存、历史待同步”并提供重试；重试先用 GET 读取目标最新版本并在需要时合并其他窗口记录，再写入。之后两边清空/写入完全独立。

### 2.5 02b 操作表

| 操作 | 02b 目标行为 |
| --- | --- |
| 新建、首次保存 | 新建空白，历史仅在内存；首次保存成功后才出现历史文件。 |
| 保存、打开 | 保存工程成功后刷新历史；打开只读当前 path 的 key，旧工程/无历史正常打开。 |
| 刷新、服务重启 | 仅当工程已保存且归属确认时恢复历史；未保存/无法确认保持空白；不自动执行/播放/发请求。 |
| 另存为 | 按 §2.4.1，复制到新身份，之后互不影响。 |
| 新建对话 | 旧对话保留；新对话首条请求不带旧上下文。 |
| 清空历史 | 用户确认后仅删除当前工程 key 的文件；重新打开不复现；工程、素材、模型设置、其他工程保留。 |
| 导出声音资产 | 默认排除 `.anae/`、历史、提示词和私密信息。 |

**刷新如何识别已保存工程（02b 必须实现，不得靠历史猜测）**：

- 只有“已保存工程”才可能恢复。Studio 可以持久化最后一次成功打开/保存的**工程路径**（不是 conversation id、不是 `sessionId`），刷新时用该路径重新 `POST /projects/open`，成功后再读取历史；路径不存在/格式错误/路径根不允许 → 回到空白新建工程并清空历史显示，不阻塞启动。
- 未保存工程（从未绑定 path）不持久化任何可恢复指针；刷新后必须空白，不得把 starter 工程自动保存或自动绑定历史。
- 恢复后只显示历史，不自动发送模型请求、播放或应用草稿。
- 将来若改用 URL、最近工程列表等其他来源，同样必须经过同一路径打开与归属确认；禁止凭 localStorage 里的 conversation/run id 直接拼接或恢复历史。

## 3. 存储布局

```text
<工程所在目录>/
  metal.soundgraph                         # v4 工程文件（权威，不含任何历史字段）
  .anae/
    history/
      ph-f015997e649b3de6/                 # = project-key(canonical path)
        project-history.v1.json            # 该工程唯一的 v1 历史文件
```

- 历史根固定为**工程文件同目录**的 `.anae/history/`；每个工程身份一个 key 目录、一个版本化文件。v1 **不建索引文件**（避免二次写入不一致；按 key 直接定位）。
- 历史与 `.soundgraph` 完全解耦：不写工程文件，不引用工程内部私有结构；`.soundgraph` 去掉 `.anae/` 后仍可由 Core、Python SDK、Runtime、其他宿主独立使用。
- 文件名为 `project-history.v1.json`；未来版本写 `project-history.v2.json`（见 §3.2），绝不原地改 v1 结构。
- 旧 `.soundgraph.json` 与新 `.soundgraph` 是不同路径 → 不同 key，符合“宁缺勿错”。
- 目录权限跟随用户/工程目录；不尝试提权、不降级写到用户主目录、不偷偷换位置。
- `.anae/` 可能被用户纳入版本库；契约不强制 gitignore，但导出/交付默认排除。历史是回看资料，**不是备份**；删除 `.anae` 即丢失历史，工程不受影响。
- 不存音频字节、WAV、素材拷贝、工程快照；`draft.code` 只保留生成的可读 Python 文本（≤128 KiB，见 §4.9）。

### 3.1 目录创建与清空

- 写入时按需创建 `.anae/history/<key>/`（`parents=True, exist_ok=True`）；创建失败 → `HISTORY_UNAVAILABLE`。
- 清空只做两件事：删除当前 key 的 `project-history.v1.json`；随后**只对空目录**执行 `rmdir`（key 目录、`history/`、`.anae/` 任一层为空才删）。**禁止**递归删除、禁止删除当前 key 以外的任何文件、禁止删除工程与素材。
- 读取路径不存在 → 无历史，不创建目录（I5）。

### 3.2 版本与迁移策略

- 读取按 `format` + `version` 分派；`version != 1` → 无历史（诊断 `UNKNOWN_VERSION`），文件保留，不迁移、不改写（I8）。
- 未来升级（如 M3-11 checkpoints）：以 v2 文件并存，读取优先 v2、回退 v1；迁移必须在 v2 写成功后才允许（由用户确认）删除 v1；v1 结构永不被 02b 之后的代码原地修改。
- 历史版本与 HTTP 契约版本（`anae-agent/1`）、工程格式（`fileVersion: 4`）互相独立，不得混用。
- `checkpoints` 字段在 v1 固定为 `[]`；02b 不写内容、不伪造。

## 4. 数据格式 v1（严格字段）

规范定义：[`schemas/agent-project-history.v1.schema.json`](schemas/agent-project-history.v1.schema.json)，JSON Schema draft 2020-12。测试样例与语义校验见 `tests/agent-history/samples.py`。

### 4.1 文件级规则

- UTF-8 文本（无 BOM），一个 JSON 对象；推荐稳定缩进序列化（02b 固定一种即可，字节上限按落盘文件计）。
- **严格字段**：所有对象 `additionalProperties: false`；未知字段使整个文件 invalid → 视为无历史（不静默丢弃）。这同时是隐私防线：`reasoning`、`apiKey`、`headers` 等额外字段无法被“顺手保存”。
- 时间：一律 UTC ISO-8601，`YYYY-MM-DDThh:mm:ss[.fff…]Z`；禁止本地时区偏移；读取方还要校验真实日历值（例如 `2026-13-40` 无效）。
- ID：`^[A-Za-z0-9][A-Za-z0-9._:-]{0,191}$`（M3-01 的 `msg-…`、`conv-…`、`run-…`；draft 为 `draft-…`）。ID 只在**同一 bundle 内**有意义；不得用另一个工程历史里的 ID 解析出内容。
- 数组顺序即展示顺序；不依赖对象键顺序。
- 限额（硬限，写入前校验；超限拒绝，不得静默截断最新内容）：

| 项 | 上限 | 说明 |
| --- | --- | --- |
| 文件 | 2 MiB（UTF-8 字节） | 读取时先 `stat` 再解析；超限 → invalid，文件保留 |
| `conversations` | 50 | 达到上限时整条裁剪最旧会话（连同其 runs/drafts），不得拆会话；仍超文件上限则拒绝并提示 |
| 每会话 `messages` | 200 | 单会话满 200 时 Studio 应新建对话，不得静默丢新消息 |
| `message.text` | 8000 字符 | 与 M3-01 输入上限一致 |
| `runs` | 200 | 超限裁剪最旧；message.runId 允许因此悬空（仅失去链接） |
| `drafts` | 50 | 超限裁剪最旧（连同无主诊断） |
| 每消息 `attachments` | 4 | 只存元数据 |
| `draft.code` | 128 KiB（UTF-8 字节） | 另有 131072 字符的 schema 上限作点位保护；多字节字符必须按字节判定 |
| `title` | 120 字符 | 会话标题 |
| `draft.summary` | 2000 字符 | 用户可见摘要 |
| `draft.operationCount` | 0–128 | 与 M3-02c 单轮操作上限一致 |
| `draft.diagnostics` | 200 条 | 只存公开校验诊断 |

### 4.2 顶层

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| `format` | string | 是 | 固定 `"anae-project-history"` |
| `version` | integer | 是 | 固定 `1` |
| `project` | object | 是 | §4.3 |
| `savedAt` | UTC timestamp | 是 | 服务端写入时刻，仅用于展示/诊断；**不是新旧依据**。同一秒内重复写入时至少 +1 ms，保证可读时间也单调递增 |
| `revision` | integer | 否 | 持久化写入版本：旧文件缺失视为 `0`；每次成功写入 +1。服务端赋值，客户端值被忽略 |
| `writeId` | string\|null | 否 | 每次成功写入必变的 CAS 版本令牌（`^hw-[0-9a-f]{16,40}$`）；旧文件缺失视为 `null`。服务端赋值，客户端值被忽略 |
| `conversations` | array | 是 | §4.4，≤50 |
| `runs` | array | 是 | §4.5，≤200 |
| `drafts` | array | 是 | §4.6，≤50 |
| `checkpoints` | array | 是 | v1 必须 `[]`（M3-11 预留，禁止伪造） |

### 4.3 `project`

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| `key` | string | 是 | `^ph-[0-9a-f]{16}$`；服务端按当前 session 路径重算，客户端伪造值被覆盖/拒绝 |
| `path` | string | 是 | canonical path（§2.1）；读取时重新 canonical 化并比对 |
| `fileName` | string | 是 | canonical path 的 basename；不含路径分隔符；只作诊断/展示 |
| `graphId` | string | 是 | 与 session 当前 graphId 一致才确认；格式同工程 `graphId`（`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`） |
| `createdAt` | UTC timestamp | 是 | 该身份首次绑定历史的时刻（另存为可保留源值，仅诊断用途） |

### 4.4 `conversation` 与 `message`

`conversation`：`{id, title, createdAt, updatedAt, messages[]}`；`title` ≤120 字符；`messages` ≤200。

`message` 字段（严格白名单）：

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| `id` | string | 是 | M3-01 消息 id（`msg-…`） |
| `role` | `"user"\|"assistant"` | 是 | |
| `text` | string | 是 | 用户可见文本，≤8000 字符。**隐藏推理不得拼入**，也不得另行保存 |
| `createdAt` | UTC timestamp | 是 | |
| `status` | enum | 是 | 只存**终态**：`completed`/`cancelled`/`failed`。M3-01 用户消息的 `sent` 在 02b 边界映射为 `completed`；`pending`/`streaming` 是运行时状态，永不落盘 |
| `runId` | string\|null | 否 | 指向本 bundle 的 run；runs 有独立上限，允许悬空（仅失去链接） |
| `model` | string\|null | 否 | ≤200 字符；提供商返回的模型 id |
| `provider` | string\|null | 否 | ≤200 字符；提供商标签（如 `openai-compatible`、`mock`） |
| `usage` | object\|null | 否 | §4.7 计数器；`null` = 未报告 |
| `attachments` | array | 是 | ≤4；只存 `{kind: "image"\|"audio", name}`，**不存内容/路径/URL** |

禁止字段（schema 直接拒绝）：`reasoning`/`reasoningContent`/`thinking`、`apiKey`/`key`/`token`/`secret`、`headers`/`authorization`、`rawRequest`/`rawResponse`/`request`/`response`/`networkLog`、`error` 详情对象、附件 `bytes`/`content`/`path` 等。文本内容本身是用户可见内容（用户可能在正文里粘贴密钥——这是用户文本，不因此拒存；但系统不得把**字段级**秘密写入）。

用户消息的 `status` 固定为 `completed`（用户输入已接受）；assistant 消息按终态写 `completed`/`cancelled`/`failed`（取消保留可见的部分文本；失败只存公开 `errorCode`，不存 provider 错误体）。

### 4.5 `run`（最小执行摘要）

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| `runId` | string | 是 | M3-01 run id |
| `conversationId` | string | 是 | 必须是本 bundle 内的会话（越界引用 → 见 §5.1） |
| `status` | enum | 是 | 只存终态 `completed`/`cancelled`/`failed`；保存时仍在 streaming 的 run 不写 |
| `providerId` | string | 是 | ≤200 字符 |
| `model` | string | 是 | ≤200 字符 |
| `startedAt` | UTC timestamp | 是 | |
| `finishedAt` | UTC timestamp\|null | 否 | |
| `latencyMs` | integer\|null | 否 | ≥0 |
| `firstTokenMs` | integer\|null | 否 | ≥0 |
| `usage` | object\|null | 否 | §4.7 |
| `errorCode` | string\|null | 否 | 只存公开错误码（`^[A-Z][A-Z0-9_]{0,119}$`，如 `STREAM_INTERRUPTED`）；不存错误消息正文/HTTP 头 |

执行事件的完整顺序仍以 [agent-execution-events.md](agent-execution-events.md) 为准；历史只存解释已保存轮次所需的最小事实，不复制事件日志。

### 4.6 `draft`

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| `draftId` | string | 是 | |
| `conversationId` | string | 是 | 必须是本 bundle 内的会话 |
| `baseGraphRevision` | integer ≥0 | 是 | 生成草稿时的工程 `graphRevision`；**仅顾问信息**，是否过期由权威会话修订决定 |
| `status` | enum | 是 | `created`/`applied`/`discarded` |
| `createdAt` | UTC timestamp | 是 | |
| `summary` | string\|null | 否 | ≤2000 字符，用户可见摘要 |
| `operationCount` | integer | 是 | 0–128 |
| `code` | string\|null | 否 | 可读 Python 文本，≤128 KiB UTF-8；**永不执行**，仅用于解释/往返证据 |
| `diagnostics` | array | 否 | ≤200 条，§4.8 |

草稿应用是普通工程事务（写入权威工程文件）；历史只记录“曾展示过什么”，**不是**工程草稿、不是撤销栈、不允许从历史直接回滚工程（M3-11 才设计检查点恢复，且恢复应产生新修订）。

### 4.7 `usage`

```json
{ "inputTokens": 120, "outputTokens": 340, "totalTokens": 460, "reasoningTokens": null }
```

- 四个可选计数器，均为非负整数或 `null`；`null` = 提供商未报告，**读取方必须显示“未知”，不得显示 0**。
- 只存计数器：不存价格、币种、额度、API key、请求 id。`reported`/`synthetic` 等 M3-01 运行时标志不落盘（`mock` 通过 `providerId`/`provider` 识别；未知计数通过 `null` 识别）。
- 键名用 camelCase；02b 从 M3-01 `ModelUsage`（snake_case）映射时只做字段改名，不得补造数值。

### 4.8 `diagnostic`

公开校验诊断（与 `/code/validate` 的投影同形）：`severity` ∈ `error|warning|info`（必填），`code`（1–80 字符，公开码）、`message`（1–1000 字符）必填；可选 `line`/`column`/`endLine`/`endColumn`（≥1）与 `path`（≤300 字符或 null）。不得存放 provider 返回的原始错误体。

### 4.9 完整示例

```json
{
  "format": "anae-project-history",
  "version": 1,
  "project": {
    "key": "ph-f015997e649b3de6",
    "path": "c:\\projects\\anae demo\\metal.soundgraph",
    "fileName": "metal.soundgraph",
    "graphId": "g-metal-001",
    "createdAt": "2026-12-13T00:00:00Z"
  },
  "savedAt": "2026-12-13T00:02:00Z",
  "conversations": [
    {
      "id": "conv-metal-001",
      "title": "金属碰撞",
      "createdAt": "2026-12-13T00:00:00Z",
      "updatedAt": "2026-12-13T00:01:10Z",
      "messages": [
        {
          "id": "msg-metal-001",
          "role": "user",
          "text": "做一声金属碰撞",
          "createdAt": "2026-12-13T00:00:01Z",
          "status": "completed",
          "attachments": []
        },
        {
          "id": "msg-metal-002",
          "role": "assistant",
          "text": "已生成金属碰撞草稿。",
          "createdAt": "2026-12-13T00:01:10Z",
          "status": "completed",
          "runId": "run-metal-001",
          "model": "deepseek-chat",
          "provider": "openai-compatible",
          "usage": { "inputTokens": 120, "outputTokens": 340, "totalTokens": 460 },
          "attachments": []
        }
      ]
    }
  ],
  "runs": [
    {
      "runId": "run-metal-001",
      "conversationId": "conv-metal-001",
      "status": "completed",
      "providerId": "openai-compatible",
      "model": "deepseek-chat",
      "startedAt": "2026-12-13T00:00:02Z",
      "finishedAt": "2026-12-13T00:01:10Z",
      "latencyMs": 68000,
      "firstTokenMs": 420,
      "usage": { "inputTokens": 120, "outputTokens": 340, "totalTokens": 460 },
      "errorCode": null
    }
  ],
  "drafts": [
    {
      "draftId": "draft-metal-001",
      "conversationId": "conv-metal-001",
      "baseGraphRevision": 3,
      "status": "created",
      "createdAt": "2026-12-13T00:01:05Z",
      "summary": "金属碰撞：三个噪声层 + 带通",
      "operationCount": 7,
      "code": "project = anae.open()\n...",
      "diagnostics": []
    }
  ],
  "checkpoints": []
}
```

### 4.10 隐私规则：允许与禁止

| 允许保存（用户可见/结构性） | 禁止保存 |
| --- | --- |
| 用户输入与助手可见回答文本 | 提供商隐藏推理/思考文本（`reasoning` 等） |
| 会话标题、创建/更新时间 | API key、token、密码、cookie、authorization 头 |
| provider/model id、token 计数 | 原始请求/响应 JSON、SSE 帧、HTTP 头、原始网络日志 |
| 公开错误码与校验诊断 | provider 错误正文（可能含密钥/内部地址） |
| 草稿摘要、操作数、可读 Python 代码 | 附件字节/内容/本地路径、素材拷贝 |
| run 延迟/首 token 延迟 | 其他工程的文件路径、历史内容、会话 id 的解析结果 |

规则：历史**不自动**作为模型上下文；02b/02c 若需要给模型“历史摘要”，必须由用户可见数据显式组装并评审，不得读取隐藏推理。导出声音资产默认排除 `.anae/`。历史文件是本机隐私数据，不随工程资产默认分发。

### 4.11 M3-02c / M3-03 / M3-04 的加性成员

实施过程中追加的成员全部是**可选**的：旧文件（只含 02b 字段）继续合法，新写入方总是带上它们。
公开 JSON Schema 与本节一一对应（I-020 修复了两者漂移）。

| 位置 | 成员 | 引入 | 说明 |
| --- | --- | --- | --- |
| `project` | `fileSha256` | 02g | 写入时工程文件的 SHA-256；`null` 表示尚未绑定。用它判断一次保存是不是自身造成的指纹变化。 |
| `message` | `draft` | 02c | 草稿摘要 `{draftId, summary, operationCount, baseGraphRevision, status}`。带草稿的消息，其 `status` 沿用草稿状态（`created`/`applied`/`discarded`/`expired`）。 |
| `draft` | `instruction`, `operations`, `code`, `diagnostics`, `draftGraphRevision`, `model`, `provider`, `usage`, `latencyMs` | 02c | 完整的草稿记录；`operations` 只允许 `node.add`/`connection.add`/`parameter.set`/`envelope.set`/`timeline.add`/`output.set`。 |
| `draft` | `execution` | 03 | 隔离执行证据（`attempts`/`repair`/`resources`/`isolation`/`codeSha256`/`graphSha256`），最大 64 KiB。 |
| `draft` | `planId` | 04 | 关联到 `plans[]` 里的计划；草稿本身不再重复保存整份计划。 |
| 根 | `plans` | 04 | 按运行保存的计划记录数组（≤24 条，单条 ≤64 KiB）。 |

`plans[]` 每条记录：

```text
{ planId, plan, mapping|null, draftId|null, status,
  createdAt, updatedAt, appliedRevision|null, appliedAt|null, conversationId|null }
```

- `plan` 是宿主规范形态的 SoundPlan，正文由 [SoundPlan 契约](sound-plan.md)（`urn:anae:contract:sound-plan:v1`）校验；
  `mapping` 使用同一契约的映射定义。
- `status` ∈ `validated`/`applied`/`discarded`/`expired`/`unsupported-version`。
  最后一项表示计划格式版本未知：记录原样保留、只读回看、不允许应用，也不阻断工程打开。
- 隐私规则同样适用：计划里不得出现隐藏推理、凭据或原始网络日志；写入方在持久化前拒绝这些字段。

### 4.12 M3-05 编辑记录 `edits[]`

局部编辑按运行保存一条记录；它不复制草稿操作/代码/执行证据，通过 `draftId` 关联 `drafts[]`。
服务端在保存历史时合并（客户端未发送 `edits` 也会保存）：

```text
{ editId, conversationId, draftId, status, createdAt, updatedAt,
  baseGraphRevision, appliedRevision, appliedAt, instruction, summary, editType,
  planId, editPlan, scopeCheck, model, provider, usage, latencyMs }
```

- `editPlan` 遵循 [SoundEditPlan](sound-edit-plan.md) 契约（`urn:anae:contract:sound-edit-plan:v1`），
  只读保留；未知版本的记录不阻止工程打开；
- `scopeCheck` 是宿主对真实候选工程的核对结果：`passed`、`violations`、`preserve`、
  `sharedImpact`、`summary`、`diff`（语义差异）、受影响节点/声层；
- `status` ∈ `validated`/`applied`/`discarded`/`expired`/`rejected`/`cancelled`；
- `drafts[]` 增加可选 `mode`（`create`/`edit`）与 `editId`；`graphOperation` 允许
  `node.remove`/`connection.remove`（仅编辑草稿）；
- 原计划记录（`plans[]`）的正文与 `appliedRevision` 不因编辑而变；其 `mapping` 可更新为
  "重新核对到当前图"的结果。服务端在保存时还原原计划自身的 `status`/`draftId`/`appliedRevision`，
  避免旧前端按编辑草稿生命周期改写它们；
- 隐私规则同 §4.10：不保存隐藏推理、凭据、原始请求/响应；写入带 `reasoning`/`apiKey` 等键的
  编辑记录返回 422 `HISTORY_INVALID`。`edits[]` 最多 50 条、单条 ≤64 KiB。

## 5. 读取/写入规则

### 5.1 读取状态机（02b 实现，02a 以参考实现与样例固化）

顺序与状态（`tests/agent-history/samples.py::classify_history_text` 是 02a 的可执行参考）：

1. **未保存工程**：session 无 path → `state: "unsaved"`（仅在 API 层出现），历史只存在内存。
2. **missing**：历史文件不存在 → 空历史，正常打开。
3. **TOO_LARGE**：`stat` 大小 > 2 MiB → 不解析，invalid，文件保留。
4. **corrupted**：读取失败（权限/目录占位）→ READ_FAILED；UTF-8 解码失败或 JSON 解析失败 → CORRUPTED；空历史 + 提示。
5. **unknown_version**：`version != 1` → 无历史（不继续校验），文件保留。
6. **invalid**：schema 校验失败（未知字段、类型、限额、时间格式等）→ 无历史。
7. **mismatch**：重算 project-key；canonical 化 `project.path` 与 session path 比对；`fileName` = basename；`project.graphId` = session graphId。任一不符 → 无历史（**绝不**把另一工程的历史显示出来）。
8. **invalid（语义）**：真实日历时间、role/status 耦合、bundle 内引用（run/draft 的 `conversationId` 必须存在）、去重、隐私扫描、文件字节上限、`draft.code` 字节上限。
9. **ok**：返回 bundle 供 Studio 回看。

读取方必须遵守：

- **全有或全无**：invalid 时不展示“部分可用记录”，不修复、不改写、不删除（I5）。
- 不创建目录、不写文件、不扫描其他 key、不从其他工程解析悬空 ID。
- 悬空 `message.runId` 允许（runs 有独立上限）；`run.conversationId`/`draft.conversationId` 不存在的文件视为 invalid（来源不明的历史 → 无历史，宁缺勿错）。
- 读取失败只影响历史区域：工程打开、画布、渲染、保存不受影响；Studio 显示非阻塞通知（含公开 reason 码），不清空用户当前会话。
- 状态与 reason 映射：HTTP 状态 `state` 投影为 `ok | missing | invalid | mismatch`（未保存工程另有 `unsaved`），细分原因放 `reason`：
  `CORRUPTED_JSON`/`CORRUPTED_UTF8`/`UNKNOWN_VERSION`/`BINDING_MISMATCH`/`REFERENCE_OUT_OF_BUNDLE`/`SENSITIVE_DATA`/`TOO_LARGE`/`READ_FAILED`/`INVALID_BUNDLE`。
  02a 的参考分类器（`samples.classify_history_text`）为了测试可读性使用更细的状态名（`corrupted`、`unknown_version`），02b 的 HTTP 层按本节映射即可。reason 只用于诊断/提示，不向用户展示原始路径或堆栈。

### 5.2 写入流程

前置：session 已保存到某个 path（否则 `HISTORY_UNBOUND`，工程先保存）；请求来自该 session；写入是**整包替换**（PUT 语义）。

1. **重算绑定**：从 session 的 canonical path 与 graphId 重建 `project.key/path/fileName/graphId`；`savedAt`、`revision`、`writeId` 由服务端在同一临界区内赋值。**绝不信任**客户端提交的绑定/版本字段：客户端伪造的 key/path/graphId 被覆盖（推荐同时对显式不一致返回 `HISTORY_MISMATCH`，绝不按客户端绑定写到别的 key）。
2. **校验**：schema + 语义规则 + 限额（含序列化后文件字节数、`draft.code` UTF-8 字节数）。
3. **新鲜度（CAS，同一临界区）**：先取当前文件的 `writeId`/`revision`，比较、生成新版本、校验并原子写全部在同一个受控临界区内完成（进程内锁 + 跨进程 advisory 文件锁），因此两个并发写不可能都通过比较。
   - 请求带 `expectedVersionId`（新客户端）：与当前 `writeId` 比较；`null` 表示“预期尚无历史”。
   - 请求只带 `expectedSavedAt`（旧客户端）：`null` 表示“预期尚无历史”，否则必须与当前 `savedAt` 完全相等。
   - 不相等 → `HISTORY_CONFLICT`（409），保留当前文件（§6.2）。
   - 两者都不带是服务端显式重绑路径（首次创建、另存为复制、修复损坏历史），Studio 的常规保存流程不得使用。
4. **目录**：按需创建 `.anae/history/<key>/`；失败 → `HISTORY_UNAVAILABLE`。
5. **原子写**：同目录临时文件（`.history-*.tmp`）写入 → `flush` + `fsync` → `os.replace` 覆盖目标；任何异常删除临时文件、保留旧文件、返回 `HISTORY_WRITE_FAILED`（与 `anae_sdk/project_io.py::write_text_atomic` 同一模式）。
6. **版本生成**：`revision = 当前 revision + 1`（无文件/清空后从 1 开始）；`writeId` 每次新生成，即使时钟被冻结/回拨也必变；`savedAt` 严格大于上一次（相同或更早时 +1 ms）。三者随写入一起持久化，服务重启后从文件恢复。
7. **返回**：`{savedAt, versionId, revision, projectKey, path, bytes, counts}` 供 Studio 更新本地状态与下一次 CAS。

禁止：写工程文件、写 `.soundgraph`、整目录删除、写另一个 key、用客户端 path 决定目标、把“历史失败”包成工程失败。

### 5.3 错误码

| code | HTTP | 场景 | 可重试 |
| --- | --- | --- | --- |
| `HISTORY_INVALID` | 422 | 结构/语义/敏感字段/引用/时间等不合契约 | 否（修 payload） |
| `HISTORY_TOO_LARGE` | 413 | 序列化后 >2 MiB 或 `draft.code` >128 KiB | 否（先裁剪/清空） |
| `HISTORY_UNSUPPORTED_VERSION` | 409 | 客户端提交非 v1 格式 | 否（升级前端） |
| `HISTORY_MISMATCH` | 409 | 提交的绑定与当前 session 不一致（或读取发现错配时的诊断） | 否（重读/重开） |
| `HISTORY_CONFLICT` | 409 | `expectedVersionId`/`expectedSavedAt` 过期（迟到、陈旧写、清空后迟到写） | 是（重读/合并后重试） |
| `HISTORY_UNBOUND` | 409 | 当前工程尚未保存、没有可在磁盘上绑定的路径 | 否（先保存工程） |
| `HISTORY_UNAVAILABLE` | 503 | 目录/卷不可用或不可写（只读、权限、磁盘挂载） | 是（恢复后重试） |
| `HISTORY_WRITE_FAILED` | 503 | 原子写失败（磁盘满、fsync/rename 失败） | 是 |
| `INTERNAL` | 500 | 未分类宿主失败 | 视情况 |

错误消息必须面向用户、可理解，不含密钥、完整网络日志或堆栈；可附加脱敏的过程诊断。历史读取异常不以 4xx/5xx 阻塞工程打开：GET 返回 200 + `status`（见 §8.2），写接口失败才用上表错误。

### 5.4 只读目录与磁盘失败

- 目录不可写/卷断开：读取 → `invalid/READ_FAILED`（无历史）；写入 → `HISTORY_UNAVAILABLE` 或 `HISTORY_WRITE_FAILED`。
- 工程保存继续可用；Studio 明确提示“历史暂不可用，工程已保存”，提供重试；不得静默丢弃、不得回滚工程。
- 不尝试写用户主目录/临时目录作为替代；不提示用户“以管理员运行”。

### 5.5 并发、取消与迟到事件

- 服务端单进程、单 worker（anae-http-api.md 部署边界）：同一 canonical 工程 path 一个 `ProjectSession`，`open` 幂等复用；历史写入由 session 串行化。
- 历史接口按 session 作用域：客户端只能写当前 session；不允许跨 session 写。
- 两个标签页/两个窗口：同一 canonical path 复用同一 session（或保存时 423 `LOCKED_SCOPE`）；历史写入以 session 为准；陈旧标签页带旧 `expectedSavedAt` → 409，前端必须重读，不得盲目覆盖。
- 并发写入：`revision`/`writeId` 在同一临界区内比较并生成，同一 `expectedVersionId` 的并发请求只有一个成功，其余 409；成功者写盘，失败者不得覆盖。磁盘校验以最终文件内容为准，不信任响应顺序。
- 服务重启：版本随文件持久化；重启前读取的旧版本在重启后写入仍返回 409；清空后的旧版本写入同样 409，不得复活已清空历史。
- 取消：用户取消 run 时写入 cancelled 的 assistant 消息（保留可见部分文本），`run.status=cancelled`；不存推理。
- 流中断：终态 `failed` + 公开 `errorCode`（如 `STREAM_INTERRUPTED`）。
- 迟到事件：run/message 只有在 (a) 同一 session 与 graphId 绑定、(b) `conversationId` 仍存在于写入的 bundle 中、(c) 当前文件 `savedAt` 未更新（CAS 通过）时才允许补写；否则丢弃内存中的迟到变更，不回写。清空历史后，旧 pending 写必须因 CAS/绑定失败而被拒绝，**不得复活**。
- 旧修订：历史不参与工程修订/撤销；`draft.baseGraphRevision` 仅解释“当时基于哪个修订”，过期判定用权威会话修订（工程文件）。

### 5.6 清空（DELETE）

- 语义：**只**删除当前 session 工程 key 的 `project-history.v1.json`；随后只对**空目录**做 `rmdir`（key 目录、`history/`、`.anae/` 逐层，空才删）。禁止递归删除、禁止通配、禁止按路径/前缀删除、禁止删除工程文件、素材、其他工程的历史。返回 `{removed, clearedVersionId, clearedRevision, clearedAt}` 供 Studio 丢弃内存版本。
- 必须由用户显式确认（Studio 对话框）后调用；接口幂等：文件已不存在时返回 `removed: false`，不报错。
- 清空后重新打开该工程不得复现历史；Studio 必须同时丢弃内存历史缓存与待重试写，后续过期写（带清空前的 `expectedVersionId`/`expectedSavedAt`）因 CAS 失败被拒（§6.2），不得复活。清空后由用户显式发起的首次写入使用 `expectedVersionId: null`。
- 损坏/超大/未知版本的历史同样允许通过清空移除（用户显式操作），因为读取路径永不删除文件（I5）。
- 清空不改变工程 `graphId`/修订/文件；不触发历史恢复；不影响其他 key。

## 6. 保存一致性

### 6.1 顺序与部分失败矩阵

顺序固定为 **先工程、后历史**：

```text
用户保存
  └─ 工程保存（SDK 原子写 .soundgraph）──失败──> 不写历史；保持旧工程/旧历史；报错
       └─ 成功 ──> 历史刷新（PUT/DELETE/copy rebind）──失败──> 工程保持已保存；历史标记待重试
```

| 工程保存 | 历史写入 | 磁盘结果 | Studio 行为 | 重试 |
| --- | --- | --- | --- | --- |
| 成功 | 成功 | 工程与历史一致 | 正常状态 | — |
| 成功 | 失败 | 工程新、历史旧/缺 | 工程视为已保存；提示历史待重试；不清空内存历史 | 下次保存/显式重试；不阻塞打开 |
| 失败 | 跳过 | 工程与历史都保持旧 | 显示工程保存错误；历史不变 | 用户重试保存 |
| 历史成功但响应丢失 | — | 历史已更新 | 客户端重读 GET 对齐；整包 PUT 幂等，不产生损坏 | 重读，不盲目重发旧包 |
| 另存为：工程成功、历史复制/同步失败 | — | 新工程无历史或仅有复制副本；源历史不变 | 明确显示“工程已保存、历史待同步”；新工程路径与目标版本已绑定 | 「重试保存历史」：GET 最新版本并合并后 CAS 写入 |
| 另存为：历史 rebind 成功、工程响应丢失 | — | 可能两处都有旧/新副本 | 重新 open 新路径确认；不自动删源 | 以服务端返回为准 |

不允许“工程保存失败但历史写成功”，也不允许为了历史一致性回滚已保存工程。

### 6.2 旧修订/迟到写入不得覆盖较新 bundle（第二轮返修）

**根因与修复**：第一版把秒级 `savedAt` 当作唯一新旧依据。同一秒内 `initial → new → stale` 三次写入的 `savedAt` 完全相同，CAS 全部通过，最终磁盘为 stale。第二轮定义持久化写入版本：`revision`（整数、每次 +1）与 `writeId`（每次必变的 CAS 令牌）。二者写入同一 JSON 文件，服务重启后依旧有效；`savedAt` 只保留为可读时间并保证单调（同秒 +1 ms），不再裁决新旧。

1. `revision`/`writeId` 由服务端在同一临界区内生成并持久化；`project.graphId` 必须匹配；v1 不存 bundle 级 graphRevision，`draft.baseGraphRevision` 只作解释。
2. 每次 PUT 必须带上最近一次成功读/写响应中的 `expectedVersionId`（Studio 内存持有）。服务端比较 `writeId`：相等才接受；不相等 → 409 `HISTORY_CONFLICT`，保留当前文件。旧客户端可继续发送 `expectedSavedAt`，按 §5.2 的兼容规则比较。
3. 无版本字段仅允许：该 key 首次创建、显式清空后的首次写入、或服务端的另存为复制。Studio 不得用“最后写入者赢”绕开 CAS。
4. 迟到 run/message 的补写必须基于**最新读取的完整 bundle** 修改后整包 PUT，并携带最新 `expectedVersionId`；禁止把旧包或部分记录合并进较新文件。重试失败的历史同步时，前端先 GET 最新 bundle 并按 id 合并本地未落盘记录，再以最新版本写入。
5. 清空历史后，旧 `expectedVersionId`/`expectedSavedAt` 的迟到写必须 409 拒绝；不得因文件不存在而当作“首次创建”复活。
6. 若同一日志/运行记录出现时间更早的版本（`run.startedAt`/`message.createdAt` 更旧或 run 已存在），丢弃该迟到记录，不覆盖。
7. graphId 不同 → 409 `HISTORY_MISMATCH`，不写、不合并。
8. 并发：服务端 session 串行化 + 进程内 RLock + 跨进程 advisory 文件锁 + 持久化版本 CAS；同一版本只有一次写成功。跨进程部署仍建议单 writer，但锁与版本语义已可用于多进程。
9. 历史从不回滚工程；M3-11 的检查点恢复必须产生新的工程修订，并作为普通事务提交。

**兼容性**：`version` 仍为 `1`，新增字段为可选；没有新字段的旧历史文件可正常读取（`revision=0`、`writeId=null`），下一次写入自动升级为新格式。旧客户端只发 `expectedSavedAt` 时继续可用；其陈旧写入因严格递增的 `savedAt`/版本 CAS 被明确拒绝。

### 6.3 普通保存的内容冲突保护（I-010 定向返修）

第二轮修复解决了“同一秒版本相同”的写入冲突，但前端仍可能在检测到服务器版本变化后，
先读取服务器最新版本作为 CAS 令牌，再用**过时的本地内存内容**整包覆盖。同一 `conversationId`
不代表内部消息完全相同；历史被清空时把 `expectedVersionId` 置空还会复活已删除内容。现规定：

1. **普通保存使用本地基础版本**：Studio 只持有“加载/上次成功写入该工程历史时”的版本
   （`historyStatus.versionId`，`null` 表示加载时无历史）。普通保存必须用该版本作为
   `expectedVersionId`，不得用新读到的服务器版本绕过 CAS。
2. **服务器已变化即拒绝**：保存响应/读取显示目标工程版本与本地基础版本不一致（包括同一会话
   追加消息、同 ID 草稿/运行状态变化、其他窗口写入、历史被清空/重建）时，本次历史写入必须
   拒绝（`sync:false`），不得静默覆盖，也不得复活已清空的数据。
3. **保留本地内容与诊断**：拒绝时本地内存中的对话、草稿、运行记录保持不动，Studio 显示
   明确冲突（类型：服务器已修改/已清空/不可读）与恢复入口；推荐恢复方式是“另存为新工程”
   保留本地内容，而不是覆盖服务器。
4. **重试同样受保护**：重试先读取服务器当前版本；仍与本地基础版本不一致则继续拒绝并保留
   诊断；只有服务器回到本地基础版本（例如首次失败是临时写错误）才允许用该版本重写。
   禁止“读取最新版本后直接覆盖”的重试。
5. **首次保存/另存为**：目标身份是新的，本地内存历史是该身份的内容来源，使用服务端返回的
   目标历史版本写入；另存为不得改动源工程历史。若另存为覆盖了一个与本工程无关的已有历史，
   同样转为冲突拒绝而不是静默替换。
6. **失败不影响工程**：历史写入失败/冲突只影响历史同步状态，工程文件、修订、撤销栈、声音
   播放与 `.soundgraph` 独立可用性不变；历史读取仍按 §5.1 容错为空历史。
7. **覆盖范围**：保护按版本令牌适用于 bundle 内的会话、运行与草稿（不依赖同 ID 内容比较）；
   完整三方合并与多人协同不在本版范围，显式冲突拒绝与另存为恢复是本版策略。

验收证据：`tests/anae-editor/agent-save-history.test.ts`（追加消息、清空、同 ID 草稿状态、
重试保护、普通保存、另存为、作用域迟到响应）、`tests/project-history/test_history_conflict_api.py`
（真实 HTTP + TS Client + useAgentChat 反例与磁盘内容核对）。

### 6.4 同路径保存后的文件指纹衔接（M3-02g / I-013）

工程文件是权威来源；Studio 正常保存会改变工程文件 SHA，而历史绑定里保存的是**上一次写入时**的
文件 SHA。若把“保存后的 GET mismatch”直接当作外部替换，普通编辑保存会丢失可读历史。规则：

1. **可信保存判定（服务端）**：`POST /projects/{id}/save` 在写工程文件前记录历史绑定（key/path/
   graphId/`fileSha256`）与保存前文件 SHA；保存后返回
   `history.previousFileShaMatched` 与 `history.needsRelink`：
   - 存储 SHA 与保存前 SHA 相同，或两者都属于本 session 已知的可信保存链（打开时的文件 SHA +
     本 session 每次保存后的 SHA），视为 Studio 内部可信保存；
   - 保存后的文件 SHA 与存储 SHA 相同则绑定重新有效（`needsRelink=false`）；
   - 否则 `needsRelink=true`，历史版本**保持不变**，等待 Studio 用本地基础版本写入。
2. **客户端写回（前端）**：普通保存只能使用本地加载/上次成功写入的历史版本作为
   `expectedVersionId`；收到 `previousFileShaMatched=true` 时允许用该版本写入 bundle（backend 在
   写入时重新计算并绑定新的 `fileSha256`），从而同时保留历史内容、新增内容和新指纹。
   `needsRelink` 失败（如磁盘错误）可通过“重试同步”再次用同一版本写入；服务端版本未变，CAS 仍
   拒绝并发修改。
3. **外部替换隔离**：存储 SHA 与保存前 SHA 不一致且不在可信链（`previousFileShaMatched=false`）
   时，不得自动采纳：保存响应 `state=mismatch`，session 标记 distrust；后续历史 PUT 返回
   `HISTORY_MISMATCH`（409），直到用户显式清空历史（DELETE 清除 distrust）后重新创建。
   若保存后的文件 SHA 恰好等于存储 SHA（Studio 保存恢复了同一内容），绑定自然有效，可继续使用。
4. **不变量**：SHA 校验不删除；版本 CAS 不绕过；首次保存/另存为仍使用目标工程版本；另存为不改
   源历史。工程文件格式与 SoundGraph 权威来源不变。
5. **验收证据**：`tests/project-history/test_history_resave_api.py`（同路径编辑保存、连续保存、
   写失败重试、外部替换、首次保存）、`tests/project-history/test_history_conflict_api.py`（TS
   Client + useAgentChat 的同路径保存与外部替换）、`tests/anae-editor/agent-save-history.test.ts`
   （relink、重试、外部替换、连续保存）、浏览器 agent-draft `m3-02g.edit-save-relink`。

## 7. 合成样例与验收矩阵

### 7.1 交付物与运行命令

- 契约：本文件。
- Schema：[`schemas/agent-project-history.v1.schema.json`](schemas/agent-project-history.v1.schema.json)（draft 2020-12）。
- 样例与参考校验：`tests/agent-history/samples.py`（纯标准库；若环境已安装 `jsonschema` 则同时用它交叉校验，未安装时用自带 mini 校验器）。
- 测试：`tests/agent-history/test_contract_samples.py`、`tests/agent-history/test_identity_rules.py`。
- 复验命令：

```powershell
cd D:\Intern\ANAE\sonic-kiln-starter\work\anae-integration
.venv\Scripts\python.exe -B -m unittest discover -s tests/agent-history -p "test_*.py" -v
git diff --check
```

### 7.2 样例清单（`samples.build_samples` 的稳定名字）

| 样例 | 参考读者状态 | 参考写者校验 | 覆盖 |
| --- | --- | --- | --- |
| `valid_bundle` | ok | 通过 | 合法双会话 + 2 run/2 draft |
| `empty_history_bundle` | ok | 通过 | 合法空历史（已保存但空白） |
| `missing_history` | missing | — | 旧工程/无历史 |
| `corrupted_json_text` | corrupted | — | 损坏 JSON，不抛致命错误 |
| `mismatched_binding` | mismatch | 拒绝（BINDING_KEY） | 绑定错配不串工程 |
| `sensitive_message`（3 个变体） | invalid/SENSITIVE_DATA | 拒绝 | reasoning / apiKey / headers |
| `unknown_version` | unknown_version | 拒绝 | 未知版本视为无历史 |
| `oversized_text` | invalid | 拒绝 | message.text >8000 |
| `path_traversal_key` | invalid | 拒绝 | key 含 `..`/分隔符，不能越出 `.anae/history` |
| `oversized_draft_code` | invalid | 拒绝（LIMIT_CODE_BYTES） | 多字节代码超 128 KiB 字节 |
| `checkpoints_non_empty` | invalid | 拒绝 | v1 checkpoints 必须为空 |
| `forbidden_top_level_field` | invalid | 拒绝 | 顶层未知字段（含潜在敏感字段） |
| `wrong_format` | invalid | 拒绝 | format 判别 |
| `non_utc_timestamp` | invalid | 拒绝 | 本地时区偏移 |
| `impossible_timestamp` | invalid | 拒绝（TIMESTAMP_INVALID） | 2026-13-40 等不可能日期 |
| `too_many_conversations` | invalid | 拒绝 | 会话上限 50 |
| `too_many_messages` | invalid | 拒绝 | 单会话消息上限 200 |
| `too_many_runs` | invalid | 拒绝 | runs 上限 200 |
| `too_many_drafts` | invalid | 拒绝 | drafts 上限 50 |
| `too_many_attachments` | invalid | 拒绝 | 附件上限 4 |
| `run_still_running` | invalid | 拒绝 | running 不是可持久状态 |
| `role_status_mismatch` | invalid | 拒绝（STATUS_ROLE） | user 消息必须 completed |
| `dangling_run_reference` | invalid | 拒绝（REFERENCE_…） | run 指向 bundle 外的会话 |
| `unknown_usage_field` | invalid | 拒绝 | usage 只允许四个计数器 |
| `attachment_payload` | invalid | 拒绝 | 附件不得存内容/字节 |

测试还会构造并校验：限额边界仍合法（50/200/200/50/4 条与 8000 字符、131072 字节代码）、>2 MiB 结构合法文件被拒、`message.runId` 允许悬空、合法终态（failed/cancelled/applied）等。

### 7.3 正反场景验收矩阵

| # | 场景 | 正例（期望） | 反例/失败（期望） | 证据 |
| --- | --- | --- | --- | --- |
| 1 | 同目录双工程 | 两个 key、两份历史，互不读取 | 试图用 A 的 bundle 读 B → mismatch/空 | `test_two_projects_in_one_directory_get_distinct_keys`、`test_open_reads_only_the_closed_project_history` |
| 2 | 另存为 | 新 key、历史复制直到保存时点，之后两边独立 | 写 B 影响 A / 清 B 影响 A → 不允许 | `test_save_as_copies_until_save_and_then_becomes_independent` |
| 3 | 未保存工程刷新 | 仅内存，刷新空白，不写 `.anae` | 重启后“恢复”未保存对话 → 不允许 | `test_unsaved_project_history_is_memory_only` |
| 4 | 无历史旧工程 | missing → 空历史，工程正常打开 | 报错阻塞打开 → 不允许 | `test_missing_history_is_empty_not_an_error` |
| 5 | 损坏 JSON | corrupted → 空历史；文件保留、工程字节不变 | 崩溃/删除/改写文件 → 不允许 | `test_corrupted_history_file_is_kept_and_project_untouched` |
| 6 | 未知版本 | unknown_version → 空历史；文件保留 | 猜测字段/迁移/删除 → 不允许 | `test_unknown_version_is_no_history` |
| 7 | 绑定错配 | 空历史；不显示其他工程内容 | 按客户端 key/path 读取或写入 → 不允许 | `test_foreign_bundle_at_this_key_is_reported_as_mismatch`、`test_each_binding_variant_is_rejected` |
| 8 | 敏感字段 | 合法 bundle 通过 | reasoning/apiKey/headers/附件内容 → 拒绝 | `test_sensitive_message_variants_are_rejected`、`test_bundle_attachment_payload_is_rejected` |
| 9 | 超限 | 边界值合法 | 8001 字符、201 条、2 MiB+、代码 >128 KiB → 拒绝 | `LimitTests`、`test_limits_boundary_is_still_valid` |
| 10 | 越界引用 | bundle 内引用完整通过；message.runId 可悬空 | run/draft 指向 bundle 外会话 → 无历史（宁缺勿错） | `test_dangling_run_reference_is_rejected_on_write` |
| 11 | 只读/不可用目录 | 目录可写：ok；工程保存不受影响 | 不可写：`HISTORY_UNAVAILABLE`，不静默、不回滚工程 | `test_writable_history_directory_probe`、`test_unavailable_history_directory_is_reported_not_raised` |
| 12 | 移动/改名/复制 | 新路径 → missing/空历史；旧历史不动 | 自动跟随/串历史 → 不允许 | `test_copied_project_does_not_follow_the_source_history`、`test_renamed_project_does_not_follow_the_source_history` |
| 13 | graphId 变化 | 同 graphId → ok | 不同 graphId → mismatch/空，不自动重绑 | `test_graph_id_change_makes_the_binding_unconfirmed` |
| 14 | 清空历史 | 仅当前 key 文件删除；其他工程历史保留；工程字节不变 | 整目录递归删除/删其他工程 → 禁止 | `test_clear_only_removes_the_current_projects_file` |
| 15 | 并发/迟到写 | 当前 `expectedSavedAt` → 接受 | 旧 `expectedSavedAt`/更旧 savedAt → `HISTORY_CONFLICT`，保留新 bundle | `SaveConsistencyTests`（参考规则；端到端由 02b 覆盖） |
| 16 | 导出资产 | 默认排除 `.anae/`、历史与提示词 | 把历史打包进资产交付 → 不允许 | 02b 浏览器/脚本断言 |
| 17 | 刷新已保存工程 | 归属确认 → 恢复历史；不自动请求模型 | 未保存/错配 → 空白 | 02b 浏览器回归 |
| 18 | 新建对话 | 旧对话保留；新对话首请求不带旧上下文 | 用全局“最后对话”恢复 → 禁止 | 02b 集成测试 |

### 7.4 02a 覆盖与 02b 端到端的分界

- **02a（本交付）**：schema 本身合法（draft 2020-12）、正反样例可解析/校验、身份/key/布局/路径穿越、参考读者策略不抛致命错误、CAS 与只读探测参考规则、样例与 schema/文档常量一致。**不**证明真实 HTTP、原子落盘、Studio 恢复与浏览器刷新。
- **02b 必须补齐**：服务端 `anae_agent.history` 真实实现（原子写/CAS/错误码）、HTTP 路由测试（200/404/409/413/422/503）、临时目录集成测试、Studio 保存/打开/刷新/另存为/清空/未保存空白浏览器测试、导出隐私断言、旧 localStorage 指针清理回归、只读目录失败注入。不得把 02a 的样例测试当作端到端证据。

## 8. 02b 最小接口提案

### 8.1 Python 模块（建议路径 `services/anae-api/anae_agent/history.py`）

内部模块，不属于公共 SDK；签名以本契约为准（实现可加私有辅助）：

```python
FORMAT = "anae-project-history"
VERSION = 1
HISTORY_ROOT = ".anae/history"
FILE_NAME = "project-history.v1.json"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_CONVERSATIONS = 50
MAX_MESSAGES = 200
MAX_MESSAGE_CHARS = 8000
MAX_RUNS = 200
MAX_DRAFTS = 50
MAX_ATTACHMENTS = 4
MAX_CODE_BYTES = 128 * 1024

class HistoryError(Exception):
    code: str          # §5.3
    message: str       # user-facing, sanitised
    status: int        # HTTP status the route should use

def canonical_project_path(path: str | os.PathLike[str]) -> str: ...
def project_key(project_path: str | os.PathLike[str]) -> str: ...
def history_directory(project_path) -> pathlib.Path: ...
def history_file(project_path) -> pathlib.Path: ...

def empty_bundle(project_path: str, graph_id: str) -> dict: ...
def validate_bundle(bundle: Mapping, *, project_path: str,
                    graph_id: str) -> dict: ...
    # 校验并返回重建绑定后的规范化 bundle；失败 raise HistoryError
def load_history(project_path: str, graph_id: str | None = None
                 ) -> tuple[dict, dict]: ...
    # 返回 (bundle, status)，status = {state, reason, message, savedAt}
    # state ∈ ok|missing|invalid|mismatch（HTTP 层另有 unsaved）；reason 见 §5.1
    # 读取异常/损坏不得 raise
def write_history(project_path: str, graph_id: str, bundle: Mapping, *,
                  expected_saved_at: str | None = None) -> dict: ...
    # 校验 -> CAS -> 原子写；失败 raise HistoryError
def clear_history(project_path: str) -> dict: ...   # {"removed": bool}
def copy_history(source_path: str, target_path: str, graph_id: str) -> dict: ...
```

实现要求：

- `load_history` 对 missing/corrupt/unknown-version/oversize/mismatch 一律返回空 bundle + status，**绝不** raise 给工程打开路径；`write_history` 才 raise `HistoryError`。
- `validate_bundle` 必须从 `project_path` 重算 key/path/fileName（不得信任入参里的 project 绑定），并校验 §4 全部限额与隐私规则。
- `write_history` 的 `savedAt` 由服务端生成（严格递增），客户端值忽略；`expected_saved_at` 为 CAS。
- 读取路径不得创建目录；写入失败必须保留旧文件（临时文件 + `os.replace`）。
- `copy_history` 用于另存为的可选服务端捷径；即使不实现，Studio 也可用内存 bundle 重新 PUT 到新身份（推荐，避免服务端需要源会话）。

### 8.2 HTTP 路由草案（session-scoped）

**任务卡要求的路径族**：`GET/PUT/DELETE /api/anae/v1/projects/{sessionId}/history`。

**审计发现的冲突（需评审）**：该路径的 `GET /projects/{sid}/history` 已被 M2.5-10h 的会话撤销历史占用（返回 `{undoDepth, redoDepth}`，见 anae-http-api.md 与 `app.py::history`）。直接复用它合并两种语义会破坏现有公共契约。

建议（按优先级）：

1. **推荐：新增 `/api/anae/v1/projects/{sessionId}/project-history`**，GET/PUT/DELETE 全套；纯增量，零冲突，语义清晰。
2. 若必须落在字面 `/history`：`PUT`/`DELETE` 可作为新增方法安全加入；`GET` 只能**兼容扩展**——保留 `undoDepth`/`redoDepth` 并新增 `projectHistory: {bundle, status}`，且需开发者评审响应结构变化。不要在两处各实现一半。

下表按推荐路径给出完整草案（若改用 `/history`，语义不变）：

| 方法 · 路径 | 请求 | 成功响应 |
| --- | --- | --- |
| `GET /api/anae/v1/projects/{sessionId}/project-history` | — | `200 {ok:true, value:{bundle, status:{state, reason, message, savedAt, versionId, revision}}}`；未保存工程 `bundle` 为空模板、`status.state:"unsaved"`；未知 session → 404 `NOT_FOUND` |
| `PUT /api/anae/v1/projects/{sessionId}/project-history` | `{bundle: <§4 bundle>, expectedVersionId?: "<writeId>"\|null, expectedSavedAt?: "<UTC>"\|null}`（同一请求二选一；新客户端用 `expectedVersionId`） | `200 {ok:true, value:{savedAt, versionId, revision, projectKey, path, bytes, counts:{conversations,runs,drafts}}}`；冲突 → 409 `HISTORY_CONFLICT` |
| `DELETE /api/anae/v1/projects/{sessionId}/project-history` | — | `200 {ok:true, value:{removed:boolean, clearedVersionId, clearedRevision, clearedAt}}`（幂等） |
| `POST /api/anae/v1/projects/{sessionId}/save` | `{path}` | `200 {ok:true, value:{path, bytes, sha256, revision, historyCopied?, historyCopyReason?, history:{state, copied, savedAt, versionId, revision, projectKey}}}`；`history` 给出保存后目标工程的历史版本，供 Studio 立即 CAS 同步 |

服务端规则：

- **只接受当前 session 的工程路径**：请求体/查询串中不出现 path；服务端用 `session.path` 计算 canonical path 与 key。未保存工程（path=null）：GET 返回 unsaved；PUT/DELETE → 409 `HISTORY_UNBOUND`。
- **重算绑定、忽略伪造**：PUT 内的 `project`/`savedAt` 不参与决策；服务端用 session 的 key/path/fileName/graphId 重写。若客户端显式提交的绑定与当前 session 不一致，推荐返回 409 `HISTORY_MISMATCH` 而不是按客户端绑定写盘（两种做法都不得写到其他 key）。
- **整包替换 + CAS**：`expectedVersionId` 语义见 §6.2；缺失时只在首次创建/清空后/另存为复制允许。`expectedSavedAt` 仅为旧客户端兼容保留。
- **错误映射**：§5.3；`Cache-Control: no-store`；沿用 `{ok:true, value}` / `{ok:false, error:{code,message}}` 信封；历史读取失败不改变工程打开状态。
- **不需要**写 revision 头（历史不是工程修订）；若服务端已有工程会话，可在响应中附带 `projectKey` 便于客户端诊断，但不得据此放行跨工程写入。
- 大小限制：路由层先拒 >2 MiB 请求体（`HISTORY_TOO_LARGE`/413），再做 JSON 解析。
- 安全：沿用 loopback Studio CORS/TrustedHost 设置；session id 只作不透明句柄；不提供任何“按路径/按 key 读写历史”的入口；不提供列出其他工程历史的接口。

### 8.3 Studio 接入点（02b）

- `projectStore.ts`：`persistProjectFile()` 把保存响应连同回调交给 `StudioShell` 并 **await** 历史同步，历史同步完成后保存动作才结束；打开/刷新（`openProjectPath`/bootstrap）在拿到 session path 后 GET 历史；未保存工程不调用历史接口。刷新恢复只持久化“已保存工程路径”并重新 open（见 §2.5），未保存工程刷新保持空白，该回归测试必须保留。
- `saveProjectAs`：工程保存成功后，`StudioShell` 用响应里的目标历史版本把内存 bundle（含未落盘对话/草稿/运行记录）CAS 写入新身份；源历史不动；失败时明确提示可重试，不回滚工程。首次保存同样把 `project.path` 绑定到真实路径，保证重试入口可用。
- 重试：`retryProjectHistory()` 先 GET 最新版本，按 id 合并其他窗口写入的对话/运行/草稿，再以最新版本 CAS 写入；禁止把版本置空后盲目重发。
- `useAgentChat.ts`：把会话状态与工程绑定；读取历史只恢复“回看数据”，不自动播放/执行/发请求；新对话保留旧会话数组且首条请求不带旧上下文；删除/忽略旧 `anae.agentConversationId` 指针的跨工程复用（M3-01 已有一次性清理，02b 需保证不再用它恢复历史）。
- 清空：确认对话框 → DELETE → 清空本地历史缓存；失败提示，不假装成功。
- 错误提示：区分“历史不可用（工程正常）”与“工程保存失败”；历史待重试状态可见（例如保存按钮旁的可重试提示）。
- 导出：声音资产导出与 `browser-verify` 断言默认排除 `.anae/` 与提示词；不把历史当资产。
- 类型/客户端：02b 同步 `packages/anae-api-client` 的类型/方法、HTTP 契约文档、Studio 测试与浏览器断言；02a 不新增公共类型。

### 8.4 兼容性影响

- 工程格式（`anae-project` / `fileVersion: 4`）不变；SDK/Core/Runtime 不读 `.anae`；无需迁移工程文件。
- HTTP：新增路由为增量；若占用 `/history` GET（方案 2）则为契约变更，需评审。
- Python：新增服务端内部模块，不进入公开 `anae` 门面/SDK 契约。
- Studio：刷新恢复历史、清空需确认、另存为独立、导出排除历史——均为用户可感知的产品行为变化，02b 需同步文档、类型、示例、契约测试与浏览器验证。
- `version` 只有未知版本 → 无历史，不破坏旧工程；未来 v2 独立文件名。

## 9. 未决事项与风险（交给 02b / Tech Leader）

1. **路由冲突**（最重要）：`GET /projects/{sid}/history` 已被撤销历史占用；落地前需在 `/project-history`（推荐）与兼容扩展 `/history` 之间做一次评审决定。
2. **状态映射**：M3-01 用户消息 `sent` 在 02b 边界映射为 `completed`；`pending`/`streaming` 不得落盘。若 02b 直接透传 M3-01 `Conversation.to_dict()`，必须先归一，否则写入会被契约拒绝（这是有意的严格性）。
3. **usage 键名**：历史用 camelCase 计数器；M3-01/SSE 是 snake_case。02b 只做字段名映射，不补造数值；`null` = 未知。
4. **引用严格性**：run/draft 指向 bundle 外会话视为 invalid（宁缺勿错）；裁剪会话时必须级联裁剪其 runs/drafts。`message.runId` 允许因 runs 上限而悬空。
5. **容量策略**：达到 conversations 上限时整条裁剪最旧会话（级联 runs/drafts）；仍超 2 MiB → 拒绝并提示，不得静默丢最新内容；单会话 200 条消息时 Studio 应新建对话。02b 需给出用户可见的提示与测试。
6. **只读目录/ACL 测试**：Windows 上难以用 chmod 模拟只读；02b 用不可用路径/注入失败点/只读卷测试，不能只写“手工验证”。
7. **跨进程/多标签页**：单进程 session 与 CAS 覆盖现有部署；多 worker 需要跨进程锁，超出本契约范围（anae-http-api.md 已声明）。
8. **Unicode 路径归一**：Windows/POSIX 用 `normcase`；macOS 等文件系统可能做 Unicode 归一（NFC/NFD），不同拼写可能得到不同 key。当前交付平台为 Windows；跨平台前需补充测试或约定。
9. **历史不是备份**：用户删除 `.anae` 即丢失回看；契约不承诺恢复工程；导入/导出格式留给后续任务。
10. **02a 未运行端到端**：本交付只跑 `tests/agent-history` 与 `git diff --check`；HTTP/Studio/真实存储证据由 02b 提供。真实输出见 `work/m3-02/02a/SELF-TEST.md`。

## 10. 评审清单与变更记录

**评审清单（Tech Leader / Developer A）**

- [ ] §2 身份规则与 M2.5-08a canonical path 一致；key 算法与固定向量确认。
- [ ] §4 字段/限额/隐私白名单确认；`checkpoints` 固定为空。
- [ ] §5 读取状态与错误码确认；损坏/错配/未知版本“无历史且不删除”。
- [ ] §6 CAS/迟到写规则与 02b 的 session 串行化方案确认。
- [ ] §8.2 路由冲突结论（推荐 `/project-history`）。
- [ ] 工程格式与公共 SDK 不变化；02b 允许修改路径清单确认。
- [ ] 02a 测试命令、真实结果与 `git diff --check` 结果核对。

**变更记录**

| 日期 | 版本 | 变更 | 作者 |
| --- | --- | --- | --- |
| 2026-12-13 | 草案 v1（M3-02a） | 初版：身份/布局/格式/读写/一致性/样例/接口提案；未接入生产。 | Programmer (M3-02a) |
| 2026-12-14 | v1（M3-02c/03/04 加性） | 记录 §4.11 的加性成员：`project.fileSha256`、`message.draft` 与草稿状态词、完整 `draft` 记录、`draft.execution`、`draft.planId`、根 `plans[]`。 | Programmer (M3-04) |
| 2026-12-14 | v1（M3-05 加性） | 新增根 `edits[]` 编辑记录、草稿 `mode`/`editId` 与 `node.remove`/`connection.remove` 操作类型；计划的 `mapping` 可随编辑更新，原计划`appliedRevision` 不变。 | Programmer (M3-05) |
| 2026-12-14 | v1（M3-04a / I-020） | 公开 Schema 与真实序列化对齐：补 `plans`、`fileSha256`、`message.draft`、完整草稿与 `graphOperation`；计划记录以 `urn:anae:contract:sound-plan:v1` 引用 SoundPlan 契约。新增成员保持可选，旧文件仍合法。 | Programmer (M3-04a) |
