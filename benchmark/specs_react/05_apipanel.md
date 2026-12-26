# Module: HealthStatus Component
Language: react
## Goal
Build a `HealthStatus` component that calls an injected async `checkHealth()` fetcher on button click (no real network).
## Files
- create: src/HealthStatus.tsx
- tests: tests/HealthStatus.test.tsx
## Allowed imports
- react
- vitest
- @testing-library/react
## Interfaces
- export function HealthStatus(props: { checkHealth: () => Promise<{ ok: boolean }> }): JSX.Element
## Depends on
- (none)
## Acceptance criteria
- Initially renders status text `"Idle"` and a `<button>Check</button>`.
- Clicking `Check` awaits `checkHealth()`; if `{ ok: true }` renders `"Healthy"`, if `{ ok: false }` or rejected renders `"Unhealthy"`.
## Examples
- initial render -> text "Idle"
- click Check with checkHealth resolving { ok: true } -> text "Healthy"
- click Check with checkHealth resolving { ok: false } -> text "Unhealthy"
