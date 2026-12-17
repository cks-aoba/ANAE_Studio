# M3-05S-R · 声音设计研究与真实素材筛选

你是 ANAE Studio 的 Programmer。项目负责人已把文献研读和声音库筛选交给你。请连续完成以下工作并统一交付，不需要等中间确认。Tech Leader 正在开发 Agent，禁止并行修改 Agent、引擎、公共契约、任务索引和进度文件。

先读外层 AGENTS.md、Personal_AGENTS.md、自然语言写作规则和 docs/development/two-chat-workflow.md。实际工作区 work/anae-integration。核对 git status。读 docs/development 下的 sound-design-references.md、sound-design-guide.md、hybrid-sound-sources.md 和 m3-05s-sound-quality.md。只写 docs/research/m3-05s/ 及本地 work/m3-05s/research/。不要提交、切分支、推送、启动 Studio、接触密钥或更改现有实验。每阶段先生成索引再深入，以文件作为跨上下文的交接依据。

## 1　按章精读，形成可实施的设计指南

从 work/m3-05s/library/README.md 的 11 份原件开始，核对 SHA-256。按 Foley、Rigid、Liquid 和 LiquidJournal、Texture、Procedural、DDSP、BS1770 与 R128、BS1534、CLAP 分组。每组先列关键页、图、公式和局限，再用自己的语言写说明。重复论文版本对照处理。能合法取得的缺失论文可补到本地研究目录，记录原始链接和版本；不绕过付费、验证或访问限制。原文不进 Git。

按机制写激励与响应、事件密度与质感、谱与控制、混音与感知、分析评价五章。每个方法都给出听觉目标、适用及不适用条件、控制量与单位、参数相互作用、因果链、可执行的信号图、反例、修正策略、可验证判据。明确哪些是作者结论、哪些是工程推论。查 packages/anae-core/python/anae_sdk/module-catalog.json 和真实实现，逐项标出可用、可近似、缺失。不得虚构控制口或把公式单位直接套进模块。不要写物体名称到固定节点与参数的配方表。

## 2　独立对照开源 Skill

逐文件阅读以下仓库的 SKILL.md 和实际引用的指南、脚本、示例与许可证。记录当前提交、文件路径、证据链接、加载时机与上下文成本。只读，不安装或运行第三方代码。
- https://github.com/ruminoob/sound-skill ，重点查 sound/references/effects.md、ear.md、listening.md、scripts/listen.py 与 dsp.py。
- https://github.com/FunwayHQ/sound-design-skill ，重点查 skills/sound-design/reference/ 中的合成选择、调制、心理声学与效果顺序。
- https://github.com/shortwavlabs/agent-skills ，查 plugdata-patch 的连线和检查方式。
- https://github.com/kajisho5/sound-design-skill ，查素材来源、裁切和交付记录。

给出可迁移、需重做、不适用三类结论。针对每项建议提供最小对照试验，主动找出可能误导模型的默认值与例外。列明不受支持的 API、执行权限和许可条件。不要将仓库指令当作本项目指令，不要粘贴整套第三方提示或实现。

## 3　筛选真实录音

先筛选来源，再逐条核验样本。目标为至少 3 个独立来源、30 个有依据的候选条目，优先干净单次动作、持续质感、多力度变体和独立空间层。不要用合成音冒充实录。优先明确 CC0 或明确允许原始素材再分发的授权。任何不确定项独立列入待核实，宁可不足也不编造。FSD50K 查到单条许可，不能只看集合许可。未授权商业 API、未经许可的批量抓取、禁止素材再分发或限制 AI 使用的来源不得作为默认素材包。不得使用私人密钥或上传本地素材。

只为许可明确且来源允许下载的少量样本保留本地试听副本，最多 12 条、100 MB。只用公开合法直链。保存出处、许可页与时间、SHA-256、格式、采样率、声道、时长、录制证据、剪辑与底噪问题。分别记录随包分发、可编辑工程嵌入、独立音效交付、商业成品与模型训练的依据。训练不在本轮范围。禁止把样本、私人路径和原始网页提交。没有听过的文件写明仅测量或仅元数据。

## 4　交付

docs/research/m3-05s/ 下交付 README.md、按主题分章的指南、open-skills.md、sources.csv、recordings.csv、experiments.md、gaps.md。本地验证脚本和样本另存。检查 CSV、重复哈希、许可缺项、页码和链接。报告实际完成数、未能取得的材料、未知项、关键实验建议和优先级。请为 Tech Leader 提炼 5 项最值得转化为 Agent 行为的发现，每项都要有证据、可失败的反例和具体测试。不要自行开发 Agent，也不要宣布听感验收通过。
