"""Git operations: branch per run, dirty-tree check, module commits, and rollback."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from localcode.audit_log import append_audit_event

_BRANCH_SAFE_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
BLOCKED_GIT_SUBCOMMANDS: frozenset[str] = frozenset(
    {"push", "fetch", "pull", "remote", "clone", "submodule", "ls-remote", "credential", "send-email"}
)


class GitError(RuntimeError):
    """Raised when a git command fails or repository state is invalid."""


class DirtyWorkingTreeError(GitError):
    """Raised when starting a run on a dirty working tree without user confirmation."""


def _extract_git_subcommand(args: Sequence[str]) -> str:
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "-c" and idx + 1 < len(args):
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok.strip().lower()
    return ""


def _run_git(
    project_root: Path,
    args: Sequence[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    subcmd = _extract_git_subcommand(args)
    if subcmd in BLOCKED_GIT_SUBCOMMANDS:
        raise GitError(
            f"Refused blocked git network/credential subcommand {subcmd!r}; localcode operates offline on local agent/ branches only."
        )

    root = project_root.resolve()
    env = os.environ.copy()
    env.pop("GIT_ASKPASS", None)
    env.pop("SSH_ASKPASS", None)
    env["GIT_TERMINAL_PROMPT"] = "0"

    result = subprocess.run(
        ["git", "-c", "credential.helper=", "-c", "push.default=nothing", *args],
        cwd=str(root),
        env=env,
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


def _is_runtime_cache_status_line(line: str) -> bool:
    """Return True if a git status --porcelain line refers only to Python/pytest cache dirs."""
    path_part = line[3:].strip().strip('"').replace("\\", "/")
    parts = [p for p in path_part.split("/") if p]
    return any(p in {"__pycache__", ".pytest_cache"} for p in parts) or path_part.endswith((".pyc", ".pyo"))


def is_dirty(project_root: Path) -> bool:
    """Return True if the working tree has uncommitted or untracked non-ignored, non-cache changes."""
    return bool(list_dirty_paths(project_root))


def list_dirty_paths(project_root: Path) -> list[str]:
    """Return modified/untracked non-ignored status lines from git status --porcelain."""
    res = _run_git(project_root, ["status", "--porcelain"])
    return [
        line.rstrip()
        for line in res.stdout.splitlines()
        if line.strip() and not _is_runtime_cache_status_line(line)
    ]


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
    """Return the current branch name (including unborn HEAD branches)."""
    res = _run_git(project_root, ["rev-parse", "--abbrev-ref", "HEAD"], check=False)
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    sym = _run_git(project_root, ["symbolic-ref", "--short", "HEAD"], check=False)
    if sym.returncode == 0 and sym.stdout.strip():
        return sym.stdout.strip()
    raise GitError(res.stderr.strip() or sym.stderr.strip() or "Unable to determine current branch.")


def get_head_commit(project_root: Path) -> str:
    """Return the current HEAD commit SHA."""
    res = _run_git(project_root, ["rev-parse", "HEAD"])
    return res.stdout.strip()


def has_git_remote(project_root: Path) -> bool:
    """Return True if at least one git remote is configured (without invoking git remote)."""
    res = _run_git(project_root, ["config", "--get-regexp", r"^remote\."], check=False)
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
    cur = current_branch(project_root)
    if cur and not cur.startswith("agent/") and (project_root.resolve() / ".agent").is_dir():
        from localcode.workspace import update_status_meta

        update_status_meta(project_root, base_branch=cur)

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


def _require_agent_branch(project_root: Path, action: str) -> str:
    branch = current_branch(project_root)
    if not branch.startswith("agent/"):
        raise GitError(
            f"Refused {action} on non-agent branch {branch!r}; agent commits may only run on local agent/* branches."
        )
    return branch


def create_pre_run_snapshot(
    project_root: Path,
    module_id: str,
    *,
    confirm_dirty: Callable[[str], bool] | None = None,
    auto_commit_dirty: bool = False,
) -> str:
    """Record or commit a pre-run snapshot on the active agent/ branch so one click can undo."""
    root = project_root.resolve()
    branch = _require_agent_branch(root, "pre-run snapshot")
    dirty_lines = list_dirty_paths(root)
    if dirty_lines:
        reason = "Git working tree has uncommitted changes before module run."
        if not auto_commit_dirty and (confirm_dirty is None or not confirm_dirty(reason)):
            raise DirtyWorkingTreeError(
                f"{reason} Commit/stash changes or confirm before snapshotting."
            )
        paths_to_stage = [
            line[3:].split(" -> ")[-1].strip().strip('"')
            for line in dirty_lines
        ]
        _run_git(root, ["add", "-A", "--", *paths_to_stage])
        diff_check = _run_git(root, ["diff", "--cached", "--quiet"], check=False)
        if diff_check.returncode != 0:
            _run_git(root, ["commit", "-m", f"agent: pre-run snapshot {module_id}"])
    sha = get_head_commit(root)
    append_audit_event(
        root,
        "snapshot",
        module_id=module_id,
        branch=branch,
        commit=sha,
    )
    return sha


def commit_module(
    project_root: Path,
    module_id: str,
    *,
    paths: Sequence[Path | str] | None = None,
) -> str:
    """Stage changes and commit with message `agent: module <module_id>` on agent/ branch only."""
    if not module_id.strip():
        raise GitError("module_id must not be empty.")
    _require_agent_branch(project_root, f"module commit ({module_id})")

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


def _branch_exists(project_root: Path, name: str) -> bool:
    res = _run_git(
        project_root,
        ["show-ref", "--verify", "--quiet", f"refs/heads/{name}"],
        check=False,
    )
    return res.returncode == 0


def _resolve_base_branch(project_root: Path, target_branch: str | None = None) -> str:
    if target_branch and target_branch.strip():
        candidate = target_branch.strip()
        if candidate.startswith("agent/"):
            raise GitError(f"Target merge branch must not be an agent/ branch ({candidate!r}).")
        if not _branch_exists(project_root, candidate):
            raise GitError(f"Base branch {candidate!r} does not exist locally.")
        return candidate

    from localcode.workspace import load_status

    recorded = str(load_status(project_root).get("base_branch", "")).strip()
    if recorded and not recorded.startswith("agent/") and _branch_exists(project_root, recorded):
        return recorded

    for fallback in ("main", "master"):
        if _branch_exists(project_root, fallback):
            return fallback

    raise GitError("Unable to determine local base branch (expected main/master or recorded base_branch).")


def preview_accept_diff(
    project_root: Path,
    *,
    target_branch: str | None = None,
) -> dict[str, Any]:
    """Return full local diff and commits from base_branch..agent_branch before merging."""
    root = project_root.resolve()
    if not is_git_repo(root):
        raise GitError(f"Not a git repository: {root}")
    agent_branch = _require_agent_branch(root, "merge preview")
    base = _resolve_base_branch(root, target_branch)
    dirty = list_dirty_paths(root)
    diff_res = _run_git(root, ["diff", "--no-color", f"{base}..{agent_branch}"], check=False)
    log_res = _run_git(root, ["log", "--oneline", f"{base}..{agent_branch}"], check=False)
    commits = [ln.strip() for ln in log_res.stdout.splitlines() if ln.strip()]
    return {
        "agent_branch": agent_branch,
        "base_branch": base,
        "dirty_paths": dirty,
        "commits": commits,
        "diff": diff_res.stdout,
    }


def accept_agent_branch(
    project_root: Path,
    *,
    target_branch: str | None = None,
) -> dict[str, Any]:
    """Create a local safety tag on base_branch and merge agent/ branch locally (never pushes)."""
    root = project_root.resolve()
    if not is_git_repo(root):
        raise GitError(f"Not a git repository: {root}")
    agent_branch = _require_agent_branch(root, "accept merge")
    dirty = list_dirty_paths(root)
    if dirty:
        raise DirtyWorkingTreeError(
            "Working tree has uncommitted changes; commit or undo them before accepting changes."
        )
    base = _resolve_base_branch(root, target_branch)
    base_commit = resolve_commit(root, f"refs/heads/{base}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    tag_name = f"pre-merge-{base.replace('/', '_')}-{stamp}"
    suffix = 1
    while _run_git(root, ["rev-parse", "--verify", "--quiet", f"refs/tags/{tag_name}"], check=False).returncode == 0:
        suffix += 1
        tag_name = f"pre-merge-{base.replace('/', '_')}-{stamp}-{suffix}"

    _run_git(root, ["tag", tag_name, base_commit])
    _run_git(root, ["checkout", base])
    try:
        _run_git(
            root,
            ["merge", "--no-ff", agent_branch, "-m", f"localcode: accept {agent_branch} into {base}"],
        )
    except GitError:
        _run_git(root, ["merge", "--abort"], check=False)
        _run_git(root, ["checkout", agent_branch], check=False)
        raise

    merged_commit = get_head_commit(root)
    undo_command = f"git checkout {base} && git reset --hard {tag_name}"
    append_audit_event(
        root,
        "merge",
        agent_branch=agent_branch,
        base_branch=base,
        safety_tag=tag_name,
        pre_merge_commit=base_commit,
        merged_commit=merged_commit,
    )
    return {
        "agent_branch": agent_branch,
        "base_branch": base,
        "safety_tag": tag_name,
        "pre_merge_commit": base_commit,
        "merged_commit": merged_commit,
        "undo_command": undo_command,
    }


def undo_accepted_merge(project_root: Path, safety_tag: str, *, base_branch: str | None = None) -> dict[str, Any]:
    """Restore base_branch back to its pre-merge safety tag (local only)."""
    root = project_root.resolve()
    tag = safety_tag.strip()
    if not tag.startswith("pre-merge-") or not _BRANCH_SAFE_RE.match(tag):
        raise GitError(f"Invalid pre-merge safety tag: {safety_tag!r}")
    if _run_git(root, ["rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"], check=False).returncode != 0:
        raise GitError(f"Safety tag {tag!r} not found.")

    base = _resolve_base_branch(root, base_branch)
    _run_git(root, ["checkout", base])
    _run_git(root, ["reset", "--hard", tag])
    restored = get_head_commit(root)
    append_audit_event(
        root,
        "rollback",
        mode="undo_merge",
        base_branch=base,
        safety_tag=tag,
        restored_commit=restored,
    )
    return {
        "base_branch": base,
        "safety_tag": tag,
        "restored_commit": restored,
    }
