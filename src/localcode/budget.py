"""Token estimation, priority-based context packing, and trimmed file tree builder."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from localcode.config import DEFAULT_EXCLUDE

PRIORITY_SYSTEM = 1
PRIORITY_MODULE_SPEC = 2
PRIORITY_TARGET_FILES = 3
PRIORITY_IMPORTS_AND_DEPS = 4
PRIORITY_SIGNATURES = 5
PRIORITY_FILE_TREE = 6
PRIORITY_STYLE_EXAMPLE = 7
PRIORITY_PROJECT_SPEC = 8

_TRUNCATION_MARKER = "\n... [truncated]"


class BudgetExceededError(ValueError):
    """Raised when untrimmable sections alone exceed the token budget."""


class ContextSection(BaseModel):
    """A single context block with section 6.3 priority (1 = highest, 8 = lowest)."""

    priority: int
    name: str
    content: str
    trimmable: bool = True


class PackedContext(BaseModel):
    """Packed prompt context guaranteed to fit within max_tokens."""

    sections: list[ContextSection]
    text: str
    total_tokens: int
    max_tokens: int
    trimmed_sections: list[str]
    dropped_sections: list[str]


def estimate_tokens(text: str) -> int:
    """Estimate token count conservatively using characters / 3.5."""
    if not text:
        return 0
    return math.ceil(len(text) / 3.5)


def prompt_budget_for_ctx(num_ctx: int = 6144, reserve_response_tokens: int = 2000) -> int:
    """Compute prompt token budget for num_ctx (4000 at 6144, ~5500 at 8192)."""
    available = num_ctx - reserve_response_tokens - 144
    scaled = int(num_ctx * 0.68)
    return max(512, min(available, scaled))


def _render_sections(sections: Sequence[ContextSection]) -> str:
    return "\n\n".join(sec.content for sec in sections if sec.content)


def _truncate_by_lines(content: str, target_tokens: int) -> str | None:
    """Keep as many leading lines as fit inside target_tokens, or None if not meaningful."""
    if target_tokens <= estimate_tokens(_TRUNCATION_MARKER) + 4:
        return None

    lines = content.splitlines()
    if len(lines) <= 1:
        # Single long line: trim by character budget
        max_chars = int(target_tokens * 3.5) - len(_TRUNCATION_MARKER)
        if max_chars < 40:
            return None
        return content[:max_chars].rstrip() + _TRUNCATION_MARKER

    kept: list[str] = []
    for line in lines:
        candidate = "\n".join([*kept, line]) + _TRUNCATION_MARKER
        if estimate_tokens(candidate) > target_tokens:
            break
        kept.append(line)

    if not kept:
        return None
    truncated = "\n".join(kept) + _TRUNCATION_MARKER
    if len(truncated) >= len(content):
        return None
    return truncated


def pack_context(
    sections: Sequence[ContextSection],
    max_tokens: int = 4000,
) -> PackedContext:
    """Pack sections in priority order (1 highest -> 8 lowest), trimming lowest priority first."""
    indexed = [
        (idx, sec.model_copy())
        for idx, sec in enumerate(sections)
        if sec.content.strip()
    ]
    indexed.sort(key=lambda item: (item[1].priority, item[0]))
    active: list[ContextSection] = [sec for _, sec in indexed]

    trimmed_names: list[str] = []
    dropped_names: list[str] = []

    while True:
        rendered = _render_sections(active)
        total_tokens = estimate_tokens(rendered)
        if total_tokens <= max_tokens:
            return PackedContext(
                sections=active,
                text=rendered,
                total_tokens=total_tokens,
                max_tokens=max_tokens,
                trimmed_sections=trimmed_names,
                dropped_sections=dropped_names,
            )

        # Pick lowest-priority (highest priority number, then latest) trimmable section
        victim_idx: int | None = None
        for idx in range(len(active) - 1, -1, -1):
            sec = active[idx]
            if sec.trimmable and sec.priority > PRIORITY_SYSTEM:
                if victim_idx is None or sec.priority > active[victim_idx].priority:
                    victim_idx = idx

        if victim_idx is None:
            raise BudgetExceededError(
                f"Untrimmable context sections require {total_tokens} tokens, "
                f"exceeding budget of {max_tokens} tokens."
            )

        victim = active[victim_idx]
        without_victim = _render_sections(active[:victim_idx] + active[victim_idx + 1 :])
        remaining_budget = max_tokens - estimate_tokens(without_victim) - 2

        truncated = _truncate_by_lines(victim.content, remaining_budget)
        if truncated is not None and estimate_tokens(truncated) < estimate_tokens(victim.content):
            victim.content = truncated
            if victim.name not in trimmed_names:
                trimmed_names.append(victim.name)
            # Verify truncation brought it within budget; if not, drop it on next pass if needed
            if estimate_tokens(_render_sections(active)) <= max_tokens:
                continue

        # Either truncation wasn't possible or wasn't enough -> drop the section
        active.pop(victim_idx)
        if victim.name in trimmed_names:
            trimmed_names.remove(victim.name)
        dropped_names.append(victim.name)


def build_file_tree(
    project_root: Path,
    *,
    exclude: Sequence[str] = DEFAULT_EXCLUDE,
    max_depth: int = 3,
) -> str:
    """Build a depth-limited, exclusion-filtered project file tree."""
    root = project_root.resolve()
    excluded = set(exclude)
    lines: list[str] = [f"{root.name}/"]

    def _walk(directory: Path, prefix: str, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(
                (p for p in directory.iterdir() if p.name not in excluded),
                key=lambda p: (not p.is_dir(), p.name.lower()),
            )
        except OSError:
            return

        for idx, entry in enumerate(entries):
            is_last = idx == len(entries) - 1
            connector = "└── " if is_last else "├── "
            suffix = "/" if entry.is_dir() else ""
            lines.append(f"{prefix}{connector}{entry.name}{suffix}")
            if entry.is_dir() and not entry.is_symlink():
                extension = "    " if is_last else "│   "
                _walk(entry, prefix + extension, depth + 1)

    _walk(root, "", 1)
    return "\n".join(lines)
