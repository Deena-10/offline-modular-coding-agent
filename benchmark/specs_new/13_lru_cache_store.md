# Module: LRU cache store
## Goal
Provide a fixed-capacity least-recently-used key-value cache.
## Files
- create: src/bench/lru_cache.py
- tests: tests/test_lru_cache.py
## Allowed imports
- collections, typing
## Interfaces
- class LRUCache(capacity: int)
- def get(key: str) -> Any | None
- def put(key: str, value: Any) -> None
- def size() -> int
## Depends on
- (none)
## Acceptance criteria
- capacity <= 0 raises ValueError
- get returns None when key is absent and refreshes recency when present
- put inserts or updates key and evicts the least recently used entry when exceeding capacity
- size returns the current number of stored keys
