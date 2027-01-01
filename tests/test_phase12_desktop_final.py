"""Tests for Phase 12 ready-to-use desktop app features and performance constraints."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from localcode.audit_log import read_audit_events
from localcode.config import LocalCodeConfig
from localcode.git_ops import commit_module, current_branch, ensure_run_branch, get_head_commit
from localcode.sandbox import SandboxBuildResult
from localcode.supply_chain import REPO_ROOT, scan_non_loopback_urls
from localcode.ui import AI_DRAFT_WARNING, create_app
from localcode.workspace import init_project, update_module_status


def _setup_fake_desktop_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from localcode import ui as ui_mod

    fake_appdata = tmp_path / "fake_appdata"
    fake_appdata.mkdir()
    fake_repo = tmp_path / "fake_repo"
    fake_repo.mkdir()
    orig_protected = ui_mod._protected_system_dirs
    preserved = [(lbl, p) for lbl, p in orig_protected() if "appdata" not in lbl.lower()]
    preserved.append(("FakeAppData", fake_appdata.resolve()))
    monkeypatch.setattr(ui_mod, "_protected_system_dirs", lambda: preserved)
    monkeypatch.setattr(ui_mod, "_LOCALCODE_REPO_ROOT", fake_repo.resolve())
    return ui_mod


def test_new_project_creates_scaffold_with_docker_and_refuses_bad_parents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_fake_desktop_env(tmp_path, monkeypatch)
    parent = tmp_path / "D_Projects"
    parent.mkdir()

    token = "p12-newproj-tok"
    headers = {"X-Localcode-Token": token, "Origin": "http://127.0.0.1:8765"}
    app_inst = create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
    client = TestClient(app_inst, base_url="http://127.0.0.1:8765")

    # Requires confirmation
    assert (
        client.post(
            "/api/project/new",
            headers=headers,
            json={"parent_dir": str(parent), "name": "app1", "confirmed": False},
        ).status_code
        == 400
    )

    # Disallowed parent folders refused (drive root, Windows, AppData)
    for bad_parent in (Path("C:/"), Path("C:/Windows"), Path.home()):
        r_bad = client.post(
            "/api/project/new",
            headers=headers,
            json={"parent_dir": str(bad_parent), "name": "app1", "confirmed": True},
        )
        assert r_bad.status_code == 403

    # Rejects path traversal names
    assert (
        client.post(
            "/api/project/new",
            headers=headers,
            json={"parent_dir": str(parent), "name": "../escape", "confirmed": True},
        ).status_code
        == 400
    )

    # Valid new project succeeds
    res = client.post(
        "/api/project/new",
        headers=headers,
        json={"parent_dir": str(parent), "name": "my_app", "confirmed": True},
    )
    assert res.status_code == 200
    data = res.json()
    new_proj = parent / "my_app"
    assert Path(data["project_root"]).resolve() == new_proj.resolve()
    assert data["granted"] is True
    assert data["sandbox"] == "docker"
    assert (new_proj / ".git").is_dir()
    assert (new_proj / "src").is_dir()
    assert (new_proj / "tests").is_dir()
    assert (new_proj / "requirements.txt").is_file()
    cfg = yaml.safe_load((new_proj / ".agent" / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["sandbox"] == "docker"

    events = [e["event"] for e in read_audit_events(new_proj)]
    assert "project_create" in events and "grant" in events


def test_ready_check_build_sandbox_and_run_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ui_mod = _setup_fake_desktop_env(tmp_path, monkeypatch)
    from localcode import cli as cli_mod

    proj = tmp_path / "ready_proj"
    proj.mkdir()
    subprocess.run(["git", "init"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(proj), check=True, capture_output=True)
    init_project(proj, add_gitignore=True, default_sandbox="docker")
    (proj / ".agent" / "modules" / "01_m.md").write_text(
        "# Module: 01_m\n\n## Goal\nM\n\n## Files\n- create: src/m.py\n- tests: tests/test_m.py\n\n"
        "## Allowed imports\n- typing\n\n## Interfaces\n- def f() -> int\n\n## Depends on\n- (none)\n\n"
        "## Acceptance criteria\n- f returns 1\n\n## Examples\n- f() -> 1\n- f() -> 1\n- f() -> 1\n",
        encoding="utf-8",
    )

    built = False

    class FakeCliClient:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        def __enter__(self) -> FakeCliClient:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def check_health(self) -> dict[str, str]:
            return {"version": "0.40.19"}

        def has_model(self, _m: str) -> bool:
            return True

        def get_running_models(self) -> list[Any]:
            return []

    monkeypatch.setattr(cli_mod, "check_docker_daemon", lambda: (True, "Docker ok"))
    monkeypatch.setattr(cli_mod, "docker_image_exists", lambda _i: built)
    monkeypatch.setattr(ui_mod, "check_docker_daemon", lambda: (True, "Docker ok"))
    monkeypatch.setattr(ui_mod, "docker_image_exists", lambda _i: built)

    def fake_build(root_arg: Path, _cfg: LocalCodeConfig) -> SandboxBuildResult:
        nonlocal built
        built = True
        return SandboxBuildResult(
            image_name="localcode-ready_proj",
            dockerfile_path=root_arg / ".agent" / "sandbox" / "Dockerfile",
            requirements_hash="abc",
            hash_file_path=root_arg / ".agent" / "sandbox" / "requirements.sha256",
        )

    monkeypatch.setattr(ui_mod, "build_sandbox_image", fake_build)

    token = "p12-ready-tok"
    headers = {"X-Localcode-Token": token, "Origin": "http://127.0.0.1:8765"}
    app_inst = create_app(
        None,
        desktop_mode=True,
        auth_token=token,
        bound_port=8765,
        client_factory=FakeCliClient,
    )
    client = TestClient(app_inst, base_url="http://127.0.0.1:8765")
    client.post("/api/grant", headers=headers, json={"path": str(proj), "confirmed": True})

    # Before image build: ready_for_run is False, Run returns 400
    h1 = client.get("/api/health", headers=headers).json()
    assert h1["ready_for_run"] is False
    assert any("Build sandbox image" in m for m in h1["missing_requirements"])
    assert client.post("/api/run", headers=headers, json={"module_id": "01_m"}).status_code == 400

    # Build sandbox image -> ready_for_run turns True
    b_res = client.post("/api/sandbox/build", headers=headers)
    assert b_res.status_code == 200
    assert b_res.json()["built"] is True
    assert b_res.json()["health"]["ready_for_run"] is True


def test_chat_ask_mode_is_strictly_read_only_and_enforces_jail(tmp_path: Path) -> None:
    proj = tmp_path / "ask_proj"
    proj.mkdir()
    subprocess.run(["git", "init"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(proj), check=True, capture_output=True)
    init_project(proj, add_gitignore=True)
    (proj / "src").mkdir()
    (proj / "src" / "demo.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(proj), check=True, capture_output=True)

    seen_prompts: list[str] = []

    class FakeAskClient:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        def __enter__(self) -> FakeAskClient:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def chat(self, messages: list[dict[str, str]], **_kw: Any) -> str:
            seen_prompts.append("\n".join(m["content"] for m in messages))
            return "hello() returns 'hi'."

    app_inst = create_app(proj, client_factory=FakeAskClient)
    client = TestClient(app_inst, base_url="http://127.0.0.1:8765")

    # Jail enforcement on Ask file list
    bad = client.post(
        "/api/chat/ask",
        json={"question": "Read outside", "files": ["../secret.txt"]},
    )
    assert bad.status_code == 400

    res = client.post(
        "/api/chat/ask",
        json={
            "question": "What does hello return?",
            "files": ["src/demo.py"],
            "history": [{"role": "user", "content": "Hi"}],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["read_only"] is True
    assert "hello() returns 'hi'." in body["answer"]
    assert body["files_used"] == ["src/demo.py"]
    assert "def hello()" in seen_prompts[0]
    # Git tree stayed clean; Ask never creates/writes files or commits
    status_out = subprocess.run(["git", "status", "--porcelain"], cwd=str(proj), capture_output=True, text=True).stdout
    assert status_out.strip() == ""


def test_accept_changes_local_merge_safety_tag_and_undo(tmp_path: Path) -> None:
    proj = tmp_path / "merge_proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(proj), check=True, capture_output=True)
    init_project(proj, add_gitignore=True)
    (proj / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=str(proj), check=True, capture_output=True)
    base_sha = get_head_commit(proj)

    # Create agent/ branch and commit passing module output
    branch = ensure_run_branch(proj, "r1")
    assert branch == "agent/r1"
    (proj / "src").mkdir(exist_ok=True)
    (proj / "src" / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")
    commit_module(proj, "01_feature")
    update_module_status(proj, "01_feature", "passing", branch=branch)

    app_inst = create_app(proj)
    client = TestClient(app_inst, base_url="http://127.0.0.1:8765")

    prev = client.get("/api/merge/preview")
    assert prev.status_code == 200
    assert prev.json()["base_branch"] == "main"
    assert prev.json()["agent_branch"] == "agent/r1"
    assert "VALUE = 42" in prev.json()["diff"]

    # Requires explicit confirmation
    assert client.post("/api/merge", json={"confirm": False}).status_code == 400

    # Accept local merge creates pre-merge safety tag and merges into main
    merged = client.post("/api/merge", json={"confirm": True})
    assert merged.status_code == 200
    mdata = merged.json()
    assert mdata["base_branch"] == "main"
    assert mdata["safety_tag"].startswith("pre-merge-main-")
    assert current_branch(proj) == "main"
    assert (proj / "src" / "feature.py").read_text(encoding="utf-8") == "VALUE = 42\n"

    # Undo accepted merge restores main back to exact pre-merge commit
    undone = client.post(
        "/api/merge/undo",
        json={"safety_tag": mdata["safety_tag"], "base_branch": "main", "confirm": True},
    )
    assert undone.status_code == 200
    assert undone.json()["restored_commit"] == base_sha
    assert get_head_commit(proj) == base_sha
    assert not (proj / "src" / "feature.py").exists()


def test_welcome_performance_and_offline_static_constraints() -> None:
    html = (REPO_ROOT / "src" / "localcode" / "ui_static" / "index.html").read_text(encoding="utf-8")
    desktop_html = (REPO_ROOT / "desktop" / "frontend" / "index.html").read_text(encoding="utf-8")
    assert html == desktop_html
    assert "UNVERIFIED examples" in AI_DRAFT_WARNING
    assert "Welcome to LocalCode" in html
    assert "5. Start by clicking" in html

    js = (REPO_ROOT / "src" / "localcode" / "ui_static" / "app.js").read_text(encoding="utf-8")
    desktop_js = (REPO_ROOT / "desktop" / "frontend" / "app.js").read_text(encoding="utf-8")
    assert js == desktop_js

    # No polling faster than 1000ms
    intervals = [int(m.group(1)) for m in re.finditer(r"setInterval\([^,]+,\s*(\d+)\)", js)]
    assert intervals and all(ms >= 1000 for ms in intervals)
    assert scan_non_loopback_urls(REPO_ROOT) == []
