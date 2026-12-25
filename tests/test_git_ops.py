"""Tests for localcode.git_ops using an isolated scratch repo in tmp_path."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from localcode.git_ops import (
    DirtyWorkingTreeError,
    commit_module,
    current_branch,
    ensure_run_branch,
    get_head_commit,
    is_git_repo,
    rollback_to_commit,
)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return res.stdout.strip()


def _create_scratch_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "scratch_repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / ".gitignore").write_text(".agent/\n", encoding="utf-8")
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo


def test_ensure_run_branch_refuses_dirty_unless_confirmed(tmp_path: Path) -> None:
    repo = _create_scratch_repo(tmp_path)
    (repo / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")

    with pytest.raises(DirtyWorkingTreeError):
        ensure_run_branch(repo, "run-1")

    branch = ensure_run_branch(repo, "run-1", confirm_dirty=lambda _: True)
    assert branch == "agent/run-1"
    assert current_branch(repo) == "agent/run-1"


def test_branch_creation_commit_and_rollback_preserves_agent_dir(tmp_path: Path) -> None:
    repo = _create_scratch_repo(tmp_path)
    agent_log = repo / ".agent" / "logs" / "run.txt"
    agent_log.parent.mkdir(parents=True)
    agent_log.write_text("keep me\n", encoding="utf-8")

    branch = ensure_run_branch(repo, "2026-12-15")
    assert branch == "agent/2026-12-15"
    assert current_branch(repo) == "agent/2026-12-15"

    # Module 01 passes and is committed
    mod1 = repo / "src" / "user.py"
    mod1.parent.mkdir(parents=True)
    mod1.write_text("class User:\n    pass\n", encoding="utf-8")
    passing_sha = commit_module(repo, "01_user_model")
    assert passing_sha == get_head_commit(repo)
    assert _git(repo, "log", "-1", "--pretty=%s") == "agent: module 01_user_model"

    # Module 02 modifies tracked file and creates untracked file, then rolls back
    mod1.write_text("broken change\n", encoding="utf-8")
    bad_untracked = repo / "src" / "broken.py"
    bad_untracked.write_text("broken\n", encoding="utf-8")

    restored_sha = rollback_to_commit(repo, passing_sha)
    assert restored_sha == passing_sha
    assert mod1.read_text(encoding="utf-8") == "class User:\n    pass\n"
    assert not bad_untracked.exists()
    # Gitignored .agent/ must survive rollback
    assert agent_log.read_text(encoding="utf-8") == "keep me\n"

    # Switching back to existing run branch works
    _git(repo, "checkout", "-")
    assert ensure_run_branch(repo, "2026-12-15") == "agent/2026-12-15"


def test_rollback_never_runs_git_clean_on_master_or_main(tmp_path: Path) -> None:
    repo = _create_scratch_repo(tmp_path)
    _git(repo, "branch", "-M", "main")
    untracked = repo / "user_notes.txt"
    untracked.write_text("do not delete me\n", encoding="utf-8")

    # Modify tracked file to verify reset --hard still runs while git clean is skipped
    (repo / "README.md").write_text("dirty edit\n", encoding="utf-8")

    rollback_to_commit(repo, "HEAD", clean_untracked=True)
    assert (repo / "README.md").read_text(encoding="utf-8") == "init\n"
    assert untracked.exists()
    assert untracked.read_text(encoding="utf-8") == "do not delete me\n"


def test_is_git_repo_ignores_parent_repo(tmp_path: Path) -> None:
    parent = _create_scratch_repo(tmp_path)
    nested_non_repo = parent / "subworkspace"
    nested_non_repo.mkdir()
    assert is_git_repo(parent) is True
    assert is_git_repo(nested_non_repo) is False

