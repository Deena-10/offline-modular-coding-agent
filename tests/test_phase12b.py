"""Tests for Phase 12b: Planner dependency warnings and Docker disk safety."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from localcode import cli as cli_mod
from localcode import sandbox as sandbox_mod
from localcode.config import LocalCodeConfig
from localcode.llm.schemas import FeaturePlan, PlannedModule, PlannedModuleFile
from localcode.planner import detect_missing_plan_dependencies, validate_feature_plan
from localcode.ui import create_app
from localcode.workspace import init_project


def _two_modules(with_dep: bool) -> list[PlannedModule]:
    m1 = PlannedModule(
        id="01_slug",
        name="Text Normalizer",
        goal="Normalize text into slug form.",
        files=[
            PlannedModuleFile(action="create", path="src/slug.py"),
            PlannedModuleFile(action="tests", path="tests/test_slug.py"),
        ],
        allowed_imports=["re"],
        interfaces=["def normalize_text(text: str) -> str"],
        depends_on=[],
        acceptance_criteria=["Normalizes whitespace and lowercases text."],
        examples=[
            "normalize_text('Hello World') -> 'hello-world'",
            "normalize_text('A  B') -> 'a-b'",
            "normalize_text('') -> ''",
        ],
    )
    m2 = PlannedModule(
        id="02_post",
        name="Post Slugger",
        goal="Build post slugs using normalize_text.",
        files=[
            PlannedModuleFile(action="create", path="src/post.py"),
            PlannedModuleFile(action="tests", path="tests/test_post.py"),
        ],
        allowed_imports=["slug"],
        interfaces=["def make_slug(title: str, prefix: str = '') -> str"],
        depends_on=["01_slug"] if with_dep else [],
        acceptance_criteria=["Calls normalize_text(title) and prepends prefix if set."],
        examples=[
            "make_slug(normalize_text('My Title')) -> 'my-title'",
            "make_slug('My Title', prefix='post') -> 'post-my-title'",
            "make_slug('') -> ''",
        ],
    )
    return [m1, m2]


def test_detect_missing_plan_dependencies_flags_and_clears(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    cfg = LocalCodeConfig(sandbox="docker")

    warns = detect_missing_plan_dependencies(_two_modules(with_dep=False))
    assert "02_post" in warns
    assert any("01_slug" in msg and "normalize_text" in msg for msg in warns["02_post"])

    res = validate_feature_plan(FeaturePlan(modules=_two_modules(with_dep=False)), tmp_path, cfg)
    assert res.valid is True
    assert "02_post" in res.dependency_warnings

    res_ok = validate_feature_plan(FeaturePlan(modules=_two_modules(with_dep=True)), tmp_path, cfg)
    assert res_ok.valid is True
    assert res_ok.dependency_warnings == {}


def test_ui_plan_validate_and_approve_dependency_warning_gate(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    app = create_app(tmp_path)
    client = TestClient(app)
    mods_payload = [m.model_dump() for m in _two_modules(with_dep=False)]

    val_resp = client.post("/api/plan/validate", json={"modules": mods_payload})
    assert val_resp.status_code == 200
    val_data = val_resp.json()
    assert val_data["valid"] is True
    assert "02_post" in val_data["dependency_warnings"]

    blocked = client.post(
        "/api/plan/approve",
        json={"modules": mods_payload, "confirm_dependency_warnings": False},
    )
    assert blocked.status_code == 400
    assert "Dependency warning" in blocked.json()["detail"]
    assert not (tmp_path / ".agent" / "modules" / "02_post.md").exists()

    confirmed = client.post(
        "/api/plan/approve",
        json={"modules": mods_payload, "confirm_dependency_warnings": True},
    )
    assert confirmed.status_code == 200
    assert (tmp_path / ".agent" / "modules" / "01_slug.md").exists()
    assert (tmp_path / ".agent" / "modules" / "02_post.md").exists()


def test_ui_static_and_desktop_frontend_match_and_have_dep_warning() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    ui_html = (repo_root / "src" / "localcode" / "ui_static" / "index.html").read_text(encoding="utf-8")
    desktop_html = (repo_root / "desktop" / "frontend" / "index.html").read_text(encoding="utf-8")
    ui_js = (repo_root / "src" / "localcode" / "ui_static" / "app.js").read_text(encoding="utf-8")
    desktop_js = (repo_root / "desktop" / "frontend" / "app.js").read_text(encoding="utf-8")
    assert ui_html == desktop_html
    assert ui_js == desktop_js
    assert "Missing Depends on warning:" in ui_js
    assert "confirm_dependency_warnings" in ui_js


def test_generate_dockerfile_includes_localcode_project_label(tmp_path: Path) -> None:
    proj = tmp_path / "my_demo_proj"
    proj.mkdir()
    df = sandbox_mod.generate_dockerfile(proj)
    assert 'LABEL localcode.project="my_demo_proj"' in df


def test_remove_labeled_sandbox_image_refuses_unlabeled(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args, *, timeout=20.0):
        calls.append(list(args))
        if args[:2] == ["image", "inspect"]:
            return subprocess.CompletedProcess(["docker", *args], 0, stdout="<no value>\n", stderr="")
        return subprocess.CompletedProcess(["docker", *args], 0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_mod, "_run_docker", fake_run)
    ok, msg = sandbox_mod.remove_labeled_sandbox_image("unlabeled-img:latest")
    assert ok is False
    assert "missing 'localcode.project' label" in msg
    assert not any(c[0] == "rmi" for c in calls)


def test_remove_labeled_sandbox_image_removes_labeled(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args, *, timeout=20.0):
        calls.append(list(args))
        if args[:2] == ["image", "inspect"]:
            return subprocess.CompletedProcess(["docker", *args], 0, stdout="demo-proj\n", stderr="")
        return subprocess.CompletedProcess(["docker", *args], 0, stdout="Deleted\n", stderr="")

    monkeypatch.setattr(sandbox_mod, "_run_docker", fake_run)
    ok, msg = sandbox_mod.remove_labeled_sandbox_image("localcode-demo:latest")
    assert ok is True
    assert any(c == ["rmi", "localcode-demo:latest"] for c in calls)


def test_sandbox_clean_prompts_per_image_and_never_prunes(monkeypatch) -> None:
    fake_images = [
        {"image": "localcode-a:latest", "repository": "localcode-a", "tag": "latest", "id": "img111", "size": "120MB", "project": "proj-a"},
        {"image": "localcode-b:latest", "repository": "localcode-b", "tag": "latest", "id": "img222", "size": "130MB", "project": "proj-b"},
    ]
    removed_ids: list[str] = []

    monkeypatch.setattr(cli_mod, "list_labeled_sandbox_images", lambda: fake_images)

    def fake_remove(image_ref: str) -> tuple[bool, str]:
        removed_ids.append(image_ref)
        return True, f"Removed {image_ref}"

    monkeypatch.setattr(cli_mod, "remove_labeled_sandbox_image", fake_remove)
    res = CliRunner().invoke(cli_mod.app, ["sandbox", "clean"], input="y\nn\n")
    assert res.exit_code == 0
    assert removed_ids == ["img111"]
    assert "Removed localcode-a:latest" in res.stdout
    assert "Skipped localcode-b:latest" in res.stdout


def test_check_docker_disk_space_warns_under_10gb(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        sandbox_mod.shutil,
        "disk_usage",
        lambda _p: SimpleNamespace(total=100 * 1024**3, used=95 * 1024**3, free=5 * 1024**3),
    )
    ok, free_gb, msg = sandbox_mod.check_docker_disk_space(tmp_path)
    assert ok is False
    assert free_gb == 5.0
    assert "< 10 GB" in msg
    assert "localcode sandbox clean" in msg

    monkeypatch.setattr(
        sandbox_mod.shutil,
        "disk_usage",
        lambda _p: SimpleNamespace(total=100 * 1024**3, used=50 * 1024**3, free=50 * 1024**3),
    )
    ok2, free_gb2, _msg2 = sandbox_mod.check_docker_disk_space(tmp_path)
    assert ok2 is True
    assert free_gb2 == 50.0


def test_health_report_shows_image_size_and_low_disk_warning(monkeypatch, tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    cfg = LocalCodeConfig(sandbox="docker")

    class _FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return None

        def check_health(self):
            return {"version": "0.5.0"}

        def has_model(self, _m):
            return True

        def get_running_models(self):
            return []

    monkeypatch.setattr(cli_mod, "check_docker_daemon", lambda: (True, "Docker daemon reachable (server v27.0)"))
    monkeypatch.setattr(cli_mod, "docker_image_exists", lambda _img: True)
    monkeypatch.setattr(cli_mod, "get_docker_image_size", lambda _img: "142.5 MB")
    monkeypatch.setattr(cli_mod, "check_rebuild_needed", lambda _r, _img: (False, "up to date"))
    monkeypatch.setattr(
        cli_mod,
        "check_docker_disk_space",
        lambda: (False, 4.2, "Low disk space on D:\\DockerData\\DockerDesktopWSL: 4.20 GB free (< 10 GB recommended). Run `localcode sandbox clean`."),
    )

    items, _all_ok, _gpu = cli_mod.collect_health_report(
        cfg,
        skip_prompt=True,
        project_root=tmp_path,
        always_check_docker=True,
        client_factory=lambda _c: _FakeClient(),
    )
    by_name = {i.name: i for i in items}
    assert "Docker sandbox image" in by_name
    assert "(142.5 MB)" in by_name["Docker sandbox image"].detail
    assert "Docker disk space" in by_name
    assert by_name["Docker disk space"].status == "WARNING"
    assert "4.20 GB free" in by_name["Docker disk space"].detail
