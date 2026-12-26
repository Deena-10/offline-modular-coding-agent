# Module: Rate Limiter
Language: javascript
## Goal
Implement a fixed-window in-memory rate limiter with an injected millisecond clock function.
## Files
- create: src/ratelimit.ts
- tests: tests/ratelimit.test.ts
## Allowed imports
- vitest
## Interfaces
- export class RateLimiter { constructor(limit: number, windowMs: number, nowMs: () => number); allow(): boolean; }
## Depends on
- (none)
## Acceptance criteria
- Allows up to `limit` calls within `windowMs` from the start of the active window.
- Returns `false` once `limit` is reached until `nowMs() - windowStart >= windowMs`, at which point the window resets.
## Examples
- limit=2, windowMs=1000: 1st allow() at t=0 -> true
- 2nd allow() at t=200 -> true
- 3rd allow() at t=500 -> false
- 4th allow() at t=1000 -> true
