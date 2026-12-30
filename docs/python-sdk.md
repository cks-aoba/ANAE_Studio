# ANAE Python SDK 使用指南

M3 开发版可选安装 `samples`，使用 `anae.SampleLibrary` 扫描私人目录、加载采样包、搜索和试听，再通过 `project.add_sample(material, start=0, end=.25)` 嵌入选定区域。参见[字段、权限和单位](development/hybrid-sound-sources.md)与[混合渲染示例](../examples/python-sdk/hybrid-library.py)。

适用版本：`anae` 0.3.0（M2.5-15，2026-12-11）  
适用场景：用 Python 脚本做程序化声音设计；与 Studio 可视化工程共享同一份 SoundGraph 文档。

> 这份文档讲的是面向创作者的 **`anae` 高层脚本 SDK**。  
> 如果你在写 FastAPI/Studio 后端、需要直接处理 `Result`/HTTP 同构字段，请继续用底层的
> `anae_sdk`（`packages/anae-core/python/anae_sdk/README.md`）。

## 目录

1. [运行前准备](#1-运行前准备)
2. [五分钟上手](#2-五分钟上手)
3. [工程与修订](#3-工程与修订)
4. [编辑声音图](#4-编辑声音图)
5. [渲染、试听与导出](#5-渲染试听与导出)
6. [图层与参数包络](#6-图层与参数包络)
7. [内嵌采样](#7-内嵌采样)
8. [子图（自定义积木）](#8-子图自定义积木)
9. [Python ↔ 可视化代码视图](#9-python--可视化代码视图)
10. [事件与撤销](#10-事件与撤销)
11. [错误处理与并发](#11-错误处理与并发)
12. [模块速查表](#12-模块速查表)
13. [API 速查](#13-api-速查)
14. [边界与常见问题](#14-边界与常见问题)

---

## 1. 运行前准备

### 安装

包名是 `anae-sdk`，导入名是 `anae`；同时会安装底层 `anae_sdk`/`anae_core`。
当前版本 **0.3.0**（Python 3.10+）。**尚未上传 PyPI**，现在有四条安装路径。

直接在仓库里用源码路径（不写 site-packages，最适合边改边跑）：

```powershell
$env:PYTHONPATH = "packages/anae-core/python"
python -c "import anae; print(anae.__version__)"
```

本地构建 wheel 并安装：

```powershell
python -B scripts/build-python-sdk.py
# 产物：dist/python-sdk/anae_sdk-0.3.0-py3-none-any.whl
python -m pip install --no-deps dist/python-sdk/anae_sdk-0.3.0-py3-none-any.whl
```

装到独立目录做隔离验证，或用 `--target` 避免污染当前环境：

```powershell
python -m pip install --no-index --no-deps --target work/sdk-installed dist/python-sdk/anae_sdk-0.3.0-py3-none-any.whl
$env:PYTHONPATH = (Resolve-Path work/sdk-installed).Path
```

不打包，直接从包目录安装：

```bash
python -m pip install packages/anae-core/python
```

PyPI 发布后再使用 `pip install anae-sdk`。

### 原生引擎

wheel 里只有纯 Python 代码，不含平台相关的原生 DLL。需要渲染、导出 WAV 或分析音频时，
先构建 `anae-native.dll`：

```powershell
powershell -File packages/native-engine/build.ps1
# 产物：work/m2-5-native-engine/build/anae-native.dll
```

SDK 默认就从这个路径查找；库在别处时设置环境变量 `ANAE_NATIVE_LIBRARY`，或者给
`anae.Project(library_path=...)` 传路径：

```python
import os
os.environ["ANAE_NATIVE_LIBRARY"] = r"D:\builds\anae-native.dll"
```

建图、改参数、保存/打开工程、代码视图（`to_code`/`from_code`）和 HTTP 编辑接口都只用
Python，不需要 DLL。调用 `render()`/`export()`/`analyze()` 时 SDK 才懒加载原生库；
找不到会报错并提示构建命令与环境变量，不会静默返回静音。

Windows x64 是唯一完整验证过的平台（原生 DLL 由 Zig + miniaudio 构建，WASAPI 输出已实测）。
Linux/macOS 需要自行构建原生库，当前构建脚本只覆盖 Windows；纯 Python 的编辑、保存和
代码视图在三个平台都能用。

### 版本对照

产品、SDK、公共 Schema、生产模块、子图定义、工程格式和 HTTP API 各自独立升版，
看到 `0.2.0` 不一定代表过期：

| 对象 | 当前版本 | 说明 |
| --- | --- | --- |
| ANAE Studio 产品 | `0.3.0` | 前端、FastAPI 与 Python SDK 一起发行的产品版本 |
| ANAE Python SDK（`anae-sdk`） | `0.3.0` | `anae`/`anae_sdk`/`anae_core` 三个包，wheel 名为 `anae_sdk-0.3.0-py3-none-any.whl` |
| SoundGraph Schema | `0.2.0` | 公共执行图契约；图的形状不变就不升 |
| 生产模块目录 | 28 个定义 / 27 个模块 ID | `sample.player` 同时有 `0.1.0` 与 `0.2.0` |
| 子图定义 `schemaVersion` | `0.3.0` | 0.3.0 表示子图内部可以带采样槽；`0.2.0` 定义仍可读 |
| 工程文件格式 | `v4` | `.anae` 工程封装，旧文件保持可读 |
| HTTP API | `v1` | 路径前缀 `/api/anae/v1` |

`python -B scripts/check-version-consistency.py` 会把上表与 `VERSION`、`package.json`、
`pyproject.toml`、`anae.__version__`、`anae_sdk.__version__` 及 Schema、子图、工程格式、
API 的常量逐项比对，任何一处漂移都会让检查失败。

### 验证安装

```python
import anae
print(anae.__version__)                       # 0.3.0
print(len(anae.default_catalog().definitions)) # 28
project = anae.Project()
with project.edit() as graph:
    graph.output(graph.add("sine"))
print(project.code.splitlines()[0])
```

直接跑官方示例（源码仓库内）：

```powershell
python -B examples/python-sdk/quick-start.py
python -B examples/python-sdk/sound-design.py
python -B examples/python-sdk/code-roundtrip.py
```

---

## 2. 五分钟上手

```python
import anae

project = anae.Project()                       # 新建工程（自动加载 28 个生产模块）

with project.edit() as graph:                  # 一次编辑 = 一次原子提交
    noise = graph.add("noise.white")
    lowpass = graph.add("filter.lowpass", cutoff=1200)
    gain = graph.add("gain", value=0.5)
    lfo = graph.add("lfo", rate=0.9)

    graph.connect(noise, lowpass)              # 自动 audioOut -> audioIn
    graph.connect(lowpass, gain)
    graph.connect(lfo, gain.modulation)        # 自动 controlOut -> modulationIn
    graph.output(gain)                         # 设置工程输出

audio = project.render(duration=5, sample_rate=48000)
print(audio.frames, audio.wav_sha256)
print(audio.analyze().peak, audio.analyze().rms)

audio.save("sound.wav")
project.save("sound.anae")
project.close()
```

要点：

- `with project.edit() as graph:` 里的全部操作只提交**一次**，成功只增加一个 `graphRevision`；
  块里有异常则整块不提交。
- 节点用**短名**（`noise.white`、`filter.lowpass`、`gain`、`lfo`…），也接受规范名
  `anae.white-noise@0.1.0`。
- 参数优先用短别名（`cutoff`→`frequency`、`value`→`gain`）。
- `Audio` 是离线缓冲，**不打开音频设备、不应用播放音量**；播放交给浏览器/桌面宿主。

---

## 3. 工程与修订

### 新建 / 打开 / 保存 / 关闭

```python
project = anae.Project(graph_id="my-song", seed=42)   # 新工程
same = anae.Project(path="sound.anae")                # 打开已有工程
same = anae.open("sound.anae")                        # 等价的快捷写法

project.save()                    # 有路径时直接保存
project.save("another.anae")      # 另存
info = project.save("sound.anae")
print(info.path, info.bytes, info.sha256, info.revision)

project.close()
```

也可以写成上下文（退出时自动关闭）：

```python
with anae.Project(graph_id="demo") as project:
    with project.edit() as graph:
        graph.output(graph.add("sine"))
    audio = project.render(duration=0.5)
```

`.anae` 目前就是 v4 `anae-project` JSON 的扩展名，没有额外容器格式。

### 修订号

```python
print(project.revision)
# Revision(graph_id='demo', graph_revision=1, definition_revision=0)

print(project.graph_revision)        # 图修订
print(project.definition_revision)   # 定义/资产修订
```

- 图命令成功 +1 个 `graphRevision`。
- 子图定义、采样导入、布局元数据会推进 `definitionRevision`。
- 需要乐观并发校验时：

```python
try:
    with project.edit(expected_revision=project.graph_revision) as graph:
        graph.add("gain")
except anae.RevisionConflict:
    print("别人先改了这张图，请刷新后重试")
```

---

## 4. 编辑声音图

### 4.1 加节点

```python
with project.edit() as graph:
    # 基础参数（只写非默认值即可，未写的用模块默认值）
    sine = graph.add("sine", frequency=220)
    sine3 = graph.add("sine", id="lead", frequency=330)

    # 别名参数
    gain = graph.add("gain", value=0.3)     # value -> gain
    delay = graph.add("delay", time_ms=25)  # time_ms -> timeMs

    print(sine.id, sine.module, gain.parameters["gain"])
```

`graph.add()` 返回 `Node` 句柄；id 不写时会自动生成（`sine`、`sine-2`…）。

### 4.2 连接

```python
with project.edit() as graph:
    source = graph.add("noise.white")
    lowpass = graph.add("filter.lowpass", cutoff=800)
    gain = graph.add("gain")
    lfo = graph.add("lfo", rate=2)

    graph.connect(source, lowpass)       # audio
    graph.connect(lowpass, gain)
    graph.connect(lfo, gain.modulation)  # 控制端口
    graph.output(gain)
```

端口可以显式指定：

```python
graph.connect(a, b, source_port="audioOut", target_port="audioIn")
graph.connect(a, b, id="custom-connection-id")     # 稳定连接 id
graph.output(gain.audioOut)                         # 等价于 graph.output(gain)
```

多输入模块（如 `mixer`）要指定具体输入：

```python
with project.edit() as graph:
    mix = graph.add("mixer", inputs=3)
    a = graph.add("sine", frequency=220)
    b = graph.add("sine", frequency=330)
    c = graph.add("sine", frequency=440)
    graph.connect(a, mix, target_port="in1")
    graph.connect(b, mix, target_port="in2")
    graph.connect(c, mix, target_port="in3")
    graph.output(mix)
```

### 4.3 改参数

编辑块内用句柄改（会生成 `parameter.set`）：

```python
with project.edit() as graph:
    gain = graph.add("gain")
    gain.set_parameter("gain", 0.25)
    gain.params.gain = 0.3      # 属性写法
    gain["gain"] = 0.4          # 下标写法
    graph.set_parameter(gain, "gain", 0.5)
```

### 4.4 输出、触发、删除

```python
with project.edit() as graph:
    sine = graph.add("sine")
    gate = graph.add("gate")
    graph.connect(sine, gate)
    graph.output(gate)

    graph.trigger(gate.open, 0.10)          # 时间线事件：0.10 s 打开
    graph.trigger(gate.close, 0.60)
```

```python
with project.edit() as graph:
    node = graph.add("gain", id="remove-me")
    graph.output(node)

with project.edit() as graph:
    graph.remove("remove-me")               # 删除已有节点（按 id）
    graph.output(None)                      # 清空输出
```

### 4.5 事务语义

```python
before = project.revision
try:
    with project.edit() as graph:
        graph.add("gain")
        raise RuntimeError("用户代码出错")
except RuntimeError:
    pass
assert project.revision == before      # 没有提交，修订不变
```

- 一个 `edit()` 块不能嵌套。
- 同一个块可以连续加很多节点/连接，最终只出一个图修订。
- 提交时 Core 会做 Schema、端口、范围、锁和输出校验，失败会抛出可读的 `AneError`。

---

## 5. 渲染、试听与导出

```python
audio = project.render(
    duration=2.5,          # 秒；也接受 duration_seconds=
    sample_rate=48000,     # 8k..192k 范围内的整数
    channels=1,            # 1 或 2
    block_frames=128,      # 每块帧数
    seed=42,               # 噪声/随机源种子；不传用工程 seed
)

print(audio.frames, audio.sample_rate, audio.channels, audio.duration_seconds)
print(audio.wav_sha256)
print(audio.stats)              # 节点数/连接数/渲染块数/耗时等
print(audio.render_allocations) # 渲染期间的内存分配次数，正常应为 0
```

`audio` 是 `anae.Audio`：

| 属性 / 方法 | 说明 |
| --- | --- |
| `samples` | 交织 float32 PCM（多声道时 L/R/L/R…） |
| `sample_rate` / `channels` / `frames` / `duration_seconds` | 音频基本信息 |
| `wav_bytes` / `wav_sha256` | 16-bit PCM WAV 字节与摘要 |
| `stats` / `render_allocations` | 渲染读数 |
| `revision` / `revision_after` | 渲染所用快照修订与渲染完成时修订 |
| `to_wav()` / `save(path)` | 取 WAV/写 WAV |
| `analyze()` | 返回 `Analysis(peak, rms, frequency_estimate_hz, …)` |
| `channel(0)` | 取某一声道的 float 列表 |

试听（返回短 WAV，交给宿主在用户手势后播放）：

```python
preview = project.preview(duration=0.5)
preview.save("preview.wav")
```

导出（渲染 + 原子写 WAV）：

```python
info = project.export("out.wav", duration=2.5)
print(info.path, info.bytes, info.sha256)
```

单独分析：

```python
analysis = project.analyze(duration=1.0)          # 渲染后分析
analysis = project.analyze(audio)                  # 分析已有 Audio
print(analysis.peak, analysis.rms, analysis.frequency_estimate_hz)
```

---

## 6. 图层与参数包络

### 图层

```python
with project.edit() as graph:
    drums = graph.add_layer("Drums", id="drums")
    bass = graph.add_layer("Bass")                 # id 自动生成 "bass"

    kick = graph.add("sine", frequency=60, layer=drums)
    sub = graph.add("sine", frequency=55, layer=bass)
    mix = graph.add("mixer", inputs=2)
    graph.connect(kick, mix, target_port="in1")
    graph.connect(sub, mix, target_port="in2")
    graph.output(mix)

for layer in project.graph.layers:
    print(layer["id"], layer["name"])
```

默认图层是 `main`；不写 `layer=` 的节点都在 `main`。

### 参数包络

```python
with project.edit() as graph:
    sine = graph.add("sine")
    graph.output(sine)
    sine.envelope("frequency", [
        (0.0, 220.0),
        (0.5, 880.0),
        (1.0, 440.0),
    ])
    # 传 None 清除包络：
    # sine.envelope("frequency", None)
```

包络点是 `(timeSeconds, value)`，按时间递增；也可传 `{"timeSeconds": ..., "value": ...}` 字典。

---

## 7. 内嵌采样

```python
# 1) 先把 WAV 导入工程（PCM16 WAV）
sample = project.add_sample("tone.wav", name="tone.wav")
print(sample.asset_id, sample.sample_rate, sample.duration_seconds)

# 2) 再把它接到 sample.player 节点
with project.edit() as graph:
    player = graph.add("sample.player", id="tone", sample=sample)
    gain = graph.add("gain", value=0.4)
    graph.connect(player, gain)
    graph.output(gain)
```

- 导入会生成 `asset.put`，节点使用 `sample=` 时会自动写 `sampleBindings`。
- 保存 `.anae` 再打开，采样和绑定都会保留。
- `sample.player` 0.2.0 支持 `loop=1` 与 `start`/`stop` 事件端口：

```python
with project.edit() as graph:
    player = graph.add("sample.player", sample=sample, loop=1)
    graph.output(player)
    # 事件触发（0.1 s 开始、2 s 停止）
    graph.trigger(player.start, 0.1)
    graph.trigger(player.stop, 2.0)
```

查看已导入采样：

```python
for item in project.samples:
    print(item.name, item.asset_id, item.duration_seconds)
```

---

## 8. 子图（自定义积木）

### 定义

```python
pulse = project.subgraph(
    "energy-pulse",
    id="anae.subgraph.energy-pulse",   # 可省略，默认 "anae.subgraph.energy-pulse"
    version="0.1.0",
    description="短促的带衰减脉冲",
)

with pulse.edit() as sub:
    osc = sub.add("sine")
    amp = sub.add("gain", gain=0.8)
    sub.connect(osc, amp)
    sub.output(amp)                    # 子图输出端口 audioOut
    amp.envelope("gain", [(0.0, 0.8), (0.12, 0.0)])

    # 公共参数：外部调用时按名字传
    sub.expose(osc, "frequency", name="pitchHz",
               minimum=40, maximum=2000, default=440)
    sub.expose(amp, "gain", name="intensity",
               minimum=0, maximum=1, default=0.8)
```

`with pulse.edit()` 退出时提交一次 `definition.put`；之后工程目录里就能识别这个子图。

带输入的过滤子图：

```python
filter_sub = project.subgraph("lowpass-block")
with filter_sub.edit() as sub:
    lowpass = sub.add("filter.lowpass")
    sub.input("audioIn", kind="audio", targets=[(lowpass, "audioIn")])
    sub.output(lowpass)
```

### 调用

```python
with project.edit() as graph:
    call = graph.add(pulse, id="pulse-a", pitchHz=660, intensity=0.4)
    pan = graph.add("pan", pan=-1)
    graph.connect(call, pan)
    graph.output(pan)
```

也可以按规范名调用：

```python
graph.add("anae.subgraph.energy-pulse@0.1.0", id="pulse-b", pitchHz=330)
```

子图里可以调用另一个已定义的子图（嵌套），代码视图会按定义顺序生成。

查看定义：

```python
for definition in project.subgraph_definitions:
    print(definition["id"], definition["version"],
          [parameter["id"] for parameter in definition["parameters"]])
```

---

## 9. Python ↔ 可视化代码视图

同一份工程既能生成可读 Python，也能从 Python 重建，可视化与脚本因此可以互切。

### 工程 → Python

```python
code = project.to_code()          # 字符串
print(code)

project.save_code("graph-view.py")          # 写代码
project.save_code("graph-view.py",
                  extract_assets=True)      # 采样提取到同目录 assets/
```

生成结果大致是：

```python
"""Generated by ANAE code view; edit and run me."""

import anae

project = anae.Project(graph_id='demo', seed=42)

with project.edit() as graph:
    noise = graph.add('noise.white', id='noise')
    lowpass = graph.add('filter.lowpass', id='lowpass', frequency=1200)
    gain = graph.add('gain', id='gain', gain=0.5)
    lfo = graph.add('lfo', id='lfo', rate=0.9)
    graph.connect(noise, lowpass)
    graph.connect(lowpass, gain)
    graph.connect(lfo, gain)
    graph.output(gain)
```

子图定义、图层、包络、采样、布局/节点名字、连接 id 都会写进代码。

### Python → 工程

```python
rebuilt = anae.from_code(code)                     # 无采样时
rebuilt = anae.from_code(code, base_dir="out/")    # 采样路径相对此目录解析

print(rebuilt.revision)
print(rebuilt.render(duration=1.0).wav_sha256 ==
      project.render(duration=1.0).wav_sha256)     # True
```

### 布局与节点名字

```python
project.set_metadata(
    layout={"gain": {"x": 320, "y": 180}},
    node_names={"gain": "Master Gain"},
)
```

代码视图会把它们写成注释，并通过 `set_metadata` 往返；但代码里已有的注释不会反向存进工程。

### 受限作者子集

`from_code/validate_code` 只接受作者子集：

- 允许：`import anae`、`Project`、`edit()`、`add/connect/output/trigger/...`、`range` 循环、
  数字/字符串/元组/列表字面量、`f"..."`。
- 禁止：文件/网络/`open`/`eval`/`__import__`、函数/类/lambda/`while`/`try`、dunder 属性、
  `project.save()` 等执行类调用。

它是**作者子集校验，不是安全沙箱**。Agent 自动执行代码前必须再套隔离进程 + 资源限制 +
人工确认（M3/M4 再做）。

---

## 10. 事件与撤销

事件流与底层 SDK/HTTP 同构：`sequence / type / revision / payload`，会话内保留。

```python
for event in project.events:                 # 当前全部事件
    print(event.sequence, event.type, event.revision)

cursor = project.events.last_sequence
with project.edit() as graph:
    graph.add("gain")

for event in project.events.read(cursor):    # 续读游标之后的事件
    print(event.type)
```

跟随（阻塞到超时；`timeout=None` 表示一直等）：

```python
for event in project.events.follow(timeout=1.0):
    print(event.type)
```

撤销：

```python
revision = project.undo()
print(revision.graph_revision)     # 撤销会推进修订，不会回退编号
```

---

## 11. 错误处理与并发

底层 `Result` 在门面边界转成异常，仍保留 `code/message/path`：

```python
from anae import (
    AneError, InvalidGraph, InvalidSchema, UnknownModule, UnknownParameter,
    RevisionConflict, LockedScope, UnsupportedCapability, NativeUnavailable,
    EditContextError, AneDeveloperError,
)

try:
    with project.edit() as graph:
        graph.add("filter.lowpass", cutoff=999999)
except AneError as error:
    print(error.code, error.message, error.path)
```

常见映射：

| 异常 | 含义 |
| --- | --- |
| `UnknownModule` / `UnknownParameter` | 模块名/参数名不存在 |
| `InvalidGraph` / `InvalidSchema` | 图或参数校验失败（越界、类型错、连接类型不符等） |
| `RevisionConflict` | `expected_revision` 过期 |
| `LockedScope` | 目标被锁定 |
| `UnsupportedCapability` | 当前实现明确不支持（锁定对象、子图内部采样等） |
| `NativeUnavailable` | 原生引擎 DLL 缺失 |
| `EditContextError` / `AneDeveloperError` | 用法错误（嵌套 edit、块外改图、非法参数） |

并发要点：

- 一个 `Project` 持有一个会话；Studio/HTTP 用同一套权威会话规则。
- 多入口写同一文件时，用 `expected_revision` + `RevisionConflict` 做冲突检测。
- 渲染是只读快照；渲染期间可以继续编辑，`Audio.revision_after` 告诉你渲染完成时的修订。

---

## 12. 模块速查表

28 个生产定义（`anae.<id>@0.1.0`，`sample.player` 同时有 0.2.0）。短名可互相替换；
需要固定版本时写 `anae.<id>@<version>`。

| 短名 | 规范 id | 说明 | 参数（默认值 [范围]） | 端口（输入 → 输出） |
| --- | --- | --- | --- | --- |
| `sine` | `anae.sine` | 正弦振荡器 | `frequency=440 [20..8000]` | → `audioOut` |
| `fm` | `anae.fm` | 双算子 FM | `frequency=440 [20..8000]`, `ratio=2 [0.25..12]`, `depth=2 [0..10]` | → `audioOut` |
| `noise` / `noise.white` | `anae.white-noise` | 白噪声（种子确定） | – | → `audioOut` |
| `noise.pink` | `anae.pink-noise` | 粉噪声 | – | → `audioOut` |
| `noise.burst` | `anae.noise-burst` | 短噪声冲击 | `duration=0.018 [0.005..0.08]` | → `audioOut` |
| `lowpass` / `filter.lowpass` | `anae.lowpass` | 低通 | `frequency=1000 [20..20000]`, `resonance=0 [-40..40]` | `audioIn` → `audioOut` |
| `highpass` / `filter.highpass` | `anae.highpass` | 高通 | 同低通 | `audioIn` → `audioOut` |
| `bandpass` / `filter.bandpass` | `anae.bandpass` | 带通 | `frequency=1000 [20..20000]`, `q=1 [0.1..20]` | `audioIn` → `audioOut` |
| `notch` / `filter.notch` | `anae.notch` | 陷波 | 同带通 | `audioIn` → `audioOut` |
| `eq` / `parametric-eq` | `anae.parametric-eq` | 参数均衡 | `frequency=1000`, `q=1`, `gain=0 [-24..24]` | `audioIn` → `audioOut` |
| `distortion` / `drive.distortion` | `anae.distortion` | 硬削波 | `drive=2 [1..10]` | `audioIn` → `audioOut` |
| `saturation` / `drive.saturation` | `anae.saturation` | 软饱和 | `drive=2 [1..10]` | `audioIn` → `audioOut` |
| `delay` | `anae.delay` | 延迟 + 反馈 + 干湿 | `timeMs=200 [10..1000]`, `feedback=0.3 [0..0.9]`, `wet=0.3 [0..1]` | `audioIn` → `audioOut` |
| `reverb` | `anae.reverb` | 卷积混响 | `tailSeconds=1 [0.2..3]`, `wet=0.3 [0..1]` | `audioIn` → `audioOut` |
| `modal` / `modal-resonator` | `anae.modal-resonator` | 模态共鸣 | `frequency=440 [40..2000]`, `decay=0.6 [0.05..1.2]`, `gain=0.8 [0..1]` | `audioIn` → `audioOut` |
| `compressor` | `anae.compressor` | 压缩 | `threshold=-24 [-60..0]`, `ratio=4 [1..20]` | `audioIn` → `audioOut` |
| `limiter` | `anae.limiter` | 限制器 | `ceiling=-1 [-24..0]` | `audioIn` → `audioOut` |
| `gain` | `anae.gain` | 增益 | `gain=0.6 [0..1]` | `audioIn`/`modulationIn` → `audioOut` |
| `pan` | `anae.pan` | 等功率声像 | `pan=0 [-1..1]` | `audioIn` → `audioOut` |
| `mixer` | `anae.mixer` | 最多 8 路混音 | `inputs=2 [1..8]` | `in1..in8` → `audioOut` |
| `lfo` | `anae.lfo` | 低频控制源 | `rate=4 [0.1..20]`, `depth=0.5 [0..1]` | → `controlOut` |
| `gate` | `anae.gate` / `event.gate` | 事件门 | – | `audioIn` + `open`/`close` → `audioOut` |
| `event-source` / `event.source` | `anae.event-source` | 定时事件源 | `atSeconds=0.1 [0..30]`, `intervalSeconds=0 [0..10]`, `count=1 [1..16]` | → `eventOut` |
| `sample.player` | `anae.sample-player` | 采样播放（0.2.0 支持事件/循环） | 0.1.0：`sampleId`；0.2.0：`sampleId`, `loop=0 [0..1]` | 0.2.0：`start`/`stop` → `audioOut` |
| `triangle` | `anae.triangle` | 三角波 | `frequency=440 [20..8000]` | → `audioOut` |
| `square` | `anae.square` | 方波 | `frequency=440 [20..8000]` | → `audioOut` |
| `sawtooth` | `anae.sawtooth` | 锯齿波 | `frequency=440 [20..8000]` | → `audioOut` |

查看完整定义：

```python
catalog = anae.default_catalog()
entry = catalog.resolve("filter.lowpass")
print(entry.key, entry.definition["description"])
print([parameter["id"] for parameter in entry.definition["parameters"]])
```

---

## 13. API 速查

### `anae.Project`

| 成员 | 说明 |
| --- | --- |
| `Project(path=None, *, catalog=None, sdk=None, graph_id="project", seed=42, library_path=None)` | 新建/打开工程 |
| `anae.open(path, **options)` | 打开工程 |
| `project.edit(*, expected_revision=None, command_id=None)` | 进入原子编辑事务 |
| `project.graph` | 只读 `GraphView` 快照 |
| `project.revision` / `.graph_revision` / `.definition_revision` | 修订 |
| `project.render(...)` / `.preview(...)` / `.export(...)` / `.analyze(...)` | 渲染/试听/导出/分析 |
| `project.add_sample(source, name=None)` | 导入内嵌采样 → `Sample` |
| `project.subgraph(name, *, id=None, version="0.1.0", description=None)` | 子图定义 builder → `Subgraph` |
| `project.set_metadata(*, layout=None, node_names=None)` | 编辑布局/名称 |
| `project.to_code(...)` / `project.code` / `project.save_code(path)` | 代码视图 |
| `anae.from_code(source, *, base_dir=None)` / `anae.validate_code(source)` | 从代码重建/校验 |
| `project.events` / `.last_sequence` | 事件流 |
| `project.undo()` | 单步撤销 |
| `project.save(path=None)` / `.close()` / `.path` / `.samples` / `.subgraph_definitions` | 文件与只读信息 |

### 编辑块里的 `Graph`

| 方法 | 说明 |
| --- | --- |
| `graph.add(module, *, id=None, layer=None, sample=None, **parameters)` | 加节点，返回 `Node` |
| `graph.connect(source, target, *, source_port=None, target_port=None, id=None)` | 连接，自动推断端口 |
| `graph.output(node_or_port)` / `graph.output(None)` | 设置/清空输出 |
| `graph.set_parameter(node, parameter, value)` | 改参数 |
| `graph.trigger(node_or_port, time_seconds, *, id=None)` | 加时间线触发事件 |
| `graph.add_layer(name, *, id=None, locked=False)` | 加图层，返回 `Layer` |
| `graph.remove(node_or_connection)` | 删除 |
| `graph.nodes` / `.connections` / `.layers` / `.timeline` / `.find()` | 当前编辑视图 |

### `Node`

`id` / `module` / `module_id` / `module_version` / `layer_id` / `parameters` / `params` /
`inputs` / `outputs` / `set_parameter(name, value)` / `envelope(parameter, points)` /
`sample`；端口引用用属性：`gain.modulation`、`player.start`、`gate.open`。

### `Audio` / `Analysis` / `Sample` / `Layer` / `Subgraph` / `EventStream`

见上文章节；类型都从 `anae` 直接导出：

```python
import anae
print(anae.Audio, anae.Analysis, anae.Sample, anae.Layer, anae.Subgraph)
```

---

## 14. 边界与常见问题

**Q：为什么 `render()` 报 `NativeUnavailable`？**  
A：没找到 `anae-native.dll`。构建原生引擎或设置 `ANAE_NATIVE_LIBRARY`；只编辑/保存不需要 DLL。

**Q：一次 `edit()` 为什么产生两次修订？**  
A：如果块里用了 `sample=`，图命令提交后还会补一次 `sampleBindings` 元数据事务；图修订只加
一次，定义修订会加一次。

**Q：代码视图支持所有工程吗？**  
A：当前支持图层、包络、内嵌采样、子图定义/调用、布局/名称、时间线触发。暂不支持：锁定节点/
图层、子图内部采样槽（definition 0.3.0）、编辑已存在的子图定义、首图层不是 `main` 的打开
工程；这些会明确报 `UnsupportedCapability`。

**Q：循环写出来的图，代码视图还保留循环吗？**  
A：不保留。图里存的是展开后的节点，代码视图也是展开形式（任意 Python 无法通用反编译）。

**Q：能在 Python 里直接播放声音吗？**  
A：不能。`anae` 只做离线渲染/分析/导出；播放由浏览器 Studio 或桌面宿主在用户手势后负责。
可用 `preview()`/`to_wav()` 把 WAV 交给宿主。

**Q：能安装成 `pip install anae` 吗？**  
A：发布包名是 `anae-sdk`（`pip install anae-sdk`），导入名是 `anae`；当前版本 0.3.0。原生
引擎 DLL 按平台单独构建，通过 `ANAE_NATIVE_LIBRARY`/`library_path=` 指定。

**Q：Agent 可以自己写 Python 并执行吗？**  
A：受仓库规则限制，不能直接执行 LLM 生成的任意代码。`from_code` 只是作者子集校验；正式
Agent 管线需要隔离进程、资源限制、draft→diff→确认，在 M3/M4 实现。

**Q：支持哪些采样格式？**  
A：导入要求 PCM16 WAV（16-bit）。`sample.player` 的模块描述写了 WAV/MP3 是产品方向，
当前内嵌导入路径以 PCM16 WAV 为准。

---

## 15. 前端/代码编辑器后端（HTTP）

前端要做“直接在页面里编辑 Python”时，用 HTTP 服务暴露的编辑器后端（候选接口，
需要 `services/anae-api` 在运行）：

| 接口 | 用途 |
| --- | --- |
| `GET /api/anae/v1/projects/{sid}/code` | 拉取当前工程的 `anae-python/1` 源码 + 模块元数据 |
| `POST .../code/validate` | 语法/受限子集/模块/参数/范围诊断（带 line/column），不执行代码 |
| `POST .../code/complete` | `{source, offset}` 返回模块/参数/端口/方法/变量补全 |
| `POST .../code/preview` | 把候选代码在临时工程执行，返回 graph/definitions/samples；不改当前会话 |
| `POST .../code/apply` | 图差量 + 一次原子 `graph.apply`，支持 `expectedRevision`/`commandId` |

P0 边界：`apply` 只接受图变更；子图/采样/布局变化会返回 422
`UNSUPPORTED_CAPABILITY`。执行有行数/时间/节点数上限，但**不是安全沙箱**，Agent
自动执行仍走 M3 的隔离进程。完整字段见
[`docs/contracts/anae-http-api.md`](contracts/anae-http-api.md)。

相关文件：

- 高层门面包：`packages/anae-core/python/anae/README.md`
- 底层 SDK：`packages/anae-core/python/anae_sdk/README.md`
- 示例：`examples/python-sdk/`
- 契约：`docs/contracts/core-sdk.md`
- 交付记录：`docs/development/tasks/plan/m2-5-11-python-sdk-facade.md`、
  `m2-5-12-code-view.md`、`m2-5-13-sound-design-expressiveness.md`
