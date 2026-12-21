"""Tests for localcode.symbol_indexer."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from localcode.budget import (
    PRIORITY_MODULE_SPEC,
    PRIORITY_SIGNATURES,
    PRIORITY_SYSTEM,
    ContextSection,
    pack_context,
    prompt_budget_for_ctx,
)
from localcode.symbol_indexer import (
    format_signatures_for_prompt,
    index_python_file,
    select_relevant_signatures,
    update_context_map,
    update_context_map_incremental,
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


def test_incremental_update_skips_unchanged_files_without_reparsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    init_project(tmp_path, add_gitignore=False)
    src_dir = tmp_path / "src" / "app"
    src_dir.mkdir(parents=True)
    file_a = src_dir / "a.py"
    file_b = src_dir / "b.py"
    file_a.write_text("def alpha() -> int:\n    return 1\n", encoding="utf-8")
    file_b.write_text("def beta() -> int:\n    return 2\n", encoding="utf-8")

    parse_calls: list[str] = []
    orig_parse = ast.parse

    def spy_parse(source: str | bytes, *args: object, **kwargs: object) -> ast.AST:
        text = source.decode("utf-8") if isinstance(source, bytes) else source
        if "def alpha" in text:
            parse_calls.append("a")
        elif "def beta" in text:
            parse_calls.append("b")
        return orig_parse(source, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ast, "parse", spy_parse)

    # First index: both files parsed
    res1 = update_context_map_incremental(tmp_path, source_dirs=("src",))
    assert set(res1.reparsed_files) == {"src/app/a.py", "src/app/b.py"}
    assert res1.skipped_files == []
    assert parse_calls == ["a", "b"]

    # Second index without changes: ast.parse is NOT called at all
    parse_calls.clear()
    res2 = update_context_map_incremental(tmp_path, source_dirs=("src",))
    assert res2.reparsed_files == []
    assert set(res2.skipped_files) == {"src/app/a.py", "src/app/b.py"}
    assert parse_calls == []

    # Modify only b.py -> only b.py is re-parsed; a.py is skipped
    file_b.write_text("def beta(x: int = 2) -> int:\n    return x\n", encoding="utf-8")
    res3 = update_context_map_incremental(tmp_path, source_dirs=("src",))
    assert res3.reparsed_files == ["src/app/b.py"]
    assert res3.skipped_files == ["src/app/a.py"]
    assert parse_calls == ["b"]

    # Delete a.py with prune_deleted=True -> removed cleanly
    file_a.unlink()
    res4 = update_context_map_incremental(tmp_path, source_dirs=("src",), prune_deleted=True)
    assert res4.removed_files == ["src/app/a.py"]
    assert "src/app/a.py" not in res4.context_map


def test_select_relevant_signatures_and_budget_4000_tokens(tmp_path: Path) -> None:
    # Build a large context_map where one target module is imported and 60 others are noise
    large_cm: dict[str, dict[str, object]] = {
        "src/app/user.py": {
            "module": "app.user",
            "hash": "abc",
            "classes": [{"name": "User", "bases": [], "fields": ["id: str"], "methods": ["def email_domain(self) -> str"]}],
            "functions": [],
            "constants": [],
        }
    }
    for i in range(60):
        large_cm[f"src/app/extra_{i}.py"] = {
            "module": f"app.extra_{i}",
            "hash": f"h{i}",
            "classes": [],
            "functions": [
                {"name": f"fn_{i}_{j}", "signature": f"def fn_{i}_{j}(arg_a: str, arg_b: int) -> str"}
                for j in range(10)
            ],
            "constants": [],
        }

    selected = select_relevant_signatures(
        large_cm,
        allowed_imports=["app.user", "typing"],
        reference_text="Create UserRepo using User",
    )
    # Relevant module is placed first so truncation never drops it
    first_key = next(iter(selected))
    assert first_key == "src/app/user.py"

    sig_text = format_signatures_for_prompt(selected)
    packed = pack_context(
        [
            ContextSection(priority=PRIORITY_SYSTEM, name="system", content="Output code only.", trimmable=False),
            ContextSection(priority=PRIORITY_MODULE_SPEC, name="spec", content="Implement UserRepo."),
            ContextSection(priority=PRIORITY_SIGNATURES, name="sigs", content=sig_text),
        ],
        max_tokens=prompt_budget_for_ctx(6144),
    )
    assert packed.total_tokens <= 4000
    assert "class User:" in packed.text
    assert "def email_domain(self) -> str" in packed.text
