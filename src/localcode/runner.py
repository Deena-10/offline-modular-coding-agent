"""Multi-module orchestration, resume from status.json, and reset operations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from localcode.config import LocalCodeConfig, load_config
from localcode.git_ops import (
    GitError,
    commit_exists,
    current_branch,
    ensure_run_branch,
    get_head_commit,
    is_ancestor,
    is_git_repo,
    list_dirty_paths,
    resolve_commit,
    rollback_to_commit,
)
from localcode.graph.workflow import run_module
from localcode.symbol_indexer import update_context_map
from localcode.workspace import (
    ModuleSpec,
    ModuleSpecError,
    _resolve_dep_id,
    discover_module_specs,
    find_module_spec,
    load_status,
    order_module_specs,
    parse_module_spec,
    update_module_status,
)


@dataclass(frozen=True)
class ModuleRunOutcome:
    """Result record for one module in a multi-module run."""

    module_id: str
    status: str  # "passing" | "failed" | "needs_user" | "blocked"
    skipped: bool = False
    retry_count: int = 0
    blocked_by: str = ""
    report: str = ""
    branch_name: str = ""
    commit_sha: str = ""
    log_dir: str = ""


@dataclass(frozen=True)
class MultiRunResult:
    """Aggregate result of running all pending modules in order."""

    run_name: str
    branch_name: str
    outcomes: list[ModuleRunOutcome] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(o.status == "passing" for o in self.outcomes)


@dataclass(frozen=True)
class ResetResult:
    """Outcome of a localcode reset <module> operation."""

    module_id: str
    confirmed: bool
    branch: str
    target_commit: str
    restored_commit: str = ""
    reset_modules: list[str] = field(default_factory=list)
    dirty_paths: list[str] = field(default_factory=list)


def prepare_run_branch(
    project_root: Path,
    run_name: str | None = None,
    *,
    confirm_dirty: Callable[[str], bool] | None = None,
) -> tuple[str, str]:
    """Resolve or create the agent/<run-name> branch, reusing an active agent/ branch on resume."""
    root = project_root.resolve()
    effective_run = run_name or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    if not is_git_repo(root):
        return "", effective_run

    cur = current_branch(root)
    requested_branch = run_name if (run_name and run_name.startswith("agent/")) else (f"agent/{run_name}" if run_name else None)
    if cur.startswith("agent/") and (requested_branch is None or cur == requested_branch):
        if run_name is None:
            effective_run = cur[len("agent/") :]
        return cur, effective_run

    branch = ensure_run_branch(root, effective_run, confirm_dirty=confirm_dirty)
    return branch, effective_run


def ensure_pending_statuses(project_root: Path, specs: list[ModuleSpec]) -> dict[str, Any]:
    """Seed missing modules in status.json as 'pending' without overwriting existing entries."""
    root = project_root.resolve()
    data = load_status(root)
    modules = data.get("modules", {})
    for spec in specs:
        if spec.module_id not in modules:
            update_module_status(
                root,
                spec.module_id,
                "pending",
                last_error="",
                retry_count=0,
                files=[pf.path for pf in spec.production_files],
            )
    return load_status(root)


def check_dependencies_passing(
    project_root: Path,
    spec: ModuleSpec,
    valid_ids: set[str],
) -> tuple[bool, str, str]:
    """Return (ok, blocking_dep_id, clear_reason) for spec.depends_on."""
    if not spec.depends_on:
        return True, "", ""

    status_modules = load_status(project_root).get("modules", {})
    for raw_dep in spec.depends_on:
        dep_id = _resolve_dep_id(raw_dep, valid_ids)
        dep_entry = status_modules.get(dep_id)
        dep_status = dep_entry.get("status", "pending") if isinstance(dep_entry, dict) else "missing"
        if dep_status != "passing":
            return (
                False,
                dep_id,
                f"Blocked: dependency '{dep_id}' is not passing (status: {dep_status}).",
            )
    return True, "", ""


def run_all_modules(
    project_root: Path,
    *,
    client: Any,
    app_config: LocalCodeConfig,
    run_name: str | None = None,
    confirm_callback: Callable[[str], bool] | None = None,
    confirm_dirty: Callable[[str], bool] | None = None,
    event_callback: Callable[[str], None] | None = None,
) -> MultiRunResult:
    """Run all non-passing modules 01_*..NN_* in dependency order, supporting resume."""
    root = project_root.resolve()
    discovered = discover_module_specs(root)
    if not discovered:
        raise ModuleSpecError(f"No module specs found in {root / '.agent' / 'modules'}")

    ordered_specs = order_module_specs([spec for _, spec in discovered])
    valid_ids = {s.module_id for s in ordered_specs}

    ensure_pending_statuses(root, ordered_specs)
    branch_name, effective_run = prepare_run_branch(
        root, run_name, confirm_dirty=confirm_dirty
    )

    outcomes: list[ModuleRunOutcome] = []
    for spec in ordered_specs:
        current_status_data = load_status(root)
        existing_entry = current_status_data.get("modules", {}).get(spec.module_id, {})
        existing_status = (
            existing_entry.get("status", "pending")
            if isinstance(existing_entry, dict)
            else "pending"
        )

        if existing_status == "passing":
            msg = f"Skipping {spec.module_id} (already passing)."
            if event_callback:
                event_callback(msg)
            outcomes.append(
                ModuleRunOutcome(
                    module_id=spec.module_id,
                    status="passing",
                    skipped=True,
                    retry_count=int(existing_entry.get("retry_count", 0)),
                    report=msg,
                    branch_name=str(existing_entry.get("branch", branch_name)),
                    commit_sha=str(existing_entry.get("commit", "")),
                )
            )
            continue

        deps_ok, blocking_dep, block_reason = check_dependencies_passing(root, spec, valid_ids)
        if not deps_ok:
            update_module_status(
                root,
                spec.module_id,
                "blocked",
                last_error=block_reason,
                retry_count=0,
                branch=branch_name or None,
                files=[pf.path for pf in spec.production_files],
            )
            if event_callback:
                event_callback(f"{spec.module_id}: {block_reason}")
            outcomes.append(
                ModuleRunOutcome(
                    module_id=spec.module_id,
                    status="blocked",
                    blocked_by=blocking_dep,
                    report=block_reason,
                    branch_name=branch_name,
                )
            )
            continue

        if event_callback:
            event_callback(f"Running module {spec.module_id}...")

        update_module_status(
            root,
            spec.module_id,
            "running",
            last_error="",
            retry_count=0,
            branch=branch_name or None,
            files=[pf.path for pf in spec.production_files],
        )

        final_state = run_module(
            root,
            spec,
            client=client,
            app_config=app_config,
            run_name=effective_run,
            confirm_callback=confirm_callback,
            confirm_dirty=confirm_dirty,
            ensure_branch=False,
            branch_name=branch_name,
        )
        outcomes.append(
            ModuleRunOutcome(
                module_id=spec.module_id,
                status=str(final_state["status"]),
                skipped=False,
                retry_count=int(final_state["retry_count"]),
                report=str(final_state.get("report", "")),
                branch_name=str(final_state.get("branch_name", branch_name)),
                commit_sha=str(final_state.get("commit_sha", "")),
                log_dir=str(final_state.get("log_dir", "")),
            )
        )

    return MultiRunResult(run_name=effective_run, branch_name=branch_name, outcomes=outcomes)


def _resolve_target_module_id(project_root: Path, module_name: str) -> str:
    try:
        spec_path = find_module_spec(project_root, module_name)
        return parse_module_spec(spec_path).module_id
    except ModuleSpecError:
        cleaned = module_name.strip().removesuffix(".md")
        status_modules = load_status(project_root).get("modules", {})
        if cleaned in status_modules:
            return cleaned
        matches = sorted(mid for mid in status_modules if mid.startswith(cleaned))
        if len(matches) == 1:
            return matches[0]
        raise


def _find_last_passing_commit(project_root: Path, module_id: str, status_data: dict[str, Any]) -> str:
    modules = status_data.get("modules", {})
    mod_entry = modules.get(module_id)
    if isinstance(mod_entry, dict) and mod_entry.get("status") == "passing":
        mod_commit = str(mod_entry.get("commit", "")).strip()
        if mod_commit and commit_exists(project_root, mod_commit):
            if commit_exists(project_root, f"{mod_commit}~1"):
                return resolve_commit(project_root, f"{mod_commit}~1")

    # Otherwise roll back to HEAD (or latest reachable passing commit recorded)
    return get_head_commit(project_root)


def reset_module(
    project_root: Path,
    module_name: str,
    *,
    confirm_callback: Callable[[str], bool] | None = None,
    app_config: LocalCodeConfig | None = None,
) -> ResetResult:
    """Roll back to the last passing commit on an agent/ branch and set module to pending."""
    root = project_root.resolve()
    if not is_git_repo(root):
        raise GitError(f"Not a git repository: {root}")

    branch = current_branch(root)
    if not branch.startswith("agent/"):
        raise GitError(
            f"Refusing reset on branch {branch!r}: `localcode reset` only runs on an agent/ branch."
        )

    module_id = _resolve_target_module_id(root, module_name)
    status_data = load_status(root)
    target_commit = _find_last_passing_commit(root, module_id, status_data)
    dirty = list_dirty_paths(root)

    short_sha = target_commit[:7]
    if dirty:
        preview = ", ".join(dirty[:5])
        if len(dirty) > 5:
            preview += f" (+{len(dirty) - 5} more)"
        prompt = (
            f"Reset '{module_id}' on {branch} to commit {short_sha}? "
            f"This will discard/delete uncommitted changes ({preview}) and set status to pending"
        )
    else:
        prompt = (
            f"Reset '{module_id}' on {branch} to commit {short_sha} "
            f"and set status to pending"
        )

    if confirm_callback is None or not confirm_callback(prompt):
        return ResetResult(
            module_id=module_id,
            confirmed=False,
            branch=branch,
            target_commit=target_commit,
            dirty_paths=dirty,
        )

    restored = rollback_to_commit(root, target_commit, clean_untracked=True)

    reset_ids = [module_id]
    update_module_status(
        root,
        module_id,
        "pending",
        last_error="",
        retry_count=0,
        branch=branch,
        clear_commit=True,
    )

    # If resetting rewound past any other passing module's commit, mark it pending too
    for other_id, entry in list(status_data.get("modules", {}).items()):
        if other_id == module_id or not isinstance(entry, dict):
            continue
        other_commit = str(entry.get("commit", "")).strip()
        if other_commit and commit_exists(root, other_commit):
            if not is_ancestor(root, other_commit, restored):
                update_module_status(
                    root,
                    other_id,
                    "pending",
                    last_error="",
                    retry_count=0,
                    branch=branch,
                    clear_commit=True,
                )
                reset_ids.append(other_id)

    cfg = app_config or load_config(root)
    update_context_map(
        root,
        source_dirs=cfg.source_dirs,
        exclude=cfg.exclude,
        prune_deleted=True,
    )

    return ResetResult(
        module_id=module_id,
        confirmed=True,
        branch=branch,
        target_commit=target_commit,
        restored_commit=restored,
        reset_modules=reset_ids,
        dirty_paths=dirty,
    )
