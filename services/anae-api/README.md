# ANAE HTTP service · M2.5-08 / 08a

FastAPI adapter over the formal Python SDK (`packages/anae-core/python/anae_sdk`).
One process-wide `Sdk` owns the native library and the production module catalog;
one `ProjectSession` per open project (one authoritative session per canonical
project path since 08a). The normal Studio homepage (`/`) serves the built
Studio, whose canvas is the FastAPI/Python app. The earlier browser-only Web
Audio editor is retired: `/web-audio.html` is not built and not served.
`/migration.html` is kept as an alias of the same app for older evidence links.
Python callers, the browser and any other HTTP client see the same authoritative
state and revision/event stream.

The contract is `docs/contracts/anae-http-api.md`.

## Run (from the repository root)

```powershell
# first time only: service dependencies in their own environment
python -m venv .venv
.venv/Scripts/python -m pip install -r services/anae-api/requirements.txt

$env:PYTHONPATH = "packages/anae-core/python"
$env:ANAE_SESSIONS_DIR = "work/anae-studio-sessions"
$env:ANAE_API_UI_DIR = "apps/anae-editor/dist"      # optional: serve the built Studio
.venv/Scripts/python -m uvicorn app:create_app --factory --app-dir services/anae-api --host 127.0.0.1 --port 5199
```

Open `http://127.0.0.1:5199/` (Studio, FastAPI/Python). Build the Studio first
with `npm.cmd run build`; the same build also produces `/python-sdk.html`.
Without `ANAE_API_UI_DIR` the API is JSON-only; `npm.cmd run dev` proxies
`/api/anae` to port 5199, and `?api=http://127.0.0.1:5199/api/anae/v1` overrides
the base URL per page. `GET /api/anae/v1/healthz` is the startup check.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANAE_NATIVE_LIBRARY` | `work/m2-5-native-engine/build/anae-native.dll` | native engine DLL; `/healthz` reports path, sha256 and whether it matches `build/build.json` |
| `ANAE_MODULE_CATALOG` | `packages/anae-core/python/anae_sdk/module-catalog.json` | production 28-version catalog; regenerate with `node scripts/export-module-catalog.mts --write` |
| `ANAE_SESSIONS_DIR` | unset | when set, all save/open paths resolve under this directory and escapes are rejected; when unset, relative paths resolve against the service process working directory |
| `ANAE_API_UI_DIR` | unset | optional built Studio directory mounted at `/` |

The service is single-process (workspace lock is in-process); run one worker and
one project per session. It never opens an audio device: WAV bytes are returned
to the browser, which applies user-gesture/low-volume playback.

## Health and errors

`GET /api/anae/v1/healthz` is the startup check: native DLL path/sha256 and
`matchesBuildFingerprint`, module catalog count/sha256 and open sessions. Contract
failures keep the public error object and map to `404/409/423/422/408/500`; every
response is `Cache-Control: no-store` (including WAV). Mutating project responses,
audio responses and project reads carry the revision headers (healthz/modules/
list/error responses do not), with `X-ANAE-Wav-Sha256`/`X-ANAE-Frames` on audio
responses. Malformed request bodies return the contract error envelope rather than
FastAPI's native `detail`.

Mutations of one session are serialised by a per-session lock (the SDK/Core
workspace lock is in-process). `commands`/`edits` keep a per-session
`(id, payload) -> result` replay cache so retries are idempotent even without
explicit expected revisions; a changed payload is rejected and `undo` clears the
cache so voided command IDs fail again. See `docs/contracts/anae-http-api.md`.

## Python code editor backend (M2.5-14 candidate)

The service exposes the browser code-editor backend over the same authoritative
`ProjectSession`. The graph stays authoritative; these routes never introduce a
second state store:

| Route | Purpose |
| --- | --- |
| `GET /projects/{sid}/code` | generated `anae-python/1` source + module metadata for the editor |
| `POST /projects/{sid}/code/validate` | static diagnostics (syntax, restricted subset, module/parameter/range) with line/column |
| `POST /projects/{sid}/code/complete` | module/parameter/port/method/variable/snippet completions at a code-point offset |
| `POST /projects/{sid}/code/preview` | execute a candidate script in a temporary project and return the visual graph/definitions/samples; does not mutate the session |
| `POST /projects/{sid}/code/apply` | diff the candidate graph and commit one atomic `graph.apply` (optional `expectedRevision`/`commandId`) |

P0 boundaries: `apply` only accepts graph diffs; subgraph definitions, embedded
samples and layout/name changes are shown by `preview` but rejected by `apply`
with 422 `UNSUPPORTED_CAPABILITY`. Execution is bounded (user lines, time, node
count, source size) and sample reads are limited to the project's extracted
`assets/<name>.wav`; this is **not** an OS sandbox and must not be used for
untrusted/LLM-generated code (M3 needs an isolated process). The contract and
response shapes are in `docs/contracts/anae-http-api.md` (candidate section).

## Project paths and ownership (M2.5-08a)

Project paths are canonicalised (absolute, real-path, case-normalised). A second
`POST /projects/open` for the same file returns the existing session with
`reused: true` and the same `sessionId` instead of creating a second authority;
concurrent opens of aliases are serialised per path. `POST /save` records the
written target as owned by that session; saving/saving-as to a path owned by a
different open session returns 423 `LOCKED_SCOPE`. Save-as transfers ownership
and releases the previous path; `close` releases it so a later open starts a new
session. Ownership is in-process (single worker).
