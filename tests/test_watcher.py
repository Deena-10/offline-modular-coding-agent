"""Tests for localcode.watcher polling and 3-second stability debounce."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from localcode.config import LocalCodeConfig
from localcode.watcher import ModuleWatcher, watch_modules
from localcode.workspace import init_project


class FakeClock:
    """Deterministic monotonic clock for testing 3-second debounce behavior."""

    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class FakeLLMClient:
    """Deterministic fake LLM client for watcher tests."""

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
        self.calls.append({"messages": messages})
        return self.handler(messages)


def test_watcher_waits_3_seconds_unchanged_before_triggering(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    clock = FakeClock(100.0)
    watcher = ModuleWatcher(tmp_path, debounce_seconds=3.0, clock=clock, seed_existing=True)

    spec_path = tmp_path / ".agent" / "modules" / "01_new.md"
    spec_path.write_text("half saved", encoding="utf-8")

    # t=100: new file seen -> starts 3s window
    assert watcher.poll_once() == []

    # t=102.0: only 2s elapsed, and file is modified (half-saved update!) -> resets timer to t=102.0
    clock.advance(2.0)
    spec_path.write_text("final saved content", encoding="utf-8")
    assert watcher.poll_once() == []

    # t=104.5: only 2.5s since last edit (even though 4.5s since creation) -> still waits!
    clock.advance(2.5)
    assert watcher.poll_once() == []

    # t=105.0: full 3.0s unchanged -> triggers once!
    clock.advance(0.5)
    assert watcher.poll_once() == [spec_path]

    # Subsequent polls without further edits do not re-trigger
    clock.advance(10.0)
    assert watcher.poll_once() == []


def test_watch_modules_runs_newly_saved_spec(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(tmp_path), check=True, capture_output=True)
    init_project(tmp_path, add_gitignore=True)
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), check=True, capture_output=True)

    clock = FakeClock(0.0)
    spec_path = tmp_path / ".agent" / "modules" / "01_greet.md"

    def fake_sleep(seconds: float) -> None:
        clock.advance(seconds)
        # Simulate saving a new spec at t=1.0s
        if abs(clock.now - 1.0) < 1e-6 and not spec_path.exists():
            spec_path.write_text(
                "# Module: Greet\n"
                "## Goal\nReturn greeting.\n"
                "## Files\n"
                "- create: src/app/greet.py\n"
                "- tests: tests/test_greet.py\n"
                "## Allowed imports\n- typing\n"
                "## Interfaces\n- def greet(name: str) -> str\n"
                "## Depends on\n- (none)\n"
                "## Acceptance criteria\n- greet returns hello\n"
                "## Examples\n- greet('a') -> 'hello a'\n- greet('b') -> 'hello b'\n- greet('c') -> 'hello c'\n",
                encoding="utf-8",
            )

    def handler(messages: list[dict[str, str]]) -> str:
        usr = messages[1]["content"]
        if "src/app/greet.py" in usr:
            return "```python\ndef greet(name: str) -> str:\n    return f'hello {name}'\n```"
        return "```python\nfrom app.greet import greet\n\ndef test_greet() -> None:\n    assert greet('a') == 'hello a'\n```"

    executed = watch_modules(
        tmp_path,
        client=FakeLLMClient(handler),
        app_config=LocalCodeConfig(num_ctx=6144, max_fix_retries=1),
        run_name="watch-run",
        poll_interval=1.0,
        debounce_seconds=3.0,
        max_cycles=6,
        sleep_fn=fake_sleep,
        clock_fn=clock,
    )
    assert executed == ["01_greet"]
