"""
Standalone durable background worker runner for reservation expiration & transactional outbox.
Supports graceful SIGTERM/SIGINT shutdown, restart recovery, and bounded batches.
Usage: python -m app.workers.runner
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from datetime import datetime, timezone

from app.config import settings
from app.database import db
from app.database.migrations import init_db
from app.workers.expiry import expire_overdue_reservations_and_tasks
from app.workers.outbox import process_outbox_cycle

logger = logging.getLogger("campusconnect.worker")
_STOP_EVENT = threading.Event()


def _handle_signal(signum: int, _frame: object) -> None:
    logger.info("Worker received signal %s; initiating graceful shutdown.", signum)
    _STOP_EVENT.set()


def run_once() -> dict[str, int]:
    """Execute one bounded expiry + outbox cycle atomically."""
    expiry_res = db.run_in_transaction(
        lambda conn: expire_overdue_reservations_and_tasks(conn, batch_size=settings.WORKER_BATCH_SIZE)
    )
    outbox_res = db.run_in_transaction(
        lambda conn: process_outbox_cycle(conn, batch_size=settings.WORKER_BATCH_SIZE)
    )
    return {**expiry_res, **outbox_res}


def main() -> None:
    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    init_db()
    heartbeat_file = os.getenv("WORKER_HEARTBEAT_FILE", "")
    logger.info("CampusConnect background worker started (interval=%.1fs)", settings.WORKER_POLL_INTERVAL_SEC)

    try:
        while not _STOP_EVENT.is_set():
            try:
                stats = run_once()
                if any(stats.values()):
                    logger.info("Worker cycle completed: %s", stats)
                if heartbeat_file:
                    with open(heartbeat_file, "w", encoding="utf-8") as fh:
                        fh.write(datetime.now(timezone.utc).isoformat())
            except Exception as exc:
                logger.exception("Worker cycle error (recovering on next tick): %s", exc)
            _STOP_EVENT.wait(settings.WORKER_POLL_INTERVAL_SEC)
    finally:
        db.close_pool()
        logger.info("CampusConnect background worker shut down cleanly.")


if __name__ == "__main__":
    main()
    sys.exit(0)
