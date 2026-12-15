"""Tests for localcode.import_validator."""

from __future__ import annotations

import json
from pathlib import Path

from localcode.import_validator import validate_planned_imports, validate_python_imports
from localcode.workspace import init_project


def test_accepts_stdlib_declared_deps_project_modules_and_allowed(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    (tmp_path / "requirements.txt").write_text("SQLAlchemy==2.0.30\nPyYAML>=6.0\n", encoding="utf-8")
    (tmp_path / "src" / "app" / "models").mkdir(parents=True)
    (tmp_path / "src" / "app" / "models" / "user.py").write_text(
        "class User:\n    pass\n", encoding="utf-8"
    )
    (tmp_path / ".agent" / "context_map.json").write_text(
        json.dumps(
            {
                "src/app/models/user.py": {
                    "module": "app.models.user",
                    "classes": [{"name": "User"}],
                    "functions": [{"name": "get_by_email"}],
                }
            }
        ),
        encoding="utf-8",
    )

    code = (
        "from __future__ import annotations\n"
        "import json\n"
        "from pathlib import Path\n"
        "import yaml\n"
        "from sqlalchemy import select\n"
        "from app.models.user import User, get_by_email\n"
        "import custom_spec_pkg\n"
    )

    res = validate_python_imports(
        code,
        tmp_path,
        allowed_imports=["custom_spec_pkg"],
    )
    assert res.valid is True
    assert res.violations == []
    assert res.missing_dependencies == []


def test_rejects_undeclared_import_with_module_name(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    code = "import json\nimport totally_fake_pkg\nfrom another_missing_lib import thing\n"

    res = validate_python_imports(code, tmp_path)
    assert res.valid is False
    assert res.missing_dependencies == ["totally_fake_pkg", "another_missing_lib"]
    messages = "\n".join(v.message for v in res.violations)
    assert "totally_fake_pkg" in messages
    assert "another_missing_lib" in messages


def test_checks_from_x_import_y_against_context_map(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    (tmp_path / "src" / "app" / "models").mkdir(parents=True)
    (tmp_path / "src" / "app" / "models" / "user.py").write_text(
        "class User:\n    pass\n", encoding="utf-8"
    )
    (tmp_path / ".agent" / "context_map.json").write_text(
        json.dumps(
            {
                "src/app/models/user.py": {
                    "module": "app.models.user",
                    "classes": ["User"],
                    "functions": ["get_by_email"],
                }
            }
        ),
        encoding="utf-8",
    )

    bad_code = "from app.models.user import User, NonExistentHelper\n"
    res = validate_python_imports(bad_code, tmp_path)
    assert res.valid is False
    assert len(res.violations) == 1
    assert res.violations[0].kind == "missing_symbol"
    assert "NonExistentHelper" in res.violations[0].message
    assert "app.models.user" in res.violations[0].message


def test_resolves_relative_imports_and_reports_syntax_errors(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    (tmp_path / "src" / "app" / "models").mkdir(parents=True)
    (tmp_path / "src" / "app" / "models" / "user.py").write_text(
        "class User:\n    pass\n", encoding="utf-8"
    )
    (tmp_path / ".agent" / "context_map.json").write_text(
        json.dumps(
            {
                "src/app/models/user.py": {
                    "module": "app.models.user",
                    "classes": ["User"],
                }
            }
        ),
        encoding="utf-8",
    )

    rel_code = "from ..models.user import User\n"
    ok_res = validate_python_imports(
        rel_code,
        tmp_path,
        file_path="src/app/repositories/user_repo.py",
    )
    assert ok_res.valid is True

    bad_syntax = "def broken(:\n    pass\n"
    syn_res = validate_python_imports(bad_syntax, tmp_path)
    assert syn_res.valid is False
    assert syn_res.syntax_error is not None
    assert syn_res.syntax_error.line == 1


def test_validate_planned_imports(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    res = validate_planned_imports(["dataclasses", "unknown_xyz"], tmp_path)
    assert res.valid is False
    assert res.missing_dependencies == ["unknown_xyz"]
