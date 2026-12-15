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
