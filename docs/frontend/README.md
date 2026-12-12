# ANAE Studio Web 前端交接

> 面向将直接开发 **ANAE Studio 早期前端**的同学。目标是让前端从公共仓库独立完成 Studio
> 的画布、节点、连线、参数、试听与工程交互；声音执行统一走 C++ Native Engine，旧 Web Audio
> 编辑器不再作为产品入口。Agent 相关界面先预留位置与接口，等 Agent 后端完成后由前端补齐。

## 1. 项目结构（前端视角）

```
Vue Studio（前端负责）
  apps/anae-editor/                 页面、组件、样式、画布与交互
        │  packages/anae-api-client（前端维护的 HTTP client）
        ▼
FastAPI 服务（后端，services/anae-api）
  ├─ 工程 session / 编辑 / 保存 / 事件 / 试听 / 渲染 WAV
  ▼
Python SDK（packages/anae-core/python/anae_sdk）
  ▼
C++ Native Engine（packages/native-engine）
```

浏览器只通过 HTTP 与后端通信；Studio 的权威状态在服务端 `ProjectSession`，前端不自行
递增修订、不伪造回执、不直接调用 Core/native。

## 2. 前端直接负责“早期 Studio”

不是只做演示页，也不是继续维护旧 Web Audio 编辑器。前端接手范围：

- 普通画布：节点、连线、框选、拖拽、缩放、删除、撤销/重做、选中与属性面板；
- **完整节点目录**：从 `/api/anae/v1/modules` 动态读取 **28 个版本定义 / 27 个模块 ID**
  （24 个原 Studio 内建 ID + triangle/square/sawtooth 波形插件），不要写死当前演示页的
  3 个模块；
- 节点参数表单、端口类型校验、事件/控制连线、子图与公开参数、时间线与嵌入采样；
- 工程新建/打开/保存/另存/重开，修订冲突提示与刷新；
- 试听、停止、导出 WAV，页面导出与同一修订的服务端/SDK 渲染一致；
- Studio 视觉与交互整体设计（早期版本允许逐步完善，不等待 M5 视觉翻新）。

**旧 Web Audio 编辑器废弃**：`/web-audio.html` 不再构建、不再作为入口，也不再新增功能。
旧源码可以暂时作为声音行为参考保留，但前端不投入维护；达到新 Studio 功能覆盖后即可删除。

## 3. C++ Native Engine 节点能力

- 原生引擎实现 **28 个版本定义 / 27 个模块 ID**：原 Studio 24 个内建模块 ID 全部实现且可
  加载；`anae.sample-player` 有 0.1.0/0.2.0；另含 triangle/square/sawtooth 三个波形插件。
- 生产模块目录：`packages/anae-core/python/anae_sdk/module-catalog.json`；服务 `/modules`
  返回同一份定义。前端应把它作为唯一节点清单。
- 每个定义包含 ports、parameters、默认值、端口 kind（audio/control/event）等，足够生成
  节点 UI 和连线路由，不需要为每个节点写死表单。
- 已知边界：并非所有节点都与旧 Web Audio 逐样本一致，部分模块有已记录的行为差异（例如
  delay 补偿、distortion/saturation 过采样、压缩器 look-ahead）；前端验收以“加载、编辑、
  渲染成功、WAV 可对照”为准，不承诺全部节点听感与旧实现完全相同。
- 当前 Studio（`apps/anae-editor/src/studio/`）已经按 `/modules` 动态渲染 27 个模块 ID 的
  完整目录，早期的 3 模块演示页只作为 `MigrationApp.vue` 保留在 `src/migration/` 里。

## 4. 前端与后端的职责边界

**前端 owner：** `apps/anae-editor/`、`packages/anae-api-client/`、`tests/anae-editor/`。

**只读/需评审：** `docs/contracts/`、`packages/contracts/`、`packages/soundgraph/`。
改公共契约（字段、错误码、事件、HTTP 路由）必须走后端/架构 review。

**后端 owner：** `services/anae-api/`、`packages/anae-core/python/`、
`packages/native-engine/`。前端发现 API 不足，开 issue 描述场景，由后端加接口后前端消费。

## 5. 本地启动

```powershell
npm ci
npm.cmd run build                 # Vue 类型检查 + 构建 apps/anae-editor/dist（含 /python-sdk.html）
npm.cmd test                      # Node 测试（含 Studio client 测试）

# 后端：第一次先建虚拟环境并装服务依赖（Windows 路径；其他平台用 .venv/bin/python）
python -m venv .venv
.venv/Scripts/python -m pip install -r services/anae-api/requirements.txt

$env:PYTHONPATH = "packages/anae-core/python"
$env:ANAE_SESSIONS_DIR = "work/anae-studio-sessions"
$env:ANAE_API_UI_DIR = "apps/anae-editor/dist"
.venv/Scripts/python -B -m uvicorn app:create_app --factory --app-dir services/anae-api --host 127.0.0.1 --port 5199
```

打开 `http://127.0.0.1:5199/`。没有原生 DLL 时编辑、保存和代码视图可用，渲染报错并提示
构建命令（见 `packages/native-engine/README.md`）。

只想改前端时可以只开 Vite：`npm.cmd run dev`。它把 `/api/anae` 代理到
`http://127.0.0.1:5199`，所以后端照上面的命令启动即可；换端口用
`$env:ANAE_DEV_API_ORIGIN`，或者打开页面时加 `?api=http://127.0.0.1:<端口>/api/anae/v1`。

## 6. 必须遵守的行为规则

- **修订**：以服务端返回 `revision.graphRevision` 为准；编辑带可选 `expectedRevision`，
  409 `REVISION_CONFLICT` 时提示刷新并重新拉 graph，不自动死循环重试。
- **事件**：`GET /events?after=cursor` 返回事件和 `lastSequence`；以下一游标续读，空页保持
  原游标；切换工程/重开后游标归零。
- **试听**：只能由用户点击触发，默认音量 0.2；停止、切换工程、离开页面必须使旧 preview
  请求失效，迟到响应不得 `play()`、挂音源或改状态。
- **保存/导出**：保存回执的 revision 是实际落盘修订；导出 WAV 的 sha 应与同一修订的
  `/render/metadata`（或 SDK 渲染）一致；不要把 PCM 数组放进 JSON。
- **失败**：命令失败不改工程；按 `{code,message,path}` 显示可恢复错误。
- **不直接操作**：不改服务端文件、不绕开 API 调 Core/native、不自行生成工程回执。

## 7. Agent 预留（暂不实现）

Agent 后端正在完成中，前端现在只预留结构和接口，**不实现具体 Agent 功能**：

- 右侧/底部预留「Agent」面板容器与 feature flag，不阻塞 Studio 画布；
- 未来 Agent 会通过同一公开 API 提交命令/编辑、读取 graph 与事件、触发试听；
  前端应保持单一 project state store 和事件订阅抽象，方便以后接入 Agent 的 draft/apply/discard；
- 预留 Agent 任务状态、运行中/取消、应用/丢弃结果的状态位置，但不要现在发明 HTTP 契约；
- Agent 接口由后端完成后更新 `docs/contracts/`，前端再按契约实现。

## 8. 推荐代码结构

- `src/studio/`：App 壳、布局、菜单、全局状态；
- `src/canvas/`：画布、节点、连线、选择/框选、拖拽、缩放；
- `src/panels/`：模块目录、属性/参数、事件、工程文件、Agent 占位；
- `packages/anae-api-client`：所有 HTTP 调用的唯一入口，不要散落 `fetch`；
- 模块目录动态渲染（不要硬编码节点列表/表单）；
- 事件订阅抽象（当前轮询，未来 SSE/WebSocket 不改组件）；
- 试听/预览生命周期抽象（请求、取消、失效、资源释放）。

## 9. 提交与协作

1. fork 公共仓库，基于 `main` 建 `studio/<short-feature>`；
2. 小 PR，附截图/说明与 `npm.cmd test`、`npm.cmd run build:editor` 结果；
3. 接口/契约变更先开 issue，由后端更新契约并通过评审后再消费；
4. 不提交私有设计稿/任务卡/内部证据、私有素材、`.env`、DLL、构建产物；
5. PR 由前端 owner 自查 + 后端/架构 reviewer 通过后合并；禁止直接 push `main`。

## 10. 交接资料清单

公共仓库中应阅读：

- `README.md`、`docs/ARCHITECTURE.md`；
- `docs/contracts/README.md`、`soundgraph.md`、`core-sdk.md`、`plugin-sdk.md`；
- `docs/contracts/anae-0.2.0.schema.json`（工程/命令/事件 Schema）；
- `docs/contracts/anae-http-api.md`（HTTP 路由、错误码、修订、事件游标、WAV）；
- `packages/anae-api-client/`（前端 client）；
- `apps/anae-editor/src/migration/`（API 接入参考实现，视觉可重做）；
- `services/anae-api/README.md`（启动、健康检查）；
- 模块目录 `packages/anae-core/python/anae_sdk/module-catalog.json`（28 条定义）；
- 本文件。

## 11. 验收前自检

- `npm.cmd test`、`npm.cmd run build:editor` 通过；
- 从 `/` 完成新建、添加/连接/删除节点、参数编辑、保存、重开、试听、停止、导出；
- 节点目录包含全部 28 个定义并能添加；至少普通图与含子图/事件/嵌入采样的工程可操作；
- 冲突刷新、失败保留工程、事件游标连续；
- 试听在请求在途时停止不播放，导出 WAV 与同修订服务端渲染 sha 一致；
- 不修改后端/公共契约，不提交私有材料。

有问题在公共仓库开 issue 或联系后端/架构负责人。
