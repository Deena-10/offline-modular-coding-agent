# LocalCode Desktop — User Guide

LocalCode is a lightweight, offline modular coding assistant powered by a local LLM and Docker Desktop. Everything stays on your machine.

---

## 1. Prerequisites
- **Ollama** installed and running on `127.0.0.1:11434` (`OLLAMA_HOST=127.0.0.1:11434`) with environment variables `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0`.
- **Model pulled locally:** `ollama pull qwen2.5-coder:7b`
- **Docker Desktop** running (mandatory in desktop mode so AI-generated tests never run directly on Windows).
- **Python 3.12+** with `localcode` dependencies installed.

---

## 2. How to Start the App
Run the desktop launcher inside `desktop/dist/localcode-desktop/`:
- Double-click **`launch_localcode.cmd`** (or open **LocalCode** from your Start Menu if created).
- The native window starts with **no folder access granted**.

---

## 3. Daily Workflow
1. **Open or Create a Project:** Click **Open...** (or **New Project...**) in the sidebar, pick an allowed folder on `D:\` (OS/AppData/home/drive roots are refused), and confirm the session grant.
2. **Check "Ready? Setup Check":** Confirm Ollama, model, Docker, and the project sandbox image are all green. If the sandbox image is missing, click **Build sandbox image** once. (**Run** stays disabled until required checks are green.)
3. **Author Module Specs:**
   - **Primary workflow — Spec Editor:** Create or select a `01_name` module card, fill in the template (`## Goal`, `## Files`, `## Interfaces`, `## Examples`, etc.), and watch Live Validation turn green.
   - **Optional — Chat (Plan / Ask):** Use **Plan** to draft module cards (always inspect and fix **UNVERIFIED examples** before saving), or **Ask** for read-only Q&A over `context_map.json` and selected files.
4. **Run:** Open the **Run** tab and click **Run Selected Module** or **Run All Pending**. Watch live progress (`coder -> tester -> tests -> fixer -> reviewer`). Code executes inside isolated Docker (`--network none`).
5. **Review & Accept:** Open the **Results** tab to inspect generated files, git diff, test output, and the **Activity** audit log. When passing, click **Accept Changes (Merge Local)**, review the full diff, and confirm to merge your local `agent/` branch back into your starting branch.

---

## 4. How to Undo
- **Undo a module run:** Click **Undo Last Run** in the **Run** tab to roll back the `agent/` branch to the automatic pre-run snapshot commit.
- **Undo an accepted merge:** Click **Undo Accepted Merge** in the **Results** tab (or run `git checkout <base> && git reset --hard <pre-merge-tag>`). Every merge creates a local `pre-merge-*` safety snapshot tag first.
- **Revoke folder access:** Click **Revoke** in the header/sidebar at any time, or close the window.

---

## 5. When Something Fails
- Check the **Ready?** panel for red items and follow the **Fix:** hint shown underneath each check (e.g., start Docker Desktop, run `Build sandbox image`, or set `OLLAMA_HOST=127.0.0.1:11434`).
- Inspect **Results → Latest Test Output**, **Logs per Step**, and **Activity** (or `.agent/logs/`).
- If the Run tab reports a dirty git tree, commit or stash your own changes first (or click **Undo Last Run** if left from a failed AI attempt).
- Close/reopen the app if a process looks stuck: the Windows Job Object automatically terminates the backend and child processes on exit.
