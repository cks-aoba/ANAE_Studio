# ANAE Agent SDK Specification

多模态扩展为评审草案。现有方法和轮询示例见 Agent SDK 接入。声音图、工程文件和 Core SDK 继续用既有版本。本提案的媒体和候选字段属于任务接口，待 A、B 评审后与 HTTP 类型、Schema、样例和契约测试一并实施。

M2-R 负责验证底层公共声音操作，当前文本客户端继续作为回归基线。M3 复测来源标记、重连游标、取消、部分候选、过期修订和明确终态，区分模型建议、候选渲染与正式提交。Studio 据事件显示进展，工程权威状态来自 Core 的提交与快照。新事件或客户端行为在 M3 按消费者影响评审。 整改任务 · [公共声图操作](core-sdk.md)

## 提交模型任务

保留旧的 `createTask({ instruction, summary })`。有媒体时由新客户端先上传到 ANAE 后端，取得只在授权范围内使用的引用，再提交显式版本的任务。端点和命名在公开评审时冻结。首版限本地文件上传，任务请求与事件只引用服务端分配的资源 ID。

```ts
type InputRef =
  | { id: string; kind: "image"; role: "concept" | "material" | "space"; conditionId?: string }
  | { id: string; kind: "audio"; role: "reference" }
  | { id: string; kind: "video"; role: "motion"; clip?: { startMs: number; endMs: number } };

type MultimodalTaskInput = {
  version: "multimodal-v1";
  instruction: string;
  summary: AgentGraphSummary;
  inputs: readonly InputRef[];
  conditions: readonly { id: string; label: string; inputIds: readonly string[] }[];
};
```

文本任务仍可独立启动。媒体任务提交前检查 Provider 支持的组合、预计限制和发送授权，未启用视频时显示能力缺失。候选条件须引用本任务可见媒体。服务校验文件头、实际编码、类型、尺寸或时长及请求总预算。文件只在有权限的会话中读取，过期、取消或移除后按保留规则清理。仅在用户授权的服务范围内转交所选媒体。日志、事件与设置读取接口只返回可公开的状态和标识。应用后需要保留的参考音源走工程现有素材导入及保存路径。

## 客户端能力草案

| 能力 | 约定 |
| --- | --- |
| `capabilities()` | 返回所选 Provider 和当前入口实际支持的媒体组合、格式和限额。是否支持原生工具调用按组合标记。 |
| `uploadInput(file, options)` / `removeInput(id)` | 支持上传进度、取消和移除，返回资源引用与可显示元数据。素材未获得授权前仅保留本地预览。 |
| `createTask(input)` | 文本调用保持旧签名。多模态输入通过版本化入口，任务快照记录输入角色、基线、来源和当前阶段。 |
| `snapshot` / `events(after)` / `cancel` | 复用连续游标与任务取消。旧客户端继续接收原文本事件形状。新事件仅在协商版本后投递。 |
| 候选访问 | 每个候选绑定条件 ID、基线图和修订、候选 ID、来源、试听用 WAV 引用和工程草稿引用。宿主用现有 SDK 打开、试听、调整、导出和应用。 |

## 事件与界面

扩展事件名作为草案，实际载荷与去重规则一并评审。每条事件包含既有任务 ID 与递增序号，再按需携带条件或候选 ID。分析结果关联媒体和分类依据，区分 **视觉推断、参考音频实测、本次渲染实测和设计目标**。

| 草案事件 | Studio 展示 |
| --- | --- |
| `media.validated` / `media.rejected` | 可以发送哪些参考，哪些格式或组合无法使用。 |
| `analysis.completed` | 可见物体、材质备选、空间线索、节奏指标和各自的证据来源。 |
| `candidate.progress` / `candidate.ready` / `candidate.failed` | 钢板、木板等各候选的生成、渲染、试听状态与失败原因。一个候选失败后，其他已完成候选仍可试听。 |

任务编号与候选编号都须绑定当前修订。旧任务的迟到事件不能改写新任务或当前图。重连按最后连续序号续读，缺号时缓存后续事件并补齐，无法补齐时读权威快照。建议生成、候选渲染与正式提交分别记录，沿用单一任务终态。 [公共事件规则](README.md#事件快照与恢复)
