# Module: Task Store
Language: javascript
## Goal
Provide an in-memory `TaskStore` for `Task` records keyed by `id`.
## Files
- create: src/store.ts
- tests: tests/store.test.ts
## Allowed imports
- vitest
## Interfaces
- export class TaskStore { add(task: Task): void; get(id: string): Task | undefined; put(task: Task): void; }
## Depends on
- 01_task
## Acceptance criteria
- `add` stores a task and throws an `Error` if `task.id` already exists.
- `get` returns the stored `Task` or `undefined` if missing.
- `put` inserts or updates a task by `task.id`.
## Examples
- store.add(createTask("t1", "A")) -> store.get("t1")?.title === "A"
- store.add(createTask("t1", "B")) -> throws Error
- store.get("missing") -> undefined
