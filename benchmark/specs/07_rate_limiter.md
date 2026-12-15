# Module: Rate limiter
## Goal
Implement a fixed-window rate limiter with an injectable clock function.
## Files
- create: src/bench/rate_limiter.py
- tests: tests/test_rate_limiter.py
## Allowed imports
- collections, time, typing
## Interfaces
- class RateLimiter(max_calls: int, window_seconds: float, clock: Callable[[], float] = time.monotonic)
- def allow(key: str) -> bool
- def remaining(key: str) -> int
## Depends on
- (none)
## Acceptance criteria
- allow permits up to max_calls within window_seconds and returns False once limit is reached
- once clock advances past window_seconds, expired timestamps are evicted and allow returns True again
- remaining returns count of calls left in the current window (minimum 0)
- ValueError is raised if max_calls <= 0 or window_seconds <= 0
