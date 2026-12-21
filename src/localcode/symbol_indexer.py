"""AST-based symbol indexer with SHA-256 hash-based incremental .agent/context_map.json updates."""

from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from localcode.config import DEFAULT_EXCLUDE
from localcode.workspace import resolve_in_jail

_PUBLIC_DUNDERS: frozenset[str] = frozenset(
    {"__init__", "__post_init__", "__len__", "__iter__", "__getitem__", "__call__"}
)


class IndexUpdateResult(BaseModel):
    """Outcome of an incremental context_map.json update."""

    context_map: dict[str, Any] = Field(default_factory=dict)
    reparsed_files: list[str] = Field(default_factory=list)
    skipped_files: list[str] = Field(default_factory=list)
    removed_files: list[str] = Field(default_factory=list)


def compute_file_hash(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file's bytes."""
    return hashlib.sha256(file_path.read_bytes()).hexdigest()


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
    content_hash: str | None = None,
) -> dict[str, Any]:
    """Extract module path, classes, top-level functions, constants, and imports using ast."""
    root = project_root.resolve()
    resolved = resolve_in_jail(root, file_path)
    rel = resolved.relative_to(root)
    raw_bytes = resolved.read_bytes()
    digest = content_hash or hashlib.sha256(raw_bytes).hexdigest()
    source = raw_bytes.decode("utf-8")

    entry: dict[str, Any] = {
        "module": _derive_module_name(rel, source_dirs),
        "hash": digest,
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
                    if not item.name.startswith("_") or item.name in _PUBLIC_DUNDERS:
                        methods.append(_format_signature(item))
                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    fields.append(f"{item.target.id}: {ast.unparse(item.annotation)}")
                elif isinstance(item, ast.Assign):
                    for tgt in item.targets:
                        if isinstance(tgt, ast.Name) and tgt.id.isupper():
                            fields.append(f"{tgt.id} = {ast.unparse(item.value)}")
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


def _discover_source_python_files(
    project_root: Path,
    source_dirs: Sequence[str],
    exclude: Sequence[str],
) -> list[Path]:
    root = project_root.resolve()
    excluded = set(exclude)
    roots = [root / d for d in source_dirs if (root / d).is_dir()]
    if not roots:
        roots = [root]

    discovered: list[Path] = []
    seen: set[Path] = set()
    for base in roots:
        for path in sorted(base.rglob("*.py")):
            resolved = path.resolve()
            if resolved in seen:
                continue
            rel = resolved.relative_to(root)
            if any(part in excluded for part in rel.parts):
                continue
            seen.add(resolved)
            discovered.append(resolved)
    return discovered


def update_context_map_incremental(
    project_root: Path,
    files: Sequence[Path | str] | None = None,
    *,
    source_dirs: Sequence[str] = ("src",),
    exclude: Sequence[str] = DEFAULT_EXCLUDE,
    prune_deleted: bool = False,
) -> IndexUpdateResult:
    """Incrementally update .agent/context_map.json, re-parsing only changed hashes."""
    root = project_root.resolve()
    context_map = load_context_map(root)

    targets: Sequence[Path | str]
    if files is None:
        targets = _discover_source_python_files(root, source_dirs, exclude)
    else:
        targets = files

    reparsed: list[str] = []
    skipped: list[str] = []
    removed: list[str] = []

    for file_item in targets:
        resolved = resolve_in_jail(root, file_item)
        if not resolved.is_file() or resolved.suffix != ".py":
            continue
        rel_key = resolved.relative_to(root).as_posix()
        content_hash = compute_file_hash(resolved)

        existing = context_map.get(rel_key)
        if isinstance(existing, dict) and existing.get("hash") == content_hash:
            skipped.append(rel_key)
            continue

        context_map[rel_key] = index_python_file(
            resolved,
            root,
            source_dirs=source_dirs,
            content_hash=content_hash,
        )
        reparsed.append(rel_key)

    if prune_deleted:
        for key in list(context_map):
            try:
                candidate = resolve_in_jail(root, key)
                exists = candidate.is_file()
            except ValueError:
                exists = False
            if not exists:
                del context_map[key]
                removed.append(key)

    cm_path = resolve_in_jail(root, ".agent/context_map.json")
    if reparsed or removed or not cm_path.is_file():
        cm_path.parent.mkdir(parents=True, exist_ok=True)
        cm_path.write_text(json.dumps(context_map, indent=2) + "\n", encoding="utf-8")

    return IndexUpdateResult(
        context_map=context_map,
        reparsed_files=reparsed,
        skipped_files=skipped,
        removed_files=removed,
    )


def update_context_map(
    project_root: Path,
    files: Sequence[Path | str] | None = None,
    *,
    source_dirs: Sequence[str] = ("src",),
    exclude: Sequence[str] = DEFAULT_EXCLUDE,
    prune_deleted: bool = False,
) -> dict[str, Any]:
    """Re-index only files whose hash changed and return updated context_map."""
    return update_context_map_incremental(
        project_root,
        files,
        source_dirs=source_dirs,
        exclude=exclude,
        prune_deleted=prune_deleted,
    ).context_map


def select_relevant_signatures(
    context_map: Mapping[str, Any],
    *,
    allowed_imports: Sequence[str] = (),
    target_files: Sequence[str] = (),
    dependency_files: Sequence[str] = (),
    reference_text: str = "",
    extra_entries: Mapping[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Select context_map entries for dependencies, targets, or imports, ordered by relevance."""
    merged: dict[str, dict[str, Any]] = {}
    for k, v in context_map.items():
        if isinstance(v, dict):
            merged[k] = v
    if extra_entries:
        for k, v in extra_entries.items():
            merged[k] = v

    if not merged:
        return {}

    target_set = {p.replace("\\", "/") for p in target_files}
    dep_set = {p.replace("\\", "/") for p in dependency_files}
    import_tokens: set[str] = set()
    for raw in allowed_imports:
        cleaned = raw.split("(")[0].strip()
        for part in cleaned.split(","):
            tok = part.strip()
            if tok:
                import_tokens.add(tok)
                import_tokens.add(tok.split(".")[0])

    extra_keys = set(extra_entries or {})
    dep_matched: dict[str, dict[str, Any]] = {}
    matched: dict[str, dict[str, Any]] = {}
    others: dict[str, dict[str, Any]] = {}

    for rel_key, entry in merged.items():
        if rel_key in dep_set:
            dep_matched[rel_key] = entry
            continue
        mod = str(entry.get("module", ""))
        mod_top = mod.split(".")[0] if mod else ""
        symbol_names = (
            [str(c.get("name", "")) for c in entry.get("classes", []) if isinstance(c, dict)]
            + [str(f.get("name", "")) for f in entry.get("functions", []) if isinstance(f, dict)]
            + [str(k) for k in entry.get("constants", [])]
        )
        is_direct = (
            rel_key in extra_keys
            or rel_key in target_set
            or (mod and (mod in import_tokens or mod_top in import_tokens))
            or (mod and mod in reference_text)
            or any(sym and sym in reference_text for sym in symbol_names)
        )
        if is_direct:
            matched[rel_key] = entry
        else:
            others[rel_key] = entry

    # Dependency signatures come first, then direct matches, then remaining entries for tail trimming
    combined_matched = {**dep_matched, **matched}
    if combined_matched:
        return {**combined_matched, **others}
    return merged


def format_signatures_for_prompt(
    entries: Mapping[str, Mapping[str, Any]],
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
