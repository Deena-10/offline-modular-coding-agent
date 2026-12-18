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
## Examples
- cache = LRUCache(2); cache.put("a", 1); cache.put("b", 2); cache.get("a") -> 1; cache.put("c", 3); cache.get("b") -> None
- cache.size() -> 2
- LRUCache(0) -> raises ValueError
