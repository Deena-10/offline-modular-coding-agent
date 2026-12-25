"""Git operations: branch per run, dirty-tree check, module commits, and rollback."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

_BRANCH_SAFE_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


class GitError(RuntimeError):
    """Raised when a git command fails or repository state is invalid."""


class DirtyWorkingTreeError(GitError):
    """Raised when starting a run on a dirty working tree without user confirmation."""


def _run_git(
    project_root: Path,
    args: Sequence[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    root = project_root.resolve()
    result = subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        raise GitError(f"git {' '.join(args)} failed: {detail}")
    return result


def is_git_repo(project_root: Path) -> bool:
    """Return True if project_root itself is a git repository root (never match an ancestor repo)."""
    root = project_root.resolve()
    res = _run_git(root, ["rev-parse", "--show-toplevel"], check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return False
    toplevel = Path(res.stdout.strip()).resolve()
    return os.path.normcase(str(toplevel)) == os.path.normcase(str(root))


def is_dirty(project_root: Path) -> bool:
    """Return True if the working tree has uncommitted or untracked non-ignored changes."""
    res = _run_git(project_root, ["status", "--porcelain"])
    return bool(res.stdout.strip())


def list_dirty_paths(project_root: Path) -> list[str]:
    """Return modified/untracked non-ignored status lines from git status --porcelain."""
    res = _run_git(project_root, ["status", "--porcelain"])
    return [line.rstrip() for line in res.stdout.splitlines() if line.strip()]


def commit_exists(project_root: Path, rev: str) -> bool:
    """Return True if rev resolves to a commit object in this repository."""
    res = _run_git(project_root, ["rev-parse", "--verify", f"{rev}^{{commit}}"], check=False)
    return res.returncode == 0


def resolve_commit(project_root: Path, rev: str) -> str:
    """Resolve a git revision (e.g. HEAD~1 or SHA) to its full commit SHA."""
    res = _run_git(project_root, ["rev-parse", "--verify", f"{rev}^{{commit}}"])
    return res.stdout.strip()


def is_ancestor(project_root: Path, ancestor: str, descendant: str = "HEAD") -> bool:
    """Return True if ancestor commit is an ancestor of descendant."""
    res = _run_git(project_root, ["merge-base", "--is-ancestor", ancestor, descendant], check=False)
    return res.returncode == 0


def get_git_diff(project_root: Path) -> str:
    """Return unified diff of working tree changes (staged + unstaged) inside repo."""
    if not is_git_repo(project_root):
        return ""
    unstaged = _run_git(project_root, ["diff", "--no-color"], check=False).stdout
    staged = _run_git(project_root, ["diff", "--cached", "--no-color"], check=False).stdout
    parts = [p.strip() for p in (staged, unstaged) if p.strip()]
    return "\n\n".join(parts)


def current_branch(project_root: Path) -> str:
    """Return the current branch name."""
    res = _run_git(project_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    return res.stdout.strip()


def get_head_commit(project_root: Path) -> str:
    """Return the current HEAD commit SHA."""
    res = _run_git(project_root, ["rev-parse", "HEAD"])
    return res.stdout.strip()


def has_git_remote(project_root: Path) -> bool:
    """Return True if at least one git remote is configured."""
    res = _run_git(project_root, ["remote"], check=False)
    return res.returncode == 0 and bool(res.stdout.strip())


def get_commit_count(project_root: Path) -> int:
    """Return the number of commits reachable from HEAD (0 if unborn or non-repo)."""
    res = _run_git(project_root, ["rev-list", "--count", "HEAD"], check=False)
    if res.returncode != 0:
        return 0
    try:
        return int(res.stdout.strip())
    except ValueError:
        return 0


def _normalize_run_branch(run_name: str) -> str:
    cleaned = run_name.strip()
    if not cleaned or ".." in cleaned or not _BRANCH_SAFE_RE.match(cleaned):
        raise GitError(f"Invalid run branch name: {run_name!r}")
    if cleaned.startswith("agent/"):
        return cleaned
    return f"agent/{cleaned}"


def ensure_run_branch(
    project_root: Path,
    run_name: str,
    *,
    confirm_dirty: Callable[[str], bool] | None = None,
) -> str:
    """Create or switch to agent/<run-name>, refusing dirty trees unless confirmed."""
    if not is_git_repo(project_root):
        raise GitError(f"Not a git repository: {project_root.resolve()}")

    if is_dirty(project_root):
        reason = "Git working tree has uncommitted changes."
        if confirm_dirty is None or not confirm_dirty(reason):
            raise DirtyWorkingTreeError(f"{reason} Commit/stash changes or confirm to proceed.")

    branch = _normalize_run_branch(run_name)
    exists = _run_git(
        project_root,
        ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        check=False,
    )
    if exists.returncode == 0:
        _run_git(project_root, ["checkout", branch])
    else:
        _run_git(project_root, ["checkout", "-b", branch])

    return branch


def commit_module(
    project_root: Path,
    module_id: str,
    *,
    paths: Sequence[Path | str] | None = None,
) -> str:
    """Stage changes and commit with message `agent: module <module_id>`."""
    if not module_id.strip():
        raise GitError("module_id must not be empty.")

    if paths:
        str_paths = [str(p) for p in paths]
        _run_git(project_root, ["add", "--", *str_paths])
    else:
        _run_git(project_root, ["add", "-A"])

    diff_check = _run_git(project_root, ["diff", "--cached", "--quiet"], check=False)
    if diff_check.returncode == 0:
        raise GitError(f"No staged changes to commit for module {module_id}.")

    _run_git(project_root, ["commit", "-m", f"agent: module {module_id}"])
    return get_head_commit(project_root)


def rollback_to_commit(
    project_root: Path,
    commit_sha: str | None = None,
    *,
    clean_untracked: bool = True,
) -> str:
    """Reset working tree to commit_sha (or HEAD); git clean only runs on agent/* branches."""
    branch = current_branch(project_root)
    target = commit_sha.strip() if commit_sha else "HEAD"
    _run_git(project_root, ["reset", "--hard", target])
    if clean_untracked and branch.startswith("agent/") and branch not in {"master", "main"}:
        # -fd removes untracked non-ignored files without touching .gitignore'd .agent/
        _run_git(project_root, ["clean", "-fd"])
    return get_head_commit(project_root)
