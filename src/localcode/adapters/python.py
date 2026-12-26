"""Python LanguageAdapter wrapping existing Python tooling without altering behavior."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from localcode.adapters.base import LanguagePrompts
from localcode.config import DEFAULT_EXCLUDE, LocalCodeConfig
from localcode.deps_parser import DeclaredDependency, parse_project_dependencies
from localcode.import_validator import ImportValidationResult, validate_python_imports
from localcode.llm.prompts import (
    CODER_SYSTEM_PROMPT,
    FIXER_ESCALATE_SYSTEM_PROMPT,
    FIXER_SYSTEM_PROMPT,
    TESTER_SYSTEM_PROMPT,
)
from localcode.symbol_indexer import IndexUpdateResult, index_python_file, update_context_map_incremental
from localcode.test_runner import (
    ErrorItem,
    TestResult,
    _classify_failure,
    _parse_junit_xml,
    _parse_stdout_errors,
    build_test_command,
    cap_output,
    compute_error_hash,
)
from localcode.workspace import resolve_in_jail

PYTHON_BASE_IMAGE = "localcode-base-python:3.11-slim"
_DOCKER_PROJECT_LABEL = "localcode.project"


class PythonAdapter:
    """Adapter #1: Python (pytest, AST symbol indexer, AST import validator)."""

    name: str = "python"
    display_name: str = "Python"
    supported: bool = True
    experimental: bool = False
    base_image_name: str = PYTHON_BASE_IMAGE
    source_extension: str = ".py"
    default_source_dirs: tuple[str, ...] = ("src",)
    default_test_dirs: tuple[str, ...] = ("tests",)

    def detect_project(self, project_root: Path) -> bool:
        root = project_root.resolve()
        if (root / "requirements.txt").is_file() or (root / "pyproject.toml").is_file():
            return True
        for sub in ("src", "tests"):
            sub_dir = root / sub
            if sub_dir.is_dir() and any(sub_dir.rglob("*.py")):
                return True
        return any(root.glob("*.py"))

    def parse_dependencies(self, project_root: Path) -> list[DeclaredDependency]:
        return parse_project_dependencies(project_root)

    def manifest_hash(self, project_root: Path) -> str:
        req_path = resolve_in_jail(project_root, "requirements.txt")
        if not req_path.is_file():
            return "none"
        return hashlib.sha256(req_path.read_bytes()).hexdigest()

    def generate_base_dockerfile(self) -> str:
        return (
            "FROM python:3.11-slim\n"
            'LABEL localcode.base="python"\n'
            "WORKDIR /app\n"
            "RUN pip install --no-cache-dir pytest\n"
        )

    def generate_project_dockerfile(self, project_root: Path) -> str:
        proj_label = re.sub(r"[^A-Za-z0-9._-]+", "-", project_root.resolve().name).strip("-") or "project"
        label_line = f'LABEL {_DOCKER_PROJECT_LABEL}="{proj_label}"\n'
        req_path = resolve_in_jail(project_root, "requirements.txt")
        if req_path.is_file():
            return (
                f"FROM {self.base_image_name}\n"
                f"{label_line}"
                "WORKDIR /app\n"
                "COPY requirements.txt .\n"
                "RUN pip install --no-cache-dir -r requirements.txt\n"
            )
        return (
            f"FROM {self.base_image_name}\n"
            f"{label_line}"
            "WORKDIR /app\n"
        )

    def build_test_command(
        self,
        config: LocalCodeConfig,
        project_root: Path,
        *,
        junit_xml_path: Path | None = None,
        container_name: str | None = None,
    ) -> list[str]:
        return build_test_command(
            config,
            project_root,
            junit_xml_path=junit_xml_path,
            container_name=container_name,
        )

    def parse_test_results(
        self,
        stdout: str,
        stderr: str,
        returncode: int,
        project_root: Path,
        config: LocalCodeConfig,
        *,
        junit_xml_path: Path | None = None,
        timed_out: bool = False,
        duration: float = 0.0,
    ) -> TestResult:
        root = project_root.resolve()
        combined = f"{stdout}\n{stderr}".strip()
        capped = cap_output(combined, config.output_cap_chars)
        if not timed_out and returncode == 0:
            return TestResult(
                passed=True,
                category="passed",
                errors=[],
                raw_tail=capped,
                duration=duration,
                error_hash="",
            )

        category = _classify_failure(
            combined,
            returncode or 1,
            root,
            config,
            timed_out=timed_out,
        )
        if timed_out:
            errors = [
                ErrorItem(
                    file="",
                    line=None,
                    message=f"Test command timed out after {config.timeout_seconds}s",
                )
            ]
        else:
            errors = _parse_junit_xml(junit_xml_path, root) if junit_xml_path is not None else []
            if not errors:
                errors = _parse_stdout_errors(combined, root)

        err_hash = compute_error_hash(category, errors, capped)
        return TestResult(
            passed=False,
            category=category,
            errors=errors,
            raw_tail=capped,
            duration=duration,
            error_hash=err_hash,
        )

    def index_file(
        self,
        file_path: Path,
        project_root: Path,
        *,
        source_dirs: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        return index_python_file(
            file_path,
            project_root,
            source_dirs=source_dirs if source_dirs is not None else self.default_source_dirs,
        )

    def update_context_map(
        self,
        project_root: Path,
        *,
        files: Sequence[Path | str] | None = None,
        source_dirs: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
    ) -> IndexUpdateResult:
        return update_context_map_incremental(
            project_root,
            files=files,
            source_dirs=source_dirs if source_dirs is not None else self.default_source_dirs,
            exclude=exclude if exclude is not None else DEFAULT_EXCLUDE,
        )

    def validate_imports(
        self,
        source: str,
        project_root: Path,
        config: LocalCodeConfig,
        *,
        allowed_imports: Sequence[str] = (),
        context_map: Mapping[str, Any] | None = None,
        target_rel_path: str | None = None,
    ) -> ImportValidationResult:
        return validate_python_imports(
            source,
            project_root,
            allowed_imports=allowed_imports,
            config=config,
            context_map=context_map,
            file_path=target_rel_path,
        )

    def get_prompts(self) -> LanguagePrompts:
        return LanguagePrompts(
            coder_system=CODER_SYSTEM_PROMPT,
            tester_system=TESTER_SYSTEM_PROMPT,
            fixer_system=FIXER_SYSTEM_PROMPT,
            fixer_escalate_system=FIXER_ESCALATE_SYSTEM_PROMPT,
        )

    def spec_template(self, module_id: str = "01_example") -> str:
        title = module_id.replace("_", " ").title()
        return (
            f"# Module: {title}\n"
            "Language: python\n"
            "## Goal\n"
            "One or two clear sentences describing what this module provides.\n"
            "## Files\n"
            "- create: src/app/example.py\n"
            "- tests: tests/test_example.py\n"
            "## Allowed imports\n"
            "- typing\n"
            "## Interfaces\n"
            "- def example_fn(value: str) -> str\n"
            "## Depends on\n"
            "- (none)\n"
            "## Acceptance criteria\n"
            "- example_fn strips surrounding whitespace and raises ValueError on blank input\n"
            "## Examples\n"
            '- example_fn("  hi  ") -> "hi"\n'
            '- example_fn("world") -> "world"\n'
            '- example_fn("   ") -> raises ValueError\n'
        )
