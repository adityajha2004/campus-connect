"""Durable outbox batch processor for worker execution."""
from __future__ import annotations

from typing import Any, Dict

import psycopg

from app.services.events import dispatch_outbox_batch


def process_outbox_cycle(conn: psycopg.Connection[Any], *, batch_size: int = 50) -> Dict[str, int]:
    dispatched = dispatch_outbox_batch(conn, batch_size=batch_size)
    return {"dispatchedEvents": dispatched}
