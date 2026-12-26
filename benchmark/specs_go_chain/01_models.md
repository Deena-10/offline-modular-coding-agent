# Module: Task Model
Language: go
## Goal
Define a validated `Task` struct and constructor in package `models`.
## Files
- create: pkg/models/task.go
- tests: pkg/models/task_test.go
## Allowed imports
- errors
- strings
## Interfaces
- type Task struct { ID string; Title string; Done bool }
- func NewTask(id string, title string) (Task, error)
## Depends on
- (none)
## Acceptance criteria
- Trims `id` and `title`; returns an error if either is empty.
- Sets `Done` to `false` initially.
## Examples
- NewTask("t1", " Write tests ") -> Task{ID:"t1", Title:"Write tests", Done:false}, nil
- NewTask("", "Title") -> Task{}, error
- NewTask("t1", "   ") -> Task{}, error
