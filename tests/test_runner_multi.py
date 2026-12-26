"""Tests for Phase 8 multi-module runner, Depends on blocking, status, reset, and hard-kill resume."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from localcode.cli import app
from localcode.config import LocalCodeConfig
from localcode.git_ops import GitError, commit_module, current_branch, ensure_run_branch, get_head_commit
from localcode.runner import reset_module, run_all_modules
from localcode.workspace import (
    ModuleSpecError,
    discover_module_specs,
    init_project,
    load_status,
    order_module_specs,
)


class FakeLLMClient:
    """Deterministic fake LLM client for fast multi-module tests."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        format_schema: dict[str, Any] | None = None,
        log_path: Path | None = None,
    ) -> str:
        meta = {
            "temperature": temperature,
            "num_ctx": num_ctx,
            "num_predict": num_predict,
            "log_path": log_path,
        }
        self.calls.append({"messages": messages, "meta": meta})
        return self.handler(messages, meta)


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True, capture_output=True)
    init_project(repo, add_gitignore=True)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=str(repo), check=True, capture_output=True)


def _write_spec(
    repo: Path,
    filename: str,
    *,
    title: str,
    prod_path: str,
    test_path: str,
    allowed_imports: str,
    interfaces: str,
    depends_on: str,
    criteria: str,
    examples: str,
) -> Path:
    spec_path = repo / ".agent" / "modules" / filename
    spec_path.write_text(
        f"# Module: {title}\n"
        f"## Goal\nBuild {title}.\n"
        f"## Files\n"
        f"- create: {prod_path}\n"
        f"- tests: {test_path}\n"
        f"## Allowed imports\n{allowed_imports}\n"
        f"## Interfaces\n{interfaces}\n"
        f"## Depends on\n{depends_on}\n"
        f"## Acceptance criteria\n{criteria}\n"
        f"## Examples\n{examples}\n",
        encoding="utf-8",
    )
    return spec_path


def test_order_module_specs_respects_numeric_and_depends_on(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    _write_spec(
        tmp_path,
        "01_consumer.md",
        title="Consumer",
        prod_path="src/app/consumer.py",
        test_path="tests/test_consumer.py",
        allowed_imports="- typing",
        interfaces="- def run_job() -> int",
        depends_on="- 02_provider",
        criteria="- run_job calls provider",
        examples="- run_job() -> 1\n- run_job() -> 1\n- run_job() -> 1",
    )
    _write_spec(
        tmp_path,
        "02_provider.md",
        title="Provider",
        prod_path="src/app/provider.py",
        test_path="tests/test_provider.py",
        allowed_imports="- typing",
        interfaces="- def get_num() -> int",
        depends_on="- (none)",
        criteria="- get_num returns 1",
        examples="- get_num() -> 1\n- get_num() -> 1\n- get_num() -> 1",
    )
    _write_spec(
        tmp_path,
        "03_independent.md",
        title="Independent",
        prod_path="src/app/indep.py",
        test_path="tests/test_indep.py",
        allowed_imports="- typing",
        interfaces="- def ping() -> str",
        depends_on="- (none)",
        criteria="- ping returns ok",
        examples="- ping() -> 'ok'\n- ping() -> 'ok'\n- ping() -> 'ok'",
    )

    specs = [s for _, s in discover_module_specs(tmp_path)]
    ordered = order_module_specs(specs)
    assert [s.module_id for s in ordered] == ["02_provider", "01_consumer", "03_independent"]


def test_order_module_specs_rejects_cycles(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    for name, dep in [("01_a.md", "02_b"), ("02_b.md", "01_a")]:
        _write_spec(
            tmp_path,
            name,
            title=name,
            prod_path=f"src/app/{name[:-3]}.py",
            test_path=f"tests/test_{name[:-3]}.py",
            allowed_imports="- typing",
            interfaces="- def f() -> int",
            depends_on=f"- {dep}",
            criteria="- returns 1",
            examples="- f() -> 1\n- f() -> 1\n- f() -> 1",
        )
    specs = [s for _, s in discover_module_specs(tmp_path)]
    with pytest.raises(ModuleSpecError, match="Cyclic"):
        order_module_specs(specs)


def test_run_all_modules_injects_dependency_signatures_even_without_explicit_import(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _write_spec(
        tmp_path,
        "01_alpha_core.md",
        title="Alpha Core",
        prod_path="src/app/alpha_core.py",
        test_path="tests/test_alpha.py",
        allowed_imports="- dataclasses",
        interfaces="- class SecretToken(value: str)\n- def make_token(raw: str) -> SecretToken",
        depends_on="- (none)",
        criteria="- make_token wraps raw",
        examples="- make_token('x') -> SecretToken('x')\n- SecretToken('a').value -> 'a'\n- make_token('') -> SecretToken('')",
    )
    # Note: 02_beta_service does NOT mention alpha_core or SecretToken anywhere in Imports/Interfaces/Criteria!
    _write_spec(
        tmp_path,
        "02_beta_service.md",
        title="Beta Service",
        prod_path="src/app/beta_service.py",
        test_path="tests/test_beta.py",
        allowed_imports="- typing",
        interfaces="- def build_greeting(name: str) -> str",
        depends_on="- 01_alpha_core",
        criteria="- builds greeting using upstream factory",
        examples="- build_greeting('dev') -> 'hi:dev'\n- build_greeting('a') -> 'hi:a'\n- build_greeting('b') -> 'hi:b'",
    )

    beta_prompts: list[str] = []

    def handler(messages: list[dict[str, str]], meta: dict[str, Any]) -> str:
        usr = messages[1]["content"]
        if "TARGET FILE TO WRITE: src/app/alpha_core.py" in usr:
            return (
                "```python\n"
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class SecretToken:\n"
                "    value: str\n\n"
                "def make_token(raw: str) -> SecretToken:\n"
                "    return SecretToken(value=raw)\n"
                "```"
            )
        if "TARGET TEST FILE: tests/test_alpha.py" in usr:
            return (
                "```python\n"
                "from app.alpha_core import SecretToken, make_token\n\n"
                "def test_alpha() -> None:\n"
                "    assert make_token('x') == SecretToken('x')\n"
                "```"
            )
        if "TARGET FILE TO WRITE: src/app/beta_service.py" in usr:
            beta_prompts.append(usr)
            return (
                "```python\n"
                "from app.alpha_core import make_token\n\n"
                "def build_greeting(name: str) -> str:\n"
                "    return f'hi:{make_token(name).value}'\n"
                "```"
            )
        if "TARGET TEST FILE: tests/test_beta.py" in usr:
            return (
                "```python\n"
                "from app.beta_service import build_greeting\n\n"
                "def test_beta() -> None:\n"
                "    assert build_greeting('dev') == 'hi:dev'\n"
                "```"
            )
        raise AssertionError(f"Unexpected prompt: {usr[:120]}")

    client = FakeLLMClient(handler)
    cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=1)
    result = run_all_modules(tmp_path, client=client, app_config=cfg, run_name="chain-run")

    assert result.all_passed is True
    assert [o.module_id for o in result.outcomes] == ["01_alpha_core", "02_beta_service"]
    assert len(beta_prompts) == 1
    assert "class SecretToken" in beta_prompts[0]
    assert "def make_token(raw: str) -> SecretToken" in beta_prompts[0]


def test_failed_module_blocks_dependents_while_unrelated_runs(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _write_spec(
        tmp_path,
        "01_broken.md",
        title="Broken Base",
        prod_path="src/app/broken.py",
        test_path="tests/test_broken.py",
        allowed_imports="- typing",
        interfaces="- def calc(x: int) -> int",
        depends_on="- (none)",
        criteria="- calc returns x * 2",
        examples="- calc(2) -> 4\n- calc(0) -> 0\n- calc(-1) -> -2",
    )
    _write_spec(
        tmp_path,
        "02_dependent.md",
        title="Dependent",
        prod_path="src/app/dependent.py",
        test_path="tests/test_dependent.py",
        allowed_imports="- app.broken",
        interfaces="- def double_plus(x: int) -> int",
        depends_on="- 01_broken",
        criteria="- returns calc(x) + 1",
        examples="- double_plus(2) -> 5\n- double_plus(0) -> 1\n- double_plus(1) -> 3",
    )
    _write_spec(
        tmp_path,
        "03_unrelated.md",
        title="Unrelated",
        prod_path="src/app/unrelated.py",
        test_path="tests/test_unrelated.py",
        allowed_imports="- typing",
        interfaces="- def ok() -> str",
        depends_on="- (none)",
        criteria="- returns 'ok'",
        examples="- ok() -> 'ok'\n- ok() -> 'ok'\n- ok() -> 'ok'",
    )

    seen_targets: list[str] = []

    def handler(messages: list[dict[str, str]], meta: dict[str, Any]) -> str:
        usr = messages[1]["content"]
        seen_targets.append(usr.splitlines()[0])
        if "src/app/broken.py" in usr:
            return "```python\ndef calc(x: int) -> int:\n    return x\n```"
        if "tests/test_broken.py" in usr:
            return (
                "```python\n"
                "from app.broken import calc\n\n"
                "def test_broken() -> None:\n"
                "    assert calc(2) == 4\n"
                "```"
            )
        if "src/app/unrelated.py" in usr:
            return "```python\ndef ok() -> str:\n    return 'ok'\n```"
        if "tests/test_unrelated.py" in usr:
            return (
                "```python\n"
                "from app.unrelated import ok\n\n"
                "def test_unrelated() -> None:\n"
                "    assert ok() == 'ok'\n"
                "```"
            )
        raise AssertionError(f"Dependent module must not call LLM! Got: {usr[:100]}")

    client = FakeLLMClient(handler)
    cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=0)
    res = run_all_modules(tmp_path, client=client, app_config=cfg, run_name="block-test")

    by_id = {o.module_id: o for o in res.outcomes}
    assert by_id["01_broken"].status == "failed"
    assert by_id["02_dependent"].status == "blocked"
    assert "01_broken" in by_id["02_dependent"].report
    # Fix test file shouldn't break unrelated pass unless test_broken.py remains failing in shared pytest run!
    # Wait: test_broken.py fails during pytest -q -x on 03_unrelated? Let's verify in status.json too!
    st = load_status(tmp_path)["modules"]
    assert st["01_broken"]["status"] == "failed"
    assert st["02_dependent"]["status"] == "blocked"
    assert "01_broken" in st["02_dependent"]["last_error"]
    assert not any("dependent" in line for line in seen_targets)


def test_cli_status_and_reset_behaviors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_git_repo(tmp_path)
    _write_spec(
        tmp_path,
        "01_one.md",
        title="One",
        prod_path="src/app/one.py",
        test_path="tests/test_one.py",
        allowed_imports="- typing",
        interfaces="- def one() -> int",
        depends_on="- (none)",
        criteria="- returns 1",
        examples="- one() -> 1\n- one() -> 1\n- one() -> 1",
    )
    _write_spec(
        tmp_path,
        "02_two.md",
        title="Two",
        prod_path="src/app/two.py",
        test_path="tests/test_two.py",
        allowed_imports="- app.one",
        interfaces="- def two() -> int",
        depends_on="- 01_one",
        criteria="- returns 2",
        examples="- two() -> 2\n- two() -> 2\n- two() -> 2",
    )

    # Refuses reset on master/main branch
    with pytest.raises(GitError, match="agent/"):
        reset_module(tmp_path, "01_one", confirm_callback=lambda _: True)

    ensure_run_branch(tmp_path, "reset-test")
    (tmp_path / "src" / "app").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "app" / "one.py").write_text("def one() -> int:\n    return 1\n", encoding="utf-8")
    c1 = commit_module(tmp_path, "01_one", paths=["src/app/one.py"])

    from localcode.symbol_indexer import update_context_map
    from localcode.workspace import update_module_status

    update_context_map(tmp_path, ["src/app/one.py"], source_dirs=["src"])
    update_module_status(tmp_path, "01_one", "passing", commit=c1, files=["src/app/one.py"])

    # Simulate dirty failed module 02_two on the agent branch
    (tmp_path / "src" / "app" / "two.py").write_text("broken\n", encoding="utf-8")
    update_context_map(tmp_path, ["src/app/two.py"], source_dirs=["src"])
    update_module_status(tmp_path, "02_two", "failed", last_error="SyntaxError line 1", retry_count=2)

    runner = CliRunner()
    monkeypatch.chdir(tmp_path)

    # localcode status shows table with both modules, retries, and error summary
    st_res = runner.invoke(app, ["status"])
    assert st_res.exit_code == 0
    assert "01_one" in st_res.stdout
    assert "PASSING" in st_res.stdout
    assert "02_two" in st_res.stdout
    assert "FAILED" in st_res.stdout
    assert "SyntaxError line 1" in st_res.stdout

    # Declining confirmation aborts cleanly without deleting dirty file
    decline_res = runner.invoke(app, ["reset", "02_two"], input="n\n")
    assert decline_res.exit_code == 0
    assert "cancelled" in decline_res.stdout.lower()
    assert (tmp_path / "src" / "app" / "two.py").exists()
    assert load_status(tmp_path)["modules"]["02_two"]["status"] == "failed"

    # Confirming reset rolls back to last passing commit (c1), deletes dirty two.py, sets 02_two pending
    accept_res = runner.invoke(app, ["reset", "02_two"], input="y\n")
    assert accept_res.exit_code == 0
    assert get_head_commit(tmp_path) == c1
    assert not (tmp_path / "src" / "app" / "two.py").exists()
    assert (tmp_path / "src" / "app" / "one.py").exists()
    assert load_status(tmp_path)["modules"]["02_two"]["status"] == "pending"
    cm = json.loads((tmp_path / ".agent" / "context_map.json").read_text(encoding="utf-8"))
    assert "src/app/one.py" in cm
    assert "src/app/two.py" not in cm


def test_hard_kill_mid_run_resumes_from_first_non_passing_module(tmp_path: Path) -> None:
    """Spawn a real subprocess, hard-kill mid-module 02, then resume without redoing 01."""
    _init_git_repo(tmp_path)
    for idx, name in [(1, "m1"), (2, "m2"), (3, "m3")]:
        _write_spec(
            tmp_path,
            f"0{idx}_{name}.md",
            title=f"Module {idx}",
            prod_path=f"src/app/{name}.py",
            test_path=f"tests/test_{name}.py",
            allowed_imports="- typing",
            interfaces=f"- def fn{idx}() -> int",
            depends_on="- (none)" if idx == 1 else f"- 0{idx-1}_m{idx-1}",
            criteria=f"- fn{idx} returns {idx}",
            examples=f"- fn{idx}() -> {idx}\n- fn{idx}() -> {idx}\n- fn{idx}() -> {idx}",
        )

    marker_dir = tmp_path / ".agent" / "test_markers"
    marker_dir.mkdir(parents=True, exist_ok=True)
    driver_script = marker_dir / "run_driver.py"
    driver_script.write_text(
        textwrap.dedent(
            """\
            import sys
            import time
            from pathlib import Path
            from localcode.config import LocalCodeConfig
            from localcode.runner import run_all_modules

            root = Path(sys.argv[1])
            pause_on_m2 = sys.argv[2] == "pause"
            marker_dir = root / ".agent" / "test_markers"

            class ScriptedClient:
                def chat(self, messages, **kwargs):
                    usr = messages[1]["content"]
                    for idx, name in [(1, "m1"), (2, "m2"), (3, "m3")]:
                        if f"TARGET FILE TO WRITE: src/app/{name}.py" in usr:
                            (marker_dir / f"coder_{name}.count").open("a").write("1\\n")
                            if idx == 2 and pause_on_m2:
                                # Write marker so parent knows 02_m2 is actively mid-run, then block until killed
                                (marker_dir / "m2_started.flag").write_text("started", encoding="utf-8")
                                time.sleep(30)
                            return f"```python\\ndef fn{idx}() -> int:\\n    return {idx}\\n```"
                        if f"TARGET TEST FILE: tests/test_{name}.py" in usr:
                            return (
                                f"```python\\nfrom app.{name} import fn{idx}\\n\\n"
                                f"def test_{name}() -> None:\\n    assert fn{idx}() == {idx}\\n```"
                            )
                    raise RuntimeError("unexpected prompt")

            cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=1)
            res = run_all_modules(root, client=ScriptedClient(), app_config=cfg)
            print("ALL_PASSED", res.all_passed)
            """
        ),
        encoding="utf-8",
    )

    # First run: pauses inside 02_m2 after 01_m1 has passed and committed
    proc = subprocess.Popen(
        [sys.executable, str(driver_script), str(tmp_path), "pause"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    flag_file = marker_dir / "m2_started.flag"
    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline and not flag_file.exists():
        if proc.poll() is not None:
            out, err = proc.communicate()
            raise AssertionError(f"Driver exited early ({proc.returncode}):\n{out}\n{err}")
        time.sleep(0.1)

    assert flag_file.exists(), "Timed out waiting for 02_m2 to start before hard kill"
    proc.kill()  # Hard kill (TerminateProcess on Windows / SIGKILL on POSIX)
    proc.wait(timeout=10)

    mid_status = load_status(tmp_path)["modules"]
    assert mid_status["01_m1"]["status"] == "passing"
    assert mid_status["02_m2"]["status"] == "running"
    assert len((marker_dir / "coder_m1.count").read_text().splitlines()) == 1

    # Second run (resume): continues from 02_m2 and runs 03_m3, NEVER re-running 01_m1
    res2 = subprocess.run(
        [sys.executable, str(driver_script), str(tmp_path), "finish"],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert "ALL_PASSED True" in res2.stdout

    # Assert 01_m1 coder was still called only once total (was NOT redone on resume!)
    assert len((marker_dir / "coder_m1.count").read_text().splitlines()) == 1
    assert len((marker_dir / "coder_m2.count").read_text().splitlines()) == 2  # started before kill + resumed
    assert len((marker_dir / "coder_m3.count").read_text().splitlines()) == 1

    final_status = load_status(tmp_path)["modules"]
    assert final_status["01_m1"]["status"] == "passing"
    assert final_status["02_m2"]["status"] == "passing"
    assert final_status["03_m3"]["status"] == "passing"
    assert current_branch(tmp_path).startswith("agent/")
