"""Worker that expires overdue reservations (releasing single-sided commitments) and expired open tasks."""
import sqlite3
import uuid
from typing import Dict

from app.core.security import iso_now
from app.services.ledger import emit_notification, ensure_account, post_double_entry


def expire_overdue_reservations_and_tasks(conn: sqlite3.Connection) -> Dict[str, int]:
    """
    Runs inside an active BEGIN IMMEDIATE transaction.
    1. Expires AWAITING_COMMITMENTS orders past reservation_expires_at, releasing any
       single-sided confirmed payment or deposit via balanced double-entry ledger,
       and reopens the task if the task itself has not expired.
    2. Expires OPEN tasks past expires_at.
    """
    now = iso_now()
    expired_orders = 0
    reopened_tasks = 0

    overdue_orders = conn.execute(
        "SELECT * FROM orders WHERE status IN ('RESERVED','AWAITING_COMMITMENTS') AND reservation_expires_at <= ?",
        (now,),
    ).fetchall()

    for o in overdue_orders:
        oid = o["id"]
        p = conn.execute("SELECT * FROM payments WHERE order_id = ?", (oid,)).fetchone()
        d = conn.execute("SELECT * FROM security_deposits WHERE order_id = ?", (oid,)).fetchone()

        if p and p["status"] == "CONFIRMED":
            req_acct = ensure_account(conn, f"USER:{o['requester_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["requester_id"])
            svc_esc = ensure_account(conn, f"ORDER:{oid}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=oid)
            post_double_entry(
                conn, "RESERVATION_EXPIRED_RELEASE_PAYMENT",
                f"Release requester payment after reservation expiry for order {oid}",
                [
                    {"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": p["amount_paise"]},
                    {"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": p["amount_paise"]},
                ],
                order_id=oid, idempotency_key=f"exp-rel-pay-{oid}",
            )
            conn.execute("UPDATE payments SET status = 'RELEASED' WHERE order_id = ?", (oid,))

        if d and d["status"] == "HELD_IN_SIMULATION":
            prov_acct = ensure_account(conn, f"USER:{o['provider_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["provider_id"])
            dep_esc = ensure_account(conn, f"ORDER:{oid}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=oid)
            post_double_entry(
                conn, "RESERVATION_EXPIRED_RELEASE_DEPOSIT",
                f"Release provider deposit after reservation expiry for order {oid}",
                [
                    {"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": d["amount_paise"]},
                    {"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": d["amount_paise"]},
                ],
                order_id=oid, idempotency_key=f"exp-rel-dep-{oid}",
            )
            conn.execute("UPDATE security_deposits SET status = 'RELEASED', resolved_at = ? WHERE order_id = ?", (now, oid))

        conn.execute("UPDATE orders SET status = 'EXPIRED', updated_at = ? WHERE id = ?", (now, oid))
        conn.execute(
            "INSERT INTO order_status_history (id, order_id, from_status, to_status, reason, created_at) VALUES (?,?,?,?,?,?)",
            (str(uuid.uuid4()), oid, o["status"], "EXPIRED", "Reservation window expired before both commitments confirmed", now),
        )
        expired_orders += 1

        task = conn.execute("SELECT id, expires_at FROM tasks WHERE id = ?", (o["task_id"],)).fetchone()
        if task and task["expires_at"] > now:
            conn.execute("UPDATE tasks SET status = 'OPEN', updated_at = ? WHERE id = ?", (now, task["id"]))
            reopened_tasks += 1
        elif task:
            conn.execute("UPDATE tasks SET status = 'EXPIRED', updated_at = ? WHERE id = ?", (now, task["id"]))

        emit_notification(conn, o["requester_id"], "RESERVATION_EXPIRED", "Reservation Expired", "Dual commitments were not completed in time. Any confirmed amount has been released.", {"orderId": oid}, dedupe_key=f"exp-req-{oid}")
        emit_notification(conn, o["provider_id"], "RESERVATION_EXPIRED", "Reservation Expired", "Dual commitments were not completed in time. Any confirmed deposit has been released.", {"orderId": oid}, dedupe_key=f"exp-prov-{oid}")

    cur = conn.execute("UPDATE tasks SET status = 'EXPIRED', updated_at = ? WHERE status = 'OPEN' AND expires_at <= ?", (now, now))
    return {"expiredOrders": expired_orders, "reopenedTasks": reopened_tasks, "expiredTasks": cur.rowcount}
