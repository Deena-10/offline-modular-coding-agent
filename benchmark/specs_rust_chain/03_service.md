# Module: Task Service
Language: rust
## Goal
Add `complete_task` in `src/service.rs` and expose `pub mod service;` from `src/lib.rs`.
## Files
- create: src/service.rs
- edit: src/lib.rs
- tests: tests/service_test.rs
## Allowed imports
- std
## Interfaces
- pub fn complete_task(store: &mut crate::store::TaskStore, id: &str) -> Result<crate::Task, String>
## Depends on
- 01_task
- 02_store
## Acceptance criteria
- Finds `id` in `store` via `get_mut`, sets `done = true`, and returns `Ok(task.clone())`; returns `Err(...)` if not found.
## Examples
- complete_task(&mut store, "t1") -> Ok(task) with task.done == true
- complete_task(&mut store, "missing") -> Err(...)
- store.get("t1").unwrap().done after complete_task -> true
