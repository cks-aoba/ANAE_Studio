# M2.5-15 · Python SDK 打包、版本 0.3.0 与前端客户端对齐

2026-12-11。用户要求：把 Python SDK 已知缺陷补齐、做到可 `pip` 安装，并推送到分支；
同时确认 ANAE 版本号是否该升级。

## 执行交接

- **目标**：
  1. `packages/anae-core/python/pyproject.toml` + 包内 README，构建 `anae-sdk` wheel（含
     `anae`、`anae_sdk`、`anae_core` 与生产 `module-catalog.json`）；在仓库外验证安装、导入、
     编辑、代码视图、渲染与重开。
  2. 版本决策与落地：ANAE 产品/Python SDK = **0.3.0**；SoundGraph schema 保持 **0.2.0**、
     v4 工程格式保持 v4，写清三类版本号的升级规则；同步 `anae.__version__`、root
     `package.json`、`VERSION`、CHANGELOG、README。
  3. 前端接口补齐：`packages/anae-api-client` 增加 code payload/validate/complete/preview/apply
     类型与方法，并有运行时测试。
  4. 打包检查：`tests/python-sdk/test_packaging.py`；`scripts/build-python-sdk.py` 可复跑。
- **允许修改**：`packages/anae-core/python/{pyproject.toml,README.md,anae/__init__.py}`、
  `packages/anae-api-client/src/index.ts`、`tests/python-sdk/test_packaging.py`、
  `tests/anae-editor/migration-client.test.ts`、`scripts/build-python-sdk.py`、`VERSION`、
  root `package.json`、`README.md`、`CHANGELOG.md`、`docs/python-sdk.md`、
  `docs/versioning.md`、`packages/anae-core/python/anae/README.md`、本卡、任务索引、
  `docs/PROGRESS.md`、`docs/STATUS.md`。不修改 Core/SDK 规则、Schema、HTTP/TS/C ABI 形状。
- **依赖**：M2.5-11～14；本机 setuptools 75 / wheel 0.44 / Python 3.12；生产原生 DLL。
- **验收**：
  1. `pip wheel` 构建成功，wheel 内 5 个关键文件/生产 catalog 存在，版本与
     `anae.__version__` 一致；
  2. 仓库外临时目录通过 wheel 安装后：`import anae`、catalog 28、编辑/代码视图、渲染
     （设置 `ANAE_NATIVE_LIBRARY`）、`from_code` 往返通过；
  3. TS client 新方法通过 `node --test`，项目既有类型检查剩余错误仅为既有 Vue 声明；
  4. Python SDK 127/127、Core 301/301、API 61/61、TS client 17/17。

## 交付记录 · Programmer，2026-12-11

**状态**：自测通过；新增包/接口为候选公共发布，待 Developer A 评审。只提交到
`anae-python-sdk` 分支，未合并 `main`。

**改动**

- 新增 `packages/anae-core/python/pyproject.toml`（`anae-sdk` 0.3.0，`anae`/`anae_sdk`/
  `anae_core`，catalog package-data，零第三方依赖，Python ≥3.10）与包 README。
- 版本：`anae.__version__`、root `package.json`、`VERSION` → 0.3.0；CHANGELOG 增 0.3.0；
  root README 增当前版本行与 Python SDK 安装段落；新增 `docs/versioning.md` 说明三类版本。
- `packages/anae-api-client/src/index.ts`：新增 `CodePayload`/`CodeValidation`/
  `CodeCompletion`/`CodePreview`/`CodeApplyResult` 等类型与 `code/validateCode/completeCode/
  previewCode/applyCode` 方法；`tests/anae-editor/migration-client.test.ts` 增运行时用例。
- `tests/python-sdk/test_packaging.py`（3 项）、`scripts/build-python-sdk.py`。
- `docs/python-sdk.md`：安装改为 `pip install anae-sdk`，补验证安装/原生库说明；包
  `anae/README.md` 边界更新。
- 本卡、任务索引、PROGRESS/STATUS。

**复跑命令（迁移根目录）**

```powershell
python -B scripts/build-python-sdk.py
python -B -m unittest discover -s tests/python-sdk -p "test_packaging.py" -v
python -B -m unittest discover -s tests/python-sdk
python -B -m unittest discover -s tests/anae-api
node --experimental-strip-types --test tests/anae-editor/migration-client.test.ts
```

**实际读数**

| 验收项 | 读数 |
| --- | --- |
| wheel | `anae_sdk-0.3.0-py3-none-any.whl`，40 个文件，sha256 `6344af770f57265f00222463fc2adbd58b239194870dbbfab7421b91ca1c15ba`（某次构建；每次构建会变） |
| wheel 内容 | `anae/__init__.py`、`anae/editor.py`、`anae_sdk/module-catalog.json`、`anae_sdk/__init__.py`、`anae_core/core.py` 均在；Metadata `Name: anae-sdk`, `Version: 0.3.0`, `Requires-Python: >=3.10` |
| 仓库外安装 | 临时 target 安装后 `import anae` 版本 0.3.0、catalog 28；编辑→代码视图→`render`（4800 帧，sha `273a054b308d…`）→`from_code` 往返一致 |
| Python 测试 | SDK **127/127**（含 3 项 packaging）；Core **301/301**；API **61/61** |
| TS client | **17/17** 运行时用例；`tsc --noEmit` 仅剩既有 Vue 模块声明错误（2 条，未触及本次文件） |
| 版本一致性 | pyproject 0.3.0 == `anae.__version__`；SoundGraph schema 仍 0.2.0、v4 工程格式不变 |

**边界 / 未覆盖**

- wheel 不包含平台原生 DLL；用户需构建并设置 `ANAE_NATIVE_LIBRARY`/`library_path=`，平台
  轮子（win_amd64/linux）另立任务。
- 未上传 PyPI；只是可构建安装的 wheel 与分支代码。
- “完善 Python SDK”仍有已知边界：`apply` 只支持图差量、锁定对象/子图内部采样/
  编辑已有子图定义不支持、执行器不是安全沙箱、注释/源码原文不保真；这些在任务卡
  M2.5-13/14 与 `docs/versioning.md` 登记，后续版本处理。
- 版本决策：产品/Python SDK 升 0.3.0；**不升** SoundGraph 0.2.0（公共 IR 未破坏），
  1.0 等公共契约稳定后再考虑。

**证据**：wheel 在 `work/m2-5-sdk-facade/dist/`，安装 smoke 输出可复跑；`scripts/build-python-sdk.py`。

## 返修记录 · 2026-12-12（M2.5-15a / 15b）

**状态**：Programmer 自测通过，待 Tech Leader 复验。详情见
[返修报告](../../m2-5-integration-repair-report.md)。

- 文档页版本改用构建期注入：`vite.anae-editor.config.ts` 读 `VERSION` 并定义
  `__ANAE_VERSION__`，新增 `apps/anae-editor/src/docs/sdkVersion.ts` 作为共享来源；
  `PythonSdkDocsApp.vue` 的徽标与首屏徽章改用它。构建后的 `/python-sdk.html` 实测显示
  `v0.3.0` 与 `anae 0.3.0`。
- `pythonSdkContent.ts` 重写安装章节（源码路径、本地 wheel 构建、`--target` 隔离安装、
  源码目录 pip 安装、原生 DLL、无 DLL 可用范围、平台限制），并新增“版本对照”表区分产品、
  SDK、Schema、生产模块、子图定义、工程格式与 HTTP API；安装问答里“wheel 待开发”的说法删除。
- 版本漂移修复：`anae_sdk.__version__` 从 `0.1.0` 对齐到 `0.3.0`；新增
  `scripts/check-version-consistency.py` 与 `tests/python-sdk/test_version_consistency.py`，
  覆盖 `VERSION`、`package.json`、`pyproject.toml`、`anae.__version__`、`anae_sdk.__version__`、
  Schema 文件名与 `$defs.SchemaVersion.const`、子图 `schemaVersion`、工程格式、HTTP API、前端
  共享版本模块、CHANGELOG 与文档表格。
- `scripts/build-python-sdk.py` 默认输出改到 `dist/python-sdk`，并改在临时副本里构建，源码树
  不再残留 `egg-info`/`build`。
- 采样测试改用 `support.write_test_wav` 生成的临时 WAV，不再依赖示例产物；`save_code` 写临时目录。
- CI 新增 `.github/workflows/regression.yml`（Node、契约、Core、SDK、API、wheel 构建与隔离安装、
  版本检查，另设需要原生 DLL 的手动 Windows 任务）；`contract-checks.yml` 的 jsonschema 对齐
  到 4.26.0。
- 读数：SDK 155/155、API 63/63、Core 301/301、契约 11/11、Node 726/726；wheel 独立安装后四组
  命名往返与组合工程往返通过，WAV 逐字节相同。
