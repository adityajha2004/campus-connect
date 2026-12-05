"""Colleges, Categories, Profiles, Preferences, Availability, Verification, Blocking & Reports."""
from __future__ import annotations

import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.config import settings
from app.core.security import get_current_user, get_current_user_allow_restricted, hash_token
from app.database import db
from app.services.audit import record_audit_log
from app.services.availability import (
    get_availability_summary,
    update_ephemeral_presence,
    update_user_availability,
)
from app.services.email import send_verification_code_email

router = APIRouter(prefix=settings.API_PREFIX, tags=["users"])


class VerifyReq(BaseModel):
    method: str = "DEMO_SYNTHETIC"
    institutionalEmail: Optional[str] = Field(default=None, max_length=160)


class EmailVerificationStartReq(BaseModel):
    institutionalEmail: str = Field(min_length=5, max_length=160)


class EmailVerificationConfirmReq(BaseModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class UpdateProfileReq(BaseModel):
    model_config = ConfigDict(extra="ignore")

    displayName: Optional[str] = Field(default=None, min_length=2, max_length=80)
    bio: Optional[str] = Field(default=None, max_length=280)
    department: Optional[str] = Field(default=None, max_length=80)
    graduationYear: Optional[int] = Field(default=None, ge=2024, le=2035)
    syntheticZoneCode: Optional[str] = Field(default=None, max_length=32)
    skills: Optional[List[str]] = None
    categoryIds: Optional[List[str]] = None
    preferredServiceModes: Optional[List[str]] = None
    minPreferredPricePaise: Optional[int] = Field(default=None, ge=0, le=5000000)
    maxDiscoveryRadiusKm: Optional[float] = Field(default=None, gt=0.1, le=200.0)


class AvailabilityWindowInput(BaseModel):
    startAt: str
    endAt: str
    isRecurring: bool = False


class UpdateAvailabilityReq(BaseModel):
    availabilityStatus: Optional[str] = None
    maxConcurrentCommitments: Optional[int] = Field(default=None, ge=1, le=10)
    windows: Optional[List[AvailabilityWindowInput]] = None


class PresenceReq(BaseModel):
    isOptIn: bool = True


class BlockReq(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


class ReportReq(BaseModel):
    targetType: str
    targetId: str
    reason: str = Field(min_length=5, max_length=1500)


@router.get("/colleges")
def list_colleges(q: Optional[str] = None) -> Dict[str, Any]:
    with db.get_conn() as conn:
        if q and q.strip():
            like = f"%{q.strip()}%"
            rows = conn.execute(
                """
                SELECT c.*,
                       COALESCE(array_agg(cd.domain) FILTER (WHERE cd.is_active = TRUE), '{}') AS approved_domains
                FROM colleges c
                LEFT JOIN college_domains cd ON cd.college_id = c.id
                WHERE c.is_active = TRUE AND (c.name ILIKE %s OR c.short_name ILIKE %s OR c.city ILIKE %s)
                GROUP BY c.id
                ORDER BY c.name
                """,
                (like, like, like),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT c.*,
                       COALESCE(array_agg(cd.domain) FILTER (WHERE cd.is_active = TRUE), '{}') AS approved_domains
                FROM colleges c
                LEFT JOIN college_domains cd ON cd.college_id = c.id
                WHERE c.is_active = TRUE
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
                    "short_name": r["short_name"],
                    "city": r["city"],
                    "state": r["state"],
                    "isActive": bool(r["is_active"]),
                    "approvedDomains": list(r["approved_domains"] or []),
                    "syntheticZones": r["synthetic_zones"] or [],
                }
                for r in rows
            ]
        }


def _serialize_category(r: Dict[str, Any], fields: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "id": str(r["id"]),
        "slug": r["slug"],
        "name": r["name"],
        "description": r["description"],
        "supportsRemote": bool(r["supports_remote"]),
        "isActive": bool(r["is_active"]),
        "fields": [
            {
                "key": f["field_key"],
                "label": f["label"],
                "fieldType": f["field_type"],
                "required": bool(f["is_required"]),
                "options": f["options"] or [],
            }
            for f in fields
        ],
    }


@router.get("/categories")
def list_categories() -> Dict[str, Any]:
    with db.get_conn() as conn:
        cats = conn.execute("SELECT * FROM categories WHERE is_active = TRUE ORDER BY name").fetchall()
        cat_ids = [str(c["id"]) for c in cats]
        f_map: Dict[str, List[Dict[str, Any]]] = {cid: [] for cid in cat_ids}
        if cat_ids:
            for f in conn.execute(
                "SELECT * FROM category_fields WHERE category_id = ANY(%s::uuid[]) ORDER BY field_key",
                (cat_ids,),
            ).fetchall():
                f_map[str(f["category_id"])].append(f)
        conn.commit()
        return {"items": [_serialize_category(c, f_map.get(str(c["id"]), [])) for c in cats]}


@router.get("/categories/{category_id}")
def get_category(category_id: str) -> Dict[str, Any]:
    with db.get_conn() as conn:
        c = conn.execute("SELECT * FROM categories WHERE id = %s", (category_id,)).fetchone()
        if not c:
            raise HTTPException(status_code=404, detail="Category not found")
        fields = conn.execute(
            "SELECT * FROM category_fields WHERE category_id = %s ORDER BY field_key",
            (category_id,),
        ).fetchall()
        conn.commit()
        return _serialize_category(c, fields)


def _build_me_payload(conn: psycopg.Connection[Any], user_id: str) -> Dict[str, Any]:
    u = conn.execute("SELECT * FROM profiles WHERE id = %s", (user_id,)).fetchone()
    assert u is not None
    college = conn.execute("SELECT name, short_name, city, synthetic_zones FROM colleges WHERE id = %s", (u["college_id"],)).fetchone()
    skills = [r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = %s ORDER BY skill", (user_id,)).fetchall()]
    pref = conn.execute("SELECT * FROM user_preferences WHERE user_id = %s", (user_id,)).fetchone()
    acct = conn.execute(
        """
        SELECT ab.balance_paise
        FROM simulated_accounts sa
        JOIN simulated_account_balances ab ON ab.account_id = sa.id
        WHERE sa.account_code = %s
        """,
        (f"USER:{user_id}:AVAILABLE",),
    ).fetchone()
    rep = conn.execute("SELECT * FROM provider_reputation_statistics WHERE provider_id = %s", (user_id,)).fetchone()
    avail = get_availability_summary(conn, user_id)
    return {
        "id": str(u["id"]),
        "email": u["email"],
        "displayName": u["display_name"],
        "avatarUrl": u.get("avatar_url"),
        "bio": u.get("bio"),
        "emailVerified": bool(u.get("email_verified")),
        "collegeId": str(u["college_id"]),
        "collegeName": college["name"] if college else None,
        "collegeCity": college["city"] if college else None,
        "collegeZones": (college["synthetic_zones"] if college else []) or [],
        "department": u["department"],
        "graduationYear": u["graduation_year"],
        "role": u["role"],
        "verificationStatus": u["verification_status"],
        "availabilityStatus": u["availability_status"],
        "maxConcurrentCommitments": int(u["max_concurrent_commitments"]),
        "syntheticZoneCode": u["synthetic_zone_code"],
        "skills": skills,
        "categoryIds": [str(c) for c in (pref["preferred_category_ids"] or [])] if pref else [],
        "preferredServiceModes": list(pref["preferred_service_modes"] or ["REMOTE"]) if pref else ["REMOTE"],
        "minPreferredPricePaise": int(pref["min_preferred_price_paise"]) if pref else 2000,
        "maxDiscoveryRadiusKm": float(pref["max_discovery_radius_km"]) if pref else 10.0,
        "availabilityWindows": avail["windows"],
        "presence": avail["presence"],
        "simulatedBalancePaise": int(acct["balance_paise"]) if acct else 0,
        "overallRating": float(rep["overall_avg_rating"]) if rep else 0.0,
        "overallReviewCount": int(rep["overall_review_count"]) if rep else 0,
        "completedOrdersCount": int(rep["total_completed_orders"]) if rep else 0,
        "isActive": bool(u["is_active"]),
        "marketplaceRestricted": bool(u["marketplace_restricted"]),
        "createdAt": u["created_at"].isoformat(),
        "capabilities": {
            "syntheticVerification": bool(settings.DEMO_MODE and settings.ALLOW_SYNTHETIC_VERIFICATION),
            "demoMode": bool(settings.DEMO_MODE),
        },
    }


@router.get("/users/me")
def get_me(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        data = _build_me_payload(conn, user["id"])
        conn.commit()
        return data


@router.get("/users/{target_id}/public-profile")
def get_public_profile(target_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """Safe public profile projection — strictly omits private email, auth, and balance data."""
    with db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT p.id, p.display_name, p.avatar_url, p.bio, p.college_id, c.name AS college_name,
                   p.department, p.graduation_year, p.verification_status,
                   p.availability_status, p.synthetic_zone_code, p.created_at
            FROM profiles p
            JOIN colleges c ON c.id = p.college_id
            WHERE p.id = %s AND p.is_active = TRUE
            """,
            (target_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Profile not found")
        skills = [r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = %s ORDER BY skill", (target_id,)).fetchall()]
        rep = conn.execute("SELECT * FROM provider_reputation_statistics WHERE provider_id = %s", (target_id,)).fetchone()
        conn.commit()
        return {
            "id": str(row["id"]),
            "displayName": row["display_name"],
            "avatarUrl": row["avatar_url"],
            "bio": row["bio"],
            "memberSince": row["created_at"].isoformat(),
            "collegeId": str(row["college_id"]),
            "collegeName": row["college_name"],
            "department": row["department"],
            "graduationYear": row["graduation_year"],
            "verificationStatus": row["verification_status"],
            "availabilityStatus": row["availability_status"],
            "syntheticZoneCode": row["synthetic_zone_code"],
            "skills": skills,
            "overallRating": float(rep["overall_avg_rating"]) if rep else 0.0,
            "overallReviewCount": int(rep["overall_review_count"]) if rep else 0,
            "completedOrdersCount": int(rep["total_completed_orders"]) if rep else 0,
        }


@router.patch("/users/me")
def update_me(body: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    for forbidden in (
        "role",
        "verificationStatus",
        "verification_status",
        "simulatedBalancePaise",
        "isActive",
        "is_active",
        "marketplaceRestricted",
        "marketplace_restricted",
        "tokenVersion",
        "token_version",
        "passwordHash",
        "password_hash",
        "email",
        "avatarUrl",
        "avatar_url",
    ):
        if forbidden in body:
            raise HTTPException(status_code=403, detail=f"Field '{forbidden}' is strictly server-controlled")

    req = UpdateProfileReq(**body)

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        zone_code = req.syntheticZoneCode
        lat = None
        lng = None
        if zone_code is not None:
            col = conn.execute("SELECT synthetic_zones FROM colleges WHERE id = %s", (user["college_id"],)).fetchone()
            zones = (col["synthetic_zones"] if col else []) or []
            matched = next((z for z in zones if z.get("code") == zone_code), None)
            if not matched:
                raise HTTPException(status_code=400, detail=f"Invalid syntheticZoneCode '{zone_code}' for your college")
            lat = matched.get("lat")
            lng = matched.get("lng")

        conn.execute(
            """
            UPDATE profiles
            SET display_name = COALESCE(%s, display_name),
                bio = CASE WHEN %s THEN NULLIF(%s, '') ELSE bio END,
                department = COALESCE(%s, department),
                graduation_year = COALESCE(%s, graduation_year),
                synthetic_zone_code = COALESCE(%s, synthetic_zone_code),
                synthetic_lat = COALESCE(%s, synthetic_lat),
                synthetic_lng = COALESCE(%s, synthetic_lng),
                updated_at = NOW()
            WHERE id = %s
            """,
            (
                req.displayName.strip() if req.displayName else None,
                "bio" in body,
                (req.bio or "").strip(),
                req.department,
                req.graduationYear,
                zone_code,
                lat,
                lng,
                user["id"],
            ),
        )

        if req.skills is not None:
            conn.execute("DELETE FROM user_skills WHERE user_id = %s", (user["id"],))
            for s in req.skills[:15]:
                clean = s.strip().lower()
                if clean:
                    conn.execute(
                        "INSERT INTO user_skills (user_id, skill) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (user["id"], clean[:40]),
                    )

        if any(
            x is not None
            for x in (
                req.categoryIds,
                req.preferredServiceModes,
                req.minPreferredPricePaise,
                req.maxDiscoveryRadiusKm,
            )
        ):
            valid_cats = None
            if req.categoryIds is not None:
                rows = conn.execute(
                    "SELECT id FROM categories WHERE id = ANY(%s::uuid[]) AND is_active = TRUE",
                    (req.categoryIds,),
                ).fetchall()
                valid_cats = [str(r["id"]) for r in rows]
            if req.preferredServiceModes is not None:
                for m in req.preferredServiceModes:
                    if m not in ("REMOTE", "ON_CAMPUS_SYNTHETIC", "HYBRID"):
                        raise HTTPException(status_code=400, detail=f"Invalid service mode: {m}")
            conn.execute(
                """
                INSERT INTO user_preferences (user_id, preferred_category_ids, preferred_service_modes, min_preferred_price_paise, max_discovery_radius_km)
                VALUES (%s, COALESCE(%s::uuid[], '{}'), COALESCE(%s::text[], ARRAY['REMOTE']), COALESCE(%s, 2000), COALESCE(%s, 10.0))
                ON CONFLICT (user_id) DO UPDATE SET
                  preferred_category_ids = COALESCE(%s::uuid[], user_preferences.preferred_category_ids),
                  preferred_service_modes = COALESCE(%s::text[], user_preferences.preferred_service_modes),
                  min_preferred_price_paise = COALESCE(%s, user_preferences.min_preferred_price_paise),
                  max_discovery_radius_km = COALESCE(%s, user_preferences.max_discovery_radius_km),
                  updated_at = NOW()
                """,
                (
                    user["id"],
                    valid_cats,
                    req.preferredServiceModes,
                    req.minPreferredPricePaise,
                    req.maxDiscoveryRadiusKm,
                    valid_cats,
                    req.preferredServiceModes,
                    req.minPreferredPricePaise,
                    req.maxDiscoveryRadiusKm,
                ),
            )

        return _build_me_payload(conn, user["id"])

    return db.run_in_transaction(_tx)


@router.get("/users/me/availability")
def get_my_availability(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        res = get_availability_summary(conn, user["id"])
        conn.commit()
        return res


@router.patch("/users/me/availability")
def patch_my_availability(
    req: UpdateAvailabilityReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    windows_payload = (
        [w.model_dump() for w in req.windows] if req.windows is not None else None
    )
    return db.run_in_transaction(
        lambda conn: update_user_availability(
            conn,
            user["id"],
            availability_status=req.availabilityStatus,
            max_concurrent_commitments=req.maxConcurrentCommitments,
            windows=windows_payload,
        )
    )


@router.post("/users/me/presence")
def post_my_presence(
    req: PresenceReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return db.run_in_transaction(
        lambda conn: update_ephemeral_presence(conn, user["id"], is_opt_in=req.isOptIn)
    )


@router.get("/verification/status")
def verification_status(user: Dict[str, Any] = Depends(get_current_user_allow_restricted)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM student_verifications WHERE user_id = %s ORDER BY created_at DESC LIMIT 10",
            (user["id"],),
        ).fetchall()
        conn.commit()
        return {
            "status": user["verification_status"],
            "history": [
                {
                    "id": str(r["id"]),
                    "method": r["method"],
                    "status": r["status"],
                    "institutionalEmail": r["institutional_email"],
                    "reason": r["reason"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ],
        }


@router.post("/verification/submit")
def verification_submit(
    req: VerifyReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if req.method not in ("DEMO_SYNTHETIC", "INSTITUTIONAL_EMAIL", "ADMIN_MANUAL"):
        raise HTTPException(status_code=400, detail="Unsupported verification method")
    if user["verification_status"] == "VERIFIED":
        raise HTTPException(status_code=409, detail="Account is already verified")
    if req.method == "INSTITUTIONAL_EMAIL":
        raise HTTPException(
            status_code=400,
            detail="Use /verification/email/start and /verification/email/confirm for institutional email verification",
        )

    next_status = "PENDING"
    if req.method == "DEMO_SYNTHETIC":
        if not (settings.DEMO_MODE and settings.ALLOW_SYNTHETIC_VERIFICATION):
            raise HTTPException(
                status_code=403,
                detail="Synthetic demo verification disabled outside demonstration mode",
            )
        next_status = "VERIFIED"

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        conn.execute(
            """
            INSERT INTO student_verifications (user_id, method, status, institutional_email)
            VALUES (%s, %s, %s, %s)
            """,
            (user["id"], req.method, next_status, req.institutionalEmail),
        )
        conn.execute(
            "UPDATE profiles SET verification_status = %s, updated_at = NOW() WHERE id = %s",
            (next_status, user["id"]),
        )
        record_audit_log(
            conn,
            actor_id=user["id"],
            action="VERIFICATION_SUBMITTED",
            entity_type="PROFILE",
            entity_id=user["id"],
            metadata={"method": req.method, "status": next_status},
        )
        return {"status": next_status, "method": req.method}

    return db.run_in_transaction(_tx)


def _college_domains(conn: psycopg.Connection[Any], college_id: str) -> List[str]:
    rows = conn.execute(
        "SELECT domain FROM college_domains WHERE college_id = %s AND is_active = TRUE",
        (college_id,),
    ).fetchall()
    return [str(r["domain"]).lower() for r in rows]


def _email_matches_domain(email: str, domains: List[str]) -> bool:
    host = email.rsplit("@", 1)[-1].lower()
    return any(host == d or host.endswith("." + d) for d in domains)


@router.post("/verification/email/start")
def start_email_verification(
    req: EmailVerificationStartReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Send a 6-digit code to an institutional address on the user's college domain."""
    if user["verification_status"] == "VERIFIED":
        raise HTTPException(status_code=409, detail="Account is already verified")
    email = req.institutionalEmail.strip().lower()
    if "@" not in email:
        raise HTTPException(status_code=400, detail="Valid institutional email required")

    def _tx(conn: psycopg.Connection[Any]) -> str:
        domains = _college_domains(conn, user["college_id"])
        if not domains:
            raise HTTPException(status_code=409, detail="Your college has no approved email domains; request manual review")
        if not _email_matches_domain(email, domains):
            raise HTTPException(
                status_code=400,
                detail=f"Email must belong to your college domain ({', '.join(domains)})",
            )
        recent = conn.execute(
            """
            SELECT COUNT(*) AS c FROM email_verification_codes
            WHERE user_id = %s AND created_at > NOW() - INTERVAL '1 hour'
            """,
            (user["id"],),
        ).fetchone()
        if recent and int(recent["c"]) >= 5:
            raise HTTPException(status_code=429, detail="Too many verification codes requested; try again later")
        conn.execute(
            "UPDATE email_verification_codes SET used_at = NOW() WHERE user_id = %s AND used_at IS NULL",
            (user["id"],),
        )
        code = f"{secrets.randbelow(1_000_000):06d}"
        conn.execute(
            """
            INSERT INTO email_verification_codes (user_id, institutional_email, code_hash, expires_at)
            VALUES (%s, %s, %s, %s)
            """,
            (
                user["id"],
                email,
                hash_token(f"{user['id']}:{code}"),
                datetime.now(timezone.utc) + timedelta(seconds=settings.VERIFICATION_CODE_TTL_SEC),
            ),
        )
        conn.execute(
            "UPDATE profiles SET verification_status = 'PENDING', updated_at = NOW() WHERE id = %s AND verification_status <> 'VERIFIED'",
            (user["id"],),
        )
        return code

    code = db.run_in_transaction(_tx)
    send_verification_code_email(email, code)
    return {"sent": True, "institutionalEmail": email, "expiresInSeconds": settings.VERIFICATION_CODE_TTL_SEC}


@router.post("/verification/email/confirm")
def confirm_email_verification(
    req: EmailVerificationConfirmReq,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        row = conn.execute(
            """
            SELECT * FROM email_verification_codes
            WHERE user_id = %s AND used_at IS NULL
            ORDER BY created_at DESC LIMIT 1
            FOR UPDATE
            """,
            (user["id"],),
        ).fetchone()
        if not row or row["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="No active verification code; request a new one")
        if int(row["attempts"]) >= settings.VERIFICATION_CODE_MAX_ATTEMPTS:
            conn.execute("UPDATE email_verification_codes SET used_at = NOW() WHERE id = %s", (row["id"],))
            return {"_locked": True}
        expected = hash_token(f"{user['id']}:{req.code}")
        if not hmac.compare_digest(expected, row["code_hash"]):
            conn.execute("UPDATE email_verification_codes SET attempts = attempts + 1 WHERE id = %s", (row["id"],))
            return {"_invalid": True, "remaining": settings.VERIFICATION_CODE_MAX_ATTEMPTS - int(row["attempts"]) - 1}

        conn.execute("UPDATE email_verification_codes SET used_at = NOW() WHERE id = %s", (row["id"],))
        conn.execute(
            """
            INSERT INTO student_verifications (user_id, method, status, institutional_email)
            VALUES (%s, 'INSTITUTIONAL_EMAIL', 'VERIFIED', %s)
            """,
            (user["id"], row["institutional_email"]),
        )
        conn.execute(
            "UPDATE profiles SET verification_status = 'VERIFIED', updated_at = NOW() WHERE id = %s",
            (user["id"],),
        )
        record_audit_log(
            conn,
            actor_id=user["id"],
            action="VERIFICATION_SUBMITTED",
            entity_type="PROFILE",
            entity_id=user["id"],
            metadata={"method": "INSTITUTIONAL_EMAIL", "status": "VERIFIED"},
        )
        return {"status": "VERIFIED", "method": "INSTITUTIONAL_EMAIL"}

    result = db.run_in_transaction(_tx)
    if result.get("_locked"):
        raise HTTPException(status_code=429, detail="Too many incorrect attempts; request a new code")
    if result.get("_invalid"):
        raise HTTPException(
            status_code=400,
            detail=f"Incorrect code ({max(0, int(result['remaining']))} attempts remaining)",
        )
    return result


@router.get("/users/me/blocks")
def list_blocked_users(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT b.blocked_id, p.display_name, b.reason, b.created_at
            FROM blocked_users b
            JOIN profiles p ON p.id = b.blocked_id
            WHERE b.blocker_id = %s
            ORDER BY b.created_at DESC
            """,
            (user["id"],),
        ).fetchall()
        conn.commit()
        return {
            "items": [
                {
                    "blockedId": str(r["blocked_id"]),
                    "displayName": r["display_name"],
                    "reason": r["reason"],
                    "createdAt": r["created_at"].isoformat(),
                }
                for r in rows
            ]
        }


@router.post("/users/{target_id}/block")
def block_user(
    target_id: str,
    body: Optional[BlockReq] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if target_id == user["id"]:
        raise HTTPException(status_code=400, detail="Cannot block yourself")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        exists = conn.execute("SELECT 1 FROM profiles WHERE id = %s", (target_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Target user not found")
        conn.execute(
            """
            INSERT INTO blocked_users (blocker_id, blocked_id, reason)
            VALUES (%s, %s, %s)
            ON CONFLICT (blocker_id, blocked_id) DO NOTHING
            """,
            (user["id"], target_id, body.reason if body else None),
        )
        return {"blocked": True, "targetId": target_id}

    return db.run_in_transaction(_tx)


@router.delete("/users/{target_id}/block")
def unblock_user(target_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        conn.execute(
            "DELETE FROM blocked_users WHERE blocker_id = %s AND blocked_id = %s",
            (user["id"], target_id),
        )
        return {"blocked": False, "targetId": target_id}

    return db.run_in_transaction(_tx)


@router.post("/reports")
def submit_report(req: ReportReq, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if req.targetType not in ("USER", "TASK", "REVIEW", "MESSAGE", "ORDER"):
        raise HTTPException(status_code=400, detail="Invalid report targetType")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        row = conn.execute(
            """
            INSERT INTO reports (reporter_id, target_type, target_id, reason)
            VALUES (%s, %s, %s, %s)
            RETURNING id, status, created_at
            """,
            (user["id"], req.targetType, req.targetId, req.reason.strip()),
        ).fetchone()
        assert row is not None
        record_audit_log(
            conn,
            actor_id=user["id"],
            action="REPORT_SUBMITTED",
            entity_type=req.targetType,
            entity_id=req.targetId,
            metadata={"reportId": str(row["id"])},
        )
        return {
            "reportId": str(row["id"]),
            "status": row["status"],
            "createdAt": row["created_at"].isoformat(),
        }

    return db.run_in_transaction(_tx)
