"""Orders, Dual-Sided Simulated Commitments, Completion, Cancellation, Balance & Ledger API."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import settings
from app.core.idempotency import begin_idempotency, complete_idempotency
from app.core.security import get_current_user
from app.core.state_machines import assert_transition
from app.database import db
from app.services.events import emit_notification, enqueue_outbox_event
from app.services.ledger import get_order_financial_reconciliation
from app.services.settlements import (
    cancel_active_order,
    confirm_simulated_deposit,
    confirm_simulated_payment,
    execute_settlement,
    settlement_to_dict,
)

router = APIRouter(prefix=settings.API_PREFIX, tags=["orders"])


class CommitReq(BaseModel):
    idempotencyKey: str = Field(min_length=6, max_length=128)
    acceptedTerms: bool = True


class CompleteOrderReq(BaseModel):
    completionNotes: str = Field(min_length=3, max_length=1500)


class CancelOrderReq(BaseModel):
    noFault: bool = True
    reason: Optional[str] = Field(default=None, max_length=500)
    idempotencyKey: Optional[str] = Field(default=None, max_length=128)


class ConfirmOrderReq(BaseModel):
    idempotencyKey: Optional[str] = Field(default=None, max_length=128)


def _iso(v: Any) -> Optional[str]:
    return v.isoformat() if v else None


def _serialize_order_summary(r: Dict[str, Any], viewer_id: Optional[str] = None) -> Dict[str, Any]:
    requester_id = str(r["requester_id"])
    provider_id = str(r["provider_id"])
    data: Dict[str, Any] = {
        "id": str(r["id"]),
        "taskId": str(r["task_id"]),
        "requesterId": requester_id,
        "providerId": provider_id,
        "requesterName": r.get("requester_name"),
        "providerName": r.get("provider_name"),
        "requesterAvatarUrl": r.get("requester_avatar_url"),
        "providerAvatarUrl": r.get("provider_avatar_url"),
        "categoryId": str(r["category_id"]),
        "categoryName": r.get("category_name"),
        "status": r["status"],
        "serviceTitle": r.get("service_title"),
        "acceptedPricePaise": int(r["accepted_price_paise"]) if r.get("accepted_price_paise") is not None else None,
        "depositAmountPaise": int(r["deposit_amount_paise"]) if r.get("deposit_amount_paise") is not None else None,
        "paymentStatus": r.get("payment_status"),
        "depositStatus": r.get("deposit_status"),
        "conversationId": str(r["conversation_id"]) if r.get("conversation_id") else None,
        "hasReview": bool(r.get("has_review")),
        "reservationExpiresAt": _iso(r["reservation_expires_at"]),
        "scheduledStartAt": _iso(r["scheduled_start_at"]),
        "scheduledEndAt": _iso(r["scheduled_end_at"]),
        "startedAt": _iso(r.get("started_at")),
        "completionSubmittedAt": _iso(r.get("completion_submitted_at")),
        "completionNotes": r.get("completion_notes"),
        "completionReviewDeadlineAt": _iso(r.get("completion_review_deadline_at")),
        "completedAt": _iso(r.get("completed_at")),
        "settledAt": _iso(r.get("settled_at")),
        "cancellationReason": r.get("cancellation_reason"),
        "createdAt": _iso(r["created_at"]),
        "updatedAt": _iso(r.get("updated_at")),
    }
    if viewer_id:
        data["viewerRole"] = "REQUESTER" if viewer_id == requester_id else ("PROVIDER" if viewer_id == provider_id else "ADMIN")
    return data


_ORDER_SUMMARY_SELECT = """
    SELECT o.*, s.accepted_price_paise, s.deposit_amount_paise, s.service_title,
           p.status AS payment_status, d.status AS deposit_status, c.id AS conversation_id,
           rq.display_name AS requester_name, rq.avatar_url AS requester_avatar_url,
           pv.display_name AS provider_name, pv.avatar_url AS provider_avatar_url,
           cat.name AS category_name,
           EXISTS (SELECT 1 FROM reviews rv WHERE rv.order_id = o.id) AS has_review
    FROM orders o
    JOIN order_terms_snapshots s ON s.order_id = o.id
    JOIN profiles rq ON rq.id = o.requester_id
    JOIN profiles pv ON pv.id = o.provider_id
    JOIN categories cat ON cat.id = o.category_id
    LEFT JOIN payments p ON p.order_id = o.id
    LEFT JOIN security_deposits d ON d.order_id = o.id
    LEFT JOIN conversations c ON c.order_id = o.id
"""


@router.post("/orders/{order_id}/simulate-payment")
def simulate_payment(
    order_id: str,
    req: CommitReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        guard = begin_idempotency(
            conn,
            actor_id=user["id"],
            operation="SIMULATE_PAYMENT",
            resource_id=order_id,
            key=req.idempotencyKey,
            payload=req.model_dump(),
        )
        if guard.replay_body is not None:
            return guard.replay_body
        resp = confirm_simulated_payment(conn, order_id, user["id"], req.acceptedTerms)
        complete_idempotency(conn, guard, resp, 200)
        return resp

    return db.run_in_transaction(_tx)


@router.post("/orders/{order_id}/simulate-deposit")
def simulate_deposit(
    order_id: str,
    req: CommitReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        guard = begin_idempotency(
            conn,
            actor_id=user["id"],
            operation="SIMULATE_DEPOSIT",
            resource_id=order_id,
            key=req.idempotencyKey,
            payload=req.model_dump(),
        )
        if guard.replay_body is not None:
            return guard.replay_body
        resp = confirm_simulated_deposit(conn, order_id, user["id"], req.acceptedTerms)
        complete_idempotency(conn, guard, resp, 200)
        return resp

    return db.run_in_transaction(_tx)


@router.get("/orders")
def list_orders(
    status: Optional[str] = None,
    role: Optional[str] = Query(default=None, pattern="^(requester|provider)$"),
    limit: int = Query(50, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        sql = _ORDER_SUMMARY_SELECT + " WHERE (o.requester_id = %s OR o.provider_id = %s)"
        params: list[Any] = [user["id"], user["id"]]
        if status:
            sql += " AND o.status = ANY(%s)"
            params.append([x.strip() for x in status.split(",") if x.strip()])
        if role == "requester":
            sql += " AND o.requester_id = %s"
            params.append(user["id"])
        elif role == "provider":
            sql += " AND o.provider_id = %s"
            params.append(user["id"])
        sql += " ORDER BY o.created_at DESC LIMIT %s"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return {"items": [_serialize_order_summary(r, user["id"]) for r in rows]}


@router.get("/orders/{order_id}")
def get_order(order_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        o = conn.execute(_ORDER_SUMMARY_SELECT + " WHERE o.id = %s", (order_id,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if str(o["requester_id"]) != user["id"] and str(o["provider_id"]) != user["id"] and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized order access")

        terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = %s", (order_id,)).fetchone()
        p = conn.execute("SELECT * FROM payments WHERE order_id = %s", (order_id,)).fetchone()
        d = conn.execute("SELECT * FROM security_deposits WHERE order_id = %s", (order_id,)).fetchone()
        disp = conn.execute("SELECT id, status, reason, created_at FROM disputes WHERE order_id = %s", (order_id,)).fetchone()
        history = conn.execute(
            "SELECT from_status, to_status, reason, created_at FROM order_status_history WHERE order_id = %s ORDER BY created_at ASC",
            (order_id,),
        ).fetchall()
        conn.commit()

        settlement = conn.execute("SELECT * FROM settlements WHERE order_id = %s", (order_id,)).fetchone()
        base = _serialize_order_summary(o, user["id"])
        base["settlement"] = settlement_to_dict(settlement) if settlement else None
        base["terms"] = (
            {
                "acceptedPricePaise": int(terms["accepted_price_paise"]),
                "depositBps": int(terms["deposit_bps"]),
                "depositAmountPaise": int(terms["deposit_amount_paise"]),
                "successCommissionBps": int(terms["success_commission_bps"]),
                "successCommissionPaise": int(terms["success_commission_paise"]),
                "compensationBps": int(terms["compensation_bps"]),
                "financialPolicyVersion": terms["financial_policy_version"],
                "serviceTitle": terms["service_title"],
                "serviceDescription": terms["service_description"],
                "completionDeadlineAt": terms["completion_deadline_at"].isoformat(),
            }
            if terms
            else None
        )
        base["payment"] = (
            {
                "id": str(p["id"]),
                "status": p["status"],
                "amountPaise": int(p["amount_paise"]),
                "feePaise": int(p["fee_paise"]),
                "confirmedAt": p["confirmed_at"].isoformat() if p["confirmed_at"] else None,
            }
            if p
            else None
        )
        base["deposit"] = (
            {
                "id": str(d["id"]),
                "status": d["status"],
                "amountPaise": int(d["amount_paise"]),
                "depositBps": int(d["deposit_bps"]),
                "confirmedAt": d["confirmed_at"].isoformat() if d["confirmed_at"] else None,
                "resolvedAt": d["resolved_at"].isoformat() if d["resolved_at"] else None,
            }
            if d
            else None
        )
        base["dispute"] = (
            {
                "id": str(disp["id"]),
                "status": disp["status"],
                "reason": disp["reason"],
                "createdAt": disp["created_at"].isoformat(),
            }
            if disp
            else None
        )
        base["history"] = [
            {
                "fromStatus": h["from_status"],
                "toStatus": h["to_status"],
                "reason": h["reason"],
                "createdAt": h["created_at"].isoformat(),
            }
            for h in history
        ]
        return base


@router.post("/orders/{order_id}/start")
def start_order(order_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if str(o["provider_id"]) != user["id"]:
            raise HTTPException(status_code=403, detail="Only assigned provider can start service")
        assert_transition("order", o["status"], "IN_PROGRESS")
        conn.execute(
            "UPDATE orders SET status = 'IN_PROGRESS', started_at = NOW(), updated_at = NOW() WHERE id = %s",
            (order_id,),
        )
        conn.execute(
            """
            INSERT INTO order_status_history (order_id, from_status, to_status, actor_id, reason)
            VALUES (%s, %s, 'IN_PROGRESS', %s, 'Provider started service')
            """,
            (order_id, o["status"], user["id"]),
        )
        emit_notification(
            conn,
            str(o["requester_id"]),
            "SERVICE_STARTED",
            "Service Started",
            "Provider has started your service.",
            {"orderId": order_id},
            dedupe_key=f"start-{order_id}",
        )
        enqueue_outbox_event(
            conn,
            event_type="ORDER_STATUS_CHANGED",
            aggregate_type="ORDER",
            aggregate_id=order_id,
            payload={"orderId": order_id, "status": "IN_PROGRESS"},
            recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
        )
        return {"orderId": order_id, "status": "IN_PROGRESS"}

    return db.run_in_transaction(_tx)


@router.post("/orders/{order_id}/complete")
def submit_completion(
    order_id: str,
    req: CompleteOrderReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if str(o["provider_id"]) != user["id"]:
            raise HTTPException(status_code=403, detail="Only assigned provider can submit completion")
        assert_transition("order", o["status"], "COMPLETION_SUBMITTED")

        review_deadline = datetime.now(timezone.utc) + timedelta(seconds=settings.COMPLETION_REVIEW_WINDOW_SEC)
        conn.execute(
            """
            UPDATE orders
            SET status = 'COMPLETION_SUBMITTED',
                completion_submitted_at = NOW(),
                completion_notes = %s,
                completion_review_deadline_at = %s,
                updated_at = NOW()
            WHERE id = %s
            """,
            (req.completionNotes.strip(), review_deadline, order_id),
        )
        conn.execute(
            """
            INSERT INTO order_status_history (order_id, from_status, to_status, actor_id, reason)
            VALUES (%s, 'IN_PROGRESS', 'COMPLETION_SUBMITTED', %s, %s)
            """,
            (order_id, user["id"], req.completionNotes.strip()),
        )
        emit_notification(
            conn,
            str(o["requester_id"]),
            "COMPLETION_SUBMITTED",
            "Completion Submitted",
            "Please review and confirm completion before the review deadline.",
            {"orderId": order_id, "reviewDeadlineAt": review_deadline.isoformat()},
            dedupe_key=f"comp-sub-{order_id}",
        )
        enqueue_outbox_event(
            conn,
            event_type="COMPLETION_SUBMITTED",
            aggregate_type="ORDER",
            aggregate_id=order_id,
            payload={"orderId": order_id, "status": "COMPLETION_SUBMITTED", "reviewDeadlineAt": review_deadline.isoformat()},
            recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
        )
        return {
            "orderId": order_id,
            "status": "COMPLETION_SUBMITTED",
            "completionReviewDeadlineAt": review_deadline.isoformat(),
        }

    return db.run_in_transaction(_tx)


@router.post("/orders/{order_id}/confirm")
def confirm_completion(
    order_id: str,
    req: Optional[ConfirmOrderReq] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        guard = None
        if req and req.idempotencyKey:
            guard = begin_idempotency(
                conn,
                actor_id=user["id"],
                operation="CONFIRM_COMPLETION",
                resource_id=order_id,
                key=req.idempotencyKey,
                payload=req.model_dump(),
            )
            if guard.replay_body is not None:
                return guard.replay_body

        o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
        if not o or str(o["requester_id"]) != user["id"]:
            raise HTTPException(status_code=403, detail="Only requester can confirm completion")
        if o["status"] == "SETTLED":
            s = conn.execute("SELECT * FROM settlements WHERE order_id = %s", (order_id,)).fetchone()
            assert s is not None
            resp = {"orderId": order_id, "status": "SETTLED", "settlement": settlement_to_dict(s), "idempotentReplay": True}
            if guard:
                complete_idempotency(conn, guard, resp, 200)
            return resp
        if o["status"] != "COMPLETION_SUBMITTED":
            raise HTTPException(status_code=409, detail=f"Cannot confirm completion in status {o['status']}")

        conn.execute("UPDATE orders SET completed_at = NOW(), updated_at = NOW() WHERE id = %s", (order_id,))
        settlement = execute_settlement(conn, order_id, "SUCCESSFUL_COMPLETION", f"settle-success-{order_id}")
        resp = {"orderId": order_id, "status": "SETTLED", "settlement": settlement}
        if guard:
            complete_idempotency(conn, guard, resp, 200)
        return resp

    return db.run_in_transaction(_tx)


@router.post("/orders/{order_id}/cancel")
def cancel_order(
    order_id: str,
    body: Optional[CancelOrderReq] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        guard = None
        if body and body.idempotencyKey:
            guard = begin_idempotency(
                conn,
                actor_id=user["id"],
                operation="CANCEL_ORDER",
                resource_id=order_id,
                key=body.idempotencyKey,
                payload=body.model_dump(),
            )
            if guard.replay_body is not None:
                return guard.replay_body
        resp = cancel_active_order(
            conn,
            order_id,
            user,
            no_fault=body.noFault if body else True,
            reason=(body.reason or "Order cancelled") if body else "Order cancelled",
        )
        if guard:
            complete_idempotency(conn, guard, resp, 200)
        return resp

    return db.run_in_transaction(_tx)


@router.get("/orders/{order_id}/financial-summary")
def financial_summary(order_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        o = conn.execute("SELECT requester_id, provider_id FROM orders WHERE id = %s", (order_id,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if str(o["requester_id"]) != user["id"] and str(o["provider_id"]) != user["id"] and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized financial summary access")
        summary = get_order_financial_reconciliation(conn, order_id)
        conn.commit()
        return summary


@router.get("/simulated-balance")
def get_simulated_balance(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        acct = conn.execute(
            """
            SELECT ab.balance_paise
            FROM simulated_accounts sa
            JOIN simulated_account_balances ab ON ab.account_id = sa.id
            WHERE sa.account_code = %s
            """,
            (f"USER:{user['id']}:AVAILABLE",),
        ).fetchone()
        conn.commit()
        return {
            "userId": user["id"],
            "isSimulated": True,
            "availableBalancePaise": int(acct["balance_paise"]) if acct else 0,
        }


@router.get("/transactions")
def list_transactions(
    limit: int = Query(100, ge=1, le=200),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        acct = conn.execute(
            "SELECT id FROM simulated_accounts WHERE account_code = %s",
            (f"USER:{user['id']}:AVAILABLE",),
        ).fetchone()
        if not acct:
            conn.commit()
            return {"isSimulated": True, "items": []}
        rows = conn.execute(
            """
            SELECT le.id, le.transaction_group_id, le.order_id, le.entry_type, le.amount_paise,
                   tg.transaction_type, tg.description, tg.policy_version, le.created_at
            FROM ledger_entries le
            JOIN transaction_groups tg ON tg.id = le.transaction_group_id
            WHERE le.account_id = %s
            ORDER BY le.created_at DESC
            LIMIT %s
            """,
            (acct["id"], limit),
        ).fetchall()
        conn.commit()
        return {
            "isSimulated": True,
            "items": [
                {
                    "id": str(r["id"]),
                    "transactionGroupId": str(r["transaction_group_id"]),
                    "orderId": str(r["order_id"]) if r["order_id"] else None,
                    "entryType": r["entry_type"],
                    "amountPaise": int(r["amount_paise"]),
                    "transactionType": r["transaction_type"],
                    "description": r["description"],
                    "policyVersion": r["policy_version"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ],
        }
