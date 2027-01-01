"""Tests for lazy tree-sitter imports, graceful language disabling, folder grants, and JSON 500 handler."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from localcode import ui as ui_mod
from localcode.adapters import PythonAdapter
from localcode.workspace import init_project


def test_missing_tree_sitter_disables_only_ts_languages_python_works(monkeypatch, tmp_path: Path) -> None:
    import localcode.adapters as adapters_mod

    for mod_name in (
        "tree_sitter",
        "tree_sitter_go",
        "tree_sitter_java",
        "tree_sitter_javascript",
        "tree_sitter_typescript",
        "tree_sitter_rust",
    ):
        monkeypatch.setitem(sys.modules, mod_name, None)

    importlib.reload(adapters_mod)
    try:
        enabled = adapters_mod.list_adapters(supported_only=True)
        enabled_names = [a.name for a in enabled]
        assert "python" in enabled_names
        assert isinstance(adapters_mod.get_adapter("python"), PythonAdapter)

        disabled = adapters_mod.list_disabled_adapters()
        for lang in ("go", "java", "javascript", "react", "rust"):
            assert lang in disabled
            assert ".venv" in disabled[lang]
            assert lang not in enabled_names

        # PythonAdapter still works cleanly without tree-sitter
        init_project(tmp_path, add_gitignore=True)
        (tmp_path / "src").mkdir(exist_ok=True)
        (tmp_path / "src" / "ok.py").write_text("def hello() -> str:\n    return 'ok'\n", encoding="utf-8")
        idx = adapters_mod.get_adapter("python").update_context_map(tmp_path)
        assert "src/ok.py" in idx.reparsed_files
    finally:
        for mod_name in (
            "tree_sitter",
            "tree_sitter_go",
            "tree_sitter_java",
            "tree_sitter_javascript",
            "tree_sitter_typescript",
            "tree_sitter_rust",
        ):
            sys.modules.pop(mod_name, None)
        importlib.reload(adapters_mod)


def test_grant_folder_variants_and_separate_init_confirmation(tmp_path: Path, monkeypatch) -> None:
    fake_repo = tmp_path / "_repo"
    fake_repo.mkdir()
    monkeypatch.setattr(ui_mod, "_LOCALCODE_REPO_ROOT", fake_repo.resolve())

    token = "tok-grant-variants"
    hdrs = {"X-Localcode-Token": token, "Origin": "http://127.0.0.1:8765"}
    app = ui_mod.create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    # 1. Path with space + empty folder: granted without auto-creating .git or .agent/config.yaml
    space_dir = tmp_path / "test app" / "test1"
    space_dir.mkdir(parents=True)
    r1 = client.post("/api/grant", headers=hdrs, json={"path": str(space_dir), "confirmed": True})
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["granted"] is True
    assert d1["initialized"] is False
    assert not (space_dir / ".git").exists()
    assert not (space_dir / ".agent" / "config.yaml").exists()

    # 2. Separate init requires confirmation
    r_unconf = client.post("/api/project/init", headers=hdrs, json={"confirmed": False, "init_git": False})
    assert r_unconf.status_code == 400

    r_init = client.post("/api/project/init", headers=hdrs, json={"confirmed": True, "init_git": False})
    assert r_init.status_code == 200
    assert r_init.json()["initialized"] is True
    assert not (space_dir / ".git").exists()

    # 3. Non-git folder with source file
    non_git = tmp_path / "plain_proj"
    non_git.mkdir()
    (non_git / "app.py").write_text("x = 1\n", encoding="utf-8")
    r2 = client.post("/api/grant", headers=hdrs, json={"path": str(non_git), "confirmed": True})
    assert r2.status_code == 200
    assert r2.json()["is_git"] is False
    assert r2.json()["initialized"] is False

    # 4. Normal git + initialized project folder
    norm = tmp_path / "normal_proj"
    norm.mkdir()
    init_project(norm, add_gitignore=True, default_sandbox="docker")
    subprocess.run(["git", "init"], cwd=str(norm), check=True, capture_output=True)
    r3 = client.post("/api/grant", headers=hdrs, json={"path": str(norm), "confirmed": True})
    assert r3.status_code == 200
    assert r3.json()["is_git"] is True
    assert r3.json()["initialized"] is True


def test_unhandled_exception_returns_json_500_and_logs_on_d(tmp_path: Path, monkeypatch) -> None:
    fake_repo = tmp_path / "_repo"
    fake_repo.mkdir()
    monkeypatch.setattr(ui_mod, "_LOCALCODE_REPO_ROOT", fake_repo.resolve())

    def _boom(_path):
        raise RuntimeError("simulated disk glitch")

    monkeypatch.setattr(ui_mod, "validate_safe_project_folder", _boom)

    token = "tok-500"
    hdrs = {"X-Localcode-Token": token, "Origin": "http://127.0.0.1:8765"}
    app = ui_mod.create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
    client = TestClient(app, base_url="http://127.0.0.1:8765", raise_server_exceptions=False)

    resp = client.post("/api/grant", headers=hdrs, json={"path": str(tmp_path), "confirmed": True})
    assert resp.status_code == 500
    body = resp.json()
    assert "Internal error (RuntimeError): simulated disk glitch" in body["detail"]

    err_log = fake_repo / ".test_workspaces" / "logs" / "ui_errors.log"
    assert err_log.is_file()
    assert "RuntimeError: simulated disk glitch" in err_log.read_text(encoding="utf-8")
