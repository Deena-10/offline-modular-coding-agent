"""Tests for localcode.symbol_indexer."""

from __future__ import annotations

import json
from pathlib import Path

from localcode.symbol_indexer import (
    format_signatures_for_prompt,
    index_python_file,
    update_context_map,
)
from localcode.workspace import init_project


def test_index_python_file_extracts_signatures_without_bodies(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    mod_file = tmp_path / "src" / "app" / "user.py"
    mod_file.parent.mkdir(parents=True)
    mod_file.write_text(
        "from dataclasses import dataclass\n\n"
        "MAX_LEN = 120\n\n"
        "@dataclass\n"
        "class User:\n"
        "    id: str\n"
        "    email: str\n\n"
        "    def display(self) -> str:\n"
        "        secret_body = 'DO_NOT_INCLUDE_IN_SIGNATURE'\n"
        "        return f'{self.id}:{self.email}'\n\n"
        "def get_by_email(email: str) -> User | None:\n"
        "    secret_func_body = 42\n"
        "    return None\n",
        encoding="utf-8",
    )

    entry = index_python_file(mod_file, tmp_path, source_dirs=("src",))
    assert entry["module"] == "app.user"
    assert len(entry["hash"]) == 64
    assert entry["constants"] == ["MAX_LEN"]
    assert entry["imports"] == ["dataclasses.dataclass"]
    assert entry["classes"][0]["name"] == "User"
    assert entry["classes"][0]["fields"] == ["id: str", "email: str"]
    assert entry["classes"][0]["methods"] == ["def display(self) -> str"]
    assert entry["functions"] == [
        {"name": "get_by_email", "signature": "def get_by_email(email: str) -> User | None"}
    ]

    cm = update_context_map(tmp_path, ["src/app/user.py"], source_dirs=("src",))
    assert "src/app/user.py" in cm
    saved = json.loads((tmp_path / ".agent" / "context_map.json").read_text(encoding="utf-8"))
    assert saved["src/app/user.py"]["module"] == "app.user"

    prompt_text = format_signatures_for_prompt(cm)
    assert "class User:" in prompt_text
    assert "def get_by_email(email: str) -> User | None" in prompt_text
    assert "DO_NOT_INCLUDE_IN_SIGNATURE" not in prompt_text
    assert "secret_func_body" not in prompt_text
