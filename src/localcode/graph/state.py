"""LangGraph AgentState definition."""

from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict):
    """Shared state passed through the LangGraph module-build pipeline."""

    project_root: str
    module_id: str
    module_spec: dict[str, Any]
    plan: dict[str, Any] | None
    files_written: list[str]
    current_file: str | None
    test_result: dict[str, Any] | None
    error_history: list[str]
    retry_count: int
    review_done: bool
    status: str  # running | passing | failed | needs_user
    report: str

    # Phase 5 internal workflow tracking
    run_name: str
    log_dir: str
    step_counter: int
    pending_prod_files: list[str]
    test_file: str
    written_signatures: dict[str, dict[str, Any]]
    fix_history: list[str]
    escalated: bool
    test_edit_count: int
    test_edited: bool
    last_failure_reason: str
    branch_name: str
    commit_sha: str
    pre_run_commit: str
