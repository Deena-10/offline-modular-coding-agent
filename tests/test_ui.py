"""API tests for Phase 10 offline local web UI using TestClient and fake LLM client."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient


def _loopback_sockets_available() -> bool:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    cli = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        cli.settimeout(0.5)
        cli.connect(srv.getsockname())
        return True
    except OSError:
        return False
    finally:
        cli.close()
        srv.close()


_LOOPBACK_OK = _loopback_sockets_available()
pytestmark = pytest.mark.skipif(
    not _LOOPBACK_OK,
    reason="Loopback TCP sockets are blocked in this sandbox environment (required by FastAPI TestClient).",
)

from localcode.config import LocalCodeConfig
from localcode.llm.schemas import FeaturePlan, PlannedModule, PlannedModuleFile
from localcode.ui import AI_DRAFT_WARNING, create_app, start_ui_server
from localcode.workspace import init_project


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(repo), check=True, capture_output=True)
    init_project(repo, add_gitignore=True)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)


class FakeUIClient:
    """Fake OllamaClient compatible with health checks, Planner JSON, Coder, and Tester."""

    def __init__(self, *, slow_chat: bool = False) -> None:
        self.slow_chat = slow_chat

    def __enter__(self) -> FakeUIClient:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def check_health(self) -> dict[str, str]:
        return {"version": "0.40.19"}

    def has_model(self, *_: object) -> bool:
        return True

    def get_running_models(self) -> list[Any]:
        from localcode.llm.client import RunningModelInfo

        return [RunningModelInfo(name="qwen2.5-coder:7b", size=5000, size_vram=4200, context_length=6144)]

    def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        if self.slow_chat:
            time.sleep(0.25)
        usr = messages[-1]["content"]
        sys_p = messages[0]["content"]
        if "Split the feature request into small, ordered Python modules" in sys_p:
            return FeaturePlan(
                modules=[
                    PlannedModule(
                        id="01_math_ops",
                        name="Math Ops",
                        goal="Add two ints.",
                        files=[
                            PlannedModuleFile(action="create", path="src/app/math_ops.py"),
                            PlannedModuleFile(action="tests", path="tests/test_math_ops.py"),
                        ],
                        allowed_imports=["typing"],
                        interfaces=["def add(a: int, b: int) -> int"],
                        depends_on=[],
                        acceptance_criteria=["add returns a + b"],
                        examples=["add(1, 2) -> 3", "add(0, 0) -> 0", "add(-1, 1) -> 0"],
                    )
                ]
            ).model_dump_json()

        if "TARGET FILE TO WRITE: src/app/math_ops.py" in usr:
            return "```python\ndef add(a: int, b: int) -> int:\n    return a + b\n```"
        if "TARGET TEST FILE: tests/test_math_ops.py" in usr:
            return (
                "```python\nfrom app.math_ops import add\n\n"
                "def test_add() -> None:\n    assert add(1, 2) == 3\n```"
            )
        return "OK"


def test_ui_binds_strictly_loopback_and_has_no_external_resources() -> None:
    with pytest.raises(ValueError, match="127.0.0.1"):
        start_ui_server(Path.cwd(), host="0.0.0.0", port=8765)

    app = create_app(Path.cwd())
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    # Zero CDN/external HTTP links or remote script/stylesheet references
    assert not re.findall(r"https?://", html, re.IGNORECASE)
    js_resp = client.get("/app.js")
    assert js_resp.status_code == 200
    assert not re.findall(r"https?://", js_resp.text, re.IGNORECASE)
    # Spec editor tab is primary active tab; Chat/Plan warning present
    assert '<button class="tab-btn active" data-tab="spec"' in html
    assert AI_DRAFT_WARNING in js_resp.text


def test_ui_full_workflow_project_switch_spec_plan_run_results_health_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()
    _init_git_repo(proj_a)
    _init_git_repo(proj_b)

    monkeypatch.setenv("OLLAMA_FLASH_ATTENTION", "1")
    monkeypatch.setenv("OLLAMA_KV_CACHE_TYPE", "q8_0")
    from localcode import cli as cli_mod

    monkeypatch.setattr(cli_mod, "check_docker_daemon", lambda: (True, "Docker daemon ok"))
    monkeypatch.setattr(cli_mod, "docker_image_exists", lambda _img: True)
    monkeypatch.setattr(cli_mod, "check_rebuild_needed", lambda _r, _i: (False, "hash ok"))

    app = create_app(proj_a, client_factory=lambda _cfg: FakeUIClient())
    tc = TestClient(app)

    # 1. Switch project via picker
    p_res = tc.post("/api/project", json={"path": str(proj_b), "init_if_missing": True})
    assert p_res.status_code == 200
    assert p_res.json()["project_root"] == str(proj_b.resolve())

    # 2. Health check includes GPU % and Docker
    h_res = tc.get("/api/health")
    assert h_res.status_code == 200
    h_data = h_res.json()
    assert h_data["gpu_percent"] == 84.0
    assert any(c["name"] == "Docker daemon" and c["status"] == "PASS" for c in h_data["checks"])

    # 3. Live spec validation catches invalid specs + path jail escapes
    bad_spec_res = tc.post("/api/specs/validate", json={"module_id": "01_bad", "markdown": "# Module: Bad\n## Goal\nx"})
    assert bad_spec_res.status_code == 200
    assert bad_spec_res.json()["valid"] is False

    escape_save = tc.post("/api/specs", json={"module_id": "../evil", "markdown": "# x"})
    assert escape_save.status_code == 400

    # 4. Chat/Plan drafts without writing .agent/modules/; cards include warning
    plan_res = tc.post("/api/plan", json={"feature": "build math ops", "yes_dirty": True})
    assert plan_res.status_code == 200
    drafts = plan_res.json()["modules"]
    assert len(drafts) == 1
    assert drafts[0]["warning"] == AI_DRAFT_WARNING
    assert not (proj_b / ".agent" / "modules" / "01_math_ops.md").exists()

    # Approving writes spec to proj_b only (never runs automatically)
    approve_res = tc.post("/api/plan/approve", json={"modules": drafts})
    assert approve_res.status_code == 200
    assert (proj_b / ".agent" / "modules" / "01_math_ops.md").is_file()
    assert not (proj_a / ".agent" / "modules" / "01_math_ops.md").exists()

    # 5. Run module + wait for background job completion
    run_res = tc.post("/api/run", json={"module_id": "01_math_ops", "yes_dirty": True, "run_name": "ui-test"})
    assert run_res.status_code == 200

    deadline = time.monotonic() + 20.0
    job = {}
    while time.monotonic() < deadline:
        job = tc.get("/api/job").json()
        if not job["running"]:
            break
        time.sleep(0.1)

    assert job["status"] == "passing"
    step_labels = {s["step"] for s in job["steps"]}
    assert {"coder", "tester", "tests"}.issubset(step_labels)

    # 6. Results endpoint exposes generated files, git diff/status, test output, and logs (jailed)
    res_data = tc.get("/api/results").json()
    assert "src/app/math_ops.py" in res_data["files"]
    assert "def add(" in res_data["selected_content"]
    assert len(res_data["logs"]) >= 3
    assert tc.get("/api/results", params={"file": "../outside.py"}).status_code == 400

    # 7. Reset preview + confirmed rollback
    prev = tc.post("/api/reset", json={"module_id": "01_math_ops", "confirm": False}).json()
    assert prev["confirmed"] is False
    assert (proj_b / "src" / "app" / "math_ops.py").exists()

    done = tc.post("/api/reset", json={"module_id": "01_math_ops", "confirm": True}).json()
    assert done["confirmed"] is True
    assert not (proj_b / "src" / "app" / "math_ops.py").exists()
    assert tc.get("/api/modules").json()["modules"][0]["status"] == "pending"


def test_ui_enforces_single_running_job_and_stop(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / ".agent" / "modules" / "01_math_ops.md").write_text(
        "# Module: Math Ops\n## Goal\nAdd ints.\n## Files\n"
        "- create: src/app/math_ops.py\n- tests: tests/test_math_ops.py\n"
        "## Allowed imports\n- typing\n## Interfaces\n- def add(a: int, b: int) -> int\n"
        "## Depends on\n- (none)\n## Acceptance criteria\n- returns sum\n"
        "## Examples\n- add(1, 2) -> 3\n- add(0, 0) -> 0\n- add(-1, 1) -> 0\n",
        encoding="utf-8",
    )

    app = create_app(tmp_path, client_factory=lambda _cfg: FakeUIClient(slow_chat=True))
    tc = TestClient(app)

    r1 = tc.post("/api/run", json={"module_id": "01_math_ops", "yes_dirty": True, "run_name": "lock-run"})
    assert r1.status_code == 200

    # Second concurrent run returns HTTP 409 Conflict
    r2 = tc.post("/api/run/all", json={"yes_dirty": True})
    assert r2.status_code == 409

    # Stop active job cleanly
    st = tc.post("/api/run/stop").json()
    assert st["stopped"] is True

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        j = tc.get("/api/job").json()
        if not j["running"]:
            assert j["status"] in {"stopped", "passing"}
            break
        time.sleep(0.05)
