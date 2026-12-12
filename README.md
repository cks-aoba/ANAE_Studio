# ANAE Studio

![ANAE Studio](docs/assets/anae-studio-logo.png)

[Module map](docs/MODULES.md) · [Acceptance](docs/STATUS.md) · [Roadmap](docs/ROADMAP.md) · [Technical report](https://persona.yuris.top/entry/ANAE-Tech-Report)

<img width="2048" height="1152" alt="ANAE Studio" src="https://github.com/user-attachments/assets/eb5fe4a3-0394-4be0-8892-f3f0dea3a83c" />

ANAE is a procedural sound-design engine. A sound program is a **SoundGraph**:
versioned DSP modules, typed connections, parameters, automation, timeline events,
layers, subgraphs and an output. **ANAE Studio** is the visual workbench, the
**Python SDK** is the scripting entry, and both edit the same project document
through the same Core rules.

**Current release: 0.3.0.** Product and Python SDK share this version; the
SoundGraph schema stays `0.2.0`, the project format stays `v4` and the HTTP API
stays `v1`. See [VERSION](VERSION), [CHANGELOG](CHANGELOG.md) and
[version rules](docs/versioning.md).

## Architecture

```text
ANAE Studio Web            apps/anae-editor (Vue, canvas, panels)
        ↓
TypeScript API client      packages/anae-api-client
        ↓                  HTTP /api/anae/v1
FastAPI                    services/anae-api
        ↓
Python SDK / Core          packages/anae-core/python (anae, anae_sdk, anae_core)
        ↓
C++ native engine          packages/native-engine (miniaudio node graph, DLL/WASM)
```

The browser never edits the graph on its own: it sends commands, the service
applies them through the SDK, and the returned revision/events are authoritative.
The same saved project can be opened by the SDK and by HTTP and renders the same
PCM (checked by `scripts/verify-dual-entry.py`).

The earlier browser-only baseline rendered with Web Audio and had no Python or
native layer. That path is retired: `packages/renderer-webaudio` and the old
`web-audio.html` entry are reference material for sound behaviour only, and the
page is no longer built or served (`/web-audio.html` returns 404).

## Quick start from a fresh checkout

Requirements: Node.js 24, Python 3.12, Windows x64 for the native DLL (the
Python editing and code-view features work on any platform).

```powershell
# 1. Node dependencies and the Studio build
npm ci
npm run build                       # vue-tsc + Vite: apps/anae-editor/dist

# 2. Python environment for the FastAPI service
python -m venv .venv
.venv/Scripts/python -m pip install -r services/anae-api/requirements.txt

# 3. Native engine (optional: editing and saving work without it)
powershell -File packages/native-engine/build.ps1

# 4. Start the service and open the Studio
$env:PYTHONPATH = "packages/anae-core/python"
$env:ANAE_SESSIONS_DIR = "work/studio-sessions"
$env:ANAE_API_UI_DIR = "apps/anae-editor/dist"
.venv/Scripts/python -m uvicorn app:create_app --factory --app-dir services/anae-api --host 127.0.0.1 --port 5199
```

Open <http://127.0.0.1:5199/>. The Studio creates a project on load; add modules
from the left palette, connect ports, edit parameters with the node controls, use
`试听` / `停止` for playback (user gesture, low volume) and `导出` for WAV or the
project file. `GET /api/anae/v1/healthz` reports the loaded native library, the
catalogue count and open sessions.

`npm run dev` serves only the Studio shell (Vite on 5173) and proxies
`/api/anae` to `http://127.0.0.1:5199`, so it works while the FastAPI service
runs. Point the proxy at another port with `ANAE_DEV_API_ORIGIN`, or open the dev
page with `?api=http://127.0.0.1:<port>/api/anae/v1`.

## Python SDK

```bash
python -B scripts/build-python-sdk.py        # dist/python-sdk/anae_sdk-0.3.0-py3-none-any.whl
python -m pip install --no-deps dist/python-sdk/anae_sdk-0.3.0-py3-none-any.whl
# or from source: python -m pip install packages/anae-core/python
# or no install:  $env:PYTHONPATH = "packages/anae-core/python"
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
print(project.code)          # graph -> readable Python, anae.from_code rebuilds it
```

PyPI publication is pending; the wheel is built locally. Rendering needs the
native library (`ANAE_NATIVE_LIBRARY` or `library_path=`); editing, saving and the
graph ↔ code view do not. Full guide: [Python SDK](docs/python-sdk.md). The
documentation page is also built into the Studio at `/python-sdk.html`.

## Repository layout

| Path | Contents |
| --- | --- |
| `apps/anae-editor/` | Studio shell, canvas, panels, Python SDK doc page |
| `packages/anae-api-client/` | typed HTTP client used by the Studio |
| `services/anae-api/` | FastAPI service over the SDK |
| `packages/anae-core/python/` | `anae` facade, `anae_sdk` host API, `anae_core` rules |
| `packages/native-engine/` | C++ engine, DLL/WASM builds, C ABI |
| `docs/contracts/` | public SoundGraph schema, HTTP/TS/C contracts |
| `tests/` | Node, contracts, Python Core/SDK, API and editor suites |
| `scripts/` | wheel build, version check, dual-entry and browser verification |

## Commands

```sh
npm test            # Node regression suite (editor, contracts, agent, services)
npm run build       # type-check and build the Studio + docs page
npm run dev         # Studio dev server on 5173 (proxies /api to the FastAPI service)
```

```powershell
python -B -m unittest discover -s tests/contracts      # 11 checks
python -B -m unittest discover -s tests/python-core    # 301 checks
python -B -m unittest discover -s tests/python-sdk     # 155 checks
python -B -m unittest discover -s tests/anae-api       # 63 checks
python -B scripts/check-version-consistency.py         # version drift check
python -B scripts/build-python-sdk.py                  # wheel + metadata check
python -B scripts/verify-dual-entry.py                 # Studio/HTTP/SDK/WAV comparison
node scripts/browser-verify.mjs --base http://127.0.0.1:5199 --out work/browser-evidence
```

## Documents

- [Project positioning, scope and process](docs/PROJECT.md)
- [Architecture](docs/ARCHITECTURE.md) · [Roadmap](docs/ROADMAP.md)
- [Current status](docs/STATUS.md) · [Progress log](docs/PROGRESS.md) · [Task index](docs/development/tasks/README.md)
- [Python SDK guide](docs/python-sdk.md) · [Frontend handover](docs/frontend/README.md)
- [Public contracts](docs/contracts/README.md) · [SoundGraph](docs/contracts/soundgraph.md)
- [Contributor guide](CONTRIBUTING.md) · [Version rules](docs/versioning.md)
- [MP3 dependency notice](docs/third-party/audio-encode-mp3.md)

## Design notes

**Core.** Every edit is a structured transaction: Core checks module versions,
parameters, connections, locks and the expected revision before applying a batch,
and a rejected batch leaves the graph intact. Revisions, events and error codes
are the same for the Studio, HTTP clients and Python scripts.

**SoundGraph and subgraphs.** SoundGraph describes modules, typed connections,
parameters, automation, timeline events, layers and output. A subgraph packages
part of a graph behind named ports and exposed parameters; a definition can be
instantiated several times with independent parameter values, and definitions
may be nested. Projects carry their WAV assets.

**Native rendering.** The native engine consumes the prepared
`anae-native-plan/1` and compiles it into a miniaudio node graph; the render path
does no parsing, allocation or locking. Per-module differences against the frozen
Web Audio reference are recorded in
[packages/native-engine/README.md](packages/native-engine/README.md) §9.

**Agents.** Studio and Agent edit the same SoundGraph through the public SDK, so
an Agent proposes the operations a person can inspect. Model output is limited to
structured graph operations that Core validates; untrusted code execution belongs
to an isolated pipeline that does not exist yet.
