# Module: Task Service
Language: java
## Goal
Mark a stored task as done via `TaskStore`.
## Files
- create: src/main/java/com/bench/TaskService.java
- tests: src/test/java/com/bench/TaskServiceTest.java
## Allowed imports
- java.util.*
- com.bench.Task
- com.bench.TaskStore
## Interfaces
- public static Task completeTask(TaskStore store, String id)
## Depends on
- 01_task
- 02_store
## Acceptance criteria
- Throws `IllegalArgumentException` if `store == null` or `id` is not found in `store`.
- Calls `markDone()`, updates `store.put(updated)`, and returns the updated `Task` with `isDone() == true`.
## Examples
- TaskService.completeTask(store, "t1") -> updated.isDone() == true
- TaskService.completeTask(store, "missing") -> throws IllegalArgumentException
- TaskService.completeTask(null, "t1") -> throws IllegalArgumentException
