"""Tests for Phase 5b Docker sandbox (unit + real Docker integration tests)."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Generator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from localcode.cli import app
from localcode.config import LocalCodeConfig
from localcode.sandbox import (
    build_docker_run_args,
    build_sandbox_image,
    check_docker_daemon,
    check_rebuild_needed,
    container_exists,
    default_docker_image_name,
    docker_image_exists,
)
from localcode.test_guard import (
    TEST_WORKSPACES_ROOT,
    assert_inside_project_repo,
    cleanup_docker_artifacts,
    cleanup_stale_workspaces,
    safe_make_workspace,
    safe_rmtree,
)
from localcode.test_runner import _parse_junit_xml, _parse_stdout_errors, build_test_command, run_tests
from localcode.workspace import init_project

_DOCKER_OK, _DOCKER_REASON = check_docker_daemon()


def test_build_test_command_docker_args_and_path_translation(tmp_path: Path) -> None:
    cfg = LocalCodeConfig(
        sandbox="docker",
        docker_image="localcode-demo",
        docker_memory="2g",
        docker_cpus=2,
        docker_network="none",
        source_dirs=["src"],
    )
    (tmp_path / ".git").mkdir()
    (tmp_path / ".agent" / "sandbox" / "tmp").mkdir(parents=True)
    host_xml = tmp_path / ".agent" / "sandbox" / "tmp" / "report.xml"

    cmd = build_test_command(
        cfg,
        tmp_path,
        junit_xml_path=host_xml,
        container_name="localcode-test123",
    )
    assert isinstance(cmd, list)
    assert cmd[:4] == ["docker", "run", "--rm", "--name"]
    assert "localcode-test123" in cmd
    assert "--network" in cmd and cmd[cmd.index("--network") + 1] == "none"
    assert "--memory" in cmd and cmd[cmd.index("--memory") + 1] == "2g"
    assert "--cpus" in cmd and cmd[cmd.index("--cpus") + 1] == "2"
    assert "--pids-limit" in cmd and cmd[cmd.index("--pids-limit") + 1] == "256"
    assert "--cap-drop" in cmd and cmd[cmd.index("--cap-drop") + 1] == "ALL"
    assert "--security-opt" in cmd and cmd[cmd.index("--security-opt") + 1] == "no-new-privileges"
    assert "-v" in cmd and f"{tmp_path.resolve()}:/app" in cmd
    assert f"{(tmp_path / '.git').resolve()}:/app/.git:ro" in cmd
    assert f"{(tmp_path / '.agent').resolve()}:/app/.agent:ro" in cmd
    assert f"{(tmp_path / '.agent' / 'sandbox' / 'tmp').resolve()}:/app/.agent/sandbox/tmp" in cmd
    assert "-w" in cmd and cmd[cmd.index("-w") + 1] == "/app"
    assert "-e" in cmd and cmd[cmd.index("-e") + 1] == "PYTHONPATH=/app:/app/src"
    assert "--junitxml=/app/.agent/sandbox/tmp/report.xml" in cmd

    # Verify Linux container paths translate back cleanly to project-relative paths
    errs = _parse_stdout_errors(
        "/app/tests/test_calc.py:7: AssertionError\nE   assert 3 == 4\n",
        tmp_path,
    )
    assert errs
    assert errs[0].file == "tests/test_calc.py"
    assert errs[0].line == 7

    xml_path = tmp_path / "sample.xml"
    xml_path.write_text(
        '<testsuite><testcase classname="tests.test_calc" name="test_add">'
        '<failure message="assert 3 == 4">'
        'File "/app/src/calc.py", line 12, in add\n'
        "    return a - b\n"
        "/app/tests/test_calc.py:7: AssertionError\n"
        "</failure></testcase></testsuite>",
        encoding="utf-8",
    )
    xml_errs = _parse_junit_xml(xml_path, tmp_path)
    assert len(xml_errs) == 1
    assert xml_errs[0].file == "tests/test_calc.py"
    assert xml_errs[0].line == 7
    assert "assert 3 == 4" in xml_errs[0].message


def test_build_docker_run_args_supports_default_image_name(tmp_path: Path) -> None:
    proj = tmp_path / "My_Cool.Proj"
    proj.mkdir()
    cfg = LocalCodeConfig(sandbox="docker")
    args = build_docker_run_args(cfg, proj, ["pytest", "-q"], container_name="localcode-abc")
    assert default_docker_image_name(proj) in args


def test_localcode_check_reports_docker_checks_when_sandbox_docker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from localcode import cli

    class _FakeOllama:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def __enter__(self) -> _FakeOllama:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def check_health(self) -> dict[str, str]:
            return {"version": "0.40.19"}

        def has_model(self, *_: object) -> bool:
            return True

        def get_running_models(self) -> list[object]:
            return []

    init_project(tmp_path, add_gitignore=False)
    (tmp_path / ".agent" / "config.yaml").write_text(
        "sandbox: docker\ndocker_image: localcode-missing-img\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "OllamaClient", _FakeOllama)
    monkeypatch.setenv("OLLAMA_FLASH_ATTENTION", "1")
    monkeypatch.setenv("OLLAMA_KV_CACHE_TYPE", "q8_0")
    monkeypatch.setattr(cli, "check_docker_daemon", lambda: (True, "Docker daemon ok"))
    monkeypatch.setattr(cli, "docker_image_exists", lambda _img: False)

    runner = CliRunner()
    res = runner.invoke(app, ["check", "--skip-prompt"])
    assert res.exit_code == 1
    normalized_out = " ".join(re.sub(r"[│┌┐└┘├┤─┬┴┼]+", " ", res.stdout).split())
    assert "Docker daemon" in normalized_out
    assert "localcode sandbox build" in normalized_out


@pytest.fixture(scope="module")
def docker_project_on_d() -> Generator[tuple[Path, str], None, None]:
    """Create a temporary project inside D:\\Local Code Agent\\.test_workspaces\\ and build its sandbox image."""
    if not _DOCKER_OK:
        pytest.skip(f"Docker daemon is not running: {_DOCKER_REASON}")

    cleanup_stale_workspaces(prefixes=("localcode_p5b_",))
    cleanup_docker_artifacts(
        container_prefixes=("localcode-hang-", "localcode-pids-"),
        image_prefixes=("localcode-localcode-p5b-", "localcode-p5b-"),
    )

    proj = safe_make_workspace(prefix="localcode_p5b_")
    assert assert_inside_project_repo(proj, require_test_workspaces=True) == proj
    assert TEST_WORKSPACES_ROOT.resolve() in proj.parents

    image_name = default_docker_image_name(proj)
    try:
        subprocess.run(["git", "init"], cwd=str(proj), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(proj), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(proj), check=True, capture_output=True)
        (proj / "requirements.txt").write_text("# stdlib + pytest in image\n", encoding="utf-8")
        init_project(proj, add_gitignore=True)
        subprocess.run(["git", "add", "."], cwd=str(proj), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(proj), check=True, capture_output=True)
        cfg = LocalCodeConfig(sandbox="docker", docker_image=image_name, timeout_seconds=10)
        build_res = build_sandbox_image(proj, cfg)
        assert build_res.image_name == image_name
        assert docker_image_exists(image_name)
        yield proj, image_name
    finally:
        cleanup_docker_artifacts(
            image_names=[image_name],
            container_prefixes=("localcode-hang-", "localcode-pids-"),
            image_prefixes=("localcode-localcode-p5b-", "localcode-p5b-"),
        )
        safe_rmtree(proj)


def test_real_docker_pass_and_fail_match_host(docker_project_on_d: tuple[Path, str]) -> None:
    proj, image_name = docker_project_on_d
    # Verify test project resides on D: on Windows when D: exists
    if Path("D:/").exists():
        assert proj.drive.upper() == "D:"

    (proj / "src" / "pkg").mkdir(parents=True, exist_ok=True)
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    (proj / "src" / "pkg" / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (proj / "tests" / "test_calc.py").write_text(
        "from pkg.calc import add\n\n"
        "def test_ok() -> None:\n"
        "    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )

    host_cfg = LocalCodeConfig(sandbox="none", source_dirs=["src"], timeout_seconds=15)
    docker_cfg = LocalCodeConfig(
        sandbox="docker",
        docker_image=image_name,
        source_dirs=["src"],
        timeout_seconds=20,
    )

    host_pass = run_tests(host_cfg, proj)
    docker_pass = run_tests(docker_cfg, proj)
    assert host_pass.passed is True
    assert docker_pass.passed is True
    assert docker_pass.category == "passed"

    # Failing case parses identically (relative file path + exact line + error hash)
    (proj / "tests" / "test_calc.py").write_text(
        "from pkg.calc import add\n\n"
        "def test_fail() -> None:\n"
        "    assert add(2, 3) == 99\n",
        encoding="utf-8",
    )
    host_fail = run_tests(host_cfg, proj)
    docker_fail = run_tests(docker_cfg, proj)
    assert host_fail.passed is False and docker_fail.passed is False
    assert host_fail.category == docker_fail.category == "test_failure"
    assert host_fail.errors[0].file == docker_fail.errors[0].file == "tests/test_calc.py"
    assert host_fail.errors[0].line == docker_fail.errors[0].line == 4

    # Modifying requirements.txt triggers rebuild warning check
    orig_req = (proj / "requirements.txt").read_text(encoding="utf-8")
    try:
        (proj / "requirements.txt").write_text(orig_req + "# changed\n", encoding="utf-8")
        needs_rebuild, msg = check_rebuild_needed(proj, image_name)
        assert needs_rebuild is True
        assert "localcode sandbox build" in msg
    finally:
        (proj / "requirements.txt").write_text(orig_req, encoding="utf-8")


def test_real_docker_blocks_network_and_outside_file_reads(
    docker_project_on_d: tuple[Path, str],
) -> None:
    proj, image_name = docker_project_on_d
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    docker_cfg = LocalCodeConfig(sandbox="docker", docker_image=image_name, timeout_seconds=15)

    # 1. Test trying to open an external network connection must fail under --network none
    (proj / "tests" / "test_calc.py").write_text(
        "import socket\n\n"
        "def test_network_blocked() -> None:\n"
        "    sock = socket.create_connection(('1.1.1.1', 80), timeout=2)\n"
        "    sock.close()\n",
        encoding="utf-8",
    )
    net_res = run_tests(docker_cfg, proj)
    assert net_res.passed is False
    assert net_res.category == "test_failure"

    # 2. Test trying to read a file outside project_root (but still inside .test_workspaces/) must fail inside mounted /app jail
    outside_secret = assert_inside_project_repo(
        proj.parent / f"localcode_outside_secret_{proj.name}.txt",
        require_test_workspaces=True,
    )
    outside_secret.write_text("TOP_SECRET_VALUE\n", encoding="utf-8")
    try:
        (proj / "tests" / "test_calc.py").write_text(
            "from pathlib import Path\n\n"
            "def test_outside_read_blocked() -> None:\n"
            f"    content = Path({str(outside_secret)!r}).read_text(encoding='utf-8')\n"
            "    assert 'TOP_SECRET_VALUE' in content\n",
            encoding="utf-8",
        )
        fs_res = run_tests(docker_cfg, proj)
        assert fs_res.passed is False
        assert fs_res.category == "test_failure"
    finally:
        safe_rmtree(outside_secret)


def test_real_docker_timeout_kills_container_and_leaves_none_running(
    docker_project_on_d: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj, image_name = docker_project_on_d
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "test_calc.py").write_text(
        "import time\n\n"
        "def test_hangs() -> None:\n"
        "    time.sleep(30)\n",
        encoding="utf-8",
    )

    fixed_name = f"localcode-hang-{proj.name[-6:]}"
    monkeypatch.setattr("localcode.test_runner.make_container_name", lambda prefix="localcode": fixed_name)

    docker_cfg = LocalCodeConfig(sandbox="docker", docker_image=image_name, timeout_seconds=3)
    res = run_tests(docker_cfg, proj)
    assert res.passed is False
    assert res.category == "timeout"
    assert container_exists(fixed_name) is False


def test_real_docker_protects_git_and_agent_while_allowing_sandbox_tmp(
    docker_project_on_d: tuple[Path, str],
) -> None:
    proj, image_name = docker_project_on_d
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    status_before = (proj / ".agent" / "status.json").read_text(encoding="utf-8")
    head_before = (proj / ".git" / "HEAD").read_text(encoding="utf-8")

    # Test verifies attempts to mutate .git and .agent/status.json fail with Read-only/Permission error
    (proj / "tests" / "test_calc.py").write_text(
        "from pathlib import Path\n"
        "import pytest\n\n"
        "def test_ro_mounts_enforced() -> None:\n"
        "    with pytest.raises(OSError):\n"
        "        Path('/app/.git/pwned.txt').write_text('x', encoding='utf-8')\n"
        "    with pytest.raises(OSError):\n"
        "        Path('/app/.agent/status.json').write_text('{\"pwned\": true}', encoding='utf-8')\n"
        "    probe = Path('/app/.agent/sandbox/tmp/writable_probe.txt')\n"
        "    probe.write_text('ok', encoding='utf-8')\n"
        "    assert probe.read_text(encoding='utf-8') == 'ok'\n"
        "    probe.unlink()\n",
        encoding="utf-8",
    )
    docker_cfg = LocalCodeConfig(sandbox="docker", docker_image=image_name, timeout_seconds=15)
    res = run_tests(docker_cfg, proj)
    assert res.passed is True
    assert (proj / ".agent" / "status.json").read_text(encoding="utf-8") == status_before
    assert (proj / ".git" / "HEAD").read_text(encoding="utf-8") == head_before
    assert not (proj / ".git" / "pwned.txt").exists()


def test_real_docker_pids_limit_stops_fork_bomb_cleanly(
    docker_project_on_d: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj, image_name = docker_project_on_d
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    # Spawn processes until --pids-limit 256 rejects further creation with BlockingIOError/OSError
    (proj / "tests" / "test_calc.py").write_text(
        "import subprocess\n\n"
        "def test_fork_bomb() -> None:\n"
        "    children = []\n"
        "    try:\n"
        "        for _ in range(320):\n"
        "            children.append(subprocess.Popen(['sleep', '10']))\n"
        "    finally:\n"
        "        for c in children:\n"
        "            try:\n"
        "                c.kill()\n"
        "            except OSError:\n"
        "                pass\n",
        encoding="utf-8",
    )

    fixed_name = f"localcode-pids-{proj.name[-6:]}"
    monkeypatch.setattr("localcode.test_runner.make_container_name", lambda prefix="localcode": fixed_name)

    docker_cfg = LocalCodeConfig(sandbox="docker", docker_image=image_name, timeout_seconds=15)
    res = run_tests(docker_cfg, proj)
    assert res.passed is False
    assert res.duration < 14.0
    assert container_exists(fixed_name) is False


def test_init_prompts_for_docker_and_run_warns_on_non_throwaway_with_sandbox_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml

    proj = tmp_path / "real_app_project"
    proj.mkdir()
    subprocess.run(["git", "init"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.com/user/real_app.git"],
        cwd=str(proj),
        check=True,
        capture_output=True,
    )
    (proj / "README.md").write_text("# Real App\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(proj), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=str(proj), check=True, capture_output=True)

    monkeypatch.chdir(proj)
    runner = CliRunner()

    # Answering y enables sandbox: docker
    init_yes = runner.invoke(app, ["init", "--skip-check"], input="y\n")
    assert init_yes.exit_code == 0
    cfg_yes = yaml.safe_load((proj / ".agent" / "config.yaml").read_text(encoding="utf-8"))
    assert cfg_yes["sandbox"] == "docker"

    # Answering n with --force resets to sandbox: none
    init_no = runner.invoke(app, ["init", "--force", "--skip-check"], input="n\n")
    assert init_no.exit_code == 0
    cfg_no = yaml.safe_load((proj / ".agent" / "config.yaml").read_text(encoding="utf-8"))
    assert cfg_no["sandbox"] == "none"

    # Running localcode run on a non-throwaway project with sandbox: none warns cleanly
    from localcode import cli as cli_mod
    from localcode.sandbox import check_non_throwaway_project

    monkeypatch.setattr(cli_mod, "check_non_throwaway_project", lambda _p: (True, "project has configured git remote(s)"))
    run_res = runner.invoke(app, ["run"])
    # Fails due to no module specs yet, but emits the sandbox: none warning beforehand
    assert "WARNING" in run_res.stdout
    assert "sandbox: none" in run_res.stdout
    assert callable(check_non_throwaway_project)
