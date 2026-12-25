"""Pytest session configuration keeping all temporary workspaces inside D:\\Local Code Agent\\.test_workspaces\\."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.test_guard import (
    REPO_ROOT,
    TEST_WORKSPACES_ROOT,
    assert_inside_project_repo,
    cleanup_stale_workspaces,
    safe_rmtree,
)


def pytest_configure(config: pytest.Config) -> None:
    """Validate --basetemp is inside .test_workspaces and remove stale folders from crashed runs."""
    TEST_WORKSPACES_ROOT.mkdir(parents=True, exist_ok=True)
    # Remove any non-pytest stale workspace directories left over from crashed runs or benchmarks
    cleanup_stale_workspaces(skip_names=("pytest",))

    default_basetemp = TEST_WORKSPACES_ROOT / "pytest"
    raw_basetemp = getattr(config.option, "basetemp", None)
    if raw_basetemp:
        validated = assert_inside_project_repo(
            Path(raw_basetemp),
            repo_root=REPO_ROOT,
            require_test_workspaces=True,
        )
        # Clear Windows read-only .git files in prior basetemp before pytest recreates it
        if validated.exists():
            safe_rmtree(validated, repo_root=REPO_ROOT)
    else:
        config.option.basetemp = str(default_basetemp)
        if default_basetemp.exists():
            safe_rmtree(default_basetemp, repo_root=REPO_ROOT)


def pytest_unconfigure(config: pytest.Config) -> None:
    """Clean up pytest basetemp and temporary workspaces on exit, even after test failures."""
    raw_basetemp = getattr(config.option, "basetemp", None)
    if raw_basetemp:
        target = Path(raw_basetemp)
        try:
            validated = assert_inside_project_repo(
                target,
                repo_root=REPO_ROOT,
                require_test_workspaces=True,
            )
            if validated.exists():
                safe_rmtree(validated, repo_root=REPO_ROOT)
        except Exception:
            pass
    cleanup_stale_workspaces(skip_names=())
