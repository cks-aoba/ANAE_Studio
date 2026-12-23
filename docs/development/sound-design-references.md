# ANAE 声音设计资料与实验指南

2026-12-17 · M3-05S。本文供开发与评审使用。按公开摘要、课程页、教材章节和技术规范整理，书目用于导读。下列实验是项目建议，尚未验证的机制不写入模块目录。运行时只读取仓库中六段短指导。

## 建议的阅读路径

先从 Farnell 选一种动作，画出能量随时间的变化，再用 Puckette 的教材找可实现的合成手段。用 FoleyAutomatic 区分激励和材料响应。持续声转读 McDermott 与 Simoncelli，判断短时间事件如何形成整体质感。最后把同一素材做成只改一个因素的两个版本，用盲听验证。

## 资料索引

|主题与原始资料|关注点|在 ANAE 中怎么验证|
|---|---|---|
|[Farnell · Designing Sound](https://mitpress.mit.edu/9780262288835/designing-sound/)|把日常声音拆成过程，再组合信号|隐藏对象名，只保留动作描述，检查听者能否辨认动作|
|[Puckette · The Theory and Technique of Electronic Music](https://msp.ucsd.edu/~msp/techniques/v0.10/book-html/)|振荡器、频谱包络、调制与滤波|对齐能量后比较改变基频、改变亮度、改变力度，检查是否混为一谈|
|[Stanford · Physically Based Sound](https://graphics.stanford.edu/courses/sound/)|物理运动与听觉事件同步|把动作时刻和渲染瞬态逐一对齐，检查漏响和早响|
|[van den Doel 等 · FoleyAutomatic](https://persianney.com/kvdoelcsubc/publications/foleyautomatic.pdf#page=1)|接触方式改变激励，物体振动决定响应|固定响应换激励，再固定激励换响应，分开听动作和材质|
|[Csound · mode](https://csound.com/docs/manual/mode.html)|用受迫阻尼系统理解单一模态|同一短激励扫共振和衰减，记录尾音。不要把其他库的 Q 值直接当作秒数|
|[KleinPAT](https://graphics.stanford.edu/projects/kleinpat/assets/mfpat.pdf#page=1)|模态振动向听者传递的成本与近似|记录同一激励下增加模态数的收益与耗时，先评估是否需要复杂传播模型|
|[Smith · Digital Waveguide Model](https://www.dsprelated.com/freebooks/pasp/Digital_Waveguide_Model.html)|行波、传播延时与边界反射|研究需要持续反馈的场景。普通延时节点不能直接保证闭环稳定|
|[Faust Libraries · physmodels](https://faustlibraries.grame.fr/libs/)|可复用物理模型和组合接口|参考控制维度，独立检查项目端口和单位，避免直接照搬实现|
|[van den Doel · Liquid Sounds](https://persianney.com/kvdoelcsubc/publications/prep04.pdf#page=1)|从单个事件到随机事件群的尺度变化|跨材料比较稀疏和密集两种事件群。避免把少数可分辨的纯音当作连续质感|
|[McDermott 与 Simoncelli · Sound Texture Perception](https://mcdermottlab.mit.edu/papers/McDermott_Simoncelli_2011_sound_texture_synthesis.pdf#page=1)|听觉频带内的包络统计和跨频带关系|保持平均频谱近似，改变局部起伏和同步关系。固定事件次序另行验证|
|[Csound · partikkel](https://csound.com/manual/opcodes/partikkel/)|粒子重叠、密度、时长和调度|比较相同总能量下的事件密度。单独记录同时发声数和 CPU|
|[Csound · rspline](https://csound.com/manual/opcodes/rspline/)|连续随机调制与每帧独立抽样的区别|比较缓变、周期及离散扰动，检查跳变、边界和相同种子的复现性|
|[Auditory enhancement under simultaneous masking](https://pubmed.ncbi.nlm.nih.gov/29495696/)|同时掩蔽下的可听性与听者差异|固定目标支路，逐步降低竞争声，盲听判断识别率。静音差分只证明信号贡献|
|[ITU-R BS.1770-5](https://www.itu.int/rec/R-REC-BS.1770-5-202311-I)|节目响度和真峰值|M3-06 区分 PCM 峰值、真峰值、RMS 与响度。对极短素材标明测量适用性|
|[EBU R 128](https://tech.ebu.ch/publications/r128/)|响度归一与电平管理|保留原始渲染和听评副本，广播目标不直接用于单个游戏音效|
|[ITU-R BS.1534](https://www.itu.int/rec/r-rec-bs.1534/en)|受控主观比较与参考条件|借鉴隐藏版本和对照设置。缺少参考与锚点时只称偏好测试|
|[Google · Audio Set](https://research.google/pubs/audio-set-an-ontology-and-human-labeled-dataset-for-audio-events/)|多类别音频事件的层次组织|按动作、物体、环境划分留出样本，避免只换同义词。目录不代表音频授权|
|[CLAP · Learning Audio Concepts From Natural Language Supervision](https://arxiv.org/abs/2206.04769)|音频与自然语言的联合表示|M3-07 使用近义和相反动作作对照，单独检查节奏和音质|
|[Engel 等 · DDSP](https://arxiv.org/abs/2001.04643)|把可解释的信号处理结构与学习结合|M3-08 区分结构选择和连续参数搜索，当前原生图未承诺可微|
|[Collins · Game Sound](https://mitpress.mit.edu/9780262537773/game-sound/)|声音与玩家交互的关系|M3-10 比较不同控制轨迹下的响应、过渡和连续性|

## 能力审计与优先级

现有目录支持周期源、噪声、滤波、独立模态与增益包络。先用现有能力验证三项不依赖题材的关系。

1. 时间边界。首包络点之前使用静态值。需要静音等待时从零时刻开始保持零，之后再上升。检测时分别看首段、动作间隙和最后一段，单看尾音会漏掉提前发声。
2. 声层贡献。分别渲染原混音、去除某支路的混音、该支路独听。压缩和限幅会让差分包含总线变化。听者能否指出声源要另外测试。
3. 质感与可控变化。对比稳定与变化、单次与密集、独立与关联。记录每条包络点数、操作预算和渲染成本。把稳定背景列为反例，防止系统只追求更大的动态范围。

候选能力按验证顺序排列。先验证带种子的事件调度和连续随机控制能否跨多个领域减少手写包络，再测并行模态组的表达收益。数字波导和传播建模暂缓。立项条件为现有组合在多类需求上出现相同限制，并且原型在相同响度条件下有可重复的听觉优势。所有新增能力仍需 SDK、契约与原生引擎共同评审。

## 听评记录

每个样本保留稳定编号、模型版本、任务用量、工程、原始音频和试听电平。先让听者自由描述，再揭示目标并分别记录动作、材料、背景干扰、可用性。写实与风格化分别评分。测试集和指导样例分离，调过提示的题目转入回归集。
