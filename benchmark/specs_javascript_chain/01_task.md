# Module: Task Model
Language: javascript
## Goal
Define a validated `Task` interface and `createTask` factory function.
## Files
- create: src/task.ts
- tests: tests/task.test.ts
## Allowed imports
- vitest
## Interfaces
- export interface Task { id: string; title: string; done: boolean }
- export function createTask(id: string, title: string): Task
## Depends on
- (none)
## Acceptance criteria
- Trims `id` and `title`; throws an `Error` if either is empty after trimming.
- Returns `{ id, title, done: false }`.
## Examples
- createTask("t1", " Write tests ") -> { id: "t1", title: "Write tests", done: false }
- createTask("", "Title") -> throws Error
- createTask("t1", "   ") -> throws Error
