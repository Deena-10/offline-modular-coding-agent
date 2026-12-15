"""Tests for localcode.workspace (path jail, write confirmations, and init)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from localcode.cli import app
from localcode.config import LocalCodeConfig, load_config
from localcode.workspace import (
    PathJailError,
    Workspace,
    WriteConfirmationRequired,
    init_project,
    resolve_in_jail,
)


def test_jail_allows_valid_relative_and_inside_absolute_paths(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    rel = resolve_in_jail(root, "src/app/user.py")
    assert rel == (root / "src" / "app" / "user.py").resolve()

    abs_inside = resolve_in_jail(root, root / "tests" / "test_user.py")
    assert abs_inside == (root / "tests" / "test_user.py").resolve()


@pytest.mark.parametrize(
    "bad_path",
    [
        "../outside.txt",
        "src/../../outside.txt",
        "src/../src/user.py",
        "..",
    ],
)
def test_jail_blocks_dot_dot_traversal(tmp_path: Path, bad_path: str) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    with pytest.raises(PathJailError):
        resolve_in_jail(root, bad_path)


def test_jail_blocks_outside_absolute_path(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    outside_file = outside / "secret.txt"
    outside_file.write_text("secret", encoding="utf-8")

    with pytest.raises(PathJailError):
        resolve_in_jail(root, outside_file)


def test_jail_blocks_escaping_symlink(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")

    link_path = root / "escape_dir"
    try:
        link_path.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlink creation requires Windows Developer Mode or elevated privileges: {exc}")

    with pytest.raises(PathJailError, match="Symlink escapes"):
        resolve_in_jail(root, "escape_dir/secret.txt")

    with pytest.raises(PathJailError, match="Symlink escapes"):
        resolve_in_jail(root, "escape_dir")


def test_jail_blocks_escaping_symlink_via_monkeypatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "proj"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    escape_dir = root / "escape_dir"
    escape_dir.mkdir()

    orig_is_symlink = Path.is_symlink
    orig_readlink = Path.readlink

    def fake_is_symlink(self: Path) -> bool:
        if self == escape_dir:
            return True
        return orig_is_symlink(self)

    def fake_readlink(self: Path) -> Path:
        if self == escape_dir:
            return outside
        return orig_readlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    monkeypatch.setattr(Path, "readlink", fake_readlink)

    with pytest.raises(PathJailError, match="Symlink escapes"):
        resolve_in_jail(root, "escape_dir/secret.txt")


def test_workspace_write_zones_and_confirmations(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace(root, LocalCodeConfig())

    # Allowed zones: src/, tests/, .agent/
    written = ws.write_text("src/mod.py", "x = 1\n")
    assert written.read_text(encoding="utf-8") == "x = 1\n"
    ws.write_text("tests/test_mod.py", "def test_x(): assert True\n")
    ws.write_text(".agent/notes.txt", "ok\n")

    # Outside allowed zones requires confirmation
    with pytest.raises(WriteConfirmationRequired):
        ws.write_text("README.md", "hi\n")
    ws.write_text("README.md", "hi\n", confirm_callback=lambda _: True)
    assert ws.read_text("README.md") == "hi\n"

    # Dependency manifests always require confirmation even if confirmed denied
    with pytest.raises(WriteConfirmationRequired):
        ws.write_text("requirements.txt", "pytest\n", confirm_callback=lambda _: False)

    # Deleting always requires confirmation
    with pytest.raises(WriteConfirmationRequired):
        ws.delete_file("src/mod.py")
    ws.delete_file("src/mod.py", confirm_callback=lambda _: True)
    assert not (root / "src" / "mod.py").exists()


def test_init_project_creates_templates_and_updates_gitignore(tmp_path: Path) -> None:
    root = tmp_path / "sample_proj"
    root.mkdir()
    (root / "requirements.txt").write_text("pydantic>=2.7\n", encoding="utf-8")
    (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")

    result = init_project(root)
    assert result.language == "python"
    assert result.dependency_files == ["requirements.txt"]
    assert result.gitignore_updated is True

    agent_dir = root / ".agent"
    assert (agent_dir / "project_spec.md").is_file()
    assert (agent_dir / "config.yaml").is_file()
    assert (agent_dir / "context_map.json").is_file()
    assert (agent_dir / "status.json").is_file()
    assert (agent_dir / "modules").is_dir()
    assert (agent_dir / "logs").is_dir()
    assert (agent_dir / "history").is_dir()

    cfg_raw = yaml.safe_load((agent_dir / "config.yaml").read_text(encoding="utf-8"))
    assert cfg_raw["num_ctx"] == 6144
    assert load_config(root).num_ctx == 6144
    assert json.loads((agent_dir / "status.json").read_text(encoding="utf-8")) == {"modules": {}}

    gitignore_lines = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".agent/" in gitignore_lines

    # Re-running init is idempotent
    second = init_project(root)
    assert second.created_files == []
    assert second.gitignore_updated is False


def test_init_project_respects_gitignore_opt_out(tmp_path: Path) -> None:
    root = tmp_path / "no_gitignore_proj"
    root.mkdir()
    result = init_project(root, add_gitignore=False)
    assert result.gitignore_updated is False
    assert not (root / ".gitignore").exists()


def test_cli_init_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    res = runner.invoke(app, ["init", "--skip-check"])
    assert res.exit_code == 0
    assert (tmp_path / ".agent" / "config.yaml").is_file()
    assert ".agent/" in (tmp_path / ".gitignore").read_text(encoding="utf-8")
