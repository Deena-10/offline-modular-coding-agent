"""Rust LanguageAdapter: Cargo.toml parser, tree-sitter-rust, cargo test/rustc parser, offline Docker."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from localcode.adapters.base import LanguagePrompts
from localcode.config import DEFAULT_EXCLUDE, LocalCodeConfig
from localcode.deps_parser import DeclaredDependency
from localcode.import_validator import ImportValidationResult, ImportViolation, SyntaxErrorInfo
from localcode.sandbox import build_docker_run_args
from localcode.symbol_indexer import IndexUpdateResult, compute_file_hash, load_context_map
from localcode.test_runner import ErrorItem, TestResult, cap_output, compute_error_hash
from localcode.workspace import resolve_in_jail

RUST_BASE_IMAGE = "localcode-base-rust:1.83-slim"
_DOCKER_PROJECT_LABEL = "localcode.project"

_RUSTC_ARROW_RE = re.compile(r"^\s*-->\s*(?:/app/)?([^:\r\n]+\.rs):(\d+):\d+")
_RUST_PANIC_RE = re.compile(r"panicked at\s+(?:/app/)?([^:\r\n]+\.rs):(\d+):\d+:")

CODER_SYSTEM_PROMPT_RUST = """HARD RULES:
1. Write ONLY the single requested Rust file (` ```rust ` fenced block).
2. Export public items with `pub` (`pub fn`, `pub struct`, `pub enum`).
3. Use ONLY `std`/`core`/`alloc`, crates declared in `Cargo.toml`, `crate::...` modules, or ALLOWED IMPORTS.
4. Implement every interface, acceptance criterion, and example cleanly.
5. Output ONLY one fenced ```rust code block. No explanations or prose.

Example output:
```rust
pub fn add(a: i32, b: i32) -> i32 {
    a + b
}
```

REMINDER: Use only allowed crates. Output only ```rust code."""

TESTER_SYSTEM_PROMPT_RUST = """HARD RULES:
1. Write Rust integration/unit tests (`#[test]`) for ONE `tests/*.rs` file covering every item in EXAMPLES and ACCEPTANCE CRITERIA.
2. Import the library crate by its Cargo package name (e.g., `use bench_crate::*;`).
3. Use ONLY `std`, `Cargo.toml` dependencies, and ALLOWED IMPORTS.
4. Write explicit `assert_eq!` / `assert!` checks for every concrete input/output pair in EXAMPLES.
5. Output ONLY one fenced ```rust code block. No explanations or prose.

Example output:
```rust
use bench_crate::add;

#[test]
fn test_add() {
    assert_eq!(add(2, 3), 5);
}
```

REMINDER: Output only ```rust code."""

FIXER_SYSTEM_PROMPT_RUST = """HARD RULES:
1. Fix ONLY the small import, borrow/type, or syntax error reported below.
2. Make an actual code change: SEARCH and REPLACE must NOT be identical.
3. Output ONLY optional `FILE: <path>` plus Aider-style SEARCH/REPLACE blocks.

REMINDER: Output only SEARCH/REPLACE blocks."""

FIXER_ESCALATE_SYSTEM_PROMPT_RUST = """HARD RULES:
1. Write a clean, fresh implementation of the failing Rust file from scratch using the spec, EXAMPLES, error, and failing test below.
2. Do NOT repeat the mistakes listed in FAILED APPROACHES.
3. Keep the exact public item names and signatures.
4. Default to regenerating the target production `.rs` file. ONLY if the failing test contradicts ACCEPTANCE CRITERIA or EXAMPLES, put `FILE: <test_file_path>` on line 1 and rewrite the failing test without `#[ignore]` or removing assertions.
5. Output ONLY optional `FILE: ...` plus one fenced ```rust code block. No prose.

REMINDER: Output only ```rust code."""


def _make_rust_parser() -> Any:
    try:
        import tree_sitter
        import tree_sitter_rust
    except ImportError as exc:
        raise RuntimeError(
            f"Rust adapter requires tree-sitter and tree-sitter-rust ({exc}). "
            "Use D:\\Local Code Agent\\.venv\\Scripts\\python.exe."
        ) from exc
    return tree_sitter.Parser(tree_sitter.Language(tree_sitter_rust.language()))


def parse_cargo_toml(project_root: Path) -> dict[str, Any]:
    """Parse Cargo.toml returning package_name and declared dependencies."""
    root = project_root.resolve()
    cargo = resolve_in_jail(root, "Cargo.toml")
    if not cargo.is_file():
        return {"package_name": "", "dependencies": []}
    try:
        data = tomllib.loads(cargo.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {"package_name": "", "dependencies": []}

    pkg_name = ""
    if isinstance(data.get("package"), dict):
        pkg_name = str(data["package"].get("name", "")).strip()

    deps: list[DeclaredDependency] = []
    seen: set[str] = set()
    for sec in ("dependencies", "dev-dependencies", "build-dependencies"):
        sec_map = data.get(sec)
        if isinstance(sec_map, dict):
            for name, spec in sec_map.items():
                sname = str(name).strip()
                if sname and sname not in seen:
                    seen.add(sname)
                    ver = str(spec.get("version", "")) if isinstance(spec, dict) else str(spec)
                    deps.append(DeclaredDependency(name=sname, version_spec=ver))

    return {"package_name": pkg_name, "dependencies": deps}


def _node_text(node: Any, src_bytes: bytes) -> str:
    return src_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _has_pub(node: Any, src_bytes: bytes) -> bool:
    for ch in node.children:
        if ch.type == "visibility_modifier" and _node_text(ch, src_bytes).startswith("pub"):
            return True
    return False


def index_rust_file(
    file_path: Path,
    project_root: Path,
    *,
    content_hash: str | None = None,
) -> dict[str, Any]:
    """Extract pub functions, structs, enums, traits, impl methods, and use imports via tree-sitter-rust."""
    root = project_root.resolve()
    resolved = resolve_in_jail(root, file_path)
    rel = resolved.relative_to(root)
    src_bytes = resolved.read_bytes()
    file_hash = content_hash or hashlib.sha256(src_bytes).hexdigest()

    tree = _make_rust_parser().parse(src_bytes)
    functions: list[dict[str, str]] = []
    classes: list[dict[str, Any]] = []
    constants: list[str] = []
    imports: list[str] = []
    impl_methods: dict[str, list[str]] = {}

    for child in tree.root_node.children:
        if child.type == "use_declaration":
            raw = _node_text(child, src_bytes).replace("use", "", 1).strip().rstrip(";").strip()
            if raw:
                imports.append(raw)
        elif child.type == "function_item" and _has_pub(child, src_bytes):
            name_n = child.child_by_field_name("name")
            body_n = child.child_by_field_name("body")
            if name_n is not None:
                fname = _node_text(name_n, src_bytes)
                sig_end = body_n.start_byte if body_n else child.end_byte
                sig = src_bytes[child.start_byte : sig_end].decode("utf-8", errors="replace").strip()
                functions.append({"name": fname, "signature": sig})
        elif child.type in {"struct_item", "enum_item", "trait_item"} and _has_pub(child, src_bytes):
            name_n = child.child_by_field_name("name")
            if name_n is not None:
                classes.append({"name": _node_text(name_n, src_bytes), "bases": [], "fields": [], "methods": []})
        elif child.type == "impl_item":
            type_n = child.child_by_field_name("type")
            body_n = child.child_by_field_name("body")
            if type_n is not None and body_n is not None:
                tname = _node_text(type_n, src_bytes)
                for item in body_n.children:
                    if item.type == "function_item" and _has_pub(item, src_bytes):
                        ib = item.child_by_field_name("body")
                        sig_end = ib.start_byte if ib else item.end_byte
                        sig = src_bytes[item.start_byte : sig_end].decode("utf-8", errors="replace").strip()
                        impl_methods.setdefault(tname, []).append(sig)
        elif child.type == "const_item" and _has_pub(child, src_bytes):
            name_n = child.child_by_field_name("name")
            if name_n is not None:
                constants.append(_node_text(name_n, src_bytes))

    for cls in classes:
        if cls["name"] in impl_methods:
            cls["methods"] = impl_methods.pop(cls["name"])
    for orphan, ms in impl_methods.items():
        classes.append({"name": orphan, "bases": [], "fields": [], "methods": ms})

    return {
        "module": rel.with_suffix("").as_posix(),
        "hash": file_hash,
        "classes": classes,
        "functions": functions,
        "constants": sorted(set(constants)),
        "imports": sorted(set(imports)),
    }


def _discover_rust_source_files(project_root: Path, exclude: Sequence[str]) -> list[Path]:
    root = project_root.resolve()
    excluded = set(exclude)
    found: list[Path] = []
    for path in sorted(root.rglob("*.rs")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in excluded for part in rel.parts):
            continue
        if rel.parts and rel.parts[0] == "tests":
            continue
        found.append(path)
    return found


def _translate_rust_path(raw_path: str, project_root: Path) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if cleaned.startswith("/app/"):
        return cleaned[len("/app/") :]
    root_posix = project_root.resolve().as_posix().rstrip("/") + "/"
    if cleaned.lower().startswith(root_posix.lower()):
        return cleaned[len(root_posix) :]
    return cleaned


class RustAdapter:
    """Adapter #6: Rust (Cargo.toml, tree-sitter-rust, cargo test --offline Docker sandbox)."""

    name: str = "rust"
    display_name: str = "Rust"
    supported: bool = True
    experimental: bool = True
    base_image_name: str = RUST_BASE_IMAGE
    source_extension: str = ".rs"
    default_source_dirs: tuple[str, ...] = ("src",)
    default_test_dirs: tuple[str, ...] = ("tests", "src")

    def is_available(self) -> tuple[bool, str]:
        try:
            import tree_sitter  # noqa: F401
            import tree_sitter_rust  # noqa: F401
            return True, ""
        except ImportError as exc:
            return False, f"Missing {exc.name or 'tree_sitter_rust'}; use .venv Python."

    def detect_project(self, project_root: Path) -> bool:
        root = project_root.resolve()
        return (root / "Cargo.toml").is_file() or any(root.rglob("*.rs"))

    def parse_dependencies(self, project_root: Path) -> list[DeclaredDependency]:
        return list(parse_cargo_toml(project_root)["dependencies"])

    def manifest_hash(self, project_root: Path) -> str:
        root = project_root.resolve()
        cargo = resolve_in_jail(root, "Cargo.toml")
        if not cargo.is_file():
            return "none"
        h = hashlib.sha256(cargo.read_bytes())
        lock = resolve_in_jail(root, "Cargo.lock")
        if lock.is_file():
            h.update(lock.read_bytes())
        return h.hexdigest()

    def generate_base_dockerfile(self) -> str:
        return (
            "FROM rust:1.83-slim\n"
            'LABEL localcode.base="rust"\n'
            "WORKDIR /app\n"
        )

    def generate_project_dockerfile(self, project_root: Path) -> str:
        root = project_root.resolve()
        proj_label = re.sub(r"[^A-Za-z0-9._-]+", "-", root.name).strip("-") or "project"
        label_line = f'LABEL {_DOCKER_PROJECT_LABEL}="{proj_label}"\n'
        cargo = resolve_in_jail(root, "Cargo.toml")
        if cargo.is_file():
            deps = self.parse_dependencies(root)
            fetch_line = (
                "RUN mkdir -p src && echo 'pub fn _warmup() {}' > src/lib.rs "
                "&& cargo fetch && rm -rf src target\n"
                if deps
                else ""
            )
            return (
                f"FROM {self.base_image_name}\n"
                f"{label_line}"
                "WORKDIR /app\n"
                "COPY Cargo.toml Cargo.lock* ./\n"
                f"{fetch_line}"
            )
        return (
            f"FROM {self.base_image_name}\n"
            f"{label_line}"
            "WORKDIR /app\n"
        )

    def build_test_command(
        self,
        config: LocalCodeConfig,
        project_root: Path,
        *,
        junit_xml_path: Path | None = None,
        container_name: str | None = None,
    ) -> list[str]:
        inner = ["cargo", "test", "--offline", "--color", "never"]
        if config.sandbox == "docker":
            return build_docker_run_args(
                config,
                project_root,
                inner,
                container_name=container_name or "localcode-rust",
                extra_env={
                    "CARGO_NET_OFFLINE": "true",
                    "CARGO_TARGET_DIR": "/app/.agent/sandbox/tmp/target",
                    "HOME": "/app/.agent/sandbox/tmp",
                },
            )
        return inner

    def parse_test_results(
        self,
        stdout: str,
        stderr: str,
        returncode: int,
        project_root: Path,
        config: LocalCodeConfig,
        *,
        junit_xml_path: Path | None = None,
        timed_out: bool = False,
        duration: float = 0.0,
    ) -> TestResult:
        root = project_root.resolve()
        combined = f"{stdout}\n{stderr}".strip()
        capped = cap_output(combined, config.output_cap_chars)
        if not timed_out and returncode == 0:
            return TestResult(
                passed=True,
                category="passed",
                errors=[],
                raw_tail=capped,
                duration=duration,
                error_hash="",
            )

        if timed_out:
            errs = [
                ErrorItem(
                    file="",
                    line=None,
                    message=f"Test command timed out after {config.timeout_seconds}s",
                )
            ]
            return TestResult(
                passed=False,
                category="timeout",
                errors=errs,
                raw_tail=capped,
                duration=duration,
                error_hash=compute_error_hash("timeout", errs, capped),
            )

        lines = combined.splitlines()
        compile_errors: list[ErrorItem] = []
        test_errors: list[ErrorItem] = []
        last_err_msg = ""

        for idx, line in enumerate(lines):
            if line.startswith("error[") or line.startswith("error:"):
                last_err_msg = line.strip()
            m_arrow = _RUSTC_ARROW_RE.match(line)
            if m_arrow and last_err_msg:
                compile_errors.append(
                    ErrorItem(
                        file=_translate_rust_path(m_arrow.group(1), root),
                        line=int(m_arrow.group(2)),
                        message=last_err_msg[:300],
                    )
                )
                last_err_msg = ""
                continue
            m_panic = _RUST_PANIC_RE.search(line)
            if m_panic:
                msg_next = lines[idx + 1].strip() if idx + 1 < len(lines) else line.strip()
                test_errors.append(
                    ErrorItem(
                        file=_translate_rust_path(m_panic.group(1), root),
                        line=int(m_panic.group(2)),
                        message=msg_next[:300],
                    )
                )

        lower = combined.lower()
        if (
            "could not find `cargo.toml`" in lower
            or "as --offline was used" in lower
            or "no matching package named" in lower
            or "docker daemon not reachable" in lower
        ):
            category = "environment"
            all_errs = compile_errors or test_errors
        elif compile_errors or "could not compile" in lower:
            category = "syntax"
            all_errs = compile_errors or test_errors
        else:
            category = "test_failure"
            all_errs = test_errors or compile_errors

        if not all_errs:
            tail = [ln.strip() for ln in lines if ln.strip()][-3:]
            all_errs = [ErrorItem(file="", line=None, message=" | ".join(tail) or "cargo test failed")]

        err_hash = compute_error_hash(category, all_errs, capped)
        return TestResult(
            passed=False,
            category=category,
            errors=all_errs,
            raw_tail=capped,
            duration=duration,
            error_hash=err_hash,
        )

    def index_file(
        self,
        file_path: Path,
        project_root: Path,
        *,
        source_dirs: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        return index_rust_file(file_path, project_root)

    def update_context_map(
        self,
        project_root: Path,
        *,
        files: Sequence[Path | str] | None = None,
        source_dirs: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
    ) -> IndexUpdateResult:
        root = project_root.resolve()
        ex = exclude if exclude is not None else DEFAULT_EXCLUDE
        context_map = load_context_map(root)

        if files is None:
            targets = _discover_rust_source_files(root, ex)
        else:
            targets = [resolve_in_jail(root, f) for f in files if str(f).endswith(".rs")]

        reparsed: list[str] = []
        skipped: list[str] = []
        for path in targets:
            if not path.is_file():
                continue
            rel_key = path.relative_to(root).as_posix()
            cur_hash = compute_file_hash(path)
            existing = context_map.get(rel_key)
            if isinstance(existing, dict) and existing.get("hash") == cur_hash:
                skipped.append(rel_key)
                continue
            context_map[rel_key] = index_rust_file(path, root, content_hash=cur_hash)
            reparsed.append(rel_key)

        cm_path = resolve_in_jail(root, ".agent/context_map.json")
        if reparsed or not cm_path.is_file():
            cm_path.parent.mkdir(parents=True, exist_ok=True)
            cm_path.write_text(json.dumps(context_map, indent=2) + "\n", encoding="utf-8")

        return IndexUpdateResult(
            context_map=context_map,
            reparsed_files=reparsed,
            skipped_files=skipped,
            removed_files=[],
        )

    def validate_imports(
        self,
        source: str,
        project_root: Path,
        config: LocalCodeConfig,
        *,
        allowed_imports: Sequence[str] = (),
        context_map: Mapping[str, Any] | None = None,
        target_rel_path: str | None = None,
    ) -> ImportValidationResult:
        src_bytes = source.encode("utf-8")
        tree = _make_rust_parser().parse(src_bytes)
        if tree.root_node.has_error:
            return ImportValidationResult(
                valid=False,
                syntax_error=SyntaxErrorInfo(line=1, message="Rust syntax error detected by tree-sitter-rust."),
            )

        cargo_info = parse_cargo_toml(project_root)
        pkg_crate = str(cargo_info.get("package_name", "")).replace("-", "_")
        dep_crates = {d.name.replace("-", "_") for d in cargo_info.get("dependencies", [])}
        allowed_crates = {
            a.strip().split("::", maxsplit=1)[0].replace("-", "_")
            for a in allowed_imports
            if a and a.strip()
        }
        builtin_crates = {"std", "core", "alloc", "crate", "self", "super"}
        if pkg_crate:
            builtin_crates.add(pkg_crate)

        violations: list[ImportViolation] = []
        missing_deps: list[str] = []

        for child in tree.root_node.children:
            if child.type != "use_declaration":
                continue
            raw = _node_text(child, src_bytes).replace("use", "", 1).strip().rstrip(";").strip()
            root_crate = raw.lstrip(":").split("::", maxsplit=1)[0].strip()
            if not root_crate or root_crate.startswith("{"):
                continue
            line_no = child.start_point[0] + 1
            if root_crate in builtin_crates or root_crate in dep_crates or root_crate in allowed_crates:
                continue
            violations.append(
                ImportViolation(
                    module=root_crate,
                    line=line_no,
                    kind="disallowed_import",
                    message=f"Disallowed or undeclared Rust crate '{root_crate}' (not std, Cargo.toml, or Allowed imports).",
                )
            )
            if root_crate not in missing_deps:
                missing_deps.append(root_crate)

        return ImportValidationResult(
            valid=not violations,
            violations=violations,
            missing_dependencies=missing_deps,
        )

    def get_prompts(self) -> LanguagePrompts:
        return LanguagePrompts(
            coder_system=CODER_SYSTEM_PROMPT_RUST,
            tester_system=TESTER_SYSTEM_PROMPT_RUST,
            fixer_system=FIXER_SYSTEM_PROMPT_RUST,
            fixer_escalate_system=FIXER_ESCALATE_SYSTEM_PROMPT_RUST,
        )

    def spec_template(self, module_id: str = "01_example") -> str:
        title = module_id.replace("_", " ").title()
        return (
            f"# Module: {title}\n"
            "Language: rust\n"
            "## Goal\n"
            "One or two clear sentences describing what this Rust module provides.\n"
            "## Files\n"
            "- create: src/lib.rs\n"
            "- tests: tests/example_test.rs\n"
            "## Allowed imports\n"
            "- std\n"
            "## Interfaces\n"
            "- pub fn trim_or_err(value: &str) -> Result<String, String>\n"
            "## Depends on\n"
            "- (none)\n"
            "## Acceptance criteria\n"
            "- trim_or_err trims whitespace and returns Err on blank input\n"
            "## Examples\n"
            '- trim_or_err("  hi  ") -> Ok("hi")\n'
            '- trim_or_err("world") -> Ok("world")\n'
            '- trim_or_err("   ") -> Err(...)\n'
        )
