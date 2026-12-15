"""Tests for localcode.budget."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.budget import (
    PRIORITY_FILE_TREE,
    PRIORITY_IMPORTS_AND_DEPS,
    PRIORITY_MODULE_SPEC,
    PRIORITY_PROJECT_SPEC,
    PRIORITY_SIGNATURES,
    PRIORITY_STYLE_EXAMPLE,
    PRIORITY_SYSTEM,
    PRIORITY_TARGET_FILES,
    BudgetExceededError,
    ContextSection,
    build_file_tree,
    estimate_tokens,
    pack_context,
    prompt_budget_for_ctx,
)


def test_token_estimate_and_6144_budget() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("1234567") == 2
    assert prompt_budget_for_ctx(6144) == 4000
    assert prompt_budget_for_ctx(8192) <= 5600


def test_pack_context_trims_synthetic_large_context_by_priority_under_4000() -> None:
    # Build ~9000 tokens of synthetic content across all 8 priority levels
    sections = [
        ContextSection(
            priority=PRIORITY_PROJECT_SPEC,
            name="project_spec",
            content="\n".join(f"Rule {i}: keep modules small and clean." for i in range(120)),
        ),
        ContextSection(
            priority=PRIORITY_STYLE_EXAMPLE,
            name="style_example",
            content="\n".join(f"def helper_{i}() -> int: return {i}" for i in range(150)),
        ),
        ContextSection(
            priority=PRIORITY_FILE_TREE,
            name="file_tree",
            content="\n".join(f"src/pkg/mod_{i}.py" for i in range(200)),
        ),
        ContextSection(
            priority=PRIORITY_SIGNATURES,
            name="signatures",
            content="\n".join(f"def api_fn_{i}(x: int) -> str" for i in range(180)),
        ),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="deps",
            content="\n".join(f"pkg-{i}==1.0.{i}" for i in range(120)),
        ),
        ContextSection(
            priority=PRIORITY_TARGET_FILES,
            name="target_file",
            content="\n".join(f"line_{i} = {i}  # existing code line" for i in range(250)),
        ),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="module_spec",
            content="## Goal\nImplement user repository.\n" + "\n".join(f"- criterion {i}" for i in range(30)),
        ),
        ContextSection(
            priority=PRIORITY_SYSTEM,
            name="system_prompt",
            content="You are a coder. Output only valid Python code.",
            trimmable=False,
        ),
    ]

    budget = prompt_budget_for_ctx(6144)
    assert budget == 4000

    packed = pack_context(sections, max_tokens=budget)
    assert packed.total_tokens <= 4000
    assert estimate_tokens(packed.text) <= 4000

    # Highest priorities must remain intact while lowest priorities were dropped first
    remaining_names = [s.name for s in packed.sections]
    assert remaining_names[0] == "system_prompt"
    assert "module_spec" in remaining_names
    assert "project_spec" in packed.dropped_sections
    assert "style_example" in packed.dropped_sections
    assert "file_tree" in packed.dropped_sections


def test_pack_context_truncates_target_file_by_lines_before_dropping() -> None:
    sections = [
        ContextSection(
            priority=PRIORITY_SYSTEM,
            name="system",
            content="System rules.",
            trimmable=False,
        ),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="spec",
            content="Module spec.",
        ),
        ContextSection(
            priority=PRIORITY_TARGET_FILES,
            name="target",
            content="\n".join(f"def f_{i}(): return {i}" for i in range(400)),
        ),
    ]

    packed = pack_context(sections, max_tokens=300)
    assert packed.total_tokens <= 300
    assert "target" in packed.trimmed_sections
    assert "... [truncated]" in packed.text
    assert "def f_0()" in packed.text


def test_pack_context_raises_when_untrimmable_exceeds_budget() -> None:
    sections = [
        ContextSection(
            priority=PRIORITY_SYSTEM,
            name="system",
            content="x" * 2000,
            trimmable=False,
        )
    ]
    with pytest.raises(BudgetExceededError):
        pack_context(sections, max_tokens=100)


def test_build_file_tree_applies_exclusions_and_depth(tmp_path: Path) -> None:
    (tmp_path / "src" / "pkg" / "deep").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "deep" / "hidden_by_depth.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "main.py").write_text("", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.pyc").write_text("", encoding="utf-8")

    tree = build_file_tree(tmp_path, max_depth=2)
    assert "src/" in tree
    assert "main.py" in tree
    assert ".git" not in tree
    assert "__pycache__" not in tree
    assert "hidden_by_depth.py" not in tree
