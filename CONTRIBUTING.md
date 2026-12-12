# Contributing

## Before you start

Read [PROJECT](docs/PROJECT.md), [ARCHITECTURE](docs/ARCHITECTURE.md),
[STATUS](docs/STATUS.md) and [PROGRESS](docs/PROGRESS.md), then the task card that
covers your change in the [task index](docs/development/tasks/README.md) and any
`AGENTS.md` on the path you touch. The repository documents are the handover
context; only start a stage the user has approved.

## Environment

- Node.js 24 and `npm ci` for the Studio, the TypeScript client and the Node suite.
- Python 3.12 for the SDK and the FastAPI service. Use a virtual environment:
  `python -m venv .venv` and
  `.venv/Scripts/python -m pip install -r services/anae-api/requirements.txt`.
- The native engine is optional for editing and required for rendering; it needs
  Zig 0.15.2 and miniaudio 0.11.26 (`packages/native-engine/README.md` §1).
- Put the Python package on `PYTHONPATH=packages/anae-core/python` or build and
  install the wheel (`scripts/build-python-sdk.py`).

## Checks before a pull request

```sh
npm test                              # Node suite
npm run build                         # vue-tsc + Vite build
```

```powershell
python -B -m unittest discover -s tests/contracts
python -B -m unittest discover -s tests/python-core
python -B -m unittest discover -s tests/python-sdk
python -B -m unittest discover -s tests/anae-api
python -B scripts/check-version-consistency.py
```

Rendering assertions need the built native DLL; without it those cases skip, and
the pull request must say which suites ran without a DLL. Never delete a test,
loosen an assertion or skip a failing case to get a green run: report the failure.

## Change rules

- The graph document is the authority. UI and agents edit it through the public
  SDK/HTTP API only; no cross-package internal imports.
- A public interface change updates schema, TypeScript types, examples, contract
  tests and documentation in the same pull request. Breaking changes need two
  human reviewers and an ADR.
- Keep the version lines separate (`docs/versioning.md`); do not bump the product
  version for an internal change, and run the consistency check when a version
  does move.
- Small, testable modules; strict TypeScript; validate parameters and external
  input. Report real measurements, never a listening impression that was not heard.
- Playback stays a user-gesture action at low volume; stop and release old audio
  sources; seeded noise for reproducibility.
- Do not let an LLM generate and run arbitrary JavaScript/Python. Model output is
  limited to validated structured projects or patches.
- Assets need a redistributable licence and a recorded source. Do not commit
  `.env` files, private samples, DLLs or build output.
- Do not push to `main`, publish packages or run destructive Git commands without
  explicit authorisation. Parallel work uses a branch or worktree; keep other
  people's uncommitted files.

## Reporting

Include the reproduction steps, the environment, the actual command output and the
remaining problems. Update the task card and `PROGRESS.md` when you deliver, and
`STATUS.md` only when the implementation or verification state changes.

[Architecture](docs/ARCHITECTURE.md) · [Public contracts](docs/contracts/README.md) · [Task index](docs/development/tasks/README.md)

## Branches and releases

Start a short-lived feat/, fix/ or docs/ branch from the latest origin/main and include the task ID. Track the same remote name. Open a pull request with reproduction steps, tests and remaining gaps. After review and authorised integration, verify reachability before removing the task branch. [Branch history and policy](docs/development/branch-policy.md) · [Module map](docs/MODULES.md)
