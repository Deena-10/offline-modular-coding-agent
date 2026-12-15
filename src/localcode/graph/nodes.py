"""LangGraph node implementations for Phase 5 module build loop."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig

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
from localcode.import_validator import ImportValidationResult, validate_python_imports
from localcode.llm.client import OllamaError
from localcode.llm.prompts import (
    CODER_SYSTEM_PROMPT,
    FIXER_ESCALATE_SYSTEM_PROMPT,
    FIXER_SYSTEM_PROMPT,
    TESTER_SYSTEM_PROMPT,
)
from localcode.patcher import (
    PatchError,
    apply_search_replace,
    extract_code_block,
    write_whole_file,
)
from localcode.symbol_indexer import (
    format_signatures_for_prompt,
    index_python_file,
    load_context_map,
    update_context_map,
)
from localcode.test_runner import ErrorItem, TestResult, compute_error_hash, run_tests
from localcode.workspace import ModuleSpec, Workspace, resolve_in_jail, update_module_status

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
    err_hash = compute_error_hash("syntax", errors)
    return TestResult(
        passed=False,
        category="syntax",
        errors=errors,
        raw_tail="\n".join(e.message for e in errors),
        duration=0.0,
        error_hash=err_hash,
    ).model_dump()


def _format_deps_and_allowed(spec: ModuleSpec, project_root: Path) -> str:
    deps = parse_project_dependencies(project_root)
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
    merged_sigs: dict[str, dict[str, Any]] = {**context_map, **state.get("written_signatures", {})}
    sig_text = format_signatures_for_prompt(merged_sigs)

    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=CODER_SYSTEM_PROMPT, trimmable=False),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="module_spec",
            content=(
                f"TARGET FILE TO WRITE: {rel_path}\n"
                f"MODULE GOAL: {spec.goal}\n"
                "INTERFACES:\n" + "\n".join(f"- {i}" for i in spec.interfaces) + "\n"
                "ACCEPTANCE CRITERIA:\n" + "\n".join(f"- {c}" for c in spec.acceptance_criteria)
            ),
        ),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="allowed_imports",
            content=_format_deps_and_allowed(spec, root),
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
        {"role": "system", "content": CODER_SYSTEM_PROMPT},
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
                    "content": f"Format error: {exc}. Output ONLY one fenced ```python code block.",
                }
            )

    write_whole_file(workspace, rel_path, code, confirm_callback=confirm_cb)
    files_written = [*state["files_written"], rel_path]
    sig_entry = index_python_file(workspace.resolve(rel_path), root, source_dirs=app_config.source_dirs)
    written_sigs = {**state.get("written_signatures", {}), rel_path: sig_entry}

    val = validate_python_imports(
        code,
        root,
        allowed_imports=spec.allowed_imports,
        config=app_config,
        context_map={**context_map, **written_sigs},
        file_path=rel_path,
    )
    if val.missing_dependencies:
        return {
            "files_written": files_written,
            "current_file": rel_path,
            "pending_prod_files": remaining,
            "written_signatures": written_sigs,
            "step_counter": step,
            "status": "needs_user",
            "report": (
                f"Undeclared or missing dependencies in {rel_path}: "
                f"{', '.join(val.missing_dependencies)}"
            ),
        }

    if not val.valid:
        tr = _validation_to_test_result(rel_path, val)
        return {
            "files_written": files_written,
            "current_file": rel_path,
            "pending_prod_files": remaining,
            "written_signatures": written_sigs,
            "test_result": tr,
            "error_history": [*state["error_history"], tr["error_hash"]],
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

    sig_text = format_signatures_for_prompt(state.get("written_signatures", {}))
    if not sig_text:
        sig_text = "\n".join(f"- {i}" for i in spec.interfaces)

    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=TESTER_SYSTEM_PROMPT, trimmable=False),
        ContextSection(
            priority=PRIORITY_MODULE_SPEC,
            name="acceptance",
            content=(
                f"TARGET TEST FILE: {test_file}\n"
                f"MODULE GOAL: {spec.goal}\n"
                "ACCEPTANCE CRITERIA:\n" + "\n".join(f"- {c}" for c in spec.acceptance_criteria)
            ),
        ),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="allowed_imports",
            content=_format_deps_and_allowed(spec, root) + "\n- pytest",
        ),
        ContextSection(priority=PRIORITY_SIGNATURES, name="signatures", content=f"SIGNATURES:\n{sig_text}"),
        ContextSection(priority=PRIORITY_PROJECT_SPEC, name="project_spec", content=_read_project_spec_excerpt(root)),
    ]

    packed = pack_context(sections, max_tokens=prompt_budget_for_ctx(app_config.num_ctx))
    user_prompt = "\n\n".join(sec.content for sec in packed.sections if sec.priority > PRIORITY_SYSTEM)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": TESTER_SYSTEM_PROMPT},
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
                    "content": f"Format error: {exc}. Output ONLY one fenced ```python code block.",
                }
            )

    write_whole_file(workspace, test_file, code, confirm_callback=confirm_cb)
    files_written = [*state["files_written"], test_file]

    context_map = load_context_map(root)
    val = validate_python_imports(
        code,
        root,
        allowed_imports=[*spec.allowed_imports, "pytest"],
        config=app_config,
        context_map={**context_map, **state.get("written_signatures", {})},
        file_path=test_file,
    )
    if val.missing_dependencies:
        return {
            "files_written": files_written,
            "current_file": test_file,
            "step_counter": step,
            "status": "needs_user",
            "report": f"Undeclared dependencies in {test_file}: {', '.join(val.missing_dependencies)}",
        }
    if not val.valid:
        tr = _validation_to_test_result(test_file, val)
        return {
            "files_written": files_written,
            "current_file": test_file,
            "test_result": tr,
            "error_history": [*state["error_history"], tr["error_hash"]],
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
        return {
            "test_result": result.model_dump(),
            "step_counter": step,
            "status": "passing",
            "report": f"Module {state['module_id']} passed in {result.duration:.2f}s (retries: {state['retry_count']}).",
        }

    first_msg = result.errors[0].message if result.errors else result.category
    if result.category == "environment":
        return {
            "test_result": result.model_dump(),
            "step_counter": step,
            "status": "needs_user",
            "report": f"Environment error: {first_msg}",
        }

    new_history = [*state["error_history"], result.error_hash]
    if state["retry_count"] >= app_config.max_fix_retries:
        return {
            "test_result": result.model_dump(),
            "error_history": new_history,
            "step_counter": step,
            "status": "failed",
            "report": (
                f"Module {state['module_id']} failed after {state['retry_count']} fix attempts. "
                f"Last error ({result.category}): {first_msg}"
            ),
        }

    return {
        "test_result": result.model_dump(),
        "error_history": new_history,
        "step_counter": step,
        "status": "running",
    }


def fixer_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Fix first error cluster with SEARCH/REPLACE, escalating on repeated error hash."""
    client, app_config, workspace, confirm_cb = _get_runtime(config)
    root = workspace.project_root
    spec = ModuleSpec.model_validate(state["module_spec"])
    retry_num = state["retry_count"] + 1
    log_dir = Path(state["log_dir"])
    step = state["step_counter"]

    error_history = state["error_history"]
    same_error_twice = len(error_history) >= 2 and error_history[-1] == error_history[-2]
    escalate = same_error_twice

    test_res = state.get("test_result") or {}
    errors = test_res.get("errors") or []
    first_err = errors[0] if errors else {"file": "", "line": None, "message": test_res.get("raw_tail", "Unknown error")}
    target_rel = _choose_target_file(state, spec)
    target_resolved = workspace.resolve(target_rel)

    err_line = first_err.get("line") if str(first_err.get("file", "")).replace("\\", "/") == target_rel else None
    snippet = _extract_code_snippet(target_resolved, err_line)
    full_file = target_resolved.read_text(encoding="utf-8") if target_resolved.is_file() else ""
    sigs_text = format_signatures_for_prompt(state.get("written_signatures", {}))

    error_cluster_text = (
        f"CATEGORY: {test_res.get('category', 'test_failure')}\n"
        f"ERROR FILE: {first_err.get('file', '')}\n"
        f"ERROR LINE: {first_err.get('line', '')}\n"
        f"ERROR MESSAGE: {first_err.get('message', '')}\n"
        f"TRACEBACK TAIL:\n{str(test_res.get('raw_tail', ''))[-1200:]}"
    )

    if escalate:
        sys_prompt = FIXER_ESCALATE_SYSTEM_PROMPT
        history_text = "\n".join(f"- {h}" for h in state.get("fix_history", [])) or "- (none)"
        body_prompt = (
            f"TARGET FILE TO REGENERATE: {target_rel}\n"
            f"MODULE GOAL: {spec.goal}\n"
            f"FAILED APPROACHES:\n{history_text}\n\n"
            f"REPEATED ERROR:\n{error_cluster_text}\n\n"
            f"CURRENT FILE CONTENT:\n{full_file}"
        )
    else:
        sys_prompt = FIXER_SYSTEM_PROMPT
        body_prompt = (
            f"TARGET FILE TO PATCH: {target_rel}\n"
            f"FIRST ERROR CLUSTER:\n{error_cluster_text}\n\n"
            f"CODE AROUND ERROR:\n{snippet}"
        )

    sections = [
        ContextSection(priority=PRIORITY_SYSTEM, name="system", content=sys_prompt, trimmable=False),
        ContextSection(priority=PRIORITY_MODULE_SPEC, name="error_and_target", content=body_prompt),
        ContextSection(
            priority=PRIORITY_IMPORTS_AND_DEPS,
            name="allowed",
            content=_format_deps_and_allowed(spec, root) + ("\n- pytest" if target_rel in {tf.path for tf in spec.test_files} else ""),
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
    last_patch_err = ""
    for fmt_attempt in range(_MAX_FORMAT_RETRIES + 1):
        step += 1
        tag = "fixer_escalate" if escalate else "fixer"
        log_path = log_dir / f"{step:02d}_{tag}_attempt{retry_num}.txt"
        try:
            raw = _call_llm_with_log(
                client,
                messages,
                temperature=app_config.temperature_code,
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
                "report": f"Ollama error in Fixer attempt {retry_num}: {exc}",
            }

        try:
            if escalate:
                write_whole_file(
                    workspace,
                    target_rel,
                    raw,
                    from_fenced_response=True,
                    snapshot_tag=f"fix{retry_num}",
                    confirm_callback=confirm_cb,
                )
            else:
                apply_search_replace(
                    workspace,
                    target_rel,
                    raw,
                    snapshot_tag=f"fix{retry_num}",
                    confirm_callback=confirm_cb,
                )
            applied = True
            break
        except PatchError as exc:
            last_patch_err = str(exc)
            if fmt_attempt >= _MAX_FORMAT_RETRIES:
                break
            messages.append({"role": "assistant", "content": raw})
            expected_fmt = (
                "one fenced ```python code block" if escalate else "valid SEARCH/REPLACE blocks matching exact lines"
            )
            messages.append(
                {
                    "role": "user",
                    "content": f"Patch failed: {last_patch_err}\nRetry with {expected_fmt}.",
                }
            )

    if not applied:
        # Whole-file fallback for small files (<~80 lines) if SEARCH/REPLACE failed
        if not escalate and len(full_file.splitlines()) <= 80:
            step += 1
            messages.append(
                {
                    "role": "user",
                    "content": "SEARCH/REPLACE failed. Output the complete corrected file in ONE fenced ```python block.",
                }
            )
            try:
                raw_fallback = _call_llm_with_log(
                    client,
                    messages,
                    temperature=app_config.temperature_code,
                    num_ctx=app_config.num_ctx,
                    num_predict=app_config.num_predict_fixer,
                    log_path=log_dir / f"{step:02d}_fixer_fallback{retry_num}.txt",
                )
                write_whole_file(
                    workspace,
                    target_rel,
                    raw_fallback,
                    from_fenced_response=True,
                    snapshot_tag=f"fix{retry_num}_fb",
                    confirm_callback=confirm_cb,
                )
                applied = True
            except (OllamaError, PatchError) as exc:
                last_patch_err = str(exc)

    if not applied:
        return {
            "retry_count": retry_num,
            "escalated": state["escalated"] or escalate,
            "step_counter": step,
            "status": "failed",
            "report": f"Fixer failed to apply patch to {target_rel}: {last_patch_err}",
        }

    # Re-index if production file and validate imports
    written_sigs = dict(state.get("written_signatures", {}))
    is_prod = target_rel in {pf.path for pf in spec.production_files}
    if is_prod:
        written_sigs[target_rel] = index_python_file(
            workspace.resolve(target_rel), root, source_dirs=app_config.source_dirs
        )

    patched_code = workspace.read_text(target_rel)
    val = validate_python_imports(
        patched_code,
        root,
        allowed_imports=[*spec.allowed_imports, *(["pytest"] if not is_prod else [])],
        config=app_config,
        context_map={**load_context_map(root), **written_sigs},
        file_path=target_rel,
    )
    if val.missing_dependencies:
        return {
            "retry_count": retry_num,
            "escalated": state["escalated"] or escalate,
            "written_signatures": written_sigs,
            "step_counter": step,
            "status": "needs_user",
            "report": f"Undeclared dependencies after fix in {target_rel}: {', '.join(val.missing_dependencies)}",
        }

    attempt_note = (
        f"Attempt {retry_num} ({'escalated' if escalate else 'patch'} on {target_rel}, "
        f"hash={error_history[-1] if error_history else ''}): {first_err.get('message', '')[:120]}"
    )
    fix_history = [*state.get("fix_history", []), attempt_note]

    return {
        "retry_count": retry_num,
        "escalated": state["escalated"] or escalate,
        "written_signatures": written_sigs,
        "fix_history": fix_history,
        "step_counter": step,
        "current_file": target_rel,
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
        prod_paths = [pf.path for pf in spec.production_files if workspace.resolve(pf.path).is_file()]
        update_context_map(root, prod_paths, source_dirs=app_config.source_dirs)

        commit_sha = ""
        if is_git_repo(root):
            commit_sha = commit_module(root, spec.module_id)

        update_module_status(
            root,
            spec.module_id,
            "passing",
            last_error="",
            retry_count=state["retry_count"],
            duration=duration,
            branch=state.get("branch_name") or None,
            commit=commit_sha or None,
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
