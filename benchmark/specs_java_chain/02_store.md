# Module: Task Store
Language: java
## Goal
Provide an in-memory `TaskStore` for `Task` objects keyed by `id`.
## Files
- create: src/main/java/com/bench/TaskStore.java
- tests: src/test/java/com/bench/TaskStoreTest.java
## Allowed imports
- java.util.*
- com.bench.Task
## Interfaces
- public void add(Task task)
- public Optional<Task> get(String id)
- public void put(Task task)
## Depends on
- 01_task
## Acceptance criteria
- `add` stores `task` and throws `IllegalArgumentException` if `task == null` or `id` already exists.
- `get` returns `Optional.of(task)` if present else `Optional.empty()`.
- `put` inserts or overwrites by `task.getId()`.
## Examples
- store.add(Task.create("t1", "A")) -> store.get("t1").isPresent() == true
- store.add(Task.create("t1", "B")) -> throws IllegalArgumentException
- store.get("missing").isEmpty() -> true
