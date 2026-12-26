"""Language adapter protocol and shared data structures."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from localcode.config import LocalCodeConfig
from localcode.deps_parser import DeclaredDependency
from localcode.import_validator import ImportValidationResult
from localcode.symbol_indexer import IndexUpdateResult
from localcode.test_runner import TestResult


@dataclass(frozen=True)
class LanguagePrompts:
    """Role system prompts supplied by a language adapter."""

    coder_system: str
    tester_system: str
    fixer_system: str
    fixer_escalate_system: str


@runtime_checkable
class LanguageAdapter(Protocol):
    """Unified interface for language-specific project detection, sandbox, testing, indexing, and prompts."""

    name: str
    display_name: str
    supported: bool
    experimental: bool
    base_image_name: str
    source_extension: str
    default_source_dirs: tuple[str, ...]
    default_test_dirs: tuple[str, ...]

    def detect_project(self, project_root: Path) -> bool:
        """Return True if project_root appears to be a project for this language."""
        ...

    def parse_dependencies(self, project_root: Path) -> list[DeclaredDependency]:
        """Parse declared dependencies from the language's manifest files."""
        ...

    def manifest_hash(self, project_root: Path) -> str:
        """Return a stable SHA-256 hash of the dependency manifest (or 'none')."""
        ...

    def generate_base_dockerfile(self) -> str:
        """Return Dockerfile contents for the shared toolchain base image."""
        ...

    def generate_project_dockerfile(self, project_root: Path) -> str:
        """Return Dockerfile contents for the project layer built on top of base_image_name."""
        ...

    def build_test_command(
        self,
        config: LocalCodeConfig,
        project_root: Path,
        *,
        junit_xml_path: Path | None = None,
        container_name: str | None = None,
    ) -> list[str]:
        """Build the argument list (never shell=True) for running tests on host or in Docker."""
        ...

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
        """Parse raw test output/reports into structured TestResult with stable error hash."""
        ...

    def index_file(
        self,
        file_path: Path,
        project_root: Path,
        *,
        source_dirs: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Extract signatures from a single source file."""
        ...

    def update_context_map(
        self,
        project_root: Path,
        *,
        files: Sequence[Path | str] | None = None,
        source_dirs: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
    ) -> IndexUpdateResult:
        """Incrementally update .agent/context_map.json for changed source files."""
        ...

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
        """Validate imports/dependencies in generated source code."""
        ...

    def get_prompts(self) -> LanguagePrompts:
        """Return role system prompts for Coder, Tester, Fixer, and Fixer-Escalate."""
        ...

    def spec_template(self, module_id: str = "01_example") -> str:
        """Return a module spec markdown template for this language."""
        ...
