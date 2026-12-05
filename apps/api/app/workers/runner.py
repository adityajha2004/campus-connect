"""
Durable background worker for reservation expiry, completion auto-confirmation,
transactional-outbox dispatch, Expo push delivery and periodic housekeeping.

Run standalone:   python -m app.workers.runner
Or embedded:      RUN_EMBEDDED_WORKER=true (inside the API process, for single-service hosting)

Every unit of work claims rows with FOR UPDATE SKIP LOCKED, so any number of workers
(standalone and/or embedded) can run concurrently without double-processing.
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Dict, Optional

from app.config import settings
from app.database import db
from app.database.migrations import init_db
from app.services.push import dispatch_push_batch
from app.workers.expiry import expire_overdue_reservations_and_tasks
from app.workers.housekeeping import run_housekeeping
from app.workers.outbox import process_outbox_cycle

logger = logging.getLogger("campusconnect.worker")
_STOP_EVENT = threading.Event()
_EMBEDDED_THREAD: Optional[threading.Thread] = None
_last_housekeeping = 0.0


def _handle_signal(signum: int, _frame: object) -> None:
    logger.info("Worker received signal %s; initiating graceful shutdown.", signum)
    _STOP_EVENT.set()


def run_once() -> Dict[str, int]:
    """Execute one bounded expiry + outbox + push cycle (each step in its own transaction)."""
    global _last_housekeeping
    stats: Dict[str, int] = {}
    stats.update(
        db.run_in_transaction(
            lambda conn: expire_overdue_reservations_and_tasks(conn, batch_size=settings.WORKER_BATCH_SIZE)
        )
    )
    stats.update(db.run_in_transaction(lambda conn: process_outbox_cycle(conn, batch_size=settings.WORKER_BATCH_SIZE)))
    stats.update(db.run_in_transaction(lambda conn: dispatch_push_batch(conn, batch_size=settings.WORKER_BATCH_SIZE)))

    now = time.monotonic()
    if now - _last_housekeeping >= settings.HOUSEKEEPING_INTERVAL_SEC:
        _last_housekeeping = now
        stats.update(db.run_in_transaction(run_housekeeping))
    return stats


def _loop(heartbeat_file: str = "") -> None:
    logger.info("CampusConnect background worker loop started (interval=%.1fs)", settings.WORKER_POLL_INTERVAL_SEC)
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


def start_embedded_worker() -> None:
    """Start the worker loop on a daemon thread inside the API process."""
    global _EMBEDDED_THREAD
    if _EMBEDDED_THREAD and _EMBEDDED_THREAD.is_alive():
        return
    _STOP_EVENT.clear()
    _EMBEDDED_THREAD = threading.Thread(target=_loop, name="embedded-worker", daemon=True)
    _EMBEDDED_THREAD.start()


def stop_embedded_worker() -> None:
    global _EMBEDDED_THREAD
    _STOP_EVENT.set()
    if _EMBEDDED_THREAD and _EMBEDDED_THREAD.is_alive():
        _EMBEDDED_THREAD.join(timeout=5.0)
    _EMBEDDED_THREAD = None


def main() -> None:
    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    settings.validate_runtime_settings()
    if settings.RUN_MIGRATIONS_ON_STARTUP:
        init_db()
    try:
        _loop(os.getenv("WORKER_HEARTBEAT_FILE", ""))
    finally:
        db.close_pool()
        logger.info("CampusConnect background worker shut down cleanly.")


if __name__ == "__main__":
    main()
    sys.exit(0)
