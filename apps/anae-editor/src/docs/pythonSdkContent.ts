import type { CodeLanguage } from "./highlightCode.ts";
import {
  HTTP_API_VERSION,
  PRODUCTION_MODULE_COUNT,
  PROJECT_FORMAT_VERSION,
  RELEASE_VERSION,
  SDK_WHEEL_NAME,
  SOUNDGRAPH_SCHEMA_VERSION,
  SUBGRAPH_DEFINITION_VERSION,
} from "./sdkVersion.ts";

export type DocGroupId = "getting-started" | "core-workflow" | "advanced" | "reference";

export type ModuleFilterCategory = "all" | "source" | "filter" | "effect" | "dynamics" | "control";

export interface ModuleReferenceRow {
  readonly shortName: string;
  readonly canonicalId: string;
  readonly description: string;
  readonly parameters: string;
  readonly ports: string;
  readonly category: Exclude<ModuleFilterCategory, "all">;
}

export interface DocTableBlock {
  readonly kind: "table";
  readonly headers: readonly string[];
  readonly rows: readonly (readonly string[])[];
}

export interface DocCodeBlock {
  readonly kind: "code";
  readonly language: CodeLanguage;
  readonly label?: string;
  readonly code: string;
}

export interface DocCodeTabsBlock {
  readonly kind: "code-tabs";
  readonly tabs: readonly {
    readonly id: string;
    readonly label: string;
    readonly language: CodeLanguage;
    readonly code: string;
  }[];
}

export interface DocParagraphBlock {
  readonly kind: "paragraph";
  readonly text: string;
}

export interface DocHeadingBlock {
  readonly kind: "subheading";
  readonly id: string;
  readonly text: string;
}

export interface DocListBlock {
  readonly kind: "list";
  readonly items: readonly string[];
}

export interface DocCalloutBlock {
  readonly kind: "callout";
  readonly tone: "info" | "warning";
  readonly title?: string;
  readonly text: string;
}

export interface DocFaqBlock {
  readonly kind: "faq";
  readonly items: readonly {
    readonly id: string;
    readonly question: string;
    readonly answer: string;
  }[];
}

export interface DocModuleTableBlock {
  readonly kind: "module-table";
  readonly rows: readonly ModuleReferenceRow[];
}

export type DocBlock =
  | DocParagraphBlock
  | DocHeadingBlock
  | DocListBlock
  | DocCalloutBlock
  | DocCodeBlock
  | DocCodeTabsBlock
  | DocTableBlock
  | DocModuleTableBlock
  | DocFaqBlock;

export interface DocSection {
  readonly id: string;
  readonly number: string;
  readonly title: string;
  readonly group: DocGroupId;
  readonly summary: string;
  readonly blocks: readonly DocBlock[];
}

export const DOC_GROUPS: readonly { readonly id: DocGroupId; readonly label: string }[] = [
  { id: "getting-started", label: "快速入门" },
  { id: "core-workflow", label: "核心工作流" },
  { id: "advanced", label: "进阶能力" },
  { id: "reference", label: "参考与边界" },
];

export const MODULE_REFERENCE_ROWS: readonly ModuleReferenceRow[] = [
  {
    shortName: "`sine`",
    canonicalId: "`anae.sine`",
    description: "正弦振荡器",
    parameters: "`frequency=440 [20..8000]`",
    ports: "→ `audioOut`",
    category: "source",
  },
  {
    shortName: "`fm`",
    canonicalId: "`anae.fm`",
    description: "双算子 FM",
    parameters: "`frequency=440 [20..8000]`, `ratio=2 [0.25..12]`, `depth=2 [0..10]`",
    ports: "→ `audioOut`",
    category: "source",
  },
  {
    shortName: "`noise` / `noise.white`",
    canonicalId: "`anae.white-noise`",
    description: "白噪声（种子确定）",
    parameters: "–",
    ports: "→ `audioOut`",
    category: "source",
  },
  {
    shortName: "`noise.pink`",
    canonicalId: "`anae.pink-noise`",
    description: "粉噪声",
    parameters: "–",
    ports: "→ `audioOut`",
    category: "source",
  },
  {
    shortName: "`noise.burst`",
    canonicalId: "`anae.noise-burst`",
    description: "短噪声冲击",
    parameters: "`duration=0.018 [0.005..0.08]`",
    ports: "→ `audioOut`",
    category: "source",
  },
  {
    shortName: "`lowpass` / `filter.lowpass`",
    canonicalId: "`anae.lowpass`",
    description: "低通",
    parameters: "`frequency=1000 [20..20000]`, `resonance=0 [-40..40]`",
    ports: "`audioIn` → `audioOut`",
    category: "filter",
  },
  {
    shortName: "`highpass` / `filter.highpass`",
    canonicalId: "`anae.highpass`",
    description: "高通",
    parameters: "同低通",
    ports: "`audioIn` → `audioOut`",
    category: "filter",
  },
  {
    shortName: "`bandpass` / `filter.bandpass`",
    canonicalId: "`anae.bandpass`",
    description: "带通",
    parameters: "`frequency=1000 [20..20000]`, `q=1 [0.1..20]`",
    ports: "`audioIn` → `audioOut`",
    category: "filter",
  },
  {
    shortName: "`notch` / `filter.notch`",
    canonicalId: "`anae.notch`",
    description: "陷波",
    parameters: "同带通",
    ports: "`audioIn` → `audioOut`",
    category: "filter",
  },
  {
    shortName: "`eq` / `parametric-eq`",
    canonicalId: "`anae.parametric-eq`",
    description: "参数均衡",
    parameters: "`frequency=1000`, `q=1`, `gain=0 [-24..24]`",
    ports: "`audioIn` → `audioOut`",
    category: "filter",
  },
  {
    shortName: "`distortion` / `drive.distortion`",
    canonicalId: "`anae.distortion`",
    description: "硬削波",
    parameters: "`drive=2 [1..10]`",
    ports: "`audioIn` → `audioOut`",
    category: "effect",
  },
  {
    shortName: "`saturation` / `drive.saturation`",
    canonicalId: "`anae.saturation`",
    description: "软饱和",
    parameters: "`drive=2 [1..10]`",
    ports: "`audioIn` → `audioOut`",
    category: "effect",
  },
  {
    shortName: "`delay`",
    canonicalId: "`anae.delay`",
    description: "延迟 + 反馈 + 干湿",
    parameters: "`timeMs=200 [10..1000]`, `feedback=0.3 [0..0.9]`, `wet=0.3 [0..1]`",
    ports: "`audioIn` → `audioOut`",
    category: "effect",
  },
  {
    shortName: "`reverb`",
    canonicalId: "`anae.reverb`",
    description: "卷积混响",
    parameters: "`tailSeconds=1 [0.2..3]`, `wet=0.3 [0..1]`",
    ports: "`audioIn` → `audioOut`",
    category: "effect",
  },
  {
    shortName: "`modal` / `modal-resonator`",
    canonicalId: "`anae.modal-resonator`",
    description: "模态共鸣",
    parameters: "`frequency=440 [40..2000]`, `decay=0.6 [0.05..1.2]`, `gain=0.8 [0..1]`",
    ports: "`audioIn` → `audioOut`",
    category: "filter",
  },
  {
    shortName: "`compressor`",
    canonicalId: "`anae.compressor`",
    description: "压缩",
    parameters: "`threshold=-24 [-60..0]`, `ratio=4 [1..20]`",
    ports: "`audioIn` → `audioOut`",
    category: "dynamics",
  },
  {
    shortName: "`limiter`",
    canonicalId: "`anae.limiter`",
    description: "限制器",
    parameters: "`ceiling=-1 [-24..0]`",
    ports: "`audioIn` → `audioOut`",
    category: "dynamics",
  },
  {
    shortName: "`gain`",
    canonicalId: "`anae.gain`",
    description: "增益",
    parameters: "`gain=0.6 [0..1]`",
    ports: "`audioIn`/`modulationIn` → `audioOut`",
    category: "dynamics",
  },
  {
    shortName: "`pan`",
    canonicalId: "`anae.pan`",
    description: "等功率声像",
    parameters: "`pan=0 [-1..1]`",
    ports: "`audioIn` → `audioOut`",
    category: "effect",
  },
  {
    shortName: "`mixer`",
    canonicalId: "`anae.mixer`",
    description: "最多 8 路混音",
    parameters: "`inputs=2 [1..8]`",
    ports: "`in1..in8` → `audioOut`",
    category: "dynamics",
  },
  {
    shortName: "`lfo`",
    canonicalId: "`anae.lfo`",
    description: "低频控制源",
    parameters: "`rate=4 [0.1..20]`, `depth=0.5 [0..1]`",
    ports: "→ `controlOut`",
    category: "control",
  },
  {
    shortName: "`gate`",
    canonicalId: "`anae.gate` / `event.gate`",
    description: "事件门",
    parameters: "–",
    ports: "`audioIn` + `open`/`close` → `audioOut`",
    category: "control",
  },
  {
    shortName: "`event-source` / `event.source`",
    canonicalId: "`anae.event-source`",
    description: "定时事件源",
    parameters: "`atSeconds=0.1 [0..30]`, `intervalSeconds=0 [0..10]`, `count=1 [1..16]`",
    ports: "→ `eventOut`",
    category: "control",
  },
  {
    shortName: "`sample.player`",
    canonicalId: "`anae.sample-player`",
    description: "采样播放（0.2.0 支持事件/循环）",
    parameters: "0.1.0：`sampleId`；0.2.0：`sampleId`, `loop=0 [0..1]`",
    ports: "0.2.0：`start`/`stop` → `audioOut`",
    category: "source",
  },
  {
    shortName: "`triangle`",
    canonicalId: "`anae.triangle`",
    description: "三角波",
    parameters: "`frequency=440 [20..8000]`",
    ports: "→ `audioOut`",
    category: "source",
  },
  {
    shortName: "`square`",
    canonicalId: "`anae.square`",
    description: "方波",
    parameters: "`frequency=440 [20..8000]`",
    ports: "→ `audioOut`",
    category: "source",
  },
  {
    shortName: "`sawtooth`",
    canonicalId: "`anae.sawtooth`",
    description: "锯齿波",
    parameters: "`frequency=440 [20..8000]`",
    ports: "→ `audioOut`",
    category: "source",
  },
];

export const DOC_SECTIONS: readonly DocSection[] = [
  {
    id: "setup",
    number: "01",
    title: "运行前准备",
    group: "getting-started",
    summary: "安装 SDK、准备原生引擎库、运行官方示例，并区分产品、SDK、Schema 与工程格式的版本。",
    blocks: [
      {
        kind: "paragraph",
        text: `当前发行版 ${RELEASE_VERSION} 的 wheel 可以在本仓库本地构建和安装，**尚未上传 PyPI**。三条安装路径都能用：源码路径、本地构建的 wheel，以及从源码目录直接 pip 安装。`,
      },
      { kind: "subheading", id: "setup-source", text: "用源码路径运行" },
      {
        kind: "paragraph",
        text: "在仓库根目录把包目录放进 Python 路径，不写 site-packages，最适合边改边跑：",
      },
      {
        kind: "code-tabs",
        tabs: [
          {
            id: "ps",
            label: "PowerShell",
            language: "powershell",
            code: `# PowerShell（仓库根目录）
$env:PYTHONPATH = "packages/anae-core/python"
python -c "import anae; print(anae.__version__)"`,
          },
          {
            id: "bash",
            label: "bash / zsh",
            language: "bash",
            code: `# bash / zsh（仓库根目录）
export PYTHONPATH="packages/anae-core/python"
python -c "import anae; print(anae.__version__)"`,
          },
        ],
      },
      { kind: "subheading", id: "setup-wheel", text: "本地构建并安装 wheel" },
      {
        kind: "paragraph",
        text: `构建脚本把包打成 \`${SDK_WHEEL_NAME}\`，并检查生产模块目录在包里、元数据版本与 \`anae.__version__\` 一致：`,
      },
      {
        kind: "code-tabs",
        tabs: [
          {
            id: "ps",
            label: "PowerShell",
            language: "powershell",
            code: `python -B scripts/build-python-sdk.py
# 输出 dist/python-sdk/${SDK_WHEEL_NAME}

python -m pip install --no-deps "dist/python-sdk/${SDK_WHEEL_NAME}"
python -c "import anae; print(anae.__version__)"`,
          },
          {
            id: "bash",
            label: "bash / zsh",
            language: "bash",
            code: `python -B scripts/build-python-sdk.py
python -m pip install --no-deps "dist/python-sdk/${SDK_WHEEL_NAME}"
python -c "import anae; print(anae.__version__)"`,
          },
        ],
      },
      {
        kind: "paragraph",
        text: "不想装进当前环境时，用 `--target` 装到独立目录，再用 `PYTHONPATH` 指向它；隔离验证和 CI 都是这么做的：",
      },
      {
        kind: "code",
        language: "powershell",
        label: "PowerShell",
        code: `python -m pip install --no-index --no-deps --target work/sdk-installed "dist/python-sdk/${SDK_WHEEL_NAME}"
$env:PYTHONPATH = (Resolve-Path work/sdk-installed).Path
python -c "import anae, anae_sdk, anae_core; print(anae.__version__)"`,
      },
      {
        kind: "paragraph",
        text: "也可以跳过打包，直接从包目录安装：",
      },
      {
        kind: "code",
        language: "bash",
        label: "bash",
        code: `python -m pip install packages/anae-core/python`,
      },
      { kind: "subheading", id: "setup-native", text: "原生引擎库" },
      {
        kind: "paragraph",
        text: "wheel 里只有纯 Python 代码，不含平台相关的 `anae-native.dll`。需要渲染、导出 WAV 或分析音频时，先构建原生库：",
      },
      {
        kind: "code",
        language: "powershell",
        label: "PowerShell",
        code: `powershell -File packages/native-engine/build.ps1
# 产物：work/m2-5-native-engine/build/anae-native.dll`,
      },
      {
        kind: "paragraph",
        text: "SDK 默认按 `work/m2-5-native-engine/build/anae-native.dll` 查找；库在别处时设置环境变量 `ANAE_NATIVE_LIBRARY`，或在打开工程时传 `library_path=`：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `import os
os.environ["ANAE_NATIVE_LIBRARY"] = r"D:\\builds\\anae-native.dll"

import anae
project = anae.Project(library_path=r"D:\\builds\\anae-native.dll")`,
      },
      {
        kind: "callout",
        tone: "info",
        title: "哪些功能不需要 DLL",
        text: "建图、改参数、保存/打开工程、代码视图（`to_code` / `from_code`）和 HTTP 编辑接口都只用 Python。一旦调用 `render()` / `export()` / `analyze()`，SDK 才懒加载原生库；找不到时报 `Unavailable`，提示构建命令和 `ANAE_NATIVE_LIBRARY`，不会静默返回静音。",
      },
      {
        kind: "callout",
        tone: "warning",
        title: "当前平台支持",
        text: "Windows x64 是唯一完整验证过的平台（原生 DLL 由 Zig + miniaudio 构建，WASAPI 输出已验证）。Linux/macOS 需要自行构建原生库，构建脚本当前只覆盖 Windows；纯 Python 的编辑、保存和代码视图在三平台都可用。",
      },
      { kind: "subheading", id: "setup-verify", text: "验证安装" },
      {
        kind: "paragraph",
        text: "下面这段只用 Python 部分，因此没有 DLL 也能跑通；输出应当依次是版本号、模块数和一个工程对象：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `import anae

print(anae.__version__)                        # ${RELEASE_VERSION}
print(len(anae.default_catalog().definitions))  # ${PRODUCTION_MODULE_COUNT}
project = anae.Project()
with project.edit() as graph:
    graph.output(graph.add("sine"))
print(project.code.splitlines()[0])`,
      },
      {
        kind: "paragraph",
        text: "仓库内还可以直接跑官方示例：",
      },
      {
        kind: "code",
        language: "powershell",
        label: "PowerShell",
        code: `python -B examples/python-sdk/quick-start.py
python -B examples/python-sdk/sound-design.py
python -B examples/python-sdk/code-roundtrip.py`,
      },
      { kind: "subheading", id: "setup-versions", text: "版本对照" },
      {
        kind: "paragraph",
        text: "产品、SDK、公共 Schema、生产模块、子图定义、工程格式和 HTTP API 各自独立升版，看到 0.2.0 不一定代表过期：",
      },
      {
        kind: "table",
        headers: ["对象", "当前版本", "说明"],
        rows: [
          ["ANAE Studio 产品", `\`${RELEASE_VERSION}\``, "前端、FastAPI 与 Python SDK 一起发行的产品版本"],
          ["ANAE Python SDK（`anae-sdk`）", `\`${RELEASE_VERSION}\``, `\`anae\` / \`anae_sdk\` / \`anae_core\` 三个包，wheel 名为 \`${SDK_WHEEL_NAME}\``],
          ["SoundGraph Schema", `\`${SOUNDGRAPH_SCHEMA_VERSION}\``, "公共执行图契约；图的形状不变就不升"],
          ["生产模块目录", `${PRODUCTION_MODULE_COUNT} 个定义 / 27 个模块 ID`, "`sample.player` 同时有 0.1.0 与 0.2.0"],
          ["子图定义 `schemaVersion`", `\`${SUBGRAPH_DEFINITION_VERSION}\``, "0.3.0 表示子图内部可以带采样槽；0.2.0 定义仍可读"],
          ["工程文件格式", `\`${PROJECT_FORMAT_VERSION}\``, "`.anae` 工程封装，旧文件保持可读"],
          ["HTTP API", `\`${HTTP_API_VERSION}\``, "路径前缀 `/api/anae/v1`"],
        ],
      },
      {
        kind: "paragraph",
        text: "`scripts/check-version-consistency.py` 会把上表与 `VERSION`、`package.json`、`pyproject.toml`、`anae.__version__` 和各契约常量逐项比对，版本漂移会让检查失败。",
      },
    ],
  },
  {
    id: "quick-start",
    number: "02",
    title: "五分钟上手",
    group: "getting-started",
    summary: "用 20 行 Python 完成节点建图、控制调制、离线渲染与工程保存。",
    blocks: [
      {
        kind: "code",
        language: "python",
        label: "quick_start.py",
        code: `import anae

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
project.close()`,
      },
      {
        kind: "paragraph",
        text: "核心要点：",
      },
      {
        kind: "list",
        items: [
          "`with project.edit() as graph:` 里的全部操作只提交**一次**，成功只增加一个 `graphRevision`；块里有异常则整块不提交。",
          "节点用**短名**（`noise.white`、`filter.lowpass`、`gain`、`lfo`…），也接受规范名 `anae.white-noise@0.1.0`。",
          "参数优先用短别名（`cutoff` → `frequency`、`value` → `gain`）。",
          "`Audio` 是离线缓冲，**不打开音频设备、不应用播放音量**；播放交给浏览器/桌面宿主。",
        ],
      },
    ],
  },
  {
    id: "project-revisions",
    number: "03",
    title: "工程与修订",
    group: "core-workflow",
    summary: "工程生命周期（新建、打开、保存、上下文关闭）与双修订号乐观并发控制。",
    blocks: [
      { kind: "subheading", id: "project-lifecycle", text: "新建 / 打开 / 保存 / 关闭" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `project = anae.Project(graph_id="my-song", seed=42)   # 新工程
same = anae.Project(path="sound.anae")                # 打开已有工程
same = anae.open("sound.anae")                        # 等价的快捷写法

project.save()                    # 有路径时直接保存
project.save("another.anae")      # 另存
info = project.save("sound.anae")
print(info.path, info.bytes, info.sha256, info.revision)

project.close()`,
      },
      {
        kind: "paragraph",
        text: "也可以写成上下文（退出时自动关闭）：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with anae.Project(graph_id="demo") as project:
    with project.edit() as graph:
        graph.output(graph.add("sine"))
    audio = project.render(duration=0.5)`,
      },
      {
        kind: "callout",
        tone: "info",
        text: "`.anae` 目前就是 v4 `anae-project` JSON 的扩展名，没有额外容器格式。",
      },
      { kind: "subheading", id: "revisions", text: "修订号" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `print(project.revision)
# Revision(graph_id='demo', graph_revision=1, definition_revision=0)

print(project.graph_revision)        # 图修订
print(project.definition_revision)   # 定义/资产修订`,
      },
      {
        kind: "list",
        items: [
          "图命令成功 `+1` 个 `graphRevision`。",
          "子图定义、采样导入、布局元数据会推进 `definitionRevision`。",
          "需要乐观并发校验时，向 `project.edit(expected_revision=...)` 传入当前修订号：",
        ],
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `try:
    with project.edit(expected_revision=project.graph_revision) as graph:
        graph.add("gain")
except anae.RevisionConflict:
    print("别人先改了这张图，请刷新后重试")`,
      },
    ],
  },
  {
    id: "graph-editing",
    number: "04",
    title: "编辑声音图",
    group: "core-workflow",
    summary: "添加节点、端口推断与显式连线、参数更新、时间线触发、删除与事务回滚。",
    blocks: [
      { kind: "subheading", id: "add-nodes", text: "4.1 加节点" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    # 基础参数（只写非默认值即可，未写的用模块默认值）
    sine = graph.add("sine", frequency=220)
    sine3 = graph.add("sine", id="lead", frequency=330)

    # 别名参数
    gain = graph.add("gain", value=0.3)     # value -> gain
    delay = graph.add("delay", time_ms=25)  # time_ms -> timeMs

    print(sine.id, sine.module, gain.parameters["gain"])`,
      },
      {
        kind: "paragraph",
        text: "`graph.add()` 返回 `Node` 句柄；`id` 不写时会自动生成（`sine`、`sine-2`…）。",
      },
      { kind: "subheading", id: "connect-ports", text: "4.2 连接" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    source = graph.add("noise.white")
    lowpass = graph.add("filter.lowpass", cutoff=800)
    gain = graph.add("gain")
    lfo = graph.add("lfo", rate=2)

    graph.connect(source, lowpass)       # audio
    graph.connect(lowpass, gain)
    graph.connect(lfo, gain.modulation)  # 控制端口
    graph.output(gain)`,
      },
      {
        kind: "paragraph",
        text: "端口可以显式指定：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `graph.connect(a, b, source_port="audioOut", target_port="audioIn")
graph.connect(a, b, id="custom-connection-id")     # 稳定连接 id
graph.output(gain.audioOut)                         # 等价于 graph.output(gain)`,
      },
      {
        kind: "paragraph",
        text: "多输入模块（如 `mixer`）要指定具体输入：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    mix = graph.add("mixer", inputs=3)
    a = graph.add("sine", frequency=220)
    b = graph.add("sine", frequency=330)
    c = graph.add("sine", frequency=440)
    graph.connect(a, mix, target_port="in1")
    graph.connect(b, mix, target_port="in2")
    graph.connect(c, mix, target_port="in3")
    graph.output(mix)`,
      },
      { kind: "subheading", id: "edit-params", text: "4.3 改参数" },
      {
        kind: "paragraph",
        text: "编辑块内用句柄改（会生成 `parameter.set`）：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    gain = graph.add("gain")
    gain.set_parameter("gain", 0.25)
    gain.params.gain = 0.3      # 属性写法
    gain["gain"] = 0.4          # 下标写法
    graph.set_parameter(gain, "gain", 0.5)`,
      },
      { kind: "subheading", id: "output-trigger-remove", text: "4.4 输出、触发、删除" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    sine = graph.add("sine")
    gate = graph.add("gate")
    graph.connect(sine, gate)
    graph.output(gate)

    graph.trigger(gate.open, 0.10)          # 时间线事件：0.10 s 打开
    graph.trigger(gate.close, 0.60)`,
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    node = graph.add("gain", id="remove-me")
    graph.output(node)

with project.edit() as graph:
    graph.remove("remove-me")               # 删除已有节点（按 id）
    graph.output(None)                      # 清空输出`,
      },
      { kind: "subheading", id: "transactions", text: "4.5 事务语义" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `before = project.revision
try:
    with project.edit() as graph:
        graph.add("gain")
        raise RuntimeError("用户代码出错")
except RuntimeError:
    pass
assert project.revision == before      # 没有提交，修订不变`,
      },
      {
        kind: "list",
        items: [
          "一个 `edit()` 块不能嵌套。",
          "同一个块可以连续加很多节点/连接，最终只出一个图修订。",
          "提交时 Core 会做 Schema、端口、范围、锁和输出校验，失败会抛出可读的 `AneError`。",
        ],
      },
    ],
  },
  {
    id: "render-preview-export",
    number: "05",
    title: "渲染、试听与导出",
    group: "core-workflow",
    summary: "离线渲染 `Audio` 缓冲、零分配统计、声学特征分析、试听与原子导出 WAV。",
    blocks: [
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `audio = project.render(
    duration=2.5,          # 秒；也接受 duration_seconds=
    sample_rate=48000,     # 8k..192k 范围内的整数
    channels=1,            # 1 或 2
    block_frames=128,      # 每块帧数
    seed=42,               # 噪声/随机源种子；不传用工程 seed
)

print(audio.frames, audio.sample_rate, audio.channels, audio.duration_seconds)
print(audio.wav_sha256)
print(audio.stats)              # 节点数/连接数/渲染块数/耗时等
print(audio.render_allocations) # 渲染期间的内存分配次数，正常应为 0`,
      },
      {
        kind: "paragraph",
        text: "`audio` 是 `anae.Audio`：",
      },
      {
        kind: "table",
        headers: ["属性 / 方法", "说明"],
        rows: [
          ["`samples`", "交织 float32 PCM（多声道时 L/R/L/R…）"],
          ["`sample_rate` / `channels` / `frames` / `duration_seconds`", "音频基本信息"],
          ["`wav_bytes` / `wav_sha256`", "16-bit PCM WAV 字节与摘要"],
          ["`stats` / `render_allocations`", "渲染读数"],
          ["`revision` / `revision_after`", "渲染所用快照修订与渲染完成时修订"],
          ["`to_wav()` / `save(path)`", "取 WAV / 写 WAV"],
          ["`analyze()`", "返回 `Analysis(peak, rms, frequency_estimate_hz, …)`"],
          ["`channel(0)`", "取某一声道的 float 列表"],
        ],
      },
      {
        kind: "paragraph",
        text: "试听（返回短 WAV，交给宿主在用户手势后播放）：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `preview = project.preview(duration=0.5)
preview.save("preview.wav")`,
      },
      {
        kind: "paragraph",
        text: "导出（渲染 + 原子写 WAV）：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `info = project.export("out.wav", duration=2.5)
print(info.path, info.bytes, info.sha256)`,
      },
      {
        kind: "paragraph",
        text: "单独分析：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `analysis = project.analyze(duration=1.0)          # 渲染后分析
analysis = project.analyze(audio)                  # 分析已有 Audio
print(analysis.peak, analysis.rms, analysis.frequency_estimate_hz)`,
      },
    ],
  },
  {
    id: "layers-envelopes",
    number: "06",
    title: "图层与参数包络",
    group: "core-workflow",
    summary: "组织多声层结构，以及为任意参数编写随时间变化的自动化包络曲线。",
    blocks: [
      { kind: "subheading", id: "layers", text: "图层" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    drums = graph.add_layer("Drums", id="drums")
    bass = graph.add_layer("Bass")                 # id 自动生成 "bass"

    kick = graph.add("sine", frequency=60, layer=drums)
    sub = graph.add("sine", frequency=55, layer=bass)
    mix = graph.add("mixer", inputs=2)
    graph.connect(kick, mix, target_port="in1")
    graph.connect(sub, mix, target_port="in2")
    graph.output(mix)

for layer in project.graph.layers:
    print(layer["id"], layer["name"])`,
      },
      {
        kind: "paragraph",
        text: "默认图层是 `main`；不写 `layer=` 的节点都在 `main`。",
      },
      { kind: "subheading", id: "envelopes", text: "参数包络" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    sine = graph.add("sine")
    graph.output(sine)
    sine.envelope("frequency", [
        (0.0, 220.0),
        (0.5, 880.0),
        (1.0, 440.0),
    ])
    # 传 None 清除包络：
    # sine.envelope("frequency", None)`,
      },
      {
        kind: "paragraph",
        text: "包络点是 `(timeSeconds, value)`，按时间递增；也可传 `{\"timeSeconds\": ..., \"value\": ...}` 字典。",
      },
    ],
  },
  {
    id: "embedded-samples",
    number: "07",
    title: "内嵌采样",
    group: "advanced",
    summary: "导入 PCM16 WAV 内嵌资产，绑定到 `sample.player` 并控制循环与事件触发。",
    blocks: [
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `# 1) 先把 WAV 导入工程（PCM16 WAV）
sample = project.add_sample("tone.wav", name="tone.wav")
print(sample.asset_id, sample.sample_rate, sample.duration_seconds)

# 2) 再把它接到 sample.player 节点
with project.edit() as graph:
    player = graph.add("sample.player", id="tone", sample=sample)
    gain = graph.add("gain", value=0.4)
    graph.connect(player, gain)
    graph.output(gain)`,
      },
      {
        kind: "list",
        items: [
          "导入会生成 `asset.put`，节点使用 `sample=` 时会自动写 `sampleBindings`。",
          "保存 `.anae` 再打开，采样和绑定都会保留。",
          "`sample.player` 0.2.0 支持 `loop=1` 与 `start` / `stop` 事件端口：",
        ],
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    player = graph.add("sample.player", sample=sample, loop=1)
    graph.output(player)
    # 事件触发（0.1 s 开始、2 s 停止）
    graph.trigger(player.start, 0.1)
    graph.trigger(player.stop, 2.0)`,
      },
      {
        kind: "paragraph",
        text: "查看已导入采样：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `for item in project.samples:
    print(item.name, item.asset_id, item.duration_seconds)`,
      },
    ],
  },
  {
    id: "subgraphs",
    number: "08",
    title: "子图（自定义积木）",
    group: "advanced",
    summary: "封装可复用子图模块、公开参数映射、带输入过滤子图与嵌套调用。",
    blocks: [
      { kind: "subheading", id: "subgraph-define", text: "定义" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `pulse = project.subgraph(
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
               minimum=0, maximum=1, default=0.8)`,
      },
      {
        kind: "paragraph",
        text: "`with pulse.edit()` 退出时提交一次 `definition.put`；之后工程目录里就能识别这个子图。",
      },
      {
        kind: "paragraph",
        text: "带输入的过滤子图：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `filter_sub = project.subgraph("lowpass-block")
with filter_sub.edit() as sub:
    lowpass = sub.add("filter.lowpass")
    sub.input("audioIn", kind="audio", targets=[(lowpass, "audioIn")])
    sub.output(lowpass)`,
      },
      { kind: "subheading", id: "subgraph-call", text: "调用" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `with project.edit() as graph:
    call = graph.add(pulse, id="pulse-a", pitchHz=660, intensity=0.4)
    pan = graph.add("pan", pan=-1)
    graph.connect(call, pan)
    graph.output(pan)`,
      },
      {
        kind: "paragraph",
        text: "也可以按规范名调用：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `graph.add("anae.subgraph.energy-pulse@0.1.0", id="pulse-b", pitchHz=330)`,
      },
      {
        kind: "paragraph",
        text: "子图里可以调用另一个已定义的子图（嵌套），代码视图会按定义顺序生成。查看定义：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `for definition in project.subgraph_definitions:
    print(definition["id"], definition["version"],
          [parameter["id"] for parameter in definition["parameters"]])`,
      },
    ],
  },
  {
    id: "code-view",
    number: "09",
    title: "Python ↔ 可视化代码视图",
    group: "advanced",
    summary: "SoundGraph 与可读 Python 双向转换、元数据往返以及受限作者子集校验。",
    blocks: [
      {
        kind: "paragraph",
        text: "同一份工程既能生成可读 Python，也能从 Python 重建，可视化与脚本因此可以互切。",
      },
      { kind: "subheading", id: "project-to-code", text: "工程 → Python" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `code = project.to_code()          # 字符串
print(code)

project.save_code("graph-view.py")          # 写代码
project.save_code("graph-view.py",
                  extract_assets=True)      # 采样提取到同目录 assets/`,
      },
      {
        kind: "paragraph",
        text: "生成结果大致是：",
      },
      {
        kind: "code",
        language: "python",
        label: "graph-view.py",
        code: `"""Generated by ANAE code view; edit and run me."""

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
    graph.output(gain)`,
      },
      {
        kind: "paragraph",
        text: "子图定义、图层、包络、采样、布局/节点名字、连接 id 都会写进代码。",
      },
      { kind: "subheading", id: "code-to-project", text: "Python → 工程" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `rebuilt = anae.from_code(code)                     # 无采样时
rebuilt = anae.from_code(code, base_dir="out/")    # 采样路径相对此目录解析

print(rebuilt.revision)
print(rebuilt.render(duration=1.0).wav_sha256 ==
      project.render(duration=1.0).wav_sha256)     # True`,
      },
      { kind: "subheading", id: "metadata-layout", text: "布局与节点名字" },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `project.set_metadata(
    layout={"gain": {"x": 320, "y": 180}},
    node_names={"gain": "Master Gain"},
)`,
      },
      {
        kind: "paragraph",
        text: "代码视图会把它们写成注释，并通过 `set_metadata` 往返；但代码里已有的注释不会反向存进工程。",
      },
      { kind: "subheading", id: "restricted-subset", text: "受限作者子集" },
      {
        kind: "list",
        items: [
          "**允许**：`import anae`、`Project`、`edit()`、`add/connect/output/trigger/...`、`range` 循环、数字/字符串/元组/列表字面量、`f\"...\"`。",
          "**禁止**：文件/网络/`open`/`eval`/`__import__`、函数/类/lambda/`while`/`try`、dunder 属性、`project.save()` 等执行类调用。",
        ],
      },
      {
        kind: "callout",
        tone: "warning",
        title: "安全边界说明",
        text: "`from_code` / `validate_code` 是**作者子集校验，不是安全沙箱**。Agent 自动执行代码前必须再套隔离进程 + 资源限制 + 人工确认（M3 / M4 再做）。",
      },
    ],
  },
  {
    id: "events-undo",
    number: "10",
    title: "事件与撤销",
    group: "advanced",
    summary: "基于游标的会话事件续读、阻塞跟随以及递增修订号的单步撤销。",
    blocks: [
      {
        kind: "paragraph",
        text: "事件流与底层 SDK/HTTP 同构：`sequence / type / revision / payload`，会话内保留。",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `for event in project.events:                 # 当前全部事件
    print(event.sequence, event.type, event.revision)

cursor = project.events.last_sequence
with project.edit() as graph:
    graph.add("gain")

for event in project.events.read(cursor):    # 续读游标之后的事件
    print(event.type)`,
      },
      {
        kind: "paragraph",
        text: "跟随（阻塞到超时；`timeout=None` 表示一直等）：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `for event in project.events.follow(timeout=1.0):
    print(event.type)`,
      },
      {
        kind: "paragraph",
        text: "撤销：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `revision = project.undo()
print(revision.graph_revision)     # 撤销会推进修订，不会回退编号`,
      },
    ],
  },
  {
    id: "errors-concurrency",
    number: "11",
    title: "错误处理与并发",
    group: "reference",
    summary: "门面边界异常体系、错误码对照表及多入口并发读写规则。",
    blocks: [
      {
        kind: "paragraph",
        text: "底层 `Result` 在门面边界转成异常，仍保留 `code / message / path`：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `from anae import (
    AneError, InvalidGraph, InvalidSchema, UnknownModule, UnknownParameter,
    RevisionConflict, LockedScope, UnsupportedCapability, NativeUnavailable,
    EditContextError, AneDeveloperError,
)

try:
    with project.edit() as graph:
        graph.add("filter.lowpass", cutoff=999999)
except AneError as error:
    print(error.code, error.message, error.path)`,
      },
      {
        kind: "table",
        headers: ["异常", "含义"],
        rows: [
          ["`UnknownModule` / `UnknownParameter`", "模块名/参数名不存在"],
          ["`InvalidGraph` / `InvalidSchema`", "图或参数校验失败（越界、类型错、连接类型不符等）"],
          ["`RevisionConflict`", "`expected_revision` 过期"],
          ["`LockedScope`", "目标被锁定"],
          ["`UnsupportedCapability`", "当前实现明确不支持（锁定对象、子图内部采样等）"],
          ["`NativeUnavailable`", "原生引擎 DLL 缺失"],
          ["`EditContextError` / `AneDeveloperError`", "用法错误（嵌套 edit、块外改图、非法参数）"],
        ],
      },
      { kind: "subheading", id: "concurrency-rules", text: "并发要点" },
      {
        kind: "list",
        items: [
          "一个 `Project` 持有一个会话；Studio / HTTP 用同一套权威会话规则。",
          "多入口写同一文件时，用 `expected_revision` + `RevisionConflict` 做冲突检测。",
          "渲染是只读快照；渲染期间可以继续编辑，`Audio.revision_after` 告诉你渲染完成时的修订。",
        ],
      },
    ],
  },
  {
    id: "module-reference",
    number: "12",
    title: "模块速查表",
    group: "reference",
    summary: "全部 28 个生产定义（含短名、规范 ID、默认参数范围与端口），支持即时筛选。",
    blocks: [
      {
        kind: "paragraph",
        text: "28 个生产定义（`anae.<id>@0.1.0`，`sample.player` 同时有 `0.2.0`）。短名可互相替换；需要固定版本时写 `anae.<id>@<version>`。",
      },
      {
        kind: "module-table",
        rows: MODULE_REFERENCE_ROWS,
      },
      {
        kind: "paragraph",
        text: "通过代码动态查看完整模块定义：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `catalog = anae.default_catalog()
entry = catalog.resolve("filter.lowpass")
print(entry.key, entry.definition["description"])
print([parameter["id"] for parameter in entry.definition["parameters"]])`,
      },
    ],
  },
  {
    id: "api-reference",
    number: "13",
    title: "API 速查",
    group: "reference",
    summary: "`anae.Project`、编辑块 `Graph`、`Node` 及核心导出类型速查。",
    blocks: [
      { kind: "subheading", id: "api-project", text: "anae.Project" },
      {
        kind: "table",
        headers: ["成员", "说明"],
        rows: [
          ["`Project(path=None, *, catalog=None, sdk=None, graph_id=\"project\", seed=42, library_path=None)`", "新建/打开工程"],
          ["`anae.open(path, **options)`", "打开工程"],
          ["`project.edit(*, expected_revision=None, command_id=None)`", "进入原子编辑事务"],
          ["`project.graph`", "只读 `GraphView` 快照"],
          ["`project.revision` / `.graph_revision` / `.definition_revision`", "修订"],
          ["`project.render(...)` / `.preview(...)` / `.export(...)` / `.analyze(...)`", "渲染/试听/导出/分析"],
          ["`project.add_sample(source, name=None)`", "导入内嵌采样 → `Sample`"],
          ["`project.subgraph(name, *, id=None, version=\"0.1.0\", description=None)`", "子图定义 builder → `Subgraph`"],
          ["`project.set_metadata(*, layout=None, node_names=None)`", "编辑布局/名称"],
          ["`project.to_code(...)` / `project.code` / `project.save_code(path)`", "代码视图"],
          ["`anae.from_code(source, *, base_dir=None)` / `anae.validate_code(source)`", "从代码重建/校验"],
          ["`project.events` / `.last_sequence`", "事件流"],
          ["`project.undo()`", "单步撤销"],
          ["`project.save(path=None)` / `.close()` / `.path` / `.samples` / `.subgraph_definitions`", "文件与只读信息"],
        ],
      },
      { kind: "subheading", id: "api-graph", text: "编辑块里的 Graph" },
      {
        kind: "table",
        headers: ["方法", "说明"],
        rows: [
          ["`graph.add(module, *, id=None, layer=None, sample=None, **parameters)`", "加节点，返回 `Node`"],
          ["`graph.connect(source, target, *, source_port=None, target_port=None, id=None)`", "连接，自动推断端口"],
          ["`graph.output(node_or_port)` / `graph.output(None)`", "设置/清空输出"],
          ["`graph.set_parameter(node, parameter, value)`", "改参数"],
          ["`graph.trigger(node_or_port, time_seconds, *, id=None)`", "加时间线触发事件"],
          ["`graph.add_layer(name, *, id=None, locked=False)`", "加图层，返回 `Layer`"],
          ["`graph.remove(node_or_connection)`", "删除"],
          ["`graph.nodes` / `.connections` / `.layers` / `.timeline` / `.find()`", "当前编辑视图"],
        ],
      },
      { kind: "subheading", id: "api-node", text: "Node 与核心类型" },
      {
        kind: "paragraph",
        text: "`Node` 提供 `id` / `module` / `module_id` / `module_version` / `layer_id` / `parameters` / `params` / `inputs` / `outputs` / `set_parameter(name, value)` / `envelope(parameter, points)` / `sample`；端口引用用属性：`gain.modulation`、`player.start`、`gate.open`。",
      },
      {
        kind: "paragraph",
        text: "`Audio` / `Analysis` / `Sample` / `Layer` / `Subgraph` / `EventStream` 类型都从 `anae` 直接导出：",
      },
      {
        kind: "code",
        language: "python",
        label: "Python",
        code: `import anae
print(anae.Audio, anae.Analysis, anae.Sample, anae.Layer, anae.Subgraph)`,
      },
    ],
  },
  {
    id: "faq",
    number: "14",
    title: "边界与常见问题",
    group: "reference",
    summary: "原生引擎加载、修订号规则、代码视图边界、wheel 安装与 Agent 安全隔离。",
    blocks: [
      {
        kind: "faq",
        items: [
          {
            id: "faq-native",
            question: "为什么 render() 报 NativeUnavailable？",
            answer: "没找到 `anae-native.dll`。构建原生引擎或设置 `ANAE_NATIVE_LIBRARY`；只编辑/保存不需要 DLL。",
          },
          {
            id: "faq-two-revisions",
            question: "一次 edit() 为什么产生两次修订？",
            answer: "如果块里用了 `sample=`，图命令提交后还会补一次 `sampleBindings` 元数据事务；图修订只加一次，定义修订会加一次。",
          },
          {
            id: "faq-code-view",
            question: "代码视图支持所有工程吗？",
            answer: "当前支持图层、包络、内嵌采样、子图定义/调用、布局/名称、时间线触发。暂不支持：锁定节点/图层、子图内部采样槽（definition 0.3.0）、编辑已存在的子图定义、首图层不是 `main` 的打开工程；这些会明确报 `UnsupportedCapability`。",
          },
          {
            id: "faq-loops",
            question: "循环写出来的图，代码视图还保留循环吗？",
            answer: "不保留。图里存的是展开后的节点，代码视图也是展开形式（任意 Python 无法通用反编译）。",
          },
          {
            id: "faq-playback",
            question: "能在 Python 里直接播放声音吗？",
            answer: "不能。`anae` 只做离线渲染/分析/导出；播放由浏览器 Studio 或桌面宿主在用户手势后负责。可用 `preview()` / `to_wav()` 把 WAV 交给宿主。",
          },
          {
            id: "faq-pip",
            question: "能安装成 pip install anae-sdk 吗？",
            answer: `PyPI 上还没有这个包。现在用本地 wheel 安装：\`python -B scripts/build-python-sdk.py\` 生成 \`dist/python-sdk/${SDK_WHEEL_NAME}\`，再 \`python -m pip install --no-deps\` 安装它；也可以 \`python -m pip install packages/anae-core/python\` 直接从源码目录装，或用 \`PYTHONPATH=packages/anae-core/python\` 不安装直接跑。`,
          },
          {
            id: "faq-agent",
            question: "Agent 可以自己写 Python 并执行吗？",
            answer: "受仓库规则限制，不能直接执行 LLM 生成的任意代码。`from_code` 只是作者子集校验；正式 Agent 管线需要隔离进程、资源限制、draft → diff → 确认，在 M3 / M4 实现。",
          },
          {
            id: "faq-sample-format",
            question: "支持哪些采样格式？",
            answer: "导入要求 PCM16 WAV（16-bit）。`sample.player` 的模块描述写了 WAV/MP3 是产品方向，当前内嵌导入路径以 PCM16 WAV 为准。",
          },
        ],
      },
      { kind: "subheading", id: "related-files", text: "相关文件" },
      {
        kind: "list",
        items: [
          "高层门面包：`packages/anae-core/python/anae/README.md`",
          "底层 SDK：`packages/anae-core/python/anae_sdk/README.md`",
          "示例：`examples/python-sdk/`",
          "契约：`docs/contracts/core-sdk.md`",
          "交付记录：`docs/development/tasks/plan/m2-5-11-python-sdk-facade.md`、`m2-5-12-code-view.md`、`m2-5-13-sound-design-expressiveness.md`",
        ],
      },
    ],
  },
];
