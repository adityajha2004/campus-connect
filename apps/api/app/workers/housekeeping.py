"""Periodic retention cleanup for append-heavy operational tables (never touches the ledger)."""
from __future__ import annotations

from typing import Any, Dict

import psycopg

from app.config import settings


def run_housekeeping(conn: psycopg.Connection[Any]) -> Dict[str, int]:
    retention = f"{max(1, settings.OUTBOX_RETENTION_DAYS)} days"
    deleted: Dict[str, int] = {}

    deleted["outboxPruned"] = conn.execute(
        "DELETE FROM event_outbox WHERE status = 'PUBLISHED' AND created_at < NOW() - %s::interval",
        (retention,),
    ).rowcount
    deleted["revokedTokensPruned"] = conn.execute("DELETE FROM revoked_tokens WHERE expires_at < NOW()").rowcount
    deleted["refreshTokensPruned"] = conn.execute(
        "DELETE FROM refresh_tokens WHERE expires_at < NOW() - INTERVAL '1 day'"
    ).rowcount
    deleted["resetTokensPruned"] = conn.execute(
        "DELETE FROM password_reset_tokens WHERE expires_at < NOW() - INTERVAL '1 day'"
    ).rowcount
    deleted["verificationCodesPruned"] = conn.execute(
        "DELETE FROM email_verification_codes WHERE expires_at < NOW() - INTERVAL '1 day'"
    ).rowcount
    deleted["idempotencyKeysPruned"] = conn.execute(
        "DELETE FROM idempotency_keys WHERE status = 'COMPLETED' AND created_at < NOW() - %s::interval",
        (retention,),
    ).rowcount
    deleted["presencePruned"] = conn.execute(
        "DELETE FROM user_presence WHERE expires_at < NOW() - INTERVAL '1 day'"
    ).rowcount
    return deleted
