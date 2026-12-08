# Agent 后端（M4-01 起）

本目录是最小 Agent 后端：`agent-runtime/` 放 Provider 适配与任务服务，`api/` 放 HTTP 入口。

## 在本机 Studio 填写 API Key

```powershell
npm.cmd run dev:studio
```

打开终端显示的 `http://127.0.0.1:<端口>/`，在工具栏点「模型设置」。选用预填的阿里云百炼北京端点和 `qwen3.8-omni-flash`，填入北京地域的 API Key，再点「测试并保存」。确认时会向模型发送一次短文本请求。页面成功后，Agent 会使用已保存的设置。

Windows 勾选「记住密钥」后，本机后端用当前用户的 DPAPI 加密保存。关闭页面、刷新或重启后端后可继续使用。面板可更换或清除密钥。环境变量配置继续用于独立后端和部署。 任务卡

## 组成

| 路径 | 职责 |
| --- | --- |
| `agent-runtime/src/provider.ts` | OpenAI 兼容的文本 Provider。端点、模型、密钥来自环境变量；密钥只出现在请求头，不进错误与日志。提示要求只用请求里的 `graph.catalog`。 |
| `agent-runtime/src/service.ts` | 任务服务：任务 ID、事件流、超时、取消、单终态，并标注任务级来源（`real`／`scripted`／`mock`）。只回传建议，不写工程。 |
| `agent-runtime/src/scripted.ts` | 显式测试替身 Provider，只由 `mock-entry.ts` 构造。 |
| `api/src/server.ts` | `POST /agent/tasks`、`GET /agent/tasks/:id`、`GET /agent/tasks/:id/events`、`POST /agent/tasks/:id/cancel`、`GET /healthz`。没有写图路由。 |
| `api/src/index.ts` | 真实入口，缺少配置时以非零码退出并说明缺哪一项；每个任务写一行来源日志。 |
| `api/src/mock-entry.ts` | 测试入口，固定使用脚本化 Provider，`/healthz`、任务快照和日志都标为 `scripted`（`mode: mock`）。 |

## 请求与来源

- `graph` 必填：`graphId`、`revision`、`nodeCount`、`modules`（图上已用模块）、`output`。
- `graph.catalog` 可选：模型可引用的模块，每条带 `id`、`version`、`inputs`、`outputs`、`parameters`（`minimum`／`maximum`／`default`／`unit`）。编辑器用公共 SDK 查询后生成，包含 `anae.gain@0.1.0` 等待新增模块。没有 `catalog` 的旧请求仍然接受。
- `GET /healthz` 返回 `provider`、`mode`、`source`；任务快照返回同样的 `source`／`provider`／`mode`。来源按「mode 为 real → `real`；否则 Provider 为 scripted → `scripted`；其余 → `mock`」判定，失败任务也带来源。

## 配置（真实入口）

```powershell
$env:ANAE_AGENT_PROVIDER = "openai-compatible"
$env:ANAE_AGENT_BASE_URL = "https://<endpoint>/v1"
$env:ANAE_AGENT_MODEL = "<model>"
$env:ANAE_AGENT_API_KEY = "<secret>"
$env:ANAE_AGENT_TIMEOUT_MS = "8000"   # 可选
$env:ANAE_API_PORT = "8787"            # 可选
npm.cmd run dev:agent-api
```

测试入口：

```powershell
$env:ANAE_API_PORT = "8788"
$env:ANAE_SCRIPT_DELAY_MS = "2500"     # 可选：便于验证取消
npm.cmd run dev:agent-api:mock
```

## 本地检查

```powershell
node --test services/agent-runtime/test/*.test.ts services/api/test/*.test.ts
node --test tests/agent/agent-client.test.ts
$base = "http://127.0.0.1:8788"                       # 测试服务；有真实配置时改为 8787
Invoke-RestMethod "$base/healthz"                     # provider / mode / source
node work/m4-01/record-real-task.mjs                  # 有真实配置时记录一次真实任务（来源必须是 real）
```

`record-real-task.mjs` 会拒绝在 `source != real` 的服务上记录，避免把测试替身写成真实证据。记录包含任务 ID、来源、Provider、模型、耗时、事件序列和脱敏后的工具建议。

真实调用需要项目负责人授权的凭据；没有配置时入口直接失败，不会静默回退到测试替身。
