# Module: Counter Component
Language: react
## Goal
Build a `Counter` React component that displays `Count: <n>` and increments on click.
## Files
- create: src/Counter.tsx
- tests: tests/Counter.test.tsx
## Allowed imports
- react
- vitest
- @testing-library/react
## Interfaces
- export function Counter(props: { initial?: number }): JSX.Element
## Depends on
- (none)
## Acceptance criteria
- Renders a `<button>` whose text is `Count: <n>`, starting at `initial` (default `0`).
- Clicking the button increments the count by 1.
## Examples
- render(<Counter />) -> button text "Count: 0"
- render(<Counter initial={5} />) -> button text "Count: 5"
- click button once from initial=5 -> button text "Count: 6"
