# Module: Retry backoff helper
## Goal
Execute a callable with bounded retries and exponential backoff using an injectable sleep function.
## Files
- create: src/bench/retry_backoff.py
- tests: tests/test_retry_backoff.py
## Allowed imports
- typing
## Interfaces
- def retry_call(fn: Callable[[], T], max_attempts: int = 3, base_delay: float = 0.1, sleep_fn: Callable[[float], None] | None = None) -> T
## Depends on
- (none)
## Acceptance criteria
- returns fn() result immediately on success without sleeping
- retries up to max_attempts times on Exception, sleeping base_delay * (2 ** attempt_index) between failures
- re-raises the final exception when all attempts fail
- raises ValueError if max_attempts < 1
