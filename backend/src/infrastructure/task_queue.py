from __future__ import annotations

from typing import Any

from src.config.settings import settings
from src.infrastructure.cache import RedisClientBudget, new_bounded_redis_client


_BROKER_CONFIGURED = False


def configure_dramatiq_broker() -> Any:
    global _BROKER_CONFIGURED
    try:
        import dramatiq
        from dramatiq.brokers.redis import RedisBroker
    except ImportError as exc:  # pragma: no cover - exercised only without infra extra
        raise RuntimeError("Dramatiq support requires installing the infra extra") from exc

    if not _BROKER_CONFIGURED:
        client = new_bounded_redis_client(
            settings.dramatiq_broker_url,
            budget=RedisClientBudget(
                connect_timeout_seconds=settings.broker_redis_connect_timeout_seconds,
                read_timeout_seconds=settings.broker_redis_read_timeout_seconds,
                pool_wait_timeout_seconds=settings.broker_redis_pool_wait_timeout_seconds,
                total_timeout_seconds=settings.broker_redis_total_timeout_seconds,
                max_retries=settings.broker_redis_max_retries,
            ),
            decode_responses=False,
        )
        broker = RedisBroker(client=client)
        dramatiq.set_broker(broker)
        _BROKER_CONFIGURED = True
    return dramatiq.get_broker()


def enqueue_task_run(task_id: int, *, delay_ms: int = 0) -> dict[str, Any]:
    configure_dramatiq_broker()
    from src.services.data_sync.task_run_service import get_task_run
    from src.workers.tasks import task_actor_for_queue

    task = get_task_run(int(task_id))
    if task is None:
        raise ValueError(f"task_run {int(task_id)} not found")
    actor = task_actor_for_queue(str(task.get("queue_name") or "default"))

    if delay_ms > 0:
        message = actor.send_with_options(args=(int(task_id),), delay=delay_ms)
    else:
        message = actor.send(int(task_id))
    return {
        "task_id": int(task_id),
        "message_id": message.message_id,
        "queue_name": message.queue_name,
        "delay_ms": int(delay_ms),
    }
