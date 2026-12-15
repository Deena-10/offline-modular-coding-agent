"""Dependency parser for requirements.txt and pyproject.toml, plus Python stdlib list."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

from pydantic import BaseModel

from localcode.workspace import resolve_in_jail

_PEP503_RE = re.compile(r"[-_.]+")
_REQ_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$")
_EGG_RE = re.compile(r"#egg=([A-Za-z0-9][A-Za-z0-9._-]*)")

_SKIP_OPTION_PREFIXES: tuple[str, ...] = (
    "-i ",
    "--index-url",
    "--extra-index-url",
    "-f ",
    "--find-links",
    "--trusted-host",
    "--no-binary",
    "--only-binary",
    "--prefer-binary",
    "--pre",
    "--require-hashes",
    "-c ",
    "--constraint",
)


class DeclaredDependency(BaseModel):
    """Normalized declared package dependency."""

    name: str
    version_spec: str = ""


def get_stdlib_modules() -> frozenset[str]:
    """Return Python's standard library top-level module names."""
    return frozenset(sys.stdlib_module_names)


def normalize_package_name(name: str) -> str:
    """Normalize a Python package name per PEP 503."""
    return _PEP503_RE.sub("-", name.strip()).lower()


def _normalize_version_spec(spec: str) -> str:
    cleaned = spec.strip()
    if not cleaned:
        return ""
    if cleaned.startswith("@"):
        return cleaned
    return re.sub(r"\s+", "", cleaned)


def parse_requirement_line(line: str) -> DeclaredDependency | None:
    """Parse a single PEP 508 / requirements.txt line into DeclaredDependency, or None if skipped."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None

    if stripped.startswith(_SKIP_OPTION_PREFIXES):
        return None

    if stripped.startswith(("-e ", "--editable ")):
        egg_match = _EGG_RE.search(stripped)
        if egg_match:
            return DeclaredDependency(name=normalize_package_name(egg_match.group(1)), version_spec="")
        return None

    # Strip inline comment (whitespace followed by #) before marker splitting
    no_comment = re.split(r"\s+#", stripped, maxsplit=1)[0].strip()
    if not no_comment:
        return None

    # Strip environment marker (; ...)
    req_part = no_comment.split(";", maxsplit=1)[0].strip()
    if not req_part:
        return None

    match = _REQ_RE.match(req_part)
    if not match:
        return None

    raw_name, raw_spec = match.group(1), match.group(2)
    return DeclaredDependency(
        name=normalize_package_name(raw_name),
        version_spec=_normalize_version_spec(raw_spec),
    )


def parse_requirements_txt(
    path: Path,
    *,
    project_root: Path | None = None,
    _visited: set[Path] | None = None,
) -> list[DeclaredDependency]:
    """Parse dependencies from a requirements.txt file, following local -r includes."""
    resolved = path.resolve()
    visited = _visited if _visited is not None else set()
    if resolved in visited or not resolved.is_file():
        return []
    visited.add(resolved)

    deps: list[DeclaredDependency] = []
    for raw_line in resolved.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith(("-r ", "--requirement ")):
            inc = stripped.split(maxsplit=1)[1].strip()
            inc_path = (
                resolve_in_jail(project_root, (resolved.parent / inc))
                if project_root is not None
                else (resolved.parent / inc).resolve()
            )
            deps.extend(
                parse_requirements_txt(inc_path, project_root=project_root, _visited=visited)
            )
            continue

        dep = parse_requirement_line(raw_line)
        if dep is not None:
            deps.append(dep)

    return deps


def _poetry_spec_to_str(value: object) -> str:
    if isinstance(value, str):
        return "" if value.strip() == "*" else _normalize_version_spec(value)
    if isinstance(value, dict):
        ver = value.get("version")
        if isinstance(ver, str):
            return "" if ver.strip() == "*" else _normalize_version_spec(ver)
    return ""


def parse_pyproject_toml(path: Path) -> list[DeclaredDependency]:
    """Parse PEP 621 and Poetry dependencies from pyproject.toml."""
    resolved = path.resolve()
    if not resolved.is_file():
        return []

    data = tomllib.loads(resolved.read_text(encoding="utf-8"))
    deps: list[DeclaredDependency] = []

    project = data.get("project")
    if isinstance(project, dict):
        main_deps = project.get("dependencies", [])
        if isinstance(main_deps, list):
            for entry in main_deps:
                if isinstance(entry, str):
                    dep = parse_requirement_line(entry)
                    if dep is not None:
                        deps.append(dep)

        opt_deps = project.get("optional-dependencies", {})
        if isinstance(opt_deps, dict):
            for group_entries in opt_deps.values():
                if isinstance(group_entries, list):
                    for entry in group_entries:
                        if isinstance(entry, str):
                            dep = parse_requirement_line(entry)
                            if dep is not None:
                                deps.append(dep)

    tool = data.get("tool")
    if isinstance(tool, dict):
        poetry = tool.get("poetry")
        if isinstance(poetry, dict):
            poetry_groups: list[object] = [poetry.get("dependencies")]
            groups = poetry.get("group")
            if isinstance(groups, dict):
                for grp in groups.values():
                    if isinstance(grp, dict):
                        poetry_groups.append(grp.get("dependencies"))

            for group_map in poetry_groups:
                if isinstance(group_map, dict):
                    for raw_name, raw_spec in group_map.items():
                        norm = normalize_package_name(str(raw_name))
                        if norm == "python":
                            continue
                        deps.append(
                            DeclaredDependency(
                                name=norm,
                                version_spec=_poetry_spec_to_str(raw_spec),
                            )
                        )

    return deps


def parse_project_dependencies(project_root: Path) -> list[DeclaredDependency]:
    """Parse and deduplicate dependencies from requirements.txt and pyproject.toml."""
    root = project_root.resolve()
    collected: list[DeclaredDependency] = []

    req_path = resolve_in_jail(root, "requirements.txt")
    if req_path.is_file():
        collected.extend(parse_requirements_txt(req_path, project_root=root))

    pyproject_path = resolve_in_jail(root, "pyproject.toml")
    if pyproject_path.is_file():
        collected.extend(parse_pyproject_toml(pyproject_path))

    # Deduplicate by package name, keeping more specific version_spec if encountered
    by_name: dict[str, DeclaredDependency] = {}
    for dep in collected:
        existing = by_name.get(dep.name)
        if existing is None or (not existing.version_spec and dep.version_spec):
            by_name[dep.name] = dep

    return list(by_name.values())
