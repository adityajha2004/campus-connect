"""
Expo push notification delivery.

Persistent notifications are marked push_status='PENDING' when created for a user who
has push enabled and at least one registered device. The worker claims pending rows
with FOR UPDATE SKIP LOCKED, sends them to the Expo Push API in batches of 100, and
records the outcome. Tokens Expo reports as DeviceNotRegistered are deleted.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

import httpx
import psycopg

from app.config import settings

logger = logging.getLogger("campusconnect.push")

EXPO_BATCH = 100

# Test hook: replace the HTTP sender. Receives the message list, returns Expo-style tickets.
_SENDER_OVERRIDE: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = None


def set_sender_override(fn: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]]) -> None:
    global _SENDER_OVERRIDE
    _SENDER_OVERRIDE = fn


def is_valid_expo_token(token: str) -> bool:
    return (token.startswith("ExponentPushToken[") or token.startswith("ExpoPushToken[")) and token.endswith("]")


def _send(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if _SENDER_OVERRIDE is not None:
        return _SENDER_OVERRIDE(messages)
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if settings.EXPO_PUSH_ACCESS_TOKEN:
        headers["Authorization"] = f"Bearer {settings.EXPO_PUSH_ACCESS_TOKEN}"
    resp = httpx.post(settings.EXPO_PUSH_URL, json=messages, headers=headers, timeout=15.0)
    resp.raise_for_status()
    body = resp.json()
    return list(body.get("data") or [])


def should_queue_push(conn: psycopg.Connection[Any], user_id: str) -> bool:
    """True when the user opted into push and owns at least one device token."""
    if not settings.PUSH_ENABLED and _SENDER_OVERRIDE is None:
        return False
    row = conn.execute(
        """
        SELECT COALESCE(np.push_enabled, TRUE) AS enabled,
               EXISTS (SELECT 1 FROM push_tokens pt WHERE pt.user_id = %s) AS has_token
        FROM (SELECT 1) AS one
        LEFT JOIN notification_preferences np ON np.user_id = %s
        """,
        (user_id, user_id),
    ).fetchone()
    return bool(row and row["enabled"] and row["has_token"])


def dispatch_push_batch(conn: psycopg.Connection[Any], batch_size: int = 100) -> Dict[str, int]:
    """Claim and deliver pending push notifications. Runs inside the caller's transaction."""
    rows = conn.execute(
        """
        SELECT n.id, n.user_id, n.title, n.body, n.event_type, n.payload, n.push_attempts
        FROM notifications n
        WHERE n.push_status = 'PENDING'
        ORDER BY n.created_at ASC
        LIMIT %s
        FOR UPDATE SKIP LOCKED
        """,
        (batch_size,),
    ).fetchall()
    if not rows:
        return {"pushSent": 0, "pushFailed": 0}

    user_ids = list({str(r["user_id"]) for r in rows})
    token_rows = conn.execute(
        "SELECT token, user_id FROM push_tokens WHERE user_id = ANY(%s::uuid[])",
        (user_ids,),
    ).fetchall()
    tokens_by_user: Dict[str, List[str]] = {}
    for t in token_rows:
        tokens_by_user.setdefault(str(t["user_id"]), []).append(t["token"])

    messages: List[Dict[str, Any]] = []
    owners: List[str] = []  # notification id per message
    for r in rows:
        payload = r["payload"] or {}
        data = {k: v for k, v in payload.items() if k in ("orderId", "taskId", "conversationId", "disputeId")}
        data["notificationId"] = str(r["id"])
        data["eventType"] = r["event_type"]
        for tok in tokens_by_user.get(str(r["user_id"]), []):
            messages.append(
                {
                    "to": tok,
                    "title": r["title"],
                    "body": r["body"],
                    "data": data,
                    "sound": "default",
                    "priority": "high",
                    "channelId": "default",
                }
            )
            owners.append(str(r["id"]))

    failed_ids: Dict[str, str] = {}
    sent_ids: set[str] = set()
    dead_tokens: List[str] = []

    for start in range(0, len(messages), EXPO_BATCH):
        chunk = messages[start : start + EXPO_BATCH]
        chunk_owners = owners[start : start + EXPO_BATCH]
        try:
            tickets = _send(chunk)
        except Exception as exc:
            for nid in chunk_owners:
                failed_ids[nid] = str(exc)[:300]
            continue
        for msg, nid, ticket in zip(chunk, chunk_owners, tickets):
            if ticket.get("status") == "ok":
                sent_ids.add(nid)
            else:
                details = ticket.get("details") or {}
                if details.get("error") == "DeviceNotRegistered":
                    dead_tokens.append(msg["to"])
                failed_ids.setdefault(nid, str(ticket.get("message") or details.get("error") or "unknown")[:300])

    if dead_tokens:
        conn.execute("DELETE FROM push_tokens WHERE token = ANY(%s)", (dead_tokens,))

    sent = failed = 0
    for r in rows:
        nid = str(r["id"])
        if nid in sent_ids:
            conn.execute("UPDATE notifications SET push_status = 'SENT', push_attempts = push_attempts + 1 WHERE id = %s", (nid,))
            sent += 1
        elif nid in failed_ids:
            attempts = int(r["push_attempts"]) + 1
            next_status = "FAILED" if attempts >= settings.PUSH_MAX_ATTEMPTS else "PENDING"
            conn.execute(
                "UPDATE notifications SET push_status = %s, push_attempts = %s, push_last_error = %s WHERE id = %s",
                (next_status, attempts, failed_ids[nid], nid),
            )
            failed += 1
        else:
            # No device token any more (e.g. user logged out everywhere)
            conn.execute("UPDATE notifications SET push_status = 'SKIPPED' WHERE id = %s", (nid,))
    return {"pushSent": sent, "pushFailed": failed}
