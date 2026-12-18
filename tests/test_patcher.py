"""Tests for localcode.patcher."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.config import LocalCodeConfig
from localcode.patcher import (
    PatchApplyError,
    PatchFormatError,
    PatchNoOpError,
    TestEditRejectedError,
    apply_search_replace,
    ensure_future_imports_first,
    merge_test_functions,
    validate_test_edit,
    write_whole_file,
)
from localcode.workspace import Workspace, init_project


def _read_raw_bytes(path: Path) -> bytes:
    return path.read_bytes()


def _write_raw_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_patcher_exact_match_and_snapshot(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())
    target = tmp_path / "src" / "greeter.py"
    _write_raw_bytes(target, b'def greet(name: str) -> str:\n    return f"Hello {name}"\n')

    patch = (
        "<<<<<<< SEARCH\n"
        '    return f"Hello {name}"\n'
        "=======\n"
        '    return f"Hi, {name}!"\n'
        ">>>>>>> REPLACE\n"
    )
    res = apply_search_replace(ws, "src/greeter.py", patch, snapshot_tag="step1")

    assert res.blocks_applied == 1
    assert res.line_ending == "\n"
    assert res.snapshot_path is not None
    assert res.snapshot_path.is_file()
    assert ".agent" in res.snapshot_path.parts and "history" in res.snapshot_path.parts
    assert _read_raw_bytes(res.snapshot_path) == b'def greet(name: str) -> str:\n    return f"Hello {name}"\n'
    assert _read_raw_bytes(target) == b'def greet(name: str) -> str:\n    return f"Hi, {name}!"\n'


def test_patcher_whitespace_tolerant_match(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())
    target = tmp_path / "src" / "calc.py"
    _write_raw_bytes(
        target,
        b"class Calc:\n"
        b"    def add(self, a: int, b: int) -> int:  \n"
        b"        return a + b\n",
    )

    # Shifted indentation (0 spaces instead of 4) and no trailing spaces
    patch = (
        "<<<<<<< SEARCH\n"
        "def add(self, a: int, b: int) -> int:\n"
        "    return a + b\n"
        "=======\n"
        "def add(self, a: int, b: int) -> int:\n"
        "    return int(a) + int(b)\n"
        ">>>>>>> REPLACE\n"
    )
    res = apply_search_replace(ws, "src/calc.py", patch)
    assert res.blocks_applied == 1
    updated = _read_raw_bytes(target).decode("utf-8")
    assert "    def add(self, a: int, b: int) -> int:\n        return int(a) + int(b)\n" in updated


def test_patcher_rejects_non_matching_block(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())
    target = tmp_path / "src" / "app.py"
    original = b"x = 1\ny = 2\n"
    _write_raw_bytes(target, original)

    patch = (
        "<<<<<<< SEARCH\n"
        "z = 999\n"
        "=======\n"
        "z = 1000\n"
        ">>>>>>> REPLACE\n"
    )
    with pytest.raises(PatchApplyError, match="did not match"):
        apply_search_replace(ws, "src/app.py", patch)

    assert _read_raw_bytes(target) == original
    assert list((tmp_path / ".agent" / "history").iterdir()) == []


def test_patcher_atomic_multi_block_apply(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())
    target = tmp_path / "src" / "multi.py"
    original = b"a = 1\nb = 2\nc = 3\n"
    _write_raw_bytes(target, original)

    # Block 1 matches, Block 2 fails -> nothing must be written
    failing_patch = (
        "<<<<<<< SEARCH\n"
        "a = 1\n"
        "=======\n"
        "a = 10\n"
        ">>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\n"
        "missing_line = 99\n"
        "=======\n"
        "missing_line = 100\n"
        ">>>>>>> REPLACE\n"
    )
    with pytest.raises(PatchApplyError, match="Block 2 failed"):
        apply_search_replace(ws, "src/multi.py", failing_patch)

    assert _read_raw_bytes(target) == original
    assert list((tmp_path / ".agent" / "history").iterdir()) == []

    # Both blocks match -> applied in order
    ok_patch = (
        "<<<<<<< SEARCH\n"
        "a = 1\n"
        "=======\n"
        "a = 10\n"
        ">>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\n"
        "c = 3\n"
        "=======\n"
        "c = 30\n"
        ">>>>>>> REPLACE\n"
    )
    res = apply_search_replace(ws, "src/multi.py", ok_patch)
    assert res.blocks_applied == 2
    assert _read_raw_bytes(target) == b"a = 10\nb = 2\nc = 30\n"


def test_patcher_preserves_crlf_and_lf_line_endings(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())

    crlf_file = tmp_path / "src" / "win_crlf.py"
    _write_raw_bytes(crlf_file, b"a = 1\r\nb = 2\r\nc = 3\r\n")

    lf_file = tmp_path / "src" / "unix_lf.py"
    _write_raw_bytes(lf_file, b"a = 1\nb = 2\nc = 3\n")

    patch = (
        "<<<<<<< SEARCH\n"
        "b = 2\n"
        "=======\n"
        "b = 20\n"
        "b_extra = 21\n"
        ">>>>>>> REPLACE\n"
    )

    res_crlf = apply_search_replace(ws, "src/win_crlf.py", patch)
    assert res_crlf.line_ending == "\r\n"
    crlf_bytes = _read_raw_bytes(crlf_file)
    assert crlf_bytes == b"a = 1\r\nb = 20\r\nb_extra = 21\r\nc = 3\r\n"

    res_lf = apply_search_replace(ws, "src/unix_lf.py", patch)
    assert res_lf.line_ending == "\n"
    lf_bytes = _read_raw_bytes(lf_file)
    assert lf_bytes == b"a = 1\nb = 20\nb_extra = 21\nc = 3\n"
    assert b"\r\n" not in lf_bytes

    # Whole-file overwrite also preserves CRLF and creates a snapshot
    write_whole_file(ws, "src/win_crlf.py", "x = 1\ny = 2\n")
    assert _read_raw_bytes(crlf_file) == b"x = 1\r\ny = 2\r\n"

    write_whole_file(ws, "src/unix_lf.py", "x = 1\r\ny = 2\r\n")
    assert _read_raw_bytes(lf_file) == b"x = 1\ny = 2\n"


def test_write_whole_file_from_fenced_response(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())

    res = write_whole_file(
        ws,
        "src/new_mod.py",
        "```python\ndef hello() -> str:\n    return 'world'\n```",
        from_fenced_response=True,
    )
    assert res.snapshot_path is None
    assert _read_raw_bytes(tmp_path / "src" / "new_mod.py") == b"def hello() -> str:\n    return 'world'\n"

    with pytest.raises(PatchFormatError):
        write_whole_file(ws, "src/bad.py", "no fences here", from_fenced_response=True)


def test_patcher_rejects_noop_patch_and_regeneration(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())
    _write_raw_bytes(tmp_path / "src" / "noop.py", b"x = 1\n")

    noop_patch = "<<<<<<< SEARCH\nx = 1\n=======\nx = 1\n>>>>>>> REPLACE\n"
    with pytest.raises(PatchNoOpError):
        apply_search_replace(ws, "src/noop.py", noop_patch)

    with pytest.raises(PatchNoOpError):
        write_whole_file(ws, "src/noop.py", "x = 1\n", reject_noop=True)


def test_validate_test_edit_guards() -> None:
    orig = (
        "import pytest\n"
        "def test_a():\n"
        "    assert 1 + 1 == 3\n"
        "def test_b():\n"
        "    with pytest.raises(ValueError):\n"
        "        int('bad')\n"
    )
    # Valid replacement keeping assertion count and non-trivial check
    valid = (
        "import pytest\n"
        "def test_a():\n"
        "    assert 1 + 1 == 2\n"
        "def test_b():\n"
        "    with pytest.raises(ValueError):\n"
        "        int('bad')\n"
    )
    validate_test_edit(orig, valid)

    # Rejects skip / xfail
    with pytest.raises(TestEditRejectedError, match="skip"):
        validate_test_edit(orig, valid.replace("def test_a():", "@pytest.mark.skip\ndef test_a():"))
    with pytest.raises(TestEditRejectedError, match="skip"):
        validate_test_edit(orig, valid.replace("def test_a():", "@pytest.mark.xfail\ndef test_a():"))
    with pytest.raises(TestEditRejectedError, match="skip"):
        validate_test_edit(orig, valid.replace("assert 1 + 1 == 2", "pytest.skip('x')\n    assert 1 + 1 == 2"))

    # Rejects deleting assertions
    with pytest.raises(TestEditRejectedError, match="no assertions|assertions decreased"):
        validate_test_edit(orig, orig.replace("assert 1 + 1 == 3", "pass"))

    # Rejects trivial pass assertions
    with pytest.raises(TestEditRejectedError, match="trivial"):
        validate_test_edit(orig, orig.replace("assert 1 + 1 == 3", "assert True"))
    with pytest.raises(TestEditRejectedError, match="trivial"):
        validate_test_edit(orig, orig.replace("assert 1 + 1 == 3", "assert 1 == 1"))


def test_future_import_ordering_preserved_after_patch_and_write(tmp_path: Path) -> None:
    import ast

    init_project(tmp_path, add_gitignore=False)
    ws = Workspace(tmp_path, LocalCodeConfig())

    broken_order = (
        '"""Module docstring."""\r\n'
        "import math\r\n"
        "from __future__ import annotations\r\n\r\n"
        "def area(r: float) -> float:\r\n"
        "    return math.pi * r * r\r\n"
    )
    fixed = ensure_future_imports_first(broken_order)
    assert fixed.index("from __future__ import annotations") < fixed.index("import math")
    assert fixed.index('"""Module docstring."""') < fixed.index("from __future__ import annotations")
    assert "\r\n" in fixed
    ast.parse(fixed)

    # Patch inserting an import above `from __future__ import annotations` must still keep __future__ first
    target = tmp_path / "src" / "fut.py"
    _write_raw_bytes(target, b"from __future__ import annotations\n\ndef f() -> float:\n    return time.monotonic()\n")
    patch = (
        "<<<<<<< SEARCH\n"
        "from __future__ import annotations\n"
        "=======\n"
        "import time\n"
        "from __future__ import annotations\n"
        ">>>>>>> REPLACE\n"
    )
    apply_search_replace(ws, "src/fut.py", patch)
    patched = target.read_text(encoding="utf-8")
    assert patched.index("from __future__ import annotations") < patched.index("import time")
    ast.parse(patched)


def test_merge_test_functions_rewrites_single_named_test() -> None:
    orig = (
        "import pytest\n"
        "from mod import calc\n\n"
        "def test_ok():\n"
        "    assert calc(1) == 2\n\n"
        "def test_bad():\n"
        "    assert calc(2) == 999\n"
    )
    rewritten_only = (
        "def test_bad():\n"
        "    assert calc(2) == 4\n"
    )
    merged = merge_test_functions(orig, rewritten_only)
    assert "def test_ok():" in merged
    assert "assert calc(1) == 2" in merged
    assert "assert calc(2) == 4" in merged
    assert "999" not in merged
    validate_test_edit(orig, merged)
