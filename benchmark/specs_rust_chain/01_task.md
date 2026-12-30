# Module: Task Model
Language: rust
## Goal
Define a `Task` struct and `create_task` constructor in `src/lib.rs`.
## Files
- create: src/lib.rs
- tests: tests/task_test.rs
## Allowed imports
- std
## Interfaces
- #[derive(Debug, Clone, PartialEq, Eq)] pub struct Task { pub id: String, pub title: String, pub done: bool }
- pub fn create_task(id: &str, title: &str) -> Result<Task, String>
## Depends on
- (none)
## Acceptance criteria
- Trims `id` and `title`; returns `Err(...)` if either is empty after trimming.
- Returns `Ok(Task { id, title, done: false })`.
## Examples
- create_task("t1", " Write tests ") -> Ok(Task { id: "t1".into(), title: "Write tests".into(), done: false })
- create_task("", "Title") -> Err(...)
- create_task("t1", "   ") -> Err(...)
