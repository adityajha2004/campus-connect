"""Dispute filing, evidence submission, and participant inspection endpoints."""
from __future__ import annotations

from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from app.config import settings
from app.core.idempotency import begin_idempotency, complete_idempotency
from app.core.security import get_current_user
from app.core.state_machines import assert_transition
from app.database import db
from app.services.events import emit_notification, enqueue_outbox_event

router = APIRouter(prefix=settings.API_PREFIX, tags=["disputes"])


class DisputeReq(BaseModel):
    reason: str = Field(min_length=5, max_length=1500)
    evidenceSummary: Optional[str] = Field(default=None, max_length=1500)
    idempotencyKey: Optional[str] = Field(default=None, max_length=128)


class EvidenceReq(BaseModel):
    summary: str = Field(min_length=3, max_length=1500)


@router.post("/orders/{order_id}/disputes")
def open_dispute(
    order_id: str,
    req: DisputeReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        guard = None
        if req.idempotencyKey:
            guard = begin_idempotency(
                conn,
                actor_id=user["id"],
                operation="OPEN_DISPUTE",
                resource_id=order_id,
                key=req.idempotencyKey,
                payload=req.model_dump(),
            )
            if guard.replay_body is not None:
                return guard.replay_body

        o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
        if not o or (str(o["requester_id"]) != user["id"] and str(o["provider_id"]) != user["id"]):
            raise HTTPException(status_code=403, detail="Only order participants can open a dispute")
        if o["status"] not in ("CONFIRMED", "IN_PROGRESS", "COMPLETION_SUBMITTED"):
            raise HTTPException(status_code=409, detail=f"Cannot open dispute in status {o['status']}")

        assert_transition("order", o["status"], "DISPUTED")
        d_dep = conn.execute("SELECT status FROM security_deposits WHERE order_id = %s FOR UPDATE", (order_id,)).fetchone()
        if d_dep and d_dep["status"] == "HELD_IN_SIMULATION":
            assert_transition("deposit", d_dep["status"], "DISPUTED")

        try:
            d_row = conn.execute(
                "INSERT INTO disputes (order_id, opened_by, status, reason) VALUES (%s, %s, 'OPEN', %s) RETURNING *",
                (order_id, user["id"], req.reason.strip()),
            ).fetchone()
        except UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Dispute already exists for this order") from exc

        assert d_row is not None
        did = str(d_row["id"])
        if req.evidenceSummary:
            conn.execute(
                "INSERT INTO dispute_evidence (dispute_id, submitted_by, summary) VALUES (%s, %s, %s)",
                (did, user["id"], req.evidenceSummary.strip()),
            )

        conn.execute("UPDATE orders SET status = 'DISPUTED', updated_at = NOW() WHERE id = %s", (order_id,))
        if d_dep and d_dep["status"] == "HELD_IN_SIMULATION":
            conn.execute(
                "UPDATE security_deposits SET status = 'DISPUTED', updated_at = NOW() WHERE order_id = %s",
                (order_id,),
            )
        conn.execute(
            """
            INSERT INTO order_status_history (order_id, from_status, to_status, actor_id, reason)
            VALUES (%s, %s, 'DISPUTED', %s, %s)
            """,
            (order_id, o["status"], user["id"], req.reason.strip()),
        )

        other_id = str(o["provider_id"]) if str(o["requester_id"]) == user["id"] else str(o["requester_id"])
        emit_notification(
            conn,
            other_id,
            "DISPUTE_OPENED",
            "Order Dispute Opened",
            "A dispute has been opened; simulated settlement is frozen pending administrative review.",
            {"orderId": order_id, "disputeId": did},
            dedupe_key=f"disp-open-{did}",
        )
        enqueue_outbox_event(
            conn,
            event_type="DISPUTE_OPENED",
            aggregate_type="DISPUTE",
            aggregate_id=did,
            payload={"disputeId": did, "orderId": order_id, "status": "OPEN"},
            recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
        )

        resp = {"disputeId": did, "orderId": order_id, "status": "OPEN", "settlementFrozen": True}
        if guard:
            complete_idempotency(conn, guard, resp, 200)
        return resp

    return db.run_in_transaction(_tx)


@router.get("/orders/{order_id}/disputes")
def get_order_dispute(order_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        o = conn.execute("SELECT requester_id, provider_id FROM orders WHERE id = %s", (order_id,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if str(o["requester_id"]) != user["id"] and str(o["provider_id"]) != user["id"] and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized dispute access")

        d = conn.execute("SELECT * FROM disputes WHERE order_id = %s", (order_id,)).fetchone()
        if not d:
            conn.commit()
            return {"dispute": None}
        ev = conn.execute(
            "SELECT * FROM dispute_evidence WHERE dispute_id = %s ORDER BY created_at ASC",
            (d["id"],),
        ).fetchall()
        res = conn.execute("SELECT * FROM dispute_resolutions WHERE dispute_id = %s", (d["id"],)).fetchone()
        conn.commit()
        return {
            "dispute": {
                "id": str(d["id"]),
                "orderId": str(d["order_id"]),
                "openedBy": str(d["opened_by"]),
                "status": d["status"],
                "reason": d["reason"],
                "createdAt": d["created_at"].isoformat(),
                "evidence": [
                    {
                        "id": str(e["id"]),
                        "submittedBy": str(e["submitted_by"]),
                        "summary": e["summary"],
                        "createdAt": e["created_at"].isoformat(),
                    }
                    for e in ev
                ],
                "resolution": (
                    {
                        "outcome": res["outcome"],
                        "resolutionReason": res["resolution_reason"],
                        "adminId": str(res["admin_id"]),
                        "createdAt": res["created_at"].isoformat(),
                    }
                    if res
                    else None
                ),
            }
        }


@router.post("/disputes/{dispute_id}/evidence")
def add_dispute_evidence(
    dispute_id: str,
    req: EvidenceReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        d = conn.execute("SELECT * FROM disputes WHERE id = %s FOR UPDATE", (dispute_id,)).fetchone()
        if not d:
            raise HTTPException(status_code=404, detail="Dispute not found")
        o = conn.execute("SELECT requester_id, provider_id FROM orders WHERE id = %s", (d["order_id"],)).fetchone()
        if not o or (str(o["requester_id"]) != user["id"] and str(o["provider_id"]) != user["id"]):
            raise HTTPException(status_code=403, detail="Only order participants can submit evidence")
        if d["status"] not in ("OPEN", "UNDER_REVIEW", "AWAITING_INFORMATION"):
            raise HTTPException(status_code=409, detail="Cannot add evidence to a resolved dispute")

        ev = conn.execute(
            "INSERT INTO dispute_evidence (dispute_id, submitted_by, summary) VALUES (%s, %s, %s) RETURNING id, created_at",
            (dispute_id, user["id"], req.summary.strip()),
        ).fetchone()
        assert ev is not None
        return {
            "evidenceId": str(ev["id"]),
            "disputeId": dispute_id,
            "createdAt": ev["created_at"].isoformat(),
        }

    return db.run_in_transaction(_tx)
