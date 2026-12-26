"""Tests for Phase 13.0 LanguageAdapter interface and PythonAdapter."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.adapters import (
    LanguageAdapter,
    PythonAdapter,
    detect_project_language,
    get_adapter,
    list_adapters,
)
from localcode.config import LocalCodeConfig
from localcode.llm.prompts import (
    CODER_SYSTEM_PROMPT,
    FIXER_ESCALATE_SYSTEM_PROMPT,
    FIXER_SYSTEM_PROMPT,
    TESTER_SYSTEM_PROMPT,
)
from localcode.workspace import init_project


def test_python_adapter_implements_protocol_and_registry() -> None:
    adapter = get_adapter("python")
    assert isinstance(adapter, LanguageAdapter)
    assert isinstance(adapter, PythonAdapter)
    assert adapter.name == "python"
    assert adapter.supported is True
    assert [a.name for a in list_adapters(supported_only=True)] == ["python"]

    with pytest.raises(ValueError, match="Unsupported language"):
        get_adapter("cobol")


def test_python_adapter_prompts_identical_to_existing_strings() -> None:
    prompts = get_adapter("python").get_prompts()
    assert prompts.coder_system == CODER_SYSTEM_PROMPT
    assert prompts.tester_system == TESTER_SYSTEM_PROMPT
    assert prompts.fixer_system == FIXER_SYSTEM_PROMPT
    assert prompts.fixer_escalate_system == FIXER_ESCALATE_SYSTEM_PROMPT


def test_python_adapter_detect_deps_dockerfiles_and_template(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "requirements.txt").write_text("pydantic>=2.0\n", encoding="utf-8")

    adapter = get_adapter("python")
    assert adapter.detect_project(tmp_path) is True
    assert detect_project_language(tmp_path) == "python"

    deps = adapter.parse_dependencies(tmp_path)
    assert [d.name for d in deps] == ["pydantic"]
    assert len(adapter.manifest_hash(tmp_path)) == 64

    base_df = adapter.generate_base_dockerfile()
    assert "FROM python:3.11-slim" in base_df
    assert "pytest" in base_df

    proj_df = adapter.generate_project_dockerfile(tmp_path)
    assert f"FROM {adapter.base_image_name}" in proj_df
    assert "COPY requirements.txt ." in proj_df
    assert 'LABEL localcode.project="' in proj_df

    tmpl = adapter.spec_template("01_demo")
    assert "Language: python" in tmpl
    assert "## Examples" in tmpl


def test_python_adapter_test_parsing_and_import_validation(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")

    adapter = get_adapter("python")
    cfg = LocalCodeConfig(language="python")

    idx_res = adapter.update_context_map(tmp_path)
    assert "src/calc.py" in idx_res.reparsed_files

    imp_ok = adapter.validate_imports("import math\n", tmp_path, cfg)
    assert imp_ok.valid is True

    imp_bad = adapter.validate_imports("import requests\n", tmp_path, cfg)
    assert imp_bad.valid is False

    res_pass = adapter.parse_test_results("1 passed", "", 0, tmp_path, cfg)
    assert res_pass.passed is True
    assert res_pass.category == "passed"

    res_fail = adapter.parse_test_results(
        "tests/test_calc.py:3: AssertionError\nE   assert 1 == 2\n",
        "",
        1,
        tmp_path,
        cfg,
    )
    assert res_fail.passed is False
    assert res_fail.category == "test_failure"
    assert res_fail.error_hash


def test_config_language_validation_and_ui_project_language(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from pydantic import ValidationError
    from localcode.ui import create_app

    cfg = LocalCodeConfig(language="Python")
    assert cfg.language == "python"
    with pytest.raises(ValidationError, match="Unsupported language"):
        LocalCodeConfig(language="brainfuck")

    init_project(tmp_path, add_gitignore=True)
    client = TestClient(create_app(tmp_path))
    data = client.get("/api/project").json()
    assert data["language"] == "python"
    assert data["supported_languages"] == ["python"]
    assert "Language: python" in data["spec_template"]

