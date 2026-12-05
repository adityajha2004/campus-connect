"""
Durable PostgreSQL worker for:
1. Expiring overdue reservations (`RESERVED` / `AWAITING_COMMITMENTS`), releasing ONLY actual
   committed funds (including optional requester fees), and reopening valid tasks.
2. Expiring overdue `OPEN` tasks.
3. Tracking completion-review deadlines without wrongly penalizing providers for requester silence:
   the requester is reminded at the deadline, and if they stay silent for the configured grace
   period the order is auto-confirmed (settled as a successful completion) so provider earnings
   are never frozen indefinitely. Open disputes always take precedence.
Safe for concurrent multi-worker execution via `FOR UPDATE SKIP LOCKED`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict

import psycopg

from app.config import settings
from app.core.state_machines import assert_transition
from app.services.events import emit_notification, enqueue_outbox_event
from app.services.settlements import execute_settlement, release_incomplete_commitments


def expire_overdue_reservations_and_tasks(
    conn: psycopg.Connection[Any],
    *,
    batch_size: int = 50,
) -> Dict[str, int]:
    now = datetime.now(timezone.utc)
    expired_orders = 0
    reopened_tasks = 0

    overdue_orders = conn.execute(
        """
        SELECT * FROM orders
        WHERE status IN ('RESERVED', 'AWAITING_COMMITMENTS')
          AND reservation_expires_at <= %s
        ORDER BY reservation_expires_at ASC
        LIMIT %s
        FOR UPDATE SKIP LOCKED
        """,
        (now, batch_size),
    ).fetchall()

    for o in overdue_orders:
        oid = str(o["id"])
        assert_transition("order", o["status"], "EXPIRED")
        release_incomplete_commitments(
            conn,
            o,
            tx_prefix="RESERVATION_EXPIRED",
            reason="Reservation window expired before both commitments confirmed",
        )

        conn.execute("UPDATE orders SET status = 'EXPIRED', updated_at = NOW() WHERE id = %s", (oid,))
        conn.execute(
            """
            INSERT INTO order_status_history (order_id, from_status, to_status, reason)
            VALUES (%s, %s, 'EXPIRED', 'Reservation window expired before both commitments confirmed')
            """,
            (oid, o["status"]),
        )
        expired_orders += 1

        task = conn.execute(
            "SELECT id, status, expires_at FROM tasks WHERE id = %s FOR UPDATE",
            (o["task_id"],),
        ).fetchone()
        if task:
            if task["expires_at"] > now:
                assert_transition("task", task["status"], "OPEN")
                conn.execute("UPDATE tasks SET status = 'OPEN', updated_at = NOW() WHERE id = %s", (task["id"],))
                reopened_tasks += 1
            else:
                assert_transition("task", task["status"], "EXPIRED")
                conn.execute("UPDATE tasks SET status = 'EXPIRED', updated_at = NOW() WHERE id = %s", (task["id"],))

        emit_notification(
            conn,
            str(o["requester_id"]),
            "RESERVATION_EXPIRED",
            "Reservation Expired",
            "Dual commitments were not completed in time. Any confirmed amount has been released.",
            {"orderId": oid},
            dedupe_key=f"exp-req-{oid}",
        )
        emit_notification(
            conn,
            str(o["provider_id"]),
            "RESERVATION_EXPIRED",
            "Reservation Expired",
            "Dual commitments were not completed in time. Any confirmed deposit has been released.",
            {"orderId": oid},
            dedupe_key=f"exp-prov-{oid}",
        )
        enqueue_outbox_event(
            conn,
            event_type="RESERVATION_EXPIRED",
            aggregate_type="ORDER",
            aggregate_id=oid,
            payload={"orderId": oid, "status": "EXPIRED", "taskId": str(o["task_id"])},
            recipient_user_ids=[str(o["requester_id"]), str(o["provider_id"])],
        )

    # Expire overdue OPEN tasks in bounded batches
    expired_tasks_rows = conn.execute(
        """
        WITH target AS (
          SELECT id, requester_id FROM tasks
          WHERE status = 'OPEN' AND expires_at <= %s
          ORDER BY expires_at ASC
          LIMIT %s
          FOR UPDATE SKIP LOCKED
        )
        UPDATE tasks t
        SET status = 'EXPIRED', updated_at = NOW()
        FROM target
        WHERE t.id = target.id
        RETURNING t.id, t.requester_id
        """,
        (now, batch_size),
    ).fetchall()
    for row in expired_tasks_rows:
        enqueue_outbox_event(
            conn,
            event_type="TASK_EXPIRED",
            aggregate_type="TASK",
            aggregate_id=str(row["id"]),
            payload={"taskId": str(row["id"]), "status": "EXPIRED"},
            recipient_user_ids=[str(row["requester_id"])],
        )

    # Completion-review deadline reminders / admin escalation (NEVER penalizes provider for requester silence)
    review_overdue = conn.execute(
        """
        SELECT id, requester_id, provider_id, completion_review_deadline_at FROM orders
        WHERE status = 'COMPLETION_SUBMITTED'
          AND completion_review_deadline_at IS NOT NULL
          AND completion_review_deadline_at <= %s
        ORDER BY completion_review_deadline_at ASC
        LIMIT %s
        FOR UPDATE SKIP LOCKED
        """,
        (now, batch_size),
    ).fetchall()
    review_reminders = 0
    auto_confirmed = 0
    grace = settings.COMPLETION_AUTO_CONFIRM_GRACE_SEC
    for r in review_overdue:
        oid = str(r["id"])
        if grace > 0 and r["completion_review_deadline_at"] + timedelta(seconds=grace) <= now:
            conn.execute("UPDATE orders SET completed_at = NOW(), updated_at = NOW() WHERE id = %s", (oid,))
            execute_settlement(conn, oid, "SUCCESSFUL_COMPLETION", f"settle-success-{oid}")
            emit_notification(
                conn,
                str(r["requester_id"]),
                "ORDER_AUTO_CONFIRMED",
                "Order Auto-Confirmed",
                "The review window and grace period elapsed without a response, so the order was confirmed automatically.",
                {"orderId": oid},
                dedupe_key=f"auto-conf-req-{oid}",
            )
            auto_confirmed += 1
            continue
        notif = emit_notification(
            conn,
            str(r["requester_id"]),
            "COMPLETION_REVIEW_DEADLINE_REACHED",
            "Completion Review Deadline Reached",
            "Please confirm completion or open a dispute for admin review.",
            {"orderId": oid},
            dedupe_key=f"rev-dead-req-{oid}",
        )
        if notif:
            review_reminders += 1
        emit_notification(
            conn,
            str(r["provider_id"]),
            "COMPLETION_REVIEW_DEADLINE_REACHED",
            "Completion Review Pending",
            "Review window elapsed; requester or admin review is pending without provider penalty.",
            {"orderId": oid},
            dedupe_key=f"rev-dead-prov-{oid}",
        )

    return {
        "expiredOrders": expired_orders,
        "reopenedTasks": reopened_tasks,
        "expiredTasks": len(expired_tasks_rows),
        "reviewDeadlinesNotified": review_reminders,
        "autoConfirmedOrders": auto_confirmed,
    }
