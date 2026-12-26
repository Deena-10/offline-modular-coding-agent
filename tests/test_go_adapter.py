"""Tests for Phase 13.1 Go LanguageAdapter (unit + real Docker sandbox)."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.adapters import LanguageAdapter, get_adapter
from localcode.adapters.go import GoAdapter, parse_go_mod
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


def test_go_adapter_protocol_and_mod_parsing(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "go.mod").write_text(
        "module example.com/demo\n\n"
        "go 1.23\n\n"
        "require (\n"
        "\tgithub.com/google/uuid v1.6.0\n"
        ")\n",
        encoding="utf-8",
    )
    adapter = get_adapter("go")
    assert isinstance(adapter, LanguageAdapter)
    assert isinstance(adapter, GoAdapter)
    assert adapter.detect_project(tmp_path) is True

    mod_path, go_ver, deps = parse_go_mod(tmp_path)
    assert mod_path == "example.com/demo"
    assert go_ver == "1.23"
    assert [d.name for d in deps] == ["github.com/google/uuid"]
    assert len(adapter.manifest_hash(tmp_path)) == 64

    df_base = adapter.generate_base_dockerfile()
    assert "FROM golang:1.23-alpine" in df_base
    df_proj = adapter.generate_project_dockerfile(tmp_path)
    assert f"FROM {adapter.base_image_name}" in df_proj
    assert "RUN go mod download" in df_proj
    assert "Language: go" in adapter.spec_template("01_demo")


def test_go_import_validator_stdlib_project_declared_and_unknown(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "go.mod").write_text(
        "module example.com/demo\n\ngo 1.23\n\nrequire github.com/google/uuid v1.6.0\n",
        encoding="utf-8",
    )
    adapter = get_adapter("go")
    cfg = LocalCodeConfig(language="go")

    ok_code = (
        'package main\n\n'
        'import (\n'
        '\t"fmt"\n'
        '\t"net/http/httptest"\n'
        '\t"example.com/demo/pkg/calc"\n'
        '\t"github.com/google/uuid"\n'
        ')\n\n'
        'func main() { _, _, _ = fmt.Sprint(1), httptest.NewRecorder(), uuid.New(); _ = calc.Add }\n'
    )
    res_ok = adapter.validate_imports(ok_code, tmp_path, cfg)
    assert res_ok.valid is True

    bad_code = (
        'package main\n\n'
        'import (\n'
        '\t"fmt"\n'
        '\t"github.com/unknown/notdeclared"\n'
        ')\n'
        'func main() { _ = fmt.Sprint(1) }\n'
    )
    res_bad = adapter.validate_imports(bad_code, tmp_path, cfg)
    assert res_bad.valid is False
    assert res_bad.missing_dependencies == ["github.com/unknown/notdeclared"]

    syn_bad = adapter.validate_imports("package main\nfunc broken( {\n", tmp_path, cfg)
    assert syn_bad.valid is False
    assert syn_bad.syntax_error is not None


def test_go_tree_sitter_incremental_indexing(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    pkg = tmp_path / "pkg" / "calc"
    pkg.mkdir(parents=True)
    go_file = pkg / "calc.go"
    go_file.write_text(
        "package calc\n\n"
        "const DefaultBase = 10\n\n"
        "type Counter struct {\n\tValue int\n}\n\n"
        "func (c *Counter) Inc(step int) int {\n\tc.Value += step\n\treturn c.Value\n}\n\n"
        "func Add(a int, b int) int {\n\treturn a + b\n}\n\n"
        "func helper() int { return 0 }\n",
        encoding="utf-8",
    )
    (pkg / "calc_test.go").write_text("package calc\n", encoding="utf-8")

    adapter = get_adapter("go")
    res1 = adapter.update_context_map(tmp_path)
    assert res1.reparsed_files == ["pkg/calc/calc.go"]
    entry = res1.context_map["pkg/calc/calc.go"]
    assert entry["module"] == "calc"
    assert any("func Add(a int, b int) int" in fn["signature"] for fn in entry["functions"])
    assert not any("helper" in fn["name"] for fn in entry["functions"])
    assert any(c["name"].startswith("Counter") for c in entry["classes"])
    assert "DefaultBase" in entry["constants"]

    res2 = adapter.update_context_map(tmp_path)
    assert res2.reparsed_files == []
    assert res2.skipped_files == ["pkg/calc/calc.go"]


def test_go_test_json_parser_real_captured_output(tmp_path: Path) -> None:
    adapter = get_adapter("go")
    cfg = LocalCodeConfig(language="go")

    pass_json = (
        '{"Time":"2026-12-26T10:00:00Z","Action":"run","Package":"example.com/demo/pkg/calc","Test":"TestAdd"}\n'
        '{"Time":"2026-12-26T10:00:00Z","Action":"pass","Package":"example.com/demo/pkg/calc","Test":"TestAdd","Elapsed":0.01}\n'
        '{"Time":"2026-12-26T10:00:00Z","Action":"pass","Package":"example.com/demo/pkg/calc","Elapsed":0.02}\n'
    )
    res_pass = adapter.parse_test_results(pass_json, "", 0, tmp_path, cfg)
    assert res_pass.passed is True
    assert res_pass.category == "passed"

    fail_json = (
        '{"Time":"2026-12-26T10:00:00Z","Action":"run","Package":"example.com/demo/pkg/calc","Test":"TestAdd"}\n'
        '{"Time":"2026-12-26T10:00:00Z","Action":"output","Package":"example.com/demo/pkg/calc","Test":"TestAdd","Output":"    /app/pkg/calc/calc_test.go:14: expected 5, got 4\\n"}\n'
        '{"Time":"2026-12-26T10:00:00Z","Action":"fail","Package":"example.com/demo/pkg/calc","Test":"TestAdd","Elapsed":0.01}\n'
        '{"Time":"2026-12-26T10:00:00Z","Action":"fail","Package":"example.com/demo/pkg/calc","Elapsed":0.02}\n'
    )
    res_fail1 = adapter.parse_test_results(fail_json, "", 1, tmp_path, cfg)
    res_fail2 = adapter.parse_test_results(fail_json, "", 1, tmp_path, cfg)
    assert res_fail1.passed is False
    assert res_fail1.category == "test_failure"
    assert res_fail1.errors[0].file == "pkg/calc/calc_test.go"
    assert res_fail1.errors[0].line == 14
    assert res_fail1.error_hash == res_fail2.error_hash

    build_json = (
        '{"ImportPath":"example.com/demo/pkg/calc","Action":"build-output","Output":"./pkg/calc/calc.go:9:9: undefined: missingVar\\n"}\n'
        '{"ImportPath":"example.com/demo/pkg/calc","Action":"build-fail"}\n'
    )
    res_syn = adapter.parse_test_results(build_json, "", 1, tmp_path, cfg)
    assert res_syn.category == "syntax"
    assert res_syn.errors[0].file == "pkg/calc/calc.go"
    assert res_syn.errors[0].line == 9

    res_env = adapter.parse_test_results("", "go: github.com/x/y@v1.0.0: GOPROXY=off", 1, tmp_path, cfg)
    assert res_env.category == "environment"

    res_to = adapter.parse_test_results("", "", 1, tmp_path, cfg, timed_out=True)
    assert res_to.category == "timeout"


def test_go_docker_command_preserves_hardening_flags(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".agent" / "sandbox" / "tmp").mkdir(parents=True)
    cfg = LocalCodeConfig(language="go", sandbox="docker", docker_image="localcode-godemo")
    cmd = get_adapter("go").build_test_command(cfg, tmp_path, container_name="localcode-go-1")
    assert "--network" in cmd and cmd[cmd.index("--network") + 1] == "none"
    assert "--pids-limit" in cmd and cmd[cmd.index("--pids-limit") + 1] == "256"
    assert "--cap-drop" in cmd and cmd[cmd.index("--cap-drop") + 1] == "ALL"
    assert "--security-opt" in cmd and cmd[cmd.index("--security-opt") + 1] == "no-new-privileges"
    assert "GOPROXY=off" in cmd
    assert "GOCACHE=/app/.agent/sandbox/tmp/go-build" in cmd
    assert cmd[-4:] == ["go", "test", "-json", "./..."]


def test_go_docker_real_sandbox_pass_fail_and_network_blocked() -> None:
    if not _DOCKER_OK:
        pytest.skip(f"Docker daemon is not running: {_DOCKER_REASON}")

    ws = safe_make_workspace(prefix="go_p13_")
    image_name = ""
    try:
        init_project(ws, add_gitignore=True, default_sandbox="docker")
        (ws / "go.mod").write_text("module example.com/gotest\n\ngo 1.23\n", encoding="utf-8")
        pkg = ws / "pkg" / "calc"
        pkg.mkdir(parents=True)
        (pkg / "calc.go").write_text(
            "package calc\n\nfunc Add(a int, b int) int { return a + b }\n",
            encoding="utf-8",
        )
        (pkg / "calc_test.go").write_text(
            'package calc\n\nimport "testing"\n\n'
            'func TestAdd(t *testing.T) {\n'
            '\tif Add(2, 3) != 5 { t.Fatal("bad") }\n'
            '}\n',
            encoding="utf-8",
        )
        cfg = LocalCodeConfig(language="go", sandbox="docker")
        build_res = build_sandbox_image(ws, cfg)
        image_name = build_res.image_name

        res_ok = run_tests(cfg, ws)
        assert res_ok.passed is True, res_ok.raw_tail

        (pkg / "calc_test.go").write_text(
            'package calc\n\nimport ("net"; "testing"; "time")\n\n'
            'func TestNetBlocked(t *testing.T) {\n'
            '\t_, err := net.DialTimeout("tcp", "1.1.1.1:80", 500*time.Millisecond)\n'
            '\tif err == nil { t.Fatal("expected network to be blocked") }\n'
            '}\n',
            encoding="utf-8",
        )
        res_net = run_tests(cfg, ws)
        assert res_net.passed is True, res_net.raw_tail

        (pkg / "calc_test.go").write_text(
            'package calc\n\nimport "testing"\n\n'
            'func TestFail(t *testing.T) {\n'
            '\tif Add(2, 3) != 99 { t.Fatal("mismatch") }\n'
            '}\n',
            encoding="utf-8",
        )
        res_fail = run_tests(cfg, ws)
        assert res_fail.passed is False
        assert res_fail.category == "test_failure"
        assert res_fail.errors[0].file == "pkg/calc/calc_test.go"
    finally:
        if image_name:
            remove_labeled_sandbox_image(image_name)
        safe_rmtree(ws)
