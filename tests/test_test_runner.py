"""Tests for localcode.test_runner (real pytest runs in tmp_path)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from localcode.config import LocalCodeConfig
from localcode.test_runner import (
    ErrorItem,
    build_test_command,
    cap_output,
    compute_error_hash,
    resolve_project_python,
    run_tests,
)


def test_build_test_command_uses_venv_or_sys_executable(tmp_path: Path) -> None:
    cfg = LocalCodeConfig(test_command="pytest -q -x")

    # Without .venv -> falls back to sys.executable
    assert resolve_project_python(tmp_path) == sys.executable
    cmd_no_venv = build_test_command(cfg, tmp_path)
    assert isinstance(cmd_no_venv, list)
    assert cmd_no_venv[:3] == [sys.executable, "-m", "pytest"]
    assert "--tb=short" in cmd_no_venv

    # With .venv -> uses project's own Python
    venv_py = (
        tmp_path / ".venv" / "Scripts" / "python.exe"
        if sys.platform == "win32"
        else tmp_path / ".venv" / "bin" / "python"
    )
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")

    assert resolve_project_python(tmp_path) == str(venv_py)
    cmd_venv = build_test_command(cfg, tmp_path)
    assert cmd_venv[0] == str(venv_py)


def test_run_tests_passing_case(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ok.py").write_text(
        "def test_add() -> None:\n    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )

    res = run_tests(LocalCodeConfig(), tmp_path)
    assert res.passed is True
    assert res.category == "passed"
    assert res.errors == []
    assert res.error_hash == ""
    assert res.duration >= 0.0


def test_run_tests_failing_case_extracts_file_line_and_message(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_fail.py").write_text(
        "def test_math() -> None:\n"
        "    x = 2 + 2\n"
        "    assert x == 5\n",
        encoding="utf-8",
    )

    res1 = run_tests(LocalCodeConfig(), tmp_path)
    assert res1.passed is False
    assert res1.category == "test_failure"
    assert len(res1.errors) >= 1
    err = res1.errors[0]
    assert err.file.endswith("tests/test_fail.py")
    assert err.line == 3
    assert "4 == 5" in err.message or "assert" in err.message.lower()
    assert res1.error_hash != ""

    # Error hash is stable across repeated runs
    res2 = run_tests(LocalCodeConfig(), tmp_path)
    assert res2.error_hash == res1.error_hash


def test_run_tests_syntax_and_collection_import_errors(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_syntax.py").write_text(
        "def broken(:\n    pass\n",
        encoding="utf-8",
    )

    res_syn = run_tests(LocalCodeConfig(), tmp_path)
    assert res_syn.passed is False
    assert res_syn.category == "syntax"
    assert len(res_syn.errors) >= 1
    assert res_syn.errors[0].file.endswith("tests/test_syntax.py")
    assert res_syn.errors[0].line == 1

    # Collection-time ImportError (cannot import name from local module)
    (tmp_path / "tests" / "test_syntax.py").unlink()
    (tmp_path / "helper_mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_bad_import.py").write_text(
        "from helper_mod import MISSING_SYMBOL\n\n"
        "def test_dummy() -> None:\n    assert MISSING_SYMBOL == 1\n",
        encoding="utf-8",
    )

    res_imp = run_tests(LocalCodeConfig(), tmp_path)
    assert res_imp.passed is False
    assert res_imp.category == "syntax"


def test_run_tests_environment_missing_module_and_missing_command(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_missing_dep.py").write_text(
        "import nonexistent_third_party_pkg_xyz123\n\n"
        "def test_never_runs() -> None:\n    assert True\n",
        encoding="utf-8",
    )

    res_mod = run_tests(LocalCodeConfig(), tmp_path)
    assert res_mod.passed is False
    assert res_mod.category == "environment"
    assert any("nonexistent_third_party_pkg_xyz123" in e.message for e in res_mod.errors)

    # Missing executable command
    bad_cmd_cfg = LocalCodeConfig(test_command="definitely_missing_test_runner_xyz -q")
    res_cmd = run_tests(bad_cmd_cfg, tmp_path)
    assert res_cmd.passed is False
    assert res_cmd.category == "environment"


def test_run_tests_timeout_kills_process_tree(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    child_pid_file = tmp_path / "child_pid.txt"
    (tmp_path / "tests" / "test_hang.py").write_text(
        "import subprocess, sys, time\n"
        f"from pathlib import Path\n"
        "def test_hangs() -> None:\n"
        "    proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"    Path({str(child_pid_file)!r}).write_text(str(proc.pid), encoding='utf-8')\n"
        "    time.sleep(30)\n",
        encoding="utf-8",
    )

    cfg = LocalCodeConfig(timeout_seconds=1)
    start = time.monotonic()
    res = run_tests(cfg, tmp_path)
    elapsed = time.monotonic() - start

    assert res.passed is False
    assert res.category == "timeout"
    assert elapsed < 10.0

    # Verify spawned child process was also killed (if it started before 1s timeout)
    if child_pid_file.is_file():
        child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
        time.sleep(0.2)
        alive = True
        try:
            os.kill(child_pid, 0)
        except OSError:
            alive = False
        assert alive is False


def test_output_cap_and_stable_error_hash(tmp_path: Path) -> None:
    long_text = "START_MARKER\n" + ("x" * 1000) + "\nEND_MARKER"
    capped = cap_output(long_text, 200)
    assert len(capped) <= 200
    assert capped.startswith("START_MARKER")
    assert capped.endswith("END_MARKER")
    assert "truncated" in capped

    # Verify run_tests enforces config.output_cap_chars
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_noisy.py").write_text(
        "def test_noise() -> None:\n"
        "    print('BEGIN_' + 'A' * 500 + '_END')\n"
        "    assert False\n",
        encoding="utf-8",
    )
    res = run_tests(LocalCodeConfig(output_cap_chars=150), tmp_path)
    assert len(res.raw_tail) <= 150

    # Verify memory addresses normalize to identical hashes
    h1 = compute_error_hash(
        "test_failure",
        [ErrorItem(file="tests/test_a.py", line=10, message="object at 0x00007FF12345ABCD failed")],
    )
    h2 = compute_error_hash(
        "test_failure",
        [ErrorItem(file="tests/test_a.py", line=10, message="object at 0x00007FF999999999 failed")],
    )
    assert h1 == h2
