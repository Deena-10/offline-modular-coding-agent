# Module: Task Store
Language: rust
## Goal
Add an in-memory `TaskStore` in `src/store.rs` and expose `pub mod store;` from `src/lib.rs`.
## Files
- create: src/store.rs
- edit: src/lib.rs
- tests: tests/store_test.rs
## Allowed imports
- std
## Interfaces
- pub struct TaskStore
- impl TaskStore { pub fn new() -> Self; pub fn add(&mut self, task: crate::Task) -> Result<(), String>; pub fn get(&self, id: &str) -> Option<&crate::Task>; pub fn get_mut(&mut self, id: &str) -> Option<&mut crate::Task>; }
## Depends on
- 01_task
## Acceptance criteria
- `add` inserts `task` or returns `Err(...)` if `task.id` already exists.
- `get` and `get_mut` return `Some(...)` when present or `None` when missing.
## Examples
- store.add(create_task("t1", "A").unwrap()) -> Ok(())
- store.add(create_task("t1", "B").unwrap()) -> Err(...)
- store.get("t1").is_some() -> true
- store.get("missing").is_none() -> true
