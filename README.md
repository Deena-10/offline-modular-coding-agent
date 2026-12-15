# localcode

A local, offline modular coding agent that works inside any project folder using a local Ollama instance (`qwen2.5-coder:7b`).

## Safety Notice

The test execution step runs code written by the model. Until the optional Docker sandbox (Phase 5b) is implemented, use `localcode` only on throwaway or backed-up projects, never run as Administrator, and review shell commands carefully.

## Installation

```powershell
pip install -e ".[dev]"
```

## Phase 1 Usage

```powershell
localcode --help
localcode check
```
