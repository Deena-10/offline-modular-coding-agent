"""LangGraph StateGraph wiring and routing for Phase 5 module execution."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from localcode.config import LocalCodeConfig
from localcode.git_ops import current_branch, ensure_run_branch, is_git_repo
from localcode.graph.nodes import (
    coder_node,
    finalizer_node,
    fixer_node,
    load_context_node,
    reviewer_node,
    test_runner_node,
    tester_node,
)
from localcode.graph.state import AgentState
from localcode.workspace import ModuleSpec, Workspace, update_module_status


def route_after_coder(state: AgentState) -> str:
    """Route after writing one production file."""
    if state["status"] in {"needs_user", "failed"}:
        return "finalizer"
    if state.get("test_result") is not None:
        return "fixer"
    if state["pending_prod_files"]:
        return "coder"
    return "tester"


def route_after_tester(state: AgentState) -> str:
    """Route after generating the module's test file."""
    if state["status"] in {"needs_user", "failed"}:
        return "finalizer"
    if state.get("test_result") is not None:
        return "fixer"
    return "test_runner"


def route_after_test_runner(state: AgentState) -> str:
    """Route after pytest execution: review -> reviewer, pass -> finalizer, fail -> fixer."""
    if state["status"] == "review":
        return "reviewer"
    if state["status"] in {"passing", "needs_user", "failed"}:
        return "finalizer"
    return "fixer"


def route_after_reviewer(state: AgentState) -> str:
    """Route after optional Reviewer: approved -> finalizer, changes requested -> fixer."""
    if state["status"] in {"passing", "needs_user", "failed"}:
        return "finalizer"
    return "fixer"


def route_after_fixer(state: AgentState) -> str:
    """Route after a fix attempt: abort to finalizer on error/missing dep, else re-run tests."""
    if state["status"] in {"needs_user", "failed"}:
        return "finalizer"
    if state["pending_prod_files"]:
        return "coder"
    if not state.get("files_written") or state["test_file"] not in state["files_written"]:
        return "tester"
    return "test_runner"


def build_module_graph() -> Any:
    """Compile the Phase 5 LangGraph StateGraph (human spec as plan)."""
    graph = StateGraph(AgentState)
    graph.add_node("load_context", load_context_node)
    graph.add_node("coder", coder_node)
    graph.add_node("tester", tester_node)
    graph.add_node("test_runner", test_runner_node)
    graph.add_node("reviewer", reviewer_node)
    graph.add_node("fixer", fixer_node)
    graph.add_node("finalizer", finalizer_node)

    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "coder")
    graph.add_conditional_edges(
        "coder",
        route_after_coder,
        {
            "coder": "coder",
            "tester": "tester",
            "fixer": "fixer",
            "finalizer": "finalizer",
        },
    )
    graph.add_conditional_edges(
        "tester",
        route_after_tester,
        {
            "test_runner": "test_runner",
            "fixer": "fixer",
            "finalizer": "finalizer",
        },
    )
    graph.add_conditional_edges(
        "test_runner",
        route_after_test_runner,
        {
            "reviewer": "reviewer",
            "fixer": "fixer",
            "finalizer": "finalizer",
        },
    )
    graph.add_conditional_edges(
        "reviewer",
        route_after_reviewer,
        {
            "fixer": "fixer",
            "finalizer": "finalizer",
        },
    )
    graph.add_conditional_edges(
        "fixer",
        route_after_fixer,
        {
            "coder": "coder",
            "tester": "tester",
            "test_runner": "test_runner",
            "finalizer": "finalizer",
        },
    )
    graph.add_edge("finalizer", END)
    return graph.compile()


def run_module(
    project_root: Path,
    spec: ModuleSpec,
    *,
    client: Any,
    app_config: LocalCodeConfig,
    run_name: str | None = None,
    confirm_callback: Callable[[str], bool] | None = None,
    confirm_dirty: Callable[[str], bool] | None = None,
    ensure_branch: bool = True,
    branch_name: str | None = None,
) -> AgentState:
    """Execute one module end-to-end inside project_root."""
    from localcode.git_ops import create_pre_run_snapshot

    root = project_root.resolve()
    workspace = Workspace(root, app_config)
    effective_run = run_name or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    resolved_branch = branch_name or ""
    pre_run_commit = ""
    if is_git_repo(root):
        if ensure_branch:
            cur = current_branch(root)
            target_agent = run_name if (run_name and run_name.startswith("agent/")) else (f"agent/{run_name}" if run_name else None)
            if cur.startswith("agent/") and (target_agent is None or cur == target_agent):
                resolved_branch = cur
                if run_name is None:
                    effective_run = cur[len("agent/") :]
            else:
                resolved_branch = ensure_run_branch(root, effective_run, confirm_dirty=confirm_dirty)
        elif not resolved_branch:
            resolved_branch = current_branch(root)

        if resolved_branch.startswith("agent/"):
            pre_run_commit = create_pre_run_snapshot(
                root,
                spec.module_id,
                confirm_dirty=confirm_dirty,
                auto_commit_dirty=not ensure_branch,
            )
            update_module_status(
                root,
                spec.module_id,
                "running",
                branch=resolved_branch,
                snapshot_commit=pre_run_commit,
                files=[pf.path for pf in spec.production_files],
            )

    initial_state: AgentState = {
        "project_root": str(root),
        "module_id": spec.module_id,
        "module_spec": spec.model_dump(),
        "plan": None,
        "files_written": [],
        "current_file": None,
        "test_result": None,
        "error_history": [],
        "retry_count": 0,
        "review_done": False,
        "status": "running",
        "report": "",
        "run_name": effective_run,
        "log_dir": "",
        "step_counter": 0,
        "pending_prod_files": [],
        "test_file": "",
        "written_signatures": {},
        "fix_history": [],
        "escalated": False,
        "test_edit_count": 0,
        "test_edited": False,
        "last_failure_reason": "",
        "branch_name": resolved_branch,
        "commit_sha": "",
        "pre_run_commit": pre_run_commit,
    }

    compiled = build_module_graph()
    final_state: AgentState = compiled.invoke(
        initial_state,
        config={
            "configurable": {
                "client": client,
                "app_config": app_config,
                "workspace": workspace,
                "confirm_callback": confirm_callback,
            },
            "recursion_limit": 50,
        },
    )
    return final_state
