"""Dynamic requester pricing validation & atomic terms snapshot calculation."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

import psycopg
from fastapi import HTTPException

from app.config import settings
from app.core.security import format_inr, round_half_up_bps
from app.services.events import emit_notification, enqueue_outbox_event


def compute_policy_snapshot(price_paise: int, policy: Dict[str, Any]) -> Dict[str, int]:
    dep_bps = int(policy["provider_deposit_bps"])
    comm_bps = int(policy["success_commission_bps"])
    comp_bps = int(policy["requester_compensation_bps"])
    deposit_paise = round_half_up_bps(price_paise, dep_bps)
    commission_paise = round_half_up_bps(price_paise, comm_bps)
    return {
        "acceptedPricePaise": price_paise,
        "depositBps": dep_bps,
        "depositAmountPaise": deposit_paise,
        "successCommissionBps": comm_bps,
        "successCommissionPaise": commission_paise,
        "compensationBps": comp_bps,
    }


def increase_task_price(
    conn: psycopg.Connection[Any],
    task_id: str,
    requester_id: str,
    new_price_paise: int,
    expected_price_version: int,
) -> Dict[str, Any]:
    if not (settings.MIN_PRICE_PAISE <= new_price_paise <= settings.MAX_PRICE_PAISE):
        raise HTTPException(
            status_code=400,
            detail=f"Price must be between {settings.MIN_PRICE_PAISE} and {settings.MAX_PRICE_PAISE} paise",
        )

    task = conn.execute("SELECT * FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if str(task["requester_id"]) != requester_id:
        raise HTTPException(status_code=403, detail="Only requester can increase price")
    if task["status"] != "OPEN":
        raise HTTPException(status_code=409, detail="Price can only be increased while OPEN")
    if task["expires_at"] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="Cannot increase price on an expired task")

    current_ver = int(task["price_version"])
    current_price = int(task["current_price_paise"])
    if current_ver != expected_price_version:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Stale price version",
                "currentPriceVersion": current_ver,
                "currentPricePaise": current_price,
            },
        )
    if new_price_paise <= current_price:
        raise HTTPException(status_code=400, detail="New price must be strictly greater than current price")

    next_ver = current_ver + 1
    updated = conn.execute(
        """
        UPDATE tasks
        SET current_price_paise = %s,
            price_version = %s,
            version = version + 1,
            updated_at = NOW()
        WHERE id = %s AND status = 'OPEN' AND price_version = %s
        RETURNING *
        """,
        (new_price_paise, next_ver, task_id, expected_price_version),
    ).fetchone()
    if not updated:
        raise HTTPException(status_code=409, detail="Concurrent price update or acceptance conflict")

    conn.execute(
        """
        INSERT INTO task_price_history
          (task_id, previous_price_paise, new_price_paise, revision_number, author_id)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (task_id, current_price, new_price_paise, next_ver, requester_id),
    )

    invited = conn.execute("SELECT provider_id FROM task_invitations WHERE task_id = %s", (task_id,)).fetchall()
    recipients = [str(inv["provider_id"]) for inv in invited]
    for pid in recipients:
        emit_notification(
            conn,
            pid,
            "TASK_PRICE_INCREASED",
            "Price Increased",
            f"Offered price updated to {format_inr(new_price_paise)}",
            {"taskId": task_id, "newPricePaise": new_price_paise, "priceVersion": next_ver},
            dedupe_key=f"price-{task_id}-v{next_ver}-{pid}",
        )
    if recipients:
        enqueue_outbox_event(
            conn,
            event_type="TASK_PRICE_UPDATED",
            aggregate_type="TASK",
            aggregate_id=task_id,
            payload={"taskId": task_id, "newPricePaise": new_price_paise, "priceVersion": next_ver},
            recipient_user_ids=[requester_id, *recipients],
        )
    return dict(updated)
