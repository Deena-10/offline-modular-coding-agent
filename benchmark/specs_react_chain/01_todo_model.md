# Module: Item Types
Language: react
## Goal
Define `TodoItem` interface and `createTodo(id, text)` helper.
## Files
- create: src/todoModel.ts
- tests: tests/todoModel.test.tsx
## Allowed imports
- vitest
## Interfaces
- export interface TodoItem { id: string; text: string; done: boolean }
- export function createTodo(id: string, text: string): TodoItem
## Depends on
- (none)
## Acceptance criteria
- Trims `id` and `text`; throws `Error` if either is empty.
- Returns `{ id, text, done: false }`.
## Examples
- createTodo("1", " Buy milk ") -> { id: "1", text: "Buy milk", done: false }
- createTodo("", "x") -> throws Error
- createTodo("1", "  ") -> throws Error
