# Module: Task Service
Language: javascript
## Goal
Mark a stored task as done via `TaskStore`.
## Files
- create: src/service.ts
- tests: tests/service.test.ts
## Allowed imports
- vitest
## Interfaces
- export function completeTask(store: TaskStore, id: string): Task
## Depends on
- 01_task
- 02_store
## Acceptance criteria
- Throws `Error` if `id` is not found in `store`.
- Updates the task with `done: true`, saves it back via `store.put(...)`, and returns the updated `Task`.
## Examples
- completeTask(store, "t1") -> { id: "t1", title: "...", done: true }
- completeTask(store, "missing") -> throws Error
- store.get("t1")?.done after completeTask -> true
