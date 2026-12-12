# 2026-12-12 · Tech Leader 复验 M2.5-10c

本轮在 fa36321 的返修工作树上复验。GitHub 新增的 b000184 只改 README。架构与 SDK 通过，Studio 有条件通过。[当前结论](STATUS.md)优先于下方历史自测和首轮记录。

- Node 728、契约 11、Core 301、SDK 155、API 63，共 1,258 项通过。npm run build 和 scripts/check-version-consistency.py 通过。
- 使用 Zig 0.15.2 与 miniaudio 877ea4a 在独立目录重建 Windows DLL、runner 和 WASM，原生自检零失败，21 条 runner 记录。新 DLL 的 SHA-256 为 9e3b75a7c403a4fd24d9296019854e89a85e03b99cbbfd35e57052793b714ee5。干净副本起初少四份计划，Core 跳过一项。核对 manifest 哈希并纳入 tests/fixtures/native-plans 后，Core 301、SDK 155、API 63 在新构建上均通过。
- 独立 wheel 0.3.0 通过四组命名和组合工程验证。脚本、子图定义、绑定和音频往返一致。scripts/verify-dual-entry.py 的七组工程验证的是 HTTP 与 SDK。浏览器另验 WAV 导出及重开哈希，不将七组计为 UI 三方对照。
- 浏览器首次复跑受会话路径、未跟踪的测试 WAV 和共用调试端口影响。脚本现生成临时素材、分配独立端口、保留已有输出，不再关闭其他会话。最终独立记录 85 条，71 通过、1 失败、2 个已知缺陷、11 条未自动化。输出卡检查被重复登记一次跳过，已移除重复行。按唯一 ID 为 84 项，其中 10 项未覆盖。控制连线在 1366 的单项通过，1920 的组合场景超时，原因待确认。
- 1920×1080 下运行后缩到 1366，输出卡越界。子图内部拖动后保存新版本，definitionLayouts 为空。导出 WAV 与服务端一致，重开哈希稳定。未验证物理声卡、系统文件弹窗或真实听感。
- CI 原方案让 Linux API 任务读取 Windows DLL，手动 Windows 任务也未构建依赖。现由 Windows 任务先构建再跑三组 Python 测试，wheel 单独安装构建依赖。远端绿灯需另核。

## 复跑

按 [README](../README.md) 配置依赖并构建。下列命令使用新的本机证据目录。启动独立 FastAPI 时将 ANAE_SESSIONS_DIR 设为 work/recheck/sessions，ANAE_API_UI_DIR 设为 apps/anae-editor/dist，使用 25205 端口。避免连接创作中的会话。

```powershell
npm.cmd test
npm.cmd run build
python -B scripts/check-version-consistency.py
foreach ($suite in 'contracts','python-core','python-sdk','anae-api') {
  .venv/Scripts/python -B -m unittest discover -s "tests/$suite"
  if ($LASTEXITCODE) { throw $suite }
}
.venv/Scripts/python -B scripts/verify-dual-entry.py --out work/recheck/audio
node scripts/browser-verify.mjs --base http://127.0.0.1:25205 --out work/recheck/ui --sessions work/recheck/sessions --shots work/recheck/shots --width 1920 --height 1080 --scenario all
```

本机日志在 work/tl-final，最终浏览器证据在 work/tl-isolated/browser/results-ui.json。旧证据见[自测报告](development/m2-5-integration-repair-report.md)。

# 2026-12-12 · M2.5 集成返修（Programmer 自测）

返修分支 `fix/m2-5-integration-review`，起点 `fa3632195e702d545d324cefab596b645ff0335d`。
报告见[返修报告](development/m2-5-integration-repair-report.md)，证据在
`work/m2-5-integration-repair/`。

## 代码视图命名缺陷

`_Names.unique` 现在登记全部已分配名称（包括 `_2` 这类后缀）并预留脚本句柄 `anae`/`project`/
`graph`/`subgraph` 与校验黑名单，冲突时按 `base`、`base_2`、`base_3` 探测。扩展审计另外修掉三处
同类问题：子图事件端口属性被校验器误拒、`id`/`class` 这类参数名生成非法关键字、非标识符端口名
生成无法解析的属性。非标识符端口现在明确抛 `UnsupportedCapability`。

复现脚本：`work/m2-5-integration-repair/sdk/repro-code-view.py`。修复前三个工程分别报
AttributeError、InvalidSchema、InvalidGraph，修复后全部往返一致。

## 版本与文档

`anae_sdk.__version__` 从 `0.1.0` 对齐到 `0.3.0`（检查器发现的漂移）。新增
`scripts/check-version-consistency.py`，逐项比对 `VERSION`、`package.json`、`pyproject.toml`、
`anae.__version__`、`anae_sdk.__version__`、Schema 文件名与 `$defs.SchemaVersion.const`、子图
`schemaVersion`、工程格式、HTTP API、前端共享版本模块、CHANGELOG 与文档表格。前端文档页的版本
改为构建期从 `VERSION` 注入（`vite.anae-editor.config.ts` 定义 `__ANAE_VERSION__`）。

SDK 文档页重写安装章节：源码路径、本地 wheel 构建、`--target` 隔离安装、源码目录 pip 安装、原生
DLL 构建与查找、哪些功能不需要 DLL、当前平台支持与限制，并新增“版本对照”表区分产品、SDK、
Schema、生产模块、子图定义、工程格式与 HTTP API。安装问答里“wheel 尚未完成”的说法已删除。

## 安装、测试与 CI

- 采样测试改用 `support.write_test_wav` 生成的临时 WAV，不再依赖
  `examples/python-sdk/out/quick-start.wav`。
- `scripts/build-python-sdk.py` 默认输出改到 `dist/python-sdk`，并在临时副本里构建，源码树不再
  留下 `egg-info` 或 `build` 目录。
- `build.ps1` 支持 `ANAE_ZIG`、`ANAE_MINIAUDIO_DIR`，缺依赖时报错写明版本与下载地址。
- `vite.anae-editor.config.ts` 给开发服务器加了 `/api/anae` 代理，`npm run dev` 配合同端口
  FastAPI 即可用。
- 新增 `.github/workflows/regression.yml`：Node、契约、Python Core、Python SDK、API、wheel 构建
  与隔离安装、版本检查；需要原生 DLL 的渲染断言单独列为手动 Windows 任务，并要求设置
  `ANAE_NATIVE_LIBRARY` 后不得出现跳过。

## 可复跑读数

窗口：Windows 11 10.0.22631、Python 3.12.7、Node 24.18.0、Chrome 159.0.8154.58；原生 DLL
`7e7f90d7…`（与 `build/build.json` 和 `/healthz` 一致）。

```powershell
npm.cmd test
npm.cmd run build
$env:PYTHONPATH = "packages/anae-core/python"
$env:ANAE_NATIVE_LIBRARY = (Resolve-Path work/m2-5-native-engine/build/anae-native.dll).Path
foreach ($suite in 'contracts','python-core','python-sdk','anae-api') {
    python -B -m unittest discover -s "tests/$suite" -v
}
python -B scripts/check-version-consistency.py
python -B scripts/build-python-sdk.py
python -B scripts/verify-dual-entry.py
python -B examples/python-sdk/quick-start.py
```

| 检查 | 本轮结果 |
| --- | --- |
| Node、`vue-tsc`、Vite | 728 通过、0 失败、0 跳过；构建通过 |
| 契约 / Core / SDK / API | 11、301、155、63 项全部通过，无跳过 |
| 版本一致性 | 通过 |
| wheel | `anae_sdk-0.3.0-py3-none-any.whl`（41 文件）；`pip --target` 隔离安装后用 `python -B -S` 复验四组命名往返与组合工程，WAV 逐字节相同 |
| 双入口 | 七个工程在 SDK/HTTP/代码视图三条路径上的图、修订、定义、采样绑定和 WAV 摘要一致 |
| 浏览器 | 见 `work/m2-5-integration-repair/browser/` 与返修报告的浏览器章节 |

## 未完成与风险

远端网络不可用，未核对远端 main、标签与未合并分支，未推送。未在全新机器重建原生 DLL，未做跨平台
原生验证，没有物理声卡与听感验收。子图内部采样槽（定义 0.3.0）仍不能由 Python 高层门面创建，
代码视图对该类定义明确拒绝。

---

以下为上一轮（Tech Leader 独立复验）的记录，保留原文。

候选 `fa3632195e702d545d324cefab596b645ff0335d`。结论和后续分工见[状态](STATUS.md)及[任务表](development/tasks/README.md)。

## SDK 代码视图会改写变量

在工作树根目录设置 PYTHONPATH 为 packages/anae-core/python，或安装本次 wheel，逐组运行下列脚本。三个输入都能正常建图。源码和独立安装包均可复现。

```python
import anae

for ids in (["graph", "g"], ["project", "g"], ["a-b", "a_b", "a_b_2"]):
    p = anae.Project()
    try:
        with p.edit() as graph:
            prev = graph.add("noise.white", id=ids[0])
            for name in ids[1:]:
                node = graph.add("gain", id=name)
                graph.connect(prev, node)
                prev = node
            graph.output(prev)
        print(p.code)
        q = anae.from_code(p.code)
        try:
            assert q.session.read_graph() == p.session.read_graph()
        finally:
            q.close()
    except Exception as error:
        print(ids, type(error).__name__, error)
    finally:
        p.close()
```

- `graph` 覆盖编辑上下文，第二次 add 抛出 AttributeError。
- `project` 覆盖工程句柄，导入报 InvalidSchema。
- `a-b` 和 `a_b` 经转换后分别占用 a_b 和 a_b_2。第三个 ID 又得到 a_b_2，最后一条连接变成自连，导入报 InvalidGraph。
- 定位到 [code.py](../packages/anae-core/python/anae/code.py) 的 _Names.unique。它只按输入名称计数，遗漏了已分配的后缀和脚本自用名称。问题影响导出后重建，未观察到源工程被改写。

另有功能差异。Studio 能编辑带内部采样槽的子图，但代码视图遇到 0.3.0 子图定义、锁定对象或首层非 main 会明确拒绝。HTTP apply 仅支持图差量。以上按原任务边界记录，暂不承诺所有 Studio 工程都能转成代码。

## 可复跑结果

Windows、Node 24.18.0、Python 3.12.7。使用当前工作树已有依赖和 12 月 10 日的原生库。本轮未在全新机器重建 DLL。

```powershell
npm.cmd test
npm.cmd run build
$env:PYTHONPATH = ".migration-local/python;packages/anae-core/python"
$env:ANAE_NATIVE_LIBRARY = (Resolve-Path work/m2-5-native-engine/build/anae-native.dll).Path
python -B examples/python-sdk/quick-start.py
foreach ($suite in 'contracts','python-core','python-sdk','anae-api') {
    python -B -m unittest discover -s "tests/$suite"
}
```

| 检查 | 本轮结果 |
| --- | --- |
| Node、vue-tsc 和 Vite | 726 通过，构建成功 |
| JSON Schema 示例、Core、SDK、API | 分别通过 11、301、127、61 项。首次 SDK 跳过 1 项，生成示例 WAV 后复跑无跳过。上面三个新增反例未计入套件。 |
| wheel | 复制包源码到 work/tl1212-src，运行 scripts/build-python-sdk.py --package-dir work/tl1212-src --out work/tl1212-wheel。通过 pip install --no-index --no-deps --target work/tl1212-installed 安装该 wheel。在安装目录用 python -B -S 读取示例工程，再从代码重建。两次 0.5 秒 WAV 与示例一致。 |
| 新前端 | 使用构建产物、独立会话目录、本地 FastAPI 和静音 headless Chrome。创建 FXChain 后已有一个调用，再插入后共有两个。删除定义被正确拒绝。原脚本只删了第二个调用，补删第一个后定义成功删除，服务端返回空定义列表。 |

示例音频为 48 kHz 单声道 24000 帧。SHA-256 为 `ac77eba7e711c750d08cbecca8c215527aec6cc69f6b5cf26c27d0dd6e8e5823`。本机日志和浏览器复跑脚本位于被 Git 忽略的 `work/tl1212-*`，其中 ui2.mjs 与 ui2.log 是第二轮结果。未测物理声卡、真实模型或跨平台安装。

## 交接与历史证据

- GitHub 地址为 https://github.com/cks-aoba/ANAE_Studio 。验收前工作树干净。integration/frontend-python-sdk 与本地 origin/main 一致，却跟踪 origin/frontend/anae_studio，显示领先 26。已用 git branch --unset-upstream 解除错误跟踪。本地没有同名远端跟踪引用，也没有标签。git ls-remote --heads --tags origin 连接超时，无法确认实时远端。
- 本地记录显示 anae-python-sdk、frontend/anae_studio 的分支尖端已进入候选。origin/anae-core、soundgraph-ir、soundgraph-expand、text-agent 的尖端均非候选祖先，不能仅凭名称删除。旁边的 anae-architecture-migration 和 anae-m2-5-native-dsp 分别有 98、10 条 git status --porcelain 记录，全部保留。
- 当前集成树缺少 PROJECT、STATUS、PROGRESS 和任务索引。本轮补建后三份。历史对照来自相邻 anae-m2-5-native-dsp 的项目文档、首批复验、07–09 交付清单、09 目录提案及 M1-06 后续记录。旧 Web Audio 路径的验证不能替代原生运行时复验。
- 相邻 anae-architecture-migration 的 work/m2-5-acceptance/evidence/m2-5-10-results.json 标明旧基线 04828fe，浏览器 24 项和双入口 36 项属于[此前自测](development/m2-5-10-acceptance-report.md)。本轮未将其计入通过数。
- [网页版本](../apps/anae-editor/src/docs/PythonSdkDocsApp.vue)写死 v0.2.0，[安装问答](../apps/anae-editor/src/docs/pythonSdkContent.ts)仍称 wheel 待开发。根 README 只启动 Vite，服务说明仍指向已退出构建的 web-audio.html。现有 GitHub 工作流仅跑契约相关检查。
