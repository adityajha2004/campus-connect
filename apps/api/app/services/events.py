"""
Transactional Outbox, PostgreSQL LISTEN/NOTIFY Realtime Event Pipeline, and Persistent Notifications.
Events are ONLY persisted inside authoritative transactions and ONLY delivered post-commit.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Dict, List, Optional, Sequence

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import settings
from app.database import db
from app.services.push import should_queue_push

logger = logging.getLogger("campusconnect.events")

SSE_QUEUES: Dict[str, List[asyncio.Queue[Dict[str, Any]]]] = {}
SSE_LOCK = threading.Lock()
SSE_LOOP: Optional[asyncio.AbstractEventLoop] = None
_LISTENER_STOP = threading.Event()
_LISTENER_THREAD: Optional[threading.Thread] = None


def set_sse_loop(loop: Optional[asyncio.AbstractEventLoop]) -> None:
    global SSE_LOOP
    SSE_LOOP = loop


def register_sse_queue(user_id: str, q: asyncio.Queue[Dict[str, Any]]) -> None:
    with SSE_LOCK:
        SSE_QUEUES.setdefault(user_id, []).append(q)


def unregister_sse_queue(user_id: str, q: asyncio.Queue[Dict[str, Any]]) -> None:
    with SSE_LOCK:
        lst = SSE_QUEUES.get(user_id)
        if lst and q in lst:
            lst.remove(q)
            if not lst:
                SSE_QUEUES.pop(user_id, None)


def _push_to_local_subscribers(event: Dict[str, Any], recipient_user_ids: Sequence[str]) -> int:
    delivered = 0
    loop = SSE_LOOP
    if not loop or loop.is_closed():
        return 0
    with SSE_LOCK:
        targets = {uid: list(SSE_QUEUES.get(uid, [])) for uid in recipient_user_ids if uid in SSE_QUEUES}
    for uid, queues in targets.items():
        for q in queues:
            try:
                loop.call_soon_threadsafe(_offer_event, q, event)
                delivered += 1
            except RuntimeError:
                pass
    return delivered


def _offer_event(q: "asyncio.Queue[Dict[str, Any]]", event: Dict[str, Any]) -> None:
    """Enqueue without ever raising inside the event loop; drop the oldest event when a slow
    client's buffer is full (the client recovers it through sequence-based catch-up)."""
    try:
        q.put_nowait(event)
    except asyncio.QueueFull:
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass


def enqueue_outbox_event(
    conn: psycopg.Connection[Any],
    *,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: Dict[str, Any],
    recipient_user_ids: Sequence[str],
) -> Dict[str, Any]:
    """
    Persist an event in `event_outbox` inside the active DB transaction and emit
    `pg_notify` (which PostgreSQL automatically withholds until COMMIT and discards on ROLLBACK).
    """
    recipients = [str(u) for u in dict.fromkeys(recipient_user_ids) if u]
    row = conn.execute(
        """
        INSERT INTO event_outbox
          (event_type, aggregate_type, aggregate_id, payload, recipient_user_ids, status)
        VALUES (%s, %s, %s, %s, %s::uuid[], 'PENDING')
        RETURNING id, sequence_no, created_at
        """,
        (event_type, aggregate_type, str(aggregate_id), Jsonb(payload), recipients),
    ).fetchone()
    assert row is not None
    seq = int(row["sequence_no"])
    # pg_notify fires ONLY upon transaction COMMIT; rolled-back transactions emit nothing!
    conn.execute("SELECT pg_notify('campusconnect_outbox', %s)", (str(seq),))
    return {
        "id": str(row["id"]),
        "sequenceNo": seq,
        "eventType": event_type,
        "aggregateType": aggregate_type,
        "aggregateId": str(aggregate_id),
        "payload": payload,
        "recipientUserIds": recipients,
        "createdAt": row["created_at"].isoformat(),
    }


def emit_notification(
    conn: psycopg.Connection[Any],
    user_id: str,
    event_type: str,
    title: str,
    body: str,
    payload: Dict[str, Any],
    dedupe_key: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Persist an authorized notification respecting user preferences and enqueue an
    outbox event for realtime delivery. Deduplicates via (user_id, dedupe_key).
    """
    pref = conn.execute(
        "SELECT in_app_enabled, muted_event_types FROM notification_preferences WHERE user_id = %s",
        (str(user_id),),
    ).fetchone()
    if pref:
        if not pref["in_app_enabled"]:
            return None
        if event_type in (pref["muted_event_types"] or []):
            return None

    push_status = "PENDING" if should_queue_push(conn, str(user_id)) else "SKIPPED"
    row = conn.execute(
        """
        INSERT INTO notifications (user_id, event_type, dedupe_key, title, body, payload, is_read, push_status)
        VALUES (%s, %s, %s, %s, %s, %s, FALSE, %s)
        ON CONFLICT (user_id, dedupe_key) DO NOTHING
        RETURNING id, created_at
        """,
        (str(user_id), event_type, dedupe_key, title, body, Jsonb(payload), push_status),
    ).fetchone()
    if not row:
        return None

    notif_payload = {
        "notificationId": str(row["id"]),
        "title": title,
        "body": body,
        **payload,
    }
    return enqueue_outbox_event(
        conn,
        event_type=event_type,
        aggregate_type="NOTIFICATION",
        aggregate_id=str(row["id"]),
        payload=notif_payload,
        recipient_user_ids=[str(user_id)],
    )


def fetch_missed_events_for_user(
    conn: psycopg.Connection[Any],
    user_id: str,
    since_seq: int = 0,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """Replay authorized missed events strictly scoped to recipient_user_ids."""
    rows = conn.execute(
        """
        SELECT id, sequence_no, event_type, aggregate_type, aggregate_id, payload, created_at
        FROM event_outbox
        WHERE sequence_no > %s
          AND %s::uuid = ANY(recipient_user_ids)
        ORDER BY sequence_no ASC
        LIMIT %s
        """,
        (since_seq, str(user_id), limit),
    ).fetchall()
    return [
        {
            "id": str(r["id"]),
            "sequenceNo": int(r["sequence_no"]),
            "eventType": r["event_type"],
            "aggregateType": r["aggregate_type"],
            "aggregateId": str(r["aggregate_id"]),
            "payload": r["payload"],
            "createdAt": r["created_at"].isoformat(),
        }
        for r in rows
    ]


def dispatch_outbox_batch(conn: psycopg.Connection[Any], batch_size: int = 50) -> int:
    """
    Publish pending/retryable outbox rows to connected realtime subscribers and mark PUBLISHED.
    Uses FOR UPDATE SKIP LOCKED so multiple workers never duplicate publish processing.
    """
    rows = conn.execute(
        """
        SELECT id, sequence_no, event_type, aggregate_type, aggregate_id, payload, recipient_user_ids, attempts, created_at
        FROM event_outbox
        WHERE status IN ('PENDING', 'FAILED')
          AND next_retry_at <= NOW()
        ORDER BY sequence_no ASC
        LIMIT %s
        FOR UPDATE SKIP LOCKED
        """,
        (batch_size,),
    ).fetchall()

    count = 0
    for r in rows:
        event = {
            "id": str(r["id"]),
            "sequenceNo": int(r["sequence_no"]),
            "eventType": r["event_type"],
            "aggregateType": r["aggregate_type"],
            "aggregateId": str(r["aggregate_id"]),
            "payload": r["payload"],
            "createdAt": r["created_at"].isoformat(),
        }
        recipients = [str(u) for u in (r["recipient_user_ids"] or [])]
        _push_to_local_subscribers(event, recipients)
        conn.execute(
            """
            UPDATE event_outbox
            SET status = 'PUBLISHED',
                published_at = NOW(),
                attempts = attempts + 1
            WHERE id = %s
            """,
            (r["id"],),
        )
        count += 1
    return count


def _dispatch_sequence_number(seq_no: int) -> None:
    try:
        with db.transaction() as conn:
            row = conn.execute(
                """
                SELECT id, sequence_no, event_type, aggregate_type, aggregate_id, payload, recipient_user_ids, created_at
                FROM event_outbox
                WHERE sequence_no = %s
                """,
                (seq_no,),
            ).fetchone()
            if not row:
                return
            event = {
                "id": str(row["id"]),
                "sequenceNo": int(row["sequence_no"]),
                "eventType": row["event_type"],
                "aggregateType": row["aggregate_type"],
                "aggregateId": str(row["aggregate_id"]),
                "payload": row["payload"],
                "createdAt": row["created_at"].isoformat(),
            }
            recipients = [str(u) for u in (row["recipient_user_ids"] or [])]
            _push_to_local_subscribers(event, recipients)
            conn.execute(
                """
                UPDATE event_outbox
                SET status = 'PUBLISHED',
                    published_at = COALESCE(published_at, NOW()),
                    attempts = attempts + 1
                WHERE id = %s AND status <> 'PUBLISHED'
                """,
                (row["id"],),
            )
    except Exception as exc:
        logger.warning("Outbox notify dispatch failed for seq %s: %s", seq_no, exc)


def _pg_listen_loop() -> None:
    """Dedicated PostgreSQL LISTEN loop so committed outbox events propagate in real time."""
    while not _LISTENER_STOP.is_set():
        try:
            with psycopg.connect(
                settings.DATABASE_URL,
                autocommit=True,
                row_factory=dict_row,
                connect_timeout=settings.DB_CONNECT_TIMEOUT_SEC,
            ) as lconn:
                lconn.execute("LISTEN campusconnect_outbox")
                for notify in lconn.notifies(timeout=2.0):
                    if _LISTENER_STOP.is_set():
                        break
                    try:
                        seq_no = int(notify.payload)
                        _dispatch_sequence_number(seq_no)
                    except ValueError:
                        continue
                # Catch up any pending rows missed during reconnect
                with db.transaction() as conn:
                    dispatch_outbox_batch(conn, batch_size=50)
        except Exception as exc:
            if not _LISTENER_STOP.is_set():
                logger.warning("PostgreSQL LISTEN reconnect in 1s: %s", exc)
                _LISTENER_STOP.wait(1.0)


def start_outbox_listener() -> None:
    global _LISTENER_THREAD
    if _LISTENER_THREAD and _LISTENER_THREAD.is_alive():
        return
    _LISTENER_STOP.clear()
    _LISTENER_THREAD = threading.Thread(target=_pg_listen_loop, name="pg-outbox-listener", daemon=True)
    _LISTENER_THREAD.start()


def stop_outbox_listener() -> None:
    global _LISTENER_THREAD
    _LISTENER_STOP.set()
    if _LISTENER_THREAD and _LISTENER_THREAD.is_alive():
        _LISTENER_THREAD.join(timeout=3.0)
    _LISTENER_THREAD = None
