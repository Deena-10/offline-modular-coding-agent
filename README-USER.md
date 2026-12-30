# LocalCode Desktop — User Guide

LocalCode is a lightweight, offline modular coding assistant powered by `qwen2.5-coder:7b` through Ollama and Docker Desktop. Everything stays on your machine.

---

## 1. Prerequisites & Setup per Language
- **Core:** Ollama on `127.0.0.1:11434` (`OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`), model `ollama pull qwen2.5-coder:7b`, Docker Desktop running, and `D:\Local Code Agent\.venv\Scripts\python.exe`.
- **Per-Language Docker Toolchains** (shared base image + project dependency layer; offline at test time):
  - **Python (supported):** `requirements.txt` / `pyproject.toml`, `pytest` (`localcode-base-python:3.11-slim`).
  - **Java / Maven (supported):** `pom.xml`, JUnit 5, `mvn -o test` (`localcode-base-java:22-maven` on `openjdk:22-jdk`, dependencies pre-fetched via `mvn dependency:go-offline`).
  - **Go (experimental):** `go.mod`, `go test -json ./...` (`localcode-base-go:1.23-alpine`, `GOPROXY=off`).
  - **JS / TS (experimental):** `package.json` / `tsconfig.json`, Vitest + `tsc` (`localcode-base-node:22-alpine`, `/node_modules` symlinked from `/opt/localcode/node_modules`, `npm_config_offline=true`).
  - **React (experimental):** `package.json` + `jsdom` + `@testing-library/react` (`localcode-base-react:22-alpine`, no real browser).
  - **Rust (experimental):** `Cargo.toml`, `cargo test --offline` (`localcode-base-rust:1.83-slim`, `CARGO_NET_OFFLINE=true`).

---

## 2. How to Start the App
Run `desktop\dist\localcode-desktop\launch_localcode.cmd`. The native window starts with **no folder access granted**.

---

## 3. Daily Workflow
1. **Open or Create a Project:** Click **Open...** (or **New Project...**), pick an allowed folder on `D:\` (OS/AppData/home/drive roots are refused), and confirm the session grant.
2. **Ready? Setup Check:** Verify Ollama, model, GPU %, Docker, image size, and Docker disk space (`< 10 GB` warns). Click **Build sandbox image** if missing. **Run** stays disabled until required checks are green.
3. **Author Module Specs:** Use **Spec Editor** (`## Goal`, `## Files`, `## Interfaces`, `## Depends on`, `## Examples`) with live validation, or **Chat (Plan / Ask)** (always review AI-drafted `UNVERIFIED examples` and dependency warnings before approving).
4. **Run:** In **Run**, click **Run Selected Module** or **Run All Pending**. Tests run inside Docker with `--network none`.
5. **Review & Accept:** Inspect files, git diff, test output, and **Activity** in **Results**. Click **Accept Changes (Merge Local)** to review the diff and merge locally into your starting branch (never pushes).

---

## 4. How to Undo & When Something Fails
- **Undo Last Run:** Rolls back the `agent/` branch to the automatic pre-run snapshot commit.
- **Undo Accepted Merge:** Click **Undo Accepted Merge** in **Results** (restores the `pre-merge-*` safety tag).
- **Clean Old Images:** Run `localcode sandbox clean` (confirms each `localcode.project`-labeled image individually).
- **If a check fails:** Follow the **Fix:** hint in **Ready?** or inspect **Results → Latest Test Output / Logs per Step / Activity**.
