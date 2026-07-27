from __future__ import annotations

import signal
import threading

from src.infrastructure.logging import setup_logging
from src.schedulers.jobs import register_default_jobs
from src.services.data_sync.scheduler_service import start_scheduler, stop_scheduler


def main() -> None:
    setup_logging()
    stopped = threading.Event()

    def _request_stop(_signum: int, _frame: object) -> None:
        stopped.set()

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    register_default_jobs()
    start_scheduler()
    try:
        stopped.wait()
    finally:
        stop_scheduler()


if __name__ == "__main__":
    main()
