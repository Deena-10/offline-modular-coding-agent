# Module: Task Model
Language: java
## Goal
Define a validated `Task` value class in `com.bench`.
## Files
- create: src/main/java/com/bench/Task.java
- tests: src/test/java/com/bench/TaskTest.java
## Allowed imports
- java.util.*
## Interfaces
- public Task(String id, String title, boolean done)
- public static Task create(String id, String title)
- public String getId()
- public String getTitle()
- public boolean isDone()
- public Task markDone()
## Depends on
- (none)
## Acceptance criteria
- `create` trims `id` and `title` and throws `IllegalArgumentException` if either is null or blank, setting `done` to `false`.
- `markDone()` returns a `Task` with `done = true` and the same `id` and `title`.
## Examples
- Task.create("t1", " Write tests ") -> id="t1", title="Write tests", done=false
- Task.create("", "Title") -> throws IllegalArgumentException
- Task.create("t1", "   ") -> throws IllegalArgumentException
