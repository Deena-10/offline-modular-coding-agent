"""Tests for Phase 11b desktop & agent security hardening."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from localcode.audit_log import append_audit_event, mask_secrets, read_audit_events
from localcode.cli import app, check_ollama_host_loopback
from localcode.config import LocalCodeConfig
from localcode.git_ops import (
    DirtyWorkingTreeError,
    GitError,
    commit_module,
    create_pre_run_snapshot,
    current_branch,
    ensure_run_branch,
    rollback_to_commit,
    _run_git,
)
from localcode.graph.workflow import run_module
from localcode.supply_chain import REPO_ROOT, audit_supply_chain, scan_non_loopback_urls
from localcode.test_guard import safe_make_workspace, safe_rmtree
from localcode.ui import create_app
from localcode.workspace import Workspace, init_project, load_status, parse_module_spec_text

runner = CliRunner()


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(repo), check=True, capture_output=True)
    init_project(repo, add_gitignore=True)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)


# 1. Mandatory Docker sandbox in desktop mode
def test_desktop_mode_mandates_docker_sandbox_and_blocks_none_or_stopped_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from localcode import ui as ui_mod

    fake_appdata = tmp_path / "fake_appdata"
    fake_appdata.mkdir()
    fake_repo = tmp_path / "fake_repo"
    fake_repo.mkdir()
    monkeypatch.setattr(ui_mod, "_protected_system_dirs", lambda: [("FakeAppData", fake_appdata.resolve())])
    monkeypatch.setattr(ui_mod, "_LOCALCODE_REPO_ROOT", fake_repo.resolve())

    proj = tmp_path / "proj_docker"
    proj.mkdir()
    _init_git_repo(proj)
    spec_text = (
        "# Module: 01_calc\n\n"
        "## Goal\nCalc.\n\n"
        "## Files\n- create: `src/calc.py`\n- create: `tests/test_calc.py`\n\n"
        "## Allowed imports\n- (stdlib only)\n\n"
        "## Interfaces\n- `add(a: int, b: int) -> int`\n\n"
        "## Depends on\n- (none)\n\n"
        "## Acceptance criteria\n- adds\n\n"
        "## Examples\n- `add(1, 2)` -> `3`\n- `add(0, 0)` -> `0`\n- `add(-1, 1)` -> `0`\n"
    )
    (proj / ".agent" / "modules" / "01_calc.md").write_text(spec_text, encoding="utf-8")

    token = "p11b-token-123"
    headers = {"X-Localcode-Token": token, "Origin": "http://127.0.0.1:8765"}
    app_inst = create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
    client = TestClient(app_inst, base_url="http://127.0.0.1:8765")

    assert client.post("/api/grant", headers=headers, json={"path": str(proj), "confirmed": True}).status_code == 200

    # If user forces sandbox: none in config, desktop mode refuses to start run (400)
    cfg_path = proj / ".agent" / "config.yaml"
    cfg_path.write_text("sandbox: none\n", encoding="utf-8")
    r_none = client.post("/api/run", headers=headers, json={"module_id": "01_calc"})
    assert r_none.status_code == 400
    assert "Docker sandbox is mandatory" in r_none.json()["detail"]

    # When sandbox: docker is configured but Docker daemon is down, desktop mode refuses (503)
    cfg_path.write_text("sandbox: docker\n", encoding="utf-8")
    monkeypatch.setattr(ui_mod, "check_docker_daemon", lambda: (False, "Docker Desktop not running"))
    r_down = client.post("/api/run/all", headers=headers, json={})
    assert r_down.status_code == 503
    assert "Docker daemon is not running" in r_down.json()["detail"]

    proj_info = client.get("/api/project", headers=headers).json()
    assert proj_info["docker_ok"] is False
    assert "Docker sandbox is mandatory" in proj_info["run_blocked_reason"]


# 2. Backend process limits & allowlist verification in Rust source (execution covered by cargo test)
def test_rust_backend_spawner_enforces_job_object_and_allowlisted_env() -> None:
    lib_rs = (REPO_ROOT / "desktop" / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
    assert "CreateJobObjectW" in lib_rs
    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in lib_rs
    assert "JOB_OBJECT_LIMIT_PROCESS_MEMORY" in lib_rs
    assert "JOB_OBJECT_LIMIT_ACTIVE_PROCESS" in lib_rs
    assert "AssignProcessToJobObject" in lib_rs
    assert "cmd.env_clear()" in lib_rs
    assert "build_backend_env_allowlist" in lib_rs


# 3. Git credential/network blocks + local agent/ branch enforcement
def test_git_blocks_push_fetch_remote_and_non_agent_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "git_sec"
    repo.mkdir()
    _init_git_repo(repo)

    for bad_cmd in (
        ["push", "origin", "main"],
        ["fetch", "--all"],
        ["pull"],
        ["remote", "-v"],
        ["clone", "https://example.com/x.git"],
        ["ls-remote", "origin"],
    ):
        with pytest.raises(GitError, match="Blocked git network/credential|Refused blocked git"):
            _run_git(repo, bad_cmd)

    # Verify _run_git injects credential.helper= and push.default=nothing and strips GIT_ASKPASS
    recorded: dict[str, object] = {}

    def fake_run(cmd, **kwargs):
        recorded["cmd"] = cmd
        recorded["env"] = kwargs.get("env", {})
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setenv("GIT_ASKPASS", "C:/evil/askpass.exe")
    monkeypatch.setattr("localcode.git_ops.subprocess.run", fake_run)
    _run_git(repo, ["status", "--porcelain"])
    assert recorded["cmd"][:5] == ["git", "-c", "credential.helper=", "-c", "push.default=nothing"]
    env_map = recorded["env"]
    assert isinstance(env_map, dict)
    assert "GIT_ASKPASS" not in env_map
    assert env_map.get("GIT_TERMINAL_PROMPT") == "0"

    # Non-agent branch commits & snapshots must be refused
    monkeypatch.undo()
    (repo / "note.txt").write_text("hi\n", encoding="utf-8")
    with pytest.raises(GitError, match="non-agent branch"):
        commit_module(repo, "01_test")
    with pytest.raises(GitError, match="non-agent branch"):
        create_pre_run_snapshot(repo, "01_test", confirm_dirty=lambda _: True)


# 4. OLLAMA_HOST localhost-only health check
def test_ollama_host_loopback_check_flags_non_localhost() -> None:
    for bad in ("0.0.0.0", "0.0.0.0:11434", ":11434", "*", "192.168.1.25:11434"):
        item = check_ollama_host_loopback(
            environ={"OLLAMA_HOST": bad},
            user_env_reader=lambda _: None,
        )
        assert item.status == "FAIL", bad
        assert "127.0.0.1" in item.detail

    for good in ("127.0.0.1:11434", "http://127.0.0.1:11434", "localhost:11434", None):
        env = {"OLLAMA_HOST": good} if good is not None else {}
        item = check_ollama_host_loopback(environ=env, user_env_reader=lambda _: None)
        assert item.status == "PASS", good


# 5. Append-only audit log with secret masking & UI activity view
def test_audit_log_records_events_and_masks_secrets(tmp_path: Path) -> None:
    proj = tmp_path / "audit_proj"
    proj.mkdir()
    _init_git_repo(proj)

    raw_masked = mask_secrets(
        "Bearer abcdef123456 token=supersecret99 sk-abcdefghijklmnop https://bob:hunter2@host/repo"
    )
    assert "abcdef123456" not in raw_masked
    assert "supersecret99" not in raw_masked
    assert "sk-abcdefghijklmnop" not in raw_masked
    assert "hunter2" not in raw_masked
    assert raw_masked.count("***REDACTED***") == 4

    ws = Workspace(proj, LocalCodeConfig())
    ws.write_text("src/app.py", "KEY = 'sk-secretkey123456'\n", confirm_callback=lambda _: True)
    ws.delete_file("src/app.py", confirm_callback=lambda _: True)
    append_audit_event(
        proj,
        "docker_start",
        container="localcode-demo-1",
        token="raw-session-token-xyz",
    )

    events = read_audit_events(proj)
    kinds = [e["event"] for e in events]
    assert kinds == ["file_write", "file_delete", "docker_start"]
    assert all("timestamp" in e for e in events)
    assert events[-1]["token"] == "***REDACTED***"
    assert "raw-session-token-xyz" not in (proj / ".agent" / "audit.jsonl").read_text(encoding="utf-8")


# 6. Auto-snapshot before each run & one-click undo
def test_pre_run_snapshot_and_one_click_undo(tmp_path: Path) -> None:
    proj = tmp_path / "snap_proj"
    proj.mkdir()
    _init_git_repo(proj)

    spec_text = (
        "# Module: 01_greeter\n\n"
        "## Goal\nGreet.\n\n"
        "## Files\n- create: src/greeter.py\n- tests: tests/test_greeter.py\n\n"
        "## Allowed imports\n- (stdlib only)\n\n"
        "## Interfaces\n- `greet(name: str) -> str`\n\n"
        "## Depends on\n- (none)\n\n"
        "## Acceptance criteria\n- greets\n\n"
        "## Examples\n- `greet('Ada')` -> `'Hello, Ada'`\n- `greet('Bo')` -> `'Hello, Bo'`\n- `greet('')` -> `'Hello, '`\n"
    )
    (proj / ".agent" / "modules" / "01_greeter.md").write_text(spec_text, encoding="utf-8")

    # Unrelated dirty file blocks run when unconfirmed; confirmed dirty creates pre-run snapshot on agent/ branch
    (proj / "notes.txt").write_text("user draft\n", encoding="utf-8")
    spec = parse_module_spec_text(spec_text, module_id="01_greeter")

    class FakeClient:
        def chat(self, msgs, **_kwargs) -> str:
            u = "\n".join(m["content"] for m in msgs)
            if "TARGET FILE TO WRITE: src/greeter.py" in u:
                return "```python\ndef greet(name: str) -> str:\n    return f'Hello, {name}'\n```"
            return (
                "```python\n"
                "from greeter import greet\n\n"
                "def test_greet() -> None:\n"
                "    assert greet('Ada') == 'Hello, Ada'\n"
                "```"
            )

    with pytest.raises(DirtyWorkingTreeError):
        run_module(proj, spec, client=FakeClient(), app_config=LocalCodeConfig(), run_name="snap1")

    res = run_module(
        proj,
        spec,
        client=FakeClient(),
        app_config=LocalCodeConfig(),
        run_name="snap1",
        confirm_dirty=lambda _: True,
    )
    assert res["status"] == "passing"
    assert res["pre_run_commit"]
    assert current_branch(proj) == "agent/snap1"
    st = load_status(proj)["modules"]["01_greeter"]
    assert st["snapshot_commit"] == res["pre_run_commit"]
    assert (proj / "src" / "greeter.py").is_file()

    # One-click undo via API restores pre-run snapshot (removes generated files cleanly)
    app_inst = create_app(proj)
    client = TestClient(app_inst, base_url="http://127.0.0.1:8765")
    undo = client.post("/api/run/undo", json={"module_id": "01_greeter", "confirm": True})
    assert undo.status_code == 200
    assert undo.json()["restored_commit"] == res["pre_run_commit"]
    assert not (proj / "src" / "greeter.py").exists()
    assert (proj / "notes.txt").read_text(encoding="utf-8") == "user draft\n"


# 7. Supply chain lockfile audit
def test_supply_chain_audit_flags_unpinned_and_passes_when_locked() -> None:
    ws = safe_make_workspace(prefix="audit_supply_")
    try:
        (ws / "src" / "localcode").mkdir(parents=True)
        (ws / "src" / "localcode" / "app.py").write_text("import yaml\n", encoding="utf-8")
        (ws / "pyproject.toml").write_text(
            '[project]\nname = "demo"\ndependencies = ["pyyaml>=6.0"]\n',
            encoding="utf-8",
        )
        # Missing requirements.lock -> flagged
        bad_res = audit_supply_chain(ws, installed_packages={"pyyaml": "6.0.2"})
        assert bad_res.passed is False
        assert any("Missing Python hash lockfile" in f for f in bad_res.flags)

        # Valid requirements.lock with sha256 hash + Cargo.lock -> passes
        (ws / "requirements.lock").write_text(
            f"pyyaml==6.0.2 --hash=sha256:{'a' * 64}\n",
            encoding="utf-8",
        )
        good_res = audit_supply_chain(ws, installed_packages={"pyyaml": "6.0.2"})
        assert good_res.passed is True

        # Extra unpinned installed package -> flagged
        extra_res = audit_supply_chain(
            ws, installed_packages={"pyyaml": "6.0.2", "evilpkg": "1.0.0"}
        )
        assert extra_res.passed is False
        assert any("evilpkg" in f for f in extra_res.flags)
    finally:
        safe_rmtree(ws)


# 8. Scan built frontend and Rust config/sources for non-127.0.0.1 HTTP(S) URLs
def test_no_non_loopback_http_urls_in_frontend_or_rust_config() -> None:
    violations = scan_non_loopback_urls(REPO_ROOT)
    assert violations == [], f"Unexpected non-loopback URLs: {violations}"
