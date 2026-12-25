# localcode

A local, offline modular coding agent for  projects powered by Ollama (`qwen2.5-coder:7b`), LangGraph, Docker, FastAPI and an optional Tauri (Rust) Windows desktop shell.

`localcode` decomposes work into small, dependency-ordered module specifications (`01_*` .. `NN_*`), generates production code and tests one file at a time within a `6144`-token context budget, validates imports statically, runs tests in an isolated `--network none` Docker container, and manages changes on local `agent/*` git branches with pre-run snapshots and one-click rollback.

---

## Architecture

### Core Pipeline
- **Context & Budget (`src/localcode/budget.py`, `deps_parser.py`, `symbol_indexer.py`):** Builds an incremental AST symbol map (`.agent/context_map.json`) keyed by file content hash and packs prompts by priority under an ~`4000`-token prompt budget for `num_ctx=6144`.
- **Workspace Jail & Patcher (`src/localcode/workspace.py`, `patcher.py`, `import_validator.py`):** Resolves all file operations through `resolve_in_jail` (blocking `..` traversal, out-of-root paths, and escaping symlinks), preserves CRLF/LF line endings, snapshots files to `.agent/history/` before edits, and rejects undeclared imports or undefined names before test execution.
- **LangGraph Workflow (`src/localcode/graph/`):**
  - `Coder`: Writes one production file per call.
  - `Tester`: Generates unit tests from acceptance criteria, `## Examples`, and public signatures only.
  - `Test Runner` (`src/localcode/test_runner.py`, `sandbox.py`): Executes `pytest` with JUnit XML parsing, tree-kill timeouts, and optional/mandatory Docker isolation.
  - `Fixer`: Targets the first error cluster (maximum 3 retries; regenerates from scratch on test failures at temperature `0.3`, with guarded test-edit rules).
  - `Reviewer` (optional, off by default): Post-pass acceptance check behind `reviewer_enabled`.
- **Multi-Module Orchestration (`src/localcode/runner.py`, `planner.py`, `watcher.py`):** Orders modules by `01_*..NN_*` and `Depends on`, blocks dependents on upstream failures, persists state to `.agent/status.json` for crash-safe resume, and provides `localcode plan` for structured module drafting.

### Security & Offline Controls
- **Localhost Only:** Web UI and Ollama client enforce loopback binding (`127.0.0.1`). Startup health checks flag `OLLAMA_HOST` values such as `0.0.0.0` or `*`.
- **Desktop Shell Hardening (`desktop/src-tauri/`):**
  - Spawns the Python backend on `127.0.0.1:0` with a per-session 256-bit `LOCALCODE_UI_TOKEN` passed via environment; every request validates `X-Localcode-Token`, `Host`, `Origin`, and `Sec-Fetch-Site` with CORS disabled.
  - Confines the backend inside a Windows Job Object (`KILL_ON_JOB_CLOSE`, active process cap `16`, `1 GiB` per-process / `2 GiB` job memory limit) with a cleared, allowlisted environment (`PATH`, `SystemRoot`, `TEMP`/`TMP` under `.test_workspaces\runtime_tmp`).
  - Starts with no folder granted; grants are held in memory only for the session and refuse drive roots, `C:\Windows`, `Program Files`, `ProgramData`, `AppData`, the user home root, and the `localcode` repository itself.
- **Mandatory Docker Sandbox (Desktop Mode):** Desktop runs refuse `sandbox: none` or a stopped Docker daemon/missing image. Containers run with `--network none`, `--memory 2g`, `--cpus 2`, `--pids-limit 256`, `--cap-drop ALL`, `--security-opt no-new-privileges`, and read-only `.git` and `.agent` mounts.
- **Offline Git & Audit Trail (`src/localcode/git_ops.py`, `audit_log.py`):** Sets `credential.helper=` and `push.default=nothing`, blocks `push`, `fetch`, `pull`, `remote`, `clone`, `submodule`, `ls-remote`, `credential`, and `send-email`, snapshots before runs, creates `pre-merge-*` tags before local merges, and appends secret-masked events to `.agent/audit.jsonl`.

See [SECURITY.md](SECURITY.md) for the full threat model and honest limitations, and [README-USER.md](README-USER.md) for the end-user desktop guide.

---

## Repository Layout

```text
src/localcode/
  cli.py              Typer CLI entrypoint (check, init, sandbox, plan, run, status, reset, watch, ui, audit)
  config.py           YAML config loader and defaults (num_ctx=6144, qwen2.5-coder:7b)
  workspace.py        Path jail, .agent/ initialization, spec parser, status.json management
  deps_parser.py      requirements.txt and pyproject.toml dependency parser
  budget.py           Token estimation and priority-based context packer
  symbol_indexer.py   Incremental AST indexer and context_map.json updater
  patcher.py          Atomic SEARCH/REPLACE applier, whole-file writer, line-ending preservation
  import_validator.py AST import whitelist and undefined-name pre-test check
  git_ops.py          Local agent/* branch workflow, pre-run snapshots, local merge & undo
  sandbox.py          Per-project Dockerfile generator and hardened Docker runner
  test_runner.py      pytest subprocess runner, process-tree timeout, JUnit XML parser
  runner.py           Multi-module dependency runner, resume, and reset
  planner.py          Structured feature planner and deterministic plan validator
  watcher.py          Debounced .agent/modules/ polling watcher
  audit_log.py        Append-only secret-masked .agent/audit.jsonl logger
  supply_chain.py     Lockfile audit and static non-loopback URL scanner
  test_guard.py       .test_workspaces confinement guards and Docker teardown helpers
  ui.py               FastAPI local control plane and desktop grant/token enforcement
  ui_static/          Offline plain HTML/CSS/JS frontend (zero external assets)
  graph/              LangGraph state, prompts/nodes, and workflow graph
  llm/                Ollama HTTP client, Pydantic schemas, and role prompts
desktop/
  src-tauri/          Tauri v2 Rust host, Win32 Job Object launcher, capabilities, Cargo.lock
  frontend/           Synced offline UI bundle
  build_windows.ps1   Offline portable release builder (Start Menu shortcut opt-in via -CreateShortcut)
tests/                Unit, security, and integration tests
benchmark/            15 standalone specs, 3 chained specs, and benchmark/acceptance runners
requirements.lock     Version-pinned Python dependency lockfile
pyproject.toml        Package metadata and pytest configuration (--basetemp=.test_workspaces/pytest)
```

---

## Prerequisites

- **Python**: 3.11 or newer (tested on 3.12)
- **Ollama**: Running locally on `127.0.0.1:11434` with `qwen2.5-coder:7b` pulled:
  ```powershell
  ollama pull qwen2.5-coder:7b
  ```
  Recommended Windows user environment variables (restart Ollama after setting):
  - `OLLAMA_FLASH_ATTENTION=1`
  - `OLLAMA_KV_CACHE_TYPE=q8_0`
  - `OLLAMA_HOST=127.0.0.1:11434`
- **Docker Desktop**: Required for isolated test execution (`sandbox: docker`, mandatory in desktop mode).
- **Rust + MSVC Build Tools + WebView2** (optional, only for building the native desktop binary).

---

## Installation

```powershell
pip install -e ".[dev]"
localcode check
```

---

## CLI Usage

```powershell
# Verify Ollama, GPU VRAM placement, and Docker readiness
localcode check

# Initialize .agent/ inside an existing project directory
localcode init

# Build the project-scoped Docker sandbox image
localcode sandbox build

# Draft module specs from a feature description (requires interactive approval)
localcode plan "Add a rate limiter module"

# Run one module or all pending modules in dependency order
localcode run
localcode run 01_rate_limiter

# Inspect module states or roll back a module to its last passing commit
localcode status
localcode reset 01_rate_limiter

# Watch .agent/modules/ for saved spec changes
localcode watch

# Launch the offline browser UI (127.0.0.1)
localcode ui

# Audit declared Python and Rust dependencies against lockfiles
localcode audit
```

---

## Desktop Application (Windows)

Build the portable desktop bundle offline without modifying the Start Menu:

```powershell
powershell -ExecutionPolicy Bypass -File desktop\build_windows.ps1
```

Outputs are placed in `desktop\dist\localcode-desktop\`. Start via `launch_localcode.cmd`. Creating a Start Menu shortcut is strictly opt-in (`-CreateShortcut` with interactive path confirmation).

---

## Testing

All temporary test workspaces and `pytest` `tmp_path` directories are confined to `.test_workspaces/` via `pyproject.toml` and `localcode.test_guard`:

```powershell
# Python test suite (Docker integration tests run when Docker Desktop is reachable)
pytest -v -rs

# Rust desktop shell unit tests (offline)
cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml
```
