# Module: Task model
## Goal
Provide a Task dataclass with status and priority validation.
## Files
- create: src/bench/task_model.py
- tests: tests/test_task_model.py
## Allowed imports
- dataclasses, enum, typing
## Interfaces
- class TaskStatus(str, Enum) with PENDING = "pending", DONE = "done"
- class Task(id: str, title: str, priority: int = 3, status: TaskStatus = TaskStatus.PENDING)
## Depends on
- (none)
## Acceptance criteria
- Task raises ValueError if title is empty or whitespace-only
- Task raises ValueError if priority is outside 1..5
- Task defaults status to TaskStatus.PENDING and priority to 3
