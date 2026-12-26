# Module: Rate Limiter
Language: java
## Goal
Implement a fixed-window in-memory rate limiter using an injected `LongSupplier` clock in milliseconds.
## Files
- create: src/main/java/com/bench/RateLimiter.java
- tests: src/test/java/com/bench/RateLimiterTest.java
## Allowed imports
- java.util.function.LongSupplier
## Interfaces
- public RateLimiter(int limit, long windowMs, LongSupplier clockMs)
- public boolean allow()
## Depends on
- (none)
## Acceptance criteria
- Allows up to `limit` calls within `windowMs` from the start of the current window.
- Returns `false` once `limit` is reached until `clockMs.getAsLong() - windowStart >= windowMs`, at which point the window resets.
## Examples
- limit=2, windowMs=1000: 1st allow() at t=0 -> true
- 2nd allow() at t=200 -> true
- 3rd allow() at t=500 -> false
- 4th allow() at t=1000 -> true
