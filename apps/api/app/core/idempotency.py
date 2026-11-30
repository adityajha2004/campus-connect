"""
Actor-scoped, operation-scoped, and resource-scoped PostgreSQL idempotency helper.
Isolates keys across actors, operations, and resources, and rejects conflicting payloads.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb


def canonical_request_hash(payload: Any) -> str:
    serialized = json.dumps(payload or {}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass
class IdempotencyGuard:
    record_id: Optional[str]
    replay_body: Optional[Dict[str, Any]] = None
    replay_status: int = 200


def begin_idempotency(
    conn: psycopg.Connection[Any],
    *,
    actor_id: str,
    operation: str,
    resource_id: str,
    key: str,
    payload: Any,
) -> IdempotencyGuard:
    req_hash = canonical_request_hash(payload)
    inserted = conn.execute(
        """
        INSERT INTO idempotency_keys
          (key, actor_id, operation, resource_id, request_hash, status, response_status, response_body)
        VALUES (%s, %s, %s, %s, %s, 'IN_PROGRESS', 200, '{}'::jsonb)
        ON CONFLICT (actor_id, operation, resource_id, key) DO NOTHING
        RETURNING id
        """,
        (key, actor_id, operation, resource_id, req_hash),
    ).fetchone()

    if inserted:
        return IdempotencyGuard(record_id=str(inserted["id"]))

    existing = conn.execute(
        """
        SELECT id, request_hash, status, response_status, response_body
        FROM idempotency_keys
        WHERE actor_id = %s AND operation = %s AND resource_id = %s AND key = %s
        FOR UPDATE
        """,
        (actor_id, operation, resource_id, key),
    ).fetchone()

    if not existing:
        raise HTTPException(status_code=409, detail="Idempotency state conflict; please retry")

    if existing["request_hash"] != req_hash:
        raise HTTPException(
            status_code=409,
            detail="Idempotency key was already used with a different request payload",
        )

    if existing["status"] == "COMPLETED":
        body = dict(existing["response_body"]) if isinstance(existing["response_body"], dict) else existing["response_body"]
        if isinstance(body, dict):
            body = {**body, "idempotentReplay": True}
        return IdempotencyGuard(
            record_id=None,
            replay_body=body,
            replay_status=int(existing["response_status"]),
        )

    raise HTTPException(status_code=409, detail="Concurrent request with same idempotency key in progress")


def complete_idempotency(
    conn: psycopg.Connection[Any],
    guard: IdempotencyGuard,
    response_body: Dict[str, Any],
    response_status: int = 200,
) -> None:
    if not guard.record_id:
        return
    conn.execute(
        """
        UPDATE idempotency_keys
        SET status = 'COMPLETED',
            response_status = %s,
            response_body = %s,
            updated_at = NOW()
        WHERE id = %s
        """,
        (response_status, Jsonb(response_body), guard.record_id),
    )
