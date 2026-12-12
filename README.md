# ANAE Python SDK

![ANAE Studio](docs/assets/anae-studio-logo.png)
<img width="2048" height="1152" alt="图片" src="https://github.com/user-attachments/assets/eb5fe4a3-0394-4be0-8892-f3f0dea3a83c" />


**Current version: 0.3.0** — see [VERSION](VERSION), [CHANGELOG](CHANGELOG.md) and
[version rules](docs/versioning.md). SoundGraph schema stays `0.2.0`; the v4
project format and published HTTP/TS/C ABI contracts are unchanged.

## Install the Python SDK

```bash
# build the wheel, then install it (PyPI publication is pending)
python -B scripts/build-python-sdk.py
python -m pip install work/m2-5-sdk-facade/dist/anae_sdk-0.3.0-py3-none-any.whl
```

```bash
# or install from the repository
python -m pip install packages/anae-core/python
```

```python
import anae

project = anae.Project()
with project.edit() as graph:
    noise = graph.add("noise.white")
    lowpass = graph.add("filter.lowpass", cutoff=1200)
    gain = graph.add("gain", value=0.5)
    graph.connect(noise, lowpass)
    graph.connect(lowpass, gain)
    graph.output(gain)

audio = project.render(duration=5, sample_rate=48000)
print(project.code)          # graph -> readable Python
```

Rendering needs the native engine library built for the host platform
(`ANAE_NATIVE_LIBRARY`); editing, saving and the graph ↔ code view work without
it. Full guide: [Python SDK](docs/python-sdk.md).

## Quick start

ANAE starts with game sound effects and procedural game audio. The engine is designed for sound programs across games, film, electronic music, product interaction, and audio experiments. Users can build sounds from DSP nodes today. The roadmap adds reusable subgraphs, exposed parameters, and authoring through natural language or code.

The architecture follows a programming model. Basic DSP is the instruction set, SoundGraph is the programming language, ANAE Core is the execution environment, ANAE Studio is the IDE, ANAE Agent is the programmer, and the community sound library is the standard library.

[ANAE Literature Review and Technical Report](https://persona.yuris.top/entry/ANAE-Tech-Report)

## Repository status

The browser editor is the current ANAE Studio prototype and the default application. It edits SoundGraph projects, previews the actual stereo output with peak, waveform and spectrum monitoring, and exports WAV or MP3. Projects can carry their WAV and MP3 assets. The [SoundGraph Expand branch](https://github.com/cks-aoba/ANAE_Studio/tree/soundgraph-expand) contains the later subgraph work. See the [roadmap](docs/ROADMAP.md) for the development stages.

## Try the ANAE editor

Use Node.js 24 and run from the repository root.

```sh
npm ci
npm run dev
```

Open the local URL printed by Vite. Run `npm test` for tests and `npm run build` for a production build.

For the model service, see the [Agent backend guide](services/README.md).

Add modules from the left palette, connect their ports, adjust parameters, then click `试听`. The output monitor shows left and right peaks, a fixed-scale waveform, and a logarithmic spectrum. `导出` saves a `.soundgraph` project or renders a WAV or MP3 file. `导入素材` adds a WAV or MP3 sample player.

The editor also supports undo and redo, node and layer locks, timeline gate events, stereo panning, effects, portable projects with embedded assets, and browser import of version 1 and version 2 project files.

## Commands

```sh
npm run dev          # ANAE editor development server
npm run build        # type-check and build the ANAE editor
npm test             # full TypeScript regression suite
npm run dev:editor   # same editor command used by existing scripts
npm run build:editor # editor build used by existing scripts
npm run dev:clap     # CLAP laser renderer on http://127.0.0.1:5174/
```

The editor and CLAP renderer use separate Vite dependency caches (`node_modules/.vite-editor` and `node_modules/.vite-clap`). To run both at once, start one normally and add `--bypass-lock` to the second command. For example:

```sh
npm run dev
npm run dev:clap -- --bypass-lock
```

The CLAP experiment has its own browser entry and Python scoring flow. See [benchmarks/clap/README.md](benchmarks/clap/README.md).

## Documents

- [Architecture](docs/ARCHITECTURE.md)
- [Public contracts](docs/contracts/README.md)
- [SoundGraph specification](docs/contracts/soundgraph.md) and [Plugin SDK specification](docs/contracts/plugin-sdk.md)
- [Roadmap](docs/ROADMAP.md)
- [Contributor guide](CONTRIBUTING.md) and [MP3 dependency notice](docs/third-party/audio-encode-mp3.md)

## Design

### ANAE Core

Core manages the editable graph and its revision history. Each edit is a structured transaction. Core checks module versions, parameters, connections, locks, and the expected revision before applying the batch. A rejected batch leaves the graph intact. The SDK takes a validated snapshot to the rendering backend. The browser prototype uses Web Audio for live preview and offline export. [Core SDK](docs/contracts/core-sdk.md)

### SoundGraph and Sub SoundGraph

SoundGraph is the portable data model for a sound program. It describes versioned modules, typed connections, parameters, automation, timeline events, layers, and output. Studio displays and edits this graph. The renderer executes a plan derived from it.

A Sound Subgraph packages part of a graph behind named ports and exposed parameters. For example, a designer can package a filter and a gain stage, expose a tone control, and reuse the chain on different sounds. The current editor can open, edit, and save projects with reusable source subgraphs and independent instance parameters. The SoundGraph Expand branch adds multiple audio inputs and outputs, control and event ports in both directions, nested definitions, and samples inside subgraphs. [SoundGraph specification](docs/contracts/soundgraph.md)

### Agent-Native Design

Studio and Agent edit the same SoundGraph through the public SDK. An Agent reads machine-readable module definitions, resolves ports and parameters by stable IDs, and proposes operations a person can inspect and edit in Studio. For example, two layers can share one modulation source. Because that relationship is represented by actual connections, a caller can find the shared source and change its rate without selecting nodes by display name. The SDK applies the same validation, lock, and revision rules to edits from either caller. [Architecture](docs/ARCHITECTURE.md) · [SoundGraph specification](docs/contracts/soundgraph.md)

### Agent Framework

The text prototype passes the request and project context to a local model service. It requests a sound plan, then asks the model for structured graph operations. Studio validates those operations and applies them to a draft copy through the SDK. The user can hear the rendered draft, export it, discard it, or apply it to the project. After the Python SDK and native execution migration, M3 will compare complete structured graph generation, batched edits, and interactive tool calls on the same tasks. The comparison will measure how often the result runs and meets the design constraints, how much time and model usage it takes, and how the rendered sound is judged in listening tests. [Agent SDK](docs/contracts/agent-sdk-specification.md)
## 前端开发

Studio Web 的前端范围、API/契约入口、运行方式和协作流程见 [docs/frontend/README.md](docs/frontend/README.md)。前端直接开发早期 Studio，使用 C++ Native Engine 全部 28 个模块定义；旧 Web Audio 入口已废弃，不再构建。
