# Module: JSON file store
## Goal
Provide safe JSON file load with default fallback and atomic JSON write helpers.
## Files
- create: src/bench/json_file_store.py
- tests: tests/test_json_file_store.py
## Allowed imports
- json, pathlib, typing
## Interfaces
- def load_json_or_default(path: Path, default: Any) -> Any
- def write_json_atomic(path: Path, data: Any) -> Path
## Depends on
- (none)
## Acceptance criteria
- load_json_or_default returns default when path does not exist
- load_json_or_default raises ValueError on invalid JSON
- write_json_atomic creates parent directories, writes valid formatted JSON, and leaves no temporary files behind
## Examples
- load_json_or_default(tmp_path / "missing.json", {"ok": True}) -> {"ok": True}
- load_json_or_default(bad_json_path, {}) -> raises ValueError
- write_json_atomic(tmp_path / "sub" / "data.json", {"a": 1}) -> writes JSON so load_json_or_default returns {"a": 1} and directory contains only "data.json"
