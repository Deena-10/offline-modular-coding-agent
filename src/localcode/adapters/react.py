"""React LanguageAdapter: Vite + Vitest + Testing Library + jsdom (no real browser)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from localcode.adapters.base import LanguagePrompts
from localcode.adapters.javascript import (
    FIXER_ESCALATE_SYSTEM_PROMPT_JS,
    FIXER_SYSTEM_PROMPT_JS,
    JavaScriptAdapter,
    _extract_js_imports,
    _NODE_BUILTINS,
    _parser_for_path,
    _pkg_root_name,
    parse_package_json,
)
from localcode.config import LocalCodeConfig
from localcode.import_validator import ImportValidationResult, ImportViolation, SyntaxErrorInfo
from localcode.sandbox import build_docker_run_args
from localcode.workspace import resolve_in_jail

REACT_BASE_IMAGE = "localcode-base-react:22-alpine"
_DOCKER_PROJECT_LABEL = "localcode.project"

CODER_SYSTEM_PROMPT_REACT = """HARD RULES:
1. Write ONLY the single requested React TypeScript file (` ```tsx ` fenced block).
2. Use `import React` only if needed; export components/hooks as named exports (`export function MyComponent(...)`).
3. Use ONLY `react`, `react-dom`, dependencies in `package.json`, relative imports, or ALLOWED IMPORTS.
4. Implement every prop, state transition, event handler, and ARIA/text output from EXAMPLES.
5. Output ONLY one fenced ```tsx code block. No explanations or prose.

Example output:
```tsx
import { useState } from "react";

export function Counter({ initial = 0 }: { initial?: number }) {
  const [count, setCount] = useState(initial);
  return <button onClick={() => setCount(count + 1)}>Count: {count}</button>;
}
```

REMINDER: Use only allowed imports. Output only ```tsx code."""

TESTER_SYSTEM_PROMPT_REACT = """HARD RULES:
1. Write Vitest + `@testing-library/react` unit tests in `jsdom` for ONE `*.test.tsx` file covering every item in EXAMPLES and ACCEPTANCE CRITERIA.
2. Always call `afterEach(cleanup)` from `@testing-library/react` + `vitest` so tests do not leak DOM state.
3. Use `render`, `screen`, and `fireEvent` from `@testing-library/react` (no real browser, no `@testing-library/jest-dom` custom matchers unless listed in ALLOWED IMPORTS).
4. Import the component with a relative path from `../src/...`.
5. Output ONLY one fenced ```tsx code block. No explanations or prose.

Example output:
```tsx
import { describe, it, expect, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { Counter } from "../src/Counter";

afterEach(cleanup);

describe("Counter", () => {
  it("increments on click", () => {
    render(<Counter initial={1} />);
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getByRole("button").textContent).toContain("Count: 2");
  });
});
```

REMINDER: Call `afterEach(cleanup)`. Output only ```tsx code."""


class ReactAdapter(JavaScriptAdapter):
    """Adapter #5: React (Vite + Vitest + Testing Library + jsdom, offline Docker)."""

    name: str = "react"
    display_name: str = "React"
    supported: bool = True
    experimental: bool = True
    base_image_name: str = REACT_BASE_IMAGE
    source_extension: str = ".tsx"
    default_source_dirs: tuple[str, ...] = ("src",)
    default_test_dirs: tuple[str, ...] = ("tests",)

    def detect_project(self, project_root: Path) -> bool:
        root = project_root.resolve()
        if any(root.rglob("*.tsx")) or any(root.rglob("*.jsx")):
            return True
        deps = {d.name for d in self.parse_dependencies(root)}
        return "react" in deps

    def generate_base_dockerfile(self) -> str:
        return (
            "FROM localcode-base-node:22-alpine\n"
            'LABEL localcode.base="react"\n'
            "WORKDIR /opt/localcode\n"
            "RUN npm_config_offline=false npm install --no-audit --no-fund "
            "react react-dom @types/react @types/react-dom "
            "@testing-library/react @testing-library/jest-dom jsdom "
            "&& ln -sfn /opt/localcode/node_modules /node_modules\n"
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
        test_cmd = (
            f"{tsc_prefix}vitest run --environment jsdom "
            "--reporter=json --outputFile=/app/.agent/sandbox/tmp/test_report.json"
        )
        inner = ["sh", "-c", test_cmd]
        if config.sandbox == "docker":
            return build_docker_run_args(
                config,
                project_root,
                inner,
                container_name=container_name or "localcode-react",
                extra_env={
                    "npm_config_offline": "true",
                    "HOME": "/app/.agent/sandbox/tmp",
                    "TMPDIR": "/app/.agent/sandbox/tmp",
                },
            )
        return ["npm", "test"]

    def validate_imports(
        self,
        source: str,
        project_root: Path,
        config: LocalCodeConfig,
        *,
        allowed_imports: Sequence[str] = (),
        context_map: Mapping[str, object] | None = None,
        target_rel_path: str | None = None,
    ) -> ImportValidationResult:
        src_bytes = source.encode("utf-8")
        tree = _parser_for_path(target_rel_path or "Component.tsx").parse(src_bytes)
        if tree.root_node.has_error:
            return ImportValidationResult(
                valid=False,
                syntax_error=SyntaxErrorInfo(line=1, message="React TSX/JSX syntax error detected by tree-sitter."),
            )

        pkg_info = parse_package_json(project_root)
        dep_names = (
            {d.name for d in pkg_info.get("dependencies", [])}
            | {"react", "react-dom", "vitest", "@testing-library/react", "@testing-library/jest-dom"}
        )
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
                    message=f"Disallowed or undeclared React import '{imp}' (not in package.json or Allowed imports).",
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
            coder_system=CODER_SYSTEM_PROMPT_REACT,
            tester_system=TESTER_SYSTEM_PROMPT_REACT,
            fixer_system=FIXER_SYSTEM_PROMPT_JS,
            fixer_escalate_system=FIXER_ESCALATE_SYSTEM_PROMPT_JS,
        )

    def spec_template(self, module_id: str = "01_example") -> str:
        title = module_id.replace("_", " ").title()
        return (
            f"# Module: {title}\n"
            "Language: react\n"
            "## Goal\n"
            "One or two clear sentences describing what this React component provides.\n"
            "## Files\n"
            "- create: src/Counter.tsx\n"
            "- tests: tests/Counter.test.tsx\n"
            "## Allowed imports\n"
            "- react\n"
            "- vitest\n"
            "- @testing-library/react\n"
            "## Interfaces\n"
            "- export function Counter(props: { initial?: number }): JSX.Element\n"
            "## Depends on\n"
            "- (none)\n"
            "## Acceptance criteria\n"
            "- Renders a button showing `Count: <n>` starting at `initial` (default 0) and increments on click.\n"
            "## Examples\n"
            '- render(<Counter />) -> button text "Count: 0"\n'
            '- render(<Counter initial={3} />) -> button text "Count: 3"\n'
            '- click button once -> button text "Count: 4"\n'
        )
