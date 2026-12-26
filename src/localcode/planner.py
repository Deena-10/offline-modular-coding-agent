"""Phase 6 Planner, deterministic plan validator, and human-approved spec writer."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from localcode.budget import (
    PRIORITY_FILE_TREE,
    PRIORITY_IMPORTS_AND_DEPS,
    PRIORITY_MODULE_SPEC,
    PRIORITY_PROJECT_SPEC,
    PRIORITY_SIGNATURES,
    PRIORITY_SYSTEM,
    ContextSection,
    build_file_tree,
    pack_context,
    prompt_budget_for_ctx,
)
from localcode.config import LocalCodeConfig
from localcode.deps_parser import get_stdlib_modules, parse_project_dependencies
from localcode.git_ops import DirtyWorkingTreeError, is_dirty, is_git_repo
from localcode.import_validator import (
    _dependency_import_names,
    _discover_project_modules,
    _file_to_module_names,
    _load_context_map_symbols,
)
from localcode.llm.client import OllamaError
from localcode.llm.prompts import PLANNER_SYSTEM_PROMPT
from localcode.llm.schemas import FeaturePlan, PlannedModule
from localcode.symbol_indexer import format_signatures_for_prompt, load_context_map
from localcode.workspace import (
    ModuleSpecError,
    PathJailError,
    discover_module_specs,
    load_status,
    parse_module_spec_text,
    resolve_in_jail,
)


class PlanValidationError(ValueError):
    """Raised when Planner output fails deterministic validation."""

    def __init__(
        self,
        message: str,
        *,
        errors: list[str] | None = None,
        missing_dependencies: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.errors = errors or []
        self.missing_dependencies = missing_dependencies or []


@dataclass(frozen=True)
class PlanValidationResult:
    """Structured outcome from deterministic FeaturePlan validation."""

    valid: bool
    errors: list[str] = field(default_factory=list)
    missing_dependencies: list[str] = field(default_factory=list)
    dependency_warnings: dict[str, list[str]] = field(default_factory=dict)


_IFACE_DEF_RE = re.compile(r"\b(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_IFACE_BARE_CALL_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_GENERIC_SYMBOL_NAMES: frozenset[str] = frozenset(
    {"main", "run", "init", "get", "set", "ok", "test", "str", "int", "float", "bool", "list", "dict"}
)


def _extract_interface_symbols(interfaces: list[str]) -> set[str]:
    symbols: set[str] = set()
    for iface in interfaces:
        m = _IFACE_DEF_RE.search(iface)
        if m:
            sym = m.group(1)
        else:
            m2 = _IFACE_BARE_CALL_RE.match(iface)
            sym = m2.group(1) if m2 else ""
        if sym and sym not in _GENERIC_SYMBOL_NAMES:
            symbols.add(sym)
    return symbols


def detect_missing_plan_dependencies(modules: list[PlannedModule]) -> dict[str, list[str]]:
    """Warn when a module's interfaces/examples reference another module's symbols while Depends on is empty."""
    defined_by_module: dict[str, set[str]] = {
        mod.id: _extract_interface_symbols(mod.interfaces) for mod in modules
    }
    warnings_by_mod: dict[str, list[str]] = {}
    for mod in modules:
        if mod.depends_on:
            continue
        haystack = "\n".join([*mod.interfaces, *mod.examples])
        found: list[str] = []
        for other_id, syms in defined_by_module.items():
            if other_id == mod.id:
                continue
            for sym in sorted(syms):
                if re.search(rf"\b{re.escape(sym)}\b", haystack):
                    found.append(
                        f"Interfaces/examples reference '{sym}' defined in '{other_id}', but Depends on is empty."
                    )
        if found:
            warnings_by_mod[mod.id] = found
    return warnings_by_mod


def _normalize_id_token(raw_id: str) -> str:
    cleaned = raw_id.strip().removesuffix(".md")
    return re.sub(r"[^A-Za-z0-9_-]+", "_", cleaned).strip("_")


def _detect_plan_cycle(modules: list[PlannedModule], existing_ids: set[str]) -> list[str]:
    plan_ids = {m.id for m in modules}
    valid_ids = plan_ids | existing_ids
    errors: list[str] = []

    adj: dict[str, list[str]] = {m.id: [] for m in modules}
    for mod in modules:
        for dep in mod.depends_on:
            dep_clean = dep.strip().removesuffix(".md")
            if dep_clean not in valid_ids:
                errors.append(
                    f"Module '{mod.id}' depends on unknown module '{dep_clean}'."
                )
            elif dep_clean == mod.id:
                errors.append(f"Module '{mod.id}' cannot depend on itself.")
            elif dep_clean in plan_ids:
                adj[mod.id].append(dep_clean)

    # DFS cycle detection across planned modules
    visiting: set[str] = set()
    visited: set[str] = set()

    def _dfs(node: str) -> list[str] | None:
        visiting.add(node)
        for nxt in adj.get(node, []):
            if nxt in visiting:
                return [nxt, node]
            if nxt not in visited:
                cyc = _dfs(nxt)
                if cyc is not None:
                    cyc.append(node)
                    return cyc
        visiting.remove(node)
        visited.add(node)
        return None

    for mod in modules:
        if mod.id not in visited:
            cyc = _dfs(mod.id)
            if cyc is not None:
                errors.append(f"Cyclic dependency detected in plan: {' -> '.join(reversed(cyc))}")
                break

    return errors


def _parse_allowed_import_tokens(raw_imports: list[str]) -> list[str]:
    tokens: list[str] = []
    for entry in raw_imports:
        cleaned = entry.split("(")[0].strip()
        if not cleaned or cleaned.lower() in {"(none)", "none", "stdlib only"}:
            continue
        for part in cleaned.split(","):
            tok = part.strip()
            if not tok:
                continue
            mod = re.split(r"[=<>!~;\s\[]", tok, maxsplit=1)[0].strip()
            if mod:
                tokens.append(mod)
    return tokens


def validate_feature_plan(
    plan: FeaturePlan,
    project_root: Path,
    config: LocalCodeConfig | None = None,
) -> PlanValidationResult:
    """Deterministically validate file counts, path jail, imports, acyclic deps, and examples."""
    root = project_root.resolve()
    cfg = config or LocalCodeConfig()

    errors: list[str] = []
    missing_deps: list[str] = []

    seen_ids: set[str] = set()
    for mod in plan.modules:
        if not mod.id.strip() or "/" in mod.id or "\\" in mod.id or ".." in mod.id:
            errors.append(f"Invalid module id: {mod.id!r}")
        if mod.id in seen_ids:
            errors.append(f"Duplicate module id in plan: {mod.id!r}")
        seen_ids.add(mod.id)

    try:
        existing_specs = {s.module_id for _, s in discover_module_specs(root)}
    except ModuleSpecError:
        existing_specs = set()
    existing_status_ids = set(load_status(root).get("modules", {}).keys())
    errors.extend(_detect_plan_cycle(plan.modules, existing_specs | existing_status_ids))

    deps = parse_project_dependencies(root)
    dep_imports = _dependency_import_names(deps)
    stdlib = get_stdlib_modules() | {"__future__"}
    context_map = load_context_map(root)
    _, cm_modules = _load_context_map_symbols(root, context_map, cfg.source_dirs)
    disk_modules = _discover_project_modules(root, cfg.source_dirs, cfg.exclude)

    # Include modules declared in earlier/existing specs as valid project modules
    planned_modules: set[str] = set()
    for mod in plan.modules:
        for f in mod.files:
            if f.action in {"create", "edit"}:
                try:
                    resolved = resolve_in_jail(root, f.path)
                    rel = resolved.relative_to(root)
                    for mname in _file_to_module_names(rel, cfg.source_dirs):
                        planned_modules.add(mname)
                        parts = mname.split(".")
                        for i in range(1, len(parts)):
                            planned_modules.add(".".join(parts[:i]))
                except PathJailError:
                    pass

    valid_project_modules = disk_modules | cm_modules | planned_modules

    for mod in plan.modules:
        prod_files = [f for f in mod.files if f.action in {"create", "edit"}]
        test_files = [f for f in mod.files if f.action == "tests"]

        if not (1 <= len(prod_files) <= 3):
            errors.append(
                f"Module '{mod.id}' must have 1 to 3 production files, got {len(prod_files)}."
            )
        if len(test_files) < 1:
            errors.append(f"Module '{mod.id}' must have at least 1 test file.")

        seen_paths: set[str] = set()
        for f in mod.files:
            norm_path = f.path.strip().replace("\\", "/")
            if norm_path in seen_paths:
                errors.append(f"Module '{mod.id}' lists duplicate file path {norm_path!r}.")
            seen_paths.add(norm_path)
            try:
                resolve_in_jail(root, norm_path)
            except PathJailError as exc:
                errors.append(f"Module '{mod.id}' file {f.path!r} escapes project root: {exc}")

        if not (3 <= len(mod.examples) <= 5):
            errors.append(
                f"Module '{mod.id}' must include 3 to 5 concrete examples, got {len(mod.examples)}."
            )
        if not mod.interfaces:
            errors.append(f"Module '{mod.id}' must define at least one interface.")
        if not mod.acceptance_criteria:
            errors.append(f"Module '{mod.id}' must define at least one acceptance criterion.")

        for imp in _parse_allowed_import_tokens(mod.allowed_imports):
            top = imp.split(".")[0]
            if (
                top in stdlib
                or top in dep_imports
                or imp in valid_project_modules
                or top in valid_project_modules
                or imp == "pytest"
            ):
                continue
            errors.append(
                f"Module '{mod.id}' declares undeclared or missing import '{imp}'."
            )
            if top not in missing_deps:
                missing_deps.append(top)

        if not any(mod.id in e for e in errors):
            try:
                rendered = render_module_spec_markdown(mod)
                parse_module_spec_text(rendered, module_id=mod.id)
            except ModuleSpecError as exc:
                errors.append(f"Module '{mod.id}' rendered spec invalid: {exc}")

    dep_warnings = detect_missing_plan_dependencies(plan.modules)
    return PlanValidationResult(
        valid=not errors,
        errors=errors,
        missing_dependencies=missing_deps,
        dependency_warnings=dep_warnings,
    )


def _one_line_bullet(text: str) -> str:
    """Escape embedded newlines so a single markdown bullet never spawns a stray `## ` heading."""
    return text.strip().replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def render_module_spec_markdown(mod: PlannedModule) -> str:
    """Render a validated PlannedModule into exact .agent/modules/NN_name.md format."""
    lines: list[str] = [
        f"# Module: {_one_line_bullet(mod.name)}",
        "## Goal",
        mod.goal.strip(),
        "## Files",
    ]
    for f in mod.files:
        lines.append(f"- {f.action}: {f.path.strip().replace('\\', '/')}")

    lines.append("## Allowed imports")
    if mod.allowed_imports:
        for imp in mod.allowed_imports:
            lines.append(f"- {_one_line_bullet(imp)}")
    else:
        lines.append("- (none)")

    lines.append("## Interfaces")
    for iface in mod.interfaces:
        lines.append(f"- {_one_line_bullet(iface)}")

    lines.append("## Depends on")
    if mod.depends_on:
        for dep in mod.depends_on:
            lines.append(f"- {_one_line_bullet(dep)}")
    else:
        lines.append("- (none)")

    lines.append("## Acceptance criteria")
    for crit in mod.acceptance_criteria:
        lines.append(f"- {_one_line_bullet(crit)}")

    lines.append("## Examples")
    for ex in mod.examples:
        lines.append(f"- {_one_line_bullet(ex)}")

    return "\n".join(lines) + "\n"


def _write_plan_log(log_dir: Path, step: int, label: str, messages: list[dict[str, str]], response: str) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{step:02d}_{label}.txt"
    lines = ["=== PROMPT ==="]
    for msg in messages:
        lines.append(f"[{msg.get('role', 'unknown')}]\n{msg.get('content', '')}")
    lines.append("\n=== RESPONSE ===")
    lines.append(response)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _invoke_structured_plan(
    client: Any,
    messages: list[dict[str, str]],
    config: LocalCodeConfig,
    log_dir: Path,
    step: int,
) -> FeaturePlan:
    if hasattr(client, "chat_structured"):
        return client.chat_structured(
            messages,
            FeaturePlan,
            num_ctx=config.num_ctx,
            num_predict=config.num_predict_planner,
            max_validation_retries=2,
            log_path=log_dir / f"{step:02d}_planner_schema.txt",
        )

    # Support FakeLLMClient in unit tests (which implements .chat(..., format_schema=...))
    schema = FeaturePlan.model_json_schema()
    conv = [dict(m) for m in messages]
    last_err = ""
    for attempt in range(3):
        raw = client.chat(
            conv,
            temperature=config.temperature_json,
            num_ctx=config.num_ctx,
            num_predict=config.num_predict_planner,
            format_schema=schema,
        )
        _write_plan_log(log_dir, step + attempt, "planner_schema", conv, raw)
        try:
            return FeaturePlan.model_validate_json(raw)
        except (ValidationError, json.JSONDecodeError) as exc:
            last_err = str(exc)
            if attempt >= 2:
                break
            conv.append({"role": "assistant", "content": raw})
            conv.append(
                {
                    "role": "user",
                    "content": f"Validation error: {last_err}. Return ONLY valid JSON matching the schema.",
                }
            )
    raise PlanValidationError(f"Planner JSON failed schema validation after retries: {last_err}")


def plan_feature(
    project_root: Path,
    feature_request: str,
    *,
    client: Any,
    app_config: LocalCodeConfig,
    confirm_dirty: Callable[[str], bool] | None = None,
    max_plan_retries: int = 2,
) -> FeaturePlan:
    """Run Planner + deterministic validator (without writing .agent/modules/ before approval)."""
    root = project_root.resolve()
    if not feature_request.strip():
        raise ValueError("Feature request must not be empty.")

    if is_git_repo(root) and is_dirty(root):
        reason = "Git working tree has uncommitted changes."
        if confirm_dirty is None or not confirm_dirty(reason):
            raise DirtyWorkingTreeError(
                f"{reason} Commit/stash changes or pass --yes-dirty to plan."
            )

    deps = parse_project_dependencies(root)
    deps_text = (
        "\n".join(f"- {d.name}{d.version_spec}" for d in deps)
        if deps
        else "- (none; Python stdlib only)"
    )

    spec_path = resolve_in_jail(root, ".agent/project_spec.md")
    proj_spec = spec_path.read_text(encoding="utf-8")[:1500] if spec_path.is_file() else ""
    tree_text = build_file_tree(root, exclude=app_config.exclude)
    sig_text = format_signatures_for_prompt(load_context_map(root))

    existing_ids: list[str] = []
    modules_dir = resolve_in_jail(root, ".agent/modules")
    if modules_dir.is_dir():
        existing_ids = [p.stem for p in sorted(modules_dir.glob("*.md"))]

    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=PLANNER_SYSTEM_PROMPT, trimmable=False),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="feature_request",
            content=(
                f"FEATURE REQUEST:\n{feature_request.strip()}\n\n"
                f"SOURCE_DIRS: {', '.join(app_config.source_dirs)}\n"
                f"TEST_DIRS: {', '.join(app_config.test_dirs)}\n"
                + (f"EXISTING MODULES: {', '.join(existing_ids)}" if existing_ids else "")
            ),
        ),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="declared_deps",
            content=f"DECLARED DEPENDENCIES:\n{deps_text}",
        ),
        ContextSection(
            priority=PRIORITY_SIGNATURES,
            name="context_map",
            content=f"EXISTING PROJECT SIGNATURES:\n{sig_text}" if sig_text else "",
        ),
        ContextSection(
            priority=PRIORITY_FILE_TREE,
            name="file_tree",
            content=f"PROJECT FILE TREE:\n{tree_text}",
        ),
        ContextSection(
            priority=PRIORITY_PROJECT_SPEC,
            name="project_spec",
            content=f"PROJECT SPEC:\n{proj_spec}" if proj_spec else "",
        ),
    ]
    packed = pack_context(sections, max_tokens=prompt_budget_for_ctx(app_config.num_ctx))
    user_prompt = "\n\n".join(sec.content for sec in packed.sections if sec.priority > PRIORITY_SYSTEM)

    messages: list[dict[str, str]] = [
        {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    log_dir = resolve_in_jail(root, f".agent/logs/plan-{stamp}")
    step = 1

    for attempt in range(max_plan_retries + 1):
        try:
            plan = _invoke_structured_plan(client, messages, app_config, log_dir, step)
        except OllamaError as exc:
            raise PlanValidationError(f"Planner failed: {exc}") from exc

        validation = validate_feature_plan(plan, root, app_config)
        _write_plan_log(
            log_dir,
            step + 10,
            f"plan_validation_{attempt + 1}",
            messages,
            json.dumps({"valid": validation.valid, "errors": validation.errors, "missing": validation.missing_dependencies}, indent=2),
        )
        if validation.valid:
            return plan

        # Fail fast if the plan relies on missing/undeclared external dependencies
        if validation.missing_dependencies:
            raise PlanValidationError(
                "Plan requires missing/undeclared dependencies: "
                + ", ".join(validation.missing_dependencies)
                + "\n"
                + "\n".join(validation.errors),
                errors=validation.errors,
                missing_dependencies=validation.missing_dependencies,
            )

        if attempt >= max_plan_retries:
            raise PlanValidationError(
                "Plan validation failed after retries:\n" + "\n".join(f"- {e}" for e in validation.errors),
                errors=validation.errors,
            )

        messages.append({"role": "assistant", "content": plan.model_dump_json()})
        messages.append(
            {
                "role": "user",
                "content": (
                    "Plan validator rejected the plan with these errors:\n"
                    + "\n".join(f"- {e}" for e in validation.errors)
                    + "\nFix all errors and output valid JSON."
                ),
            }
        )
        step += 1

    raise PlanValidationError("Plan validation failed.")


def write_approved_plan(project_root: Path, plan: FeaturePlan) -> list[Path]:
    """Write draft module specs to .agent/modules/<id>.md ONLY after human approval."""
    root = project_root.resolve()
    modules_dir = resolve_in_jail(root, ".agent/modules")
    modules_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for mod in plan.modules:
        safe_id = _normalize_id_token(mod.id)
        if not safe_id:
            raise PlanValidationError(f"Invalid module id: {mod.id!r}")
        spec_path = resolve_in_jail(root, f".agent/modules/{safe_id}.md")
        spec_path.write_text(render_module_spec_markdown(mod), encoding="utf-8")
        written.append(spec_path)
    return written
