"""SEARCH/REPLACE parser/applier, whole-file writer, line-ending preservation, and snapshots."""

from __future__ import annotations

import re
import textwrap
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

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
) -> PatchResult:
    """Parse and atomically apply SEARCH/REPLACE blocks to an existing jailed file."""
    resolved = workspace.resolve(target)
    if not resolved.is_file():
        raise FileNotFoundError(f"Target file does not exist: {resolved}")

    blocks = parse_search_replace_blocks(patch_text)
    original_text = _read_exact_text(resolved)
    updated_text, line_ending = apply_blocks_to_text(original_text, blocks)

    # Check write permission before creating snapshot or modifying file
    reason = workspace.requires_write_confirmation(resolved)
    if reason is not None:
        if confirm_callback is None or not confirm_callback(reason):
            from localcode.workspace import WriteConfirmationRequired

            raise WriteConfirmationRequired(f"Confirmation required: {reason}")

    snapshot_path = create_snapshot(workspace.project_root, resolved, tag=snapshot_tag)
    _write_exact_text(resolved, updated_text)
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
        line_ending = detect_line_ending(existing)
        snapshot_path = create_snapshot(workspace.project_root, resolved, tag=snapshot_tag)
    else:
        line_ending = "\n"
        snapshot_path = None

    normalized_lf = code.replace("\r\n", "\n")
    final_text = normalized_lf.replace("\n", "\r\n") if line_ending == "\r\n" else normalized_lf
    _write_exact_text(resolved, final_text)

    return PatchResult(
        path=resolved,
        snapshot_path=snapshot_path,
        blocks_applied=1,
        line_ending=line_ending,
    )
