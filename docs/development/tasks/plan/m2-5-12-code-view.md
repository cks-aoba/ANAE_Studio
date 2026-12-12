# M2.5-12 · Python ↔ 图代码视图

2026-12-10。用户明确的理想效果：**Python SDK 好读，且与可视化互通**——Python 代码可以变成
可视化节点，可视化节点可以变成 Python；Agent 直接写 Python 做声音设计，用户也可以写
Python。本卡先交付这条链路的**后端基础**：图 ↔ 可读 Python 代码视图，以及受限代码导入。

## 执行交接

- **目标**：在 M2.5-11 `anae` 门面之上增加代码视图：
  - `project.to_code()` / `project.code` / `project.save_code(path)`：把当前图生成确定性、
    可读的 Python 脚本（短模块名、参数别名、端口推断、稳定 node id、布局/名称注释）。
  - `anae.from_code(source)`：校验并执行代码视图脚本，返回新 `Project`；`anae.validate_code(source)`
    做受限作者子集校验。
  - 保证 **图 → 代码 → 图** 的 canonical graph 与渲染 WAV 一致；Python 循环/批量写出的图，
    代码视图输出展开后的节点（不反编译循环）。
  - 为可视化编辑器提供数据结构基础：同一工程文档 → 代码视图；代码执行 → 同一
    `ProjectSession` 图，Studio/HTTP 看到同一修订。
- **允许修改**：`packages/anae-core/python/anae/{code.py,project.py,__init__.py,README.md}`（新增/扩展）、
  `tests/python-sdk/test_anae_facade.py`（新增代码视图用例）、`examples/python-sdk/{quick-start.py,code-roundtrip.py}`、
  本卡、`docs/contracts/core-sdk.md`（候选章节补充）、`docs/development/tasks/README.md`、`docs/PROGRESS.md`、
  `docs/STATUS.md`、`work/m2-5-sdk-facade/`（证据）。不改 `anae_core/`、`anae_sdk/` 源码、FastAPI、TS client、
  SoundGraph/v4、C ABI、公共 Schema/错误码。
- **依赖**：M2.5-11 `anae` 门面自测通过（候选 API）；本机生产 catalog/原生 DLL。
- **验收办法**：
  1. 参考图（短名、参数别名、LFO→gain.modulation、时间线 trigger）→ `to_code()` → `from_code()`
     后 canonical graph 相同、WAV **逐字节相同**、修订均为 1；
  2. 用户循环脚本（`for index in range(3)` + f-string id）经 `from_code()` 得到展开图，代码视图
     输出展开节点且不含 `for`；
  3. 受限子集拒绝 `import os`、`open()`、`while`、`project.save()`、dunder/`eval` 等；
  4. 含子图定义/嵌入素材/包络/多图层/锁定的工程在 `to_code()` 明确抛
     `UnsupportedCapability`，不生成会丢信息的代码；
  5. 现有门面 21 项、Python SDK、Core、API 回归通过。
- **边界（P0）**：
  - 本卡交付的是**代码视图后端**，不是可视化 UI；Studio 的代码页签/双向刷新归 M5 前端。
  - `from_code` 的 AST 白名单是**作者子集校验，不是安全沙箱**；Agent 自动执行必须走 M3 的隔离子进程
    + 资源限制 + draft/确认流程（AGENTS 禁止让 LLM 直接执行任意代码）。
  - 任意 Python 无法通用反编译：循环/函数生成的图，代码视图是展开形式；注释/源码文本不进入图，
    只有 `layout`/`nodeNames` 存在时生成 `#` 注释。
  - 子图/嵌入素材/包络/多图层/锁定对象暂不支持，后续用专门格式（容器/API）扩展，需契约评审。

## 交付记录 · Programmer，2026-12-10

**状态**：自测通过（后端代码视图 P0）。`anae_sdk`/Core/FastAPI/TS/SoundGraph/v4/C ABI/Schema 未改；新增 API 随 M2.5-11 门面作为候选公共 API。已提交并快进合并 `main`（见交付汇报）。

**改动文件**

- `packages/anae-core/python/anae/code.py`（新增）：`project_to_code`、`validate_code`、`from_code`；确定性代码生成（短名/参数别名/端口推断/稳定 id/布局注释）、受限作者子集 AST 校验、受限执行。
- `packages/anae-core/python/anae/project.py`：`Project.to_code`、`project.code`、`project.save_code`。
- `packages/anae-core/python/anae/__init__.py`、`README.md`：导出与说明。
- `tests/python-sdk/test_anae_facade.py`：新增 8 项代码视图用例（现门面共 29 项）。
- `examples/python-sdk/code-roundtrip.py`（新增）。
- 本卡、`docs/contracts/core-sdk.md`（候选章节补代码视图）、任务索引、`docs/PROGRESS.md`、`docs/STATUS.md`、`work/m2-5-sdk-facade/`（证据）。

**复跑命令（迁移根目录）**

```powershell
$env:PYTHONPATH="packages/anae-core/python"
python -B examples/python-sdk/code-roundtrip.py
python -B -m unittest discover -s tests/python-sdk -p "test_anae_facade.py" -v
python -B -m unittest discover -s tests/python-sdk
python -B work/m2-5-sdk-facade/run-evidence.py
```

**实际读数**

| 验收项 | 读数 |
| --- | --- |
| 图→代码→图 | 参考图（4 节点/3 连接/时间线 trigger）`to_code()` 后 `from_code()`：canonical graph 相同、修订均为 1；渲染 WAV **逐字节相同**（sha 以证据 JSON 为准） |
| 代码可读性 | 生成物含 `import anae`、`anae.Project(...)`、`with project.edit() as graph:`、`graph.add('noise.white'…)`、`graph.connect(...)`、`graph.output(...)`、`graph.trigger(gate.open, 0.05, id='open')`；只写非默认参数 |
| 循环脚本 | `for index in range(3)` + f-string id 的代码经 `from_code()` 得到 5 节点展开图；生成代码视图无 `for`、含 3 个 `graph.add('sine'` |
| 参数编辑 | 代码内 `gain.params.gain = 0.45` 生效，图参数为 0.45 |
| 受限校验 | `import os`、`open()`、`while`、`project.save()`、`().__class__`、`eval()`、`from anae import Session` 全部被 `InvalidSchema` 拒绝 |
| 不支持工程 | v4 夹具（子图定义/嵌入素材）`to_code()` 抛 `UnsupportedCapability`，不生成可能丢信息的代码 |
| 文件/回归 | `save_code` 可写可重读；门面 29/29；Python SDK 119/119；Python Core 301/301；FastAPI API 51/51 |

**未覆盖 / 后续**

- 可视化 UI 的代码页签、编辑代码后回填画布、冲突/刷新交互归 M5 前端；本卡只提供后端转换。
- `from_code` 的 AST 白名单不是安全沙箱；Agent 自动执行需 M3 的隔离子进程 + 资源限制 + draft/确认流程（AGENTS 禁止 LLM 直接执行任意代码）。
- 子图定义、嵌入素材、参数包络、多图层、锁定对象、注释/源码原文的往返不在 P0；需要格式或 sidecar 方案并走契约评审。
- 布局/名称仅在工程 `layout`/`nodeNames` 存在时生成注释；代码编辑不会回写布局。

**证据**：`work/m2-5-sdk-facade/results.json`（`codeView` 段）、`logs/`、`out/graph-view.py`、`out/quick-start.*`。

## 返修记录 · 2026-12-12（M2.5-12a）

**状态**：Programmer 自测通过，待 Tech Leader 复验。完整读数见
[返修报告](../../m2-5-integration-repair-report.md)。

- 复现：`work/m2-5-integration-repair/sdk/repro-code-view.py`，修复前三组有效工程分别报
  `AttributeError`、`InvalidSchema: code view did not create a 'project' handle`、
  `InvalidGraph: Input a_b_2.audioIn already has a source`；修复后三组往返一致。
- 根因与修复：`_Names.unique` 只按输入名称计数，未登记已发出的后缀，也没有保留脚本句柄。现在
  登记全部已分配名称（含后缀），预留 `anae`/`project`/`graph`/`subgraph` 与校验黑名单，冲突时按
  `base`、`base_2`、`base_3` 探测；超过 40 字符的 id 截断后接 8 位摘要。
- 同类缺陷一并修复：子图事件端口属性被校验器误拒（改为识别节点句柄上的端口属性，同时保留
  `node.session`/`node.save()` 等拒绝）；`id`/`class` 之类参数名改用 `parameters={...}` 映射；
  非标识符端口名改为明确抛 `UnsupportedCapability`。
- 测试：新增 `tests/python-sdk/test_code_view_names.py`（20 项：三个报告用例、有效 id 审计族、
  子图/图层/采样/子图变量冲突、重复导出导入、分配器边界、属性白名单回归）与
  `tests/anae-api/test_code_editor.py` 的 2 项 HTTP 预览/应用回归。
- 读数：SDK 155/155、API 63/63；独立安装 wheel 后四组命名往返与“图层+包络+子图+内嵌采样”
  组合工程往返通过，图、定义、采样绑定相等，WAV 逐字节相同。

