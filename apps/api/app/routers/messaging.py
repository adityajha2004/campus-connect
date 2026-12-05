"""Booking-linked Messaging, Cursor Pagination, Deduplication, Unread & Read Receipts."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import settings
from app.core.security import get_current_user
from app.database import db
from app.services.events import emit_notification, enqueue_outbox_event

router = APIRouter(prefix=f"{settings.API_PREFIX}/conversations", tags=["messaging"])


class MessageReq(BaseModel):
    clientMessageId: str = Field(min_length=4, max_length=128)
    body: str = Field(min_length=1, max_length=2000)


@router.get("")
def list_conversations(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.order_id, c.created_at, o.status AS order_status,
                   s.service_title,
                   cm.last_read_at,
                   other_p.id AS other_user_id,
                   other_p.display_name AS other_user_name,
                   other_p.avatar_url AS other_user_avatar_url,
                   lm.body AS last_message_body,
                   lm.created_at AS last_message_at,
                   lm.sender_id AS last_message_sender_id,
                   (
                     SELECT COUNT(*) FROM messages m
                     WHERE m.conversation_id = c.id
                       AND m.sender_id <> %s
                       AND (cm.last_read_at IS NULL OR m.created_at > cm.last_read_at)
                   ) AS unread_count
            FROM conversations c
            JOIN conversation_members cm ON cm.conversation_id = c.id AND cm.user_id = %s
            JOIN orders o ON o.id = c.order_id
            JOIN order_terms_snapshots s ON s.order_id = o.id
            JOIN profiles other_p ON other_p.id = CASE WHEN o.requester_id = %s THEN o.provider_id ELSE o.requester_id END
            LEFT JOIN LATERAL (
              SELECT m.body, m.created_at, m.sender_id FROM messages m
              WHERE m.conversation_id = c.id
              ORDER BY m.created_at DESC LIMIT 1
            ) lm ON TRUE
            ORDER BY COALESCE(lm.created_at, c.created_at) DESC
            """,
            (user["id"], user["id"], user["id"]),
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "orderId": str(r["order_id"]),
                    "orderStatus": r["order_status"],
                    "serviceTitle": r["service_title"],
                    "otherUserId": str(r["other_user_id"]),
                    "otherUserName": r["other_user_name"],
                    "otherUserAvatarUrl": r["other_user_avatar_url"],
                    "lastMessageSenderId": str(r["last_message_sender_id"]) if r["last_message_sender_id"] else None,
                    "unreadCount": int(r["unread_count"]),
                    "lastMessageBody": r["last_message_body"],
                    "lastMessageAt": r["last_message_at"].isoformat() if r["last_message_at"] else None,
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.get("/{conversation_id}")
def get_conversation(conversation_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        r = conn.execute(
            """
            SELECT c.id, c.order_id, o.status AS order_status, s.service_title,
                   o.requester_id, o.provider_id,
                   other_p.id AS other_user_id, other_p.display_name AS other_user_name,
                   other_p.avatar_url AS other_user_avatar_url
            FROM conversations c
            JOIN conversation_members cm ON cm.conversation_id = c.id AND cm.user_id = %s
            JOIN orders o ON o.id = c.order_id
            JOIN order_terms_snapshots s ON s.order_id = o.id
            JOIN profiles other_p ON other_p.id = CASE WHEN o.requester_id = %s THEN o.provider_id ELSE o.requester_id END
            WHERE c.id = %s
            """,
            (user["id"], user["id"], conversation_id),
        ).fetchone()
        conn.commit()
        if not r:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {
            "id": str(r["id"]),
            "orderId": str(r["order_id"]),
            "orderStatus": r["order_status"],
            "serviceTitle": r["service_title"],
            "otherUserId": str(r["other_user_id"]),
            "otherUserName": r["other_user_name"],
            "otherUserAvatarUrl": r["other_user_avatar_url"],
        }


@router.get("/{conversation_id}/messages")
def list_messages(
    conversation_id: str,
    before: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        mem = conn.execute(
            "SELECT 1 FROM conversation_members WHERE conversation_id = %s AND user_id = %s",
            (conversation_id, user["id"]),
        ).fetchone()
        if not mem and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized conversation access")

        params: List[Any] = [conversation_id]
        before_clause = ""
        if before:
            try:
                before_dt = datetime.fromisoformat(before.replace("Z", "+00:00"))
                before_clause = " AND m.created_at < %s"
                params.append(before_dt)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid 'before' cursor: {exc}") from exc

        params.append(limit + 1)
        rows = conn.execute(
            f"""
            SELECT m.*, p.display_name AS sender_name
            FROM messages m
            JOIN profiles p ON p.id = m.sender_id
            WHERE m.conversation_id = %s {before_clause}
            ORDER BY m.created_at DESC
            LIMIT %s
            """,
            params,
        ).fetchall()
        has_more = len(rows) > limit
        slice_rows = list(reversed(rows[:limit]))
        next_cursor = slice_rows[0]["created_at"].isoformat() if has_more and slice_rows else None
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "conversationId": str(r["conversation_id"]),
                    "senderId": str(r["sender_id"]),
                    "senderName": r["sender_name"],
                    "clientMessageId": r["client_message_id"],
                    "body": r["body"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in slice_rows
            ],
            "nextCursor": next_cursor,
            "hasMore": has_more,
        }


@router.post("/{conversation_id}/messages")
def send_message(
    conversation_id: str,
    req: MessageReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    clean_body = req.body.strip()
    if not clean_body:
        raise HTTPException(status_code=400, detail="Message body cannot be empty")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        mem = conn.execute(
            "SELECT 1 FROM conversation_members WHERE conversation_id = %s AND user_id = %s",
            (conversation_id, user["id"]),
        ).fetchone()
        if not mem:
            raise HTTPException(status_code=403, detail="Unauthorized conversation access")

        conv = conn.execute(
            """
            SELECT o.requester_id, o.provider_id
            FROM conversations c
            JOIN orders o ON o.id = c.order_id
            WHERE c.id = %s
            """,
            (conversation_id,),
        ).fetchone()
        if conv:
            other_id = str(conv["provider_id"]) if str(conv["requester_id"]) == user["id"] else str(conv["requester_id"])
            blk = conn.execute(
                """
                SELECT 1 FROM blocked_users
                WHERE (blocker_id = %s AND blocked_id = %s)
                   OR (blocker_id = %s AND blocked_id = %s)
                """,
                (user["id"], other_id, other_id, user["id"]),
            ).fetchone()
            if blk:
                raise HTTPException(status_code=403, detail="Messaging disabled due to user block")

        existing = conn.execute(
            """
            SELECT * FROM messages
            WHERE conversation_id = %s AND sender_id = %s AND client_message_id = %s
            """,
            (conversation_id, user["id"], req.clientMessageId),
        ).fetchone()
        if existing:
            if existing["body"] != clean_body:
                raise HTTPException(
                    status_code=409,
                    detail="clientMessageId already used with conflicting message body",
                )
            return {
                "id": str(existing["id"]),
                "conversationId": str(existing["conversation_id"]),
                "senderId": str(existing["sender_id"]),
                "clientMessageId": existing["client_message_id"],
                "body": existing["body"],
                "createdAt": existing["created_at"].isoformat(),
                "idempotentReplay": True,
            }

        msg = conn.execute(
            """
            INSERT INTO messages (conversation_id, sender_id, client_message_id, body)
            VALUES (%s, %s, %s, %s)
            RETURNING *
            """,
            (conversation_id, user["id"], req.clientMessageId, clean_body),
        ).fetchone()
        assert msg is not None
        mid = str(msg["id"])

        others = conn.execute(
            "SELECT user_id FROM conversation_members WHERE conversation_id = %s AND user_id <> %s",
            (conversation_id, user["id"]),
        ).fetchall()
        other_ids = [str(o["user_id"]) for o in others]
        for oid in other_ids:
            emit_notification(
                conn,
                oid,
                "NEW_MESSAGE",
                "New Message",
                clean_body[:80],
                {"conversationId": conversation_id, "messageId": mid},
                dedupe_key=f"msg-{mid}-{oid}",
            )
        enqueue_outbox_event(
            conn,
            event_type="CHAT_MESSAGE_CREATED",
            aggregate_type="CONVERSATION",
            aggregate_id=conversation_id,
            payload={
                "id": mid,
                "conversationId": conversation_id,
                "senderId": user["id"],
                "senderName": user["display_name"],
                "clientMessageId": req.clientMessageId,
                "body": clean_body,
                "createdAt": msg["created_at"].isoformat(),
            },
            recipient_user_ids=[user["id"], *other_ids],
        )
        return {
            "id": mid,
            "conversationId": conversation_id,
            "senderId": user["id"],
            "clientMessageId": req.clientMessageId,
            "body": clean_body,
            "createdAt": msg["created_at"].isoformat(),
        }

    return db.run_in_transaction(_tx)


@router.post("/{conversation_id}/read")
def mark_conversation_read(conversation_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute(
            "UPDATE conversation_members SET last_read_at = NOW() WHERE conversation_id = %s AND user_id = %s",
            (conversation_id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=403, detail="Unauthorized conversation access")
        return {"conversationId": conversation_id, "markedRead": True}

    return db.run_in_transaction(_tx)
