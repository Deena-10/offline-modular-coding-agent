# Module: ToggleSwitch Component
Language: react
## Goal
Build a `ToggleSwitch` button component with `aria-pressed` and `ON`/`OFF` label.
## Files
- create: src/ToggleSwitch.tsx
- tests: tests/ToggleSwitch.test.tsx
## Allowed imports
- react
- vitest
- @testing-library/react
## Interfaces
- export function ToggleSwitch(props: { defaultOn?: boolean }): JSX.Element
## Depends on
- (none)
## Acceptance criteria
- Renders a `<button>` with `aria-pressed="true"` / `"false"` and text `"ON"` when active or `"OFF"` when inactive (default `false`).
- Clicking toggles the state and `aria-pressed`.
## Examples
- render(<ToggleSwitch />) -> text "OFF", aria-pressed "false"
- click button -> text "ON", aria-pressed "true"
- render(<ToggleSwitch defaultOn={true} />) -> text "ON", aria-pressed "true"
