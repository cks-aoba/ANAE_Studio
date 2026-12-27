# M3-05S 声音设计能力实验

2026-12-18 · [草稿复测](../m3-05s-acoustic-review.md) 已接入。待验证多支路修改、真实听感和跨题稳定性。

2026-12-17 · M3-05S [第三版设计指南](../sound-design-guide.md) 已接入，三题回归已渲染，双声间隔恢复，听评待做。[混合声源](../hybrid-sound-sources.md) 仍为提案。

2026-12-17，Tech Leader 直接实施。依赖 M3-05c、真实模块目录、公开 SDK 与原生渲染。范围为 services/anae-api/anae_agent 的规划提示、知识加载、tests/sound-plan、tests/real-model 和相关文档。沿用现有工程、模型与校验流程，不变更公共契约或 UI。

a 核查合成能力。b 编写按需加载的知识。c 对照机械、液体、摩擦和碰撞。d 有证据证明现有能力不足才增加 DSP。e 接入新建与编辑，保持锁定及修改范围。f 同模型对照，记录失败、音频、成本及盲听结果。测试包含无关输入、稳定背景声、缺少模块、局部修改与回退。听评前不宣称质量提升。

已接入，暂缓扩展 DSP。七次真实渲染，五次部分落实，待听评。[结果和复现](../m3-05s-sound-quality.md)

2026-12-17 追加通用性验证。整理有出处的合成与感知材料，取消按物体名选配方。预先固定纸张、远处持续环境和抽象交互声三题，在相同模型下开关指导，听评前仅报告可测结果。

通用指导已接入。[研究索引](../sound-design-references.md)。三题对照及一次诊断复跑均渲染，双提示声间隔未达标。

首轮固定编号主观听评未通过，诊断副本单独记录，见实验记录末节。

M3-05S · Qwen 多轮听音。允许修改 API、Agent Provider 和相关测试。依赖当前 SDK 复测及已配置的 Qwen。验证合成预览进入编辑规划、用户确认后再复测，禁止发送素材工程，保留文本路径和修订校验。暂缓 CLAP。

M3-05S 听音优化体验。沿用 Agent 草稿任务、预览、确认与修订。允许修改 Studio Agent 面板、API Client、Python API 和测试。验证显式启用、前后版本复听、失败保留候选与本地服务可访问性。

更新：取消独立入口，按音频输入能力自动运行反馈。明确区分支持图像和支持音频。CLAP 仅规划为非音频模型的可选后端。

M3-05S 修复 Windows 草稿前置检查。修改 sandbox.py 和隔离回归测试，验证 UTF-8 模式、本地编码输出、空输出、完整 SID 与原生执行。

M3-05S 修复计划与宿主布线冲突。范围为 Agent 计划预检、草稿生成和测试，使用两次失败计划回放验证 SDK 建图与渲染，保留修订和隔离检查。

M3-05S 分段听评。Agent、API 和测试范围内，补齐渲染分段测量、连线路径与参数限制，修复延迟激励。用两份已有合成工程回放并对比，保留原件。

## 本地录音混合实验
在 services/anae-api/anae_agent、tests/sound-plan 和 scripts 内验证按听觉特征选取本地授权片段，通过公开 SDK 分层、变速、滤波并保存重开。检查多源贡献、来源哈希、峰值和重开一致性。实验产物仅放 work，不改变云端外发策略和公共协议。

2026-12-19 · M3-05S 本地混合实验。将 services/anae-api、packages/anae-core/python 和 work/m3-05s/research/_pydeps 加到 PYTHONPATH，用 .venv/Scripts/python -B scripts/sample-mix-lab.py 复现。4 个本地 PD 候选选出水流、机械和包装纸片段。逐层静音均改变输出，峰值 0.353，SDK 重开和 Studio API 渲染一致。来源在 work/m3-05s/mix/sources.json。角色和包络由实验脚本指定，尚未接入在线规划，未做听感验收。

## 自动选材
在 scripts、anae_agent 和 tests/sound-plan 内替换候选编号白名单。按已登记许可与用途、来源、大小、摘要、解码结果及片段质量筛选，记录跳过理由。仅缓存公开来源到 work，验证重跑复用、去重、静音反例和工程重开，不上传录音。

2026-12-19 · M3-05S 自动选材离线实验已替代四条固定编号。根据本地 45 条来源记录筛出 23 份录音，20 条许可条件不匹配，两条超过 10 MiB。23 份产生 17,722 个重叠窗口。沿用上一节环境，python scripts/sample_intake.py --fetch 可选下载，scripts/sample-mix-lab.py 离线联合选材并按静音差值压低过强声层。work/m3-05s/auto-mix 下有筛选报告、来源、工程及 WAV。两次渲染、保存重开、Studio HTTP 音频相同，sound-plan 170 项通过。仍依赖本地研究表和缓存，尚未接入聊天规划或听感验收。

## Studio 采样草稿接入
范围为 services/anae-api、scripts、tests/sound-plan、契约和进度记录。离线从已审核缓存生成独立本地音库，运行时只接受宿主配置的库。模型规划阶段按节点提出听觉目标和速度，宿主校验后剥离私有字段，沿用 SoundPlan v1。隔离进程只建图，宿主复核后在临时会话绑定片段。试听与确认复用同一份冻结资产，确认时通过 SDK 单次提交。验证模拟模型、实际原生渲染、撤销重做、保存重开、过期和损坏库。保持外发限制。

### 2026-12-20 实施与验证

1. 在仓库根目录沿用自动选材实验的 PYTHONPATH，执行 .venv/Scripts/python -B -X utf8 scripts/sample_library.py。仅用本机已审核缓存，生成 work/m3-05s/studio-library/index.json 和 23 份 PCM。共 17,722 个重叠窗口。作者、许可记录、来源与摘要留在本地索引。构建依赖研究资料和 numpy、soundfile，服务只需要生成的本地音库。该库不随仓库发布。
2. 设置 ANAE_SAMPLE_LIBRARY 为上述目录绝对路径后启动 Studio。模型可补充频谱平坦度，按倍频程计算几何均值与算术均值之比并取中位数。在固定 attack=0.12、brightness=0.01、motion=0.1 的测试中，未指定时命中洗碗机，flatness=0.9 时命中雨打窗户。只验证检索差异。
3. 运行 unittest discover -s tests/sound-plan，175 项通过。设置 ANAE_TEST_LIBRARY 指向真实库后重跑 test_planning_pipeline.PlanDrivenPipelineTest.test_recording，验证隔离建图、确认前无修改、单步撤销重做、关闭重开及 WAV 一致性。另跑 programming 25 项通过，iterative-edit 109 项通过，agent-history 85 项通过、1 项跳过。
4. 本地 work/m3-05s/check_studio.py 用模拟 Provider、真实 Studio dist 和浏览器，输入需求、加载试听、点击应用、通过 API 保存。证据在 studio-library 下。1.4 秒窗口中，纯 DSP、林道脚步激励模态共振、雨声纹理分别为 -19.2、-18.5、-6.2 dBFS 峰值。未作等响主观比较。模拟计划只验证路径，不代表模型理解能力。
5. 本轮仅支持异步新建时选材。已应用的工程可独立重开。未应用的片段保留在服务进程内，单独重放草稿图操作或展示的 Python 不能恢复录音。未验证真实模型、自由题、后续换源和采样听评。保持外发拦截。

## Agent 听评与选材首批改进
依据 [能力审计](../m3-05s-agent-audit.md)。范围为 services/anae-api、Studio Agent、API Client、scripts、tests 和对应契约、进度记录。用现有 SDK 和本地库验证按计划时长试听、晚动作差异覆盖、取消与需求保留、变速后的选材复排。运行离线测试、构建及模拟模型浏览器验证。保留外发保护和确认应用。

### 2026-12-20 首批结果

- Studio 直接转交用户原文，规划另取最近对话。新建和编辑按计划试听，程序化优先 previewSeconds，缺省 3 秒，最高 60 秒。声学分析和音频外发仍限前 10 秒。模型对比以 10 ms 计算差异，在同一时间区间各截取至多 4.75 秒。分散改动无法完整覆盖、计划过长或先前显著的阶段变成数字静音时不自动替换。六秒三动作原生复现中，去掉 5.1 秒动作后 A/B 已区别于 A/A。
- 支路分析改为在临时 SDK 会话逐条移除混音器输入连接。原混合工程两路差分为 -0.5 和 -9.7 dB，合成对照为 -1.0 和 -6.9 dB。差分包含总线响应，不能直接断言掩蔽。单一声源无混音器时不报告支路差分。
- 重建 23 条录音索引，在 11 个速度点预估变速后的亮度。以 attack/brightness/motion[/flatness] 六组目标 (.8,.3,.5)、(.12,.01,.1,.9)、(.4,.1,.2)、(.7,.6,.3)、(.2,.5,.15)、(.4,.2,.7) 分别测试 .5/.7/.85/1.25/1.5 倍速。保持其他评分相同，原速选材与速度感知选材分别经过 excerpt，按输出采样率对 WAV 做 Hann 窗 FFT。2 kHz 以上能量占比平均绝对误差从 .07333 降为 .01940，22 组改善、6 组持平、2 组恶化。只测亮度，未覆盖完整混音或盲听。
- 修复取消回调引用及释放，避免声层无节点时报 KeyError。异步草稿模型尝试默认最多 6 次，独立路由不计入。用模拟服务设 ANAE_DRAFT_MODEL_CALL_LIMIT=1，规划后请求数为 1，建图调用按预算拦截。未测云端取消与计费。
- Python unittest discover 分别运行 sound-plan 183、project-history 67、iterative-edit 109、agent-provider 84、programming 25 项通过。npm run build:editor 成功。Node tests/anae-editor 下 agent、sound-plan、iterative 相关及 tests/agent 共 175 项通过。本机 check_duration.py 通过真实 Studio、模拟 Provider 验证混合 12 秒、纯采样 1.4 秒、纯 DSP 6 秒的浏览器音频时长、应用和保存。长时测试用于检查播放范围，不代表全程有声。
- 后续重点为声层级候选替换、完整混音比较、用户硬约束及未见题验证。采样云端听评仍关闭。

## 本地混音候选比较
在 services/anae-api/anae_agent、app.py、tests/sound-plan 和相关契约、进度记录内实施。复用受信索引、SDK 草稿事务与本地测量，最多比较三份混音，每份备选只替换一个采样源。验收包括选材差异、动作保护、失败与取消、完整混音复测、确认前工程不变、重开一致和 Studio 浏览器回归。禁止新增云端请求或外发录音。

### 2026-12-23 验证记录

- 同一受控图、最多三组绑定、每个备选只换一个来源。按检索距离差排序并限制在 0.04 内，优先跨层尝试。六秒后停止启动备选，已开始的测量沿用独立超时。超过 10 秒不自动换源，仅检查前 10 秒。剔除无有效输出和触及满幅的结果。保留首份有效混音的活动区间与阶段，未证明每个语义动作均可听。
- 比较代价包括有目标时的峰值误差（每 6 dB 一分）、上升时间加 5 ms 后的比值取绝对 log2、检索距离增量乘 10。改善超过 0.1 才替换。上升时间由全段峰值 10% 到 70.8% 的首次穿越估计，多动作会影响读数。仍需盲听验证。
- 运行 .venv/Scripts/python -B -X utf8 -m unittest discover -s tests/组名，sound-plan 191、iterative-edit 109、programming 25、project-history 67、agent-provider 84，合计 476 项通过。另设 ANAE_TEST_LIBRARY 为本机 studio-library，重跑采样重开和过期草稿两项通过。
- 本机 work/m3-05s/check_selection.py 用模拟模型驱动 Studio 输入、试听、应用和保存。纯合成不选材，纯采样比较三份后保留原选材。混合工程使用 tests/sound-plan/test_planning_pipeline.py 的 recording_plan 和真实库，换源后上升时间从 51.2 ms 降至 8.0 ms，接近目标 2 ms，峰值从 -14.6 变为 -17.9 dBFS，偏离目标 -6 dBFS。对照工程位于本机 wire-recovery/selection-before.soundgraph 和 selection-after.soundgraph，重开后的 HTTP 预览与对应 SDK 输出逐字节一致。未上传素材或调用付费模型。

## 换源保留活动间隔
在 sample_audition.py 与 tests/sound-plan 中复用本地测量窗口，要求原有活动段逐一匹配。验证合并、边界相接、轻微偏移和新增片段。

2026-12-24 · M3-05S。采样换源按时间顺序逐一匹配活动段，避免同一段持续声音重复匹配多个分离动作。新增回归先复现误选，修复后 unittest discover -s tests/sound-plan 共 193 项通过。仅保护测得的活动间隔，不推断语义动作。

## 合成复听保留活动间隔
范围为 API 自动修订、声学检查、选材与 tests/sound-plan。复用同一检查，验证同一阶段内合并、缺失和少量偏移。

2026-12-25 · M3-05S。纯合成自动修订在请求 A/B 复听前检查分离的活动区间，与采样换源共用判定。两段 100 ms 声音相隔 200 ms，合并或漏掉后一段会被拒绝，提前 10 ms 可通过。unittest discover -s tests/sound-plan 全部 194 项通过。未调用真实模型。

本轮目标为合成草稿自动修订补充保留初稿的具体原因，沿用现有判定和复听预算。

2026-12-27 · M3-05S。合成草稿自动修订被拦截时，听音反馈区分测量失败、静音、满幅风险和声音活动丢失。SoundPlan 本地测试 195 项通过，未调用付费模型。
