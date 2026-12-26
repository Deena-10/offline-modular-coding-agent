# Module: TodoList Component
Language: react
## Goal
Render a list of `TodoItem` rows using `TodoRow` and allow toggling items in state.
## Files
- create: src/TodoList.tsx
- tests: tests/TodoList.test.tsx
## Allowed imports
- react
- vitest
- @testing-library/react
## Interfaces
- export function TodoList(props: { initialItems: TodoItem[] }): JSX.Element
## Depends on
- 01_todo_model
- 02_todo_row
## Acceptance criteria
- Renders `<ul>` with one `TodoRow` per item; clicking `Toggle` flips that item's `done` state.
## Examples
- initialItems=[createTodo("1","A")] -> shows "A" and "open"
- click Toggle on "1" -> shows "done"
- click Toggle again -> shows "open"
