"""Minimal AST-based symbol indexer for Python signatures and .agent/context_map.json."""

from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from localcode.workspace import resolve_in_jail


def _derive_module_name(rel_path: Path, source_dirs: Sequence[str]) -> str:
    parts = list(rel_path.parts)
    for src_dir in source_dirs:
        src_parts = Path(src_dir).parts
        if src_parts and parts[: len(src_parts)] == list(src_parts):
            parts = parts[len(src_parts) :]
            break
    if not parts:
        return rel_path.stem
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
    elif parts[-1].endswith(".py"):
        parts[-1] = parts[-1][:-3]
    return ".".join(parts) if parts else rel_path.stem


def _format_arg(arg: ast.arg) -> str:
    if arg.annotation is not None:
        return f"{arg.arg}: {ast.unparse(arg.annotation)}"
    return arg.arg


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    params: list[str] = []
    pos_args = list(node.args.posonlyargs) + list(node.args.args)
    defaults = [None] * (len(pos_args) - len(node.args.defaults)) + list(node.args.defaults)

    for idx, (arg, default) in enumerate(zip(pos_args, defaults)):
        if idx == len(node.args.posonlyargs) and node.args.posonlyargs:
            params.append("/")
        text = _format_arg(arg)
        if default is not None:
            text += f" = {ast.unparse(default)}"
        params.append(text)

    if node.args.vararg is not None:
        params.append(f"*{_format_arg(node.args.vararg)}")
    elif node.args.kwonlyargs:
        params.append("*")

    for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
        text = _format_arg(arg)
        if default is not None:
            text += f" = {ast.unparse(default)}"
        params.append(text)

    if node.args.kwarg is not None:
        params.append(f"**{_format_arg(node.args.kwarg)}")

    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    return f"{prefix} {node.name}({', '.join(params)}){ret}"


def index_python_file(
    file_path: Path,
    project_root: Path,
    *,
    source_dirs: Sequence[str] = ("src",),
) -> dict[str, Any]:
    """Extract module path, classes, top-level functions, constants, and imports using ast."""
    root = project_root.resolve()
    resolved = resolve_in_jail(root, file_path)
    rel = resolved.relative_to(root)
    source = resolved.read_text(encoding="utf-8")
    content_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()

    entry: dict[str, Any] = {
        "module": _derive_module_name(rel, source_dirs),
        "hash": content_hash,
        "classes": [],
        "functions": [],
        "constants": [],
        "imports": [],
    }

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return entry

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                entry["imports"].append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                entry["imports"].append(f"{mod}.{alias.name}" if mod else alias.name)
        elif isinstance(node, ast.ClassDef):
            methods: list[str] = []
            fields: list[str] = []
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not item.name.startswith("_") or item.name in {"__init__", "__post_init__"}:
                        methods.append(_format_signature(item))
                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    fields.append(f"{item.target.id}: {ast.unparse(item.annotation)}")
            bases = [ast.unparse(b) for b in node.bases]
            entry["classes"].append(
                {
                    "name": node.name,
                    "bases": bases,
                    "fields": fields,
                    "methods": methods,
                }
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                entry["functions"].append(
                    {
                        "name": node.name,
                        "signature": _format_signature(node),
                    }
                )
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    entry["constants"].append(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id.isupper():
                entry["constants"].append(node.target.id)

    return entry


def load_context_map(project_root: Path) -> dict[str, Any]:
    """Load .agent/context_map.json if present."""
    cm_path = resolve_in_jail(project_root, ".agent/context_map.json")
    if not cm_path.is_file():
        return {}
    loaded = json.loads(cm_path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def update_context_map(
    project_root: Path,
    files: Sequence[Path | str],
    *,
    source_dirs: Sequence[str] = ("src",),
) -> dict[str, Any]:
    """Re-index changed Python files and write .agent/context_map.json."""
    root = project_root.resolve()
    context_map = load_context_map(root)

    for file_item in files:
        resolved = resolve_in_jail(root, file_item)
        if not resolved.is_file() or resolved.suffix != ".py":
            continue
        rel_key = resolved.relative_to(root).as_posix()
        context_map[rel_key] = index_python_file(resolved, root, source_dirs=source_dirs)

    cm_path = resolve_in_jail(root, ".agent/context_map.json")
    cm_path.parent.mkdir(parents=True, exist_ok=True)
    cm_path.write_text(json.dumps(context_map, indent=2) + "\n", encoding="utf-8")
    return context_map


def format_signatures_for_prompt(
    entries: dict[str, dict[str, Any]],
) -> str:
    """Format context_map entries into concise public signature text (no bodies)."""
    lines: list[str] = []
    for rel_path, info in entries.items():
        mod = info.get("module", rel_path)
        lines.append(f"# {rel_path} (module: {mod})")
        for const in info.get("constants", []):
            lines.append(f"  const {const}")
        for cls in info.get("classes", []):
            bases = f"({', '.join(cls['bases'])})" if cls.get("bases") else ""
            lines.append(f"  class {cls['name']}{bases}:")
            for fld in cls.get("fields", []):
                lines.append(f"    {fld}")
            for meth in cls.get("methods", []):
                lines.append(f"    {meth}")
        for fn in info.get("functions", []):
            lines.append(f"  {fn['signature']}")
    return "\n".join(lines)
