# M3-05b · 真实模型生成与错误反馈

2026-12-15 后续由 M3-05c 修复 返修。基线 9345945，沿用 feat/m3-05-iterative-editing。项目负责人已授权 Programmer 通过 Studio 当前配置使用缓存 API Key 进行本轮真实模型验证。仅限现有 Provider 和当前模型。通过现有凭据管理按需调用，禁止导出凭据、记录请求头、隐藏推理或私人历史。优先独立服务、同用户、隔离设置副本与空白工程；不得改写用户设置或占用 5199。无凭据时报告具体阻塞，不向其他服务转发。

- 从统一输入复现金属碰撞生成。沿 app.py、anae_agent/service.py、providers/openai_compatible.py、planning.py、model_params.py 定位正文为空的原因。对照实际阶段参数、结束原因、用量、响应字段类型和正文长度。先复现再单变量验证。区分截断、空响应、格式不兼容与非法计划。禁止以隐藏推理代替正文，保留校验、隔离及修复预算。
- 修复 AgentRightPanel.vue 进度文字挤压和重复报错，检查 useAgentChat.ts、draft-timeline.ts 与四语资源。阶段、耗时和统计可读，单一错误入口按原因提供操作，避免重复消费。
- 增加显式启用的缓存配置集成测试，默认不联网。真实 Studio 验证创建、计划、SDK 草稿、代码、差异、原生试听、确认应用、保存重开和一次局部修改。补非预设需求。模拟覆盖异常，不伪造真实成功。控制调用成本，按阶段记录请求次数、用量、延迟和脱敏结果。真实响应无法稳定复现时说明证据边界。
- 回归受影响 Python、Node、类型、构建和新版浏览器场景，验证窄面板及缩放。更新 issue.md、任务状态和 docs/development/m3-05b-real-model.md。独立交付，不进入 M3-06，不提交推送。

## 执行记录（Programmer，2026-12-15）

- 真实配置：`profile-c115a18fcf` / OMNI / `qwen-beijing` / `qwen3.8-omni-flash`，`options` 全空，缓存 DPAPI Key；只使用 `work/m3-05b/settings-real.json` 副本，未改原设置、未输出 Key/请求头/推理文本。
- 真实复现：默认思考开启 → 计划 194,483 ms、`finish_reason=length`、content 12,162 字符截断、reasoning 22,372 字符；修复前 Studio 计划 90,109 ms 报 `CONNECT_TIMEOUT`。详见报告 §3、§5.1。
- 修复：结构化阶段思考/JSON/超时策略；`READ_TIMEOUT`/`EMPTY_CONTENT`；计划字段表+范围摘要+工程 layer 规则；计划最多一次自动修复与 `plan.repair.*`；进度卡布局/取消一次定位/单一错误入口/四语。详见报告 §4、§6。
- 真实结果：创建任务 4 次请求（路由 1,454 ms；计划 24,140 ms 失败 → 修复 18,766 ms 通过；生成 11,125 ms 首轮通过），25,448 tokens；9 节点/11 连线；48 kHz 单声道 1.2 s，非静音、无削波、尾部衰减；试听与渲染一致；应用图/代码/音频证据 `work/m3-05b/real/20261215-105433/`。
- **Qwen 边界**：用户告知 Qwen 额度耗尽并要求停止后，未再发起 Qwen 调用；Qwen 未做最终提示词/修复后版本的完整复测（保留根因复现与修复后部分创建证据）。随后用户新增 DeepSeek profile 完成完整真实验收（见下节）。
- 回归（Qwen 阶段）：Python 13 组 1184 运行/1181 通过/3 跳过；Node 870/870；`vue-tsc`、构建、`git diff --check` 通过；浏览器 agent 26/26、agent-draft 12/12、sound-planning 13/13、iterative-editing 22/22（各 +1 环境项），0 非预期错误。
- 未提交、未推送、未切换分支、未进入 M3-06、未触碰 5199 与 `work/tl-05*`。报告：[m3-05b-real-model.md](../../m3-05b-real-model.md)。

## DeepSeek 真实验收补充（2026-12-15 16:45–17:00）

- 用户新增 Studio profile `profile-7b6e1fd7bf`（Deepseek / `preset=deepseek` / `https://api.deepseek.com/v1` / `deepseek-flash`，缓存 DPAPI Key）；仅使用副本 `work/m3-05b/settings-deepseek.json`，原设置未改。
- 微探针：234 ms、`stop`、`reasoningChars=0`、usage 44/5/49；JSON 模式 + 思考关闭被接受。
- 最终 HTTP 验收（`work/m3-05b/real/20261215-164827/`）：9 次请求 42,817 tokens；创建 6 节点/7 连线、编辑 decay 0.6→0.9 / 0.8→1.1（sharedImpact 声明，尾部 1.32→6.24）、保存重开图/计划一致、非预设 0.45 s / 520→585 Hz 上扬包络 6 节点、渲染非静音/无削波；6 次模型调用全部 `finish_reason=stop`、`reasoningChars=0`。
- 真实浏览器 `--scenario real-model`（`ANAE_BROWSER_REAL_MODEL=1`）4/4：create / edit / save-reopen / nonpreset；4 张截图，0 非预期错误；`work/m3-05b/real-browser5/`。
- 第二次连续编辑：`work/m3-05b/real/20261215-165100-edit/`：metal-high-res.gain 0.45→0.4，累计 2 条 applied。
- opt-in 真实测试 `tests/real-model/test_configured_provider.py`：1/1 通过（6 次模型调用 39,804 tokens，`real-model-test/20261215-164936/`）。
- 真实验收中修复的模型—契约缺口：计划 `assumptionsNote`/relations、编辑计划 expectedChanges/assumptions/preserve/sharedImpact、非预设复用 `sine-1`（`PLAN_NODE_ID_CONFLICT` + 生成既有节点 id 提示 + 共享影响提示 + 编辑计划一次有界修复 + 精确诊断）；详见报告 §2.2、§4、§13。
- 回归：Python 13 组 1188 运行/1185 通过/3 跳过；Node 871/871；浏览器确定性 26/26、12/12、13/13、22/22 + 真实 4/4；`vue-tsc`/构建/`git diff --check` 通过。
- Qwen 未再调用；Qwen 最终完整复测因额度耗尽未做。未提交、未推送、未切换分支、未进入 M3-06。
