from __future__ import annotations


class TaskConcurrencyConflict(RuntimeError):
    def __init__(self, *, task_type: str, existing_task_id: int | None) -> None:
        self.task_type = task_type
        self.existing_task_id = existing_task_id
        suffix = f" existing_task_id={existing_task_id}" if existing_task_id is not None else ""
        super().__init__(f"task already running with different parameters: {task_type}{suffix}")
