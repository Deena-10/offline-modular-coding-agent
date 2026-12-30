"""Tests for Phase 13.5 Rust LanguageAdapter (unit + real Docker sandbox)."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.adapters import LanguageAdapter, get_adapter
from localcode.adapters.rust import RustAdapter, parse_cargo_toml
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

_SAMPLE_CARGO = """[package]
name = "rust_demo"
version = "0.1.0"
edition = "2021"

[dependencies]
itoa = "1.0"
"""


def test_rust_adapter_protocol_and_cargo_parsing(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "Cargo.toml").write_text(_SAMPLE_CARGO, encoding="utf-8")

    adapter = get_adapter("rust")
    assert isinstance(adapter, LanguageAdapter)
    assert isinstance(adapter, RustAdapter)
    assert adapter.detect_project(tmp_path) is True

    info = parse_cargo_toml(tmp_path)
    assert info["package_name"] == "rust_demo"
    assert [d.name for d in info["dependencies"]] == ["itoa"]
    assert len(adapter.manifest_hash(tmp_path)) == 64

    assert "FROM rust:1.83-slim" in adapter.generate_base_dockerfile()
    assert "cargo fetch" in adapter.generate_project_dockerfile(tmp_path)


def test_rust_import_validator_and_tree_sitter_incremental(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "Cargo.toml").write_text(_SAMPLE_CARGO, encoding="utf-8")
    (tmp_path / "src").mkdir()
    lib = tmp_path / "src" / "lib.rs"
    lib.write_text(
        "use std::collections::HashMap;\n"
        "use itoa::Buffer;\n\n"
        "pub const MAX_VAL: usize = 10;\n"
        "pub struct Counter { pub count: usize }\n"
        "impl Counter { pub fn inc(&mut self) -> usize { self.count += 1; self.count } }\n"
        "pub fn add(a: i32, b: i32) -> i32 { a + b }\n"
        "fn private_helper() {}\n",
        encoding="utf-8",
    )

    adapter = get_adapter("rust")
    cfg = LocalCodeConfig(language="rust")

    res1 = adapter.update_context_map(tmp_path)
    assert res1.reparsed_files == ["src/lib.rs"]
    entry = res1.context_map["src/lib.rs"]
    assert any("pub fn add(a: i32, b: i32) -> i32" in f["signature"] for f in entry["functions"])
    assert not any("private_helper" in f["name"] for f in entry["functions"])
    assert entry["classes"][0]["name"] == "Counter"
    assert "MAX_VAL" in entry["constants"]

    res2 = adapter.update_context_map(tmp_path)
    assert res2.reparsed_files == []
    assert res2.skipped_files == ["src/lib.rs"]

    assert adapter.validate_imports(lib.read_text(encoding="utf-8"), tmp_path, cfg).valid is True
    bad = adapter.validate_imports("use serde::Serialize;\n", tmp_path, cfg)
    assert bad.valid is False
    assert bad.missing_dependencies == ["serde"]


def test_rust_cargo_and_rustc_output_parsing(tmp_path: Path) -> None:
    adapter = get_adapter("rust")
    cfg = LocalCodeConfig(language="rust")

    rustc_out = (
        "error[E0425]: cannot find value `x` in this scope\n"
        " --> /app/src/lib.rs:4:5\n"
    )
    res_syn = adapter.parse_test_results("", rustc_out, 101, tmp_path, cfg)
    assert res_syn.category == "syntax"
    assert res_syn.errors[0].file == "src/lib.rs"
    assert res_syn.errors[0].line == 4

    panic_out = (
        "thread 'test_add' panicked at /app/tests/calc_test.rs:5:5:\n"
        "assertion `left == right` failed\n"
        "test test_add ... FAILED\n"
    )
    res_fail1 = adapter.parse_test_results(panic_out, "", 101, tmp_path, cfg)
    res_fail2 = adapter.parse_test_results(panic_out, "", 101, tmp_path, cfg)
    assert res_fail1.category == "test_failure"
    assert res_fail1.errors[0].file == "tests/calc_test.rs"
    assert res_fail1.errors[0].line == 5
    assert res_fail1.error_hash == res_fail2.error_hash

    res_env = adapter.parse_test_results("", "error: as --offline was used", 101, tmp_path, cfg)
    assert res_env.category == "environment"

    res_to = adapter.parse_test_results("", "", 1, tmp_path, cfg, timed_out=True)
    assert res_to.category == "timeout"


def test_rust_docker_real_sandbox_cargo_offline() -> None:
    if not _DOCKER_OK:
        pytest.skip(f"Docker daemon is not running: {_DOCKER_REASON}")

    ws = safe_make_workspace(prefix="rust_p13_")
    image_name = ""
    try:
        init_project(ws, add_gitignore=True, default_sandbox="docker")
        (ws / "Cargo.toml").write_text(
            '[package]\nname = "rust_demo"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        (ws / "src").mkdir()
        (ws / "tests").mkdir()
        (ws / "src" / "lib.rs").write_text("pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8")
        (ws / "tests" / "calc_test.rs").write_text(
            "use rust_demo::add;\n#[test]\nfn test_add() { assert_eq!(add(2, 3), 5); }\n",
            encoding="utf-8",
        )

        cfg = LocalCodeConfig(language="rust", sandbox="docker")
        bres = build_sandbox_image(ws, cfg)
        image_name = bres.image_name

        res_ok = run_tests(cfg, ws)
        assert res_ok.passed is True, res_ok.raw_tail

        (ws / "tests" / "calc_test.rs").write_text(
            "use rust_demo::add;\n#[test]\nfn test_fail() { assert_eq!(add(2, 3), 99); }\n",
            encoding="utf-8",
        )
        res_fail = run_tests(cfg, ws)
        assert res_fail.passed is False
        assert res_fail.category == "test_failure"
        assert res_fail.errors[0].file == "tests/calc_test.rs"
    finally:
        if image_name:
            remove_labeled_sandbox_image(image_name)
        safe_rmtree(ws)
