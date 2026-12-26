# Module: TodoRow Component
Language: react
## Goal
Render a single `TodoItem` row with a toggle button calling `onToggle(item.id)`.
## Files
- create: src/TodoRow.tsx
- tests: tests/TodoRow.test.tsx
## Allowed imports
- react
- vitest
- @testing-library/react
## Interfaces
- export function TodoRow(props: { item: TodoItem; onToggle: (id: string) => void }): JSX.Element
## Depends on
- 01_todo_model
## Acceptance criteria
- Renders `<li>` showing `{item.text}` and `"done"` when `item.done` is true or `"open"` when false, plus a button `Toggle` that invokes `onToggle(item.id)`.
## Examples
- render open item -> contains item.text and "open"
- render done item -> contains item.text and "done"
- click Toggle -> calls onToggle with item.id
