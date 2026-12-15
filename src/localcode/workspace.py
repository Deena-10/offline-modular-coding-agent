"""Workspace path jail, .agent/ initialization, and safe file operations."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from localcode.config import DEFAULT_EXCLUDE, LocalCodeConfig

DEPENDENCY_MANIFESTS: frozenset[str] = frozenset(
    {"requirements.txt", "pyproject.toml", "pom.xml", "package.json"}
)

PROJECT_SPEC_TEMPLATE = """# Project Specification

## Stack
- Language: {language}
- Dependencies: {deps_summary}

## Architecture & Naming
- Keep modules small and focused (2-3 production files plus unit tests).
- Follow existing project naming and typing conventions.

## Testing Rules
- Test command: `{test_command}`
- Write deterministic unit tests covering every acceptance criterion.
"""


class PathJailError(ValueError):
    """Raised when a path attempts to escape project_root."""


class WriteConfirmationRequired(PermissionError):
    """Raised when a write, manifest edit, or delete requires user confirmation."""


@dataclass(frozen=True)
class InitResult:
    """Summary of what localcode init created or detected."""

    project_root: Path
    agent_dir: Path
    language: str
    dependency_files: list[str]
    created_files: list[Path]
    gitignore_updated: bool


def _ensure_no_escaping_symlink(root: Path, candidate: Path) -> None:
    """Reject any symlink along candidate (including broken symlinks) pointing outside root."""
    # Walk from root down through candidate's parts inside candidate
    current = Path(candidate.anchor) if candidate.is_absolute() else root
    parts = candidate.parts[1:] if candidate.is_absolute() else candidate.parts
    for part in parts:
        current = current / part
        if current.is_symlink():
            link_target = current.readlink()
            resolved_target = (
                link_target.resolve()
                if link_target.is_absolute()
                else (current.parent / link_target).resolve()
            )
            if not resolved_target.is_relative_to(root):
                raise PathJailError(
                    f"Symlink escapes project root: {current} -> {resolved_target}"
                )


def resolve_in_jail(project_root: Path, target: str | Path) -> Path:
    """Resolve target inside project_root, rejecting .., outside paths, and escaping symlinks."""
    root = project_root.resolve()
    raw = Path(target)

    if ".." in raw.parts:
        raise PathJailError(f"Path traversal '..' is forbidden: {target!r}")

    if raw.is_absolute():
        candidate = raw
    else:
        candidate = root / raw

    _ensure_no_escaping_symlink(root, candidate)
    resolved = candidate.resolve()

    if not resolved.is_relative_to(root):
        raise PathJailError(
            f"Path {target!r} resolves outside project root ({root}): {resolved}"
        )

    return resolved


class Workspace:
    """Managed project workspace enforcing path jail and write confirmation rules."""

    def __init__(
        self,
        project_root: Path,
        config: LocalCodeConfig | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.config = config or LocalCodeConfig()

    def resolve(self, target: str | Path) -> Path:
        """Resolve a path strictly inside project_root."""
        return resolve_in_jail(self.project_root, target)

    def is_allowed_write_zone(self, resolved: Path) -> bool:
        """Return True if resolved is inside source_dirs, test_dirs, or .agent/."""
        allowed_roots = [
            (self.project_root / ".agent").resolve(),
            *[(self.project_root / d).resolve() for d in self.config.source_dirs],
            *[(self.project_root / d).resolve() for d in self.config.test_dirs],
        ]
        return any(resolved == zone or resolved.is_relative_to(zone) for zone in allowed_roots)

    def requires_write_confirmation(self, resolved: Path) -> str | None:
        """Return a reason string if writing to resolved needs user confirmation, else None."""
        if resolved.name in DEPENDENCY_MANIFESTS:
            return f"Editing dependency manifest {resolved.relative_to(self.project_root)}"
        if not self.is_allowed_write_zone(resolved):
            return (
                f"Writing outside source_dirs/test_dirs/.agent/: "
                f"{resolved.relative_to(self.project_root)}"
            )
        return None

    def read_text(self, target: str | Path) -> str:
        """Read UTF-8 text from a jailed path."""
        resolved = self.resolve(target)
        return resolved.read_text(encoding="utf-8")

    def write_text(
        self,
        target: str | Path,
        content: str,
        *,
        confirm_callback: Callable[[str], bool] | None = None,
    ) -> Path:
        """Write UTF-8 text to a jailed path, requiring confirmation outside allowed zones."""
        resolved = self.resolve(target)
        reason = self.requires_write_confirmation(resolved)
        if reason is not None:
            if confirm_callback is None or not confirm_callback(reason):
                raise WriteConfirmationRequired(f"Confirmation required: {reason}")
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(content, encoding="utf-8")
        return resolved

    def delete_file(
        self,
        target: str | Path,
        *,
        confirm_callback: Callable[[str], bool] | None = None,
    ) -> None:
        """Delete a file inside the jail; deleting always requires explicit confirmation."""
        resolved = self.resolve(target)
        reason = f"Deleting file {resolved.relative_to(self.project_root)}"
        if confirm_callback is None or not confirm_callback(reason):
            raise WriteConfirmationRequired(f"Confirmation required: {reason}")
        if resolved.exists():
            resolved.unlink()


def detect_language_and_deps(project_root: Path) -> tuple[str, list[str]]:
    """Detect primary project language and existing dependency manifest files."""
    root = project_root.resolve()
    dep_files: list[str] = []
    for name in ("pyproject.toml", "requirements.txt", "pom.xml", "package.json"):
        if (root / name).is_file():
            dep_files.append(name)

    if "pyproject.toml" in dep_files or "requirements.txt" in dep_files:
        return "python", dep_files
    if "pom.xml" in dep_files:
        return "java", dep_files
    if "package.json" in dep_files:
        return "javascript", dep_files

    if any(root.glob("*.py")) or (root / "src").is_dir():
        return "python", dep_files
    return "python", dep_files


def _update_gitignore(project_root: Path) -> bool:
    """Ensure .agent/ is listed in project_root/.gitignore. Returns True if modified."""
    gitignore_path = resolve_in_jail(project_root, ".gitignore")
    if gitignore_path.exists():
        raw = gitignore_path.read_text(encoding="utf-8")
        existing_lines = {line.strip() for line in raw.splitlines()}
        if ".agent/" in existing_lines or ".agent" in existing_lines:
            return False
        prefix = "" if (not raw or raw.endswith("\n")) else "\n"
        gitignore_path.write_text(f"{raw}{prefix}.agent/\n", encoding="utf-8")
        return True

    gitignore_path.write_text(".agent/\n", encoding="utf-8")
    return True


def _detect_dirs(project_root: Path, candidates: Sequence[str], default: list[str]) -> list[str]:
    found = [name for name in candidates if (project_root / name).is_dir()]
    return found if found else default


def init_project(
    project_root: Path,
    *,
    add_gitignore: bool = True,
    force: bool = False,
) -> InitResult:
    """Create .agent/ directory structure and template files in project_root."""
    root = project_root.resolve()
    agent_dir = resolve_in_jail(root, ".agent")
    for subdir in ("modules", "logs", "history"):
        resolve_in_jail(root, f".agent/{subdir}").mkdir(parents=True, exist_ok=True)

    language, dep_files = detect_language_and_deps(root)
    source_dirs = _detect_dirs(root, ("src", "app"), ["src"])
    test_dirs = _detect_dirs(root, ("tests", "test"), ["tests"])
    test_command = "pytest -q -x"
    if language == "java":
        test_command = "mvn test"
    elif language == "javascript":
        test_command = "npm test"

    created: list[Path] = []

    config_path = resolve_in_jail(root, ".agent/config.yaml")
    if force or not config_path.exists():
        cfg_data = {
            "model": "qwen2.5-coder:7b",
            "ollama_url": "http://localhost:11434",
            "num_ctx": 6144,
            "temperature_code": 0.1,
            "language": language,
            "test_command": test_command,
            "source_dirs": source_dirs,
            "test_dirs": test_dirs,
            "timeout_seconds": 120,
            "output_cap_chars": 20000,
            "max_fix_retries": 3,
            "reviewer_enabled": False,
            "exclude": list(DEFAULT_EXCLUDE),
        }
        config_path.write_text(yaml.safe_dump(cfg_data, sort_keys=False), encoding="utf-8")
        created.append(config_path)

    spec_path = resolve_in_jail(root, ".agent/project_spec.md")
    if force or not spec_path.exists():
        deps_summary = ", ".join(dep_files) if dep_files else "none detected"
        spec_path.write_text(
            PROJECT_SPEC_TEMPLATE.format(
                language=language,
                deps_summary=deps_summary,
                test_command=test_command,
            ),
            encoding="utf-8",
        )
        created.append(spec_path)

    context_map_path = resolve_in_jail(root, ".agent/context_map.json")
    if force or not context_map_path.exists():
        context_map_path.write_text(json.dumps({}, indent=2) + "\n", encoding="utf-8")
        created.append(context_map_path)

    status_path = resolve_in_jail(root, ".agent/status.json")
    if force or not status_path.exists():
        status_path.write_text(json.dumps({"modules": {}}, indent=2) + "\n", encoding="utf-8")
        created.append(status_path)

    gitignore_updated = _update_gitignore(root) if add_gitignore else False

    return InitResult(
        project_root=root,
        agent_dir=agent_dir,
        language=language,
        dependency_files=dep_files,
        created_files=created,
        gitignore_updated=gitignore_updated,
    )
