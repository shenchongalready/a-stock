"""Single task-handler registry (CONSOLIDATE-001 P2).

Handlers self-register via the ``@register_task("<type>")`` decorator at their
def site. This replaces the former hand-maintained ``TASK_HANDLERS`` dict in
``data_sync/task_handlers.py``, the empty placeholder dict in ``data_plans`` and
the ``_data_plans.TASK_HANDLERS = TASK_HANDLERS`` mutual assignment — there is now
one dict (``_REGISTRY``) and every module that defines handlers populates it as it
imports.
"""
from __future__ import annotations

from typing import Any, Callable

TaskHandler = Callable[[int, dict[str, Any]], dict[str, Any]]

# The single source of truth: task_type -> handler. Populated by ``register_task``
# decorators when the task_handler_parts.* modules import.
_REGISTRY: dict[str, TaskHandler] = {}


def register_task(task_type: str) -> Callable[[TaskHandler], TaskHandler]:
    """Decorator: register ``fn`` as the handler for ``task_type`` (identity passthrough)."""

    def _decorator(fn: TaskHandler) -> TaskHandler:
        if task_type in _REGISTRY:
            raise ValueError(f"duplicate task handler registration: {task_type!r}")
        _REGISTRY[task_type] = fn
        return fn

    return _decorator


def get_task_handler(task_type: str) -> TaskHandler | None:
    return _REGISTRY.get(task_type)


def known_task_types() -> list[str]:
    return sorted(_REGISTRY)
