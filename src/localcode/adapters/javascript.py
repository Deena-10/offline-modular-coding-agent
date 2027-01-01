"""JavaScript/TypeScript LanguageAdapter: package.json, tree-sitter JS/TS, Vitest/Jest/tsc parser."""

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

NODE_BASE_IMAGE = "localcode-base-node:22-alpine"
_DOCKER_PROJECT_LABEL = "localcode.project"

_NODE_BUILTINS: frozenset[str] = frozenset(
    {
        "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants",
        "crypto", "dgram", "diagnostics_channel", "dns", "domain", "events", "fs", "http",
        "http2", "https", "inspector", "module", "net", "os", "path", "perf_hooks", "process",
        "punycode", "querystring", "readline", "repl", "stream", "string_decoder", "sys",
        "timers", "tls", "trace_events", "tty", "url", "util", "v8", "vm", "wasi",
        "worker_threads", "zlib",
    }
)

_TSC_ERR_RE = re.compile(r"^\s*(?:/app/)?([^(\r\n]+\.(?:ts|tsx|js|jsx))\((\d+),\d+\):\s*error\s+(TS\d+:\s*.+)$")
_JS_STACK_RE = re.compile(r"(?:/app/)?([^:\s()\r\n]+\.(?:ts|tsx|js|jsx|mjs)):(\d+):\d+")

CODER_SYSTEM_PROMPT_JS = """HARD RULES:
1. Write ONLY the single requested JavaScript/TypeScript file (` ```ts ` or ` ```js ` fenced block).
2. Use ES module `export` syntax (`export function ...`, `export class ...`).
3. Use ONLY Node built-ins (`node:*`), dependencies in `package.json`, relative project imports, or ALLOWED IMPORTS.
4. Implement every interface, acceptance criterion, and example cleanly.
5. Output ONLY one fenced ```ts code block. No explanations or prose.

Example output:
```ts
export function add(a: number, b: number): number {
  return a + b;
}
```

REMINDER: Use only allowed imports. Output only ```ts code."""

TESTER_SYSTEM_PROMPT_JS = """HARD RULES:
1. Write Vitest unit tests (`import { describe, it, expect } from "vitest"`) for ONE `*.test.ts` / `*.test.js` file covering every item in EXAMPLES and ACCEPTANCE CRITERIA.
2. Import the tested symbols using relative paths from `../src/...` (matching the target file location).
3. Use ONLY `vitest`, Node built-ins, `package.json` dependencies (e.g. `supertest` for HTTP apps), and ALLOWED IMPORTS.
4. Write explicit `expect(...)` assertions for every concrete input/output pair in EXAMPLES.
5. Output ONLY one fenced ```ts code block. No explanations or prose.

Example output:
```ts
import { describe, it, expect } from "vitest";
import { add } from "../src/calc";

describe("add", () => {
  it("adds two numbers", () => {
    expect(add(2, 3)).toBe(5);
  });
});
```

REMINDER: Output only ```ts code."""

FIXER_SYSTEM_PROMPT_JS = """HARD RULES:
1. Fix ONLY the small import, type, or syntax error reported below.
2. Make an actual code change: SEARCH and REPLACE must NOT be identical.
3. Output ONLY optional `FILE: <path>` plus Aider-style SEARCH/REPLACE blocks.

REMINDER: Use only allowed imports. Output only SEARCH/REPLACE blocks."""

FIXER_ESCALATE_SYSTEM_PROMPT_JS = """HARD RULES:
1. Write a clean, fresh implementation of the failing file from scratch using the spec, EXAMPLES, error, and failing test below.
2. Do NOT repeat the mistakes listed in FAILED APPROACHES.
3. Keep the exact exported symbol names and allowed imports.
4. Default to regenerating the target production file. ONLY if the failing test contradicts ACCEPTANCE CRITERIA or EXAMPLES, put `FILE: <test_file_path>` on line 1 and rewrite the failing test without skipping or removing assertions.
5. Output ONLY optional `FILE: ...` plus one fenced ```ts code block. No prose.

REMINDER: Output only ```ts code."""


def _parser_for_path(path_or_name: str) -> Any:
    try:
        import tree_sitter
        import tree_sitter_javascript
        import tree_sitter_typescript
    except ImportError as exc:
        raise RuntimeError(
            f"JS/TS/React adapter requires tree-sitter packages ({exc}). "
            "Use D:\\Local Code Agent\\.venv\\Scripts\\python.exe."
        ) from exc
    lower = path_or_name.lower()
    if lower.endswith(".tsx"):
        return tree_sitter.Parser(tree_sitter.Language(tree_sitter_typescript.language_tsx()))
    if lower.endswith((".ts", ".mts", ".cts")):
        return tree_sitter.Parser(tree_sitter.Language(tree_sitter_typescript.language_typescript()))
    return tree_sitter.Parser(tree_sitter.Language(tree_sitter_javascript.language()))


def parse_package_json(project_root: Path) -> dict[str, Any]:
    """Parse package.json returning name, test_framework, has_typescript, and dependencies."""
    root = project_root.resolve()
    pkg_path = resolve_in_jail(root, "package.json")
    if not pkg_path.is_file():
        return {"name": "", "test_framework": "vitest", "has_typescript": False, "dependencies": []}
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
    except ValueError:
        return {"name": "", "test_framework": "vitest", "has_typescript": False, "dependencies": []}
    if not isinstance(data, dict):
        return {"name": "", "test_framework": "vitest", "has_typescript": False, "dependencies": []}

    deps: list[DeclaredDependency] = []
    seen: set[str] = set()
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        sec_map = data.get(section)
        if isinstance(sec_map, dict):
            for name, ver in sec_map.items():
                sname = str(name).strip()
                if sname and sname not in seen:
                    seen.add(sname)
                    deps.append(DeclaredDependency(name=sname, version_spec=str(ver)))

    dep_names = {d.name for d in deps}
    test_fw = "jest" if ("jest" in dep_names and "vitest" not in dep_names) else "vitest"
    has_ts = "typescript" in dep_names or (root / "tsconfig.json").is_file()
    return {
        "name": str(data.get("name", "")),
        "test_framework": test_fw,
        "has_typescript": has_ts,
        "dependencies": deps,
    }


def _node_text(node: Any, src_bytes: bytes) -> str:
    return src_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _extract_js_imports(tree: Any, src_bytes: bytes) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "import_statement":
            src_node = node.child_by_field_name("source")
            if src_node is not None:
                mod = _node_text(src_node, src_bytes).strip("'\"")
                if mod:
                    out.append((mod, node.start_point[0] + 1))
        elif node.type == "call_expression":
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is not None and _node_text(fn, src_bytes) == "require" and args is not None:
                for ch in args.children:
                    if ch.type == "string":
                        mod = _node_text(ch, src_bytes).strip("'\"")
                        if mod:
                            out.append((mod, node.start_point[0] + 1))
                        break
        stack.extend(node.children)
    return out


def index_js_file(
    file_path: Path,
    project_root: Path,
    *,
    content_hash: str | None = None,
) -> dict[str, Any]:
    """Extract exported functions, classes, interfaces/types, constants, and imports using tree-sitter."""
    root = project_root.resolve()
    resolved = resolve_in_jail(root, file_path)
    rel = resolved.relative_to(root)
    src_bytes = resolved.read_bytes()
    file_hash = content_hash or hashlib.sha256(src_bytes).hexdigest()

    tree = _parser_for_path(resolved.name).parse(src_bytes)
    imports = sorted({mod for mod, _ in _extract_js_imports(tree, src_bytes)})
    functions: list[dict[str, str]] = []
    classes: list[dict[str, Any]] = []
    constants: list[str] = []

    for child in tree.root_node.children:
        if child.type != "export_statement":
            continue
        for sub in child.children:
            if sub.type == "function_declaration":
                name_n = sub.child_by_field_name("name")
                body_n = sub.child_by_field_name("body")
                if name_n is not None:
                    fname = _node_text(name_n, src_bytes)
                    sig_end = body_n.start_byte if body_n else sub.end_byte
                    sig = src_bytes[sub.start_byte : sig_end].decode("utf-8", errors="replace").strip()
                    functions.append({"name": fname, "signature": f"export {sig}"})
            elif sub.type == "class_declaration":
                name_n = sub.child_by_field_name("name")
                body_n = sub.child_by_field_name("body")
                cname = _node_text(name_n, src_bytes) if name_n else "AnonymousClass"
                methods: list[str] = []
                if body_n is not None:
                    for m in body_n.children:
                        if m.type == "method_definition":
                            mb = m.child_by_field_name("body")
                            end = mb.start_byte if mb else m.end_byte
                            methods.append(src_bytes[m.start_byte : end].decode("utf-8", errors="replace").strip())
                classes.append({"name": cname, "bases": [], "fields": [], "methods": methods})
            elif sub.type in {"interface_declaration", "type_alias_declaration"}:
                name_n = sub.child_by_field_name("name")
                if name_n is not None:
                    classes.append({"name": _node_text(name_n, src_bytes), "bases": [], "fields": [], "methods": []})
            elif sub.type == "lexical_declaration":
                for decl in sub.children:
                    if decl.type == "variable_declarator":
                        vn = decl.child_by_field_name("name")
                        if vn is not None:
                            constants.append(_node_text(vn, src_bytes))

    return {
        "module": rel.with_suffix("").as_posix(),
        "hash": file_hash,
        "classes": classes,
        "functions": functions,
        "constants": sorted(set(constants)),
        "imports": imports,
    }


def _discover_js_source_files(project_root: Path, exclude: Sequence[str]) -> list[Path]:
    root = project_root.resolve()
    excluded = set(exclude)
    exts = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
    found: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in exts:
            continue
        if any(s in path.name for s in (".test.", ".spec.")) or path.name.endswith(".d.ts"):
            continue
        rel = path.relative_to(root)
        if any(part in excluded for part in rel.parts):
            continue
        if rel.parts and rel.parts[0] in {"tests", "test"}:
            continue
        found.append(path)
    return found


def _translate_js_path(raw_path: str, project_root: Path) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if cleaned.startswith("/app/"):
        return cleaned[len("/app/") :]
    root_posix = project_root.resolve().as_posix().rstrip("/") + "/"
    if cleaned.lower().startswith(root_posix.lower()):
        return cleaned[len(root_posix) :]
    return cleaned


def _pkg_root_name(imp: str) -> str:
    if imp.startswith("@"):
        parts = imp.split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 else imp
    return imp.split("/", maxsplit=1)[0]


class JavaScriptAdapter:
    """Adapter #4: JavaScript/TypeScript (Node 22 LTS, Vitest/Jest, tsc, tree-sitter JS/TS)."""

    name: str = "javascript"
    display_name: str = "JS / TS"
    supported: bool = True
    experimental: bool = True
    base_image_name: str = NODE_BASE_IMAGE
    source_extension: str = ".ts"
    default_source_dirs: tuple[str, ...] = ("src",)
    default_test_dirs: tuple[str, ...] = ("tests",)

    def is_available(self) -> tuple[bool, str]:
        try:
            import tree_sitter  # noqa: F401
            import tree_sitter_javascript  # noqa: F401
            import tree_sitter_typescript  # noqa: F401
            return True, ""
        except ImportError as exc:
            return False, f"Missing {exc.name or 'tree_sitter_javascript'}; use .venv Python."

    def detect_project(self, project_root: Path) -> bool:
        root = project_root.resolve()
        if (root / "package.json").is_file() or (root / "tsconfig.json").is_file():
            return True
        return any(root.rglob("*.ts")) or any(root.rglob("*.js"))

    def parse_dependencies(self, project_root: Path) -> list[DeclaredDependency]:
        return list(parse_package_json(project_root)["dependencies"])

    def manifest_hash(self, project_root: Path) -> str:
        root = project_root.resolve()
        pkg = resolve_in_jail(root, "package.json")
        if not pkg.is_file():
            return "none"
        h = hashlib.sha256(pkg.read_bytes())
        lock = resolve_in_jail(root, "package-lock.json")
        if lock.is_file():
            h.update(lock.read_bytes())
        return h.hexdigest()

    def generate_base_dockerfile(self) -> str:
        # Install into /opt/localcode/node_modules and symlink /node_modules (parent of /app)
        # so Windows host mounts at /app never collide with Linux node_modules.
        return (
            "FROM node:22-alpine\n"
            'LABEL localcode.base="javascript"\n'
            "WORKDIR /opt/localcode\n"
            "RUN npm install --no-audit --no-fund vitest typescript @types/node "
            "&& ln -sfn /opt/localcode/node_modules /node_modules\n"
            "ENV NODE_PATH=/opt/localcode/node_modules\n"
            "ENV PATH=/opt/localcode/node_modules/.bin:$PATH\n"
            "WORKDIR /app\n"
        )

    def generate_project_dockerfile(self, project_root: Path) -> str:
        root = project_root.resolve()
        proj_label = re.sub(r"[^A-Za-z0-9._-]+", "-", root.name).strip("-") or "project"
        label_line = f'LABEL {_DOCKER_PROJECT_LABEL}="{proj_label}"\n'
        pkg = resolve_in_jail(root, "package.json")
        if pkg.is_file():
            has_lock = (root / "package-lock.json").is_file()
            if has_lock:
                return (
                    f"FROM {self.base_image_name}\n"
                    f"{label_line}"
                    "WORKDIR /opt/localcode\n"
                    "COPY package.json package-lock.json ./\n"
                    "RUN npm_config_offline=false npm ci --no-audit --no-fund\n"
                    "WORKDIR /app\n"
                )
            return (
                f"FROM {self.base_image_name}\n"
                f"{label_line}"
                "WORKDIR /opt/localcode\n"
                "RUN rm -f package-lock.json\n"
                "COPY package.json ./\n"
                "RUN npm_config_offline=false npm install --no-audit --no-fund\n"
                "WORKDIR /app\n"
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
        root = project_root.resolve()
        pkg_info = parse_package_json(root)
        tsc_prefix = "tsc --noEmit --skipLibCheck && " if pkg_info.get("has_typescript") else ""
        if pkg_info.get("test_framework") == "jest":
            test_cmd = f"{tsc_prefix}jest --json --outputFile=/app/.agent/sandbox/tmp/test_report.json"
        else:
            test_cmd = f"{tsc_prefix}vitest run --reporter=json --outputFile=/app/.agent/sandbox/tmp/test_report.json"
        inner = ["sh", "-c", test_cmd]
        if config.sandbox == "docker":
            return build_docker_run_args(
                config,
                project_root,
                inner,
                container_name=container_name or "localcode-js",
                extra_env={
                    "npm_config_offline": "true",
                    "HOME": "/app/.agent/sandbox/tmp",
                    "TMPDIR": "/app/.agent/sandbox/tmp",
                },
            )
        return ["npm", "test"]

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

        errors: list[ErrorItem] = []
        tsc_errors: list[ErrorItem] = []

        for line in combined.splitlines():
            m = _TSC_ERR_RE.match(line)
            if m:
                tsc_errors.append(
                    ErrorItem(
                        file=_translate_js_path(m.group(1), root),
                        line=int(m.group(2)),
                        message=m.group(3).strip(),
                    )
                )

        report_file = root / ".agent" / "sandbox" / "tmp" / "test_report.json"
        if report_file.is_file():
            try:
                data = json.loads(report_file.read_text(encoding="utf-8", errors="replace"))
                for suite in data.get("testResults", []):
                    suite_file = _translate_js_path(str(suite.get("name", "")), root)
                    for ar in suite.get("assertionResults", []):
                        if ar.get("status") == "failed":
                            msgs = ar.get("failureMessages") or []
                            first_msg = str(msgs[0]).splitlines()[0] if msgs else "Assertion failed"
                            line_no: int | None = None
                            if msgs:
                                sm = _JS_STACK_RE.search(str(msgs[0]))
                                if sm:
                                    line_no = int(sm.group(2))
                            errors.append(
                                ErrorItem(
                                    file=suite_file,
                                    line=line_no,
                                    message=first_msg[:300],
                                    test_name=str(ar.get("fullName") or ar.get("title") or ""),
                                )
                            )
            except (OSError, ValueError):
                pass

        if not errors and not tsc_errors:
            for line in combined.splitlines():
                sm = _JS_STACK_RE.search(line)
                if sm:
                    errors.append(
                        ErrorItem(
                            file=_translate_js_path(sm.group(1), root),
                            line=int(sm.group(2)),
                            message=line.strip()[:300],
                        )
                    )
                    break

        lower = combined.lower()
        if (
            "cannot find module" in lower
            or "err_module_not_found" in lower
            or "enotfound" in lower
            or "npm_config_offline" in lower
            or "command not found" in lower
            or "docker daemon not reachable" in lower
        ):
            category = "environment"
            all_errs = errors or tsc_errors
        elif tsc_errors or "syntaxerror:" in lower:
            category = "syntax"
            all_errs = tsc_errors or errors
        else:
            category = "test_failure"
            all_errs = errors or tsc_errors

        if not all_errs:
            tail = [ln.strip() for ln in combined.splitlines() if ln.strip()][-3:]
            all_errs = [ErrorItem(file="", line=None, message=" | ".join(tail) or "vitest/tsc failed")]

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
        return index_js_file(file_path, project_root)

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
            targets = _discover_js_source_files(root, ex)
        else:
            targets = [
                resolve_in_jail(root, f)
                for f in files
                if Path(str(f)).suffix.lower() in {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
            ]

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
            context_map[rel_key] = index_js_file(path, root, content_hash=cur_hash)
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
        tree = _parser_for_path(target_rel_path or "file.ts").parse(src_bytes)
        if tree.root_node.has_error:
            return ImportValidationResult(
                valid=False,
                syntax_error=SyntaxErrorInfo(line=1, message="JS/TS syntax error detected by tree-sitter."),
            )

        pkg_info = parse_package_json(project_root)
        dep_names = {d.name for d in pkg_info.get("dependencies", [])} | {"vitest", "jest"}
        allowed_set = {a.strip().strip("'\"") for a in allowed_imports if a and a.strip()}

        violations: list[ImportViolation] = []
        missing_deps: list[str] = []

        for imp, line_no in _extract_js_imports(tree, src_bytes):
            if imp.startswith((".", "/", "node:")):
                continue
            root_pkg = _pkg_root_name(imp)
            if root_pkg in _NODE_BUILTINS or root_pkg in dep_names or imp in allowed_set or root_pkg in allowed_set:
                continue
            violations.append(
                ImportViolation(
                    module=imp,
                    line=line_no,
                    kind="disallowed_import",
                    message=f"Disallowed or undeclared JS/TS import '{imp}' (not Node built-in, package.json, or Allowed imports).",
                )
            )
            if root_pkg not in missing_deps:
                missing_deps.append(root_pkg)

        return ImportValidationResult(
            valid=not violations,
            violations=violations,
            missing_dependencies=missing_deps,
        )

    def get_prompts(self) -> LanguagePrompts:
        return LanguagePrompts(
            coder_system=CODER_SYSTEM_PROMPT_JS,
            tester_system=TESTER_SYSTEM_PROMPT_JS,
            fixer_system=FIXER_SYSTEM_PROMPT_JS,
            fixer_escalate_system=FIXER_ESCALATE_SYSTEM_PROMPT_JS,
        )

    def spec_template(self, module_id: str = "01_example") -> str:
        title = module_id.replace("_", " ").title()
        return (
            f"# Module: {title}\n"
            "Language: javascript\n"
            "## Goal\n"
            "One or two clear sentences describing what this TypeScript/JavaScript module provides.\n"
            "## Files\n"
            "- create: src/example.ts\n"
            "- tests: tests/example.test.ts\n"
            "## Allowed imports\n"
            "- vitest\n"
            "## Interfaces\n"
            "- export function trimOrThrow(value: string): string\n"
            "## Depends on\n"
            "- (none)\n"
            "## Acceptance criteria\n"
            "- trimOrThrow trims whitespace and throws an Error on blank input\n"
            "## Examples\n"
            '- trimOrThrow("  hi  ") -> "hi"\n'
            '- trimOrThrow("world") -> "world"\n'
            '- trimOrThrow("   ") -> throws Error\n'
        )
