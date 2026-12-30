# M3 混合式声音设计与开放采样包

2026-12-30 · M3-05S · 基线 d89706d。产品允许纯合成、纯采样与混合设计。分类只用于浏览。现阶段先接通录音与现有 DSP，颗粒、物理建模、波表、频谱重合成及神经生成按后续能力评审。

## 工程审计与边界

- 旧草案早于 12 月 20–25 日的实现。以 [M3-05S 任务卡](tasks/m3-05s-sound-design.md)、[执行计划](tasks/plan/m3.md)、ADR 0011–0014 和现有代码为准。Studio → FastAPI → SDK/Core → native 仍以工程文档为准。模型只提听觉目标，宿主在隔离草稿中解析、比较、绑定，确认后单笔提交。不得把用户路径、PCM、清单或联网权限交给模型。
- SoundGraph 0.2.0 已有版本化节点、音频/控制/事件、包络、时间线、分层与子图。工程 v4 的 sampleBindings 和 definition.samples 关联 assets，anae_core/subgraph_document.py 收集依赖并检查缺失，native_plan.py 解析执行句柄。数字 sampleId 是局部句柄。无需新增图格式。当前只把使用的 PCM16 WAV 内嵌到工程，原文件 SHA-256 和派生 WAV 的 assetId 分开。跨机重开无需素材库。清单证据保存在库中，工程尚未保存完整衍生链。
- native-engine/src/engine.cpp 的 SampleNode 已有独立语音调度、插值采样率转换、循环和状态迁移。0.2.0 支持 start/stop。复用 Gain、Mixer、延迟、包络与触发。新 SDK 区域以原文件帧裁剪、反转、增益与淡化后生成 WAV，改采样率头联动速度与音高。运行时仍播放整个派生区域。SampleSelector 是创作期的带权可复现抽取，按内容避开连抽，只有一个正权内容时允许重复。尚无实时随机节点、独立循环点和结束端口。
- M3-10 如需运行时可变区域，先评审新节点版本及事件契约，同步注册表、Python/TS 验证、Native Plan、C++ 和 WebAudio，保留旧版本。外部依赖表待工程格式下一版本评审，使用内容摘要、包和版本，解析器返回未加载、已解析、已加载、缺失、版本错误、格式或解码错误。宿主可接库、工程、打包资源或游戏资源。禁止在音频回调执行查找、读盘、哈希、解码或分配。
- anae_agent/recordings.py 已从 v2 索引选材，sample_search.py 对重叠片段联合分配，sample_audition.py 有界比较真实混音并保护活动段。首选源损坏现在停止并提示重建。保留合法的主动换源比较。scripts/sample_intake.py 的旧 Commons 研究候选仍只用于本地实验，不自动晋升为官方包。

## 本地包 v1

独立目录 ANAE-Samples/packs/<pack>/<version>/，每版含 UTF-8 pack.json 和同级 WAV/FLAC。清单字段 schema=1、pack、version（主.次.修订）、assets 数组。文件使用 ASCII 简单文件名，不含目录。单文件 ≤144 MiB，1–2 声道、8–96 kHz、最长 360 秒。完整字段见[离线桥接测试](../../tests/sound-plan/test_sample_search.py)。

每条必填 file、name、author、source_url、source_platform、license、license_url、evidence_url、attribution、original_filename、checksum（文件 SHA-256，即库 asset_id）、imported_at（带时区）、redistribution_status、modification_history、tags 和 rights。派生素材另保留 original_checksum。可加 description、category、material、action。浏览分类可用 Impacts、Friction、Destruction、Mechanical、Nature、Foley、Creature、Electricity、Movement、Resonance、Ambience。一个内容可以有多个独立来源，resolve 在歧义时要求明确选择记录。

rights 分别记录 commercial、modify、redistribute_original、distribute_derivative、embed 和 attribution_required 布尔值。投稿逐条审核原始来源、作者授权能力、第三方权利、证据日期和改动。排除来源不明、个人/非商用、禁止修改或再分发、未授权商业库和游戏提取、权利不清的生成内容。免费下载和 Royalty-Free 不能作为再分发依据。首批官方包仅接受有证据的 [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)，包括明确作此授权的自录。公共领域示例保留原声明，CC BY 待署名导出后评审。

宿主人工审核后才把 pack.json **原始字节** SHA-256 登记到 scripts/official-samples.json 的 manifests。包自报身份无效。SDK 通过 official_digests 显式传入可信列表，默认外部包均为第三方。Agent 建库仅接收官方或宿主逐个明确核准的清单，仍要求 reviewed、五项允许且无署名义务。索引目录由宿主管理，不能指向不可信下载目录。私人文件通过 import_file / scan 显式读取，不参与自动建包、上传或发布。私人文件的使用许可由用户确认。

独立 Git 仓库适合清单、证据、投稿评审和工具。小型包可在获准后按版本发 GitHub Releases，大型音频考虑对象存储，按包下载后离线校验并切换索引。当前仅支持手动放置本地包，未实现联网安装、签名更新或自动署名。

## SDK、分析与复验

安装可选依赖 `python -m pip install "packages/anae-core/python[samples]"`。沿用研究脚本使用的 NumPy 和 [SoundFile](https://python-soundfile.readthedocs.io/en/latest/)（BSD-3-Clause，底层 libsndfile 为 LGPL，跨平台，仅离线使用）。本机验证 NumPy 2.6.0、SoundFile 0.14.0、libsndfile 1.2.2。未将库打包进 Runtime，商业捆绑前复核具体二进制、依赖、许可文本和可替换要求。其他格式保留研究脚本的 Ogg 入口。

```python
import anae
library = anae.SampleLibrary()
library.load_pack("packs/local-demo/1.0.0", version="1.0.0")
items = library.search("flow", duration_max=4, limit=8)
if items:
    preview_wav = items[0].preview(end=.4)
    with anae.Project() as project:
        region = project.add_sample(items[0], end=.4, playback_rate=.85, fade_out=.02)
        with project.edit() as graph:
            graph.output(graph.add("sample.player", sample=region))
```

Project 的 library 构造参数仍指定原生引擎。add_sample 是现有显式写工程操作，应在 edit 前调用。Agent 继续使用 recordings.commit 的原子路径。扫描和分析为同步离线操作，宿主应放到后台任务。小库内存索引按来源保留记录，索引快照变化后重新建库。解码时重验哈希。批量扫描的失败记录见 diagnostics。

search 支持关键词全部命中、精确字段、tag 及特征 _min/_max（含边界）。duration、attack、decay 以秒计，后两者用约 10 ms RMS 窗估算峰前首个 10% 与峰后首次回落到 10% 的时间。transient 为最大归一化包络正差。peak、rms 为线性幅度，zcr 为逐声道符号翻转比例。2048 点 Hann 功率谱计算 centroid、bandwidth、85% rolloff（Hz）和 low/mid/high 能量比例（250、2000 Hz 分界）。静音、未衰减或无法可靠计算的属性允许未知。loudness 和 pitch 暂留空。

[已有 CLAP 实验](../../benchmarks/clap/README.md)有固定修订和短音对照。[模型卡](https://huggingface.co/laion/clap-htsat-unfused)标注 Apache-2.0，本机未发现该实验的 .venv/clap-model。未验证本机推理、训练数据权利或商业捆绑，默认不开启。可选本地 EmbeddingProvider 按模型、版本、预处理版本和内容哈希缓存向量，结构化过滤后以余弦加词命中比例排序。文本推理不可用时回退关键词，纯相似检索明确报错。当前仅用模拟 Provider 测试。禁止将私人音频交给远程 Provider。

设置 PYTHONPATH 包含 packages/anae-core/python、services/anae-api 和 scripts，ANAE_NATIVE_LIBRARY 指向本机引擎。运行以下命令。第三方包另传经核准的 --approved-digest，勿直接信任包提供的摘要。仅在索引成功后为 Studio 设置 ANAE_SAMPLE_LIBRARY 指向输出目录。

```text
python scripts/sample_library.py --pack <folder> --out work/my-index
python examples/python-sdk/hybrid-library.py <folder> work/hybrid.anae
python -B -m unittest discover -s tests/python-sdk
python -B -m unittest discover -s tests/python-core
python -B -m unittest discover -s tests/sound-plan
```
