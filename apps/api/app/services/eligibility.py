"""
Single Authoritative Marketplace Eligibility & Visibility Service.
Consistently applied across: discovery feed, task details, provider recommendations,
provider invitations, atomic task acceptance, and realtime event targeting.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import psycopg
from fastapi import HTTPException

ACTIVE_ORDER_STATUSES = (
    "RESERVED",
    "AWAITING_COMMITMENTS",
    "CONFIRMED",
    "IN_PROGRESS",
    "COMPLETION_SUBMITTED",
)


def parse_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def assert_account_eligible(user: Dict[str, Any], *, require_verified: bool = True) -> None:
    if not user.get("is_active", False):
        raise HTTPException(status_code=403, detail="Account has been disabled")
    if user.get("marketplace_restricted", False):
        raise HTTPException(status_code=403, detail="Account is restricted from marketplace operations")
    if require_verified and user.get("verification_status") != "VERIFIED":
        raise HTTPException(status_code=403, detail="Only verified student accounts may perform this action")


def check_task_visible_reason(
    conn: psycopg.Connection[Any],
    task: Dict[str, Any],
    user: Dict[str, Any],
) -> Optional[str]:
    """Return None if visible to `user`, else a clear denial reason."""
    uid = str(user["id"])
    if user.get("role") == "ADMIN" or str(task["requester_id"]) == uid:
        return None

    assigned = conn.execute(
        "SELECT 1 FROM orders WHERE task_id = %s AND provider_id = %s",
        (task["id"], uid),
    ).fetchone()
    if assigned:
        return None

    if task["status"] != "OPEN":
        return f"Task is not open (status={task['status']})"
    if parse_utc(task["expires_at"]) <= datetime.now(timezone.utc):
        return "Task has expired"

    blk = conn.execute(
        """
        SELECT 1 FROM blocked_users
        WHERE (blocker_id = %s AND blocked_id = %s)
           OR (blocker_id = %s AND blocked_id = %s)
        """,
        (uid, task["requester_id"], task["requester_id"], uid),
    ).fetchone()
    if blk:
        return "Task is not accessible due to user block"

    scope = task["visibility_scope"]
    user_college_id = str(user["college_id"])
    task_college_id = str(task["college_id"])

    if scope == "SAME_COLLEGE" and task_college_id != user_college_id:
        return "Task visibility is restricted to the requester's college"
    if scope == "SELECTED_COLLEGES":
        if task_college_id != user_college_id:
            sel = conn.execute(
                "SELECT 1 FROM task_visibility WHERE task_id = %s AND college_id = %s",
                (task["id"], user_college_id),
            ).fetchone()
            if not sel:
                return "Task visibility is restricted to selected colleges"
    if scope == "CITY_WIDE":
        t_city = conn.execute("SELECT city FROM colleges WHERE id = %s", (task_college_id,)).fetchone()
        u_city = conn.execute("SELECT city FROM colleges WHERE id = %s", (user_college_id,)).fetchone()
        if not t_city or not u_city or t_city["city"] != u_city["city"]:
            return "Task visibility is restricted to the requester's city"

    return None


def assert_task_visible(conn: psycopg.Connection[Any], task: Dict[str, Any], user: Dict[str, Any]) -> None:
    reason = check_task_visible_reason(conn, task, user)
    if reason:
        status_code = 409 if ("expired" in reason.lower() or "not open" in reason.lower()) else 403
        raise HTTPException(status_code=status_code, detail=reason)


def check_provider_booking_eligibility(
    conn: psycopg.Connection[Any],
    task: Dict[str, Any],
    provider: Dict[str, Any],
) -> None:
    """
    Validate ALL hard provider eligibility requirements before recommending, inviting,
    or atomically accepting a task. Never substitutes low matching scores for hard rules.
    """
    assert_account_eligible(provider, require_verified=True)
    pid = str(provider["id"])

    if str(task["requester_id"]) == pid:
        raise HTTPException(status_code=403, detail="Cannot accept or be invited to your own request")

    if task["status"] != "OPEN":
        raise HTTPException(status_code=409, detail="Task has already been reserved or is no longer open")
    if parse_utc(task["expires_at"]) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="Task has expired")

    assert_task_visible(conn, task, provider)

    # Category must be active and support service mode
    cat = conn.execute("SELECT is_active, supports_remote FROM categories WHERE id = %s", (task["category_id"],)).fetchone()
    if not cat or not cat["is_active"]:
        raise HTTPException(status_code=409, detail="Service category is no longer active")
    if task["service_mode"] == "REMOTE" and not cat["supports_remote"]:
        raise HTTPException(status_code=400, detail="Category does not support REMOTE fulfillment")

    # Service mode vs provider availability status
    avail = provider.get("availability_status", "UNAVAILABLE")
    if avail in ("UNAVAILABLE", "BUSY"):
        raise HTTPException(status_code=409, detail=f"Provider availability status is {avail}; set AVAILABLE to accept requests")
    if avail == "REMOTE_ONLY" and task["service_mode"] != "REMOTE":
        raise HTTPException(status_code=409, detail="Provider is set to REMOTE_ONLY for on-campus/hybrid requests")

    start_dt = parse_utc(task["preferred_start_at"])
    end_dt = start_dt + timedelta(minutes=int(task["estimated_duration_minutes"]))

    # Explicit availability windows: if provider configured windows, booking must fit inside one
    has_windows = conn.execute(
        "SELECT 1 FROM user_availability WHERE user_id = %s LIMIT 1",
        (pid,),
    ).fetchone()
    if has_windows:
        covers = conn.execute(
            """
            SELECT 1 FROM user_availability
            WHERE user_id = %s AND start_at <= %s AND end_at >= %s
            LIMIT 1
            """,
            (pid, start_dt, end_dt),
        ).fetchone()
        if not covers:
            raise HTTPException(status_code=409, detail="Requested schedule falls outside provider's configured availability windows")

    # Max concurrent active commitments
    max_conc = int(provider.get("max_concurrent_commitments") or 2)
    active_cnt_row = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM orders
        WHERE provider_id = %s AND status = ANY(%s)
        """,
        (pid, list(ACTIVE_ORDER_STATUSES)),
    ).fetchone()
    if active_cnt_row and int(active_cnt_row["cnt"]) >= max_conc:
        raise HTTPException(status_code=409, detail="Provider has reached maximum concurrent active commitments")

    # Interval-overlap conflict check (start_a < end_b AND start_b < end_a)
    overlap = conn.execute(
        """
        SELECT id FROM orders
        WHERE provider_id = %s
          AND status = ANY(%s)
          AND scheduled_start_at < %s
          AND scheduled_end_at > %s
        LIMIT 1
        """,
        (pid, list(ACTIVE_ORDER_STATUSES), end_dt, start_dt),
    ).fetchone()
    if overlap:
        raise HTTPException(status_code=409, detail="Provider has an overlapping active booking")
