"""Workspace path jail, .agent/ initialization, and safe file operations."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from localcode.config import DEFAULT_EXCLUDE, LocalCodeConfig

DEPENDENCY_MANIFESTS: frozenset[str] = frozenset(
    {"requirements.txt", "pyproject.toml", "pom.xml", "package.json"}
)

PROJECT_SPEC_TEMPLATE = """# Project Specification

## Stack
- Language: {language}
- Dependencies: {deps_summary}

## Architecture & Naming
- Keep modules small and focused (2-3 production files plus unit tests).
- Follow existing project naming and typing conventions.

## Testing Rules
- Test command: `{test_command}`
- Write deterministic unit tests covering every acceptance criterion.
"""


class PathJailError(ValueError):
    """Raised when a path attempts to escape project_root."""


class WriteConfirmationRequired(PermissionError):
    """Raised when a write, manifest edit, or delete requires user confirmation."""


@dataclass(frozen=True)
class InitResult:
    """Summary of what localcode init created or detected."""

    project_root: Path
    agent_dir: Path
    language: str
    dependency_files: list[str]
    created_files: list[Path]
    gitignore_updated: bool


def _ensure_no_escaping_symlink(root: Path, candidate: Path) -> None:
    """Reject any symlink along candidate (including broken symlinks) pointing outside root."""
    # Walk from root down through candidate's parts inside candidate
    current = Path(candidate.anchor) if candidate.is_absolute() else root
    parts = candidate.parts[1:] if candidate.is_absolute() else candidate.parts
    for part in parts:
        current = current / part
        if current.is_symlink():
            link_target = current.readlink()
            resolved_target = (
                link_target.resolve()
                if link_target.is_absolute()
                else (current.parent / link_target).resolve()
            )
            if not resolved_target.is_relative_to(root):
                raise PathJailError(
                    f"Symlink escapes project root: {current} -> {resolved_target}"
                )


def resolve_in_jail(project_root: Path, target: str | Path) -> Path:
    """Resolve target inside project_root, rejecting .., outside paths, and escaping symlinks."""
    root = project_root.resolve()
    raw = Path(target)

    if ".." in raw.parts:
        raise PathJailError(f"Path traversal '..' is forbidden: {target!r}")

    if raw.is_absolute():
        candidate = raw
    else:
        candidate = root / raw

    _ensure_no_escaping_symlink(root, candidate)
    resolved = candidate.resolve()

    if not resolved.is_relative_to(root):
        raise PathJailError(
            f"Path {target!r} resolves outside project root ({root}): {resolved}"
        )

    return resolved


class Workspace:
    """Managed project workspace enforcing path jail and write confirmation rules."""

    def __init__(
        self,
        project_root: Path,
        config: LocalCodeConfig | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.config = config or LocalCodeConfig()

    def resolve(self, target: str | Path) -> Path:
        """Resolve a path strictly inside project_root."""
        return resolve_in_jail(self.project_root, target)

    def is_allowed_write_zone(self, resolved: Path) -> bool:
        """Return True if resolved is inside source_dirs, test_dirs, or .agent/."""
        allowed_roots = [
            (self.project_root / ".agent").resolve(),
            *[(self.project_root / d).resolve() for d in self.config.source_dirs],
            *[(self.project_root / d).resolve() for d in self.config.test_dirs],
        ]
        return any(resolved == zone or resolved.is_relative_to(zone) for zone in allowed_roots)

    def requires_write_confirmation(self, resolved: Path) -> str | None:
        """Return a reason string if writing to resolved needs user confirmation, else None."""
        if resolved.name in DEPENDENCY_MANIFESTS:
            return f"Editing dependency manifest {resolved.relative_to(self.project_root)}"
        if not self.is_allowed_write_zone(resolved):
            return (
                f"Writing outside source_dirs/test_dirs/.agent/: "
                f"{resolved.relative_to(self.project_root)}"
            )
        return None

    def read_text(self, target: str | Path) -> str:
        """Read UTF-8 text from a jailed path."""
        resolved = self.resolve(target)
        return resolved.read_text(encoding="utf-8")

    def write_text(
        self,
        target: str | Path,
        content: str,
        *,
        confirm_callback: Callable[[str], bool] | None = None,
    ) -> Path:
        """Write UTF-8 text to a jailed path, requiring confirmation outside allowed zones."""
        resolved = self.resolve(target)
        reason = self.requires_write_confirmation(resolved)
        if reason is not None:
            if confirm_callback is None or not confirm_callback(reason):
                raise WriteConfirmationRequired(f"Confirmation required: {reason}")
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(content, encoding="utf-8")
        from localcode.audit_log import append_audit_event

        append_audit_event(
            self.project_root,
            "file_write",
            path=resolved.relative_to(self.project_root).as_posix(),
            bytes=len(content.encode("utf-8")),
        )
        return resolved

    def delete_file(
        self,
        target: str | Path,
        *,
        confirm_callback: Callable[[str], bool] | None = None,
    ) -> None:
        """Delete a file inside the jail; deleting always requires explicit confirmation."""
        resolved = self.resolve(target)
        rel = resolved.relative_to(self.project_root).as_posix()
        reason = f"Deleting file {resolved.relative_to(self.project_root)}"
        if confirm_callback is None or not confirm_callback(reason):
            raise WriteConfirmationRequired(f"Confirmation required: {reason}")
        if resolved.exists():
            resolved.unlink()
            from localcode.audit_log import append_audit_event

            append_audit_event(self.project_root, "file_delete", path=rel)


def detect_language_and_deps(project_root: Path) -> tuple[str, list[str]]:
    """Detect primary project language and existing dependency manifest files."""
    root = project_root.resolve()
    dep_files: list[str] = []
    for name in ("pyproject.toml", "requirements.txt", "pom.xml", "package.json"):
        if (root / name).is_file():
            dep_files.append(name)

    if "pyproject.toml" in dep_files or "requirements.txt" in dep_files:
        return "python", dep_files
    if "pom.xml" in dep_files:
        return "java", dep_files
    if "package.json" in dep_files:
        return "javascript", dep_files

    if any(root.glob("*.py")) or (root / "src").is_dir():
        return "python", dep_files
    return "python", dep_files


def _update_gitignore(project_root: Path) -> bool:
    """Ensure .agent/ is listed in project_root/.gitignore. Returns True if modified."""
    gitignore_path = resolve_in_jail(project_root, ".gitignore")
    if gitignore_path.exists():
        raw = gitignore_path.read_text(encoding="utf-8")
        existing_lines = {line.strip() for line in raw.splitlines()}
        if ".agent/" in existing_lines or ".agent" in existing_lines:
            return False
        prefix = "" if (not raw or raw.endswith("\n")) else "\n"
        gitignore_path.write_text(f"{raw}{prefix}.agent/\n", encoding="utf-8")
        return True

    gitignore_path.write_text(".agent/\n", encoding="utf-8")
    return True


def _detect_dirs(project_root: Path, candidates: Sequence[str], default: list[str]) -> list[str]:
    found = [name for name in candidates if (project_root / name).is_dir()]
    return found if found else default


def init_project(
    project_root: Path,
    *,
    add_gitignore: bool = True,
    force: bool = False,
    default_sandbox: str = "none",
) -> InitResult:
    """Create .agent/ directory structure and template files in project_root."""
    root = project_root.resolve()
    agent_dir = resolve_in_jail(root, ".agent")
    for subdir in ("modules", "logs", "history"):
        resolve_in_jail(root, f".agent/{subdir}").mkdir(parents=True, exist_ok=True)

    language, dep_files = detect_language_and_deps(root)
    source_dirs = _detect_dirs(root, ("src", "app"), ["src"])
    test_dirs = _detect_dirs(root, ("tests", "test"), ["tests"])
    test_command = "pytest -q -x"
    if language == "java":
        test_command = "mvn test"
    elif language == "javascript":
        test_command = "npm test"

    created: list[Path] = []

    from localcode.sandbox import default_docker_image_name

    config_path = resolve_in_jail(root, ".agent/config.yaml")
    if force or not config_path.exists():
        cfg_data = {
            "model": "qwen2.5-coder:7b",
            "ollama_url": "http://localhost:11434",
            "num_ctx": 6144,
            "temperature_code": 0.1,
            "language": language,
            "test_command": test_command,
            "source_dirs": source_dirs,
            "test_dirs": test_dirs,
            "timeout_seconds": 120,
            "output_cap_chars": 20000,
            "max_fix_retries": 3,
            "reviewer_enabled": False,
            "exclude": list(DEFAULT_EXCLUDE),
            "sandbox": default_sandbox if default_sandbox in {"none", "docker"} else "none",
            "docker_image": default_docker_image_name(root),
            "docker_memory": "2g",
            "docker_cpus": 2,
            "docker_network": "none",
        }
        config_path.write_text(yaml.safe_dump(cfg_data, sort_keys=False), encoding="utf-8")
        created.append(config_path)

    spec_path = resolve_in_jail(root, ".agent/project_spec.md")
    if force or not spec_path.exists():
        deps_summary = ", ".join(dep_files) if dep_files else "none detected"
        spec_path.write_text(
            PROJECT_SPEC_TEMPLATE.format(
                language=language,
                deps_summary=deps_summary,
                test_command=test_command,
            ),
            encoding="utf-8",
        )
        created.append(spec_path)

    context_map_path = resolve_in_jail(root, ".agent/context_map.json")
    if force or not context_map_path.exists():
        context_map_path.write_text(json.dumps({}, indent=2) + "\n", encoding="utf-8")
        created.append(context_map_path)

    status_path = resolve_in_jail(root, ".agent/status.json")
    if force or not status_path.exists():
        status_path.write_text(json.dumps({"modules": {}}, indent=2) + "\n", encoding="utf-8")
        created.append(status_path)

    gitignore_updated = _update_gitignore(root) if add_gitignore else False

    return InitResult(
        project_root=root,
        agent_dir=agent_dir,
        language=language,
        dependency_files=dep_files,
        created_files=created,
        gitignore_updated=gitignore_updated,
    )


class ModuleSpecError(ValueError):
    """Raised when a module spec file is missing required sections or violates constraints."""


class PlannedFile(BaseModel):
    """Single file target declared in a module spec."""

    action: str  # "create" | "edit" | "tests"
    path: str


class ModuleSpec(BaseModel):
    """Parsed .agent/modules/NN_name.md specification."""

    module_id: str
    title: str
    goal: str
    files: list[PlannedFile]
    production_files: list[PlannedFile]
    test_files: list[PlannedFile]
    allowed_imports: list[str]
    interfaces: list[str]
    depends_on: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str]
    examples: list[str]
    raw_text: str


_REQUIRED_SPEC_SECTIONS: tuple[str, ...] = (
    "goal",
    "files",
    "allowed imports",
    "interfaces",
    "depends on",
    "acceptance criteria",
    "examples",
)


def _parse_bullets(section_text: str) -> list[str]:
    items: list[str] = []
    for raw_line in section_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith(("- ", "* ")):
            stripped = stripped[2:].strip()
        if stripped.lower() in {"(none)", "none", "(empty)", "(module ids, may be empty)", "-"}:
            continue
        items.append(stripped)
    return items


def parse_module_spec(spec_path: Path, *, module_id: str | None = None) -> ModuleSpec:
    """Strictly parse a .agent/modules/NN_name.md spec file."""
    resolved = spec_path.resolve()
    if not resolved.is_file():
        raise ModuleSpecError(f"Module spec file not found: {resolved}")

    raw_text = resolved.read_text(encoding="utf-8")
    mod_id = module_id or resolved.stem
    return parse_module_spec_text(raw_text, module_id=mod_id)


def parse_module_spec_text(raw_text: str, *, module_id: str) -> ModuleSpec:
    """Strictly parse module spec markdown text."""
    mod_id = module_id

    title = mod_id
    sections: dict[str, list[str]] = {}
    current_heading: str | None = None

    for line in raw_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# ") and not stripped.startswith("## "):
            header = stripped[2:].strip()
            if header.lower().startswith("module:"):
                title = header.split(":", maxsplit=1)[1].strip() or mod_id
            else:
                title = header or mod_id
            continue
        if stripped.startswith("## "):
            current_heading = stripped[3:].strip().lower()
            sections.setdefault(current_heading, [])
            continue
        if current_heading is not None:
            sections[current_heading].append(line)

    missing = [sec for sec in _REQUIRED_SPEC_SECTIONS if sec not in sections]
    if missing:
        raise ModuleSpecError(
            f"Module spec '{mod_id}' is missing required section(s): {', '.join(missing)}"
        )

    goal = "\n".join(sections["goal"]).strip()
    if not goal:
        raise ModuleSpecError(f"Module spec '{mod_id}' has an empty ## Goal section.")

    planned_files: list[PlannedFile] = []
    prod_files: list[PlannedFile] = []
    test_files: list[PlannedFile] = []
    for item in _parse_bullets("\n".join(sections["files"])):
        m = re.match(r"^(create|edit|modify|tests?)\s*:\s*(.+)$", item, re.IGNORECASE)
        if not m:
            raise ModuleSpecError(
                f"Invalid file entry in '{mod_id}': {item!r} (expected 'create:', 'edit:', or 'tests:')"
            )
        raw_action = m.group(1).lower()
        rel_path = m.group(2).strip().replace("\\", "/")
        if raw_action in {"test", "tests"}:
            pf = PlannedFile(action="tests", path=rel_path)
            test_files.append(pf)
        else:
            action = "edit" if raw_action in {"edit", "modify"} else "create"
            pf = PlannedFile(action=action, path=rel_path)
            prod_files.append(pf)
        planned_files.append(pf)

    if not (1 <= len(prod_files) <= 3):
        raise ModuleSpecError(
            f"Module spec '{mod_id}' must declare 1-3 production files, got {len(prod_files)}."
        )
    if len(test_files) < 1:
        raise ModuleSpecError(
            f"Module spec '{mod_id}' must declare at least 1 test file ('tests:')."
        )

    allowed_imports = _parse_bullets("\n".join(sections["allowed imports"]))
    interfaces = _parse_bullets("\n".join(sections["interfaces"]))
    if not interfaces:
        raise ModuleSpecError(f"Module spec '{mod_id}' has an empty ## Interfaces section.")

    depends_on = _parse_bullets("\n".join(sections["depends on"]))
    acceptance_criteria = _parse_bullets("\n".join(sections["acceptance criteria"]))
    if not acceptance_criteria:
        raise ModuleSpecError(
            f"Module spec '{mod_id}' has an empty ## Acceptance criteria section."
        )

    examples = _parse_bullets("\n".join(sections["examples"]))
    if not (3 <= len(examples) <= 5):
        raise ModuleSpecError(
            f"Module spec '{mod_id}' must provide 3-5 items in ## Examples, got {len(examples)}."
        )

    return ModuleSpec(
        module_id=mod_id,
        title=title,
        goal=goal,
        files=planned_files,
        production_files=prod_files,
        test_files=test_files,
        allowed_imports=allowed_imports,
        interfaces=interfaces,
        depends_on=depends_on,
        acceptance_criteria=acceptance_criteria,
        examples=examples,
        raw_text=raw_text,
    )


def find_module_spec(project_root: Path, module_name: str) -> Path:
    """Locate a module spec file in .agent/modules/ by id, filename, or prefix."""
    modules_dir = resolve_in_jail(project_root, ".agent/modules")
    if not modules_dir.is_dir():
        raise ModuleSpecError(f".agent/modules directory not found in {project_root}")

    cleaned = module_name.strip()
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]

    exact = modules_dir / f"{cleaned}.md"
    if exact.is_file():
        return exact

    matches = sorted(p for p in modules_dir.glob("*.md") if p.stem == cleaned or p.stem.startswith(cleaned))
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(p.stem for p in matches)
        raise ModuleSpecError(f"Ambiguous module name {module_name!r}; matches: {names}")
    raise ModuleSpecError(f"Module spec {module_name!r} not found in {modules_dir}")


def load_status(project_root: Path) -> dict[str, Any]:
    """Load .agent/status.json, returning {'modules': {}} if missing."""
    status_path = resolve_in_jail(project_root, ".agent/status.json")
    if not status_path.is_file():
        return {"modules": {}}
    loaded = json.loads(status_path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return {"modules": {}}
    if "modules" not in loaded or not isinstance(loaded["modules"], dict):
        loaded["modules"] = {}
    return loaded


def update_module_status(
    project_root: Path,
    module_id: str,
    status: str,
    *,
    last_error: str = "",
    retry_count: int = 0,
    duration: float | None = None,
    branch: str | None = None,
    commit: str | None = None,
    snapshot_commit: str | None = None,
    files: Sequence[str] | None = None,
    clear_commit: bool = False,
) -> Path:
    """Atomically update a module's status entry in .agent/status.json."""
    status_path = resolve_in_jail(project_root, ".agent/status.json")
    data = load_status(project_root)
    prev = data["modules"].get(module_id)
    prev_dict = prev if isinstance(prev, dict) else {}

    entry: dict[str, Any] = {
        "status": status,
        "retry_count": retry_count,
        "last_error": last_error,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if duration is not None:
        entry["duration"] = round(duration, 3)
    if branch is not None:
        entry["branch"] = branch
    elif prev_dict.get("branch"):
        entry["branch"] = prev_dict["branch"]

    if clear_commit:
        pass
    elif commit is not None:
        entry["commit"] = commit
    elif prev_dict.get("commit"):
        entry["commit"] = prev_dict["commit"]

    if snapshot_commit is not None:
        entry["snapshot_commit"] = snapshot_commit
    elif prev_dict.get("snapshot_commit"):
        entry["snapshot_commit"] = prev_dict["snapshot_commit"]

    if files is not None:
        entry["files"] = list(dict.fromkeys(str(f).replace("\\", "/") for f in files))
    elif prev_dict.get("files"):
        entry["files"] = list(prev_dict["files"])

    data["modules"][module_id] = entry
    status_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = status_path.with_name(f"{status_path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, status_path)
    return status_path


def update_status_meta(project_root: Path, **fields: Any) -> Path:
    """Atomically update top-level metadata fields (e.g., base_branch, last_merge) in .agent/status.json."""
    status_path = resolve_in_jail(project_root, ".agent/status.json")
    data = load_status(project_root)
    for key, val in fields.items():
        if val is None:
            data.pop(key, None)
        else:
            data[key] = val
    status_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = status_path.with_name(f"{status_path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, status_path)
    return status_path


def _module_sort_key(path: Path) -> tuple[int, int, str]:
    match = re.match(r"^(\d+)[_-]?(.*)$", path.stem)
    if match:
        return (0, int(match.group(1)), path.stem)
    return (1, 0, path.stem)


def normalize_dep_id(raw_dep: str) -> str:
    """Normalize a dependency module reference (strip trailing .md or whitespace)."""
    cleaned = raw_dep.strip()
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    return cleaned


def discover_module_specs(project_root: Path) -> list[tuple[Path, ModuleSpec]]:
    """Discover and parse all .agent/modules/*.md specs in 01_*..NN_* order."""
    modules_dir = resolve_in_jail(project_root, ".agent/modules")
    if not modules_dir.is_dir():
        return []
    spec_paths = sorted(modules_dir.glob("*.md"), key=_module_sort_key)
    return [(path, parse_module_spec(path)) for path in spec_paths]


def _resolve_dep_id(dep: str, valid_ids: set[str]) -> str:
    cleaned = normalize_dep_id(dep)
    if cleaned in valid_ids:
        return cleaned
    matches = sorted(mid for mid in valid_ids if mid.startswith(f"{cleaned}_") or mid == cleaned)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ModuleSpecError(f"Ambiguous dependency {dep!r}; matches: {', '.join(matches)}")
    return cleaned


def order_module_specs(specs: Sequence[ModuleSpec]) -> list[ModuleSpec]:
    """Order specs from 01_* to NN_* while ensuring every Depends on runs before dependents."""
    import heapq

    by_id: dict[str, ModuleSpec] = {s.module_id: s for s in specs}
    rank: dict[str, int] = {s.module_id: idx for idx, s in enumerate(specs)}
    valid_ids = set(by_id)

    in_degree: dict[str, int] = {s.module_id: 0 for s in specs}
    dependents: dict[str, list[str]] = {s.module_id: [] for s in specs}

    for spec in specs:
        seen_deps: set[str] = set()
        for raw_dep in spec.depends_on:
            dep_id = _resolve_dep_id(raw_dep, valid_ids)
            if dep_id not in by_id:
                raise ModuleSpecError(
                    f"Module '{spec.module_id}' depends on missing module '{dep_id}'."
                )
            if dep_id == spec.module_id:
                raise ModuleSpecError(f"Module '{spec.module_id}' cannot depend on itself.")
            if dep_id not in seen_deps:
                seen_deps.add(dep_id)
                in_degree[spec.module_id] += 1
                dependents[dep_id].append(spec.module_id)

    heap: list[tuple[int, str]] = [
        (rank[mid], mid) for mid, deg in in_degree.items() if deg == 0
    ]
    heapq.heapify(heap)

    ordered: list[ModuleSpec] = []
    while heap:
        _, mid = heapq.heappop(heap)
        ordered.append(by_id[mid])
        for dep_child in dependents[mid]:
            in_degree[dep_child] -= 1
            if in_degree[dep_child] == 0:
                heapq.heappush(heap, (rank[dep_child], dep_child))

    if len(ordered) != len(specs):
        remaining = [s.module_id for s in specs if in_degree[s.module_id] > 0]
        raise ModuleSpecError(
            f"Cyclic Depends on relationship involving: {', '.join(remaining)}"
        )
    return ordered


def resolve_dependency_files(
    project_root: Path,
    spec: ModuleSpec,
    *,
    specs_by_id: Mapping[str, ModuleSpec] | None = None,
    status_data: Mapping[str, Any] | None = None,
) -> list[str]:
    """Collect production file paths belonging to all modules listed in spec.depends_on."""
    if not spec.depends_on:
        return []

    known_specs = dict(specs_by_id) if specs_by_id is not None else {}
    if not known_specs:
        modules_dir = resolve_in_jail(project_root, ".agent/modules")
        if modules_dir.is_dir():
            for path in sorted(modules_dir.glob("*.md"), key=_module_sort_key):
                try:
                    parsed = parse_module_spec(path)
                except ModuleSpecError:
                    continue
                known_specs[parsed.module_id] = parsed

    status_modules = (status_data or load_status(project_root)).get("modules", {})
    valid_ids = set(known_specs) | set(status_modules)

    collected: list[str] = []
    seen: set[str] = set()
    for raw_dep in spec.depends_on:
        try:
            dep_id = _resolve_dep_id(raw_dep, valid_ids)
        except ModuleSpecError:
            dep_id = normalize_dep_id(raw_dep)

        if dep_id in known_specs:
            for pf in known_specs[dep_id].production_files:
                norm = pf.path.replace("\\", "/")
                if norm not in seen:
                    seen.add(norm)
                    collected.append(norm)

        st_entry = status_modules.get(dep_id)
        if isinstance(st_entry, dict):
            for fpath in st_entry.get("files", []):
                norm = str(fpath).replace("\\", "/")
                if norm not in seen:
                    seen.add(norm)
                    collected.append(norm)

    return collected
