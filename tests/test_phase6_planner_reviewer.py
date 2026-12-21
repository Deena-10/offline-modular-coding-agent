"""Tests for Phase 6 Planner, plan validator, human approval, and optional Reviewer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from localcode.cli import app
from localcode.config import LocalCodeConfig
from localcode.git_ops import DirtyWorkingTreeError
from localcode.graph.workflow import run_module
from localcode.llm.schemas import FeaturePlan, PlannedModule, PlannedModuleFile
from localcode.planner import (
    PlanValidationError,
    plan_feature,
    render_module_spec_markdown,
    validate_feature_plan,
    write_approved_plan,
)
from localcode.workspace import init_project, parse_module_spec


class FakeStructuredClient:
    """Fake LLM client recording temperature/schema options and returning scripted replies."""

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def __enter__(self) -> FakeStructuredClient:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        format_schema: dict[str, Any] | str | None = None,
        log_path: Path | None = None,
    ) -> str:
        self.calls.append(
            {
                "messages": messages,
                "temperature": temperature,
                "num_ctx": num_ctx,
                "num_predict": num_predict,
                "format_schema": format_schema,
            }
        )
        return self._replies.pop(0)


def _valid_module(
    mod_id: str = "01_calc",
    *,
    files: list[PlannedModuleFile] | None = None,
    allowed_imports: list[str] | None = None,
    depends_on: list[str] | None = None,
) -> PlannedModule:
    return PlannedModule(
        id=mod_id,
        name="Calc",
        goal="Compute simple arithmetic.",
        files=files
        or [
            PlannedModuleFile(action="create", path="src/app/calc.py"),
            PlannedModuleFile(action="tests", path="tests/test_calc.py"),
        ],
        allowed_imports=allowed_imports if allowed_imports is not None else ["math"],
        interfaces=["def add(a: int, b: int) -> int"],
        depends_on=depends_on or [],
        acceptance_criteria=["add returns integer sum"],
        examples=["add(1, 2) -> 3", "add(0, 0) -> 0", "add(-1, 1) -> 0"],
    )


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(repo), check=True, capture_output=True)
    init_project(repo, add_gitignore=True)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)


def test_validate_feature_plan_enforces_files_jail_imports_and_acyclic(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    (tmp_path / "requirements.txt").write_text("pydantic>=2.7\n", encoding="utf-8")

    # 1. Valid multi-module plan with cross-module import & declared dep
    good_plan = FeaturePlan(
        modules=[
            _valid_module("01_calc", allowed_imports=["math", "pydantic"]),
            _valid_module(
                "02_service",
                files=[
                    PlannedModuleFile(action="create", path="src/app/service.py"),
                    PlannedModuleFile(action="tests", path="tests/test_service.py"),
                ],
                allowed_imports=["app.calc"],
                depends_on=["01_calc"],
            ),
        ]
    )
    assert validate_feature_plan(good_plan, tmp_path).valid is True

    # 2. >3 production files rejected
    too_many = FeaturePlan(
        modules=[
            _valid_module(
                "01_big",
                files=[
                    PlannedModuleFile(action="create", path="src/app/a.py"),
                    PlannedModuleFile(action="create", path="src/app/b.py"),
                    PlannedModuleFile(action="create", path="src/app/c.py"),
                    PlannedModuleFile(action="create", path="src/app/d.py"),
                    PlannedModuleFile(action="tests", path="tests/test_big.py"),
                ],
            )
        ]
    )
    res_big = validate_feature_plan(too_many, tmp_path)
    assert res_big.valid is False
    assert any("1 to 3 production files" in e for e in res_big.errors)

    # 3. Path outside jail rejected
    outside = FeaturePlan(
        modules=[
            _valid_module(
                "01_escape",
                files=[
                    PlannedModuleFile(action="create", path="../evil.py"),
                    PlannedModuleFile(action="tests", path="tests/test_evil.py"),
                ],
            )
        ]
    )
    res_out = validate_feature_plan(outside, tmp_path)
    assert res_out.valid is False
    assert any("escapes project root" in e for e in res_out.errors)

    # 4. Undeclared import fails fast naming missing package
    undeclared = FeaturePlan(
        modules=[_valid_module("01_http", allowed_imports=["requests"])]
    )
    res_imp = validate_feature_plan(undeclared, tmp_path)
    assert res_imp.valid is False
    assert "requests" in res_imp.missing_dependencies

    # 5. Cyclic dependencies rejected
    cyclic = FeaturePlan(
        modules=[
            _valid_module("01_a", depends_on=["02_b"]),
            _valid_module(
                "02_b",
                files=[
                    PlannedModuleFile(action="create", path="src/app/b.py"),
                    PlannedModuleFile(action="tests", path="tests/test_b.py"),
                ],
                depends_on=["01_a"],
            ),
        ]
    )
    res_cyc = validate_feature_plan(cyclic, tmp_path)
    assert res_cyc.valid is False
    assert any("Cyclic dependency" in e for e in res_cyc.errors)

    # 6. Embedded newlines / '## ' inside example items stay parseable after rendering
    multiline_mod = _valid_module("01_md")
    multiline_mod = multiline_mod.model_copy(
        update={
            "examples": [
                "parse('# Title\\n## Sub') -> ['Title', 'Sub']".replace("\\n", "\n"),
                "parse('# Only') -> ['Only']",
                "parse('') -> []",
            ]
        }
    )
    ml_plan = FeaturePlan(modules=[multiline_mod])
    assert validate_feature_plan(ml_plan, tmp_path).valid is True
    rendered = render_module_spec_markdown(multiline_mod)
    from localcode.workspace import parse_module_spec_text

    parsed_ml = parse_module_spec_text(rendered, module_id="01_md")
    assert len(parsed_ml.examples) == 3


def test_planner_retries_validation_error_at_temp_0_and_fails_fast_on_missing_dep(tmp_path: Path) -> None:
    _init_git(tmp_path)
    cfg = LocalCodeConfig(num_ctx=6144)

    bad_too_many = FeaturePlan(
        modules=[
            _valid_module(
                "01_big",
                files=[
                    PlannedModuleFile(action="create", path="src/app/a.py"),
                    PlannedModuleFile(action="create", path="src/app/b.py"),
                    PlannedModuleFile(action="create", path="src/app/c.py"),
                    PlannedModuleFile(action="create", path="src/app/d.py"),
                    PlannedModuleFile(action="tests", path="tests/test_a.py"),
                ],
            )
        ]
    ).model_dump_json()
    good_json = FeaturePlan(modules=[_valid_module("01_calc")]).model_dump_json()

    client = FakeStructuredClient([bad_too_many, good_json])
    plan = plan_feature(tmp_path, "build calculator", client=client, app_config=cfg)
    assert len(client.calls) == 2
    assert all(c["temperature"] == 0.0 for c in client.calls)
    assert "1 to 3 production files" in client.calls[1]["messages"][-1]["content"]
    assert plan.modules[0].id == "01_calc"

    # Missing dependency fails fast on first attempt (no retries) listing missing package
    missing_json = FeaturePlan(
        modules=[_valid_module("01_api", allowed_imports=["httpx"])]
    ).model_dump_json()
    client_missing = FakeStructuredClient([missing_json])
    with pytest.raises(PlanValidationError) as exc_info:
        plan_feature(tmp_path, "fetch api", client=client_missing, app_config=cfg)
    assert "httpx" in exc_info.value.missing_dependencies
    assert len(client_missing.calls) == 1


def test_cli_plan_refuses_dirty_and_only_writes_after_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_git(tmp_path)
    valid_json = FeaturePlan(modules=[_valid_module("01_calc")]).model_dump_json()
    from localcode import cli as cli_mod

    monkeypatch.setattr(cli_mod, "OllamaClient", lambda *_a, **_kw: FakeStructuredClient([valid_json]))
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    # Dirty working tree refused unless confirmed
    (tmp_path / "dirty.txt").write_text("uncommitted", encoding="utf-8")
    dirty_res = runner.invoke(app, ["plan", "build calculator"], input="n\n")
    assert dirty_res.exit_code == 1
    assert not list((tmp_path / ".agent" / "modules").glob("*.md"))

    # Declining plan approval writes zero draft specs
    reject_res = runner.invoke(app, ["plan", "build calculator", "--yes-dirty"], input="n\n")
    assert reject_res.exit_code == 1
    assert not list((tmp_path / ".agent" / "modules").glob("*.md"))

    # Approving writes .agent/modules/01_calc.md cleanly parseable by parse_module_spec
    monkeypatch.setattr(cli_mod, "OllamaClient", lambda *_a, **_kw: FakeStructuredClient([valid_json]))
    approve_res = runner.invoke(app, ["plan", "build calculator", "--yes-dirty"], input="y\n")
    assert approve_res.exit_code == 0
    written_spec = tmp_path / ".agent" / "modules" / "01_calc.md"
    assert written_spec.is_file()
    parsed = parse_module_spec(written_spec)
    assert parsed.module_id == "01_calc"
    assert len(parsed.examples) == 3

    # FakeOllamaClient needs __enter__/__exit__? Verify! Note: CliRunner test works when FakeStructuredClient has context manager!


def test_reviewer_runs_once_when_enabled_and_triggers_at_most_one_fix_pass(tmp_path: Path) -> None:
    _init_git(tmp_path)
    mod = _valid_module("01_calc")
    write_approved_plan(tmp_path, FeaturePlan(modules=[mod]))
    spec = parse_module_spec(tmp_path / ".agent" / "modules" / "01_calc.md")

    reviewer_calls = 0

    def run_with_review(*, reviewer_enabled: bool, approve_first: bool, fix_breaks_tests: bool = False) -> dict[str, Any]:
        nonlocal reviewer_calls
        reviewer_calls = 0

        class LoopClient:
            def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
                nonlocal reviewer_calls
                sys_p = messages[0]["content"]
                usr_p = messages[1]["content"]
                if "Check ONLY whether the code implements every ACCEPTANCE CRITERION" in sys_p:
                    reviewer_calls += 1
                    assert kwargs["temperature"] == 0.0
                    if approve_first:
                        return json.dumps({"approved": True, "missing_requirements": [], "patch_instructions": ""})
                    return json.dumps(
                        {
                            "approved": False,
                            "missing_requirements": ["Handle negative inputs cleanly"],
                            "patch_instructions": "Ensure add handles negative numbers and adds docstring.",
                        }
                    )
                if "TARGET FILE TO WRITE: src/app/calc.py" in usr_p:
                    return "```python\ndef add(a: int, b: int) -> int:\n    return a + b\n```"
                if "TARGET TEST FILE: tests/test_calc.py" in usr_p:
                    return (
                        "```python\nfrom app.calc import add\n\n"
                        "def test_add() -> None:\n    assert add(1, 2) == 3\n```"
                    )
                # Fixer triggered by reviewer
                if fix_breaks_tests:
                    return "```python\ndef add(a: int, b: int) -> int:\n    return a - b\n```"
                return "```python\ndef add(a: int, b: int) -> int:\n    '''Return integer sum.'''\n    return a + b\n```"

        cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=3, reviewer_enabled=reviewer_enabled)
        return run_module(tmp_path, spec, client=LoopClient(), app_config=cfg, run_name="rev-run")

    # 1. reviewer_enabled=False -> Reviewer never invoked
    res_off = run_with_review(reviewer_enabled=False, approve_first=True)
    assert res_off["status"] == "passing"
    assert reviewer_calls == 0

    # 2. reviewer_enabled=True, rejected once -> 1 fix pass -> tests re-run & pass -> review_done=True (never runs twice)
    res_fix = run_with_review(reviewer_enabled=True, approve_first=False, fix_breaks_tests=False)
    assert res_fix["status"] == "passing"
    assert reviewer_calls == 1
    assert "Return integer sum." in (tmp_path / "src" / "app" / "calc.py").read_text(encoding="utf-8")

    # 3. Tests remain the source of truth: if reviewer's fix breaks tests, module fails
    res_broken = run_with_review(reviewer_enabled=True, approve_first=False, fix_breaks_tests=True)
    assert res_broken["status"] == "failed"
    assert reviewer_calls == 1
