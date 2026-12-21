"""Tests for module spec parsing in localcode.workspace."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.workspace import ModuleSpecError, find_module_spec, init_project, parse_module_spec


def test_parse_valid_module_spec(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    spec_path = tmp_path / ".agent" / "modules" / "01_user_model.md"
    spec_path.write_text(
        "# Module: User model\n"
        "## Goal\n"
        "Store and retrieve users.\n"
        "## Files\n"
        "- create: src/app/models/user.py\n"
        "- create: src/app/repositories/user_repo.py\n"
        "- tests: tests/test_user.py\n"
        "## Allowed imports\n"
        "- dataclasses, typing (stdlib)\n"
        "## Interfaces\n"
        "- class User(id: str, email: str)\n"
        "- def get_by_email(email: str) -> User | None\n"
        "## Depends on\n"
        "- (none)\n"
        "## Acceptance criteria\n"
        "- email must contain @\n"
        "- get_by_email returns None for unknown email\n"
        "## Examples\n"
        "- User(id='1', email='a@b.com') -> User('1', 'a@b.com')\n"
        "- User(id='2', email='bad') -> raises ValueError\n"
        "- get_by_email('missing@b.com') -> None\n",
        encoding="utf-8",
    )

    spec = parse_module_spec(spec_path)
    assert spec.module_id == "01_user_model"
    assert spec.title == "User model"
    assert len(spec.production_files) == 2
    assert len(spec.test_files) == 1
    assert spec.depends_on == []
    assert len(spec.acceptance_criteria) == 2
    assert len(spec.examples) == 3
    assert find_module_spec(tmp_path, "01") == spec_path


def test_parse_module_spec_rejects_missing_section(tmp_path: Path) -> None:
    spec_path = tmp_path / "01_bad.md"
    spec_path.write_text(
        "# Module: Bad\n"
        "## Goal\n"
        "Missing sections.\n"
        "## Files\n"
        "- create: src/a.py\n"
        "- tests: tests/test_a.py\n",
        encoding="utf-8",
    )
    with pytest.raises(ModuleSpecError, match="missing required section"):
        parse_module_spec(spec_path)


def test_parse_module_spec_rejects_too_many_production_files(tmp_path: Path) -> None:
    spec_path = tmp_path / "01_too_big.md"
    spec_path.write_text(
        "# Module: Too big\n"
        "## Goal\nDo too much.\n"
        "## Files\n"
        "- create: src/a.py\n"
        "- create: src/b.py\n"
        "- create: src/c.py\n"
        "- create: src/d.py\n"
        "- tests: tests/test_a.py\n"
        "## Allowed imports\n- typing\n"
        "## Interfaces\n- def f()\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- works\n"
        "## Examples\n- f() -> 1\n- f() -> 1\n- f() -> 1\n",
        encoding="utf-8",
    )
    with pytest.raises(ModuleSpecError, match="1-3 production files"):
        parse_module_spec(spec_path)


def test_parse_module_spec_requires_3_to_5_examples(tmp_path: Path) -> None:
    spec_path = tmp_path / "01_few_examples.md"
    spec_path.write_text(
        "# Module: Few examples\n"
        "## Goal\nCheck examples validation.\n"
        "## Files\n- create: src/a.py\n- tests: tests/test_a.py\n"
        "## Allowed imports\n- typing\n"
        "## Interfaces\n- def f() -> int\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- returns int\n"
        "## Examples\n- f() -> 1\n- f() -> 2\n",
        encoding="utf-8",
    )
    with pytest.raises(ModuleSpecError, match="3-5 items in ## Examples"):
        parse_module_spec(spec_path)


def test_all_benchmark_specs_parse_cleanly() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    specs = sorted((repo_root / "benchmark" / "specs").glob("*.md")) + sorted(
        (repo_root / "benchmark" / "specs_new").glob("*.md")
    )
    assert len(specs) == 15
    for spec_path in specs:
        parsed = parse_module_spec(spec_path)
        assert 3 <= len(parsed.examples) <= 5


def test_chained_benchmark_specs_parse_cleanly() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    chain_specs = sorted((repo_root / "benchmark" / "specs_chain").glob("*.md"))
    assert len(chain_specs) == 3
    parsed = [parse_module_spec(p) for p in chain_specs]
    assert parsed[0].depends_on == []
    assert "01_catalog_item" in parsed[1].depends_on
    assert "02_shopping_cart" in parsed[2].depends_on
    for item in parsed:
        assert 3 <= len(item.examples) <= 5
