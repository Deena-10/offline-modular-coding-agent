"""AST-based Python import validator against stdlib, declared deps, project modules, and context_map."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from localcode.config import LocalCodeConfig
from localcode.deps_parser import (
    DeclaredDependency,
    get_stdlib_modules,
    normalize_package_name,
    parse_project_dependencies,
)
from localcode.workspace import resolve_in_jail

_PACKAGE_IMPORT_ALIASES: dict[str, tuple[str, ...]] = {
    "attrs": ("attr", "attrs"),
    "beautifulsoup4": ("bs4",),
    "pillow": ("PIL",),
    "pydantic-settings": ("pydantic_settings",),
    "pyjwt": ("jwt",),
    "python-dateutil": ("dateutil",),
    "python-dotenv": ("dotenv",),
    "pyyaml": ("yaml",),
    "scikit-learn": ("sklearn",),
}


class SyntaxErrorInfo(BaseModel):
    """Syntax error captured during AST parsing."""

    line: int
    offset: int | None = None
    message: str


class ImportViolation(BaseModel):
    """Single import or symbol validation failure."""

    module: str
    name: str | None = None
    line: int
    kind: str  # "disallowed_import" | "missing_symbol"
    message: str


class ImportValidationResult(BaseModel):
    """Outcome of validating Python source imports."""

    valid: bool
    syntax_error: SyntaxErrorInfo | None = None
    violations: list[ImportViolation] = Field(default_factory=list)
    missing_dependencies: list[str] = Field(default_factory=list)


def _dependency_import_names(deps: Sequence[DeclaredDependency]) -> set[str]:
    names: set[str] = set()
    for dep in deps:
        norm = normalize_package_name(dep.name)
        names.add(norm.replace("-", "_"))
        for alias in _PACKAGE_IMPORT_ALIASES.get(norm, ()):
            names.add(alias)
    return names


def _parse_allowed_imports(allowed_imports: Sequence[str]) -> set[str]:
    allowed: set[str] = set()
    for raw in allowed_imports:
        # Strip parenthetical notes like "(stdlib)" or "(declared dependency)"
        cleaned = re.sub(r"\([^)]*\)", "", raw).strip()
        for part in cleaned.split(","):
            token = part.strip()
            if not token:
                continue
            mod = re.split(r"[=<>!~;\s\[]", token, maxsplit=1)[0].strip()
            if mod:
                allowed.add(mod)
                allowed.add(mod.replace("-", "_"))
    return allowed


def _file_to_module_names(rel_path: Path, source_dirs: Sequence[str]) -> set[str]:
    """Derive possible Python module paths for a relative .py path."""
    if rel_path.suffix != ".py":
        return set()
    parts = list(rel_path.parts)
    names: set[str] = set()

    def _parts_to_mod(seg: list[str]) -> str | None:
        if not seg:
            return None
        copied = list(seg)
        if copied[-1] == "__init__.py":
            copied = copied[:-1]
        else:
            copied[-1] = copied[-1][:-3]
        if not copied:
            return None
        return ".".join(copied)

    full_mod = _parts_to_mod(parts)
    if full_mod:
        names.add(full_mod)

    for src_dir in source_dirs:
        src_parts = Path(src_dir).parts
        if src_parts and parts[: len(src_parts)] == list(src_parts):
            trimmed = _parts_to_mod(parts[len(src_parts) :])
            if trimmed:
                names.add(trimmed)

    return names


def _discover_project_modules(
    project_root: Path,
    source_dirs: Sequence[str],
    exclude: Sequence[str],
) -> set[str]:
    """Return module paths discovered in project_root."""
    root = project_root.resolve()
    excluded = set(exclude)
    modules: set[str] = set()

    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        if any(part in excluded for part in rel.parts):
            continue
        for mod in _file_to_module_names(rel, source_dirs):
            modules.add(mod)
            parts = mod.split(".")
            for i in range(1, len(parts)):
                modules.add(".".join(parts[:i]))

    return modules


def _extract_symbols(entry: Mapping[str, Any]) -> set[str]:
    symbols: set[str] = set()
    for key in ("classes", "functions", "constants", "symbols", "exports"):
        val = entry.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    symbols.add(item)
                elif isinstance(item, dict) and isinstance(item.get("name"), str):
                    symbols.add(item["name"])
        elif isinstance(val, dict):
            for name in val:
                symbols.add(str(name))
    return symbols


def _load_context_map_symbols(
    project_root: Path,
    context_map: Mapping[str, Any] | None,
    source_dirs: Sequence[str],
) -> tuple[dict[str, set[str]], set[str]]:
    """Build {module_name: exported_symbols} and set of modules known in context_map."""
    raw_map: Mapping[str, Any]
    if context_map is not None:
        raw_map = context_map
    else:
        cm_path = resolve_in_jail(project_root, ".agent/context_map.json")
        if cm_path.is_file():
            loaded = json.loads(cm_path.read_text(encoding="utf-8"))
            raw_map = loaded if isinstance(loaded, dict) else {}
        else:
            raw_map = {}

    module_symbols: dict[str, set[str]] = {}
    known_modules: set[str] = set()

    for key, entry in raw_map.items():
        if not isinstance(entry, dict):
            continue
        syms = _extract_symbols(entry)
        mod_candidates: set[str] = set()
        if isinstance(entry.get("module"), str) and entry["module"]:
            mod_candidates.add(entry["module"])
        if key.endswith(".py"):
            mod_candidates.update(_file_to_module_names(Path(key), source_dirs))
        elif "." in key or key.isidentifier():
            mod_candidates.add(key)

        for mod in mod_candidates:
            known_modules.add(mod)
            parts = mod.split(".")
            for i in range(1, len(parts)):
                known_modules.add(".".join(parts[:i]))
            existing = module_symbols.setdefault(mod, set())
            existing.update(syms)

    return module_symbols, known_modules


def _resolve_relative_module(
    current_file: str | Path | None,
    source_dirs: Sequence[str],
    level: int,
    node_module: str | None,
) -> str:
    """Resolve a relative `from ..x import y` into a project module path if possible."""
    if current_file is None:
        return node_module or ""
    rel = Path(current_file)
    candidates = sorted(_file_to_module_names(rel, source_dirs), key=len)
    if not candidates:
        return node_module or ""
    # Prefer shortest (package-relative, i.e., without leading `src.`)
    current_mod = candidates[0]
    parts = current_mod.split(".")
    if rel.name != "__init__.py":
        parts = parts[:-1]
    trim = level - 1
    base_parts = parts[: len(parts) - trim] if trim <= len(parts) else []
    if node_module:
        base_parts.extend(node_module.split("."))
    return ".".join(base_parts)


def validate_python_imports(
    code: str,
    project_root: Path,
    *,
    allowed_imports: Sequence[str] = (),
    config: LocalCodeConfig | None = None,
    context_map: Mapping[str, Any] | None = None,
    declared_deps: Sequence[DeclaredDependency] | None = None,
    file_path: str | Path | None = None,
) -> ImportValidationResult:
    """Parse Python code via ast and validate all imports and context_map symbols."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return ImportValidationResult(
            valid=False,
            syntax_error=SyntaxErrorInfo(
                line=exc.lineno or 1,
                offset=exc.offset,
                message=exc.msg or "Syntax error",
            ),
        )

    cfg = config or LocalCodeConfig()
    root = project_root.resolve()
    deps = list(declared_deps) if declared_deps is not None else parse_project_dependencies(root)

    stdlib = get_stdlib_modules() | {"__future__"}
    dep_imports = _dependency_import_names(deps)
    spec_allowed = _parse_allowed_imports(allowed_imports)
    proj_modules = _discover_project_modules(root, cfg.source_dirs, cfg.exclude)
    cm_symbols, cm_modules = _load_context_map_symbols(root, context_map, cfg.source_dirs)
    all_proj_modules = proj_modules | cm_modules

    violations: list[ImportViolation] = []
    missing_deps: list[str] = []

    def _check_module_allowed(module_name: str, line: int) -> bool:
        top = module_name.split(".")[0]
        if (
            top in stdlib
            or top in dep_imports
            or module_name in all_proj_modules
            or module_name in spec_allowed
            or top in spec_allowed
        ):
            return True
        violations.append(
            ImportViolation(
                module=module_name,
                name=None,
                line=line,
                kind="disallowed_import",
                message=f"Disallowed or undeclared import '{module_name}' at line {line}",
            )
        )
        if top not in missing_deps:
            missing_deps.append(top)
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _check_module_allowed(alias.name, node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                target_mod = _resolve_relative_module(
                    file_path, cfg.source_dirs, node.level, node.module
                )
                if not target_mod:
                    violations.append(
                        ImportViolation(
                            module=node.module or ".",
                            name=None,
                            line=node.lineno,
                            kind="disallowed_import",
                            message=f"Relative import cannot be resolved at line {node.lineno}",
                        )
                    )
                    continue
            else:
                target_mod = node.module or ""

            if not target_mod:
                continue

            if not _check_module_allowed(target_mod, node.lineno):
                continue

            # Check `from x import y` names when x is in context_map.json
            if target_mod in cm_symbols:
                known_syms = cm_symbols[target_mod]
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    submod = f"{target_mod}.{alias.name}"
                    if alias.name not in known_syms and submod not in all_proj_modules:
                        violations.append(
                            ImportViolation(
                                module=target_mod,
                                name=alias.name,
                                line=node.lineno,
                                kind="missing_symbol",
                                message=(
                                    f"Symbol '{alias.name}' not found in project module "
                                    f"'{target_mod}' (context_map.json) at line {node.lineno}"
                                ),
                            )
                        )

    return ImportValidationResult(
        valid=not violations,
        violations=violations,
        missing_dependencies=missing_deps,
    )


def validate_planned_imports(
    planned_imports: Sequence[str],
    project_root: Path,
    *,
    allowed_imports: Sequence[str] = (),
    config: LocalCodeConfig | None = None,
    context_map: Mapping[str, Any] | None = None,
    declared_deps: Sequence[DeclaredDependency] | None = None,
) -> ImportValidationResult:
    """Validate a list of module names proposed by the Planner."""
    synthetic_code = "\n".join(f"import {mod}" for mod in planned_imports if mod.strip())
    return validate_python_imports(
        synthetic_code,
        project_root,
        allowed_imports=allowed_imports,
        config=config,
        context_map=context_map,
        declared_deps=declared_deps,
    )
