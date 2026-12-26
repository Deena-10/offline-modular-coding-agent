# Module: Rate Limiter
Language: go
## Goal
Implement a fixed-window in-memory rate limiter with an injected clock function for deterministic testing.
## Files
- create: pkg/ratelimit/ratelimit.go
- tests: pkg/ratelimit/ratelimit_test.go
## Allowed imports
- time
## Interfaces
- type Limiter struct
- func NewLimiter(limit int, window time.Duration, now func() time.Time) *Limiter
- func (l *Limiter) Allow() bool
## Depends on
- (none)
## Acceptance criteria
- Allows up to `limit` calls within the current `window` starting from the first call's timestamp.
- Returns `false` once `limit` is reached until `now()` advances by at least `window`, at which point the window resets.
## Examples
- limit=2, window=10s: 1st Allow() at t=0 -> true
- 2nd Allow() at t=2s -> true
- 3rd Allow() at t=5s -> false
- 4th Allow() at t=10s -> true
