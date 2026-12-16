"""AST-based Python import validator against stdlib, declared deps, project modules, and context_map."""

from __future__ import annotations

import ast
import builtins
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


class UndefinedNameInfo(BaseModel):
    """Undefined name detected by deterministic AST scope analysis."""

    name: str
    line: int
    message: str


_BUILTIN_NAMES: frozenset[str] = frozenset(dir(builtins)) | {
    "__name__",
    "__file__",
    "__doc__",
    "__package__",
    "__spec__",
    "__annotations__",
    "__builtins__",
}


def _collect_target_names(target: ast.AST) -> set[str]:
    names: set[str] = set()
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List, ast.Starred)):
        elts = [target.value] if isinstance(target, ast.Starred) else target.elts
        for elt in elts:
            names.update(_collect_target_names(elt))
    return names


def _collect_pattern_names(pattern: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(pattern):
        if isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
    return names


def _collect_scope_bindings(stmts: Sequence[ast.stmt]) -> tuple[set[str], bool]:
    """Collect names bound directly in a statement list (without descending into defs/classes)."""
    bound: set[str] = set()
    has_star = False

    def _walk_stmt(node: ast.AST) -> None:
        nonlocal has_star
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound.add(alias.asname or alias.name.split(".")[0])
            return
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    has_star = True
                else:
                    bound.add(alias.asname or alias.name)
            return
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                bound.update(_collect_target_names(tgt))
        elif isinstance(node, ast.AugAssign):
            bound.update(_collect_target_names(node.target))
        elif isinstance(node, ast.AnnAssign):
            bound.update(_collect_target_names(node.target))
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            bound.update(_collect_target_names(node.target))
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    bound.update(_collect_target_names(item.optional_vars))
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.NamedExpr):
            bound.add(node.target.id)
        elif isinstance(node, ast.Global):
            bound.update(node.names)
        elif isinstance(node, ast.Nonlocal):
            bound.update(node.names)
        elif isinstance(node, ast.TypeAlias):
            bound.add(node.name.id)
        elif isinstance(node, ast.match_case):
            bound.update(_collect_pattern_names(node.pattern))

        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                _walk_stmt(child)

    for stmt in stmts:
        _walk_stmt(stmt)
    return bound, has_star


def _arg_names(args: ast.arguments) -> set[str]:
    names: set[str] = set()
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        names.add(arg.arg)
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


def _type_param_names(node: ast.AST) -> set[str]:
    params = getattr(node, "type_params", ())
    return {p.name for p in params if hasattr(p, "name")}


def find_undefined_names(code: str) -> list[UndefinedNameInfo]:
    """Deterministically detect undefined names using AST scope analysis."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []

    future_annotations = any(
        isinstance(stmt, ast.ImportFrom)
        and stmt.module == "__future__"
        and any(a.name == "annotations" for a in stmt.names)
        for stmt in tree.body
    )
    module_all_bound, has_star = _collect_scope_bindings(tree.body)
    if has_star:
        return []

    findings: list[UndefinedNameInfo] = []
    seen: set[tuple[str, int]] = set()

    def _record(name: str, line: int) -> None:
        key = (name, line)
        if key not in seen:
            seen.add(key)
            findings.append(
                UndefinedNameInfo(
                    name=name,
                    line=line,
                    message=f"NameError: name '{name}' is not defined (line {line})",
                )
            )

    def _visit_expr(
        node: ast.AST,
        local_defined: set[str],
        enclosing_funcs: set[str],
        *,
        in_annotation: bool = False,
    ) -> None:
        if in_annotation and future_annotations:
            return
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                visible = _BUILTIN_NAMES | local_defined | enclosing_funcs
                if node.id not in visible:
                    _record(node.id, node.lineno)
            elif isinstance(node.ctx, ast.Store):
                local_defined.add(node.id)
            return
        if isinstance(node, ast.NamedExpr):
            _visit_expr(node.value, local_defined, enclosing_funcs)
            local_defined.add(node.target.id)
            return
        if isinstance(node, ast.Lambda):
            # Defaults are evaluated in the outer scope
            for default in (*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)):
                _visit_expr(default, local_defined, enclosing_funcs)
            fn_scope = _arg_names(node.args)
            _visit_expr(node.body, fn_scope, enclosing_funcs | local_defined)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            # First generator iter is evaluated in the outer scope
            comp_locals: set[str] = set()
            comp_enclosing = enclosing_funcs | local_defined
            for idx, gen in enumerate(node.generators):
                if idx == 0:
                    _visit_expr(gen.iter, local_defined, enclosing_funcs)
                else:
                    _visit_expr(gen.iter, comp_locals, comp_enclosing)
                comp_locals.update(_collect_target_names(gen.target))
                for if_expr in gen.ifs:
                    _visit_expr(if_expr, comp_locals, comp_enclosing)
            if isinstance(node, ast.DictComp):
                _visit_expr(node.key, comp_locals, comp_enclosing)
                _visit_expr(node.value, comp_locals, comp_enclosing)
            else:
                _visit_expr(node.elt, comp_locals, comp_enclosing)
            return
        for child in ast.iter_child_nodes(node):
            _visit_expr(child, local_defined, enclosing_funcs, in_annotation=in_annotation)

    def _visit_stmts(
        stmts: Sequence[ast.stmt],
        local_defined: set[str],
        enclosing_funcs: set[str],
        *,
        is_class_body: bool = False,
    ) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    local_defined.add(alias.asname or alias.name.split(".")[0])
                continue
            if isinstance(stmt, ast.ImportFrom):
                for alias in stmt.names:
                    if alias.name != "*":
                        local_defined.add(alias.asname or alias.name)
                continue
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in stmt.decorator_list:
                    _visit_expr(dec, local_defined, enclosing_funcs)
                tparams = _type_param_names(stmt)
                for default in (*stmt.args.defaults, *(d for d in stmt.args.kw_defaults if d is not None)):
                    _visit_expr(default, local_defined | tparams, enclosing_funcs)
                for arg in (*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs, stmt.args.vararg, stmt.args.kwarg):
                    if arg is not None and arg.annotation is not None:
                        _visit_expr(arg.annotation, local_defined | tparams, enclosing_funcs | module_all_bound, in_annotation=True)
                if stmt.returns is not None:
                    _visit_expr(stmt.returns, local_defined | tparams, enclosing_funcs | module_all_bound, in_annotation=True)

                local_defined.add(stmt.name)
                # Inside a function, class-body names are NOT in scope (Python LEGB rule)
                fn_enclosing = enclosing_funcs if is_class_body else (enclosing_funcs | local_defined)
                fn_enclosing = fn_enclosing | module_all_bound
                fn_bound, fn_star = _collect_scope_bindings(stmt.body)
                if not fn_star:
                    fn_locals = _arg_names(stmt.args) | fn_bound | tparams
                    _visit_stmts(stmt.body, fn_locals, fn_enclosing | fn_locals)
                continue
            if isinstance(stmt, ast.ClassDef):
                for dec in stmt.decorator_list:
                    _visit_expr(dec, local_defined, enclosing_funcs)
                tparams = _type_param_names(stmt)
                for base in stmt.bases:
                    _visit_expr(base, local_defined | tparams, enclosing_funcs)
                for kw in stmt.keywords:
                    _visit_expr(kw.value, local_defined | tparams, enclosing_funcs)
                local_defined.add(stmt.name)
                cls_locals: set[str] = set(tparams)
                cls_enclosing = (enclosing_funcs if is_class_body else (enclosing_funcs | local_defined)) | module_all_bound
                _visit_stmts(stmt.body, cls_locals, cls_enclosing, is_class_body=True)
                continue
            if isinstance(stmt, ast.Assign):
                _visit_expr(stmt.value, local_defined, enclosing_funcs)
                for tgt in stmt.targets:
                    if isinstance(tgt, ast.Name):
                        local_defined.add(tgt.id)
                    else:
                        _visit_expr(tgt, local_defined, enclosing_funcs)
                        local_defined.update(_collect_target_names(tgt))
                continue
            if isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None:
                    _visit_expr(stmt.value, local_defined, enclosing_funcs)
                _visit_expr(stmt.annotation, local_defined, enclosing_funcs | module_all_bound, in_annotation=True)
                local_defined.update(_collect_target_names(stmt.target))
                continue
            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                _visit_expr(stmt.iter, local_defined, enclosing_funcs)
                local_defined.update(_collect_target_names(stmt.target))
                _visit_stmts(stmt.body, local_defined, enclosing_funcs, is_class_body=is_class_body)
                _visit_stmts(stmt.orelse, local_defined, enclosing_funcs, is_class_body=is_class_body)
                continue
            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    _visit_expr(item.context_expr, local_defined, enclosing_funcs)
                    if item.optional_vars is not None:
                        local_defined.update(_collect_target_names(item.optional_vars))
                _visit_stmts(stmt.body, local_defined, enclosing_funcs, is_class_body=is_class_body)
                continue
            if isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
                _visit_stmts(stmt.body, local_defined, enclosing_funcs, is_class_body=is_class_body)
                for handler in stmt.handlers:
                    if handler.type is not None:
                        _visit_expr(handler.type, local_defined, enclosing_funcs)
                    if handler.name:
                        local_defined.add(handler.name)
                    _visit_stmts(handler.body, local_defined, enclosing_funcs, is_class_body=is_class_body)
                _visit_stmts(stmt.orelse, local_defined, enclosing_funcs, is_class_body=is_class_body)
                _visit_stmts(stmt.finalbody, local_defined, enclosing_funcs, is_class_body=is_class_body)
                continue
            if isinstance(stmt, ast.If):
                _visit_expr(stmt.test, local_defined, enclosing_funcs)
                _visit_stmts(stmt.body, local_defined, enclosing_funcs, is_class_body=is_class_body)
                _visit_stmts(stmt.orelse, local_defined, enclosing_funcs, is_class_body=is_class_body)
                continue
            if isinstance(stmt, ast.While):
                _visit_expr(stmt.test, local_defined, enclosing_funcs)
                _visit_stmts(stmt.body, local_defined, enclosing_funcs, is_class_body=is_class_body)
                _visit_stmts(stmt.orelse, local_defined, enclosing_funcs, is_class_body=is_class_body)
                continue
            if isinstance(stmt, ast.Match):
                _visit_expr(stmt.subject, local_defined, enclosing_funcs)
                for case in stmt.cases:
                    local_defined.update(_collect_pattern_names(case.pattern))
                    if case.guard is not None:
                        _visit_expr(case.guard, local_defined, enclosing_funcs)
                    _visit_stmts(case.body, local_defined, enclosing_funcs, is_class_body=is_class_body)
                continue
            for child in ast.iter_child_nodes(stmt):
                _visit_expr(child, local_defined, enclosing_funcs)

    _visit_stmts(tree.body, set(), set())
    return findings
