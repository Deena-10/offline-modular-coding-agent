# Module: StatusBadge Component
Language: react
## Goal
Build a `StatusBadge` component using `clsx` to combine CSS class names cleanly.
## Files
- create: src/StatusBadge.tsx
- tests: tests/StatusBadge.test.tsx
## Allowed imports
- react
- clsx
- vitest
- @testing-library/react
## Interfaces
- export function StatusBadge(props: { label: string; active?: boolean }): JSX.Element
## Depends on
- (none)
## Acceptance criteria
- Uses `clsx("badge", active ? "badge-active" : "badge-idle")` for `className` on a `<span>` containing `{label}`.
## Examples
- render(<StatusBadge label="Live" active={true} />) -> span text "Live", className contains "badge" and "badge-active"
- render(<StatusBadge label="Paused" />) -> span text "Paused", className contains "badge" and "badge-idle"
- render(<StatusBadge label="Done" active={false} />) -> className does not contain "badge-active"
