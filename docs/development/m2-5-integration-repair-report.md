# M2.5 集成验收返修报告

2026-12-12 · Programmer 自测 · 状态：Programmer 自测通过，待 Tech Leader 复验

本轮处理 M2.5-12a、15a、15b、10a、10b 五项返修。可复跑证据在
`work/m2-5-integration-repair/`，登记表见该目录的 `README.md` 和 `results.json`。

## 1. 基线与环境

- 基线提交：`fa3632195e702d545d324cefab596b645ff0335d`。工作树
  `work/anae-integration`，返修分支 `fix/m2-5-integration-review`（从基线创建）。
- 开工时工作树只有 Tech Leader 新增的三份未提交验收文档：`docs/STATUS.md`、
  `docs/PROGRESS.md`、`docs/development/tasks/README.md`。三份都保留，本轮在其上补充。
- `git remote -v` 指向 `https://github.com/cks-aoba/ANAE_Studio.git`。`git fetch` 与
  `git ls-remote` 均因网络连接被重置失败，因此本轮无法核对远端最新提交，也未推送。
  本地 `origin/main` 停在 `fa36321`，与基线一致。
- 验收基线里的两个旧分支尖端已经进入候选：`integration/frontend-python-sdk` 与
  `origin/main` 都是 `fa36321`。
- 环境：Windows 11 10.0.22631、Python 3.12.7（Anaconda）、Node v24.18.0、npm 11.16.0、
  Chrome 159.0.8154.58。原生引擎用上一轮已构建的 `anae-native.dll`，
  801,792 字节，sha256 `7e7f90d7f8075bd813770ba52f99e49309307b8d457db07a80f9ab1fabd31d06`，
  与服务 `/healthz` 报告的一致，`matchesBuildFingerprint: true`。本轮没有重建 DLL、WASM
  和跨平台产物。
- 本机原先只有 `.migration-local/python`（指向另一个工作树）带 FastAPI。本轮新建
  `.venv` 并执行 `pip install -r services/anae-api/requirements.txt`（fastapi 0.128.8、
  uvicorn 0.40.0、jsonschema 4.26.0、pydantic 2.14.4），之后的 API 与浏览器验证都跑在
  这个虚拟环境里。

## 2. 实际修改文件

只改本批授权范围内的路径，另有两处与已确认缺陷直接相关的补充，理由写在第 8 节。

| 文件 | 改动 |
| --- | --- |
| `packages/anae-core/python/anae/code.py` | 变量名分配器、参数关键字输出、端口属性检查、节点句柄端口白名单 |
| `packages/anae-core/python/anae_sdk/__init__.py` | `__version__` 从 `0.1.0` 对齐到发行版 `0.3.0` |
| `tests/python-sdk/test_code_view_names.py` | 新增 20 项代码视图命名回归 |
| `tests/python-sdk/test_version_consistency.py` | 新增 4 项版本一致性检查 |
| `tests/python-sdk/test_anae_facade.py` | 采样测试改用临时生成的 WAV；`save_code` 写临时目录；新增 4 项代码视图能力边界断言 |
| `tests/python-sdk/test_sdk_import.py` | 版本断言改为对照 `pyproject.toml` 与 `anae.__version__` |
| `tests/python-sdk/support.py` | 新增确定性 WAV 生成与发行版本读取 |
| `tests/anae-api/test_code_editor.py` | 新增 2 项 HTTP 代码视图命名回归（含预览与应用） |
| `apps/anae-editor/src/docs/sdkVersion.ts` | 新增：文档页的共享版本来源 |
| `apps/anae-editor/src/docs/PythonSdkDocsApp.vue` | 版本徽标改用共享版本 |
| `apps/anae-editor/src/docs/pythonSdkContent.ts` | 安装说明重写、版本对照表、过期问答修正 |
| `apps/anae-editor/src/canvas/CanvasStage.vue` | 取景包含 OUTPUT 终点卡；采样卡隐藏 `sampleId` |
| `apps/anae-editor/src/panels/MonitorPanel.vue` | 左右声道峰值显示 |
| `apps/anae-editor/src/i18n/{zh-CN,en-US,ja-JP}.ts` | 新增 `monitor.left` / `monitor.right` |
| `apps/anae-editor/src/studio/store/projectStore.ts` | 监测渲染请求双声道 |
| `apps/anae-editor/src/subgraph-adapter.ts` | 新版本号从目录最大版本递增 |
| `tests/anae-editor/subgraph-adapter.test.ts` | 新增 2 项版本递增测试 |
| `vite.anae-editor.config.ts` | 注入 `__ANAE_VERSION__`；开发服务器代理 `/api/anae` |
| `scripts/check-version-consistency.py` | 新增：版本一致性检查 |
| `scripts/build-python-sdk.py` | 默认输出改到 `dist/python-sdk`；改在临时副本里构建 |
| `scripts/verify-dual-entry.py` | 新增：Studio/HTTP/SDK/代码视图的七组工程比对 |
| `scripts/browser-verify.mjs` | 新增：真实 Chrome 驱动与证据采集 |
| `.github/workflows/regression.yml` | 新增：Node、契约、Core、SDK、API、打包、版本检查、手动原生渲染 |
| `.github/workflows/contract-checks.yml` | jsonschema 版本对齐到 4.26.0 |
| `docs/PROJECT.md` | 新增：产品定位、架构、阶段、限制、版本与分支规则、验收流程 |
| `docs/ARCHITECTURE.md`、`docs/ROADMAP.md` | 改写到当前架构与阶段 |
| `docs/python-sdk.md`、`docs/versioning.md`、`docs/frontend/README.md`、`docs/STATUS.md`、`docs/PROGRESS.md`、`docs/development/tasks/README.md`、`docs/development/m2-5-integration-repair-report.md` | 安装流程、版本线、启动方式、状态与任务记录 |
| `README.md`、`CONTRIBUTING.md`、`services/anae-api/README.md`、`packages/native-engine/README.md`、`packages/native-engine/build.ps1` | 当前架构、启动流程、原生依赖的获取方式与错误提示 |

## 3. 缺陷复现与根本原因

### 3.1 三个已知命名缺陷

用 `work/m2-5-integration-repair/sdk/repro-code-view.py` 复现，三个工程都是公共契约允许的有效
输入（节点 id 符合 `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`）。修复前的读数：

| 输入 id | 生成的代码 | 重建时的失败 |
| --- | --- | --- |
| `graph`、`g` | `graph = graph.add('noise.white', id='graph')` | `AttributeError: anae.white-noise@0.1.0 has no port or attribute 'add'` |
| `project`、`g` | `project = graph.add('noise.white', id='project')` | `InvalidSchema: code view did not create a 'project' handle` |
| `a-b`、`a_b`、`a_b_2` | `a_b`、`a_b_2`、`a_b_2` | `InvalidGraph: Input a_b_2.audioIn already has a source` |

根本原因在 `_Names.unique`：它按输入名称计数，没有登记已经发出的后缀名，也没有保留脚本自己要用的
名字。三个后果各自成立：节点 id 与脚本句柄同名时覆盖句柄；`a-b` 与 `a_b` 归一化后同名，
第二个拿到 `a_b_2`；第三个 id 本身就叫 `a_b_2`，查表时计数为 0，于是又拿到 `a_b_2`，两个节点共
用一个变量，最后一条连线变成自连。

### 3.2 扩展审计新发现的三处同类缺陷

1. **子图事件端口无法导入。** 子图定义可以声明 `evtIn` 这样的 event 输入端口，Studio 也会用它
   生成时间线触发。代码视图生成 `graph.trigger(pulse1.evtIn, 0.05)`，`validate_code` 却用默认
   目录的端口白名单校验，属性 `evtIn` 不在名单里，导入报 `INVALID_SCHEMA: ... does not allow
   attribute 'evtIn'`。同一个工程的代码视图能导出，不能导入。
2. **保留字的参数名会生成非法 Python。** 子图的公开参数名只要求 `isidentifier()`，所以
   `id`、`class` 都能通过。导出时 `id=...` 与节点 id 关键字重复，`class=...` 是语法错误。
3. **非标识符参数名与非标识符端口名。** 公共 id 允许 `-` 和 `.`，自定义模块或子图若用
   `cut-off` 之类的参数名，`graph.add(..., cut-off=3)` 直接语法错误；端口 id 里出现 `.`、`-`
   或关键字时，`node.audio-out` 同样是语法错误。

后两条在成功路径上还没有可复现的公共输入（现有子图构建器会拒绝 `cut-off`），但参数名和端口
名属于同一类“生成的名字”问题，本轮一并处理成安全形式或明确报错。

## 4. 解决方案

`_Names` 改为登记全部已分配名称（含后缀）并预留脚本句柄与校验黑名单，冲突时按
`base`、`base_2`、`base_3` 顺序探测，保证确定性：

```python
self._used = set(_SCRIPT_NAMES) | set(_BLOCKED_NAMES) | set(reserved)
while candidate in self._used: index += 1; candidate = f"{base}_{index}"
```

配套改动：

- `_SCRIPT_NAMES = {"anae", "project", "graph", "subgraph"}`；同时预留 `_BLOCKED_NAMES`，
  因为 `validate_code` 本来就不允许这些名字出现在脚本里。
- `_safe_identifier` 保留 Unicode 字母和数字（`鼓组` → `鼓组`），归一化后为空才退回 `node`，
  并用 `isidentifier()` 复核。
- 超过 40 字符的 id 截断后接 8 位 sha1 摘要，避免超长变量名，也保住唯一性。
- 参数按能否作为关键字分成两组：能作关键字的直接写 `name=value`，否则收进
  `parameters={...}` 映射（`Graph.add` 本来支持这个入口）。`id`、`layer`、`sample`、
  `parameters` 一律走映射，避免与节点 id 关键字重复。
- `graph.output(...)` 与 `graph.trigger(...)` 的端口属性先过 `_port_attribute`：不是合法属性时
  抛 `UnsupportedCapability` 并说明原因，不再生成无法解析的代码。
- 校验器改为识别“节点句柄”：脚本里 `x = graph.add(...)` 得到名字集合，这些名字上的属性访问
  按端口处理，其余仍然走目录白名单。`node.session`、`node._graph`、`node.save()` 继续被拒绝，
  `tests/python-sdk/test_code_view_names.py` 里有对应用例。

## 5. 测试结果

命令与最终读数（2026-12-12，本机）：

| 套件 | 命令 | 结果 | 耗时 |
| --- | --- | --- | --- |
| Node | `npm.cmd test` | 728 通过，0 失败，0 跳过 | 4.5 s |
| 前端构建 | `npm.cmd run build` | 通过（`vue-tsc` 0 错误，Vite 产出 `index.html`、`python-sdk.html`） | 7 s |
| 契约 | `python -B -m unittest discover -s tests/contracts` | 11 通过 | 0.2 s |
| Python Core | `python -B -m unittest discover -s tests/python-core` | 301 通过 | 0.3 s |
| Python SDK | `python -B -m unittest discover -s tests/python-sdk` | 155 通过 | 3.3 s |
| FastAPI | `python -B -m unittest discover -s tests/anae-api` | 63 通过 | 4.3 s |
| 示例 | `python -B examples/python-sdk/quick-start.py` | 退出 0，`same wav: True`，`render alloc: 0` | 2 s |
| 版本一致性 | `python -B scripts/check-version-consistency.py` | `OK all declared versions agree` | 0.1 s |
| wheel | `python -B scripts/build-python-sdk.py` | 41 个文件，版本 0.3.0，catalog 在内 | 3 s |
| 双入口 | `python -B scripts/verify-dual-entry.py` | 7/7 工程全部一致 | 2 s |

合计 1,258 项（Node 728 + 契约 11 + Core 301 + SDK 155 + API 63），比验收基线的 1,226 项多 32 项。
新增 32 项：代码视图命名 20 项、版本一致性 4 项、代码视图能力边界 4 项、HTTP 代码视图命名 2 项、
子图版本递增 2 项。另有 2 项原有用例改了夹具来源（采样 WAV 与 `save_code` 目标目录），断言内容
不变；版本断言的对照对象从写死的 `0.1.0` 换成 `pyproject.toml` 与 `anae.__version__`，比原来更
严格。本轮没有删除测试、没有放宽断言、没有跳过或用例改期望值。

失败与跳过：本轮四套 Python 套件和 Node 套件都没有失败、没有跳过。`tests/python-sdk` 里依赖原生
DLL 的渲染断言在 DLL 存在时实际执行，本机 DLL 在默认路径，因此没有跳过。CI 的 Linux 任务没有
DLL，这些用例会在那里跳过，`regression.yml` 会把跳过情况打印出来，并要求手动触发的
`native-render` 任务在设置 `ANAE_NATIVE_LIBRARY` 后不得出现跳过。

独立 wheel 验证（`work/m2-5-integration-repair/wheel/`）：

- 构建：`anae_sdk-0.3.0-py3-none-any.whl`，sha256 `cfd71f47aac71366e94fd7e9f7233a2ca366d0cf043af0f637fdd541f6cd6516`，
  41 个文件，含 `anae_sdk/module-catalog.json`。
- 安装：`pip install --no-index --no-deps --target work/m2-5-integration-repair/wheel/installed`，
  用 `python -B -S` 且 `PYTHONPATH` 只指向该目录运行，排除源码树回退。
- 读数：`graph`/`project`/`a-b`+`a_b`+`a_b_2`/`class`+`1osc`+40 字符长名四组往返全部通过且
  代码确定；图层+包络+子图（含公开参数与控制端口）+内嵌采样的组合工程，图相等、
  定义相等、采样绑定相等、渲染 WAV 逐字节相同（`602cf18f…`）。

## 6. 浏览器验证结果

真实 Chrome 159 通过 DevTools 协议驱动服务 `http://127.0.0.1:5199` 的
`apps/anae-editor/dist`。驱动脚本 `scripts/browser-verify.mjs`，证据在
`work/m2-5-integration-repair/browser/results-ui.json`、`findings.md` 与
`work/m2-5-integration-repair/screenshots/`（11 张，含 1366×768 与 1920×1080、明暗主题、文件与导出
菜单、音频监测、声层、素材、子图面板、子图内部编辑器）。

最终一轮 `--scenario all`（1920×1080，86 项检查）：**72 通过、1 失败、2 项产品缺口、11 项未能自动化**。

| 分组 | 通过 | 说明 |
| --- | --- | --- |
| 基础工程 | 18/19 | 新建会话、添加/移动/删除节点、数值与滑杆调参、音频连线、输出端设置、撤销、重做、多级撤销重做、保存、另存、重开、导入、导出、非法导入拒绝并保持状态 |
| 模块与目录 | 10/10 | 27 个模块 ID、分类、参数范围、混音器多输入、包络、时间线事件（隔离探针）、声层 |
| 素材 | 8/8 | 导入 WAV、入库、拖拽/双击建采样节点、删除、重开恢复、同名不同内容、两个节点引用同一素材、非法音频报错 |
| 子图 | 12/20 | 见下方缺口与未自动化说明 |
| 音频与导出 | 9/9 | 试听、停止、连续试听、中途停止再播、改参数再试听、左右峰值、波形频谱、导出 WAV 的 SHA、重开渲染 |
| 视觉与交互 | 13/14 | 深浅主题 LOGO、面板、连线、弹窗层级、两种窗口尺寸 |

**本轮修掉的前端缺陷**

1. **OUTPUT 终点卡在画布外**（`CanvasStage.vue`）：`fitToGraph()` 只按图节点算边界，终点卡固定在
   世界坐标 `(980, 210)`，1366×768 下卡和端口被裁掉，用户要先平移才能接输出。现在把终点卡算进
   边界，1366×768 新开页实测终点卡在 815–998 px、视口 248–1050 px，`visible: true`，缩放 74%。
   窗口从大尺寸缩到 1366 时不会自动重新取景，点一次「适应画布」即可，这一点在已知限制里记录。
2. **音频监测没有左右声道峰值**（`MonitorPanel.vue`、`projectStore.ts`）：面板把各声道折成一个
   峰值。现在逐声道计算峰值/RMS，双声道时显示「左峰值 / 右峰值」两格，单声道保持一行；分析请求改
   为 `channels: 2`，让监测数据本身是双声道。最终一轮 `audio.monitor-lr` 通过。
3. **编辑旧版本子图后保存新版本失败**（`subgraph-adapter.ts`）：原实现按被编辑定义的版本递增，
   编辑 0.1.0 而 0.1.1 已存在时会算出重复版本，校验拒绝后编辑器停在原地。新增
   `latestDefinitionVersion()`，从目录里的最大版本递增，并补了 2 项 Node 单元测试。
4. **采样卡的 `sampleId` 可编辑**（`CanvasStage.vue`）：`sampleId` 是内嵌素材的内部句柄，
   暴露成数字输入框会让人把它当成音色参数，改了之后节点指向不存在的句柄而绑定仍是旧文件。现在
   采样卡不再渲染这个参数。

**仍存在的产品缺口（记录，不在本轮修复）**

- **子图内部布局不持久化**（`findings.md` D3）：定义编辑器拖好的位置只在当前会话里有效，保存新
  版本后 `metadata.definitionLayouts` 仍为空。`anae_core` 的 `metadata.set` 只接受
  `layout`/`nodeNames`/`sampleBindings`，前端没有可用的写入通道，要修需要给公共文档事务增加
  `definitionLayouts` 字段并同步 TypeScript 类型、HTTP 契约与测试，属于契约变更，另立提案。
- **画布上删不掉一条连线**（D5）：`.wire-path` 只渲染不接收事件，删错线只能立刻 Ctrl+Z 或删掉端点
  节点。命令层支持 `connection.remove`，缺的是点击/框选与删除的交互设计。

**未能自动化的 11 项**在 `results-ui.json` 里标为 `ok: null`，都记录了原因，没有按通过计：
子图多输入输出、事件端口定义、嵌套子图、删除全部调用后删定义（需要每个用例独立干净工程，
组合场景里前面的失败会级联）、时间线增删与声层赋值（隔离探针里通过，组合场景里超时）、
另存为/打开对话框（本机有 tkinter，点了会弹出阻塞式系统对话框）、素材拖放（HTML5 拖放在
headless Chrome 里没有触发 Vue 的 drop 处理器）。子图流程里实际观察到的通过项：创建定义、
3 个调用实例、进入/退出内部编辑器、保存新版本 0.1.1 与 0.1.2、实例自动升级、公开参数
（frequency、gain）、实例独立取值（777 与 880）、子图内部 WAV 槽、实例化旧版本 0.1.0、
使用中的定义拒绝删除。

最后一条失败项 `basic.connection-control` 是驱动器的坐标问题，不是产品缺陷：同一轮里音频连线和
事件连线都通过，我用独立探针在 1920×1080 上从 `lfo-1.controlOut` 拖到 `gain-1.modulationIn`，
图里出现 `lfo-1.controlOut->gain-1.modulationIn`（rev 4）。驱动器给 `gain-2` 选的目标点被相邻
卡片盖住，落到别的元素上，这一项按驱动器限制记录。

控制台与网络错误各 4 条，全部来自故意走的失败路径断言：非法工程路径 422、修订冲突 409、
锁定范围 423、非法编辑 422。页面没有未捕获异常。

## 7. 工程与音频一致性

`scripts/verify-dual-entry.py` 自动起一个独立 FastAPI 实例（自有会话目录），对七个工程执行：
用 `anae` 门面建工程并保存 → HTTP 打开同一文件 → 新的 SDK 进程打开同一文件 → 两边渲染 →
比较图、修订、定义、定义布局、采样绑定、素材、布局、节点名、WAV；再对代码视图做
`save_code` → `from_code` → 渲染对照。

| 工程 | 图 | 修订 | 定义/布局 | 采样绑定 | WAV（SDK = HTTP = 代码视图） |
| --- | --- | --- | --- | --- | --- |
| A 基础振荡器与增益 | 相等 | 相等 | 相等 | 无 | `96ba6df6058cae40…` |
| B 噪声、滤波与控制调制 | 相等 | 相等 | 相等 | 无 | `2538997feb55d760…` |
| C 多声层与混音 | 相等 | 相等 | 相等 | 无 | `92b44d8c3e600553…` |
| D 时间线、事件与包络 | 相等 | 相等 | 相等 | 无 | `6386d42bdb4cdd11…` |
| E 多实例子图 | 相等 | 相等 | 相等 | 无 | `3d78159478f5457f…` |
| F 内嵌 WAV 采样 | 相等 | 相等 | 相等 | 相等 | `5b52e9075a3831ee…` |
| G 子图+公开参数+内嵌采样组合工程 | 相等 | 相等 | 相等 | 相等 | `cb88592b6c6239bc…` |

七个工程在 SDK、HTTP 和代码视图重建后三条路径上的 WAV 摘要完全相同，说明同一份工程在三个入口
得到同一份 PCM。工程 G 使用接受过的 `tests/fixtures/handoff/v4-pilot.soundgraph.json`：高层
门面的子图构建器不支持子图内部采样槽，会在 `subgraph.add(..., sample=...)` 处明确抛
`UnsupportedCapability`，本轮不绕过这条限制。

代码视图的能力边界用单元测试固定：`schemaVersion 0.3.0` 定义、锁定节点、锁定图层、首图层不是
`main` 四种情况都抛 `UnsupportedCapability`，消息里写明原因。

## 8. 已知限制与未解决事项

- **远端状态未核对。** 网络不可用，`git fetch` 与 `git ls-remote` 都失败。远端是否有新提交、
  标签和分支变化本轮无法确认。
- **原生引擎未重建。** 本轮沿用 12 月 10 日的构建产物，没有在新机器上重跑 Zig/miniaudio
  构建，也没有跨平台原生验证。`build.ps1` 现在支持 `ANAE_ZIG` 与 `ANAE_MINIAUDIO_DIR`，
  缺依赖时的报错写明版本和获取地址，但这条路径本轮没有在一台没有依赖的机器上实测。
- **子图内部布局不持久化。** 定义编辑器的位置只在当前会话内有效。`metadata.set` 没有
  `definitionLayouts` 字段，前端无法写回；补这个能力要动公共文档事务契约并同步 TS 类型、HTTP
  契约与测试，另立提案等评审。
- **画布上不能删除连线。** 命令层支持 `connection.remove`，画布没有点击/框选连线的交互，删错线
  只能立刻 Ctrl+Z 或删掉端点节点。这是缺一个交互设计，不在本轮范围内。
- **子图内部采样槽仍不能由 Python 高层门面创建。** Studio 可以编辑带内部采样槽的定义，
  代码视图遇到 `0.3.0` 定义会明确拒绝。要打通需要文档级事务契约，属于架构决策，本轮不实施。
- **窗口尺寸变化后不会自动重新取景。** 新开页面会把 OUTPUT 终点卡算进取景范围，从大窗口缩到
  1366 时不重新取景，终点卡可能落到可视区外，点一次「适应画布」即可（该按钮现在也包含终点卡）。
- **调色板拖放的落点在第一张卡被拖动前可能忽略 Y 坐标**（`findings.md` D10）：拖放后立即
  产生一个由自动布局占位的节点，拖动任意节点一次之后同样的操作会按落点放置。本轮记录未修。
- **OUTPUT 终点卡的端口在卡片左边缘**，端口圆点与节点标题文字重叠，命中测试有时落到标题上；
  点卡片左边缘靠外的一侧可以稳定选中。本轮记录未修。
- **HTTP `code/apply` 只支持图差量。** 子图定义、素材和布局变更可以预览，应用时返回 422。
- **没有真实声卡与听感验收。** 浏览器播放是 headless Chrome，`--mute-audio`，只验证用户点击触发、
  状态切换、音量参数和 WAV 字节；不声称任何听感结论。
- **两处授权范围外的改动已记录理由：** `packages/native-engine/build.ps1` 与
  `packages/native-engine/README.md` 属于 15b 明确要求检查的原生依赖准备方式，改动只是把依赖
  路径改成可配置并补获取说明，不涉及引擎代码。
- **示例文件有历史编码损坏。** `examples/python-sdk/subgraph-sample-project.py` 的文档字符串里
  有 4 处乱码（`鈥?`），不影响执行，也不在本轮授权路径内，未修改，留作后续清理。

## 9. Git 分支盘点

`git status` 在开工时只有 Tech Leader 的三份未提交文档；本轮改动全部在 `fix/m2-5-integration-review`
工作树里。`git tag` 为空。两个工作树：`anae-architecture-migration`（`architecture-migration`
分支，04828fe，98 条未提交记录）与 `anae-integration`（本轮分支）。两者都保留。

| 分支 | HEAD | 用途 | 合并状态 | 独有提交 | 工作树 | 建议 |
| --- | --- | --- | --- | --- | --- | --- |
| `origin/main` | `fa36321` | 当前候选 | — | 0 | 由本工作树使用 | 合并前保持不动 |
| `fix/m2-5-integration-review` | `fa36321` + 本轮改动（未提交） | 本轮返修 | 未合并 | 本轮改动 | 有未提交改动 | 交 Tech Leader 复核后提交 |
| `integration/frontend-python-sdk` | `fa36321` | 上一轮集成分支 | 已进 main | 0 | 无 | 归档 |
| `anae-python-sdk` / `origin/anae-python-sdk` | `f231ec0` | Python SDK 阶段 | 已进 main（滞后 27） | 0 | 无 | 归档 |
| `architecture-migration` | `04828fe` | M2.5 架构迁移 | 已进 main（滞后 43） | 0 | 另有工作树，98 条未提交 | 保留，等负责人确认未提交内容归属 |
| `m2-5-native-dsp` | `04828fe` | 原生 DSP 阶段 | 已进 main（滞后 43） | 0 | 无 | 归档 |
| `origin/frontend/anae_studio` | `991477a` | Developer B 前端 | 已进 main（滞后 26） | 0 | 无 | 归档 |
| `origin/anae-core` | `9d0cf88` | Core 阶段 | 未合并 | 2 条（`ANAE Core`、公开文档精简） | 无 | 待确认，独有提交不能只凭名称删除 |
| `origin/soundgraph-ir` | `bf7468b` | SoundGraph IR | 未合并 | 2 条 | 无 | 待确认 |
| `origin/soundgraph-expand` | `8018f53` | 子图扩展 | 未合并 | 1 条（公开文档精简） | 无 | 待确认 |
| `origin/text-agent` | `6b3c47e` | 文本 Agent 原型 | 未合并 | 2 条 | 无 | 待确认 |

本轮没有删除分支、没有强制推送、没有改写历史、没有清理任何工作树。

## 10. 建议下一步

1. Tech Leader 独立复验：先跑第 5 节的命令，再看 `work/m2-5-integration-repair/results.json`
   与浏览器证据，重点抽查代码视图命名修复和双入口 WAV 摘要。
2. 网络恢复后核对远端 `main`、标签与未合并分支，再决定归档清单。
3. 复验通过后由 Tech Leader 提交并推送当前分支，按授权合并；`M2.5` 状态改为正式验收通过，
   再讨论 M3 准入。
4. 架构层面的两个提案等评审：子图内部采样槽的文档事务契约、HTTP 文档级代码应用。
