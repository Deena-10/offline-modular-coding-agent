# Module: Task Service
Language: go
## Goal
Mark a stored task as done and persist the updated state.
## Files
- create: pkg/service/service.go
- tests: pkg/service/service_test.go
## Allowed imports
- errors
- example.com/bench/pkg/models
- example.com/bench/pkg/store
## Interfaces
- func CompleteTask(s *store.Store, id string) (models.Task, error)
## Depends on
- 01_models
- 02_store
## Acceptance criteria
- Looks up `id` in `s`; returns an error if `s == nil` or task is not found.
- Sets `Done = true` on the returned `models.Task`.
## Examples
- CompleteTask(s, "t1") when present -> Task{ID:"t1", ..., Done:true}, nil
- CompleteTask(s, "missing") -> Task{}, error
- CompleteTask(nil, "t1") -> Task{}, error
