"""LangGraph node implementations for Phase 5 module build loop."""

from __future__ import annotations

import ast
import difflib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from localcode.adapters import get_adapter
from localcode.budget import (
    PRIORITY_FILE_TREE,
    PRIORITY_IMPORTS_AND_DEPS,
    PRIORITY_MODULE_SPEC,
    PRIORITY_PROJECT_SPEC,
    PRIORITY_SIGNATURES,
    PRIORITY_SYSTEM,
    PRIORITY_TARGET_FILES,
    ContextSection,
    build_file_tree,
    pack_context,
    prompt_budget_for_ctx,
)
from localcode.config import LocalCodeConfig
from localcode.deps_parser import parse_project_dependencies
from localcode.git_ops import commit_module, is_git_repo
from localcode.graph.state import AgentState
from localcode.import_validator import (
    ImportValidationResult,
    UndefinedNameInfo,
    find_undefined_names,
    validate_python_imports,
)
from localcode.llm.client import OllamaError
from localcode.llm.prompts import (
    CODER_SYSTEM_PROMPT,
    FIXER_ESCALATE_SYSTEM_PROMPT,
    FIXER_SYSTEM_PROMPT,
    REVIEWER_SYSTEM_PROMPT,
    TESTER_SYSTEM_PROMPT,
)
from localcode.llm.schemas import ReviewResult
from localcode.patcher import (
    PatchError,
    PatchNoOpError,
    TestEditRejectedError,
    apply_blocks_to_text,
    apply_search_replace,
    ensure_future_imports_first,
    extract_code_block,
    merge_test_functions,
    parse_file_header,
    parse_search_replace_blocks,
    validate_test_edit,
    write_whole_file,
)
from localcode.symbol_indexer import (
    format_signatures_for_prompt,
    index_python_file,
    load_context_map,
    select_relevant_signatures,
    update_context_map,
)
from localcode.test_runner import ErrorItem, TestResult, compute_error_hash, run_tests
from localcode.workspace import (
    ModuleSpec,
    Workspace,
    resolve_dependency_files,
    resolve_in_jail,
    update_module_status,
)

_MAX_FORMAT_RETRIES = 2


def _get_runtime(config: RunnableConfig) -> tuple[Any, LocalCodeConfig, Workspace, Callable[[str], bool] | None]:
    cfg = config.get("configurable", {})
    return (
        cfg["client"],
        cfg["app_config"],
        cfg["workspace"],
        cfg.get("confirm_callback"),
    )


def _write_log(log_dir: Path, step: int, label: str, text: str) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{step:02d}_{label}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def _call_llm_with_log(
    client: Any,
    messages: list[dict[str, str]],
    *,
    temperature: float,
    num_ctx: int,
    num_predict: int,
    log_path: Path,
) -> str:
    response = client.chat(
        messages,
        temperature=temperature,
        num_ctx=num_ctx,
        num_predict=num_predict,
        log_path=log_path,
    )
    if not log_path.exists():
        # Ensure fake clients in tests also leave uniform prompt/response logs
        lines = ["=== PROMPT ==="]
        for msg in messages:
            lines.append(f"[{msg.get('role', 'unknown')}]\n{msg.get('content', '')}")
        lines.append("\n=== RESPONSE ===")
        lines.append(response)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return response


def _validation_to_test_result(
    rel_path: str,
    val: ImportValidationResult,
    undefined_names: list[UndefinedNameInfo] | None = None,
) -> dict[str, Any]:
    errors: list[ErrorItem] = []
    if val.syntax_error is not None:
        errors.append(
            ErrorItem(
                file=rel_path,
                line=val.syntax_error.line,
                message=f"SyntaxError: {val.syntax_error.message}",
            )
        )
    for viol in val.violations:
        errors.append(
            ErrorItem(
                file=rel_path,
                line=viol.line,
                message=viol.message,
            )
        )
    for undef in undefined_names or []:
        errors.append(
            ErrorItem(
                file=rel_path,
                line=undef.line,
                message=undef.message,
            )
        )
    err_hash = compute_error_hash("syntax", errors)
    return TestResult(
        passed=False,
        category="syntax",
        errors=errors,
        raw_tail="\n".join(e.message for e in errors),
        duration=0.0,
        error_hash=err_hash,
    ).model_dump()


def _extract_failing_test_function(
    project_root: Path,
    test_paths: list[str],
    first_err: dict[str, Any],
) -> str:
    """Extract the full source lines of the failing test function via ast."""
    err_file = str(first_err.get("file", "")).replace("\\", "/")
    target_test = err_file if err_file in test_paths else (test_paths[0] if test_paths else "")
    if not target_test:
        return ""
    resolved = resolve_in_jail(project_root, target_test)
    if not resolved.is_file():
        return ""

    source = resolved.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _extract_code_snippet(resolved, first_err.get("line"))

    raw_test_name = str(first_err.get("test_name") or "")
    func_short = raw_test_name.split("::")[-1].split("[")[0]
    err_line = first_err.get("line")

    lines = source.splitlines()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            matches_name = bool(func_short and node.name == func_short)
            matches_line = bool(
                isinstance(err_line, int)
                and node.lineno <= err_line <= (node.end_lineno or node.lineno)
            )
            if matches_name or matches_line:
                end = node.end_lineno or len(lines)
                numbered = [f"{i}: {lines[i - 1]}" for i in range(node.lineno, end + 1)]
                return f"# {target_test}\n" + "\n".join(numbered)

    return f"# {target_test}\n" + _extract_code_snippet(resolved, err_line)


def _build_relevant_signatures(
    project_root: Path,
    spec: ModuleSpec,
    written_signatures: dict[str, dict[str, Any]],
    *,
    exclude_path: str | None = None,
    source_dirs: tuple[str, ...] | list[str] = ("src",),
) -> str:
    context_map = load_context_map(project_root)
    dep_files = resolve_dependency_files(project_root, spec)
    extra_entries = dict(written_signatures)
    for dep_rel in dep_files:
        if dep_rel not in context_map and dep_rel not in extra_entries:
            try:
                dep_path = resolve_in_jail(project_root, dep_rel)
            except ValueError:
                continue
            if dep_path.is_file() and dep_path.suffix == ".py":
                extra_entries[dep_rel] = index_python_file(
                    dep_path, project_root, source_dirs=source_dirs
                )

    ref_text = "\n".join([spec.goal, *spec.interfaces, *spec.acceptance_criteria, *spec.examples])
    selected = select_relevant_signatures(
        context_map,
        allowed_imports=spec.allowed_imports,
        target_files=[pf.path for pf in spec.production_files],
        dependency_files=dep_files,
        reference_text=ref_text,
        extra_entries=extra_entries,
    )
    if exclude_path:
        selected = {k: v for k, v in selected.items() if k != exclude_path}
    return format_signatures_for_prompt(selected)


def _format_deps_and_allowed(spec: ModuleSpec, project_root: Path, *, language: str = "python") -> str:
    deps = get_adapter(language).parse_dependencies(project_root)
    lines = ["ALLOWED IMPORTS (from spec):"]
    lines.extend(f"- {imp}" for imp in spec.allowed_imports) if spec.allowed_imports else lines.append("- (stdlib only)")
    if deps:
        lines.append("\nDECLARED DEPENDENCIES:")
        lines.extend(f"- {d.name}{d.version_spec}" for d in deps)
    return "\n".join(lines)


def _read_project_spec_excerpt(project_root: Path) -> str:
    spec_path = resolve_in_jail(project_root, ".agent/project_spec.md")
    if not spec_path.is_file():
        return ""
    return spec_path.read_text(encoding="utf-8")[:1500]


def _extract_code_snippet(path: Path, center_line: int | None, radius: int = 15) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) <= 80 or center_line is None:
        numbered = [f"{idx + 1}: {ln}" for idx, ln in enumerate(lines)]
        return "\n".join(numbered)
    start = max(0, center_line - 1 - radius)
    end = min(len(lines), center_line + radius)
    numbered = [f"{idx + 1}: {lines[idx]}" for idx in range(start, end)]
    return "\n".join(numbered)


def _choose_target_file(state: AgentState, spec: ModuleSpec) -> str:
    test_result = state.get("test_result") or {}
    errors = test_result.get("errors") or []
    category = test_result.get("category", "test_failure")
    prod_paths = [pf.path for pf in spec.production_files]
    test_paths = [tf.path for tf in spec.test_files]

    if errors:
        err_file = str(errors[0].get("file", "")).replace("\\", "/")
        if err_file in prod_paths:
            return err_file
        if err_file in test_paths:
            msg = str(errors[0].get("message", ""))
            # Syntax/import/NameError in test file -> fix test file; assertion failure -> fix prod file
            if category == "syntax" or any(tok in msg for tok in ("NameError", "ImportError", "TypeError: missing")):
                return err_file
            return prod_paths[0]
    return prod_paths[0]


def load_context_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Initialize run log dir, validate spec files, and set human spec as the Phase 5 plan."""
    _, _, workspace, _ = _get_runtime(config)
    root = workspace.project_root
    spec = ModuleSpec.model_validate(state["module_spec"])
    log_dir = resolve_in_jail(root, f".agent/logs/{state['run_name']}/{spec.module_id}")
    log_dir.mkdir(parents=True, exist_ok=True)
    update_module_status(
        root,
        spec.module_id,
        "running",
        last_error="",
        retry_count=0,
        branch=state.get("branch_name") or None,
        files=[pf.path for pf in spec.production_files],
    )

    return {
        "plan": state["module_spec"],
        "pending_prod_files": [pf.path for pf in spec.production_files],
        "test_file": spec.test_files[0].path,
        "files_written": [],
        "written_signatures": {},
        "error_history": [],
        "fix_history": [],
        "retry_count": 0,
        "escalated": False,
        "test_edit_count": 0,
        "test_edited": False,
        "last_failure_reason": "",
        "status": "running",
        "log_dir": str(log_dir),
        "step_counter": 0,
    }


def coder_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Generate one production file per call, write via patcher, and validate imports."""
    client, app_config, workspace, confirm_cb = _get_runtime(config)
    root = workspace.project_root
    spec = ModuleSpec.model_validate(state["module_spec"])
    pending = list(state["pending_prod_files"])
    if not pending:
        return {}

    rel_path = pending[0]
    remaining = pending[1:]
    log_dir = Path(state["log_dir"])
    step = state["step_counter"]

    target_resolved = workspace.resolve(rel_path)
    existing_text = target_resolved.read_text(encoding="utf-8") if target_resolved.is_file() else ""

    context_map = load_context_map(root)
    sig_text = _build_relevant_signatures(
        root, spec, state.get("written_signatures", {}), source_dirs=app_config.source_dirs
    )

    adapter = get_adapter(app_config.language)
    prompts = adapter.get_prompts()
    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=prompts.coder_system, trimmable=False),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="module_spec",
            content=(
                f"TARGET FILE TO WRITE: {rel_path}\n"
                f"MODULE GOAL: {spec.goal}\n"
                "INTERFACES:\n" + "\n".join(f"- {i}" for i in spec.interfaces) + "\n"
                "ACCEPTANCE CRITERIA:\n" + "\n".join(f"- {c}" for c in spec.acceptance_criteria) + "\n"
                "EXAMPLES:\n" + "\n".join(f"- {ex}" for ex in spec.examples)
            ),
        ),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="allowed_imports",
            content=_format_deps_and_allowed(spec, root, language=app_config.language),
        ),
        ContextSection(priority=PRIORITY_SIGNATURES, name="signatures", content=f"SIGNATURES:\n{sig_text}" if sig_text else ""),
        ContextSection(priority=PRIORITY_FILE_TREE, name="file_tree", content=f"PROJECT FILES:\n{build_file_tree(root, exclude=app_config.exclude)}"),
        ContextSection(priority=PRIORITY_PROJECT_SPEC, name="project_spec", content=_read_project_spec_excerpt(root)),
    ]
    if existing_text:
        sections.append(
            ContextSection(
                priority=PRIORITY_TARGET_FILES,
                name="existing_file",
                content=f"EXISTING CONTENT OF {rel_path}:\n{existing_text}",
            )
        )

    packed = pack_context(sections, max_tokens=prompt_budget_for_ctx(app_config.num_ctx))
    user_prompt = "\n\n".join(sec.content for sec in packed.sections if sec.priority > PRIORITY_SYSTEM)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": prompts.coder_system},
        {"role": "user", "content": user_prompt},
    ]

    code = ""
    for fmt_attempt in range(_MAX_FORMAT_RETRIES + 1):
        step += 1
        log_path = log_dir / f"{step:02d}_coder_{Path(rel_path).stem}.txt"
        try:
            raw = _call_llm_with_log(
                client,
                messages,
                temperature=app_config.temperature_code,
                num_ctx=app_config.num_ctx,
                num_predict=app_config.num_predict_coder,
                log_path=log_path,
            )
        except OllamaError as exc:
            return {
                "current_file": rel_path,
                "step_counter": step,
                "status": "needs_user",
                "report": f"Ollama error in Coder for {rel_path}: {exc}",
            }

        try:
            code = extract_code_block(raw)
            break
        except PatchError as exc:
            if fmt_attempt >= _MAX_FORMAT_RETRIES:
                return {
                    "current_file": rel_path,
                    "step_counter": step,
                    "status": "failed",
                    "report": f"Coder output format failed for {rel_path}: {exc}",
                }
            messages.append({"role": "assistant", "content": raw})
            messages.append(
                {
                    "role": "user",
                    "content": f"Format error: {exc}. Output ONLY one fenced ```{adapter.name} code block.",
                }
            )

    write_whole_file(workspace, rel_path, code, confirm_callback=confirm_cb)
    files_written = [*state["files_written"], rel_path]
    sig_entry = adapter.index_file(workspace.resolve(rel_path), root, source_dirs=app_config.source_dirs)
    written_sigs = {**state.get("written_signatures", {}), rel_path: sig_entry}

    val = adapter.validate_imports(
        code,
        root,
        app_config,
        allowed_imports=spec.allowed_imports,
        context_map={**context_map, **written_sigs},
        target_rel_path=rel_path,
    )
    if val.missing_dependencies:
        return {
            "files_written": files_written,
            "current_file": rel_path,
            "pending_prod_files": remaining,
            "written_signatures": written_sigs,
            "step_counter": step,
            "status": "needs_user",
            "last_failure_reason": "import_error",
            "report": (
                f"Undeclared or missing dependencies in {rel_path}: "
                f"{', '.join(val.missing_dependencies)}"
            ),
        }

    undef_names = (
        find_undefined_names(code)
        if app_config.language == "python" and val.syntax_error is None
        else []
    )
    if not val.valid or undef_names:
        tr = _validation_to_test_result(rel_path, val, undef_names)
        return {
            "files_written": files_written,
            "current_file": rel_path,
            "pending_prod_files": remaining,
            "written_signatures": written_sigs,
            "test_result": tr,
            "error_history": [*state["error_history"], tr["error_hash"]],
            "last_failure_reason": "import_error" if not val.valid else "bad_code",
            "step_counter": step,
        }

    return {
        "files_written": files_written,
        "current_file": rel_path,
        "pending_prod_files": remaining,
        "written_signatures": written_sigs,
        "test_result": None,
        "step_counter": step,
    }


def tester_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Generate unit tests seeing ONLY acceptance criteria and public signatures (no bodies)."""
    client, app_config, workspace, confirm_cb = _get_runtime(config)
    root = workspace.project_root
    spec = ModuleSpec.model_validate(state["module_spec"])
    test_file = state["test_file"]
    log_dir = Path(state["log_dir"])
    step = state["step_counter"]

    sig_text = _build_relevant_signatures(
        root, spec, state.get("written_signatures", {}), source_dirs=app_config.source_dirs
    )
    if not sig_text:
        sig_text = "\n".join(f"- {i}" for i in spec.interfaces)

    adapter = get_adapter(app_config.language)
    prompts = adapter.get_prompts()
    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=prompts.tester_system, trimmable=False),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="acceptance",
            content=(
                f"TARGET TEST FILE: {test_file}\n"
                f"MODULE GOAL: {spec.goal}\n"
                "ACCEPTANCE CRITERIA:\n" + "\n".join(f"- {c}" for c in spec.acceptance_criteria) + "\n"
                "EXAMPLES (write concrete assertions for every example):\n"
                + "\n".join(f"- {ex}" for ex in spec.examples)
            ),
        ),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="allowed_imports",
            content=_format_deps_and_allowed(spec, root, language=app_config.language)
            + ("\n- pytest" if app_config.language == "python" else ""),
        ),
        ContextSection(priority=PRIORITY_SIGNATURES, name="signatures", content=f"SIGNATURES:\n{sig_text}"),
        ContextSection(priority=PRIORITY_PROJECT_SPEC, name="project_spec", content=_read_project_spec_excerpt(root)),
    ]

    packed = pack_context(sections, max_tokens=prompt_budget_for_ctx(app_config.num_ctx))
    user_prompt = "\n\n".join(sec.content for sec in packed.sections if sec.priority > PRIORITY_SYSTEM)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": prompts.tester_system},
        {"role": "user", "content": user_prompt},
    ]

    code = ""
    for fmt_attempt in range(_MAX_FORMAT_RETRIES + 1):
        step += 1
        log_path = log_dir / f"{step:02d}_tester_{Path(test_file).stem}.txt"
        try:
            raw = _call_llm_with_log(
                client,
                messages,
                temperature=app_config.temperature_code,
                num_ctx=app_config.num_ctx,
                num_predict=app_config.num_predict_tester,
                log_path=log_path,
            )
        except OllamaError as exc:
            return {
                "current_file": test_file,
                "step_counter": step,
                "status": "needs_user",
                "report": f"Ollama error in Tester for {test_file}: {exc}",
            }

        try:
            code = extract_code_block(raw)
            break
        except PatchError as exc:
            if fmt_attempt >= _MAX_FORMAT_RETRIES:
                return {
                    "current_file": test_file,
                    "step_counter": step,
                    "status": "failed",
                    "report": f"Tester output format failed for {test_file}: {exc}",
                }
            messages.append({"role": "assistant", "content": raw})
            messages.append(
                {
                    "role": "user",
                    "content": f"Format error: {exc}. Output ONLY one fenced ```{adapter.name} code block.",
                }
            )

    write_whole_file(workspace, test_file, code, confirm_callback=confirm_cb)
    files_written = [*state["files_written"], test_file]

    context_map = load_context_map(root)
    val = adapter.validate_imports(
        code,
        root,
        app_config,
        allowed_imports=[*spec.allowed_imports, *(["pytest"] if app_config.language == "python" else [])],
        context_map={**context_map, **state.get("written_signatures", {})},
        target_rel_path=test_file,
    )
    if val.missing_dependencies:
        return {
            "files_written": files_written,
            "current_file": test_file,
            "step_counter": step,
            "status": "needs_user",
            "last_failure_reason": "import_error",
            "report": f"Undeclared dependencies in {test_file}: {', '.join(val.missing_dependencies)}",
        }
    undef_names = (
        find_undefined_names(code)
        if app_config.language == "python" and val.syntax_error is None
        else []
    )
    if not val.valid or undef_names:
        tr = _validation_to_test_result(test_file, val, undef_names)
        return {
            "files_written": files_written,
            "current_file": test_file,
            "test_result": tr,
            "error_history": [*state["error_history"], tr["error_hash"]],
            "last_failure_reason": "import_error" if not val.valid else "bad_test",
            "step_counter": step,
        }

    return {
        "files_written": files_written,
        "current_file": test_file,
        "test_result": None,
        "step_counter": step,
    }


def test_runner_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Run pytest via test_runner, log output, and update error_history/status."""
    _, app_config, workspace, _ = _get_runtime(config)
    root = workspace.project_root
    log_dir = Path(state["log_dir"])
    step = state["step_counter"] + 1

    result = run_tests(app_config, root)
    log_body = (
        f"passed: {result.passed}\n"
        f"category: {result.category}\n"
        f"duration: {result.duration}s\n"
        f"error_hash: {result.error_hash}\n"
        f"errors: {[e.model_dump() for e in result.errors]}\n\n"
        f"=== RAW OUTPUT ===\n{result.raw_tail}\n"
    )
    _write_log(log_dir, step, "test_run", log_body)

    if result.passed:
        if app_config.reviewer_enabled and not state.get("review_done", False):
            return {
                "test_result": result.model_dump(),
                "step_counter": step,
                "status": "review",
                "last_failure_reason": "",
            }
        return {
            "test_result": result.model_dump(),
            "step_counter": step,
            "status": "passing",
            "last_failure_reason": "",
            "report": f"Module {state['module_id']} passed in {result.duration:.2f}s (retries: {state['retry_count']}).",
        }

    first_msg = result.errors[0].message if result.errors else result.category
    first_file = result.errors[0].file.replace("\\", "/") if result.errors else ""
    spec = ModuleSpec.model_validate(state["module_spec"])
    test_paths = {tf.path for tf in spec.test_files}
    prod_paths = {pf.path for pf in spec.production_files}

    if result.category == "timeout":
        reason = "timeout"
    elif result.category == "environment":
        reason = "import_error" if "No module named" in first_msg else "bad_code"
    elif result.category == "syntax":
        reason = "import_error"
    elif first_file in prod_paths:
        reason = "bad_code"
    elif first_file in test_paths and any(
        tok in first_msg for tok in ("NameError", "AttributeError", "TypeError", "SyntaxError")
    ):
        reason = "bad_test"
    else:
        reason = "bad_code"

    if result.category == "environment":
        return {
            "test_result": result.model_dump(),
            "step_counter": step,
            "status": "needs_user",
            "last_failure_reason": reason,
            "report": f"Environment error: {first_msg}",
        }

    new_history = [*state["error_history"], result.error_hash]
    if state["retry_count"] >= app_config.max_fix_retries:
        return {
            "test_result": result.model_dump(),
            "error_history": new_history,
            "step_counter": step,
            "status": "failed",
            "last_failure_reason": reason,
            "report": (
                f"Module {state['module_id']} failed after {state['retry_count']} fix attempts. "
                f"Last error ({result.category}): {first_msg}"
            ),
        }

    update_module_status(
        root,
        state["module_id"],
        "running",
        last_error=first_msg[:200],
        retry_count=state["retry_count"],
        branch=state.get("branch_name") or None,
    )
    return {
        "test_result": result.model_dump(),
        "error_history": new_history,
        "step_counter": step,
        "last_failure_reason": reason,
        "status": "running",
    }


def _is_small_patch_error(test_res: dict[str, Any], same_error_twice: bool) -> bool:
    """Use SEARCH/REPLACE only for small import/undefined-name/syntax errors."""
    if same_error_twice:
        return False
    if str(test_res.get("category", "")) == "syntax":
        return True
    errors = test_res.get("errors") or []
    msg = str(errors[0].get("message", "")) if errors else ""
    return any(tok in msg for tok in ("NameError:", "ImportError:", "ModuleNotFoundError:", "SyntaxError:"))


def _apply_fixer_patch(
    workspace: Workspace,
    chosen_rel: str,
    patch_body: str,
    *,
    is_regenerate: bool,
    is_test_target: bool,
    test_edit_count: int,
    snapshot_tag: str,
    confirm_cb: Callable[[str], bool] | None,
) -> tuple[str, str]:
    """Validate and apply a Fixer patch or whole-file regeneration, enforcing guards."""
    if is_test_target and test_edit_count >= 1:
        raise TestEditRejectedError(
            "Test edit limit (1 per module) already reached; fix the production file instead."
        )

    resolved = workspace.resolve(chosen_rel)
    existing = resolved.read_text(encoding="utf-8") if resolved.is_file() else ""

    if is_regenerate:
        candidate = extract_code_block(patch_body)
        if is_test_target and existing and resolved.suffix == ".py":
            candidate = merge_test_functions(existing, candidate)
        if resolved.suffix == ".py":
            candidate = ensure_future_imports_first(candidate)
        if existing and candidate.replace("\r\n", "\n").strip() == existing.replace("\r\n", "\n").strip():
            raise PatchNoOpError("No-op regeneration: output code is identical to the existing file.")
        if is_test_target:
            if resolved.suffix == ".py":
                validate_test_edit(existing, candidate)
            elif not candidate.strip():
                raise TestEditRejectedError("Rejected test edit: test file cannot be empty.")
        write_whole_file(
            workspace,
            chosen_rel,
            candidate,
            from_fenced_response=False,
            snapshot_tag=snapshot_tag,
            confirm_callback=confirm_cb,
            reject_noop=True,
        )
        return existing, candidate

    blocks = parse_search_replace_blocks(patch_body)
    candidate, _ = apply_blocks_to_text(existing, blocks)
    if resolved.suffix == ".py":
        candidate = ensure_future_imports_first(candidate)
    if candidate == existing:
        raise PatchNoOpError("No-op patch: replacement produced code identical to the existing file.")
    if is_test_target:
        if resolved.suffix == ".py":
            validate_test_edit(existing, candidate)
        elif not candidate.strip():
            raise TestEditRejectedError("Rejected test edit: test file cannot be empty.")
    apply_search_replace(
        workspace,
        chosen_rel,
        patch_body,
        snapshot_tag=snapshot_tag,
        confirm_callback=confirm_cb,
        reject_noop=True,
    )
    return existing, candidate


def fixer_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Patch small import/name errors, or regenerate failing file from scratch at temp 0.3."""
    client, app_config, workspace, confirm_cb = _get_runtime(config)
    root = workspace.project_root
    spec = ModuleSpec.model_validate(state["module_spec"])
    retry_num = state["retry_count"] + 1
    log_dir = Path(state["log_dir"])
    step = state["step_counter"]

    error_history = state["error_history"]
    same_error_twice = len(error_history) >= 2 and error_history[-1] == error_history[-2]

    prod_paths = [pf.path for pf in spec.production_files]
    test_paths = [tf.path for tf in spec.test_files]
    allowed_targets = [*prod_paths, *test_paths]

    test_res = state.get("test_result") or {}
    use_patch = _is_small_patch_error(test_res, same_error_twice)
    regenerate = not use_patch
    escalate = same_error_twice
    call_temp = app_config.temperature_code if use_patch else app_config.temperature_retry

    errors = test_res.get("errors") or []
    first_err = errors[0] if errors else {"file": "", "line": None, "message": test_res.get("raw_tail", "Unknown error")}
    target_rel = _choose_target_file(state, spec)
    target_resolved = workspace.resolve(target_rel)

    err_line = first_err.get("line") if str(first_err.get("file", "")).replace("\\", "/") == target_rel else None
    snippet = _extract_code_snippet(target_resolved, err_line)
    failing_test_body = _extract_failing_test_function(root, test_paths, first_err)
    sigs_text = _build_relevant_signatures(
        root,
        spec,
        state.get("written_signatures", {}),
        exclude_path=target_rel,
        source_dirs=app_config.source_dirs,
    )
    interfaces_text = "\n".join(f"- {i}" for i in spec.interfaces)
    acceptance_text = "\n".join(f"- {c}" for c in spec.acceptance_criteria)
    examples_text = "\n".join(f"- {ex}" for ex in spec.examples)
    test_edit_count = int(state.get("test_edit_count", 0))
    test_edit_note = (
        "TEST EDIT LIMIT REACHED (1/1): Edit production code only."
        if test_edit_count >= 1
        else f"Test files available ONLY if test contradicts ACCEPTANCE CRITERIA or EXAMPLES: {', '.join(test_paths)}"
    )

    error_cluster_text = (
        f"CATEGORY: {test_res.get('category', 'test_failure')}\n"
        f"ERROR FILE: {first_err.get('file', '')}\n"
        f"ERROR LINE: {first_err.get('line', '')}\n"
        f"ERROR MESSAGE: {first_err.get('message', '')}\n"
        f"TRACEBACK TAIL:\n{str(test_res.get('raw_tail', ''))[-1200:]}"
    )

    adapter = get_adapter(app_config.language)
    prompts = adapter.get_prompts()
    if regenerate:
        sys_prompt = prompts.fixer_escalate_system
        history_text = "\n".join(f"- {h}" for h in state.get("fix_history", [])) or "- (none)"
        current_code_block = f"CURRENT CODE ({target_rel}):\n{snippet}\n\n" if test_res.get("category") == "review" else ""
        body_prompt = (
            f"TARGET FILE TO REGENERATE: {target_rel}\n"
            f"{test_edit_note}\n"
            f"MODULE GOAL: {spec.goal}\n"
            f"INTERFACES:\n{interfaces_text}\n"
            f"ACCEPTANCE CRITERIA:\n{acceptance_text}\n"
            f"EXAMPLES:\n{examples_text}\n\n"
            f"FAILED APPROACHES:\n{history_text}\n\n"
            f"{current_code_block}"
            f"ERROR:\n{error_cluster_text}\n\n"
            + (f"FAILING TEST FUNCTION:\n{failing_test_body}" if failing_test_body else "")
        )
    else:
        sys_prompt = prompts.fixer_system
        body_prompt = (
            f"DEFAULT TARGET FILE TO PATCH: {target_rel}\n"
            f"{test_edit_note}\n"
            f"ACCEPTANCE CRITERIA:\n{acceptance_text}\n"
            f"EXAMPLES:\n{examples_text}\n\n"
            f"FIRST ERROR CLUSTER:\n{error_cluster_text}\n\n"
            + (f"FAILING TEST FUNCTION:\n{failing_test_body}\n\n" if failing_test_body else "")
            + f"CODE AROUND ERROR ({target_rel}):\n{snippet}"
        )

    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=sys_prompt, trimmable=False),
        ContextSection(priority=PRIORITY_MODULE_SPEC, name="error_and_target", content=body_prompt),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="allowed",
            content=_format_deps_and_allowed(spec, root) + "\n- pytest (for test files only)",
        ),
        ContextSection(priority=PRIORITY_SIGNATURES, name="signatures", content=f"SIGNATURES:\n{sigs_text}" if sigs_text else ""),
    ]
    packed = pack_context(sections, max_tokens=prompt_budget_for_ctx(app_config.num_ctx))
    user_prompt = "\n\n".join(sec.content for sec in packed.sections if sec.priority > PRIORITY_SYSTEM)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ]

    applied = False
    chosen_rel = target_rel
    last_patch_exc: Exception | None = None
    orig_text = ""
    new_text = ""

    for fmt_attempt in range(_MAX_FORMAT_RETRIES + 1):
        step += 1
        tag = "fixer_regen" if regenerate else "fixer_patch"
        log_path = log_dir / f"{step:02d}_{tag}_attempt{retry_num}.txt"
        try:
            raw = _call_llm_with_log(
                client,
                messages,
                temperature=call_temp,
                num_ctx=app_config.num_ctx,
                num_predict=app_config.num_predict_fixer,
                log_path=log_path,
            )
        except OllamaError as exc:
            return {
                "retry_count": retry_num,
                "escalated": state["escalated"] or escalate,
                "step_counter": step,
                "status": "needs_user",
                "last_failure_reason": "bad_code",
                "report": f"Ollama error in Fixer attempt {retry_num}: {exc}",
            }

        override_rel, patch_body = parse_file_header(raw, allowed_targets)
        chosen_rel = override_rel or target_rel
        is_test_target = chosen_rel in test_paths

        try:
            orig_text, new_text = _apply_fixer_patch(
                workspace,
                chosen_rel,
                patch_body,
                is_regenerate=regenerate,
                is_test_target=is_test_target,
                test_edit_count=test_edit_count,
                snapshot_tag=f"fix{retry_num}",
                confirm_cb=confirm_cb,
            )
            applied = True
            break
        except PatchError as exc:
            last_patch_exc = exc
            if fmt_attempt >= _MAX_FORMAT_RETRIES:
                break
            messages.append({"role": "assistant", "content": raw})
            expected_fmt = (
                "one fenced ```python code block" if regenerate else "valid SEARCH/REPLACE blocks matching exact lines"
            )
            messages.append(
                {
                    "role": "user",
                    "content": f"Patch rejected: {exc}\nRetry with {expected_fmt} making a real, valid change.",
                }
            )

    if not applied:
        # Whole-file fallback for small files (<~80 lines) if SEARCH/REPLACE failed
        fallback_resolved = workspace.resolve(chosen_rel)
        fallback_content = fallback_resolved.read_text(encoding="utf-8") if fallback_resolved.is_file() else ""
        if use_patch and len(fallback_content.splitlines()) <= 80:
            step += 1
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"SEARCH/REPLACE failed. Output optional `FILE: {chosen_rel}` and the complete "
                        f"corrected file in ONE fenced ```{adapter.name} block."
                    ),
                }
            )
            try:
                raw_fallback = _call_llm_with_log(
                    client,
                    messages,
                    temperature=app_config.temperature_retry,
                    num_ctx=app_config.num_ctx,
                    num_predict=app_config.num_predict_fixer,
                    log_path=log_dir / f"{step:02d}_fixer_fallback{retry_num}.txt",
                )
                override_fb, body_fb = parse_file_header(raw_fallback, allowed_targets)
                chosen_rel = override_fb or chosen_rel
                orig_text, new_text = _apply_fixer_patch(
                    workspace,
                    chosen_rel,
                    body_fb,
                    is_regenerate=True,
                    is_test_target=(chosen_rel in test_paths),
                    test_edit_count=test_edit_count,
                    snapshot_tag=f"fix{retry_num}_fb",
                    confirm_cb=confirm_cb,
                )
                applied = True
            except (OllamaError, PatchError) as exc:
                last_patch_exc = exc

    if not applied:
        fail_reason = "fixer_no_change" if isinstance(last_patch_exc, PatchNoOpError) else "patch_failed"
        return {
            "retry_count": retry_num,
            "escalated": state["escalated"] or escalate,
            "step_counter": step,
            "status": "failed",
            "last_failure_reason": fail_reason,
            "report": f"Fixer failed to apply patch to {chosen_rel}: {last_patch_exc}",
        }

    is_test_target = chosen_rel in test_paths
    test_edited = bool(state.get("test_edited", False))
    if is_test_target:
        test_edit_count += 1
        test_edited = True
        diff_lines = list(
            difflib.unified_diff(
                orig_text.splitlines(),
                new_text.splitlines(),
                fromfile=f"a/{chosen_rel}",
                tofile=f"b/{chosen_rel}",
                lineterm="",
            )
        )
        step += 1
        _write_log(
            log_dir,
            step,
            "test_edit",
            f"target: {chosen_rel}\nattempt: {retry_num}\n\n" + "\n".join(diff_lines) + "\n",
        )

    # Re-index if production file and validate imports/names
    written_sigs = dict(state.get("written_signatures", {}))
    is_prod = chosen_rel in prod_paths
    if is_prod:
        written_sigs[chosen_rel] = adapter.index_file(
            workspace.resolve(chosen_rel), root, source_dirs=app_config.source_dirs
        )

    patched_code = workspace.read_text(chosen_rel)
    val = adapter.validate_imports(
        patched_code,
        root,
        app_config,
        allowed_imports=[*spec.allowed_imports, *(["pytest"] if not is_prod else [])],
        context_map={**load_context_map(root), **written_sigs},
        target_rel_path=chosen_rel,
    )
    if val.missing_dependencies:
        return {
            "retry_count": retry_num,
            "escalated": state["escalated"] or escalate,
            "written_signatures": written_sigs,
            "test_edit_count": test_edit_count,
            "test_edited": test_edited,
            "step_counter": step,
            "status": "needs_user",
            "last_failure_reason": "import_error",
            "report": f"Undeclared dependencies after fix in {chosen_rel}: {', '.join(val.missing_dependencies)}",
        }

    attempt_note = (
        f"Attempt {retry_num} ({'regen' if regenerate else 'patch'} on {chosen_rel}, "
        f"hash={error_history[-1] if error_history else ''}): {first_err.get('message', '')[:120]}"
    )
    fix_history = [*state.get("fix_history", []), attempt_note]
    update_module_status(
        root,
        spec.module_id,
        "running",
        last_error=str(first_err.get("message", ""))[:200],
        retry_count=retry_num,
        branch=state.get("branch_name") or None,
    )

    return {
        "retry_count": retry_num,
        "escalated": state["escalated"] or escalate,
        "written_signatures": written_sigs,
        "fix_history": fix_history,
        "test_edit_count": test_edit_count,
        "test_edited": test_edited,
        "step_counter": step,
        "current_file": chosen_rel,
    }


def _invoke_review_json(
    client: Any,
    messages: list[dict[str, str]],
    app_config: LocalCodeConfig,
    log_path: Path,
) -> ReviewResult:
    if hasattr(client, "chat_structured"):
        return client.chat_structured(
            messages,
            ReviewResult,
            num_ctx=app_config.num_ctx,
            num_predict=app_config.num_predict_reviewer,
            max_validation_retries=2,
            log_path=log_path,
        )

    schema = ReviewResult.model_json_schema()
    conv = [dict(m) for m in messages]
    last_err = ""
    for attempt in range(3):
        raw = _call_llm_with_log(
            client,
            conv,
            temperature=app_config.temperature_json,
            num_ctx=app_config.num_ctx,
            num_predict=app_config.num_predict_reviewer,
            log_path=log_path.with_name(f"{log_path.stem}_try{attempt + 1}{log_path.suffix}"),
        )
        try:
            return ReviewResult.model_validate_json(raw)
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
    raise OllamaError(f"Reviewer JSON failed validation after retries: {last_err}")


def reviewer_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Optional post-test acceptance-criteria reviewer (max 1 review + at most 1 fix pass)."""
    client, app_config, workspace, _ = _get_runtime(config)
    root = workspace.project_root
    spec = ModuleSpec.model_validate(state["module_spec"])
    log_dir = Path(state["log_dir"])
    step = state["step_counter"] + 1

    code_chunks: list[str] = []
    prod_paths = [pf.path for pf in spec.production_files]
    for rel_path in prod_paths:
        resolved = workspace.resolve(rel_path)
        if resolved.is_file():
            code_chunks.append(f"### {rel_path}\n{resolved.read_text(encoding='utf-8')}")

    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=REVIEWER_SYSTEM_PROMPT, trimmable=False),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="acceptance",
            content=(
                f"MODULE: {spec.module_id}\n"
                f"GOAL: {spec.goal}\n"
                "ACCEPTANCE CRITERIA:\n" + "\n".join(f"- {c}" for c in spec.acceptance_criteria) + "\n"
                "EXAMPLES:\n" + "\n".join(f"- {ex}" for ex in spec.examples)
            ),
        ),
        ContextSection(
            priority=PRIORITY_TARGET_FILES,
            name="code",
            content="PRODUCTION CODE:\n" + "\n\n".join(code_chunks),
        ),
    ]
    packed = pack_context(sections, max_tokens=prompt_budget_for_ctx(app_config.num_ctx))
    user_prompt = "\n\n".join(sec.content for sec in packed.sections if sec.priority > PRIORITY_SYSTEM)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": REVIEWER_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    prior_test_res = state.get("test_result") or {}
    duration = float(prior_test_res.get("duration", 0.0) or 0.0)

    try:
        review = _invoke_review_json(client, messages, app_config, log_dir / f"{step:02d}_reviewer.txt")
    except OllamaError:
        return {
            "review_done": True,
            "step_counter": step,
            "status": "passing",
            "report": (
                f"Module {state['module_id']} passed in {duration:.2f}s "
                f"(retries: {state['retry_count']}; reviewer skipped on error)."
            ),
        }

    _write_log(
        log_dir,
        step,
        "reviewer_result",
        review.model_dump_json(indent=2) + "\n",
    )

    if review.approved:
        return {
            "review_done": True,
            "step_counter": step,
            "status": "passing",
            "report": (
                f"Module {state['module_id']} passed in {duration:.2f}s "
                f"(retries: {state['retry_count']}; reviewer approved)."
            ),
        }

    missing_summary = "; ".join(review.missing_requirements) or "acceptance criteria check failed"
    patch_note = review.patch_instructions.strip() or missing_summary
    review_msg = f"Reviewer missing requirements: {missing_summary}. Patch: {patch_note}"
    review_err = ErrorItem(file=prod_paths[0], line=1, message=review_msg)
    review_hash = f"review_{compute_error_hash('review', [review_err])}"
    review_tr = TestResult(
        passed=False,
        category="review",
        errors=[review_err],
        raw_tail=review_msg,
        duration=duration,
        error_hash=review_hash,
    ).model_dump()

    return {
        "review_done": True,
        "step_counter": step,
        "status": "running",
        "test_result": review_tr,
        "error_history": [*state.get("error_history", []), review_hash],
        "last_failure_reason": "bad_code",
    }


def finalizer_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Update context_map.json, status.json, git commit on pass, or write failure report."""
    _, app_config, workspace, _ = _get_runtime(config)
    root = workspace.project_root
    spec = ModuleSpec.model_validate(state["module_spec"])
    status = state["status"]
    test_res = state.get("test_result") or {}
    duration = float(test_res.get("duration", 0.0) or 0.0)

    if status == "passing":
        adapter = get_adapter(app_config.language)
        prod_paths = [pf.path for pf in spec.production_files if workspace.resolve(pf.path).is_file()]
        adapter.update_context_map(
            root,
            files=prod_paths,
            source_dirs=app_config.source_dirs,
            exclude=app_config.exclude,
        )

        commit_sha = ""
        if is_git_repo(root):
            candidate_paths = list(
                dict.fromkeys(
                    [
                        *state.get("files_written", []),
                        *(pf.path for pf in spec.production_files),
                        *(tf.path for tf in spec.test_files),
                    ]
                )
            )
            existing_commit_paths = [p for p in candidate_paths if workspace.resolve(p).exists()]
            commit_sha = commit_module(
                root,
                spec.module_id,
                paths=existing_commit_paths or None,
            )

        update_module_status(
            root,
            spec.module_id,
            "passing",
            last_error="",
            retry_count=state["retry_count"],
            duration=duration,
            branch=state.get("branch_name") or None,
            commit=commit_sha or None,
            files=prod_paths,
        )
        return {"commit_sha": commit_sha, "status": "passing"}

    # Failed or needs_user: keep files on branch, write human-readable report
    final_status = status if status in {"failed", "needs_user"} else "failed"
    history_dir = resolve_in_jail(root, ".agent/history")
    history_dir.mkdir(parents=True, exist_ok=True)
    report_path = resolve_in_jail(root, f".agent/history/{spec.module_id}_report.md")
    report_content = (
        f"# Module Report: {spec.module_id}\n\n"
        f"- Status: {final_status}\n"
        f"- Retries: {state['retry_count']}\n"
        f"- Escalated: {state.get('escalated', False)}\n"
        f"- Summary: {state.get('report', '')}\n\n"
        f"## Error History\n"
        + "\n".join(f"- `{h}`" for h in state.get("error_history", []))
        + "\n\n## Fix Attempts\n"
        + "\n".join(f"- {a}" for a in state.get("fix_history", []))
        + "\n"
    )
    report_path.write_text(report_content, encoding="utf-8")

    update_module_status(
        root,
        spec.module_id,
        final_status,
        last_error=state.get("report", ""),
        retry_count=state["retry_count"],
        duration=duration,
        branch=state.get("branch_name") or None,
    )
    return {"status": final_status}
