"""
Service Request Lifecycle, Dynamic Pricing, Provider Invitations & Atomic PostgreSQL Acceptance.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.config import settings
from app.core.idempotency import begin_idempotency, complete_idempotency
from app.core.security import format_inr, get_current_user
from app.core.state_machines import assert_transition
from app.database import db
from app.services.eligibility import (
    assert_account_eligible,
    assert_task_visible,
    check_provider_booking_eligibility,
    parse_utc,
)
from app.services.events import emit_notification, enqueue_outbox_event
from app.services.matching import get_matching_feed, serialize_task_row
from app.services.pricing import compute_policy_snapshot, increase_task_price

router = APIRouter(prefix=f"{settings.API_PREFIX}/tasks", tags=["tasks"])

VALID_SERVICE_MODES = ("REMOTE", "ON_CAMPUS_SYNTHETIC", "HYBRID")
VALID_VISIBILITY_SCOPES = ("SAME_COLLEGE", "SELECTED_COLLEGES", "CITY_WIDE", "ALL_SUPPORTED_COLLEGES")


class CreateTaskReq(BaseModel):
    categoryId: str
    title: str = Field(min_length=5, max_length=140)
    description: str = Field(min_length=10, max_length=2000)
    requiredSkills: List[str] = []
    initialPricePaise: int = Field(ge=settings.MIN_PRICE_PAISE, le=settings.MAX_PRICE_PAISE)
    preferredStartAt: str
    estimatedDurationMinutes: int = Field(ge=15, le=480)
    completionDeadlineAt: str
    expiresAt: Optional[str] = None
    serviceMode: str = "REMOTE"
    visibilityScope: str = "SAME_COLLEGE"
    selectedCollegeIds: List[str] = []
    categoryFields: Dict[str, Any] = {}


class UpdateTaskReq(BaseModel):
    title: Optional[str] = Field(default=None, min_length=5, max_length=140)
    description: Optional[str] = Field(default=None, min_length=10, max_length=2000)
    requiredSkills: Optional[List[str]] = None
    preferredStartAt: Optional[str] = None
    estimatedDurationMinutes: Optional[int] = Field(default=None, ge=15, le=480)
    completionDeadlineAt: Optional[str] = None
    visibilityScope: Optional[str] = None
    selectedCollegeIds: Optional[List[str]] = None
    categoryFields: Optional[Dict[str, Any]] = None


class IncreasePriceReq(BaseModel):
    newPricePaise: int = Field(ge=settings.MIN_PRICE_PAISE, le=settings.MAX_PRICE_PAISE)
    expectedPriceVersion: int = Field(ge=1)


class InviteProviderReq(BaseModel):
    providerId: str


class AcceptTaskReq(BaseModel):
    expectedPriceVersion: int = Field(ge=1)
    idempotencyKey: str = Field(min_length=6, max_length=128)


def _validate_prohibited_content(title: str, description: str) -> None:
    combined = f"{title} {description}".lower()
    for kw in settings.PROHIBITED_KEYWORDS:
        if kw in combined:
            raise HTTPException(status_code=400, detail=f"Prohibited service request content: '{kw}'")


def _validate_schedule(start_dt: datetime, duration_mins: int, deadline_dt: datetime, expires_dt: datetime) -> None:
    if deadline_dt < start_dt + timedelta(minutes=duration_mins):
        raise HTTPException(
            status_code=400,
            detail="completionDeadlineAt must accommodate preferredStartAt + estimatedDurationMinutes",
        )
    if expires_dt <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="expiresAt must be in the future")


def _validate_category_fields(
    conn: psycopg.Connection[Any],
    category_id: str,
    service_mode: str,
    category_fields: Dict[str, Any],
) -> None:
    cat = conn.execute("SELECT * FROM categories WHERE id = %s AND is_active = TRUE", (category_id,)).fetchone()
    if not cat:
        raise HTTPException(status_code=400, detail="Invalid or inactive categoryId")
    if service_mode == "REMOTE" and not cat["supports_remote"]:
        raise HTTPException(status_code=400, detail="Selected category does not support REMOTE fulfillment")
    req_defs = conn.execute(
        "SELECT field_key, is_required FROM category_fields WHERE category_id = %s",
        (category_id,),
    ).fetchall()
    for fd in req_defs:
        if fd["is_required"] and not category_fields.get(fd["field_key"]):
            raise HTTPException(status_code=400, detail=f"Missing required category field: {fd['field_key']}")


def _validate_selected_colleges(
    conn: psycopg.Connection[Any],
    scope: str,
    selected_ids: List[str],
) -> List[str]:
    if scope != "SELECTED_COLLEGES":
        return []
    unique_ids = list(dict.fromkeys(str(c) for c in selected_ids if c))
    if not unique_ids:
        raise HTTPException(status_code=400, detail="selectedCollegeIds is required for SELECTED_COLLEGES scope")
    rows = conn.execute(
        "SELECT id FROM colleges WHERE id = ANY(%s::uuid[]) AND is_active = TRUE",
        (unique_ids,),
    ).fetchall()
    found = {str(r["id"]) for r in rows}
    if len(found) != len(unique_ids):
        raise HTTPException(status_code=400, detail="One or more selectedCollegeIds are invalid or inactive")
    return unique_ids


def list_task_photos(conn: psycopg.Connection[Any], task_id: str) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, public_url, content_type, size_bytes, position, created_at
        FROM task_attachments WHERE task_id = %s ORDER BY position, created_at
        """,
        (task_id,),
    ).fetchall()
    return [
        {
            "id": str(r["id"]),
            "url": r["public_url"],
            "contentType": r["content_type"],
            "sizeBytes": int(r["size_bytes"]),
            "createdAt": r["created_at"].isoformat(),
        }
        for r in rows
    ]


def _hydrate_task(conn: psycopg.Connection[Any], task_row: Dict[str, Any]) -> Dict[str, Any]:
    tid = str(task_row["id"])
    meta = conn.execute(
        """
        SELECT c.name AS category_name, c.slug AS category_slug, col.name AS college_name,
               rp.display_name AS requester_name, rp.avatar_url AS requester_avatar_url,
               rp.verification_status AS requester_verification_status,
               NULLIF(rps.overall_avg_rating, 0) AS requester_rating,
               COALESCE((SELECT array_agg(skill ORDER BY skill) FROM task_required_skills WHERE task_id = %s), '{}') AS skills,
               COALESCE((SELECT array_agg(college_id::text) FROM task_visibility WHERE task_id = %s), '{}') AS vis
        FROM categories c, colleges col, profiles rp
        LEFT JOIN provider_reputation_statistics rps ON rps.provider_id = rp.id
        WHERE c.id = %s AND col.id = %s AND rp.id = %s
        """,
        (tid, tid, task_row["category_id"], task_row["college_id"], task_row["requester_id"]),
    ).fetchone()
    enriched = {**task_row, **({k: v for k, v in meta.items() if k not in ("skills", "vis")} if meta else {})}
    return serialize_task_row(
        enriched,
        required_skills=list(meta["skills"]) if meta else [],
        selected_college_ids=list(meta["vis"]) if meta else [],
        photos=list_task_photos(conn, tid),
    )


@router.post("")
def create_task(req: CreateTaskReq, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    assert_account_eligible(user, require_verified=True)
    _validate_prohibited_content(req.title, req.description)
    if req.serviceMode not in VALID_SERVICE_MODES:
        raise HTTPException(status_code=400, detail="Invalid serviceMode")
    if req.visibilityScope not in VALID_VISIBILITY_SCOPES:
        raise HTTPException(status_code=400, detail="Invalid visibilityScope")

    try:
        start_dt = parse_utc(req.preferredStartAt)
        dead_dt = parse_utc(req.completionDeadlineAt)
        exp_dt = parse_utc(req.expiresAt) if req.expiresAt else (datetime.now(timezone.utc) + timedelta(hours=24))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid ISO-8601 timestamp: {exc}") from exc

    _validate_schedule(start_dt, req.estimatedDurationMinutes, dead_dt, exp_dt)

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        _validate_category_fields(conn, req.categoryId, req.serviceMode, req.categoryFields)
        sel_colleges = _validate_selected_colleges(conn, req.visibilityScope, req.selectedCollegeIds)

        t_row = conn.execute(
            """
            INSERT INTO tasks
              (requester_id, category_id, college_id, title, description,
               initial_price_paise, current_price_paise, currency, price_version,
               preferred_start_at, estimated_duration_minutes, completion_deadline_at,
               expires_at, service_mode, visibility_scope,
               synthetic_zone_code, synthetic_lat, synthetic_lng, category_fields, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'INR', 1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'DRAFT')
            RETURNING *
            """,
            (
                user["id"],
                req.categoryId,
                user["college_id"],
                req.title.strip(),
                req.description.strip(),
                req.initialPricePaise,
                req.initialPricePaise,
                start_dt,
                req.estimatedDurationMinutes,
                dead_dt,
                exp_dt,
                req.serviceMode,
                req.visibilityScope,
                user.get("synthetic_zone_code"),
                user.get("synthetic_lat"),
                user.get("synthetic_lng"),
                Jsonb(req.categoryFields),
            ),
        ).fetchone()
        assert t_row is not None
        tid = str(t_row["id"])

        for s in req.requiredSkills[:15]:
            clean = s.strip().lower()
            if clean:
                conn.execute(
                    "INSERT INTO task_required_skills (task_id, skill) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (tid, clean[:40]),
                )
        for cid in sel_colleges:
            conn.execute(
                "INSERT INTO task_visibility (task_id, college_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (tid, cid),
            )
        return _hydrate_task(conn, t_row)

    return db.run_in_transaction(_tx)


@router.patch("/{task_id}")
def update_task(task_id: str, req: UpdateTaskReq, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """Allow requester to edit task requirements ONLY before acceptance (DRAFT or OPEN)."""

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        if str(task["requester_id"]) != user["id"]:
            raise HTTPException(status_code=403, detail="Only requester can edit task")
        if task["status"] not in ("DRAFT", "OPEN"):
            raise HTTPException(status_code=409, detail="Material task details cannot be edited after acceptance")

        new_title = req.title.strip() if req.title is not None else task["title"]
        new_desc = req.description.strip() if req.description is not None else task["description"]
        _validate_prohibited_content(new_title, new_desc)

        try:
            new_start = parse_utc(req.preferredStartAt) if req.preferredStartAt is not None else task["preferred_start_at"]
            new_dead = (
                parse_utc(req.completionDeadlineAt) if req.completionDeadlineAt is not None else task["completion_deadline_at"]
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid ISO-8601 timestamp: {exc}") from exc
        new_dur = req.estimatedDurationMinutes if req.estimatedDurationMinutes is not None else int(task["estimated_duration_minutes"])
        _validate_schedule(new_start, new_dur, new_dead, task["expires_at"])

        new_scope = req.visibilityScope or task["visibility_scope"]
        if new_scope not in VALID_VISIBILITY_SCOPES:
            raise HTTPException(status_code=400, detail="Invalid visibilityScope")

        new_cat_fields = req.categoryFields if req.categoryFields is not None else (task["category_fields"] or {})
        _validate_category_fields(conn, str(task["category_id"]), task["service_mode"], new_cat_fields)

        if req.selectedCollegeIds is not None or new_scope == "SELECTED_COLLEGES":
            cur_sel = (
                req.selectedCollegeIds
                if req.selectedCollegeIds is not None
                else [str(r["college_id"]) for r in conn.execute("SELECT college_id FROM task_visibility WHERE task_id = %s", (task_id,)).fetchall()]
            )
            sel_colleges = _validate_selected_colleges(conn, new_scope, cur_sel)
            conn.execute("DELETE FROM task_visibility WHERE task_id = %s", (task_id,))
            for cid in sel_colleges:
                conn.execute("INSERT INTO task_visibility (task_id, college_id) VALUES (%s, %s)", (task_id, cid))

        updated = conn.execute(
            """
            UPDATE tasks
            SET title = %s,
                description = %s,
                preferred_start_at = %s,
                estimated_duration_minutes = %s,
                completion_deadline_at = %s,
                visibility_scope = %s,
                category_fields = %s,
                version = version + 1,
                updated_at = NOW()
            WHERE id = %s
            RETURNING *
            """,
            (new_title, new_desc, new_start, new_dur, new_dead, new_scope, Jsonb(new_cat_fields), task_id),
        ).fetchone()
        assert updated is not None

        if req.requiredSkills is not None:
            conn.execute("DELETE FROM task_required_skills WHERE task_id = %s", (task_id,))
            for s in req.requiredSkills[:15]:
                clean = s.strip().lower()
                if clean:
                    conn.execute(
                        "INSERT INTO task_required_skills (task_id, skill) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (task_id, clean[:40]),
                    )
        return _hydrate_task(conn, updated)

    return db.run_in_transaction(_tx)


@router.post("/{task_id}/publish")
def publish_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    assert_account_eligible(user, require_verified=True)

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        if str(task["requester_id"]) != user["id"]:
            raise HTTPException(status_code=403, detail="Only requester can publish")
        assert_transition("task", task["status"], "OPEN")
        if task["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="Cannot publish an expired task")
        _validate_category_fields(conn, str(task["category_id"]), task["service_mode"], task["category_fields"] or {})

        updated = conn.execute(
            "UPDATE tasks SET status = 'OPEN', version = version + 1, updated_at = NOW() WHERE id = %s RETURNING *",
            (task_id,),
        ).fetchone()
        assert updated is not None
        enqueue_outbox_event(
            conn,
            event_type="TASK_PUBLISHED",
            aggregate_type="TASK",
            aggregate_id=task_id,
            payload={"taskId": task_id, "categoryId": str(updated["category_id"]), "status": "OPEN"},
            recipient_user_ids=[user["id"]],
        )
        return _hydrate_task(conn, updated)

    return db.run_in_transaction(_tx)


@router.post("/{task_id}/cancel")
def cancel_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        if str(task["requester_id"]) != user["id"] and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Only requester can cancel task")
        if task["status"] not in ("DRAFT", "OPEN"):
            raise HTTPException(
                status_code=409,
                detail="Task cannot be cancelled directly once reserved/booked; cancel the order instead",
            )
        assert_transition("task", task["status"], "CANCELLED")
        updated = conn.execute(
            "UPDATE tasks SET status = 'CANCELLED', version = version + 1, updated_at = NOW() WHERE id = %s RETURNING *",
            (task_id,),
        ).fetchone()
        assert updated is not None
        return _hydrate_task(conn, updated)

    return db.run_in_transaction(_tx)


@router.get("")
def list_tasks(
    categoryId: Optional[str] = None,
    mine: bool = False,
    status: Optional[str] = None,
    q: Optional[str] = Query(default=None, max_length=120),
    sort: str = "recommended",
    limit: int = Query(50, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        if mine:
            clauses = ["t.requester_id = %s"]
            params: List[Any] = [user["id"]]
            if status:
                clauses.append("t.status = ANY(%s)")
                params.append([x.strip() for x in status.split(",") if x.strip()])
            params.append(limit)
            rows = conn.execute(
                f"""
                SELECT t.*, c.name AS category_name, c.slug AS category_slug, col.name AS college_name,
                       (SELECT ta.public_url FROM task_attachments ta
                         WHERE ta.task_id = t.id ORDER BY ta.position, ta.created_at LIMIT 1) AS cover_photo_url,
                       (SELECT COUNT(*) FROM task_invitations ti WHERE ti.task_id = t.id) AS invitation_count
                FROM tasks t
                JOIN categories c ON c.id = t.category_id
                JOIN colleges col ON col.id = t.college_id
                WHERE {' AND '.join(clauses)}
                ORDER BY t.created_at DESC
                LIMIT %s
                """,
                params,
            ).fetchall()
            tids = [str(r["id"]) for r in rows]
            s_map: Dict[str, List[str]] = {tid: [] for tid in tids}
            if tids:
                for sr in conn.execute(
                    "SELECT task_id, skill FROM task_required_skills WHERE task_id = ANY(%s::uuid[])",
                    (tids,),
                ).fetchall():
                    s_map[str(sr["task_id"])].append(sr["skill"])
            conn.commit()
            items = []
            for r in rows:
                item = serialize_task_row(r, required_skills=s_map.get(str(r["id"]), []))
                item["invitationCount"] = int(r["invitation_count"])
                items.append(item)
            return {"items": items}

        feed = get_matching_feed(conn, user, sort=sort, category_id=categoryId, q=q, limit=limit)
        conn.commit()
        return {"items": feed["items"], "nextCursor": feed["nextCursor"], "totalEligible": feed["totalEligible"]}


@router.get("/{task_id}")
def get_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        t = conn.execute("SELECT * FROM tasks WHERE id = %s", (task_id,)).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_visible(conn, t, user)
        data = _hydrate_task(conn, t)
        policy = conn.execute("SELECT * FROM financial_policy_versions WHERE is_active = TRUE LIMIT 1").fetchone()
        if policy:
            snap = compute_policy_snapshot(int(t["current_price_paise"]), policy)
            data["estimatedDepositPaise"] = snap["depositAmountPaise"]
            data["estimatedCommissionPaise"] = snap["successCommissionPaise"]
        conn.commit()
        return data


@router.post("/{task_id}/increase-price")
def increase_price(
    task_id: str,
    req: IncreasePriceReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        updated = increase_task_price(
            conn,
            task_id,
            user["id"],
            req.newPricePaise,
            req.expectedPriceVersion,
        )
        return _hydrate_task(conn, updated)

    return db.run_in_transaction(_tx)


@router.get("/{task_id}/price-history")
def get_price_history(task_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        t = conn.execute("SELECT * FROM tasks WHERE id = %s", (task_id,)).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_visible(conn, t, user)
        rows = conn.execute(
            "SELECT * FROM task_price_history WHERE task_id = %s ORDER BY revision_number ASC",
            (task_id,),
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "taskId": str(r["task_id"]),
                    "previousPricePaise": int(r["previous_price_paise"]),
                    "newPricePaise": int(r["new_price_paise"]),
                    "revisionNumber": int(r["revision_number"]),
                    "authorId": str(r["author_id"]),
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/{task_id}/invitations")
def invite_provider(
    task_id: str,
    req: InviteProviderReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if req.providerId == user["id"]:
        raise HTTPException(status_code=400, detail="Cannot invite yourself")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        if str(task["requester_id"]) != user["id"]:
            raise HTTPException(status_code=403, detail="Only task requester can invite providers")
        if task["status"] != "OPEN":
            raise HTTPException(status_code=409, detail="Invitations are only allowed for OPEN tasks")

        provider = conn.execute("SELECT * FROM profiles WHERE id = %s", (req.providerId,)).fetchone()
        if not provider:
            raise HTTPException(status_code=404, detail="Provider not found")
        # Full eligibility check before inviting
        check_provider_booking_eligibility(conn, task, provider)

        inv = conn.execute(
            """
            INSERT INTO task_invitations (task_id, requester_id, provider_id, status)
            VALUES (%s, %s, %s, 'SENT')
            ON CONFLICT (task_id, provider_id) DO NOTHING
            RETURNING id, status, created_at
            """,
            (task_id, user["id"], req.providerId),
        ).fetchone()
        if not inv:
            existing = conn.execute(
                "SELECT id, status, created_at FROM task_invitations WHERE task_id = %s AND provider_id = %s",
                (task_id, req.providerId),
            ).fetchone()
            assert existing is not None
            return {
                "invitationId": str(existing["id"]),
                "taskId": task_id,
                "providerId": req.providerId,
                "status": existing["status"],
                "duplicate": True,
            }

        emit_notification(
            conn,
            req.providerId,
            "PROVIDER_INVITATION",
            "New Service Invitation",
            f"You were invited to '{task['title']}'",
            {"taskId": task_id, "invitationId": str(inv["id"])},
            dedupe_key=f"inv-{task_id}-{req.providerId}",
        )
        enqueue_outbox_event(
            conn,
            event_type="PROVIDER_INVITED",
            aggregate_type="TASK",
            aggregate_id=task_id,
            payload={"taskId": task_id, "invitationId": str(inv["id"]), "providerId": req.providerId},
            recipient_user_ids=[req.providerId],
        )
        return {
            "invitationId": str(inv["id"]),
            "taskId": task_id,
            "providerId": req.providerId,
            "status": inv["status"],
        }

    return db.run_in_transaction(_tx)


@router.get("/{task_id}/invitations")
def list_task_invitations(task_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        t = conn.execute("SELECT requester_id FROM tasks WHERE id = %s", (task_id,)).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Task not found")
        if str(t["requester_id"]) != user["id"] and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized invitation view")
        rows = conn.execute(
            """
            SELECT ti.*, p.display_name AS provider_name
            FROM task_invitations ti
            JOIN profiles p ON p.id = ti.provider_id
            WHERE ti.task_id = %s
            ORDER BY ti.created_at DESC
            """,
            (task_id,),
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "taskId": str(r["task_id"]),
                    "providerId": str(r["provider_id"]),
                    "providerName": r["provider_name"],
                    "status": r["status"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/{task_id}/accept")
def accept_task(
    task_id: str,
    req: AcceptTaskReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Atomic PostgreSQL task acceptance & reservation creation.
    Locking hierarchy: provider profile -> task row -> order insert (unique active constraint).
    """
    assert_account_eligible(user, require_verified=True)

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        guard = begin_idempotency(
            conn,
            actor_id=user["id"],
            operation="ACCEPT_TASK",
            resource_id=task_id,
            key=req.idempotencyKey,
            payload=req.model_dump(),
        )
        if guard.replay_body is not None:
            return guard.replay_body

        # Lock provider row first to prevent concurrent overlapping/max-commitment acceptances
        provider = conn.execute("SELECT * FROM profiles WHERE id = %s FOR UPDATE", (user["id"],)).fetchone()
        if not provider:
            raise HTTPException(status_code=401, detail="Provider account not found")

        task = conn.execute("SELECT * FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        check_provider_booking_eligibility(conn, task, provider)

        if int(task["price_version"]) != req.expectedPriceVersion:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Stale price version",
                    "currentPricePaise": int(task["current_price_paise"]),
                    "currentPriceVersion": int(task["price_version"]),
                },
            )

        assert_transition("task", task["status"], "RESERVED")
        upd = conn.execute(
            """
            UPDATE tasks
            SET status = 'RESERVED', version = version + 1, updated_at = NOW()
            WHERE id = %s AND status = 'OPEN' AND price_version = %s
            RETURNING id
            """,
            (task_id, req.expectedPriceVersion),
        ).fetchone()
        if not upd:
            raise HTTPException(status_code=409, detail="Concurrent acceptance conflict")

        policy = conn.execute("SELECT * FROM financial_policy_versions WHERE is_active = TRUE LIMIT 1").fetchone()
        assert policy is not None
        snap = compute_policy_snapshot(int(task["current_price_paise"]), policy)

        start_dt = parse_utc(task["preferred_start_at"])
        end_dt = start_dt + timedelta(minutes=int(task["estimated_duration_minutes"]))
        res_exp = datetime.now(timezone.utc) + timedelta(seconds=settings.RESERVATION_TIMEOUT_SEC)

        ord_row = conn.execute(
            """
            INSERT INTO orders
              (task_id, requester_id, provider_id, category_id, status,
               reservation_expires_at, scheduled_start_at, scheduled_end_at)
            VALUES (%s, %s, %s, %s, 'AWAITING_COMMITMENTS', %s, %s, %s)
            RETURNING id, reservation_expires_at
            """,
            (task_id, task["requester_id"], user["id"], task["category_id"], res_exp, start_dt, end_dt),
        ).fetchone()
        assert ord_row is not None
        oid = str(ord_row["id"])

        conn.execute(
            """
            INSERT INTO order_terms_snapshots
              (order_id, accepted_price_paise, deposit_bps, deposit_amount_paise,
               success_commission_bps, success_commission_paise, compensation_bps,
               financial_policy_version, service_title, service_description, completion_deadline_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                oid,
                snap["acceptedPricePaise"],
                snap["depositBps"],
                snap["depositAmountPaise"],
                snap["successCommissionBps"],
                snap["successCommissionPaise"],
                snap["compensationBps"],
                policy["version"],
                task["title"],
                task["description"],
                task["completion_deadline_at"],
            ),
        )
        conn.execute(
            """
            INSERT INTO order_status_history (order_id, from_status, to_status, actor_id, reason)
            VALUES (%s, 'RESERVED', 'AWAITING_COMMITMENTS', %s, 'Provider accepted request')
            """,
            (oid, user["id"]),
        )
        conn.execute(
            """
            INSERT INTO payments (order_id, payer_id, amount_paise, fee_paise, status)
            VALUES (%s, %s, %s, %s, 'PENDING')
            """,
            (oid, task["requester_id"], snap["acceptedPricePaise"], snap["successCommissionPaise"]),
        )
        initial_deposit_status = "NOT_REQUIRED" if snap["depositAmountPaise"] == 0 else "PENDING"
        conn.execute(
            """
            INSERT INTO security_deposits (order_id, provider_id, amount_paise, deposit_bps, status)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (oid, user["id"], snap["depositAmountPaise"], snap["depositBps"], initial_deposit_status),
        )
        conn.execute(
            """
            UPDATE task_invitations SET status = 'ACCEPTED'
            WHERE task_id = %s AND provider_id = %s AND status IN ('SENT', 'VIEWED')
            """,
            (task_id, user["id"]),
        )

        emit_notification(
            conn,
            str(task["requester_id"]),
            "TASK_ACCEPTED",
            "Request Accepted",
            f"{provider['display_name']} accepted '{task['title']}'. Confirm simulated payment.",
            {"orderId": oid, "taskId": task_id},
            dedupe_key=f"acc-{oid}",
        )
        if snap["depositAmountPaise"] > 0:
            emit_notification(
                conn,
                user["id"],
                "DEPOSIT_REQUIRED",
                "Confirm Security Deposit",
                f"Confirm the {format_inr(snap['depositAmountPaise'])} simulated security deposit to activate the booking.",
                {"orderId": oid, "taskId": task_id},
                dedupe_key=f"dep-req-{oid}",
            )
        enqueue_outbox_event(
            conn,
            event_type="TASK_ACCEPTED",
            aggregate_type="ORDER",
            aggregate_id=oid,
            payload={"orderId": oid, "taskId": task_id, "status": "AWAITING_COMMITMENTS"},
            recipient_user_ids=[str(task["requester_id"]), user["id"]],
        )

        resp = {
            "orderId": oid,
            "taskId": task_id,
            "status": "AWAITING_COMMITMENTS",
            "acceptedPricePaise": snap["acceptedPricePaise"],
            "depositAmountPaise": snap["depositAmountPaise"],
            "successCommissionPaise": snap["successCommissionPaise"],
            "reservationExpiresAt": ord_row["reservation_expires_at"].isoformat(),
        }
        complete_idempotency(conn, guard, resp, 200)
        return resp

    return db.run_in_transaction(_tx)
