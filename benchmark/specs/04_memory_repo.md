# Module: In-memory repository
## Goal
Provide an in-memory key-value item repository with CRUD operations.
## Files
- create: src/bench/memory_repo.py
- tests: tests/test_memory_repo.py
## Allowed imports
- dataclasses, typing
## Interfaces
- class Record(id: str, name: str)
- class InMemoryRepo with save(record: Record) -> None, get(record_id: str) -> Record | None, delete(record_id: str) -> bool, list_all() -> list[Record]
## Depends on
- (none)
## Acceptance criteria
- save stores or updates a Record by id
- get returns None when id does not exist
- delete returns True if removed and False if missing
- list_all returns records sorted by id
## Examples
- repo.save(Record(id="b", name="two")); repo.save(Record(id="a", name="one")); repo.list_all() -> [Record("a", "one"), Record("b", "two")]
- repo.get("missing") -> None
- repo.delete("a") -> True
- repo.delete("a") -> False
