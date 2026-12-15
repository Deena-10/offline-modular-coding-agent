"""Tests for localcode.deps_parser."""

from __future__ import annotations

from pathlib import Path

from localcode.deps_parser import (
    DeclaredDependency,
    get_stdlib_modules,
    parse_project_dependencies,
    parse_pyproject_toml,
    parse_requirements_txt,
)


def test_parse_requirements_txt_handles_versions_markers_comments_and_includes(tmp_path: Path) -> None:
    (tmp_path / "base.txt").write_text(
        "# base requirements\n"
        "Pydantic>=2.7.0, <3.0.0  # inline comment\n"
        "uvicorn[standard]==0.29.0\n",
        encoding="utf-8",
    )
    req_file = tmp_path / "requirements.txt"
    req_file.write_text(
        "-i https://pypi.org/simple\n"
        "-r base.txt\n"
        "Flask_SQLAlchemy~=3.1.1; python_version >= '3.11'\n"
        "httpx\n"
        "-e git+https://example.com/org/repo.git#egg=custom_lib\n",
        encoding="utf-8",
    )

    deps = parse_requirements_txt(req_file, project_root=tmp_path)
    assert deps == [
        DeclaredDependency(name="pydantic", version_spec=">=2.7.0,<3.0.0"),
        DeclaredDependency(name="uvicorn", version_spec="==0.29.0"),
        DeclaredDependency(name="flask-sqlalchemy", version_spec="~=3.1.1"),
        DeclaredDependency(name="httpx", version_spec=""),
        DeclaredDependency(name="custom-lib", version_spec=""),
    ]


def test_parse_pyproject_toml_pep621_and_poetry(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\n'
        'name = "demo"\n'
        'dependencies = [\n'
        '  "typer>=0.12.0",\n'
        '  "SQLAlchemy[asyncio]==2.0.30",\n'
        ']\n\n'
        '[project.optional-dependencies]\n'
        'dev = ["pytest>=8.0.0"]\n\n'
        '[tool.poetry.dependencies]\n'
        'python = "^3.11"\n'
        'rich = "^13.7.0"\n',
        encoding="utf-8",
    )

    deps = parse_pyproject_toml(pyproject)
    assert deps == [
        DeclaredDependency(name="typer", version_spec=">=0.12.0"),
        DeclaredDependency(name="sqlalchemy", version_spec="==2.0.30"),
        DeclaredDependency(name="pytest", version_spec=">=8.0.0"),
        DeclaredDependency(name="rich", version_spec="^13.7.0"),
    ]


def test_parse_project_dependencies_deduplicates_and_prefers_versioned(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("httpx\npyyaml>=6.0\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["httpx>=0.27.0"]\n',
        encoding="utf-8",
    )

    deps = parse_project_dependencies(tmp_path)
    assert deps == [
        DeclaredDependency(name="httpx", version_spec=">=0.27.0"),
        DeclaredDependency(name="pyyaml", version_spec=">=6.0"),
    ]


def test_get_stdlib_modules_contains_standard_modules() -> None:
    stdlib = get_stdlib_modules()
    for mod in ("ast", "dataclasses", "json", "pathlib", "sys", "typing"):
        assert mod in stdlib
