"""Double-entry integer-paise simulated ledger, settlements, reputation & notifications."""
import asyncio
import json
import sqlite3
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from app.config import settings
from app.core.security import iso_now, round_half_up_bps

SSE_QUEUES: Dict[str, List[asyncio.Queue]] = {}
SSE_LOOP: Optional[asyncio.AbstractEventLoop] = None


def set_sse_loop(loop: asyncio.AbstractEventLoop) -> None:
    global SSE_LOOP
    SSE_LOOP = loop


def ensure_account(
    conn: sqlite3.Connection,
    code: str,
    acct_type: str,
    owner_user_id: Optional[str] = None,
    order_id: Optional[str] = None,
) -> str:
    row = conn.execute("SELECT id FROM simulated_accounts WHERE account_code = ?", (code,)).fetchone()
    if row:
        return row["id"]
    aid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO simulated_accounts (id, account_code, owner_user_id, order_id, account_type, balance_paise, is_simulated, created_at) VALUES (?,?,?,?,?,0,1,?)",
        (aid, code, owner_user_id, order_id, acct_type, iso_now()),
    )
    return aid


def post_double_entry(
    conn: sqlite3.Connection,
    tx_type: str,
    description: str,
    entries: List[Dict[str, Any]],
    order_id: Optional[str] = None,
    policy_version: str = "v1",
    idempotency_key: Optional[str] = None,
) -> str:
    if idempotency_key:
        existing = conn.execute("SELECT id FROM transaction_groups WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
        if existing:
            return existing["id"]

    total_debits = sum(e["amount_paise"] for e in entries if e["entry_type"] == "DEBIT")
    total_credits = sum(e["amount_paise"] for e in entries if e["entry_type"] == "CREDIT")
    if total_debits <= 0 or total_debits != total_credits:
        raise HTTPException(status_code=500, detail=f"Unbalanced ledger transaction: debits={total_debits}, credits={total_credits}")

    tg_id = str(uuid.uuid4())
    now = iso_now()
    conn.execute(
        "INSERT INTO transaction_groups (id, order_id, transaction_type, policy_version, idempotency_key, description, created_at) VALUES (?,?,?,?,?,?,?)",
        (tg_id, order_id, tx_type, policy_version, idempotency_key, description, now),
    )

    for e in entries:
        amt = int(e["amount_paise"])
        if amt <= 0:
            continue
        acct = conn.execute("SELECT id, account_type, balance_paise FROM simulated_accounts WHERE id = ?", (e["account_id"],)).fetchone()
        if not acct:
            raise HTTPException(status_code=500, detail="Ledger account missing")
        delta = amt if e["entry_type"] == "CREDIT" else -amt
        new_bal = acct["balance_paise"] + delta
        if acct["account_type"] == "USER_AVAILABLE" and new_bal < 0:
            raise HTTPException(status_code=400, detail="Insufficient simulated balance (negative balance prevented)")
        conn.execute("UPDATE simulated_accounts SET balance_paise = ? WHERE id = ?", (new_bal, acct["id"]))
        conn.execute(
            "INSERT INTO ledger_entries (id, transaction_group_id, order_id, account_id, entry_type, amount_paise, created_at) VALUES (?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), tg_id, order_id, acct["id"], e["entry_type"], amt, now),
        )
    return tg_id


def emit_notification(
    conn: sqlite3.Connection,
    user_id: str,
    event_type: str,
    title: str,
    body: str,
    payload: Dict[str, Any],
    dedupe_key: Optional[str] = None,
) -> None:
    nid = str(uuid.uuid4())
    now = iso_now()
    conn.execute(
        "INSERT OR IGNORE INTO notifications (id, user_id, event_type, dedupe_key, title, body, payload, is_read, created_at) VALUES (?,?,?,?,?,?,?,0,?)",
        (nid, user_id, event_type, dedupe_key, title, body, json.dumps(payload), now),
    )
    event = {"id": nid, "eventType": event_type, "title": title, "body": body, "payload": payload, "createdAt": now}
    if SSE_LOOP and user_id in SSE_QUEUES:
        for q in list(SSE_QUEUES.get(user_id, [])):
            SSE_LOOP.call_soon_threadsafe(q.put_nowait, event)


def update_reputation_stats(conn: sqlite3.Connection, provider_id: str, category_id: str) -> None:
    now = iso_now()
    row = conn.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(AVG(rating), 0) AS avg_r FROM reviews WHERE reviewed_user_id = ? AND category_id = ? AND moderation_status = 'PUBLISHED'",
        (provider_id, category_id),
    ).fetchone()
    v = int(row["cnt"])
    r = float(row["avg_r"])
    bayesian = (v * r + settings.BAYESIAN_M * settings.BAYESIAN_C) / (v + settings.BAYESIAN_M) if v > 0 else settings.BAYESIAN_C

    comp_cnt = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND category_id = ? AND status = 'SETTLED' AND id IN (SELECT order_id FROM settlements WHERE outcome = 'SUCCESSFUL_COMPLETION')",
        (provider_id, category_id),
    ).fetchone()["c"])
    def_cnt = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND category_id = ? AND id IN (SELECT order_id FROM settlements WHERE outcome = 'PROVIDER_DEFAULT')",
        (provider_id, category_id),
    ).fetchone()["c"])
    disp_cnt = int(conn.execute(
        "SELECT COUNT(*) AS c FROM disputes d JOIN orders o ON o.id = d.order_id WHERE o.provider_id = ? AND o.category_id = ?",
        (provider_id, category_id),
    ).fetchone()["c"])
    reliability = (comp_cnt + settings.RELIABILITY_ALPHA) / (comp_cnt + def_cnt + settings.RELIABILITY_ALPHA + settings.RELIABILITY_BETA)

    conn.execute(
        """INSERT INTO provider_category_statistics
           (provider_id, category_id, avg_rating, bayesian_rating, review_count, completed_order_count, confirmed_default_count, dispute_count, completion_reliability, last_service_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(provider_id, category_id) DO UPDATE SET
             avg_rating=excluded.avg_rating, bayesian_rating=excluded.bayesian_rating,
             review_count=excluded.review_count, completed_order_count=excluded.completed_order_count,
             confirmed_default_count=excluded.confirmed_default_count, dispute_count=excluded.dispute_count,
             completion_reliability=excluded.completion_reliability, last_service_at=excluded.last_service_at,
             updated_at=excluded.updated_at""",
        (provider_id, category_id, round(r, 4), round(bayesian, 4), v, comp_cnt, def_cnt, disp_cnt, round(reliability, 4), now, now),
    )

    ov = conn.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(AVG(rating), 0) AS avg_r FROM reviews WHERE reviewed_user_id = ? AND moderation_status = 'PUBLISHED'",
        (provider_id,),
    ).fetchone()
    tot_comp = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND id IN (SELECT order_id FROM settlements WHERE outcome = 'SUCCESSFUL_COMPLETION')",
        (provider_id,),
    ).fetchone()["c"])
    tot_def = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND id IN (SELECT order_id FROM settlements WHERE outcome = 'PROVIDER_DEFAULT')",
        (provider_id,),
    ).fetchone()["c"])
    ov_rel = (tot_comp + settings.RELIABILITY_ALPHA) / (tot_comp + tot_def + settings.RELIABILITY_ALPHA + settings.RELIABILITY_BETA)
    conn.execute(
        """INSERT INTO provider_reputation_statistics
           (provider_id, overall_avg_rating, overall_review_count, total_completed_orders, total_confirmed_defaults, overall_reliability, updated_at)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(provider_id) DO UPDATE SET
             overall_avg_rating=excluded.overall_avg_rating, overall_review_count=excluded.overall_review_count,
             total_completed_orders=excluded.total_completed_orders, total_confirmed_defaults=excluded.total_confirmed_defaults,
             overall_reliability=excluded.overall_reliability, updated_at=excluded.updated_at""",
        (provider_id, round(float(ov["avg_r"]), 4), int(ov["cnt"]), tot_comp, tot_def, round(ov_rel, 4), now),
    )


def execute_settlement(conn: sqlite3.Connection, order_id: str, outcome: str, idempotency_key: str) -> Dict[str, Any]:
    existing = conn.execute("SELECT * FROM settlements WHERE order_id = ?", (order_id,)).fetchone()
    if existing:
        return dict(existing)

    o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
    P = int(terms["accepted_price_paise"])
    D = int(terms["deposit_amount_paise"])
    F = int(terms["success_commission_paise"])
    comp_bps = int(terms["compensation_bps"])

    req_acct = ensure_account(conn, f"USER:{o['requester_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["requester_id"])
    prov_acct = ensure_account(conn, f"USER:{o['provider_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["provider_id"])
    svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)
    dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id)
    fee_esc = ensure_account(conn, f"ORDER:{order_id}:FEE_ESCROW", "ORDER_FEE_ESCROW", order_id=order_id)
    plat_suc = ensure_account(conn, "PLATFORM:SUCCESS_FEE", "PLATFORM_SUCCESS_FEE")
    plat_def = ensure_account(conn, "PLATFORM:DEFAULT_ALLOCATION", "PLATFORM_DEFAULT_ALLOCATION")

    entries: List[Dict[str, Any]] = []
    prov_earn = prov_dep_ret = req_ref = req_comp = plat_s = plat_d = 0

    if outcome == "SUCCESSFUL_COMPLETION":
        prov_earn = P
        prov_dep_ret = D
        plat_s = F
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": P})
        if D > 0:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": D})
        if F > 0:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": plat_suc, "entry_type": "CREDIT", "amount_paise": F})
        dep_next, ord_next, task_next = "RETURNED", "SETTLED", "COMPLETED"

    elif outcome == "PROVIDER_DEFAULT":
        req_ref = P + F
        req_comp = round_half_up_bps(D, comp_bps)
        plat_d = D - req_comp
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": P})
        if F > 0:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": F})
        if D > 0:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            if req_comp > 0:
                entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": req_comp})
            if plat_d > 0:
                entries.append({"account_id": plat_def, "entry_type": "CREDIT", "amount_paise": plat_d})
        dep_next, ord_next, task_next = "FORFEITED", "REFUNDED", "CANCELLED"

    elif outcome in ("NO_FAULT_CANCELLATION", "REQUESTER_CANCELLATION"):
        req_ref = P + F
        prov_dep_ret = D
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": P})
        if F > 0:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": F})
        if D > 0:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": D})
        dep_next, ord_next, task_next = "RETURNED", "REFUNDED", "CANCELLED"
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported settlement outcome: {outcome}")

    assert (P + D + F) == (prov_earn + prov_dep_ret + req_ref + req_comp + plat_s + plat_d), "Conservation invariant failed"

    tg_id = post_double_entry(
        conn, f"SETTLEMENT_{outcome}", f"Order {order_id} settlement: {outcome}",
        entries, order_id=order_id, policy_version=terms["financial_policy_version"], idempotency_key=idempotency_key,
    )
    now = iso_now()
    sid = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO settlements (id, order_id, outcome, provider_service_earnings_paise, provider_deposit_returned_paise,
           requester_refund_paise, requester_compensation_paise, platform_success_allocation_paise, platform_default_allocation_paise,
           transaction_group_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (sid, order_id, outcome, prov_earn, prov_dep_ret, req_ref, req_comp, plat_s, plat_d, tg_id, now),
    )
    conn.execute("UPDATE security_deposits SET status = ?, resolved_at = ? WHERE order_id = ?", (dep_next, now, order_id))
    conn.execute("UPDATE payments SET status = ? WHERE order_id = ?", ("CONFIRMED" if outcome == "SUCCESSFUL_COMPLETION" else "REFUNDED", order_id))
    conn.execute("UPDATE orders SET status = ?, settled_at = ?, updated_at = ? WHERE id = ?", (ord_next, now, now, order_id))
    conn.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?", (task_next, now, o["task_id"]))
    conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, reason, created_at) VALUES (?,?,?,?,?,?)",
                 (str(uuid.uuid4()), order_id, o["status"], ord_next, f"Settled via {outcome}", now))

    if outcome in ("SUCCESSFUL_COMPLETION", "PROVIDER_DEFAULT"):
        update_reputation_stats(conn, o["provider_id"], o["category_id"])

    emit_notification(conn, o["requester_id"], "SETTLEMENT_COMPLETED", "Simulated Settlement Complete", f"Outcome: {outcome}", {"orderId": order_id, "outcome": outcome}, dedupe_key=f"set-req-{order_id}")
    emit_notification(conn, o["provider_id"], "SETTLEMENT_COMPLETED", "Simulated Settlement Complete", f"Outcome: {outcome}", {"orderId": order_id, "outcome": outcome}, dedupe_key=f"set-prov-{order_id}")
    return dict(conn.execute("SELECT * FROM settlements WHERE id = ?", (sid,)).fetchone())
