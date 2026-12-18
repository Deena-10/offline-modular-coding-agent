# Module: Retry backoff helper
## Goal
Execute a callable with bounded retries and exponential backoff using an injectable sleep function.
## Files
- create: src/bench/retry_backoff.py
- tests: tests/test_retry_backoff.py
## Allowed imports
- time, typing
## Interfaces
- def retry_call(fn: Callable[[], T], max_attempts: int = 3, base_delay: float = 0.1, sleep_fn: Callable[[float], None] | None = None) -> T
## Depends on
- (none)
## Acceptance criteria
- returns fn() result immediately on success without sleeping
- retries up to max_attempts times on Exception, sleeping base_delay * (2 ** attempt_index) between failed attempts (max_attempts - 1 sleeps when all fail)
- re-raises the final exception when all attempts fail
- raises ValueError if max_attempts < 1
## Examples
- retry_call(lambda: "ok", max_attempts=3, sleep_fn=delays.append) -> "ok", delays == []
- fn fails twice then returns 7 with max_attempts=3, base_delay=0.1 -> returns 7, delays == [0.1, 0.2]
- fn always raises RuntimeError with max_attempts=3, base_delay=0.1 -> raises RuntimeError, delays == [0.1, 0.2]
- retry_call(lambda: 1, max_attempts=0) -> raises ValueError
