# Module: Task Store
Language: go
## Goal
Provide an in-memory store for `models.Task` values keyed by task ID.
## Files
- create: pkg/store/store.go
- tests: pkg/store/store_test.go
## Allowed imports
- errors
- example.com/bench/pkg/models
## Interfaces
- type Store struct
- func NewStore() *Store
- func (s *Store) Add(t models.Task) error
- func (s *Store) Get(id string) (models.Task, bool)
## Depends on
- 01_models
## Acceptance criteria
- `Add` stores a task and returns an error if a task with the same `ID` already exists.
- `Get` returns the stored task and `true`, or zero `Task` and `false` if missing.
## Examples
- Add(Task{ID:"t1", Title:"A"}) -> nil
- Add(Task{ID:"t1", Title:"B"}) -> error
- Get("t1") -> Task{ID:"t1", Title:"A"}, true
- Get("missing") -> Task{}, false
