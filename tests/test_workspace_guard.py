"""Tests for workspace confinement guards, Windows read-only .git cleanup, and Docker teardown."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from localcode.test_guard import (
    REPO_ROOT,
    TEST_WORKSPACES_ROOT,
    UnsafeWorkspacePathError,
    assert_inside_project_repo,
    cleanup_docker_artifacts,
    cleanup_stale_workspaces,
    safe_make_workspace,
    safe_rmtree,
)


def test_guard_refuses_creating_workspace_outside_project_folder() -> None:
    forbidden_bases = [
        Path("D:/"),
        Path("C:/"),
        Path(tempfile.gettempdir()),
        Path.home(),
        REPO_ROOT,
        REPO_ROOT / "src",
        REPO_ROOT / "tests",
    ]
    for bad_base in forbidden_bases:
        with pytest.raises(UnsafeWorkspacePathError):
            safe_make_workspace(prefix="must_fail_", base_dir=bad_base)


def test_guard_refuses_deleting_outside_test_workspaces(tmp_path: Path) -> None:
    # Even inside repo, src/tests/repo root itself must be refused by safe_rmtree
    for protected in (
        Path("D:/localcode_p5b_should_never_delete"),
        Path(tempfile.gettempdir()) / "localcode_outside_tmp",
        Path.home(),
        REPO_ROOT,
        REPO_ROOT / "src",
        TEST_WORKSPACES_ROOT,
    ):
        with pytest.raises(UnsafeWorkspacePathError):
            safe_rmtree(protected)

    # Confirm tmp_path used by pytest IS confined inside D:\Local Code Agent\.test_workspaces\
    assert assert_inside_project_repo(tmp_path, require_test_workspaces=True) == tmp_path.resolve()


def test_safe_workspace_and_readonly_git_cleanup() -> None:
    ws = safe_make_workspace(prefix="guard_git_test_")
    try:
        assert assert_inside_project_repo(ws, require_test_workspaces=True) == ws
        subprocess.run(["git", "init"], cwd=str(ws), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(ws), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(ws), check=True, capture_output=True)
        (ws / "sample.txt").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(ws), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(ws), check=True, capture_output=True)

        # Simulate Windows read-only .git object pack files that defeated plain shutil.rmtree
        ro_file = ws / ".git" / "objects" / "readonly_probe.bin"
        ro_file.parent.mkdir(parents=True, exist_ok=True)
        ro_file.write_bytes(b"pack")
        os.chmod(ro_file, stat.S_IREAD)
    finally:
        safe_rmtree(ws)

    assert not ws.exists()


def test_cleanup_stale_workspaces_removes_leftovers_and_preserves_pytest_basetemp() -> None:
    stale = safe_make_workspace(prefix="stale_crash_")
    marker_file = stale / "leftover.txt"
    marker_file.write_text("crashed run", encoding="utf-8")
    pytest_dir = TEST_WORKSPACES_ROOT / "pytest"

    removed = cleanup_stale_workspaces(skip_names=("pytest",), prefixes=("stale_crash_",))
    assert any(p.resolve() == stale.resolve() for p in removed)
    assert not stale.exists()
    assert pytest_dir.exists()


def test_cleanup_docker_artifacts_removes_only_localcode_prefixed_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs):
        calls.append(cmd)
        if cmd[:4] == ["docker", "ps", "-a", "--filter"]:
            if "ancestor=localcode-p5b-demo" in cmd:
                return SimpleNamespace(returncode=0, stdout="localcode-hang-demo\nunrelated-app\n")
            return SimpleNamespace(returncode=0, stdout="localcode-pids-demo\nunrelated-app\n")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr("localcode.test_guard.subprocess.run", fake_run)

    removed_containers, removed_images = cleanup_docker_artifacts(
        container_names=["localcode-hang-demo", "unrelated-user-container"],
        image_names=["localcode-p5b-demo", "python:3.12-slim"],
        container_prefixes=("localcode-pids-",),
    )

    assert set(removed_containers) == {"localcode-hang-demo", "localcode-pids-demo"}
    assert removed_images == ["localcode-p5b-demo"]
    rm_cmds = [c for c in calls if len(c) >= 2 and c[1] in {"rm", "rmi"}]
    assert all(c[3].startswith("localcode-") for c in rm_cmds)
