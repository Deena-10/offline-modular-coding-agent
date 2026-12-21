"""Unit tests for the Phase 5 LangGraph workflow using a fake LLM client."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from localcode.config import LocalCodeConfig
from localcode.git_ops import current_branch
from localcode.graph.workflow import run_module
from localcode.workspace import init_project, load_status, parse_module_spec


class FakeLLMClient:
    """Deterministic fake LLM client recording calls and returning scripted responses."""

    def __init__(self, handler: Callable[[list[dict[str, str]], dict[str, Any]], str]) -> None:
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


def _init_git_scratch(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True, capture_output=True)
    init_project(repo, add_gitignore=True)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)


def _write_two_file_spec(repo: Path) -> Path:
    spec_path = repo / ".agent" / "modules" / "01_user_model.md"
    spec_path.write_text(
        "# Module: User model\n"
        "## Goal\n"
        "Provide a User dataclass and repository.\n"
        "## Files\n"
        "- create: src/app/user.py\n"
        "- create: src/app/user_repo.py\n"
        "- tests: tests/test_user.py\n"
        "## Allowed imports\n"
        "- dataclasses, typing\n"
        "## Interfaces\n"
        "- class User(id: str, email: str)\n"
        "- class UserRepo with add(user: User) and get_by_email(email: str) -> User | None\n"
        "## Depends on\n"
        "- (none)\n"
        "## Acceptance criteria\n"
        "- email must contain @ or ValueError is raised\n"
        "- get_by_email returns None for unknown email\n"
        "## Examples\n"
        "- User('1', 'a@b.com') -> email == 'a@b.com'\n"
        "- User('1', 'bad') -> raises ValueError\n"
        "- repo.get_by_email('missing@b.com') -> None\n",
        encoding="utf-8",
    )
    return spec_path


def test_workflow_two_files_happy_path_and_tester_sees_only_signatures(tmp_path: Path) -> None:
    _init_git_scratch(tmp_path)
    spec = parse_module_spec(_write_two_file_spec(tmp_path))

    tester_prompts: list[str] = []

    def handler(messages: list[dict[str, str]], meta: dict[str, Any]) -> str:
        sys_msg = messages[0]["content"]
        usr_msg = messages[1]["content"]
        assert meta["num_predict"] in {1200, 1000}

        if "TARGET FILE TO WRITE: src/app/user.py" in usr_msg:
            return (
                "```python\n"
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class User:\n"
                "    id: str\n"
                "    email: str\n\n"
                "    def __post_init__(self) -> None:\n"
                "        secret_impl_body_marker = 'HIDDEN_BODY'\n"
                "        if '@' not in self.email:\n"
                "            raise ValueError('invalid email')\n"
                "```"
            )
        if "TARGET FILE TO WRITE: src/app/user_repo.py" in usr_msg:
            assert "class User:" in usr_msg  # second Coder call sees first file's signatures
            return (
                "```python\n"
                "from app.user import User\n\n"
                "class UserRepo:\n"
                "    def __init__(self) -> None:\n"
                "        self._users: dict[str, User] = {}\n\n"
                "    def add(self, user: User) -> None:\n"
                "        self._users[user.email] = user\n\n"
                "    def get_by_email(self, email: str) -> User | None:\n"
                "        return self._users.get(email)\n"
                "```"
            )
        if "TARGET TEST FILE: tests/test_user.py" in usr_msg:
            tester_prompts.append(sys_msg + "\n" + usr_msg)
            return (
                "```python\n"
                "import pytest\n"
                "from app.user import User\n"
                "from app.user_repo import UserRepo\n\n"
                "def test_user_and_repo() -> None:\n"
                "    with pytest.raises(ValueError):\n"
                "        User(id='1', email='bad')\n"
                "    repo = UserRepo()\n"
                "    u = User(id='1', email='a@b.com')\n"
                "    repo.add(u)\n"
                "    assert repo.get_by_email('a@b.com') == u\n"
                "    assert repo.get_by_email('missing@b.com') is None\n"
                "```"
            )
        raise AssertionError(f"Unexpected prompt: {usr_msg[:120]}")

    client = FakeLLMClient(handler)
    cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=3)
    final_state = run_module(tmp_path, spec, client=client, app_config=cfg, run_name="test-run")

    assert final_state["status"] == "passing"
    assert final_state["retry_count"] == 0
    assert current_branch(tmp_path) == "agent/test-run"
    assert final_state["commit_sha"] != ""

    # Tester must see public signatures and NEVER the implementation body
    assert len(tester_prompts) == 1
    assert "HIDDEN_BODY" not in tester_prompts[0]
    assert "def get_by_email(self, email: str) -> User | None" in tester_prompts[0]

    # Status, context_map, and logs written in target project
    status_data = load_status(tmp_path)
    assert status_data["modules"]["01_user_model"]["status"] == "passing"
    cm = json.loads((tmp_path / ".agent" / "context_map.json").read_text(encoding="utf-8"))
    assert "src/app/user.py" in cm
    assert "src/app/user_repo.py" in cm

    log_dir = tmp_path / ".agent" / "logs" / "test-run" / "01_user_model"
    log_files = sorted(p.name for p in log_dir.iterdir())
    assert len(log_files) == 4  # 2 coder + 1 tester + 1 test_run


def test_workflow_repeated_error_hash_triggers_escalation(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    spec_path = tmp_path / ".agent" / "modules" / "01_calc.md"
    spec_path.write_text(
        "# Module: Calc\n"
        "## Goal\nAdd two integers.\n"
        "## Files\n"
        "- create: src/calc.py\n"
        "- tests: tests/test_calc.py\n"
        "## Allowed imports\n- math, typing\n"
        "## Interfaces\n- def add(a: int, b: int) -> int\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- add(2, 3) returns 5\n"
        "## Examples\n- add(2, 3) -> 5\n- add(0, 0) -> 0\n- add(-1, 1) -> 0\n",
        encoding="utf-8",
    )
    spec = parse_module_spec(spec_path)

    fixer_calls: list[str] = []

    def handler(messages: list[dict[str, str]], meta: dict[str, Any]) -> str:
        sys_msg = messages[0]["content"]
        usr_msg = messages[1]["content"]

        if "TARGET FILE TO WRITE: src/calc.py" in usr_msg:
            return (
                "```python\n"
                "def add(a: int, b: int) -> int:\n"
                "    return math.floor(a + b)\n"
                "```"
            )
        if "TARGET TEST FILE: tests/test_calc.py" in usr_msg:
            return (
                "```python\n"
                "from calc import add\n\n"
                "def test_add() -> None:\n"
                "    assert add(2, 3) == 5\n"
                "```"
            )
        if "DEFAULT TARGET FILE TO PATCH:" in usr_msg:
            fixer_calls.append("patch")
            assert meta["temperature"] == 0.1
            # Leave `math` undefined so `error_hash` repeats identically across test runs
            if "int(math.floor(a + b))" in usr_msg:
                return (
                    "<<<<<<< SEARCH\n"
                    "    return int(math.floor(a + b))\n"
                    "=======\n"
                    "    return int(math.floor(a + b)) + 0\n"
                    ">>>>>>> REPLACE\n"
                )
            return (
                "<<<<<<< SEARCH\n"
                "    return math.floor(a + b)\n"
                "=======\n"
                "    return int(math.floor(a + b))\n"
                ">>>>>>> REPLACE\n"
            )
        if "TARGET FILE TO REGENERATE:" in usr_msg:
            fixer_calls.append("escalate")
            assert meta["temperature"] == 0.3
            assert "FAILED APPROACHES:" in usr_msg
            assert "fresh implementation" in sys_msg
            return (
                "```python\n"
                "def add(a: int, b: int) -> int:\n"
                "    return a + b\n"
                "```"
            )
        raise AssertionError(f"Unexpected prompt: {usr_msg[:120]}")

    client = FakeLLMClient(handler)
    cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=3)
    final_state = run_module(tmp_path, spec, client=client, app_config=cfg, run_name="esc-run")

    assert final_state["status"] == "passing"
    assert final_state["escalated"] is True
    assert fixer_calls == ["patch", "patch", "escalate"]
    assert final_state["retry_count"] == 3
    assert final_state["error_history"][-1] == final_state["error_history"][-2]


def test_workflow_failed_test_regenerates_from_scratch_at_temp_0_3(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    spec_path = tmp_path / ".agent" / "modules" / "01_sub.md"
    spec_path.write_text(
        "# Module: Sub\n"
        "## Goal\nSubtract two integers.\n"
        "## Files\n"
        "- create: src/sub.py\n"
        "- tests: tests/test_sub.py\n"
        "## Allowed imports\n- typing\n"
        "## Interfaces\n- def sub(a: int, b: int) -> int\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- sub(a, b) returns a - b\n"
        "## Examples\n- sub(5, 3) -> 2\n- sub(1, 1) -> 0\n- sub(0, 4) -> -4\n",
        encoding="utf-8",
    )
    spec = parse_module_spec(spec_path)
    regen_prompts: list[tuple[str, float | None]] = []

    def handler(messages: list[dict[str, str]], meta: dict[str, Any]) -> str:
        usr_msg = messages[-1]["content"]
        if "TARGET FILE TO WRITE: src/sub.py" in usr_msg:
            return "```python\ndef sub(a: int, b: int) -> int:\n    return a + b\n```"
        if "TARGET TEST FILE: tests/test_sub.py" in usr_msg:
            assert "EXAMPLES" in usr_msg
            return "```python\nfrom sub import sub\ndef test_sub():\n    assert sub(5, 3) == 2\n```"
        if "TARGET FILE TO REGENERATE: src/sub.py" in usr_msg:
            regen_prompts.append((usr_msg, meta["temperature"]))
            return "```python\ndef sub(a: int, b: int) -> int:\n    return a - b\n```"
        raise AssertionError(f"Unexpected prompt: {usr_msg[:120]}")

    client = FakeLLMClient(handler)
    final_state = run_module(tmp_path, spec, client=client, app_config=LocalCodeConfig(), run_name="regen-run")
    assert final_state["status"] == "passing"
    assert final_state["retry_count"] == 1
    assert len(regen_prompts) == 1
    prompt_txt, temp = regen_prompts[0]
    assert temp == 0.3
    assert "EXAMPLES:" in prompt_txt
    assert "FAILING TEST FUNCTION:" in prompt_txt
    assert "assert sub(5, 3) == 2" in prompt_txt
    assert "return a + b" not in prompt_txt  # fresh regeneration does not embed buggy body


def test_workflow_marks_failed_after_retry_cap_and_keeps_files(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    spec_path = tmp_path / ".agent" / "modules" / "01_fail.md"
    spec_path.write_text(
        "# Module: Always fail\n"
        "## Goal\nBroken module.\n"
        "## Files\n"
        "- create: src/broken.py\n"
        "- tests: tests/test_broken.py\n"
        "## Allowed imports\n- typing\n"
        "## Interfaces\n- def f() -> int\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- f() returns 1\n"
        "## Examples\n- f() -> 1\n- f() -> 1\n- f() -> 1\n",
        encoding="utf-8",
    )
    spec = parse_module_spec(spec_path)
    attempt = 0

    def handler(messages: list[dict[str, str]], _meta: dict[str, Any]) -> str:
        nonlocal attempt
        usr_msg = messages[-1]["content"]
        if "TARGET FILE TO WRITE: src/broken.py" in usr_msg:
            return "```python\ndef f() -> int:\n    return 0\n```"
        if "TARGET TEST FILE: tests/test_broken.py" in usr_msg:
            return "```python\nfrom broken import f\ndef test_f():\n    assert f() == 1\n```"
        attempt += 1
        return f"```python\ndef f() -> int:\n    return -{attempt}\n```"

    client = FakeLLMClient(handler)
    cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=2)
    final_state = run_module(tmp_path, spec, client=client, app_config=cfg, run_name="fail-run")

    assert final_state["status"] == "failed"
    assert final_state["retry_count"] == 2
    assert (tmp_path / "src" / "broken.py").is_file()
    assert (tmp_path / ".agent" / "history" / "01_fail_report.md").is_file()
    assert load_status(tmp_path)["modules"]["01_fail"]["status"] == "failed"


def test_workflow_undeclared_import_marks_needs_user(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    spec_path = tmp_path / ".agent" / "modules" / "01_dep.md"
    spec_path.write_text(
        "# Module: Missing dep\n"
        "## Goal\nUse missing dep.\n"
        "## Files\n"
        "- create: src/need_dep.py\n"
        "- tests: tests/test_need_dep.py\n"
        "## Allowed imports\n- typing\n"
        "## Interfaces\n- def run() -> None\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- run works\n"
        "## Examples\n- run() -> None\n- run() -> None\n- run() -> None\n",
        encoding="utf-8",
    )
    spec = parse_module_spec(spec_path)

    def handler(_messages: list[dict[str, str]], _meta: dict[str, Any]) -> str:
        return "```python\nimport imaginary_uninstalled_pkg\ndef run() -> None:\n    pass\n```"

    client = FakeLLMClient(handler)
    final_state = run_module(tmp_path, spec, client=client, app_config=LocalCodeConfig(), run_name="dep-run")

    assert final_state["status"] == "needs_user"
    assert "imaginary_uninstalled_pkg" in final_state["report"]
    assert load_status(tmp_path)["modules"]["01_dep"]["status"] == "needs_user"


def test_workflow_pretest_undefined_name_goes_to_fixer_and_noop_retried(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    spec_path = tmp_path / ".agent" / "modules" / "01_clock.md"
    spec_path.write_text(
        "# Module: Clock\n"
        "## Goal\nReturn current timestamp.\n"
        "## Files\n"
        "- create: src/clock.py\n"
        "- tests: tests/test_clock.py\n"
        "## Allowed imports\n- time\n"
        "## Interfaces\n- def now() -> float\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- now returns a float\n"
        "## Examples\n- isinstance(now(), float) -> True\n- now() >= 0 -> True\n- now() <= now() -> True\n",
        encoding="utf-8",
    )
    spec = parse_module_spec(spec_path)
    fixer_prompts: list[str] = []

    def handler(messages: list[dict[str, str]], _meta: dict[str, Any]) -> str:
        usr_msg = messages[-1]["content"]
        if "TARGET FILE TO WRITE: src/clock.py" in usr_msg:
            return "```python\ndef now() -> float:\n    return time.monotonic()\n```"
        if "TARGET TEST FILE: tests/test_clock.py" in usr_msg:
            return "```python\nfrom clock import now\ndef test_now():\n    assert isinstance(now(), float)\n```"
        if "DEFAULT TARGET FILE TO PATCH: src/clock.py" in usr_msg:
            fixer_prompts.append(usr_msg)
            return (
                "<<<<<<< SEARCH\n"
                "def now() -> float:\n"
                "=======\n"
                "def now() -> float:\n"
                ">>>>>>> REPLACE"
            )
        if "No-op patch" in usr_msg:
            return (
                "<<<<<<< SEARCH\n"
                "def now() -> float:\n"
                "=======\n"
                "import time\n\ndef now() -> float:\n"
                ">>>>>>> REPLACE"
            )
        raise AssertionError(f"Unexpected prompt: {usr_msg[:120]}")

    client = FakeLLMClient(handler)
    final_state = run_module(tmp_path, spec, client=client, app_config=LocalCodeConfig(), run_name="undef-run")
    assert final_state["status"] == "passing"
    assert len(fixer_prompts) == 1
    assert "NameError: name 'time' is not defined" in fixer_prompts[0]


def test_workflow_test_edit_guard_allows_one_valid_edit_and_blocks_second(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    spec_path = tmp_path / ".agent" / "modules" / "01_double.md"
    spec_path.write_text(
        "# Module: Double\n"
        "## Goal\nDouble an integer.\n"
        "## Files\n"
        "- create: src/double.py\n"
        "- tests: tests/test_double.py\n"
        "## Allowed imports\n- typing\n"
        "## Interfaces\n- def double(x: int) -> int\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- double(3) returns 6\n"
        "## Examples\n- double(3) -> 6\n- double(0) -> 0\n- double(-2) -> -4\n",
        encoding="utf-8",
    )
    spec = parse_module_spec(spec_path)
    attempt = 0

    def handler(messages: list[dict[str, str]], _meta: dict[str, Any]) -> str:
        nonlocal attempt
        usr_msg = messages[-1]["content"]
        if "TARGET FILE TO WRITE: src/double.py" in usr_msg:
            return "```python\ndef double(x: int) -> int:\n    return x * 2\n```"
        if "TARGET TEST FILE: tests/test_double.py" in usr_msg:
            return (
                "```python\n"
                "from double import double\n"
                "def test_double():\n"
                "    assert double(3) == 999\n"
                "    assert double(0) == 111\n"
                "```"
            )
        if "Patch rejected:" in usr_msg:
            if "Test edit limit" in usr_msg:
                return "```python\ndef double(x: int) -> int:\n    return x * 2 + 1\n```"
            # Rewrite just the test function with the same name -> merged cleanly!
            return (
                "FILE: tests/test_double.py\n"
                "```python\n"
                "def test_double():\n"
                "    assert double(3) == 6\n"
                "    assert double(0) == 111\n"
                "```"
            )
        if "TARGET FILE TO REGENERATE:" in usr_msg:
            attempt += 1
            if attempt == 1:
                return (
                    "FILE: tests/test_double.py\n"
                    "```python\n"
                    "def test_double():\n"
                    "    assert True\n"
                    "    assert 1 == 1\n"
                    "```"
                )
            return (
                "FILE: tests/test_double.py\n"
                "```python\n"
                "def test_double():\n"
                "    assert double(3) == 6\n"
                "    assert double(0) == 0\n"
                "```"
            )
        raise AssertionError(f"Unexpected prompt: {usr_msg[:120]}")

    client = FakeLLMClient(handler)
    cfg = LocalCodeConfig(max_fix_retries=2)
    final_state = run_module(tmp_path, spec, client=client, app_config=cfg, run_name="guard-run")

    assert final_state["test_edited"] is True
    assert final_state["test_edit_count"] == 1
    log_dir = tmp_path / ".agent" / "logs" / "guard-run" / "01_double"
    test_edit_logs = list(log_dir.glob("*_test_edit.txt"))
    assert len(test_edit_logs) == 1
    assert "assert double(3) == 6" in test_edit_logs[0].read_text(encoding="utf-8")


def test_later_module_receives_earlier_signatures_within_4000_budget(tmp_path: Path) -> None:
    from localcode.budget import estimate_tokens

    init_project(tmp_path, add_gitignore=False)
    spec1_path = tmp_path / ".agent" / "modules" / "01_user.md"
    spec1_path.write_text(
        "# Module: User\n"
        "## Goal\nDefine User dataclass.\n"
        "## Files\n"
        "- create: src/app/user.py\n"
        "- tests: tests/test_user.py\n"
        "## Allowed imports\n- dataclasses, typing\n"
        "## Interfaces\n- class User(id: str, email: str)\n"
        "## Depends on\n- (none)\n"
        "## Acceptance criteria\n- User stores id and email\n"
        "## Examples\n"
        "- User('1', 'a@b.com').id -> '1'\n"
        "- User('1', 'a@b.com').email -> 'a@b.com'\n"
        "- User('2', 'x@y.com') != User('1', 'a@b.com')\n",
        encoding="utf-8",
    )
    spec2_path = tmp_path / ".agent" / "modules" / "02_repo.md"
    spec2_path.write_text(
        "# Module: User Repo\n"
        "## Goal\nStore User objects by id.\n"
        "## Files\n"
        "- create: src/app/repo.py\n"
        "- tests: tests/test_repo.py\n"
        "## Allowed imports\n- app.user, typing\n"
        "## Interfaces\n- class UserRepo with save(user: User) -> None and get(user_id: str) -> User | None\n"
        "## Depends on\n- 01_user\n"
        "## Acceptance criteria\n- save stores user and get retrieves by user.id\n"
        "## Examples\n"
        "- repo.save(User('1', 'a@b.com')); repo.get('1').email -> 'a@b.com'\n"
        "- repo.get('missing') -> None\n"
        "- repo.save(User('1', 'new@b.com')); repo.get('1').email -> 'new@b.com'\n",
        encoding="utf-8",
    )

    mod2_prompts: list[str] = []

    def handler(messages: list[dict[str, str]], _meta: dict[str, Any]) -> str:
        full_prompt = messages[0]["content"] + "\n\n" + messages[1]["content"]
        usr_msg = messages[1]["content"]
        if "TARGET FILE TO WRITE: src/app/user.py" in usr_msg:
            return (
                "```python\n"
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class User:\n"
                "    id: str\n"
                "    email: str\n"
                "```"
            )
        if "TARGET TEST FILE: tests/test_user.py" in usr_msg:
            return (
                "```python\n"
                "from app.user import User\n"
                "def test_user():\n"
                "    assert User('1', 'a@b.com').id == '1'\n"
                "```"
            )
        if "TARGET FILE TO WRITE: src/app/repo.py" in usr_msg:
            mod2_prompts.append(full_prompt)
            return (
                "```python\n"
                "from app.user import User\n\n"
                "class UserRepo:\n"
                "    def __init__(self) -> None:\n"
                "        self._items: dict[str, User] = {}\n"
                "    def save(self, user: User) -> None:\n"
                "        self._items[user.id] = user\n"
                "    def get(self, user_id: str) -> User | None:\n"
                "        return self._items.get(user_id)\n"
                "```"
            )
        if "TARGET TEST FILE: tests/test_repo.py" in usr_msg:
            return (
                "```python\n"
                "from app.user import User\n"
                "from app.repo import UserRepo\n"
                "def test_repo():\n"
                "    r = UserRepo()\n"
                "    r.save(User('1', 'a@b.com'))\n"
                "    assert r.get('1').email == 'a@b.com'\n"
                "    assert r.get('missing') is None\n"
                "```"
            )
        raise AssertionError(f"Unexpected prompt: {usr_msg[:120]}")

    client = FakeLLMClient(handler)
    cfg = LocalCodeConfig(num_ctx=6144)

    s1 = run_module(tmp_path, parse_module_spec(spec1_path), client=client, app_config=cfg, run_name="p7")
    assert s1["status"] == "passing"

    # Inject 40 large extra entries into context_map.json to exercise 4000-token budget packing
    cm_path = tmp_path / ".agent" / "context_map.json"
    cm = json.loads(cm_path.read_text(encoding="utf-8"))
    assert "src/app/user.py" in cm
    for i in range(40):
        cm[f"src/app/noise_{i}.py"] = {
            "module": f"app.noise_{i}",
            "hash": f"h{i}",
            "classes": [],
            "functions": [
                {"name": f"fn_{i}_{j}", "signature": f"def fn_{i}_{j}(x: str, y: int) -> str"}
                for j in range(8)
            ],
            "constants": [],
        }
    cm_path.write_text(json.dumps(cm), encoding="utf-8")

    s2 = run_module(tmp_path, parse_module_spec(spec2_path), client=client, app_config=cfg, run_name="p7")
    assert s2["status"] == "passing"
    assert len(mod2_prompts) == 1
    assert "class User:" in mod2_prompts[0]
    assert "email: str" in mod2_prompts[0]
    assert estimate_tokens(mod2_prompts[0]) <= 4000

    cm_after = json.loads(cm_path.read_text(encoding="utf-8"))
    assert "src/app/user.py" in cm_after
    assert "src/app/repo.py" in cm_after
