"""Protected Administrative Portal Endpoints (Metrics, Invitations, Moderation, Disputes & Reconciliation)."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.config import settings
from app.core.idempotency import begin_idempotency, complete_idempotency
from app.core.security import require_admin
from app.core.state_machines import assert_transition
from app.database import db
from app.services.audit import record_audit_log
from app.services.events import emit_notification, enqueue_outbox_event
from app.services.ledger import get_order_financial_reconciliation, reconcile_system_ledger
from app.services.reputation import update_reputation_stats
from app.services.settlements import execute_settlement
from app.workers.expiry import expire_overdue_reservations_and_tasks
from app.workers.outbox import process_outbox_cycle

router = APIRouter(prefix=f"{settings.API_PREFIX}/admin", tags=["admin"])


class CreateInvitationReq(BaseModel):
    code: Optional[str] = Field(default=None, min_length=4, max_length=64)
    maxUses: int = Field(default=1, ge=1, le=500)
    expiresInHours: int = Field(default=168, ge=1, le=2160)


class VerificationDecisionReq(BaseModel):
    status: str  # VERIFIED | REJECTED | EXPIRED
    reason: Optional[str] = Field(default=None, max_length=500)


class UserStatusReq(BaseModel):
    isActive: Optional[bool] = None
    marketplaceRestricted: Optional[bool] = None
    reason: Optional[str] = Field(default=None, max_length=500)


class ResolveDisputeReq(BaseModel):
    outcome: str
    resolutionReason: str = Field(min_length=5, max_length=1500)
    idempotencyKey: str = Field(min_length=6, max_length=128)


class ResolveReportReq(BaseModel):
    status: str  # REVIEWED | DISMISSED
    adminNotes: str = Field(min_length=3, max_length=1000)


class ModerateReviewReq(BaseModel):
    moderationStatus: str  # PUBLISHED | FLAGGED | HIDDEN
    reason: str = Field(min_length=3, max_length=500)


class CreateCollegeReq(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    shortName: str = Field(min_length=2, max_length=32)
    city: str = Field(min_length=2, max_length=64)
    state: str = Field(min_length=2, max_length=64)
    approvedDomains: List[str] = []
    syntheticZones: List[Dict[str, Any]] = []


class UpdateCollegeReq(BaseModel):
    isActive: Optional[bool] = None
    approvedDomains: Optional[List[str]] = None
    syntheticZones: Optional[List[Dict[str, Any]]] = None


class CreateCategoryReq(BaseModel):
    slug: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(min_length=5, max_length=500)
    supportsRemote: bool = True


class UpdateCategoryReq(BaseModel):
    isActive: Optional[bool] = None
    supportsRemote: Optional[bool] = None
    description: Optional[str] = Field(default=None, max_length=500)


@router.get("/metrics")
def admin_metrics(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        counts = conn.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM profiles WHERE role = 'STUDENT') AS total_users,
              (SELECT COUNT(*) FROM profiles WHERE role = 'STUDENT' AND verification_status = 'VERIFIED') AS verified_users,
              (SELECT COUNT(*) FROM profiles WHERE role = 'STUDENT' AND verification_status = 'PENDING') AS pending_verifications,
              (SELECT COUNT(*) FROM tasks WHERE status = 'OPEN') AS active_reqs,
              (SELECT COUNT(*) FROM orders) AS accepted_reqs,
              (SELECT COUNT(*) FROM settlements WHERE outcome = 'SUCCESSFUL_COMPLETION') AS completed_svcs,
              (SELECT COUNT(*) FROM settlements WHERE outcome = 'PROVIDER_DEFAULT') AS confirmed_defaults,
              (SELECT COUNT(*) FROM disputes WHERE status IN ('OPEN','UNDER_REVIEW','AWAITING_INFORMATION')) AS unresolved_disputes,
              (SELECT COUNT(*) FROM reports WHERE status = 'OPEN') AS open_reports
            """
        ).fetchone()
        sums = conn.execute(
            """
            SELECT COALESCE(SUM(provider_service_earnings_paise), 0)::bigint AS earnings,
                   COALESCE(SUM(platform_success_allocation_paise), 0)::bigint AS success_comm,
                   COALESCE(SUM(platform_default_allocation_paise), 0)::bigint AS default_alloc
            FROM settlements
            """
        ).fetchone()
        outstanding_dep = conn.execute(
            """
            SELECT COALESCE(SUM(amount_paise), 0)::bigint AS s
            FROM security_deposits
            WHERE status IN ('HELD_IN_SIMULATION', 'DISPUTED')
            """
        ).fetchone()
        rec = reconcile_system_ledger(conn)
        conn.commit()
        assert counts is not None and sums is not None and outstanding_dep is not None
        return {
            "totalRegisteredUsers": int(counts["total_users"]),
            "verifiedUsers": int(counts["verified_users"]),
            "pendingVerifications": int(counts["pending_verifications"]),
            "activeServiceRequests": int(counts["active_reqs"]),
            "acceptedRequests": int(counts["accepted_reqs"]),
            "completedServices": int(counts["completed_svcs"]),
            "confirmedDefaults": int(counts["confirmed_defaults"]),
            "unresolvedDisputes": int(counts["unresolved_disputes"]),
            "openReports": int(counts["open_reports"]),
            "simulatedProviderEarningsPaise": int(sums["earnings"]),
            "simulatedSuccessCommissionPaise": int(sums["success_comm"]),
            "simulatedDefaultAllocationsPaise": int(sums["default_alloc"]),
            "outstandingSimulatedDepositsPaise": int(outstanding_dep["s"]),
            "ledgerReconciliation": rec,
        }


@router.get("/reconciliation")
def admin_reconciliation(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rec = reconcile_system_ledger(conn)
        conn.commit()
        return rec


@router.post("/invitations")
def admin_create_invitation(
    req: CreateInvitationReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    code = (req.code or f"INV-{secrets.token_hex(4).upper()}").strip()
    exp = datetime.now(timezone.utc) + timedelta(hours=req.expiresInHours)

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        try:
            conn.execute(
                """
                INSERT INTO demo_invitations (code, max_uses, used_count, expires_at, is_active, created_by)
                VALUES (%s, %s, 0, %s, TRUE, %s)
                """,
                (code, req.maxUses, exp, admin["id"]),
            )
        except UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Invitation code already exists") from exc
        record_audit_log(
            conn,
            actor_id=admin["id"],
            action="INVITATION_CREATED",
            entity_type="INVITATION",
            entity_id=code,
            metadata={"maxUses": req.maxUses, "expiresAt": exp.isoformat()},
        )
        return {
            "code": code,
            "maxUses": req.maxUses,
            "usedCount": 0,
            "expiresAt": exp.isoformat(),
            "isActive": True,
        }

    return db.run_in_transaction(_tx)


@router.get("/invitations")
def admin_list_invitations(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM demo_invitations ORDER BY created_at DESC LIMIT 100").fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "code": r["code"],
                    "maxUses": int(r["max_uses"]),
                    "max_uses": int(r["max_uses"]),
                    "usedCount": int(r["used_count"]),
                    "used_count": int(r["used_count"]),
                    "expiresAt": r["expires_at"].isoformat(),
                    "expires_at": r["expires_at"].isoformat(),
                    "isActive": bool(r["is_active"]),
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/invitations/{code}/revoke")
def admin_revoke_invitation(code: str, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute("UPDATE demo_invitations SET is_active = FALSE WHERE code = %s", (code,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Invitation not found")
        record_audit_log(conn, actor_id=admin["id"], action="INVITATION_REVOKED", entity_type="INVITATION", entity_id=code)
        return {"code": code, "isActive": False}

    return db.run_in_transaction(_tx)


@router.get("/users")
def admin_list_users(
    q: Optional[str] = None,
    verificationStatus: Optional[str] = None,
    limit: int = Query(100, ge=1, le=200),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        clauses = ["1=1"]
        params: List[Any] = []
        if q and q.strip():
            like = f"%{q.strip()}%"
            clauses.append("(p.display_name ILIKE %s OR p.email ILIKE %s)")
            params.extend([like, like])
        if verificationStatus:
            clauses.append("p.verification_status = %s")
            params.append(verificationStatus)
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT p.id, p.email, p.display_name, p.role, p.verification_status,
                   p.availability_status, p.is_active, p.marketplace_restricted,
                   p.created_at, c.name AS college_name,
                   COALESCE(ab.balance_paise, 0) AS balance_paise
            FROM profiles p
            JOIN colleges c ON c.id = p.college_id
            LEFT JOIN simulated_accounts sa ON sa.account_code = 'USER:' || p.id::text || ':AVAILABLE'
            LEFT JOIN simulated_account_balances ab ON ab.account_id = sa.id
            WHERE {' AND '.join(clauses)}
            ORDER BY p.created_at DESC
            LIMIT %s
            """,
            params,
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "email": r["email"],
                    "displayName": r["display_name"],
                    "role": r["role"],
                    "collegeName": r["college_name"],
                    "verificationStatus": r["verification_status"],
                    "availabilityStatus": r["availability_status"],
                    "isActive": bool(r["is_active"]),
                    "marketplaceRestricted": bool(r["marketplace_restricted"]),
                    "simulatedBalancePaise": int(r["balance_paise"]),
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/verifications/{user_id}/decision")
def admin_decide_verification(
    user_id: str,
    req: VerificationDecisionReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    if req.status not in ("VERIFIED", "REJECTED", "EXPIRED"):
        raise HTTPException(status_code=400, detail="Invalid verification decision status")
    if req.status in ("REJECTED", "EXPIRED") and not (req.reason and req.reason.strip()):
        raise HTTPException(status_code=400, detail="Reason is required when rejecting or expiring verification")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute(
            "UPDATE profiles SET verification_status = %s, updated_at = NOW() WHERE id = %s",
            (req.status, user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="User not found")
        conn.execute(
            """
            INSERT INTO student_verifications (user_id, method, status, reviewer_id, reason)
            VALUES (%s, 'ADMIN_MANUAL', %s, %s, %s)
            """,
            (user_id, req.status, admin["id"], req.reason),
        )
        record_audit_log(
            conn,
            actor_id=admin["id"],
            action="VERIFICATION_DECISION",
            entity_type="PROFILE",
            entity_id=user_id,
            metadata={"status": req.status, "reason": req.reason},
        )
        emit_notification(
            conn,
            user_id,
            "VERIFICATION_UPDATED",
            "Verification Status Updated",
            f"Your verification status is now {req.status}.",
            {"status": req.status},
            dedupe_key=f"ver-{user_id}-{datetime.now(timezone.utc).timestamp()}",
        )
        enqueue_outbox_event(
            conn,
            event_type="VERIFICATION_UPDATED",
            aggregate_type="PROFILE",
            aggregate_id=user_id,
            payload={"userId": user_id, "verificationStatus": req.status},
            recipient_user_ids=[user_id],
        )
        return {"userId": user_id, "status": req.status}

    return db.run_in_transaction(_tx)


@router.post("/users/{user_id}/status")
def admin_update_user_status(
    user_id: str,
    req: UserStatusReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    if not (req.reason and req.reason.strip()):
        raise HTTPException(status_code=400, detail="Reason is required for account status changes")
    if user_id == admin["id"] and (req.isActive is False or req.marketplaceRestricted is True):
        raise HTTPException(status_code=400, detail="Administrators cannot disable or restrict their own account")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute(
            """
            UPDATE profiles
            SET is_active = COALESCE(%s, is_active),
                marketplace_restricted = COALESCE(%s, marketplace_restricted),
                updated_at = NOW()
            WHERE id = %s
            """,
            (req.isActive, req.marketplaceRestricted, user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="User not found")
        if req.isActive is False:
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                (user_id,),
            )
        record_audit_log(
            conn,
            actor_id=admin["id"],
            action="USER_STATUS_UPDATED",
            entity_type="PROFILE",
            entity_id=user_id,
            metadata=req.model_dump(),
        )
        return {"userId": user_id, "updated": True}

    return db.run_in_transaction(_tx)


@router.get("/colleges")
def admin_list_colleges(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.*, COALESCE(array_agg(cd.domain) FILTER (WHERE cd.domain IS NOT NULL), '{}') AS domains
            FROM colleges c
            LEFT JOIN college_domains cd ON cd.college_id = c.id
            GROUP BY c.id
            ORDER BY c.name
            """
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "shortName": r["short_name"],
                    "city": r["city"],
                    "state": r["state"],
                    "isActive": bool(r["is_active"]),
                    "approvedDomains": list(r["domains"] or []),
                    "syntheticZones": r["synthetic_zones"] or [],
                }
                for r in rows
            ]
        }


@router.post("/colleges")
def admin_create_college(req: CreateCollegeReq, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        try:
            row = conn.execute(
                """
                INSERT INTO colleges (name, short_name, city, state, is_active, synthetic_zones)
                VALUES (%s, %s, %s, %s, TRUE, %s)
                RETURNING *
                """,
                (req.name.strip(), req.shortName.strip(), req.city.strip(), req.state.strip(), Jsonb(req.syntheticZones)),
            ).fetchone()
        except UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="College name or shortName already exists") from exc
        assert row is not None
        cid = str(row["id"])
        for d in req.approvedDomains:
            conn.execute(
                "INSERT INTO college_domains (college_id, domain) VALUES (%s, %s) ON CONFLICT (domain) DO NOTHING",
                (cid, d.strip().lower()),
            )
        record_audit_log(conn, actor_id=admin["id"], action="COLLEGE_CREATED", entity_type="COLLEGE", entity_id=cid)
        return {"id": cid, "name": row["name"], "shortName": row["short_name"]}

    return db.run_in_transaction(_tx)


@router.patch("/colleges/{college_id}")
def admin_update_college(
    college_id: str,
    req: UpdateCollegeReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute(
            """
            UPDATE colleges
            SET is_active = COALESCE(%s, is_active),
                synthetic_zones = COALESCE(%s, synthetic_zones),
                updated_at = NOW()
            WHERE id = %s
            """,
            (req.isActive, Jsonb(req.syntheticZones) if req.syntheticZones is not None else None, college_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="College not found")
        if req.approvedDomains is not None:
            domains = sorted({d.strip().lower().lstrip("@") for d in req.approvedDomains if d.strip()})
            for d in domains:
                if "." not in d or " " in d or len(d) > 120:
                    raise HTTPException(status_code=400, detail=f"Invalid email domain: {d}")
            taken = conn.execute(
                "SELECT domain FROM college_domains WHERE domain = ANY(%s) AND college_id <> %s",
                (domains, college_id),
            ).fetchall()
            if taken:
                raise HTTPException(status_code=409, detail=f"Domain already assigned to another college: {taken[0]['domain']}")
            conn.execute("DELETE FROM college_domains WHERE college_id = %s", (college_id,))
            for d in domains:
                conn.execute("INSERT INTO college_domains (college_id, domain) VALUES (%s, %s)", (college_id, d))
        record_audit_log(conn, actor_id=admin["id"], action="COLLEGE_UPDATED", entity_type="COLLEGE", entity_id=college_id)
        return {"id": college_id, "updated": True}

    return db.run_in_transaction(_tx)


@router.get("/categories")
def admin_list_categories(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM categories ORDER BY name").fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "slug": r["slug"],
                    "name": r["name"],
                    "description": r["description"],
                    "supportsRemote": bool(r["supports_remote"]),
                    "isActive": bool(r["is_active"]),
                }
                for r in rows
            ]
        }


@router.post("/categories")
def admin_create_category(req: CreateCategoryReq, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        try:
            row = conn.execute(
                """
                INSERT INTO categories (slug, name, description, supports_remote, is_active)
                VALUES (%s, %s, %s, %s, TRUE)
                RETURNING *
                """,
                (req.slug.strip().lower(), req.name.strip(), req.description.strip(), req.supportsRemote),
            ).fetchone()
        except UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Category slug or name already exists") from exc
        assert row is not None
        cid = str(row["id"])
        record_audit_log(conn, actor_id=admin["id"], action="CATEGORY_CREATED", entity_type="CATEGORY", entity_id=cid)
        return {"id": cid, "slug": row["slug"], "name": row["name"]}

    return db.run_in_transaction(_tx)


@router.patch("/categories/{category_id}")
def admin_update_category(
    category_id: str,
    req: UpdateCategoryReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute(
            """
            UPDATE categories
            SET is_active = COALESCE(%s, is_active),
                supports_remote = COALESCE(%s, supports_remote),
                description = COALESCE(%s, description)
            WHERE id = %s
            """,
            (req.isActive, req.supportsRemote, req.description, category_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Category not found")
        record_audit_log(conn, actor_id=admin["id"], action="CATEGORY_UPDATED", entity_type="CATEGORY", entity_id=category_id)
        return {"id": category_id, "updated": True}

    return db.run_in_transaction(_tx)


@router.get("/tasks")
def admin_list_tasks(
    status: Optional[str] = None,
    limit: int = Query(100, ge=1, le=200),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        sql = """
            SELECT t.*, p.display_name AS requester_name, c.name AS category_name
            FROM tasks t
            JOIN profiles p ON p.id = t.requester_id
            JOIN categories c ON c.id = t.category_id
        """
        params: List[Any] = []
        if status:
            sql += " WHERE t.status = %s"
            params.append(status)
        sql += " ORDER BY t.created_at DESC LIMIT %s"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "title": r["title"],
                    "status": r["status"],
                    "requesterName": r["requester_name"],
                    "categoryName": r["category_name"],
                    "initialPricePaise": int(r["initial_price_paise"]),
                    "currentPricePaise": int(r["current_price_paise"]),
                    "priceVersion": int(r["price_version"]),
                    "serviceMode": r["service_mode"],
                    "visibilityScope": r["visibility_scope"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.get("/orders")
def admin_list_orders(
    status: Optional[str] = None,
    limit: int = Query(100, ge=1, le=200),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        sql = """
            SELECT o.*, s.service_title, s.accepted_price_paise, s.deposit_amount_paise,
                   req.display_name AS requester_name, prov.display_name AS provider_name,
                   p.status AS payment_status, d.status AS deposit_status,
                   st.outcome AS settlement_outcome
            FROM orders o
            JOIN order_terms_snapshots s ON s.order_id = o.id
            JOIN profiles req ON req.id = o.requester_id
            JOIN profiles prov ON prov.id = o.provider_id
            LEFT JOIN payments p ON p.order_id = o.id
            LEFT JOIN security_deposits d ON d.order_id = o.id
            LEFT JOIN settlements st ON st.order_id = o.id
        """
        params: List[Any] = []
        if status:
            sql += " WHERE o.status = %s"
            params.append(status)
        sql += " ORDER BY o.created_at DESC LIMIT %s"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "taskId": str(r["task_id"]),
                    "serviceTitle": r["service_title"],
                    "status": r["status"],
                    "requesterName": r["requester_name"],
                    "providerName": r["provider_name"],
                    "acceptedPricePaise": int(r["accepted_price_paise"]),
                    "depositAmountPaise": int(r["deposit_amount_paise"]),
                    "paymentStatus": r["payment_status"],
                    "depositStatus": r["deposit_status"],
                    "settlementOutcome": r["settlement_outcome"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.get("/orders/{order_id}/reconciliation")
def admin_order_reconciliation(order_id: str, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        res = get_order_financial_reconciliation(conn, order_id)
        conn.commit()
        return res


@router.get("/disputes")
def admin_list_disputes(
    status: Optional[str] = None,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        sql = """
            SELECT d.*, o.status AS order_status, s.service_title, s.accepted_price_paise,
                   opener.display_name AS opened_by_name,
                   req.display_name AS requester_name, prov.display_name AS provider_name,
                   dr.outcome AS resolution_outcome, dr.resolution_reason
            FROM disputes d
            JOIN orders o ON o.id = d.order_id
            JOIN order_terms_snapshots s ON s.order_id = o.id
            JOIN profiles opener ON opener.id = d.opened_by
            JOIN profiles req ON req.id = o.requester_id
            JOIN profiles prov ON prov.id = o.provider_id
            LEFT JOIN dispute_resolutions dr ON dr.dispute_id = d.id
        """
        params: List[Any] = []
        if status:
            sql += " WHERE d.status = %s"
            params.append(status)
        sql += " ORDER BY d.created_at DESC LIMIT 100"
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "orderId": str(r["order_id"]),
                    "orderStatus": r["order_status"],
                    "serviceTitle": r["service_title"],
                    "acceptedPricePaise": int(r["accepted_price_paise"]),
                    "openedByName": r["opened_by_name"],
                    "requesterName": r["requester_name"],
                    "providerName": r["provider_name"],
                    "status": r["status"],
                    "reason": r["reason"],
                    "resolutionOutcome": r["resolution_outcome"],
                    "resolutionReason": r["resolution_reason"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/disputes/{dispute_id}/resolve")
def admin_resolve_dispute(
    dispute_id: str,
    req: ResolveDisputeReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    outcome_map = {
        "RESOLVED_PROVIDER_DEFAULT": "PROVIDER_DEFAULT",
        "RESOLVED_SUCCESS": "SUCCESSFUL_COMPLETION",
        "RESOLVED_NO_FAULT": "NO_FAULT_CANCELLATION",
    }
    if req.outcome not in outcome_map:
        raise HTTPException(status_code=400, detail="Invalid dispute resolution outcome")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        guard = begin_idempotency(
            conn,
            actor_id=admin["id"],
            operation="ADMIN_RESOLVE_DISPUTE",
            resource_id=dispute_id,
            key=req.idempotencyKey,
            payload=req.model_dump(),
        )
        if guard.replay_body is not None:
            return guard.replay_body

        disp = conn.execute("SELECT * FROM disputes WHERE id = %s FOR UPDATE", (dispute_id,)).fetchone()
        if not disp:
            raise HTTPException(status_code=404, detail="Dispute not found")
        if disp["status"] not in ("OPEN", "UNDER_REVIEW", "AWAITING_INFORMATION"):
            raise HTTPException(status_code=409, detail="Dispute already resolved")

        assert_transition("dispute", disp["status"], req.outcome)
        settlement = execute_settlement(
            conn,
            str(disp["order_id"]),
            outcome_map[req.outcome],
            f"dispute-settle-{dispute_id}",
        )
        conn.execute(
            "UPDATE disputes SET status = %s, updated_at = NOW() WHERE id = %s",
            (req.outcome, dispute_id),
        )
        conn.execute(
            """
            INSERT INTO dispute_resolutions (dispute_id, admin_id, outcome, resolution_reason)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (dispute_id) DO NOTHING
            """,
            (dispute_id, admin["id"], req.outcome, req.resolutionReason.strip()),
        )
        record_audit_log(
            conn,
            actor_id=admin["id"],
            action="DISPUTE_RESOLVED",
            entity_type="DISPUTE",
            entity_id=dispute_id,
            metadata={"outcome": req.outcome, "reason": req.resolutionReason},
        )
        resp = {"disputeId": dispute_id, "status": req.outcome, "settlement": settlement}
        complete_idempotency(conn, guard, resp, 200)
        return resp

    return db.run_in_transaction(_tx)


@router.get("/reports")
def admin_list_reports(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT r.*, p.display_name AS reporter_name
            FROM reports r
            JOIN profiles p ON p.id = r.reporter_id
            ORDER BY r.created_at DESC
            LIMIT 100
            """
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "reporterId": str(r["reporter_id"]),
                    "reporterName": r["reporter_name"],
                    "targetType": r["target_type"],
                    "targetId": str(r["target_id"]),
                    "reason": r["reason"],
                    "status": r["status"],
                    "adminNotes": r["admin_notes"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/reports/{report_id}/resolve")
def admin_resolve_report(
    report_id: str,
    req: ResolveReportReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    if req.status not in ("REVIEWED", "DISMISSED"):
        raise HTTPException(status_code=400, detail="Invalid report resolution status")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        cur = conn.execute(
            """
            UPDATE reports
            SET status = %s, admin_notes = %s, resolved_by = %s, resolved_at = NOW()
            WHERE id = %s
            """,
            (req.status, req.adminNotes.strip(), admin["id"], report_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Report not found")
        record_audit_log(
            conn,
            actor_id=admin["id"],
            action="REPORT_RESOLVED",
            entity_type="REPORT",
            entity_id=report_id,
            metadata=req.model_dump(),
        )
        return {"reportId": report_id, "status": req.status}

    return db.run_in_transaction(_tx)


@router.get("/reviews")
def admin_list_reviews(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT r.*, rev.display_name AS reviewer_name, target.display_name AS reviewed_name, c.name AS category_name
            FROM reviews r
            JOIN profiles rev ON rev.id = r.reviewer_id
            JOIN profiles target ON target.id = r.reviewed_user_id
            JOIN categories c ON c.id = r.category_id
            ORDER BY r.created_at DESC
            LIMIT 100
            """
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "orderId": str(r["order_id"]),
                    "reviewerName": r["reviewer_name"],
                    "reviewedName": r["reviewed_name"],
                    "categoryName": r["category_name"],
                    "rating": int(r["rating"]),
                    "comment": r["comment"],
                    "moderationStatus": r["moderation_status"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/reviews/{review_id}/moderate")
def admin_moderate_review(
    review_id: str,
    req: ModerateReviewReq,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    if req.moderationStatus not in ("PUBLISHED", "FLAGGED", "HIDDEN"):
        raise HTTPException(status_code=400, detail="Invalid moderationStatus")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        rev = conn.execute(
            "UPDATE reviews SET moderation_status = %s WHERE id = %s RETURNING reviewed_user_id, category_id",
            (req.moderationStatus, review_id),
        ).fetchone()
        if not rev:
            raise HTTPException(status_code=404, detail="Review not found")
        update_reputation_stats(conn, str(rev["reviewed_user_id"]), str(rev["category_id"]))
        record_audit_log(
            conn,
            actor_id=admin["id"],
            action="REVIEW_MODERATED",
            entity_type="REVIEW",
            entity_id=review_id,
            metadata=req.model_dump(),
        )
        return {"reviewId": review_id, "moderationStatus": req.moderationStatus}

    return db.run_in_transaction(_tx)


@router.get("/audit-logs")
def admin_list_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "id": str(r["id"]),
                    "actorId": str(r["actor_id"]) if r["actor_id"] else None,
                    "action": r["action"],
                    "entityType": r["entity_type"],
                    "entityId": r["entity_id"],
                    "metadata": r["metadata"] or {},
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/workers/run-expiry")
def admin_run_expiry(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, int]:
    return db.run_in_transaction(lambda conn: expire_overdue_reservations_and_tasks(conn))


@router.post("/workers/run-outbox")
def admin_run_outbox(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, int]:
    return db.run_in_transaction(lambda conn: process_outbox_cycle(conn))
