"""
Simulated Dual-Sided Commitment, Partial Commitment Release, Cancellation,
and Double-Entry Settlement Engine.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

import psycopg
from fastapi import HTTPException

from app.core.security import round_half_up_bps
from app.core.state_machines import assert_transition
from app.services.events import emit_notification, enqueue_outbox_event
from app.services.ledger import ensure_account, post_double_entry
from app.services.reputation import update_reputation_stats


def _row_to_settlement_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(row["id"]),
        "orderId": str(row["order_id"]),
        "outcome": row["outcome"],
        "providerServiceEarningsPaise": int(row["provider_service_earnings_paise"]),
        "providerDepositReturnedPaise": int(row["provider_deposit_returned_paise"]),
        "requesterRefundPaise": int(row["requester_refund_paise"]),
        "requesterCompensationPaise": int(row["requester_compensation_paise"]),
        "platformSuccessAllocationPaise": int(row["platform_success_allocation_paise"]),
        "platformDefaultAllocationPaise": int(row["platform_default_allocation_paise"]),
        "transactionGroupId": str(row["transaction_group_id"]),
        "createdAt": row["created_at"].isoformat(),
    }


def settlement_to_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    """Public camelCase projection of a settlements row."""
    return _row_to_settlement_dict(row)


def check_and_activate_order(conn: psycopg.Connection[Any], order_id: str) -> bool:
    """Activate order ONLY when both payment & deposit obligations are satisfied."""
    p = conn.execute("SELECT status FROM payments WHERE order_id = %s FOR UPDATE", (order_id,)).fetchone()
    d = conn.execute("SELECT status FROM security_deposits WHERE order_id = %s FOR UPDATE", (order_id,)).fetchone()
    if not p or not d:
        return False
    if p["status"] != "CONFIRMED" or d["status"] not in ("HELD_IN_SIMULATION", "NOT_REQUIRED"):
        return False

    o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
    if not o or o["status"] != "AWAITING_COMMITMENTS":
        return False

    assert_transition("order", o["status"], "CONFIRMED")
    task = conn.execute("SELECT id, status FROM tasks WHERE id = %s FOR UPDATE", (o["task_id"],)).fetchone()
    if task:
        assert_transition("task", task["status"], "BOOKED")
        conn.execute("UPDATE tasks SET status = 'BOOKED', updated_at = NOW() WHERE id = %s", (task["id"],))

    conn.execute("UPDATE orders SET status = 'CONFIRMED', updated_at = NOW() WHERE id = %s", (order_id,))
    conn.execute(
        """
        INSERT INTO order_status_history (order_id, from_status, to_status, reason)
        VALUES (%s, 'AWAITING_COMMITMENTS', 'CONFIRMED', 'Both simulated commitments confirmed')
        """,
        (order_id,),
    )
    conv = conn.execute(
        """
        INSERT INTO conversations (order_id) VALUES (%s)
        ON CONFLICT (order_id) DO NOTHING
        RETURNING id
        """,
        (order_id,),
    ).fetchone()
    if not conv:
        conv = conn.execute("SELECT id FROM conversations WHERE order_id = %s", (order_id,)).fetchone()
    assert conv is not None
    conv_id = str(conv["id"])
    conn.execute(
        "INSERT INTO conversation_members (conversation_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        (conv_id, o["requester_id"]),
    )
    conn.execute(
        "INSERT INTO conversation_members (conversation_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        (conv_id, o["provider_id"]),
    )

    emit_notification(
        conn,
        str(o["requester_id"]),
        "BOTH_COMMITMENTS_CONFIRMED",
        "Order Confirmed",
        "Both simulated commitments confirmed. Chat is now open.",
        {"orderId": order_id, "conversationId": conv_id},
        dedupe_key=f"conf-req-{order_id}",
    )
    emit_notification(
        conn,
        str(o["provider_id"]),
        "BOTH_COMMITMENTS_CONFIRMED",
        "Order Confirmed",
        "Both simulated commitments confirmed. You can now start the service.",
        {"orderId": order_id, "conversationId": conv_id},
        dedupe_key=f"conf-prov-{order_id}",
    )
    enqueue_outbox_event(
        conn,
        event_type="ORDER_STATUS_CHANGED",
        aggregate_type="ORDER",
        aggregate_id=order_id,
        payload={"orderId": order_id, "status": "CONFIRMED", "conversationId": conv_id},
        recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
    )
    return True


def confirm_simulated_payment(
    conn: psycopg.Connection[Any],
    order_id: str,
    actor_id: str,
    accepted_terms: bool,
) -> Dict[str, Any]:
    if accepted_terms is not True:
        raise HTTPException(status_code=400, detail="Explicit acceptance of immutable simulated terms is required")

    o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")
    if str(o["requester_id"]) != actor_id:
        raise HTTPException(status_code=403, detail="Only the requester can confirm simulated payment")

    p = conn.execute("SELECT * FROM payments WHERE order_id = %s FOR UPDATE", (order_id,)).fetchone()
    if not p:
        raise HTTPException(status_code=500, detail="Payment record missing")
    if p["status"] == "CONFIRMED":
        return {"orderId": order_id, "paymentStatus": "CONFIRMED", "orderActivated": o["status"] == "CONFIRMED", "idempotentReplay": True}

    if o["status"] not in ("RESERVED", "AWAITING_COMMITMENTS"):
        raise HTTPException(status_code=409, detail=f"Order not awaiting commitments (status={o['status']})")
    if o["reservation_expires_at"] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="Reservation window has expired; commitment rejected")

    terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = %s", (order_id,)).fetchone()
    assert terms is not None
    req_acct = ensure_account(conn, f"USER:{actor_id}:AVAILABLE", "USER_AVAILABLE", owner_user_id=actor_id)
    svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)

    amt_p = int(p["amount_paise"])
    amt_f = int(p["fee_paise"])
    entries: List[Dict[str, Any]] = [
        {"account_id": req_acct, "entry_type": "DEBIT", "amount_paise": amt_p + amt_f},
        {"account_id": svc_esc, "entry_type": "CREDIT", "amount_paise": amt_p},
    ]
    if amt_f > 0:
        fee_esc = ensure_account(conn, f"ORDER:{order_id}:FEE_ESCROW", "ORDER_FEE_ESCROW", order_id=order_id)
        entries.append({"account_id": fee_esc, "entry_type": "CREDIT", "amount_paise": amt_f})

    tg_id = post_double_entry(
        conn,
        "SIMULATED_PAYMENT_COMMITMENT",
        f"Requester payment for order {order_id}",
        entries,
        order_id=order_id,
        policy_version=terms["financial_policy_version"],
        idempotency_key=f"pay-{order_id}",
    )
    assert_transition("payment", p["status"], "CONFIRMED")
    conn.execute(
        "UPDATE payments SET status = 'CONFIRMED', transaction_group_id = %s, confirmed_at = NOW(), updated_at = NOW() WHERE order_id = %s",
        (tg_id, order_id),
    )
    enqueue_outbox_event(
        conn,
        event_type="SIMULATED_COMMITMENT_CONFIRMED",
        aggregate_type="ORDER",
        aggregate_id=order_id,
        payload={"orderId": order_id, "side": "REQUESTER_PAYMENT", "paymentStatus": "CONFIRMED"},
        recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
    )
    activated = check_and_activate_order(conn, order_id)
    return {"orderId": order_id, "paymentStatus": "CONFIRMED", "orderActivated": activated, "transactionGroupId": tg_id}


def confirm_simulated_deposit(
    conn: psycopg.Connection[Any],
    order_id: str,
    actor_id: str,
    accepted_terms: bool,
) -> Dict[str, Any]:
    if accepted_terms is not True:
        raise HTTPException(status_code=400, detail="Explicit acceptance of immutable simulated terms is required")

    o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")
    if str(o["provider_id"]) != actor_id:
        raise HTTPException(status_code=403, detail="Only the provider can confirm security deposit")

    d = conn.execute("SELECT * FROM security_deposits WHERE order_id = %s FOR UPDATE", (order_id,)).fetchone()
    if not d:
        raise HTTPException(status_code=500, detail="Security deposit record missing")
    if d["status"] in ("HELD_IN_SIMULATION", "NOT_REQUIRED"):
        return {
            "orderId": order_id,
            "depositStatus": d["status"],
            "orderActivated": o["status"] == "CONFIRMED",
            "idempotentReplay": True,
        }

    if o["status"] not in ("RESERVED", "AWAITING_COMMITMENTS"):
        raise HTTPException(status_code=409, detail=f"Order not awaiting commitments (status={o['status']})")
    if o["reservation_expires_at"] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="Reservation window has expired; deposit rejected")

    terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = %s", (order_id,)).fetchone()
    assert terms is not None
    dep_amt = int(d["amount_paise"])
    tg_id: str | None = None
    next_dep_status = "HELD_IN_SIMULATION"

    if dep_amt == 0:
        # Handle zero-value obligation cleanly without posting invalid zero-value ledger entries
        next_dep_status = "NOT_REQUIRED"
        conn.execute(
            "UPDATE security_deposits SET status = 'NOT_REQUIRED', confirmed_at = NOW(), updated_at = NOW() WHERE order_id = %s",
            (order_id,),
        )
    else:
        prov_acct = ensure_account(conn, f"USER:{actor_id}:AVAILABLE", "USER_AVAILABLE", owner_user_id=actor_id)
        dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id)
        tg_id = post_double_entry(
            conn,
            "SIMULATED_DEPOSIT_COMMITMENT",
            f"Provider security deposit for order {order_id}",
            [
                {"account_id": prov_acct, "entry_type": "DEBIT", "amount_paise": dep_amt},
                {"account_id": dep_esc, "entry_type": "CREDIT", "amount_paise": dep_amt},
            ],
            order_id=order_id,
            policy_version=terms["financial_policy_version"],
            idempotency_key=f"dep-{order_id}",
        )
        assert_transition("deposit", d["status"], "HELD_IN_SIMULATION")
        conn.execute(
            "UPDATE security_deposits SET status = 'HELD_IN_SIMULATION', transaction_group_id = %s, confirmed_at = NOW(), updated_at = NOW() WHERE order_id = %s",
            (tg_id, order_id),
        )

    enqueue_outbox_event(
        conn,
        event_type="SIMULATED_COMMITMENT_CONFIRMED",
        aggregate_type="ORDER",
        aggregate_id=order_id,
        payload={"orderId": order_id, "side": "PROVIDER_DEPOSIT", "depositStatus": next_dep_status},
        recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
    )
    activated = check_and_activate_order(conn, order_id)
    return {
        "orderId": order_id,
        "depositStatus": next_dep_status,
        "orderActivated": activated,
        "transactionGroupId": tg_id,
    }


def release_incomplete_commitments(
    conn: psycopg.Connection[Any],
    order: Dict[str, Any],
    *,
    tx_prefix: str,
    reason: str,
) -> Dict[str, int]:
    """
    Safely release ONLY actually committed balances (including optional requester fees!)
    on reservation expiry or pre-activation cancellation. Handles zero-value obligations cleanly.
    """
    oid = str(order["id"])
    terms = conn.execute("SELECT financial_policy_version FROM order_terms_snapshots WHERE order_id = %s", (oid,)).fetchone()
    policy_ver = terms["financial_policy_version"] if terms else "v1"
    p = conn.execute("SELECT * FROM payments WHERE order_id = %s FOR UPDATE", (oid,)).fetchone()
    d = conn.execute("SELECT * FROM security_deposits WHERE order_id = %s FOR UPDATE", (oid,)).fetchone()

    released_req = 0
    released_prov = 0

    if p and p["status"] == "CONFIRMED":
        amt_p = int(p["amount_paise"])
        amt_f = int(p["fee_paise"])
        req_acct = ensure_account(conn, f"USER:{order['requester_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=str(order["requester_id"]))
        svc_esc = ensure_account(conn, f"ORDER:{oid}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=oid)
        entries: List[Dict[str, Any]] = [
            {"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": amt_p},
            {"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": amt_p + amt_f},
        ]
        if amt_f > 0:
            fee_esc = ensure_account(conn, f"ORDER:{oid}:FEE_ESCROW", "ORDER_FEE_ESCROW", order_id=oid)
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": amt_f})

        tg_id = post_double_entry(
            conn,
            f"{tx_prefix}_RELEASE_PAYMENT",
            f"{reason}: release requester commitment (including fee={amt_f}) for order {oid}",
            entries,
            order_id=oid,
            policy_version=policy_ver,
            idempotency_key=f"{tx_prefix.lower()}-rel-pay-{oid}",
        )
        assert_transition("payment", p["status"], "RELEASED")
        conn.execute("UPDATE payments SET status = 'RELEASED', updated_at = NOW() WHERE order_id = %s", (oid,))
        conn.execute(
            "INSERT INTO refunds (order_id, recipient_id, amount_paise, reason, transaction_group_id) VALUES (%s, %s, %s, %s, %s)",
            (oid, order["requester_id"], amt_p + amt_f, reason, tg_id),
        )
        released_req = amt_p + amt_f
    elif p and p["status"] == "PENDING":
        assert_transition("payment", p["status"], "RELEASED")
        conn.execute("UPDATE payments SET status = 'RELEASED', updated_at = NOW() WHERE order_id = %s", (oid,))

    if d and d["status"] == "HELD_IN_SIMULATION" and int(d["amount_paise"]) > 0:
        dep_amt = int(d["amount_paise"])
        prov_acct = ensure_account(conn, f"USER:{order['provider_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=str(order["provider_id"]))
        dep_esc = ensure_account(conn, f"ORDER:{oid}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=oid)
        post_double_entry(
            conn,
            f"{tx_prefix}_RELEASE_DEPOSIT",
            f"{reason}: release provider deposit for order {oid}",
            [
                {"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": dep_amt},
                {"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": dep_amt},
            ],
            order_id=oid,
            policy_version=policy_ver,
            idempotency_key=f"{tx_prefix.lower()}-rel-dep-{oid}",
        )
        assert_transition("deposit", d["status"], "RELEASED")
        conn.execute("UPDATE security_deposits SET status = 'RELEASED', resolved_at = NOW(), updated_at = NOW() WHERE order_id = %s", (oid,))
        released_prov = dep_amt
    elif d and d["status"] == "PENDING":
        assert_transition("deposit", d["status"], "RELEASED")
        conn.execute("UPDATE security_deposits SET status = 'RELEASED', resolved_at = NOW(), updated_at = NOW() WHERE order_id = %s", (oid,))

    return {"requesterReleasedPaise": released_req, "providerReleasedPaise": released_prov}


def execute_settlement(
    conn: psycopg.Connection[Any],
    order_id: str,
    outcome: str,
    idempotency_key: str,
) -> Dict[str, Any]:
    """
    Execute authoritative double-entry settlement for a committed or disputed order.
    Guarantees conservation, idempotency, state-machine validity, and atomic reputation/notification updates.
    """
    existing = conn.execute("SELECT * FROM settlements WHERE order_id = %s", (order_id,)).fetchone()
    if existing:
        return _row_to_settlement_dict(existing)

    o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")

    if o["status"] in ("SETTLED", "REFUNDED", "CANCELLED", "EXPIRED"):
        raise HTTPException(status_code=409, detail=f"Order already in terminal status {o['status']}")

    terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = %s", (order_id,)).fetchone()
    p = conn.execute("SELECT * FROM payments WHERE order_id = %s FOR UPDATE", (order_id,)).fetchone()
    d = conn.execute("SELECT * FROM security_deposits WHERE order_id = %s FOR UPDATE", (order_id,)).fetchone()
    assert terms is not None and p is not None and d is not None

    if p["status"] != "CONFIRMED" or d["status"] not in ("HELD_IN_SIMULATION", "DISPUTED", "NOT_REQUIRED"):
        raise HTTPException(status_code=409, detail="Cannot settle order without both commitments held")

    P = int(terms["accepted_price_paise"])
    D = int(terms["deposit_amount_paise"]) if d["status"] != "NOT_REQUIRED" else 0
    F = int(terms["success_commission_paise"])
    comp_bps = int(terms["compensation_bps"])

    req_acct = ensure_account(conn, f"USER:{o['requester_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=str(o["requester_id"]))
    prov_acct = ensure_account(conn, f"USER:{o['provider_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=str(o["provider_id"]))
    svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)
    dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id) if D > 0 else None
    fee_esc = ensure_account(conn, f"ORDER:{order_id}:FEE_ESCROW", "ORDER_FEE_ESCROW", order_id=order_id) if F > 0 else None
    plat_suc = ensure_account(conn, "PLATFORM:SUCCESS_FEE", "PLATFORM_SUCCESS_FEE") if F > 0 else None
    plat_def = ensure_account(conn, "PLATFORM:DEFAULT_ALLOCATION", "PLATFORM_DEFAULT_ALLOCATION") if D > 0 else None

    entries: List[Dict[str, Any]] = []
    prov_earn = prov_dep_ret = req_ref = req_comp = plat_s = plat_d = 0

    if outcome == "SUCCESSFUL_COMPLETION":
        prov_earn = P
        prov_dep_ret = D
        plat_s = F
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": P})
        if D > 0 and dep_esc:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": D})
        if F > 0 and fee_esc and plat_suc:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": plat_suc, "entry_type": "CREDIT", "amount_paise": F})
        dep_pending, dep_final, ord_next, task_next, pay_next = "RETURN_PENDING", "RETURNED", "SETTLED", "COMPLETED", "CONFIRMED"

    elif outcome == "PROVIDER_DEFAULT":
        req_ref = P + F
        req_comp = round_half_up_bps(D, comp_bps) if D > 0 else 0
        plat_d = D - req_comp
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": P})
        if F > 0 and fee_esc:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": F})
        if D > 0 and dep_esc:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            if req_comp > 0:
                entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": req_comp})
            if plat_d > 0 and plat_def:
                entries.append({"account_id": plat_def, "entry_type": "CREDIT", "amount_paise": plat_d})
        dep_pending, dep_final, ord_next, task_next, pay_next = "FORFEITURE_PENDING", "FORFEITED", "REFUNDED", "CANCELLED", "REFUNDED"

    elif outcome in ("NO_FAULT_CANCELLATION", "REQUESTER_CANCELLATION"):
        req_ref = P + F
        prov_dep_ret = D
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": P})
        if F > 0 and fee_esc:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": F})
        if D > 0 and dep_esc:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": D})
        dep_pending, dep_final, ord_next, task_next, pay_next = "RETURN_PENDING", "RETURNED", "REFUNDED", "CANCELLED", "REFUNDED"

    else:
        raise HTTPException(status_code=400, detail=f"Unsupported settlement outcome: {outcome}")

    if (P + D + F) != (prov_earn + prov_dep_ret + req_ref + req_comp + plat_s + plat_d):
        raise HTTPException(status_code=500, detail="Settlement conservation invariant violated")

    assert_transition("order", o["status"], ord_next)
    if pay_next != p["status"]:
        assert_transition("payment", p["status"], pay_next)
    if d["status"] != "NOT_REQUIRED":
        assert_transition("deposit", d["status"], dep_pending)
        assert_transition("deposit", dep_pending, dep_final)

    task_row = conn.execute("SELECT id, status FROM tasks WHERE id = %s FOR UPDATE", (o["task_id"],)).fetchone()
    if task_row and task_row["status"] != task_next:
        assert_transition("task", task_row["status"], task_next)
        conn.execute("UPDATE tasks SET status = %s, updated_at = NOW() WHERE id = %s", (task_next, task_row["id"]))

    tg_id = post_double_entry(
        conn,
        f"SETTLEMENT_{outcome}",
        f"Order {order_id} settlement: {outcome}",
        entries,
        order_id=order_id,
        policy_version=terms["financial_policy_version"],
        idempotency_key=idempotency_key,
    )

    s_row = conn.execute(
        """
        INSERT INTO settlements
          (order_id, outcome, provider_service_earnings_paise, provider_deposit_returned_paise,
           requester_refund_paise, requester_compensation_paise, platform_success_allocation_paise,
           platform_default_allocation_paise, transaction_group_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (order_id, outcome, prov_earn, prov_dep_ret, req_ref, req_comp, plat_s, plat_d, tg_id),
    ).fetchone()
    assert s_row is not None

    if req_ref + req_comp > 0:
        conn.execute(
            "INSERT INTO refunds (order_id, recipient_id, amount_paise, reason, transaction_group_id) VALUES (%s, %s, %s, %s, %s)",
            (order_id, o["requester_id"], req_ref + req_comp, f"Settlement: {outcome}", tg_id),
        )

    if d["status"] != "NOT_REQUIRED":
        conn.execute(
            "UPDATE security_deposits SET status = %s, resolved_at = NOW(), updated_at = NOW() WHERE order_id = %s",
            (dep_final, order_id),
        )
    if pay_next != p["status"]:
        conn.execute("UPDATE payments SET status = %s, updated_at = NOW() WHERE order_id = %s", (pay_next, order_id))
    conn.execute(
        "UPDATE orders SET status = %s, settled_at = NOW(), updated_at = NOW() WHERE id = %s",
        (ord_next, order_id),
    )
    conn.execute(
        "INSERT INTO order_status_history (order_id, from_status, to_status, reason) VALUES (%s, %s, %s, %s)",
        (order_id, o["status"], ord_next, f"Settled via {outcome}"),
    )

    if outcome in ("SUCCESSFUL_COMPLETION", "PROVIDER_DEFAULT"):
        update_reputation_stats(conn, str(o["provider_id"]), str(o["category_id"]))

    emit_notification(
        conn,
        str(o["requester_id"]),
        "SETTLEMENT_COMPLETED",
        "Simulated Settlement Complete",
        f"Outcome: {outcome}",
        {"orderId": order_id, "outcome": outcome},
        dedupe_key=f"set-req-{order_id}",
    )
    emit_notification(
        conn,
        str(o["provider_id"]),
        "SETTLEMENT_COMPLETED",
        "Simulated Settlement Complete",
        f"Outcome: {outcome}",
        {"orderId": order_id, "outcome": outcome},
        dedupe_key=f"set-prov-{order_id}",
    )
    enqueue_outbox_event(
        conn,
        event_type="ORDER_SETTLED",
        aggregate_type="ORDER",
        aggregate_id=order_id,
        payload={"orderId": order_id, "status": ord_next, "outcome": outcome},
        recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
    )
    return _row_to_settlement_dict(s_row)


def cancel_active_order(
    conn: psycopg.Connection[Any],
    order_id: str,
    actor: Dict[str, Any],
    *,
    no_fault: bool = True,
    reason: str = "Order cancelled",
) -> Dict[str, Any]:
    """
    Cancel an order safely:
    - Strictly blocks cancellation once COMPLETION_SUBMITTED (must confirm or dispute).
    - Releases ONLY actual committed amounts (including fees) before activation.
    - Executes full no-fault / requester settlement if both commitments already activated.
    """
    o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")
    if str(o["requester_id"]) != actor["id"] and str(o["provider_id"]) != actor["id"] and actor["role"] != "ADMIN":
        raise HTTPException(status_code=403, detail="Unauthorized cancellation")

    if o["status"] in ("COMPLETION_SUBMITTED", "COMPLETED", "DISPUTED", "SETTLED", "REFUNDED", "EXPIRED", "CANCELLED"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel order in status {o['status']}; use completion confirmation or dispute resolution",
        )

    if o["status"] in ("CONFIRMED", "IN_PROGRESS"):
        is_provider = str(o["provider_id"]) == actor["id"]
        if is_provider and not no_fault:
            # Provider explicitly withdraws from a committed booking: confirmed provider default
            # (requester refunded + compensated from the forfeited deposit).
            outcome = "PROVIDER_DEFAULT"
        elif o["status"] == "IN_PROGRESS" and actor["role"] != "ADMIN":
            # Once service has started neither side can unilaterally unwind it penalty-free:
            # the provider may withdraw (deposit forfeited); otherwise use completion or a dispute.
            raise HTTPException(
                status_code=409,
                detail=(
                    "Service already started: the provider can submit completion or withdraw "
                    "(noFault=false, forfeits the simulated deposit); either party can open a dispute"
                ),
            )
        else:
            outcome = "NO_FAULT_CANCELLATION" if no_fault else "REQUESTER_CANCELLATION"
        settlement = execute_settlement(conn, order_id, outcome, f"settle-cancel-{order_id}")
        conn.execute(
            "UPDATE orders SET cancelled_by = %s, cancellation_reason = %s WHERE id = %s",
            (actor["id"], reason, order_id),
        )
        return {"orderId": order_id, "status": "REFUNDED", "outcome": outcome, "settlement": settlement}

    # RESERVED or AWAITING_COMMITMENTS: release ONLY actual committed funds
    assert_transition("order", o["status"], "CANCELLED")
    released = release_incomplete_commitments(conn, o, tx_prefix="CANCEL", reason=reason)
    conn.execute(
        "UPDATE orders SET status = 'CANCELLED', cancelled_by = %s, cancellation_reason = %s, updated_at = NOW() WHERE id = %s",
        (actor["id"], reason, order_id),
    )
    conn.execute(
        "INSERT INTO order_status_history (order_id, from_status, to_status, actor_id, reason) VALUES (%s, %s, 'CANCELLED', %s, %s)",
        (order_id, o["status"], actor["id"], reason),
    )

    task = conn.execute("SELECT id, status, expires_at FROM tasks WHERE id = %s FOR UPDATE", (o["task_id"],)).fetchone()
    reopened = False
    if task:
        if task["expires_at"] > datetime.now(timezone.utc):
            assert_transition("task", task["status"], "OPEN")
            conn.execute("UPDATE tasks SET status = 'OPEN', updated_at = NOW() WHERE id = %s", (task["id"],))
            reopened = True
        else:
            assert_transition("task", task["status"], "EXPIRED")
            conn.execute("UPDATE tasks SET status = 'EXPIRED', updated_at = NOW() WHERE id = %s", (task["id"],))

    enqueue_outbox_event(
        conn,
        event_type="ORDER_CANCELLED",
        aggregate_type="ORDER",
        aggregate_id=order_id,
        payload={"orderId": order_id, "status": "CANCELLED", "taskReopened": reopened, **released},
        recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
    )
    return {"orderId": order_id, "status": "CANCELLED", "taskReopened": reopened, **released}
