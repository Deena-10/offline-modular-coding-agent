"""Tests for Phase 13.3 JS/TS LanguageAdapter (unit + real Docker sandbox)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from localcode.adapters import LanguageAdapter, get_adapter
from localcode.adapters.javascript import JavaScriptAdapter, parse_package_json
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

_SAMPLE_PKG = {
    "name": "js-demo",
    "version": "1.0.0",
    "type": "module",
    "scripts": {"test": "vitest run"},
    "devDependencies": {
        "vitest": "^2.1.0",
        "typescript": "^5.7.0",
    },
}

_SAMPLE_TSCONFIG = {
    "compilerOptions": {
        "target": "ES2022",
        "module": "ESNext",
        "moduleResolution": "Bundler",
        "strict": True,
        "noEmit": True,
    },
    "include": ["src/**/*", "tests/**/*"],
}


def test_js_adapter_protocol_and_package_json_parsing(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "package.json").write_text(json.dumps(_SAMPLE_PKG), encoding="utf-8")
    (tmp_path / "tsconfig.json").write_text(json.dumps(_SAMPLE_TSCONFIG), encoding="utf-8")

    adapter = get_adapter("javascript")
    assert isinstance(adapter, LanguageAdapter)
    assert isinstance(adapter, JavaScriptAdapter)
    assert adapter.detect_project(tmp_path) is True

    info = parse_package_json(tmp_path)
    assert info["test_framework"] == "vitest"
    assert info["has_typescript"] is True
    assert {d.name for d in info["dependencies"]} == {"vitest", "typescript"}
    assert len(adapter.manifest_hash(tmp_path)) == 64

    assert "/node_modules" in adapter.generate_base_dockerfile()
    assert "npm install" in adapter.generate_project_dockerfile(tmp_path)


def test_js_import_validator_and_tree_sitter_incremental(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "package.json").write_text(json.dumps(_SAMPLE_PKG), encoding="utf-8")
    src = tmp_path / "src"
    src.mkdir()
    calc = src / "calc.ts"
    calc.write_text(
        'import path from "node:path";\n\n'
        "export const VERSION = 1;\n"
        "export interface Pair { a: number; b: number; }\n"
        "export function add(a: number, b: number): number { return a + b; }\n",
        encoding="utf-8",
    )

    adapter = get_adapter("javascript")
    cfg = LocalCodeConfig(language="javascript")

    res1 = adapter.update_context_map(tmp_path)
    assert res1.reparsed_files == ["src/calc.ts"]
    entry = res1.context_map["src/calc.ts"]
    assert any("add(a: number, b: number): number" in f["signature"] for f in entry["functions"])
    assert "VERSION" in entry["constants"]

    res2 = adapter.update_context_map(tmp_path)
    assert res2.reparsed_files == []
    assert res2.skipped_files == ["src/calc.ts"]

    assert adapter.validate_imports(calc.read_text(encoding="utf-8"), tmp_path, cfg).valid is True
    bad = adapter.validate_imports('import lodash from "lodash";\n', tmp_path, cfg)
    assert bad.valid is False
    assert bad.missing_dependencies == ["lodash"]


def test_js_vitest_json_and_tsc_output_parsing(tmp_path: Path) -> None:
    adapter = get_adapter("javascript")
    cfg = LocalCodeConfig(language="javascript")

    tsc_out = "/app/src/calc.ts(4,10): error TS2322: Type 'string' is not assignable to type 'number'.\n"
    res_syn = adapter.parse_test_results(tsc_out, "", 2, tmp_path, cfg)
    assert res_syn.category == "syntax"
    assert res_syn.errors[0].file == "src/calc.ts"
    assert res_syn.errors[0].line == 4

    tmp_dir = tmp_path / ".agent" / "sandbox" / "tmp"
    tmp_dir.mkdir(parents=True)
    (tmp_dir / "test_report.json").write_text(
        json.dumps(
            {
                "success": False,
                "testResults": [
                    {
                        "name": "/app/tests/calc.test.ts",
                        "assertionResults": [
                            {
                                "status": "failed",
                                "fullName": "add adds numbers",
                                "failureMessages": [
                                    "AssertionError: expected 5 to be 99\n    at /app/tests/calc.test.ts:5:18"
                                ],
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    res_fail1 = adapter.parse_test_results("FAIL tests/calc.test.ts", "", 1, tmp_path, cfg)
    res_fail2 = adapter.parse_test_results("FAIL tests/calc.test.ts", "", 1, tmp_path, cfg)
    assert res_fail1.category == "test_failure"
    assert res_fail1.errors[0].file == "tests/calc.test.ts"
    assert res_fail1.errors[0].line == 5
    assert res_fail1.error_hash == res_fail2.error_hash

    res_env = adapter.parse_test_results("", "Error: Cannot find module 'xyz'", 1, tmp_path, cfg)
    assert res_env.category == "environment"

    res_to = adapter.parse_test_results("", "", 1, tmp_path, cfg, timed_out=True)
    assert res_to.category == "timeout"


def test_js_docker_real_sandbox_vitest_and_tsc() -> None:
    if not _DOCKER_OK:
        pytest.skip(f"Docker daemon is not running: {_DOCKER_REASON}")

    ws = safe_make_workspace(prefix="js_p13_")
    image_name = ""
    try:
        init_project(ws, add_gitignore=True, default_sandbox="docker")
        (ws / "package.json").write_text(json.dumps(_SAMPLE_PKG), encoding="utf-8")
        (ws / "tsconfig.json").write_text(json.dumps(_SAMPLE_TSCONFIG), encoding="utf-8")
        (ws / "src").mkdir()
        (ws / "tests").mkdir()
        (ws / "src" / "calc.ts").write_text(
            "export function add(a: number, b: number): number { return a + b; }\n",
            encoding="utf-8",
        )
        (ws / "tests" / "calc.test.ts").write_text(
            'import { describe, it, expect } from "vitest";\n'
            'import { add } from "../src/calc";\n'
            'describe("add", () => { it("works", () => { expect(add(2, 3)).toBe(5); }); });\n',
            encoding="utf-8",
        )
        cfg = LocalCodeConfig(language="javascript", sandbox="docker")
        bres = build_sandbox_image(ws, cfg)
        image_name = bres.image_name

        res_ok = run_tests(cfg, ws)
        assert res_ok.passed is True, res_ok.raw_tail

        (ws / "tests" / "calc.test.ts").write_text(
            'import { describe, it, expect } from "vitest";\n'
            'import { add } from "../src/calc";\n'
            'describe("add", () => { it("fails", () => { expect(add(2, 3)).toBe(99); }); });\n',
            encoding="utf-8",
        )
        res_fail = run_tests(cfg, ws)
        assert res_fail.passed is False
        assert res_fail.category == "test_failure"
        assert res_fail.errors[0].file == "tests/calc.test.ts"
    finally:
        if image_name:
            remove_labeled_sandbox_image(image_name)
        safe_rmtree(ws)
