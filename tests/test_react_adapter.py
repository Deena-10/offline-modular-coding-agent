"""Tests for Phase 13.4 React LanguageAdapter (unit + real jsdom Docker sandbox)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from localcode.adapters import LanguageAdapter, get_adapter
from localcode.adapters.react import ReactAdapter
from localcode.config import LocalCodeConfig
from localcode.sandbox import (
    build_sandbox_image,
    check_docker_daemon,
    remove_labeled_sandbox_image,
)
from localcode.test_guard import safe_make_workspace, safe_rmtree
from localcode.test_runner import run_tests
from localcode.workspace import init_project

_DOCKER_OK, _DOCKER_REASON = check_docker_daemon()

_REACT_PKG = {
    "name": "react-demo",
    "version": "1.0.0",
    "type": "module",
    "scripts": {"test": "vitest run --environment jsdom"},
    "dependencies": {"react": "^18.3.1", "react-dom": "^18.3.1"},
    "devDependencies": {
        "vitest": "^2.1.0",
        "typescript": "^5.7.0",
        "@types/react": "^18.3.0",
        "@types/react-dom": "^18.3.0",
        "@testing-library/react": "^16.0.0",
        "jsdom": "^25.0.0",
    },
}

_REACT_TSCONFIG = {
    "compilerOptions": {
        "target": "ES2022",
        "module": "ESNext",
        "moduleResolution": "Bundler",
        "jsx": "react-jsx",
        "strict": True,
        "skipLibCheck": True,
        "noEmit": True,
    },
    "include": ["src/**/*", "tests/**/*"],
}


def test_react_adapter_protocol_and_tsx_indexing(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "package.json").write_text(json.dumps(_REACT_PKG), encoding="utf-8")
    (tmp_path / "src").mkdir()
    comp = tmp_path / "src" / "Counter.tsx"
    comp.write_text(
        'import { useState } from "react";\n'
        "export function Counter({ initial = 0 }: { initial?: number }) {\n"
        "  const [count, setCount] = useState(initial);\n"
        "  return <button onClick={() => setCount(count + 1)}>Count: {count}</button>;\n"
        "}\n",
        encoding="utf-8",
    )

    adapter = get_adapter("react")
    assert isinstance(adapter, LanguageAdapter)
    assert isinstance(adapter, ReactAdapter)
    assert adapter.detect_project(tmp_path) is True
    assert "Language: react" in adapter.spec_template("01_counter")

    cfg = LocalCodeConfig(language="react")
    assert adapter.validate_imports(comp.read_text(encoding="utf-8"), tmp_path, cfg, target_rel_path="src/Counter.tsx").valid is True
    bad = adapter.validate_imports('import axios from "axios";\n', tmp_path, cfg, target_rel_path="src/Counter.tsx")
    assert bad.valid is False
    assert bad.missing_dependencies == ["axios"]

    res1 = adapter.update_context_map(tmp_path)
    assert res1.reparsed_files == ["src/Counter.tsx"]
    assert any("Counter" in f["name"] for f in res1.context_map["src/Counter.tsx"]["functions"])


def test_react_docker_real_sandbox_jsdom_no_browser() -> None:
    if not _DOCKER_OK:
        pytest.skip(f"Docker daemon is not running: {_DOCKER_REASON}")

    ws = safe_make_workspace(prefix="react_p13_")
    image_name = ""
    try:
        init_project(ws, add_gitignore=True, default_sandbox="docker")
        (ws / "package.json").write_text(json.dumps(_REACT_PKG), encoding="utf-8")
        (ws / "tsconfig.json").write_text(json.dumps(_REACT_TSCONFIG), encoding="utf-8")
        (ws / "src").mkdir()
        (ws / "tests").mkdir()
        (ws / "src" / "Counter.tsx").write_text(
            'import { useState } from "react";\n'
            "export function Counter({ initial = 0 }: { initial?: number }) {\n"
            "  const [count, setCount] = useState(initial);\n"
            "  return <button onClick={() => setCount(count + 1)}>Count: {count}</button>;\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "tests" / "Counter.test.tsx").write_text(
            'import { describe, it, expect, afterEach } from "vitest";\n'
            'import { render, screen, fireEvent, cleanup } from "@testing-library/react";\n'
            'import { Counter } from "../src/Counter";\n'
            "afterEach(cleanup);\n"
            'describe("Counter", () => {\n'
            '  it("increments", () => {\n'
            "    render(<Counter initial={1} />);\n"
            '    fireEvent.click(screen.getByRole("button"));\n'
            '    expect(screen.getByRole("button").textContent).toContain("Count: 2");\n'
            "  });\n"
            "});\n",
            encoding="utf-8",
        )

        cfg = LocalCodeConfig(language="react", sandbox="docker")
        bres = build_sandbox_image(ws, cfg)
        image_name = bres.image_name

        res_ok = run_tests(cfg, ws)
        assert res_ok.passed is True, res_ok.raw_tail

        (ws / "tests" / "Counter.test.tsx").write_text(
            'import { describe, it, expect, afterEach } from "vitest";\n'
            'import { render, screen, cleanup } from "@testing-library/react";\n'
            'import { Counter } from "../src/Counter";\n'
            "afterEach(cleanup);\n"
            'describe("Counter", () => {\n'
            '  it("fails", () => {\n'
            "    render(<Counter initial={1} />);\n"
            '    expect(screen.getByRole("button").textContent).toContain("Count: 999");\n'
            "  });\n"
            "});\n",
            encoding="utf-8",
        )
        res_fail = run_tests(cfg, ws)
        assert res_fail.passed is False
        assert res_fail.category == "test_failure"
        assert res_fail.errors[0].file == "tests/Counter.test.tsx"
    finally:
        if image_name:
            remove_labeled_sandbox_image(image_name)
        safe_rmtree(ws)
