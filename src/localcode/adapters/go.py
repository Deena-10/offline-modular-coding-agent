"""Go LanguageAdapter: go.mod parser, tree-sitter-go indexer, go test -json parser, and Docker sandbox."""

from __future__ import annotations

import hashlib
import json
import re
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

GO_BASE_IMAGE = "localcode-base-go:1.23-alpine"
_DOCKER_PROJECT_LABEL = "localcode.project"

_GO_MOD_MODULE_RE = re.compile(r"^\s*module\s+(\S+)", re.MULTILINE)
_GO_MOD_VERSION_RE = re.compile(r"^\s*go\s+(\S+)", re.MULTILINE)
_GO_ERR_LINE_RE = re.compile(r"^\s*(?:\./|/app/)?([^:\r\n]+\.go):(\d+)(?::\d+)?:\s*(.+)$")

CODER_SYSTEM_PROMPT_GO = """HARD RULES:
1. Write ONLY the single requested Go file.
2. Start with the exact `package <name>` declaration matching the target folder or go.mod package.
3. Use ONLY Go standard library packages, packages declared in go.mod, project packages shown in SIGNATURES, or ALLOWED IMPORTS.
4. Implement every interface, acceptance criterion, and example cleanly with idiomatic Go error handling.
5. Output ONLY one fenced ```go code block. No explanations or prose.

Example output:
```go
package calc

import "errors"

func Add(a int, b int) (int, error) {
\tif a < 0 || b < 0 {
\t\treturn 0, errors.New("negative input")
\t}
\treturn a + b, nil
}
```

REMINDER: Use only allowed imports. Output only ```go code."""

TESTER_SYSTEM_PROMPT_GO = """HARD RULES:
1. Write Go `testing` unit tests for ONE `*_test.go` file covering every item in EXAMPLES and ACCEPTANCE CRITERIA.
2. Use the SAME `package <name>` as the production file under test.
3. Use ONLY Go standard library (`testing`, `net/http/httptest` for HTTP handlers, etc.), go.mod dependencies, and ALLOWED IMPORTS.
4. Write explicit assertions (`t.Fatalf` / `t.Errorf`) for every concrete input/output pair in EXAMPLES.
5. Output ONLY one fenced ```go code block. No explanations or prose.

Example output:
```go
package calc

import "testing"

func TestAdd(t *testing.T) {
\tgot, err := Add(2, 3)
\tif err != nil || got != 5 {
\t\tt.Fatalf("expected 5, got %d (err=%v)", got, err)
\t}
}
```

REMINDER: Output only ```go code."""

FIXER_SYSTEM_PROMPT_GO = """HARD RULES:
1. Fix ONLY the small import, undefined-name, or syntax error reported below.
2. Make an actual code change: SEARCH and REPLACE must NOT be identical.
3. Output ONLY optional `FILE: <path>` plus Aider-style SEARCH/REPLACE blocks.

Example:
<<<<<<< SEARCH
\t"fmt"
=======
\t"fmt"
\t"strings"
>>>>>>> REPLACE

REMINDER: Use only allowed imports. Output only SEARCH/REPLACE blocks."""

FIXER_ESCALATE_SYSTEM_PROMPT_GO = """HARD RULES:
1. Write a clean, fresh implementation of the failing Go file from scratch using the spec, EXAMPLES, error, and failing test below.
2. Do NOT repeat the mistakes listed in FAILED APPROACHES.
3. Keep the exact `package <name>` declaration and required imports from ALLOWED IMPORTS.
4. Default to regenerating the target production `.go` file. ONLY if the failing test itself contradicts ACCEPTANCE CRITERIA or EXAMPLES, put `FILE: <test_file_path>` on the first line and rewrite the failing test without skipping or removing assertions.
5. Output ONLY optional `FILE: ...` plus one fenced ```go code block. No prose.

REMINDER: Output only ```go code."""


def _make_go_parser() -> Any:
    try:
        import tree_sitter
        import tree_sitter_go
    except ImportError as exc:
        raise RuntimeError(
            f"Go adapter requires tree-sitter and tree-sitter-go ({exc}). "
            "Use D:\\Local Code Agent\\.venv\\Scripts\\python.exe."
        ) from exc
    return tree_sitter.Parser(tree_sitter.Language(tree_sitter_go.language()))


def parse_go_mod(project_root: Path) -> tuple[str, str, list[DeclaredDependency]]:
    """Parse go.mod returning (module_path, go_version, declared_dependencies)."""
    root = project_root.resolve()
    go_mod = resolve_in_jail(root, "go.mod")
    if not go_mod.is_file():
        return "", "", []
    text = go_mod.read_text(encoding="utf-8", errors="replace")

    mod_match = _GO_MOD_MODULE_RE.search(text)
    module_path = mod_match.group(1).strip() if mod_match else ""
    ver_match = _GO_MOD_VERSION_RE.search(text)
    go_version = ver_match.group(1).strip() if ver_match else ""

    deps: list[DeclaredDependency] = []
    seen: set[str] = set()
    in_require_block = False

    for raw_line in text.splitlines():
        line = raw_line.split("//", maxsplit=1)[0].strip()
        if not line:
            continue
        if line.startswith("require ("):
            in_require_block = True
            continue
        if in_require_block:
            if line == ")":
                in_require_block = False
                continue
            parts = line.split()
            if len(parts) >= 2 and parts[0] not in seen:
                seen.add(parts[0])
                deps.append(DeclaredDependency(name=parts[0], version_spec=parts[1]))
            continue
        if line.startswith("require "):
            rest = line[len("require ") :].strip()
            parts = rest.split()
            if len(parts) >= 2 and parts[0] not in seen:
                seen.add(parts[0])
                deps.append(DeclaredDependency(name=parts[0], version_spec=parts[1]))

    return module_path, go_version, deps


def _is_go_stdlib(import_path: str) -> bool:
    """In Go, stdlib packages never contain a '.' in their first path element."""
    if not import_path:
        return False
    first_seg = import_path.split("/", maxsplit=1)[0]
    return "." not in first_seg


def _is_exported_go_ident(name: str) -> bool:
    return bool(name) and name[0].isupper()


def _node_text(node: Any, src_bytes: bytes) -> str:
    return src_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def index_go_file(
    file_path: Path,
    project_root: Path,
    *,
    content_hash: str | None = None,
) -> dict[str, Any]:
    """Extract package, imports, and exported Go types/functions/methods using tree-sitter-go."""
    root = project_root.resolve()
    resolved = resolve_in_jail(root, file_path)
    rel = resolved.relative_to(root)
    src_bytes = resolved.read_bytes()
    file_hash = content_hash or hashlib.sha256(src_bytes).hexdigest()

    parser = _make_go_parser()
    tree = parser.parse(src_bytes)
    root_node = tree.root_node

    pkg_name = rel.parent.name if rel.parent != Path(".") else "main"
    imports: list[str] = []
    functions: list[dict[str, str]] = []
    classes: list[dict[str, Any]] = []
    constants: list[str] = []
    methods_by_type: dict[str, list[str]] = {}

    for child in root_node.children:
        if child.type == "package_clause":
            for sub in child.children:
                if sub.type == "package_identifier":
                    pkg_name = _node_text(sub, src_bytes)
        elif child.type == "import_declaration":
            stack = [child]
            while stack:
                cur = stack.pop()
                if cur.type == "import_spec":
                    path_node = cur.child_by_field_name("path")
                    if path_node is not None:
                        imp = _node_text(path_node, src_bytes).strip('"`')
                        if imp:
                            imports.append(imp)
                else:
                    stack.extend(cur.children)
        elif child.type == "function_declaration":
            name_node = child.child_by_field_name("name")
            if name_node is not None:
                fname = _node_text(name_node, src_bytes)
                if _is_exported_go_ident(fname):
                    sig_end = child.child_by_field_name("body").start_byte if child.child_by_field_name("body") else child.end_byte
                    sig = src_bytes[child.start_byte : sig_end].decode("utf-8", errors="replace").strip()
                    functions.append({"name": fname, "signature": sig})
        elif child.type == "method_declaration":
            name_node = child.child_by_field_name("name")
            recv_node = child.child_by_field_name("receiver")
            if name_node is not None:
                mname = _node_text(name_node, src_bytes)
                if _is_exported_go_ident(mname):
                    sig_end = child.child_by_field_name("body").start_byte if child.child_by_field_name("body") else child.end_byte
                    sig = src_bytes[child.start_byte : sig_end].decode("utf-8", errors="replace").strip()
                    recv_txt = _node_text(recv_node, src_bytes) if recv_node is not None else ""
                    type_match = re.search(r"\*?\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)$", recv_txt)
                    if type_match:
                        methods_by_type.setdefault(type_match.group(1), []).append(sig)
                    else:
                        functions.append({"name": mname, "signature": sig})
        elif child.type == "type_declaration":
            for sub in child.children:
                if sub.type == "type_spec":
                    name_node = sub.child_by_field_name("name")
                    type_node = sub.child_by_field_name("type")
                    if name_node is not None:
                        tname = _node_text(name_node, src_bytes)
                        if _is_exported_go_ident(tname):
                            kind = "interface" if (type_node and type_node.type == "interface_type") else "struct"
                            classes.append({"name": f"{tname} ({kind})", "bases": [], "fields": [], "methods": []})
        elif child.type in {"const_declaration", "var_declaration"}:
            for sub in child.children:
                if sub.type in {"const_spec", "var_spec"}:
                    name_node = sub.child_by_field_name("name")
                    if name_node is not None:
                        cname = _node_text(name_node, src_bytes)
                        if _is_exported_go_ident(cname):
                            constants.append(cname)

    for cls in classes:
        base_name = cls["name"].split(" ", maxsplit=1)[0]
        if base_name in methods_by_type:
            cls["methods"] = methods_by_type.pop(base_name)
    for orphan_type, ms in methods_by_type.items():
        classes.append({"name": orphan_type, "bases": [], "fields": [], "methods": ms})

    return {
        "module": pkg_name,
        "hash": file_hash,
        "classes": classes,
        "functions": functions,
        "constants": sorted(set(constants)),
        "imports": sorted(set(imports)),
    }


def _discover_go_source_files(project_root: Path, exclude: Sequence[str]) -> list[Path]:
    root = project_root.resolve()
    excluded = set(exclude)
    found: list[Path] = []
    for path in sorted(root.rglob("*.go")):
        if not path.is_file() or path.name.endswith("_test.go"):
            continue
        rel = path.relative_to(root)
        if any(part in excluded for part in rel.parts):
            continue
        found.append(path)
    return found


def _translate_go_path(raw_path: str, project_root: Path) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if cleaned.startswith("/app/"):
        return cleaned[len("/app/") :]
    if cleaned.startswith("./"):
        return cleaned[2:]
    root_posix = project_root.resolve().as_posix().rstrip("/") + "/"
    if cleaned.lower().startswith(root_posix.lower()):
        return cleaned[len(root_posix) :]
    return cleaned


class GoAdapter:
    """Adapter #2: Go (go.mod, tree-sitter-go, go test -json, GOPROXY=off Docker sandbox)."""

    name: str = "go"
    display_name: str = "Go"
    supported: bool = True
    experimental: bool = True
    base_image_name: str = GO_BASE_IMAGE
    source_extension: str = ".go"
    default_source_dirs: tuple[str, ...] = ("pkg", "internal", "cmd", ".")
    default_test_dirs: tuple[str, ...] = ("pkg", "internal", ".")

    def is_available(self) -> tuple[bool, str]:
        try:
            import tree_sitter  # noqa: F401
            import tree_sitter_go  # noqa: F401
            return True, ""
        except ImportError as exc:
            return False, f"Missing {exc.name or 'tree_sitter_go'}; use .venv Python."

    def detect_project(self, project_root: Path) -> bool:
        root = project_root.resolve()
        if (root / "go.mod").is_file():
            return True
        return any(root.rglob("*.go"))

    def parse_dependencies(self, project_root: Path) -> list[DeclaredDependency]:
        _, _, deps = parse_go_mod(project_root)
        return deps

    def manifest_hash(self, project_root: Path) -> str:
        root = project_root.resolve()
        go_mod = resolve_in_jail(root, "go.mod")
        if not go_mod.is_file():
            return "none"
        h = hashlib.sha256(go_mod.read_bytes())
        go_sum = resolve_in_jail(root, "go.sum")
        if go_sum.is_file():
            h.update(go_sum.read_bytes())
        return h.hexdigest()

    def generate_base_dockerfile(self) -> str:
        return (
            "FROM golang:1.23-alpine\n"
            'LABEL localcode.base="go"\n'
            "ENV CGO_ENABLED=0\n"
            "WORKDIR /app\n"
        )

    def generate_project_dockerfile(self, project_root: Path) -> str:
        root = project_root.resolve()
        proj_label = re.sub(r"[^A-Za-z0-9._-]+", "-", root.name).strip("-") or "project"
        label_line = f'LABEL {_DOCKER_PROJECT_LABEL}="{proj_label}"\n'
        go_mod = resolve_in_jail(root, "go.mod")
        if go_mod.is_file():
            _, _, deps = parse_go_mod(root)
            copy_line = "COPY go.mod go.sum* ./\n"
            dl_line = "RUN go mod download\n" if deps else ""
            return (
                f"FROM {self.base_image_name}\n"
                f"{label_line}"
                "WORKDIR /app\n"
                f"{copy_line}"
                f"{dl_line}"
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
        inner = ["go", "test", "-json", "./..."]
        if config.sandbox == "docker":
            return build_docker_run_args(
                config,
                project_root,
                inner,
                container_name=container_name or "localcode-go",
                extra_env={
                    "GOPROXY": "off",
                    "GOCACHE": "/app/.agent/sandbox/tmp/go-build",
                    "GOTMPDIR": "/app/.agent/sandbox/tmp",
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

        # Parse `go test -json` NDJSON events and compiler lines
        test_outputs: dict[tuple[str, str], list[str]] = {}
        failed_tests: list[tuple[str, str]] = []
        build_outputs: list[str] = []
        build_failed = False

        for raw_line in stdout.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                ev = json.loads(stripped)
            except ValueError:
                build_outputs.append(stripped)
                continue
            if not isinstance(ev, dict):
                continue
            action = str(ev.get("Action", ""))
            pkg = str(ev.get("Package", ev.get("ImportPath", "")))
            test_name = str(ev.get("Test", ""))
            output = str(ev.get("Output", ""))
            if action == "output" and output:
                if test_name:
                    test_outputs.setdefault((pkg, test_name), []).append(output.rstrip("\r\n"))
                else:
                    build_outputs.append(output.rstrip("\r\n"))
            elif action == "build-output" and output:
                build_outputs.append(output.rstrip("\r\n"))
            elif action == "build-fail":
                build_failed = True
            elif action == "fail" and test_name:
                failed_tests.append((pkg, test_name))

        for line in stderr.splitlines():
            if line.strip():
                build_outputs.append(line.strip())

        mod_path, _, _ = parse_go_mod(root)
        errors: list[ErrorItem] = []
        for pkg, tname in failed_tests:
            pkg_rel = ""
            if mod_path and pkg.startswith(mod_path + "/"):
                pkg_rel = pkg[len(mod_path) + 1 :].strip("/")
            lines = test_outputs.get((pkg, tname), [])
            matched_file = ""
            matched_line: int | None = None
            msg_lines: list[str] = []
            for ln in lines:
                m = _GO_ERR_LINE_RE.match(ln)
                if m and not matched_file:
                    raw_f = _translate_go_path(m.group(1), root)
                    if pkg_rel and "/" not in raw_f and not (root / raw_f).exists():
                        raw_f = f"{pkg_rel}/{raw_f}"
                    matched_file = raw_f
                    matched_line = int(m.group(2))
                    msg_lines.append(m.group(3).strip())
                elif ln.strip() and not ln.startswith(("--- FAIL:", "=== RUN", "=== PAUSE", "=== CONT")):
                    msg_lines.append(ln.strip())
            errors.append(
                ErrorItem(
                    file=matched_file,
                    line=matched_line,
                    message=" | ".join(msg_lines[:4]) or f"{tname} failed",
                    test_name=tname,
                )
            )

        for ln in build_outputs:
            m = _GO_ERR_LINE_RE.match(ln)
            if m:
                errors.append(
                    ErrorItem(
                        file=_translate_go_path(m.group(1), root),
                        line=int(m.group(2)),
                        message=m.group(3).strip(),
                    )
                )

        lower = combined.lower()
        if (
            "goproxy=off" in lower
            or "cannot find module" in lower
            or "missing go.sum entry" in lower
            or "go.mod file not found" in lower
            or "executable file not found" in lower
            or "docker daemon not reachable" in lower
        ):
            category = "environment"
        elif build_failed or (
            not failed_tests
            and any(
                tok in lower
                for tok in (
                    "syntax error:",
                    "undefined:",
                    "imported and not used",
                    "cannot use",
                    "declared and not used",
                    "expected ",
                )
            )
        ):
            category = "syntax"
        elif failed_tests:
            category = "test_failure"
        else:
            category = "syntax" if errors else "test_failure"

        if not errors:
            tail_lines = [ln.strip() for ln in combined.splitlines() if ln.strip()][-3:]
            errors = [ErrorItem(file="", line=None, message=" | ".join(tail_lines) or "go test failed")]

        err_hash = compute_error_hash(category, errors, capped)
        return TestResult(
            passed=False,
            category=category,
            errors=errors,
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
        return index_go_file(file_path, project_root)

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
            targets = _discover_go_source_files(root, ex)
        else:
            targets = [resolve_in_jail(root, f) for f in files if str(f).endswith(".go")]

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
            context_map[rel_key] = index_go_file(path, root, content_hash=cur_hash)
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
        parser = _make_go_parser()
        tree = parser.parse(src_bytes)
        if tree.root_node.has_error:
            return ImportValidationResult(
                valid=False,
                syntax_error=SyntaxErrorInfo(line=1, message="Go syntax error detected by tree-sitter-go."),
            )

        mod_path, _, deps = parse_go_mod(project_root)
        dep_names = {d.name for d in deps}
        allowed_set = {a.strip().strip('"`') for a in allowed_imports if a and a.strip()}

        violations: list[ImportViolation] = []
        missing_deps: list[str] = []

        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type == "import_spec":
                path_node = node.child_by_field_name("path")
                if path_node is None:
                    continue
                imp = _node_text(path_node, src_bytes).strip('"`')
                line_no = node.start_point[0] + 1
                if _is_go_stdlib(imp):
                    continue
                if mod_path and (imp == mod_path or imp.startswith(mod_path + "/")):
                    continue
                if any(imp == d or imp.startswith(d + "/") for d in dep_names):
                    continue
                if any(imp == a or imp.startswith(a + "/") for a in allowed_set):
                    continue
                violations.append(
                    ImportViolation(
                        module=imp,
                        line=line_no,
                        kind="disallowed_import",
                        message=f"Disallowed or undeclared Go import '{imp}' (not in stdlib, go.mod, or Allowed imports).",
                    )
                )
                if imp not in missing_deps:
                    missing_deps.append(imp)
            else:
                stack.extend(node.children)

        return ImportValidationResult(
            valid=not violations,
            violations=violations,
            missing_dependencies=missing_deps,
        )

    def get_prompts(self) -> LanguagePrompts:
        return LanguagePrompts(
            coder_system=CODER_SYSTEM_PROMPT_GO,
            tester_system=TESTER_SYSTEM_PROMPT_GO,
            fixer_system=FIXER_SYSTEM_PROMPT_GO,
            fixer_escalate_system=FIXER_ESCALATE_SYSTEM_PROMPT_GO,
        )

    def spec_template(self, module_id: str = "01_example") -> str:
        title = module_id.replace("_", " ").title()
        return (
            f"# Module: {title}\n"
            "Language: go\n"
            "## Goal\n"
            "One or two clear sentences describing what this Go package provides.\n"
            "## Files\n"
            "- create: pkg/example/example.go\n"
            "- tests: pkg/example/example_test.go\n"
            "## Allowed imports\n"
            "- errors\n"
            "- strings\n"
            "## Interfaces\n"
            "- func TrimValue(value string) (string, error)\n"
            "## Depends on\n"
            "- (none)\n"
            "## Acceptance criteria\n"
            "- TrimValue trims whitespace and returns an error on blank input\n"
            "## Examples\n"
            '- TrimValue("  hi  ") -> "hi", nil\n'
            '- TrimValue("world") -> "world", nil\n'
            '- TrimValue("   ") -> "", error\n'
        )
