"""Audit logging service backed by PostgreSQL `audit_logs`."""
from __future__ import annotations

from typing import Any, Dict, Optional

import psycopg
from psycopg.types.json import Jsonb


def record_audit_log(
    conn: psycopg.Connection[Any],
    *,
    actor_id: Optional[str],
    action: str,
    entity_type: str,
    entity_id: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, metadata)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (actor_id, action, entity_type, str(entity_id), Jsonb(metadata or {})),
    )
