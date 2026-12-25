"""SEARCH/REPLACE parser/applier, whole-file writer, line-ending preservation, and snapshots."""

from __future__ import annotations

import ast
import re
import textwrap
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

from localcode.audit_log import append_audit_event
from localcode.workspace import Workspace, resolve_in_jail

_FENCED_BLOCK_RE = re.compile(r"```(?:[A-Za-z0-9_+-]+)?[ \t]*\r?\n(.*?)```", re.DOTALL)
_SEARCH_MARKER = "<<<<<<< SEARCH"
_DIVIDER_MARKER = "======="
_REPLACE_MARKER = ">>>>>>> REPLACE"


class PatchError(ValueError):
    """Base exception for patch parsing and application errors."""


class PatchFormatError(PatchError):
    """Raised when model output is not valid fenced code or SEARCH/REPLACE blocks."""


class PatchApplyError(PatchError):
    """Raised when one or more SEARCH/REPLACE blocks fail to match atomically."""


class PatchNoOpError(PatchApplyError):
    """Raised when a patch or regeneration makes no effective change."""


class TestEditRejectedError(PatchError):
    """Raised when a test-file edit weakens tests, adds skip/xfail, or becomes trivial."""

    __test__ = False


class SearchReplaceBlock(BaseModel):
    """Single Aider-style SEARCH/REPLACE edit block."""

    search: str
    replace: str


class PatchResult(BaseModel):
    """Outcome of applying a whole-file write or SEARCH/REPLACE patch."""

    path: Path
    snapshot_path: Path | None = None
    blocks_applied: int = 0
    line_ending: str = "\n"


def detect_line_ending(text: str) -> str:
    """Detect CRLF vs LF from existing text (defaults to LF)."""
    if "\r\n" in text:
        return "\r\n"
    return "\n"


_FUTURE_IMPORT_RE = re.compile(r"^from\s+__future__\s+import\s+.+$")


def ensure_future_imports_first(code: str) -> str:
    """Ensure top-level `from __future__ import ...` lines precede all other imports/code."""
    if "__future__" not in code:
        return code

    line_ending = detect_line_ending(code)
    lines = code.replace("\r\n", "\n").split("\n")

    # Skip leading blanks, comments, and optional module docstring
    idx = 0
    while idx < len(lines):
        stripped = lines[idx].strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue
        if idx == 0 or all(not ln.strip() or ln.strip().startswith("#") for ln in lines[:idx]):
            for quote in ('"""', "'''"):
                if stripped.startswith(quote):
                    rest = stripped[3:]
                    if quote in rest:
                        idx += 1
                        break
                    idx += 1
                    while idx < len(lines) and quote not in lines[idx]:
                        idx += 1
                    if idx < len(lines):
                        idx += 1
                    break
            else:
                break
            continue
        break

    insert_at = idx
    future_indices: list[int] = [
        i for i in range(insert_at, len(lines)) if _FUTURE_IMPORT_RE.match(lines[i])
    ]
    if not future_indices:
        return code

    # Check if any non-blank, non-comment, non-future line precedes a future import
    needs_reorder = any(
        lines[j].strip()
        and not lines[j].strip().startswith("#")
        and not _FUTURE_IMPORT_RE.match(lines[j])
        for j in range(insert_at, max(future_indices))
    )
    if not needs_reorder:
        return code

    future_lines = [lines[i] for i in future_indices]
    remaining = [ln for i, ln in enumerate(lines) if i not in set(future_indices)]
    # Collapse duplicate blank lines where future import was removed
    new_lines = remaining[:insert_at] + future_lines
    tail = remaining[insert_at:]
    if tail and tail[0].strip():
        new_lines.append("")
    new_lines.extend(tail)

    result_lf = "\n".join(new_lines)
    return result_lf.replace("\n", "\r\n") if line_ending == "\r\n" else result_lf


def _read_exact_text(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def _write_exact_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(content)


def create_snapshot(
    project_root: Path,
    target_path: Path,
    *,
    tag: str | None = None,
) -> Path | None:
    """Save a byte-preserving snapshot of target_path in .agent/history/ if it exists."""
    root = project_root.resolve()
    resolved_target = resolve_in_jail(root, target_path)
    if not resolved_target.is_file():
        return None

    rel = resolved_target.relative_to(root)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    prefix = f"{tag}_{stamp}" if tag else stamp
    flat_name = "__".join(rel.parts)
    snapshot_rel = Path(".agent") / "history" / f"{prefix}__{flat_name}"
    snapshot_path = resolve_in_jail(root, snapshot_rel)

    original = _read_exact_text(resolved_target)
    _write_exact_text(snapshot_path, original)
    return snapshot_path


def extract_code_block(response: str) -> str:
    """Extract code from exactly one fenced markdown code block."""
    matches = _FENCED_BLOCK_RE.findall(response)
    if len(matches) != 1:
        raise PatchFormatError(
            f"Expected exactly 1 fenced code block, found {len(matches)}."
        )
    code = matches[0]
    if not code.strip():
        raise PatchFormatError("Fenced code block is empty.")
    return code


def parse_search_replace_blocks(text: str) -> list[SearchReplaceBlock]:
    """Parse Aider-style SEARCH/REPLACE blocks from model output."""
    normalized = text.replace("\r\n", "\n")
    lines = normalized.split("\n")

    blocks: list[SearchReplaceBlock] = []
    idx = 0
    while idx < len(lines):
        if lines[idx].strip() != _SEARCH_MARKER:
            idx += 1
            continue

        idx += 1
        search_lines: list[str] = []
        while idx < len(lines) and lines[idx].strip() != _DIVIDER_MARKER:
            if lines[idx].strip() == _SEARCH_MARKER:
                raise PatchFormatError("Nested or unclosed SEARCH block before '======='.")
            search_lines.append(lines[idx])
            idx += 1

        if idx >= len(lines):
            raise PatchFormatError("Unclosed SEARCH block: missing '======='.")

        idx += 1  # skip =======
        replace_lines: list[str] = []
        while idx < len(lines) and lines[idx].strip() != _REPLACE_MARKER:
            if lines[idx].strip() in {_SEARCH_MARKER, _DIVIDER_MARKER}:
                raise PatchFormatError("Malformed REPLACE section before '>>>>>>> REPLACE'.")
            replace_lines.append(lines[idx])
            idx += 1

        if idx >= len(lines):
            raise PatchFormatError("Unclosed REPLACE block: missing '>>>>>>> REPLACE'.")

        search_text = "\n".join(search_lines)
        if not search_text.strip():
            raise PatchFormatError("SEARCH block must not be empty.")

        replace_text = "\n".join(replace_lines)
        blocks.append(SearchReplaceBlock(search=search_text, replace=replace_text))
        idx += 1

    if not blocks:
        raise PatchFormatError("No SEARCH/REPLACE blocks found in patch text.")
    return blocks


def _leading_ws(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def _reindent_replacement(
    replace_lines: list[str],
    search_lines: list[str],
    matched_lines: list[str],
) -> list[str]:
    """Adjust replacement indentation when matched window had shifted base indentation."""
    search_non_empty = next((ln for ln in search_lines if ln.strip()), "")
    match_non_empty = next((ln for ln in matched_lines if ln.strip()), "")
    search_indent = _leading_ws(search_non_empty)
    match_indent = _leading_ws(match_non_empty)
    if search_indent == match_indent:
        return replace_lines

    dedented = textwrap.dedent("\n".join(replace_lines)).split("\n")
    return [f"{match_indent}{ln}" if ln.strip() else "" for ln in dedented]


def _find_match_index(
    file_lines: list[str],
    search_lines: list[str],
) -> tuple[int, bool]:
    """Find unique match index for search_lines in file_lines.

    Returns (start_index, used_indent_normalization).
    """
    n = len(search_lines)
    if n == 0 or n > len(file_lines):
        raise PatchApplyError("SEARCH block is longer than target file or empty.")

    # 1. Exact line match
    exact_hits = [i for i in range(len(file_lines) - n + 1) if file_lines[i : i + n] == search_lines]
    if len(exact_hits) == 1:
        return exact_hits[0], False
    if len(exact_hits) > 1:
        raise PatchApplyError(
            f"Ambiguous SEARCH block (matched {len(exact_hits)} locations); provide more context."
        )

    # 2. Trailing-whitespace tolerant match
    search_rstrip = [ln.rstrip() for ln in search_lines]
    rstrip_hits = [
        i
        for i in range(len(file_lines) - n + 1)
        if [ln.rstrip() for ln in file_lines[i : i + n]] == search_rstrip
    ]
    if len(rstrip_hits) == 1:
        return rstrip_hits[0], False
    if len(rstrip_hits) > 1:
        raise PatchApplyError(
            f"Ambiguous whitespace-tolerant SEARCH block ({len(rstrip_hits)} matches)."
        )

    # 3. Indentation-normalized match (requires at least one non-empty search line)
    if any(ln.strip() for ln in search_lines):
        search_strip = [ln.strip() for ln in search_lines]
        strip_hits = [
            i
            for i in range(len(file_lines) - n + 1)
            if [ln.strip() for ln in file_lines[i : i + n]] == search_strip
        ]
        if len(strip_hits) == 1:
            return strip_hits[0], True
        if len(strip_hits) > 1:
            raise PatchApplyError(
                f"Ambiguous indentation-normalized SEARCH block ({len(strip_hits)} matches)."
            )

    preview = "\n".join(search_lines[:5])
    raise PatchApplyError(f"SEARCH block did not match target file:\n{preview}")


def apply_blocks_to_text(original_text: str, blocks: list[SearchReplaceBlock]) -> tuple[str, str]:
    """Apply blocks atomically to original_text in memory, preserving CRLF or LF."""
    line_ending = detect_line_ending(original_text)
    working_lines = original_text.replace("\r\n", "\n").split("\n")

    for block_idx, block in enumerate(blocks, start=1):
        search_lines = block.search.replace("\r\n", "\n").split("\n")
        replace_lines = (
            [] if block.replace == "" else block.replace.replace("\r\n", "\n").split("\n")
        )
        try:
            start, indent_shifted = _find_match_index(working_lines, search_lines)
        except PatchApplyError as exc:
            raise PatchApplyError(f"Block {block_idx} failed: {exc}") from exc

        matched = working_lines[start : start + len(search_lines)]
        if indent_shifted and replace_lines:
            replace_lines = _reindent_replacement(replace_lines, search_lines, matched)

        working_lines[start : start + len(search_lines)] = replace_lines

    result_lf = "\n".join(working_lines)
    final_text = result_lf.replace("\n", "\r\n") if line_ending == "\r\n" else result_lf
    return final_text, line_ending


def apply_search_replace(
    workspace: Workspace,
    target: str | Path,
    patch_text: str,
    *,
    snapshot_tag: str | None = None,
    confirm_callback: Callable[[str], bool] | None = None,
    reject_noop: bool = True,
) -> PatchResult:
    """Parse and atomically apply SEARCH/REPLACE blocks to an existing jailed file."""
    resolved = workspace.resolve(target)
    if not resolved.is_file():
        raise FileNotFoundError(f"Target file does not exist: {resolved}")

    blocks = parse_search_replace_blocks(patch_text)
    original_text = _read_exact_text(resolved)
    updated_text, line_ending = apply_blocks_to_text(original_text, blocks)
    if resolved.suffix == ".py":
        updated_text = ensure_future_imports_first(updated_text)
    if reject_noop and updated_text == original_text:
        raise PatchNoOpError(
            "No-op patch: replacement produced code identical to the existing file."
        )

    # Check write permission before creating snapshot or modifying file
    reason = workspace.requires_write_confirmation(resolved)
    if reason is not None:
        if confirm_callback is None or not confirm_callback(reason):
            from localcode.workspace import WriteConfirmationRequired

            raise WriteConfirmationRequired(f"Confirmation required: {reason}")

    snapshot_path = create_snapshot(workspace.project_root, resolved, tag=snapshot_tag)
    _write_exact_text(resolved, updated_text)
    append_audit_event(
        workspace.project_root,
        "file_write",
        path=resolved.relative_to(workspace.project_root).as_posix(),
        mode="patch",
        blocks=len(blocks),
    )
    return PatchResult(
        path=resolved,
        snapshot_path=snapshot_path,
        blocks_applied=len(blocks),
        line_ending=line_ending,
    )


def write_whole_file(
    workspace: Workspace,
    target: str | Path,
    content: str,
    *,
    from_fenced_response: bool = False,
    snapshot_tag: str | None = None,
    confirm_callback: Callable[[str], bool] | None = None,
    reject_noop: bool = False,
) -> PatchResult:
    """Write a whole file via workspace jail, snapshotting and preserving existing line endings."""
    resolved = workspace.resolve(target)
    code = extract_code_block(content) if from_fenced_response else content

    reason = workspace.requires_write_confirmation(resolved)
    if reason is not None:
        if confirm_callback is None or not confirm_callback(reason):
            from localcode.workspace import WriteConfirmationRequired

            raise WriteConfirmationRequired(f"Confirmation required: {reason}")

    if resolved.is_file():
        existing = _read_exact_text(resolved)
        if reject_noop and code.replace("\r\n", "\n").strip() == existing.replace("\r\n", "\n").strip():
            raise PatchNoOpError(
                "No-op regeneration: output code is identical to the existing file."
            )
        line_ending = detect_line_ending(existing)
        snapshot_path = create_snapshot(workspace.project_root, resolved, tag=snapshot_tag)
    else:
        line_ending = "\n"
        snapshot_path = None

    normalized_lf = code.replace("\r\n", "\n")
    final_text = normalized_lf.replace("\n", "\r\n") if line_ending == "\r\n" else normalized_lf
    if resolved.suffix == ".py":
        final_text = ensure_future_imports_first(final_text)
    _write_exact_text(resolved, final_text)
    append_audit_event(
        workspace.project_root,
        "file_write",
        path=resolved.relative_to(workspace.project_root).as_posix(),
        mode="write",
        bytes=len(final_text.encode("utf-8")),
    )

    return PatchResult(
        path=resolved,
        snapshot_path=snapshot_path,
        blocks_applied=1,
        line_ending=line_ending,
    )


def _count_skip_xfail(tree: ast.AST) -> int:
    count = 0
    skip_names = {"skip", "skipif", "xfail"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(target, ast.Attribute) and target.attr in skip_names:
                    count += 1
                elif isinstance(target, ast.Name) and target.id in skip_names:
                    count += 1
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in skip_names:
                count += 1
            elif isinstance(node.func, ast.Name) and node.func.id in skip_names:
                count += 1
    return count


def _is_assertion_node(node: ast.AST) -> bool:
    if isinstance(node, ast.Assert):
        return True
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute):
            if node.func.attr in {"raises", "warns"} or node.func.attr.startswith("assert"):
                return True
        elif isinstance(node.func, ast.Name) and node.func.id.startswith("assert"):
            return True
    return False


def _is_trivial_assert(stmt: ast.Assert) -> bool:
    test = stmt.test
    if isinstance(test, ast.Constant) and bool(test.value):
        return True
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
        if isinstance(test.ops[0], (ast.Eq, ast.Is)):
            if ast.dump(test.left) == ast.dump(test.comparators[0]):
                return True
    return False


def _collect_test_functions(tree: ast.Module) -> dict[str, tuple[int, list[ast.Assert]]]:
    funcs: dict[str, tuple[int, list[ast.Assert]]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            assert_nodes = [n for n in ast.walk(node) if isinstance(n, ast.Assert)]
            assertion_count = sum(1 for n in ast.walk(node) if _is_assertion_node(n))
            funcs[node.name] = (assertion_count, assert_nodes)
    return funcs


def validate_test_edit(original_code: str, updated_code: str) -> None:
    """Reject test edits that add skip/xfail, delete assertions, or trivialize tests."""
    try:
        orig_tree = ast.parse(original_code)
    except SyntaxError:
        orig_tree = ast.Module(body=[], type_ignores=[])

    try:
        new_tree = ast.parse(updated_code)
    except SyntaxError as exc:
        raise TestEditRejectedError(f"Edited test file has syntax error at line {exc.lineno}: {exc.msg}") from exc

    if _count_skip_xfail(new_tree) > _count_skip_xfail(orig_tree):
        raise TestEditRejectedError("Rejected test edit: cannot add skip, skipif, or xfail.")

    orig_funcs = _collect_test_functions(orig_tree)
    new_funcs = _collect_test_functions(new_tree)
    if not new_funcs:
        raise TestEditRejectedError("Rejected test edit: test file must contain at least one test_ function.")

    if len(new_funcs) < len(orig_funcs):
        raise TestEditRejectedError(
            "Rejected test edit: cannot delete existing test functions without replacement."
        )

    orig_total = sum(cnt for cnt, _ in orig_funcs.values())
    new_total = sum(cnt for cnt, _ in new_funcs.values())
    if new_total < orig_total:
        raise TestEditRejectedError(
            f"Rejected test edit: assertions decreased from {orig_total} to {new_total}."
        )

    orig_trivial_count = sum(
        1 for _, asserts in orig_funcs.values() for a in asserts if _is_trivial_assert(a)
    )
    new_trivial_count = 0
    for name, (cnt, asserts) in new_funcs.items():
        if cnt == 0:
            raise TestEditRejectedError(
                f"Rejected test edit: test function '{name}' has no assertions."
            )
        new_trivial_count += sum(1 for a in asserts if _is_trivial_assert(a))

    if new_trivial_count > orig_trivial_count:
        raise TestEditRejectedError(
            "Rejected test edit: cannot replace assertions with trivial checks like 'assert True' or 'x == x'."
        )


def merge_test_functions(original_code: str, candidate_code: str) -> str:
    """If candidate_code is a partial test-function rewrite (no imports), merge by function name."""
    try:
        orig_tree = ast.parse(original_code)
        cand_tree = ast.parse(candidate_code)
    except SyntaxError:
        return candidate_code

    has_imports = any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in cand_tree.body)
    if has_imports:
        return candidate_code

    orig_nodes = {
        n.name: n
        for n in orig_tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
    }
    cand_nodes = {
        n.name: n
        for n in cand_tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
    }
    if not cand_nodes or not set(cand_nodes).issubset(orig_nodes):
        return candidate_code

    line_ending = detect_line_ending(original_code)
    orig_lines = original_code.replace("\r\n", "\n").split("\n")
    cand_lines = candidate_code.replace("\r\n", "\n").split("\n")

    # Replace in reverse line order so earlier offsets stay valid
    replacements = sorted(
        ((orig_nodes[name], cand_nodes[name]) for name in cand_nodes),
        key=lambda pair: pair[0].lineno,
        reverse=True,
    )
    for orig_fn, cand_fn in replacements:
        o_start = orig_fn.lineno - 1
        o_end = orig_fn.end_lineno or orig_fn.lineno
        c_start = cand_fn.lineno - 1
        c_end = cand_fn.end_lineno or cand_fn.lineno
        orig_lines[o_start:o_end] = cand_lines[c_start:c_end]

    merged_lf = "\n".join(orig_lines)
    return merged_lf.replace("\n", "\r\n") if line_ending == "\r\n" else merged_lf


def parse_file_header(raw_response: str, allowed_paths: Sequence[str]) -> tuple[str | None, str]:
    """Extract optional 'FILE: <rel_path>' header line if it names an allowed file."""
    lines = raw_response.lstrip().splitlines()
    if lines and lines[0].strip().upper().startswith("FILE:"):
        candidate = lines[0].split(":", maxsplit=1)[1].strip().strip("`'\"").replace("\\", "/")
        if candidate in allowed_paths:
            remainder = "\n".join(lines[1:])
            return candidate, remainder
    return None, raw_response
