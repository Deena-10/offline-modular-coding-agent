# Module: Rate Limiter
Language: rust
## Goal
Implement a fixed-window in-memory `RateLimiter` using explicit millisecond timestamps passed to `allow(now_ms)`.
## Files
- create: src/lib.rs
- tests: tests/ratelimit_test.rs
## Allowed imports
- std
## Interfaces
- pub struct RateLimiter
- impl RateLimiter { pub fn new(limit: usize, window_ms: u64) -> Self; pub fn allow(&mut self, now_ms: u64) -> bool; }
## Depends on
- (none)
## Acceptance criteria
- Allows up to `limit` calls within `window_ms` starting from the first call's timestamp.
- Returns `false` once `limit` is reached until `now_ms - window_start >= window_ms`, at which point the window resets.
## Examples
- limit=2, window_ms=1000: allow(0) -> true
- allow(200) -> true
- allow(500) -> false
- allow(1000) -> true
