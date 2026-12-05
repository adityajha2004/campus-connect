"""Persistent Notifications, Notification Preferences & Authorized Realtime SSE with Replay."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.core.security import create_jwt, get_current_user, get_current_user_allow_restricted, resolve_user_from_token
from app.database import db
from app.services.events import (
    fetch_missed_events_for_user,
    register_sse_queue,
    unregister_sse_queue,
)
from app.services.push import is_valid_expo_token

router = APIRouter(prefix=settings.API_PREFIX, tags=["notifications-realtime"])


class PushTokenReq(BaseModel):
    token: str = Field(min_length=10, max_length=256)
    platform: str = Field(default="unknown", pattern="^(ios|android|web|unknown)$")


class NotificationPrefsReq(BaseModel):
    inAppEnabled: Optional[bool] = None
    pushEnabled: Optional[bool] = None
    mutedEventTypes: Optional[List[str]] = None


@router.get("/notifications")
def list_notifications(
    unreadOnly: bool = False,
    limit: int = Query(50, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        sql = "SELECT * FROM notifications WHERE user_id = %s"
        params: List[Any] = [user["id"]]
        if unreadOnly:
            sql += " AND is_read = FALSE"
        sql += " ORDER BY created_at DESC LIMIT %s"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        unread = conn.execute(
            "SELECT COUNT(*) AS c FROM notifications WHERE user_id = %s AND is_read = FALSE",
            (user["id"],),
        ).fetchone()
        conn.commit()
        return {
            "unreadCount": int(unread["c"]) if unread else 0,
            "items": [
                {
                    "id": str(r["id"]),
                    "userId": str(r["user_id"]),
                    "eventType": r["event_type"],
                    "title": r["title"],
                    "body": r["body"],
                    "payload": r["payload"] or {},
                    "isRead": bool(r["is_read"]),
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ],
        }


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        conn.execute(
            "UPDATE notifications SET is_read = TRUE WHERE id = %s AND user_id = %s",
            (notification_id, user["id"]),
        )
        return {"id": notification_id, "isRead": True}

    return db.run_in_transaction(_tx)


@router.post("/notifications/read-all")
def read_all_notifications(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute(
            "UPDATE notifications SET is_read = TRUE WHERE user_id = %s AND is_read = FALSE",
            (user["id"],),
        )
        return {"markedRead": cur.rowcount}

    return db.run_in_transaction(_tx)


@router.get("/notifications/preferences")
def get_notification_preferences(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM notification_preferences WHERE user_id = %s",
            (user["id"],),
        ).fetchone()
        conn.commit()
        return {
            "inAppEnabled": bool(row["in_app_enabled"]) if row else True,
            "pushEnabled": bool(row["push_enabled"]) if row else False,
            "mutedEventTypes": list(row["muted_event_types"] or []) if row else [],
        }


@router.patch("/notifications/preferences")
def update_notification_preferences(
    req: NotificationPrefsReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        conn.execute(
            """
            INSERT INTO notification_preferences (user_id, in_app_enabled, push_enabled, muted_event_types)
            VALUES (%s, COALESCE(%s, TRUE), COALESCE(%s, FALSE), COALESCE(%s::text[], '{}'))
            ON CONFLICT (user_id) DO UPDATE SET
              in_app_enabled = COALESCE(%s, notification_preferences.in_app_enabled),
              push_enabled = COALESCE(%s, notification_preferences.push_enabled),
              muted_event_types = COALESCE(%s::text[], notification_preferences.muted_event_types),
              updated_at = NOW()
            """,
            (
                user["id"],
                req.inAppEnabled,
                req.pushEnabled,
                req.mutedEventTypes,
                req.inAppEnabled,
                req.pushEnabled,
                req.mutedEventTypes,
            ),
        )
        row = conn.execute(
            "SELECT * FROM notification_preferences WHERE user_id = %s",
            (user["id"],),
        ).fetchone()
        assert row is not None
        return {
            "inAppEnabled": bool(row["in_app_enabled"]),
            "pushEnabled": bool(row["push_enabled"]),
            "mutedEventTypes": list(row["muted_event_types"] or []),
        }

    return db.run_in_transaction(_tx)


@router.post("/notifications/push-tokens")
def register_push_token(req: PushTokenReq, user: Dict[str, Any] = Depends(get_current_user_allow_restricted)) -> Dict[str, Any]:
    """Register (or re-assign) an Expo push token to the signed-in user's device."""
    token = req.token.strip()
    if not is_valid_expo_token(token):
        raise HTTPException(status_code=400, detail="Invalid Expo push token")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        conn.execute(
            """
            INSERT INTO push_tokens (token, user_id, platform)
            VALUES (%s, %s, %s)
            ON CONFLICT (token) DO UPDATE SET
              user_id = EXCLUDED.user_id,
              platform = EXCLUDED.platform,
              last_seen_at = NOW()
            """,
            (token, user["id"], req.platform),
        )
        return {"registered": True, "platform": req.platform}

    return db.run_in_transaction(_tx)


@router.delete("/notifications/push-tokens")
def unregister_push_token(req: PushTokenReq, user: Dict[str, Any] = Depends(get_current_user_allow_restricted)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute("DELETE FROM push_tokens WHERE token = %s AND user_id = %s", (req.token.strip(), user["id"]))
        return {"unregistered": cur.rowcount > 0}

    return db.run_in_transaction(_tx)


@router.get("/realtime/events/catchup")
def realtime_catchup(
    sinceSeq: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Authorized outbox replay endpoint for reconnection catch-up."""
    with db.get_conn() as conn:
        items = fetch_missed_events_for_user(conn, user["id"], since_seq=sinceSeq, limit=limit)
        conn.commit()
        latest_seq = items[-1]["sequenceNo"] if items else sinceSeq
        return {"items": items, "latestSequenceNo": latest_seq}


@router.post("/realtime/ticket")
def issue_realtime_ticket(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Issue a short-lived (60s), single-purpose SSE ticket so browser EventSource
    never needs to place long-lived access tokens into URL query strings.
    """
    ticket = create_jwt(
        {"sub": user["id"], "role": user["role"], "tv": user["token_version"]},
        token_type="sse_ticket",
        expires_sec=60,
    )
    return {"ticket": ticket, "expiresInSeconds": 60}


@router.get("/realtime/events")
async def realtime_events(
    request: Request,
    sinceSeq: Optional[int] = Query(default=None, ge=0),
    ticket: Optional[str] = Query(default=None),
    authorization: Optional[str] = Header(default=None),
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    """
    Authorized SSE realtime stream backed by PostgreSQL transactional outbox.
    Accepts Authorization: Bearer <access_token> or short-lived ?ticket=<sse_ticket> (60s).
    Rejects long-lived access tokens in query strings.
    Replays missed authorized events cleanly from `sinceSeq` or `Last-Event-ID`.
    """
    if authorization and authorization.startswith("Bearer "):
        user = resolve_user_from_token(authorization[7:].strip(), allow_restricted=False, expected_type="access")
    elif ticket:
        user = resolve_user_from_token(ticket.strip(), allow_restricted=False, expected_type="sse_ticket")
    else:
        raise HTTPException(status_code=401, detail="Authentication token or SSE ticket required for realtime stream")
    user_id = user["id"]

    effective_since = sinceSeq
    if effective_since is None and last_event_id and last_event_id.isdigit():
        effective_since = int(last_event_id)

    q: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=200)
    register_sse_queue(user_id, q)

    missed: List[Dict[str, Any]] = []
    if effective_since is not None:
        with db.get_conn() as conn:
            missed = fetch_missed_events_for_user(conn, user_id, since_seq=effective_since, limit=200)
            conn.commit()

    seen_ids = {ev["id"] for ev in missed}

    async def event_stream():
        try:
            yield f"data: {json.dumps({'eventType': 'CONNECTED', 'userId': user_id})}\n\n"
            for ev in missed:
                yield f"id: {ev['sequenceNo']}\ndata: {json.dumps(ev)}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    if ev.get("id") in seen_ids:
                        continue
                    seen_ids.add(ev.get("id"))
                    seq = ev.get("sequenceNo")
                    prefix = f"id: {seq}\n" if seq is not None else ""
                    yield f"{prefix}data: {json.dumps(ev)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            unregister_sse_queue(user_id, q)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
