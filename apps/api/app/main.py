"""
CampusConnect V3.0 — Authoritative Consolidated FastAPI Modular Monolith
Single source of truth for REST API, Authentication, Invitations, Marketplace,
5-Stage Matching, Atomic Bookings, Double-Entry Ledger, Messaging, Disputes & Admin.
"""
import asyncio
import json
import math
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.core.security import (
    create_jwt,
    decode_jwt,
    hash_password,
    haversine_km,
    iso_now,
    round_half_up_bps,
    utcnow,
    verify_password,
)
from app.database import db
from app.services.ledger import (
    SSE_QUEUES,
    emit_notification,
    ensure_account,
    execute_settlement,
    post_double_entry,
    set_sse_loop,
    update_reputation_stats,
)
from app.workers.expiry import expire_overdue_reservations_and_tasks

app = FastAPI(
    title="CampusConnect API (V3.0 Consolidated Monolith)",
    version="3.0.0",
    description="Authoritative REST API for CampusConnect Student-to-Student Service Marketplace.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def on_startup():
    set_sse_loop(asyncio.get_running_loop())
    db.init_db()


# ==============================================================================
# AUTHENTICATION & AUTHORIZATION DEPENDENCIES
# ==============================================================================
def get_current_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization[7:]
    payload = decode_jwt(token, expected_type="access")
    conn = db.get_conn()
    try:
        jti = payload.get("jti")
        if jti:
            revoked = conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (jti,)).fetchone()
            if revoked:
                raise HTTPException(status_code=401, detail="Token has been revoked")
        row = conn.execute("SELECT * FROM profiles WHERE id = ?", (payload["sub"],)).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="Account not found")
        if not row["is_active"]:
            raise HTTPException(status_code=403, detail="Account has been disabled")
        if row["marketplace_restricted"]:
            raise HTTPException(status_code=403, detail="Account is restricted from marketplace operations")
        user_dict = dict(row)
        user_dict["_jwt_jti"] = jti
        user_dict["_jwt_exp"] = payload.get("exp")
        return user_dict
    finally:
        conn.close()


def require_admin(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if user["role"] != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator privileges required")
    return user


def assert_task_visible(conn: sqlite3.Connection, task: sqlite3.Row, user: Dict[str, Any]) -> None:
    """Enforces visibility scope and blocked-user boundaries even if task ID is known."""
    if user["role"] == "ADMIN" or task["requester_id"] == user["id"]:
        return
    # Check if user is the assigned provider on an order for this task
    assigned = conn.execute("SELECT 1 FROM orders WHERE task_id = ? AND provider_id = ?", (task["id"], user["id"])).fetchone()
    if assigned:
        return
    # Blocked relationship check
    blk = conn.execute(
        "SELECT 1 FROM blocked_users WHERE (blocker_id = ? AND blocked_id = ?) OR (blocker_id = ? AND blocked_id = ?)",
        (user["id"], task["requester_id"], task["requester_id"], user["id"]),
    ).fetchone()
    if blk:
        raise HTTPException(status_code=403, detail="Task is not accessible due to user block")

    scope = task["visibility_scope"]
    if scope == "SAME_COLLEGE" and task["college_id"] != user["college_id"]:
        raise HTTPException(status_code=403, detail="Task visibility is restricted to the requester's college")
    if scope == "SELECTED_COLLEGES":
        sel = set(json.loads(task["selected_college_ids"] or "[]"))
        if user["college_id"] not in sel and task["college_id"] != user["college_id"]:
            raise HTTPException(status_code=403, detail="Task visibility is restricted to selected colleges")
    if scope == "CITY_WIDE":
        t_city = conn.execute("SELECT city FROM colleges WHERE id = ?", (task["college_id"],)).fetchone()["city"]
        u_city = conn.execute("SELECT city FROM colleges WHERE id = ?", (user["college_id"],)).fetchone()["city"]
        if t_city != u_city:
            raise HTTPException(status_code=403, detail="Task visibility is restricted to the requester's city")


# ==============================================================================
# REQUEST SCHEMAS
# ==============================================================================
class RegisterReq(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)
    displayName: str = Field(min_length=2, max_length=80)
    collegeId: str
    department: Optional[str] = None
    graduationYear: Optional[int] = None
    inviteCode: Optional[str] = None
    skills: List[str] = []
    categoryIds: List[str] = []


class LoginReq(BaseModel):
    email: str
    password: str


class RefreshReq(BaseModel):
    refreshToken: str


class PasswordResetRequestReq(BaseModel):
    email: str


class PasswordResetConfirmReq(BaseModel):
    resetToken: str
    newPassword: str = Field(min_length=8, max_length=128)


class VerifyReq(BaseModel):
    method: str = "DEMO_SYNTHETIC"
    institutionalEmail: Optional[str] = None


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
    estimatedDurationMinutes: Optional[int] = Field(default=None, ge=15, le=480)
    visibilityScope: Optional[str] = None
    categoryFields: Optional[Dict[str, Any]] = None


class IncreasePriceReq(BaseModel):
    newPricePaise: int = Field(ge=settings.MIN_PRICE_PAISE, le=settings.MAX_PRICE_PAISE)
    expectedPriceVersion: int = Field(ge=1)


class AcceptTaskReq(BaseModel):
    expectedPriceVersion: int = Field(ge=1)
    idempotencyKey: str = Field(min_length=6, max_length=128)


class CommitReq(BaseModel):
    idempotencyKey: str = Field(min_length=6, max_length=128)
    acceptedTerms: bool = True


class CompleteOrderReq(BaseModel):
    completionNotes: str = Field(min_length=3, max_length=1500)


class ReviewReq(BaseModel):
    orderId: str
    rating: int = Field(ge=1, le=5)
    comment: Optional[str] = None


class MessageReq(BaseModel):
    clientMessageId: str = Field(min_length=4, max_length=128)
    body: str = Field(min_length=1, max_length=2000)


class DisputeReq(BaseModel):
    reason: str = Field(min_length=5, max_length=1500)
    evidenceSummary: Optional[str] = None


class ResolveDisputeReq(BaseModel):
    outcome: str
    resolutionReason: str = Field(min_length=5, max_length=1500)
    idempotencyKey: str = Field(min_length=6, max_length=128)


class CreateInvitationReq(BaseModel):
    code: Optional[str] = None
    maxUses: int = Field(default=1, ge=1, le=500)
    expiresInHours: int = Field(default=168, ge=1, le=2160)


class VerificationDecisionReq(BaseModel):
    status: str  # VERIFIED | REJECTED | EXPIRED
    reason: Optional[str] = None


class UserStatusReq(BaseModel):
    isActive: Optional[bool] = None
    marketplaceRestricted: Optional[bool] = None
    reason: Optional[str] = None


# ==============================================================================
# HEALTH & REALTIME SSE
# ==============================================================================
@app.get("/api/v1/health")
def health():
    return {
        "status": "ok",
        "service": "campus-connect-api-v3",
        "engine": db.get_backend_engine_name(),
        "demoMode": settings.DEMO_MODE,
        "timestamp": iso_now(),
    }


@app.get("/api/v1/health/ready")
def health_ready():
    conn = db.get_conn()
    try:
        conn.execute("SELECT 1").fetchone()
        return {"status": "ready", "database": db.get_backend_engine_name(), "timestamp": iso_now()}
    finally:
        conn.close()


@app.get("/api/v1/realtime/events")
async def realtime_events(request: Request, token: str = Query(...)):
    payload = decode_jwt(token, expected_type="access")
    user_id = payload["sub"]
    q: asyncio.Queue = asyncio.Queue()
    SSE_QUEUES.setdefault(user_id, []).append(q)

    async def event_stream():
        try:
            yield f"data: {json.dumps({'eventType': 'CONNECTED', 'userId': user_id})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(ev)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            if user_id in SSE_QUEUES and q in SSE_QUEUES[user_id]:
                SSE_QUEUES[user_id].remove(q)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ==============================================================================
# P0 REMEDIATED AUTHENTICATION & INVITATION ENFORCEMENT
# ==============================================================================
@app.post("/api/v1/auth/register")
def register(req: RegisterReq):
    uid = str(uuid.uuid4())
    now = iso_now()
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")

            # P0: Mandatory demonstration invitation validation in DEMO_MODE
            if settings.DEMO_MODE:
                if not req.inviteCode or not req.inviteCode.strip():
                    raise HTTPException(status_code=403, detail="An authorized invitation code is required to register in demonstration mode")
                code = req.inviteCode.strip()
                inv = conn.execute("SELECT * FROM demo_invitations WHERE code = ?", (code,)).fetchone()
                if not inv or not inv["is_active"]:
                    raise HTTPException(status_code=403, detail="Invalid or inactive invitation code")
                if inv["expires_at"] <= now:
                    raise HTTPException(status_code=403, detail="Invitation code has expired")
                if inv["used_count"] >= inv["max_uses"]:
                    raise HTTPException(status_code=403, detail="Invitation code has already been exhausted")
                conn.execute("UPDATE demo_invitations SET used_count = used_count + 1 WHERE code = ?", (code,))

            college = conn.execute("SELECT * FROM colleges WHERE id = ? AND is_active = 1", (req.collegeId,)).fetchone()
            if not college:
                raise HTTPException(status_code=400, detail="Invalid collegeId")
            zones = json.loads(college["synthetic_zones"])
            z0 = zones[0] if zones else {"code": None, "lat": None, "lng": None}
            email_norm = req.email.lower().strip()
            try:
                conn.execute(
                    """INSERT INTO profiles (id, email, password_hash, display_name, college_id, department, graduation_year,
                       role, verification_status, availability_status, synthetic_zone_code, synthetic_lat, synthetic_lng, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,'STUDENT','UNVERIFIED','AVAILABLE',?,?,?,?,?)""",
                    (uid, email_norm, hash_password(req.password), req.displayName.strip(), req.collegeId,
                     req.department, req.graduationYear, z0["code"], z0["lat"], z0["lng"], now, now),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(status_code=409, detail="Email already registered")

            for s in req.skills[:15]:
                conn.execute("INSERT OR IGNORE INTO user_skills (user_id, skill) VALUES (?,?)", (uid, s.strip().lower()))
            conn.execute(
                "INSERT OR IGNORE INTO user_preferences (user_id, preferred_category_ids, updated_at) VALUES (?,?,?)",
                (uid, json.dumps(req.categoryIds), now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO provider_reputation_statistics (provider_id, updated_at) VALUES (?,?)",
                (uid, now),
            )
            faucet_id = ensure_account(conn, "PLATFORM:DEMO_FAUCET", "DEMO_FAUCET")
            user_acct_id = ensure_account(conn, f"USER:{uid}:AVAILABLE", "USER_AVAILABLE", owner_user_id=uid)
            post_double_entry(
                conn,
                tx_type="DEMO_INITIAL_CREDIT",
                description="Initial synthetic demonstration credit",
                entries=[
                    {"account_id": faucet_id, "entry_type": "DEBIT", "amount_paise": settings.INITIAL_DEMO_CREDIT_PAISE},
                    {"account_id": user_acct_id, "entry_type": "CREDIT", "amount_paise": settings.INITIAL_DEMO_CREDIT_PAISE},
                ],
                idempotency_key=f"demo-credit-{uid}",
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    access_token = create_jwt({"sub": uid, "email": email_norm, "role": "STUDENT"}, token_type="access")
    refresh_token = create_jwt({"sub": uid, "role": "STUDENT"}, token_type="refresh")
    return {
        "userId": uid,
        "token": access_token,
        "refreshToken": refresh_token,
        "verificationStatus": "UNVERIFIED",
        "simulatedBalancePaise": settings.INITIAL_DEMO_CREDIT_PAISE,
    }


@app.post("/api/v1/auth/login")
def login(req: LoginReq):
    conn = db.get_conn()
    try:
        user = conn.execute("SELECT * FROM profiles WHERE email = ?", (req.email.lower().strip(),)).fetchone()
        if not user or not verify_password(req.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        if not user["is_active"]:
            raise HTTPException(status_code=403, detail="Account has been disabled")
        access_token = create_jwt({"sub": user["id"], "email": user["email"], "role": user["role"]}, token_type="access")
        refresh_token = create_jwt({"sub": user["id"], "role": user["role"]}, token_type="refresh")
        return {
            "userId": user["id"],
            "token": access_token,
            "refreshToken": refresh_token,
            "role": user["role"],
            "verificationStatus": user["verification_status"],
        }
    finally:
        conn.close()


@app.post("/api/v1/auth/refresh")
def refresh_session(req: RefreshReq):
    payload = decode_jwt(req.refreshToken, expected_type="refresh")
    conn = db.get_conn()
    try:
        if payload.get("jti"):
            rev = conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (payload["jti"],)).fetchone()
            if rev:
                raise HTTPException(status_code=401, detail="Refresh token revoked")
        user = conn.execute("SELECT * FROM profiles WHERE id = ?", (payload["sub"],)).fetchone()
        if not user or not user["is_active"]:
            raise HTTPException(status_code=403, detail="Account unavailable")
        new_access = create_jwt({"sub": user["id"], "email": user["email"], "role": user["role"]}, token_type="access")
        return {"token": new_access, "userId": user["id"], "role": user["role"]}
    finally:
        conn.close()


@app.post("/api/v1/auth/logout")
def logout(user: Dict[str, Any] = Depends(get_current_user)):
    jti = user.get("_jwt_jti")
    if jti:
        with db.DB_WRITE_LOCK:
            conn = db.get_conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                exp_iso = datetime.fromtimestamp(user.get("_jwt_exp", int(utcnow().timestamp()) + 3600), tz=timezone.utc).isoformat()
                conn.execute(
                    "INSERT OR IGNORE INTO revoked_tokens (jti, user_id, expires_at, revoked_at) VALUES (?,?,?,?)",
                    (jti, user["id"], exp_iso, iso_now()),
                )
                conn.execute("COMMIT")
            finally:
                conn.close()
    return {"loggedOut": True}


@app.post("/api/v1/auth/password-reset/request")
def request_password_reset(req: PasswordResetRequestReq):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            user = conn.execute("SELECT id FROM profiles WHERE email = ? AND is_active = 1", (req.email.lower().strip(),)).fetchone()
            reset_tok = None
            if user:
                reset_tok = secrets.token_urlsafe(24)
                exp = (utcnow() + timedelta(minutes=30)).isoformat()
                conn.execute(
                    "INSERT INTO password_reset_tokens (token, user_id, expires_at, used, created_at) VALUES (?,?,?,0,?)",
                    (reset_tok, user["id"], exp, iso_now()),
                )
            conn.execute("COMMIT")
            resp: Dict[str, Any] = {"message": "If an account exists for that email, password reset instructions have been issued."}
            if settings.DEMO_MODE and reset_tok:
                resp["demoResetToken"] = reset_tok
            return resp
        finally:
            conn.close()


@app.post("/api/v1/auth/password-reset/confirm")
def confirm_password_reset(req: PasswordResetConfirmReq):
    now = iso_now()
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM password_reset_tokens WHERE token = ?", (req.resetToken,)).fetchone()
            if not row or row["used"] or row["expires_at"] <= now:
                raise HTTPException(status_code=400, detail="Invalid or expired password reset token")
            conn.execute("UPDATE profiles SET password_hash = ?, updated_at = ? WHERE id = ?", (hash_password(req.newPassword), now, row["user_id"]))
            conn.execute("UPDATE password_reset_tokens SET used = 1 WHERE token = ?", (req.resetToken,))
            conn.execute("COMMIT")
            return {"passwordUpdated": True}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


# ==============================================================================
# COLLEGES, CATEGORIES, USERS & VERIFICATION
# ==============================================================================
@app.get("/api/v1/colleges")
def list_colleges(q: Optional[str] = None):
    conn = db.get_conn()
    try:
        if q:
            rows = conn.execute("SELECT * FROM colleges WHERE is_active = 1 AND (name LIKE ? OR short_name LIKE ? OR city LIKE ?) ORDER BY name", (f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
        else:
            rows = conn.execute("SELECT * FROM colleges WHERE is_active = 1 ORDER BY name").fetchall()
        return {"items": [{**dict(r), "approvedDomains": json.loads(r["approved_domains"]), "syntheticZones": json.loads(r["synthetic_zones"])} for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/categories")
def list_categories():
    conn = db.get_conn()
    try:
        rows = conn.execute("SELECT * FROM categories WHERE is_active = 1 ORDER BY name").fetchall()
        return {"items": [{**dict(r), "supportsRemote": bool(r["supports_remote"]), "fields": json.loads(r["fields_json"])} for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/categories/{category_id}")
def get_category(category_id: str):
    conn = db.get_conn()
    try:
        r = conn.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Category not found")
        return {**dict(r), "supportsRemote": bool(r["supports_remote"]), "fields": json.loads(r["fields_json"])}
    finally:
        conn.close()


@app.get("/api/v1/users/me")
def get_me(user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        college = conn.execute("SELECT name, short_name, city FROM colleges WHERE id = ?", (user["college_id"],)).fetchone()
        skills = [r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = ?", (user["id"],)).fetchall()]
        acct = conn.execute("SELECT balance_paise FROM simulated_accounts WHERE account_code = ?", (f"USER:{user['id']}:AVAILABLE",)).fetchone()
        rep = conn.execute("SELECT * FROM provider_reputation_statistics WHERE provider_id = ?", (user["id"],)).fetchone()
        return {
            "id": user["id"],
            "displayName": user["display_name"],
            "collegeId": user["college_id"],
            "collegeName": college["name"] if college else None,
            "department": user["department"],
            "graduationYear": user["graduation_year"],
            "role": user["role"],
            "verificationStatus": user["verification_status"],
            "availabilityStatus": user["availability_status"],
            "syntheticZoneCode": user["synthetic_zone_code"],
            "skills": skills,
            "simulatedBalancePaise": acct["balance_paise"] if acct else 0,
            "overallRating": rep["overall_avg_rating"] if rep else 0,
            "overallReviewCount": rep["overall_review_count"] if rep else 0,
            "completedOrdersCount": rep["total_completed_orders"] if rep else 0,
        }
    finally:
        conn.close()


@app.get("/api/v1/users/{target_id}/public-profile")
def get_public_profile(target_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    """Public profile projection — strictly omits private email and auth data."""
    conn = db.get_conn()
    try:
        row = conn.execute(
            """SELECT p.id, p.display_name, p.college_id, c.name AS college_name, p.department, p.graduation_year,
                      p.verification_status, p.availability_status, p.synthetic_zone_code
               FROM profiles p JOIN colleges c ON c.id = p.college_id
               WHERE p.id = ? AND p.is_active = 1""",
            (target_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Profile not found")
        skills = [r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = ?", (target_id,)).fetchall()]
        rep = conn.execute("SELECT * FROM provider_reputation_statistics WHERE provider_id = ?", (target_id,)).fetchone()
        return {
            **dict(row),
            "skills": skills,
            "overallRating": rep["overall_avg_rating"] if rep else 0,
            "overallReviewCount": rep["overall_review_count"] if rep else 0,
            "completedOrdersCount": rep["total_completed_orders"] if rep else 0,
        }
    finally:
        conn.close()


@app.patch("/api/v1/users/me")
def update_me(body: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)):
    for forbidden in ("role", "verificationStatus", "verification_status", "simulatedBalancePaise", "isActive", "is_active", "marketplaceRestricted"):
        if forbidden in body:
            raise HTTPException(status_code=403, detail=f"Field '{forbidden}' is strictly server-controlled")
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """UPDATE profiles SET display_name = COALESCE(?, display_name),
                   department = COALESCE(?, department), graduation_year = COALESCE(?, graduation_year),
                   synthetic_zone_code = COALESCE(?, synthetic_zone_code),
                   synthetic_lat = COALESCE(?, synthetic_lat), synthetic_lng = COALESCE(?, synthetic_lng),
                   updated_at = ? WHERE id = ?""",
                (body.get("displayName"), body.get("department"), body.get("graduationYear"),
                 body.get("syntheticZoneCode"), body.get("syntheticLat"), body.get("syntheticLng"), iso_now(), user["id"]),
            )
            if "skills" in body and isinstance(body["skills"], list):
                conn.execute("DELETE FROM user_skills WHERE user_id = ?", (user["id"],))
                for s in body["skills"][:15]:
                    conn.execute("INSERT OR IGNORE INTO user_skills (user_id, skill) VALUES (?,?)", (user["id"], str(s).strip().lower()))
            if "categoryIds" in body and isinstance(body["categoryIds"], list):
                conn.execute("UPDATE user_preferences SET preferred_category_ids = ?, updated_at = ? WHERE user_id = ?", (json.dumps(body["categoryIds"]), iso_now(), user["id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
    return get_me(user)


@app.patch("/api/v1/users/me/availability")
def update_availability(body: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)):
    status = body.get("availabilityStatus")
    if status and status not in ("AVAILABLE", "BUSY", "UNAVAILABLE", "REMOTE_ONLY"):
        raise HTTPException(status_code=400, detail="Invalid availabilityStatus")
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if status:
                conn.execute("UPDATE profiles SET availability_status = ?, updated_at = ? WHERE id = ?", (status, iso_now(), user["id"]))
            if "windows" in body and isinstance(body["windows"], list):
                conn.execute("DELETE FROM user_availability WHERE user_id = ?", (user["id"],))
                for w in body["windows"]:
                    conn.execute("INSERT INTO user_availability (id, user_id, start_at, end_at) VALUES (?,?,?,?)", (str(uuid.uuid4()), user["id"], w["startAt"], w["endAt"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
    return {"status": "updated", "availabilityStatus": status or user["availability_status"]}


@app.get("/api/v1/verification/status")
def verification_status(user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        rows = conn.execute("SELECT * FROM student_verifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 5", (user["id"],)).fetchall()
        return {"status": user["verification_status"], "history": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/verification/submit")
def verification_submit(req: VerifyReq, user: Dict[str, Any] = Depends(get_current_user)):
    next_status = "PENDING"
    if req.method == "DEMO_SYNTHETIC":
        if not (settings.DEMO_MODE and settings.ALLOW_SYNTHETIC_VERIFICATION):
            raise HTTPException(status_code=403, detail="Synthetic demo verification disabled outside demonstration mode")
        next_status = "VERIFIED"
    now = iso_now()
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO student_verifications (id, user_id, method, status, institutional_email, created_at) VALUES (?,?,?,?,?,?)",
                (str(uuid.uuid4()), user["id"], req.method, next_status, req.institutionalEmail, now),
            )
            conn.execute("UPDATE profiles SET verification_status = ?, updated_at = ? WHERE id = ?", (next_status, now, user["id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
    return {"status": next_status, "method": req.method}


@app.post("/api/v1/users/{target_id}/block")
def block_user(target_id: str, body: Dict[str, Any] = {}, user: Dict[str, Any] = Depends(get_current_user)):
    if target_id == user["id"]:
        raise HTTPException(status_code=400, detail="Cannot block yourself")
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT OR IGNORE INTO blocked_users (blocker_id, blocked_id, reason, created_at) VALUES (?,?,?,?)", (user["id"], target_id, body.get("reason"), iso_now()))
            conn.execute("COMMIT")
        finally:
            conn.close()
    return {"blocked": True, "targetId": target_id}


# ==============================================================================
# MARKETPLACE TASKS (CREATE, EDIT, PUBLISH, CANCEL, PRICE INCREASE, ACCEPT)
# ==============================================================================
@app.post("/api/v1/tasks")
def create_task(req: CreateTaskReq, user: Dict[str, Any] = Depends(get_current_user)):
    if user["verification_status"] != "VERIFIED":
        raise HTTPException(status_code=403, detail="Only verified students can create service requests")
    combined = f"{req.title} {req.description}".lower()
    for kw in settings.PROHIBITED_KEYWORDS:
        if kw in combined:
            raise HTTPException(status_code=400, detail=f"Prohibited service request content: '{kw}'")

    # Schedule consistency validation
    try:
        start_dt = datetime.fromisoformat(req.preferredStartAt.replace("Z", "+00:00"))
        dead_dt = datetime.fromisoformat(req.completionDeadlineAt.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid ISO-8601 schedule timestamp")
    if dead_dt <= start_dt:
        raise HTTPException(status_code=400, detail="completionDeadlineAt must be strictly after preferredStartAt")

    tid = str(uuid.uuid4())
    now = iso_now()
    expires_at = req.expiresAt or (utcnow() + timedelta(hours=24)).isoformat()
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cat = conn.execute("SELECT * FROM categories WHERE id = ? AND is_active = 1", (req.categoryId,)).fetchone()
            if not cat:
                raise HTTPException(status_code=400, detail="Invalid or inactive categoryId")
            # Validate category-specific required fields
            for field_def in json.loads(cat["fields_json"] or "[]"):
                if field_def.get("required") and not req.categoryFields.get(field_def["key"]):
                    raise HTTPException(status_code=400, detail=f"Missing required category field: {field_def['key']}")

            conn.execute(
                """INSERT INTO tasks (id, requester_id, category_id, college_id, title, description, initial_price_paise,
                   current_price_paise, currency, price_version, preferred_start_at, estimated_duration_minutes,
                   completion_deadline_at, expires_at, service_mode, visibility_scope, selected_college_ids,
                   synthetic_zone_code, synthetic_lat, synthetic_lng, category_fields, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,'INR',1,?,?,?,?,?,?,?,?,?,?,?,'DRAFT',?,?)""",
                (tid, user["id"], req.categoryId, user["college_id"], req.title, req.description,
                 req.initialPricePaise, req.initialPricePaise, req.preferredStartAt, req.estimatedDurationMinutes,
                 req.completionDeadlineAt, expires_at, req.serviceMode, req.visibilityScope,
                 json.dumps(req.selectedCollegeIds), user["synthetic_zone_code"], user["synthetic_lat"], user["synthetic_lng"],
                 json.dumps(req.categoryFields), now, now),
            )
            for s in req.requiredSkills[:15]:
                conn.execute("INSERT OR IGNORE INTO task_required_skills (task_id, skill) VALUES (?,?)", (tid, s.strip().lower()))
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.patch("/api/v1/tasks/{task_id}")
def update_task(task_id: str, req: UpdateTaskReq, user: Dict[str, Any] = Depends(get_current_user)):
    """Allows requester to edit task requirements ONLY before acceptance (DRAFT or OPEN)."""
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can edit task")
            if task["status"] not in ("DRAFT", "OPEN"):
                raise HTTPException(status_code=409, detail="Material task details cannot be edited after acceptance")
            text = f"{req.title or task['title']} {req.description or task['description']}".lower()
            for kw in settings.PROHIBITED_KEYWORDS:
                if kw in text:
                    raise HTTPException(status_code=400, detail=f"Prohibited content: '{kw}'")
            conn.execute(
                """UPDATE tasks SET title = COALESCE(?, title), description = COALESCE(?, description),
                   estimated_duration_minutes = COALESCE(?, estimated_duration_minutes),
                   visibility_scope = COALESCE(?, visibility_scope),
                   category_fields = COALESCE(?, category_fields), updated_at = ? WHERE id = ?""",
                (req.title, req.description, req.estimatedDurationMinutes, req.visibilityScope,
                 json.dumps(req.categoryFields) if req.categoryFields is not None else None, iso_now(), task_id),
            )
            if req.requiredSkills is not None:
                conn.execute("DELETE FROM task_required_skills WHERE task_id = ?", (task_id,))
                for s in req.requiredSkills[:15]:
                    conn.execute("INSERT OR IGNORE INTO task_required_skills (task_id, skill) VALUES (?,?)", (task_id, s.strip().lower()))
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/tasks/{task_id}/publish")
def publish_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can publish")
            if task["status"] != "DRAFT":
                raise HTTPException(status_code=409, detail=f"Cannot publish task in status {task['status']}")
            conn.execute("UPDATE tasks SET status = 'OPEN', updated_at = ? WHERE id = ?", (iso_now(), task_id))
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/tasks/{task_id}/cancel")
def cancel_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can cancel task")
            if task["status"] not in ("DRAFT", "OPEN"):
                raise HTTPException(status_code=409, detail="Task cannot be cancelled directly once reserved/booked; cancel the order instead")
            conn.execute("UPDATE tasks SET status = 'CANCELLED', updated_at = ? WHERE id = ?", (iso_now(), task_id))
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/tasks")
def list_tasks(categoryId: Optional[str] = None, mine: bool = False, user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        if mine:
            rows = conn.execute("SELECT * FROM tasks WHERE requester_id = ? ORDER BY created_at DESC LIMIT 50", (user["id"],)).fetchall()
            return {"items": [dict(r) for r in rows]}
        sql = "SELECT * FROM tasks WHERE status = 'OPEN' AND expires_at > ?"
        params: List[Any] = [iso_now()]
        if categoryId:
            sql += " AND category_id = ?"
            params.append(categoryId)
        sql += " ORDER BY created_at DESC LIMIT 100"
        visible = []
        for r in conn.execute(sql, params).fetchall():
            try:
                assert_task_visible(conn, r, user)
                visible.append(dict(r))
            except HTTPException:
                continue
        return {"items": visible[:50]}
    finally:
        conn.close()


@app.get("/api/v1/tasks/{task_id}")
def get_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        t = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_visible(conn, t, user)
        skills = [r["skill"] for r in conn.execute("SELECT skill FROM task_required_skills WHERE task_id = ?", (task_id,)).fetchall()]
        return {**dict(t), "requiredSkills": skills}
    finally:
        conn.close()


@app.post("/api/v1/tasks/{task_id}/increase-price")
def increase_price(task_id: str, req: IncreasePriceReq, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can increase price")
            if task["status"] != "OPEN":
                raise HTTPException(status_code=409, detail="Price can only be increased while OPEN")
            if task["price_version"] != req.expectedPriceVersion:
                raise HTTPException(status_code=409, detail={"message": "Stale price version", "currentPriceVersion": task["price_version"], "currentPricePaise": task["current_price_paise"]})
            if req.newPricePaise <= task["current_price_paise"]:
                raise HTTPException(status_code=400, detail="New price must be strictly greater than current price")

            next_ver = task["price_version"] + 1
            now = iso_now()
            conn.execute("UPDATE tasks SET current_price_paise = ?, price_version = ?, updated_at = ? WHERE id = ?", (req.newPricePaise, next_ver, now, task_id))
            conn.execute(
                "INSERT INTO task_price_history (id, task_id, previous_price_paise, new_price_paise, revision_number, author_id, created_at) VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), task_id, task["current_price_paise"], req.newPricePaise, next_ver, user["id"], now),
            )
            invited = conn.execute("SELECT provider_id FROM task_invitations WHERE task_id = ?", (task_id,)).fetchall()
            for inv in invited:
                emit_notification(conn, inv["provider_id"], "TASK_PRICE_INCREASED", "Price Increased", f"Offered price updated to ₹{req.newPricePaise/100:.0f}", {"taskId": task_id, "newPricePaise": req.newPricePaise, "priceVersion": next_ver}, dedupe_key=f"price-{task_id}-v{next_ver}")
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/tasks/{task_id}/price-history")
def get_price_history(task_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        t = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_visible(conn, t, user)
        rows = conn.execute("SELECT * FROM task_price_history WHERE task_id = ? ORDER BY revision_number ASC", (task_id,)).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/tasks/{task_id}/invitations")
def invite_provider(task_id: str, body: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)):
    provider_id = body.get("providerId")
    if not provider_id or provider_id == user["id"]:
        raise HTTPException(status_code=400, detail="Valid providerId required")
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task or task["requester_id"] != user["id"] or task["status"] != "OPEN":
                raise HTTPException(status_code=403, detail="Cannot invite for this task")
            inv_id = str(uuid.uuid4())
            conn.execute(
                "INSERT OR IGNORE INTO task_invitations (id, task_id, requester_id, provider_id, status, created_at) VALUES (?,?,?,?,'SENT',?)",
                (inv_id, task_id, user["id"], provider_id, iso_now()),
            )
            emit_notification(conn, provider_id, "PROVIDER_INVITATION", "New Service Invitation", f"You were invited to '{task['title']}'", {"taskId": task_id}, dedupe_key=f"inv-{task_id}-{provider_id}")
            conn.execute("COMMIT")
            return {"invitationId": inv_id, "taskId": task_id, "providerId": provider_id, "status": "SENT"}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/tasks/{task_id}/accept")
def accept_task(task_id: str, req: AcceptTaskReq, user: Dict[str, Any] = Depends(get_current_user)):
    if user["verification_status"] != "VERIFIED":
        raise HTTPException(status_code=403, detail="Only verified students can accept tasks")
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            idem = conn.execute("SELECT response_json FROM idempotency_keys WHERE key = ?", (req.idempotencyKey,)).fetchone()
            if idem:
                conn.execute("ROLLBACK")
                return json.loads(idem["response_json"])

            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] == user["id"]:
                raise HTTPException(status_code=403, detail="Cannot accept your own request")
            assert_task_visible(conn, task, user)
            if task["status"] != "OPEN":
                raise HTTPException(status_code=409, detail="Task has already been reserved or is no longer open")
            if task["expires_at"] <= iso_now():
                raise HTTPException(status_code=409, detail="Task has expired")
            if task["price_version"] != req.expectedPriceVersion:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "Stale price version", "currentPricePaise": task["current_price_paise"], "currentPriceVersion": task["price_version"]},
                )

            start_dt = datetime.fromisoformat(task["preferred_start_at"].replace("Z", "+00:00"))
            end_dt = start_dt + timedelta(minutes=int(task["estimated_duration_minutes"]))
            start_iso, end_iso = start_dt.isoformat(), end_dt.isoformat()
            overlap = conn.execute(
                """SELECT id FROM orders WHERE provider_id = ?
                   AND status IN ('RESERVED','AWAITING_COMMITMENTS','CONFIRMED','IN_PROGRESS','COMPLETION_SUBMITTED')
                   AND scheduled_start_at < ? AND scheduled_end_at > ?""",
                (user["id"], end_iso, start_iso),
            ).fetchone()
            if overlap:
                raise HTTPException(status_code=409, detail="Provider has an overlapping active booking")

            policy = conn.execute("SELECT * FROM financial_policy_versions WHERE is_active = 1 LIMIT 1").fetchone()
            deposit_paise = round_half_up_bps(int(task["current_price_paise"]), int(policy["provider_deposit_bps"]))
            commission_paise = round_half_up_bps(int(task["current_price_paise"]), int(policy["success_commission_bps"]))
            res_exp = (utcnow() + timedelta(seconds=settings.RESERVATION_TIMEOUT_SEC)).isoformat()
            now = iso_now()

            cur = conn.execute(
                "UPDATE tasks SET status = 'RESERVED', updated_at = ? WHERE id = ? AND status = 'OPEN' AND price_version = ?",
                (now, task_id, req.expectedPriceVersion),
            )
            if cur.rowcount != 1:
                raise HTTPException(status_code=409, detail="Concurrent acceptance conflict")

            oid = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO orders (id, task_id, requester_id, provider_id, category_id, status, reservation_expires_at,
                   scheduled_start_at, scheduled_end_at, created_at, updated_at)
                   VALUES (?,?,?,?,?,'AWAITING_COMMITMENTS',?,?,?,?,?)""",
                (oid, task_id, task["requester_id"], user["id"], task["category_id"], res_exp, start_iso, end_iso, now, now),
            )
            conn.execute(
                """INSERT INTO order_terms_snapshots (order_id, accepted_price_paise, deposit_bps, deposit_amount_paise,
                   success_commission_bps, success_commission_paise, compensation_bps, financial_policy_version,
                   service_title, service_description, completion_deadline_at, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (oid, task["current_price_paise"], policy["provider_deposit_bps"], deposit_paise,
                 policy["success_commission_bps"], commission_paise, policy["requester_compensation_bps"],
                 policy["version"], task["title"], task["description"], task["completion_deadline_at"], now),
            )
            conn.execute(
                "INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), oid, None, "AWAITING_COMMITMENTS", user["id"], "Provider accepted request", now),
            )
            conn.execute(
                "INSERT INTO payments (id, order_id, payer_id, amount_paise, fee_paise, status, created_at) VALUES (?,?,?,?,?,'PENDING',?)",
                (str(uuid.uuid4()), oid, task["requester_id"], task["current_price_paise"], commission_paise, now),
            )
            conn.execute(
                "INSERT INTO security_deposits (id, order_id, provider_id, amount_paise, deposit_bps, status, created_at) VALUES (?,?,?,?,?,'PENDING',?)",
                (str(uuid.uuid4()), oid, user["id"], deposit_paise, policy["provider_deposit_bps"], now),
            )
            emit_notification(conn, task["requester_id"], "TASK_ACCEPTED", "Request Accepted", f"{user['display_name']} accepted '{task['title']}'. Confirm simulated payment.", {"orderId": oid, "taskId": task_id}, dedupe_key=f"acc-{oid}")
            emit_notification(conn, user["id"], "DEPOSIT_REQUIRED", "Confirm Security Deposit", f"Confirm ₹{deposit_paise/100:.0f} simulated security deposit to activate booking.", {"orderId": oid}, dedupe_key=f"dep-req-{oid}")

            resp = {
                "orderId": oid,
                "taskId": task_id,
                "status": "AWAITING_COMMITMENTS",
                "acceptedPricePaise": task["current_price_paise"],
                "depositAmountPaise": deposit_paise,
                "successCommissionPaise": commission_paise,
                "reservationExpiresAt": res_exp,
            }
            conn.execute("INSERT INTO idempotency_keys (key, actor_id, operation, response_json, created_at) VALUES (?,?,?,?,?)", (req.idempotencyKey, user["id"], "ACCEPT_TASK", json.dumps(resp), now))
            conn.execute("COMMIT")
            return resp
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


# ==============================================================================
# 5-STAGE BIDIRECTIONAL MATCHING ENGINE (BATCHED SKILL FETCH OPTIMIZATION)
# ==============================================================================
@app.get("/api/v1/matching/feed")
def matching_feed(
    sort: str = Query("recommended"),
    categoryId: Optional[str] = None,
    limit: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
):
    conn = db.get_conn()
    try:
        user_skills = {r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = ?", (user["id"],)).fetchall()}
        pref = conn.execute("SELECT * FROM user_preferences WHERE user_id = ?", (user["id"],)).fetchone()
        pref_cats = set(json.loads(pref["preferred_category_ids"])) if pref else set()
        min_pref_price = pref["min_preferred_price_paise"] if pref else 2000
        user_city = conn.execute("SELECT city FROM colleges WHERE id = ?", (user["college_id"],)).fetchone()["city"]

        sql = """
            SELECT t.*, c.name AS category_name, col.city AS task_city
            FROM tasks t
            JOIN categories c ON c.id = t.category_id
            JOIN colleges col ON col.id = t.college_id
            WHERE t.status = 'OPEN' AND t.expires_at > ? AND t.requester_id != ?
              AND NOT EXISTS (
                  SELECT 1 FROM blocked_users b
                  WHERE (b.blocker_id = ? AND b.blocked_id = t.requester_id)
                     OR (b.blocker_id = t.requester_id AND b.blocked_id = ?)
              )
        """
        params: List[Any] = [iso_now(), user["id"], user["id"], user["id"]]
        if categoryId:
            sql += " AND t.category_id = ?"
            params.append(categoryId)
        sql += " ORDER BY t.created_at DESC LIMIT 200"
        candidates = conn.execute(sql, params).fetchall()

        # Batch fetch required skills for all candidate tasks (eliminates N+1 query!)
        cand_ids = [t["id"] for t in candidates]
        task_skills_map: Dict[str, set] = {tid: set() for tid in cand_ids}
        if cand_ids:
            placeholders = ",".join("?" for _ in cand_ids)
            for row in conn.execute(f"SELECT task_id, skill FROM task_required_skills WHERE task_id IN ({placeholders})", cand_ids).fetchall():
                task_skills_map[row["task_id"]].add(row["skill"])

        results = []
        now_dt = utcnow()
        for t in candidates:
            scope = t["visibility_scope"]
            if scope == "SAME_COLLEGE" and t["college_id"] != user["college_id"]:
                continue
            if scope == "SELECTED_COLLEGES":
                sel = set(json.loads(t["selected_college_ids"]))
                if user["college_id"] not in sel and t["college_id"] != user["college_id"]:
                    continue
            if scope == "CITY_WIDE" and t["task_city"] != user_city:
                continue

            req_skills = task_skills_map.get(t["id"], set())
            cat_rel = 1.0 if (t["category_id"] in pref_cats or not pref_cats) else 0.4
            skill_rel = (len(user_skills & req_skills) / len(req_skills)) if req_skills else 0.5
            avail_comp = 1.0 if user["availability_status"] in ("AVAILABLE", "REMOTE_ONLY") else 0.3
            age_hours = max(0.0, (now_dt - datetime.fromisoformat(t["created_at"].replace("Z", "+00:00"))).total_seconds() / 3600.0)
            freshness = math.exp(-age_hours / 24.0)
            price_comp = min(1.0, t["current_price_paise"] / max(1, min_pref_price)) if min_pref_price else 0.5

            dist_km = None
            prox_score = 0.5
            if t["service_mode"] != "REMOTE" and user["synthetic_lat"] is not None and t["synthetic_lat"] is not None:
                dist_km = haversine_km(user["synthetic_lat"], user["synthetic_lng"], t["synthetic_lat"], t["synthetic_lng"])
                prox_score = math.exp(-dist_km / settings.PROXIMITY_SCALE_KM)

            if t["service_mode"] == "REMOTE":
                score = (0.25 * cat_rel + 0.20 * skill_rel + 0.20 * avail_comp + 0.10 * freshness + 0.10 * price_comp) / 0.85
            else:
                score = 0.25 * cat_rel + 0.20 * skill_rel + 0.20 * avail_comp + 0.15 * prox_score + 0.10 * freshness + 0.10 * price_comp

            results.append({
                **dict(t),
                "requiredSkills": sorted(req_skills),
                "matchScore": round(score, 6),
                "distanceKm": round(dist_km, 3) if dist_km is not None else None,
            })

        if sort == "newest":
            results.sort(key=lambda x: (x["created_at"], x["id"]), reverse=True)
        elif sort == "highest_price":
            results.sort(key=lambda x: (x["current_price_paise"], x["created_at"], x["id"]), reverse=True)
        elif sort == "lowest_price":
            results.sort(key=lambda x: (x["current_price_paise"], x["created_at"], x["id"]))
        else:
            results.sort(key=lambda x: (x["matchScore"], x["created_at"], x["id"]), reverse=True)

        return {"sort": sort, "items": results[:limit]}
    finally:
        conn.close()


@app.get("/api/v1/matching/tasks/{task_id}/providers")
def recommended_providers(
    task_id: str,
    sort: str = Query("recommended"),
    limit: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
):
    conn = db.get_conn()
    try:
        task = conn.execute("SELECT t.*, col.city AS task_city FROM tasks t JOIN colleges col ON col.id = t.college_id WHERE t.id = ?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_visible(conn, task, user)
        req_skills = {r["skill"] for r in conn.execute("SELECT skill FROM task_required_skills WHERE task_id = ?", (task_id,)).fetchall()}
        start_dt = datetime.fromisoformat(task["preferred_start_at"].replace("Z", "+00:00"))
        end_iso = (start_dt + timedelta(minutes=int(task["estimated_duration_minutes"]))).isoformat()
        start_iso = start_dt.isoformat()

        sql = """
            SELECT p.id, p.display_name, p.verification_status, p.college_id, col.name AS college_name, col.city AS college_city,
                   p.availability_status, p.synthetic_zone_code, p.synthetic_lat, p.synthetic_lng,
                   COALESCE(pcs.avg_rating, 0.0) AS avg_rating,
                   COALESCE(pcs.bayesian_rating, ?) AS bayesian_rating,
                   COALESCE(pcs.review_count, 0) AS review_count,
                   COALESCE(pcs.completed_order_count, 0) AS completed_count,
                   COALESCE(pcs.completion_reliability, 0.8) AS completion_reliability,
                   COALESCE(pcs.response_reliability, 0.8) AS response_reliability
            FROM profiles p
            JOIN colleges col ON col.id = p.college_id
            LEFT JOIN provider_category_statistics pcs ON pcs.provider_id = p.id AND pcs.category_id = ?
            WHERE p.id != ? AND p.is_active = 1 AND p.marketplace_restricted = 0
              AND p.verification_status = 'VERIFIED' AND p.role = 'STUDENT'
              AND p.availability_status != 'UNAVAILABLE'
              AND NOT EXISTS (
                  SELECT 1 FROM blocked_users b
                  WHERE (b.blocker_id = ? AND b.blocked_id = p.id) OR (b.blocker_id = p.id AND b.blocked_id = ?)
              )
              AND NOT EXISTS (
                  SELECT 1 FROM orders o
                  WHERE o.provider_id = p.id
                    AND o.status IN ('RESERVED','AWAITING_COMMITMENTS','CONFIRMED','IN_PROGRESS','COMPLETION_SUBMITTED')
                    AND o.scheduled_start_at < ? AND o.scheduled_end_at > ?
              )
            ORDER BY COALESCE(pcs.bayesian_rating, ?) DESC
            LIMIT 250
        """
        candidates = conn.execute(sql, (settings.BAYESIAN_C, task["category_id"], task["requester_id"], task["requester_id"], task["requester_id"], end_iso, start_iso, settings.BAYESIAN_C)).fetchall()

        # Batch fetch provider skills in ONE query (remediates V2.0 N+1 bottleneck!)
        cand_ids = [p["id"] for p in candidates]
        prov_skills_map: Dict[str, set] = {pid: set() for pid in cand_ids}
        if cand_ids:
            placeholders = ",".join("?" for _ in cand_ids)
            for row in conn.execute(f"SELECT user_id, skill FROM user_skills WHERE user_id IN ({placeholders})", cand_ids).fetchall():
                prov_skills_map[row["user_id"]].add(row["skill"])

        scored = []
        for p in candidates:
            scope = task["visibility_scope"]
            if scope == "SAME_COLLEGE" and p["college_id"] != task["college_id"]:
                continue
            if scope == "CITY_WIDE" and p["college_city"] != task["task_city"]:
                continue
            if scope == "SELECTED_COLLEGES":
                sel = set(json.loads(task["selected_college_ids"]))
                if p["college_id"] not in sel and p["college_id"] != task["college_id"]:
                    continue

            p_skills = prov_skills_map.get(p["id"], set())
            cat_rep_norm = max(0.0, min(1.0, p["bayesian_rating"] / 5.0))
            skill_rel = (len(p_skills & req_skills) / len(req_skills)) if req_skills else 0.5
            avail_comp = 1.0 if p["availability_status"] == "AVAILABLE" else (0.9 if p["availability_status"] == "REMOTE_ONLY" and task["service_mode"] == "REMOTE" else 0.4)
            comp_rel = float(p["completion_reliability"])
            resp_rel = float(p["response_reliability"])

            dist_km = 999.0
            prox_band = "Remote / Cross-College"
            prox_score = 0.5
            if p["synthetic_lat"] is not None and task["synthetic_lat"] is not None:
                dist_km = haversine_km(task["synthetic_lat"], task["synthetic_lng"], p["synthetic_lat"], p["synthetic_lng"])
                prox_score = math.exp(-dist_km / settings.PROXIMITY_SCALE_KM)
                if p["synthetic_zone_code"] and p["synthetic_zone_code"] == task["synthetic_zone_code"]:
                    prox_band = "Same Campus Zone (<350m)"
                elif p["college_id"] == task["college_id"]:
                    prox_band = "Same Campus (<1.5 km)"
                elif dist_km <= 5.0:
                    prox_band = "Nearby College Zone (<5 km)"

            if task["service_mode"] == "REMOTE":
                match_score = (0.25 * cat_rep_norm + 0.20 * avail_comp + 0.15 * skill_rel + 0.15 * comp_rel + 0.05 * resp_rel) / 0.80
            else:
                match_score = 0.25 * cat_rep_norm + 0.20 * prox_score + 0.20 * avail_comp + 0.15 * skill_rel + 0.15 * comp_rel + 0.05 * resp_rel

            scored.append({
                "providerId": p["id"],
                "displayName": p["display_name"],
                "verificationStatus": p["verification_status"],
                "collegeId": p["college_id"],
                "collegeName": p["college_name"],
                "categoryId": task["category_id"],
                "categoryRating": round(float(p["avg_rating"]), 2),
                "bayesianRating": round(float(p["bayesian_rating"]), 4),
                "categoryReviewCount": int(p["review_count"]),
                "categoryCompletedCount": int(p["completed_count"]),
                "skills": sorted(p_skills),
                "availabilityStatus": p["availability_status"],
                "proximityBand": prox_band,
                "syntheticDistanceKm": round(dist_km, 3),
                "completionReliability": round(comp_rel, 4),
                "matchScore": round(match_score, 6),
            })

        if sort == "nearest":
            scored.sort(key=lambda x: (x["syntheticDistanceKm"], -x["matchScore"], x["providerId"]))
        elif sort == "highest_rating":
            scored.sort(key=lambda x: (-x["bayesianRating"], -x["categoryCompletedCount"], x["providerId"]))
        elif sort == "most_reliable":
            scored.sort(key=lambda x: (-x["completionReliability"], -x["matchScore"], x["providerId"]))
        else:
            scored.sort(key=lambda x: (-x["matchScore"], -x["bayesianRating"], x["providerId"]))

        return {"taskId": task_id, "sort": sort, "items": scored[:limit]}
    finally:
        conn.close()


# ==============================================================================
# ORDERS, SIMULATED DUAL COMMITMENTS, SETTLEMENTS, MESSAGING, REVIEWS & DISPUTES
# ==============================================================================
def _check_activate_order(conn: sqlite3.Connection, order_id: str) -> bool:
    p = conn.execute("SELECT status FROM payments WHERE order_id = ?", (order_id,)).fetchone()
    d = conn.execute("SELECT status FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
    if p and d and p["status"] == "CONFIRMED" and d["status"] == "HELD_IN_SIMULATION":
        now = iso_now()
        o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if o["status"] == "AWAITING_COMMITMENTS":
            conn.execute("UPDATE orders SET status = 'CONFIRMED', updated_at = ? WHERE id = ?", (now, order_id))
            conn.execute("UPDATE tasks SET status = 'BOOKED', updated_at = ? WHERE id = ?", (now, o["task_id"]))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, reason, created_at) VALUES (?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, "AWAITING_COMMITMENTS", "CONFIRMED", "Both simulated commitments confirmed", now))
            cid = str(uuid.uuid4())
            conn.execute("INSERT OR IGNORE INTO conversations (id, order_id, created_at) VALUES (?,?,?)", (cid, order_id, now))
            conv = conn.execute("SELECT id FROM conversations WHERE order_id = ?", (order_id,)).fetchone()
            conn.execute("INSERT OR IGNORE INTO conversation_members (conversation_id, user_id) VALUES (?,?)", (conv["id"], o["requester_id"]))
            conn.execute("INSERT OR IGNORE INTO conversation_members (conversation_id, user_id) VALUES (?,?)", (conv["id"], o["provider_id"]))
            emit_notification(conn, o["requester_id"], "BOTH_COMMITMENTS_CONFIRMED", "Order Confirmed", "Both simulated commitments confirmed. Chat is now open.", {"orderId": order_id, "conversationId": conv["id"]}, dedupe_key=f"conf-req-{order_id}")
            emit_notification(conn, o["provider_id"], "BOTH_COMMITMENTS_CONFIRMED", "Order Confirmed", "Both simulated commitments confirmed. You can now start the service.", {"orderId": order_id, "conversationId": conv["id"]}, dedupe_key=f"conf-prov-{order_id}")
            return True
    return False


@app.post("/api/v1/orders/{order_id}/simulate-payment")
def simulate_payment(order_id: str, req: CommitReq, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only the requester can confirm simulated payment")
            p = conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
            if p["status"] == "CONFIRMED":
                conn.execute("ROLLBACK")
                return {"orderId": order_id, "paymentStatus": "CONFIRMED", "idempotentReplay": True}
            if o["status"] != "AWAITING_COMMITMENTS":
                raise HTTPException(status_code=409, detail=f"Order not awaiting commitments (status={o['status']})")

            terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
            req_acct = ensure_account(conn, f"USER:{user['id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=user["id"])
            svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)
            fee_esc = ensure_account(conn, f"ORDER:{order_id}:FEE_ESCROW", "ORDER_FEE_ESCROW", order_id=order_id)

            entries = [
                {"account_id": req_acct, "entry_type": "DEBIT", "amount_paise": p["amount_paise"] + p["fee_paise"]},
                {"account_id": svc_esc, "entry_type": "CREDIT", "amount_paise": p["amount_paise"]},
            ]
            if p["fee_paise"] > 0:
                entries.append({"account_id": fee_esc, "entry_type": "CREDIT", "amount_paise": p["fee_paise"]})

            tg_id = post_double_entry(
                conn, "SIMULATED_PAYMENT_COMMITMENT", f"Requester payment for order {order_id}",
                entries, order_id=order_id, policy_version=terms["financial_policy_version"], idempotency_key=f"pay-{order_id}",
            )
            conn.execute("UPDATE payments SET status = 'CONFIRMED', transaction_group_id = ?, confirmed_at = ? WHERE order_id = ?", (tg_id, iso_now(), order_id))
            activated = _check_activate_order(conn, order_id)
            conn.execute("COMMIT")
            return {"orderId": order_id, "paymentStatus": "CONFIRMED", "orderActivated": activated, "transactionGroupId": tg_id}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/simulate-deposit")
def simulate_deposit(order_id: str, req: CommitReq, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["provider_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only the provider can confirm security deposit")
            d = conn.execute("SELECT * FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
            if d["status"] == "HELD_IN_SIMULATION":
                conn.execute("ROLLBACK")
                return {"orderId": order_id, "depositStatus": "HELD_IN_SIMULATION", "idempotentReplay": True}
            if o["status"] != "AWAITING_COMMITMENTS":
                raise HTTPException(status_code=409, detail=f"Order not awaiting commitments (status={o['status']})")

            terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
            prov_acct = ensure_account(conn, f"USER:{user['id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=user["id"])
            dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id)

            tg_id = post_double_entry(
                conn, "SIMULATED_DEPOSIT_COMMITMENT", f"Provider security deposit for order {order_id}",
                [
                    {"account_id": prov_acct, "entry_type": "DEBIT", "amount_paise": d["amount_paise"]},
                    {"account_id": dep_esc, "entry_type": "CREDIT", "amount_paise": d["amount_paise"]},
                ],
                order_id=order_id, policy_version=terms["financial_policy_version"], idempotency_key=f"dep-{order_id}",
            )
            conn.execute("UPDATE security_deposits SET status = 'HELD_IN_SIMULATION', transaction_group_id = ?, confirmed_at = ? WHERE order_id = ?", (tg_id, iso_now(), order_id))
            activated = _check_activate_order(conn, order_id)
            conn.execute("COMMIT")
            return {"orderId": order_id, "depositStatus": "HELD_IN_SIMULATION", "orderActivated": activated, "transactionGroupId": tg_id}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/orders")
def list_orders(user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        rows = conn.execute(
            """SELECT o.*, s.accepted_price_paise, s.deposit_amount_paise, s.service_title,
                      p.status AS payment_status, d.status AS deposit_status, c.id AS conversation_id
               FROM orders o
               JOIN order_terms_snapshots s ON s.order_id = o.id
               LEFT JOIN payments p ON p.order_id = o.id
               LEFT JOIN security_deposits d ON d.order_id = o.id
               LEFT JOIN conversations c ON c.order_id = o.id
               WHERE o.requester_id = ? OR o.provider_id = ?
               ORDER BY o.created_at DESC""",
            (user["id"], user["id"]),
        ).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/orders/{order_id}")
def get_order(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if o["requester_id"] != user["id"] and o["provider_id"] != user["id"] and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized order access")
        terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
        p = conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
        d = conn.execute("SELECT * FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
        conv = conn.execute("SELECT id FROM conversations WHERE order_id = ?", (order_id,)).fetchone()
        return {
            **dict(o),
            "terms": dict(terms) if terms else None,
            "payment": dict(p) if p else None,
            "deposit": dict(d) if d else None,
            "conversationId": conv["id"] if conv else None,
        }
    finally:
        conn.close()


@app.post("/api/v1/orders/{order_id}/start")
def start_order(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or o["provider_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only assigned provider can start service")
            if o["status"] != "CONFIRMED":
                raise HTTPException(status_code=409, detail=f"Cannot start order in status {o['status']}")
            now = iso_now()
            conn.execute("UPDATE orders SET status = 'IN_PROGRESS', started_at = ?, updated_at = ? WHERE id = ?", (now, now, order_id))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, "CONFIRMED", "IN_PROGRESS", user["id"], "Provider started service", now))
            emit_notification(conn, o["requester_id"], "SERVICE_STARTED", "Service Started", "Provider has started your service.", {"orderId": order_id}, dedupe_key=f"start-{order_id}")
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "IN_PROGRESS"}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/complete")
def submit_completion(order_id: str, req: CompleteOrderReq, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or o["provider_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only assigned provider can submit completion")
            if o["status"] != "IN_PROGRESS":
                raise HTTPException(status_code=409, detail=f"Cannot submit completion in status {o['status']}")
            now = iso_now()
            conn.execute("UPDATE orders SET status = 'COMPLETION_SUBMITTED', completion_submitted_at = ?, completion_notes = ?, updated_at = ? WHERE id = ?",
                         (now, req.completionNotes, now, order_id))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, "IN_PROGRESS", "COMPLETION_SUBMITTED", user["id"], req.completionNotes, now))
            emit_notification(conn, o["requester_id"], "COMPLETION_SUBMITTED", "Completion Submitted", "Please review and confirm completion.", {"orderId": order_id}, dedupe_key=f"comp-sub-{order_id}")
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "COMPLETION_SUBMITTED"}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/confirm")
def confirm_completion(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or o["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can confirm completion")
            if o["status"] == "SETTLED":
                s = conn.execute("SELECT * FROM settlements WHERE order_id = ?", (order_id,)).fetchone()
                conn.execute("ROLLBACK")
                return {"orderId": order_id, "status": "SETTLED", "settlement": dict(s), "idempotentReplay": True}
            if o["status"] != "COMPLETION_SUBMITTED":
                raise HTTPException(status_code=409, detail=f"Cannot confirm completion in status {o['status']}")
            conn.execute("UPDATE orders SET completed_at = ? WHERE id = ?", (iso_now(), order_id))
            settlement = execute_settlement(conn, order_id, "SUCCESSFUL_COMPLETION", f"settle-success-{order_id}")
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "SETTLED", "settlement": settlement}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/cancel")
def cancel_order(order_id: str, body: Dict[str, Any] = {}, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["requester_id"] != user["id"] and o["provider_id"] != user["id"] and user["role"] != "ADMIN":
                raise HTTPException(status_code=403, detail="Unauthorized cancellation")
            if o["status"] in ("SETTLED", "REFUNDED", "DISPUTED", "EXPIRED"):
                raise HTTPException(status_code=409, detail=f"Cannot cancel order in status {o['status']}")
            if o["status"] in ("CONFIRMED", "IN_PROGRESS"):
                outcome = "NO_FAULT_CANCELLATION" if body.get("noFault", True) else "REQUESTER_CANCELLATION"
                settlement = execute_settlement(conn, order_id, outcome, f"settle-cancel-{order_id}")
                conn.execute("COMMIT")
                return {"orderId": order_id, "status": "REFUNDED", "settlement": settlement}
            p = conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
            d = conn.execute("SELECT * FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
            if p["status"] == "CONFIRMED":
                req_acct = ensure_account(conn, f"USER:{o['requester_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["requester_id"])
                svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)
                post_double_entry(conn, "RELEASE_PAYMENT", "Release payment on incomplete commitment", [
                    {"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": p["amount_paise"]},
                    {"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": p["amount_paise"]},
                ], order_id=order_id, idempotency_key=f"rel-pay-{order_id}")
                conn.execute("UPDATE payments SET status = 'RELEASED' WHERE order_id = ?", (order_id,))
            if d["status"] == "HELD_IN_SIMULATION":
                prov_acct = ensure_account(conn, f"USER:{o['provider_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["provider_id"])
                dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id)
                post_double_entry(conn, "RELEASE_DEPOSIT", "Release deposit on incomplete commitment", [
                    {"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": d["amount_paise"]},
                    {"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": d["amount_paise"]},
                ], order_id=order_id, idempotency_key=f"rel-dep-{order_id}")
                conn.execute("UPDATE security_deposits SET status = 'RELEASED' WHERE order_id = ?", (order_id,))
            now = iso_now()
            conn.execute("UPDATE orders SET status = 'CANCELLED', updated_at = ? WHERE id = ?", (now, order_id))
            conn.execute("UPDATE tasks SET status = 'OPEN', updated_at = ? WHERE id = ?", (now, o["task_id"]))
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "CANCELLED", "taskReopened": True}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/orders/{order_id}/financial-summary")
def financial_summary(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not o or (o["requester_id"] != user["id"] and o["provider_id"] != user["id"] and user["role"] != "ADMIN"):
            raise HTTPException(status_code=403, detail="Unauthorized financial summary access")
        t = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
        s = conn.execute("SELECT * FROM settlements WHERE order_id = ?", (order_id,)).fetchone()
        total_committed = int(t["accepted_price_paise"]) + int(t["deposit_amount_paise"]) + int(t["success_commission_paise"])
        if s:
            sd = dict(s)
            prov_payout = sd["provider_service_earnings_paise"] + sd["provider_deposit_returned_paise"]
            req_total = sd["requester_refund_paise"] + sd["requester_compensation_paise"]
            plat_total = sd["platform_success_allocation_paise"] + sd["platform_default_allocation_paise"]
            return {
                "orderId": order_id, "isSimulated": True,
                "acceptedPricePaise": t["accepted_price_paise"], "providerDepositPaise": t["deposit_amount_paise"],
                "successCommissionPaise": t["success_commission_paise"], "totalCommittedPaise": total_committed,
                "outcome": sd["outcome"],
                "providerServiceEarningsPaise": sd["provider_service_earnings_paise"],
                "providerDepositReturnedPaise": sd["provider_deposit_returned_paise"],
                "providerTotalPayoutPaise": prov_payout,
                "requesterRefundPaise": sd["requester_refund_paise"],
                "requesterCompensationPaise": sd["requester_compensation_paise"],
                "platformSuccessAllocationPaise": sd["platform_success_allocation_paise"],
                "platformDefaultAllocationPaise": sd["platform_default_allocation_paise"],
                "remainingHeldPaise": 0,
                "conservationVerified": (prov_payout + req_total + plat_total) == total_committed,
            }
        return {
            "orderId": order_id, "isSimulated": True,
            "acceptedPricePaise": t["accepted_price_paise"], "providerDepositPaise": t["deposit_amount_paise"],
            "successCommissionPaise": t["success_commission_paise"], "totalCommittedPaise": total_committed,
            "remainingHeldPaise": total_committed if o["status"] in ("CONFIRMED", "IN_PROGRESS", "COMPLETION_SUBMITTED", "DISPUTED") else 0,
            "conservationVerified": True,
        }
    finally:
        conn.close()


@app.get("/api/v1/simulated-balance")
def get_simulated_balance(user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        acct = conn.execute("SELECT balance_paise FROM simulated_accounts WHERE account_code = ?", (f"USER:{user['id']}:AVAILABLE",)).fetchone()
        return {"userId": user["id"], "isSimulated": True, "availableBalancePaise": acct["balance_paise"] if acct else 0}
    finally:
        conn.close()


@app.get("/api/v1/transactions")
def list_transactions(user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        acct = conn.execute("SELECT id FROM simulated_accounts WHERE account_code = ?", (f"USER:{user['id']}:AVAILABLE",)).fetchone()
        if not acct:
            return {"items": []}
        rows = conn.execute(
            """SELECT le.id, le.transaction_group_id, le.order_id, le.entry_type, le.amount_paise,
                      tg.transaction_type, tg.description, le.created_at
               FROM ledger_entries le JOIN transaction_groups tg ON tg.id = le.transaction_group_id
               WHERE le.account_id = ? ORDER BY le.created_at DESC LIMIT 100""",
            (acct["id"],),
        ).fetchall()
        return {"isSimulated": True, "items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/orders/{order_id}/disputes")
def open_dispute(order_id: str, req: DisputeReq, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or (o["requester_id"] != user["id"] and o["provider_id"] != user["id"]):
                raise HTTPException(status_code=403, detail="Only order participants can open a dispute")
            if o["status"] not in ("CONFIRMED", "IN_PROGRESS", "COMPLETION_SUBMITTED"):
                raise HTTPException(status_code=409, detail=f"Cannot open dispute in status {o['status']}")
            did = str(uuid.uuid4())
            now = iso_now()
            conn.execute(
                "INSERT INTO disputes (id, order_id, opened_by, status, reason, evidence_summary, created_at) VALUES (?,?,?,'OPEN',?,?,?)",
                (did, order_id, user["id"], req.reason, req.evidenceSummary, now),
            )
            conn.execute("UPDATE orders SET status = 'DISPUTED', updated_at = ? WHERE id = ?", (now, order_id))
            conn.execute("UPDATE security_deposits SET status = 'DISPUTED' WHERE order_id = ?", (order_id,))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, o["status"], "DISPUTED", user["id"], req.reason, now))
            conn.execute("COMMIT")
            return {"disputeId": did, "orderId": order_id, "status": "OPEN", "settlementFrozen": True}
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="Dispute already exists for this order")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/reviews")
def create_review(req: ReviewReq, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (req.orderId,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only the order requester can review the provider")
            if o["status"] != "SETTLED":
                raise HTTPException(status_code=409, detail="Reviews allowed only on settled orders")
            rid = str(uuid.uuid4())
            now = iso_now()
            try:
                conn.execute(
                    "INSERT INTO reviews (id, order_id, reviewer_id, reviewed_user_id, category_id, rating, comment, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (rid, o["id"], user["id"], o["provider_id"], o["category_id"], req.rating, req.comment, now),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(status_code=409, detail="Duplicate review for this order")
            update_reputation_stats(conn, o["provider_id"], o["category_id"])
            emit_notification(conn, o["provider_id"], "REVIEW_RECEIVED", "New Review Received", f"You received a {req.rating}-star review!", {"orderId": o["id"], "rating": req.rating}, dedupe_key=f"rev-{rid}")
            conn.execute("COMMIT")
            return {"reviewId": rid, "orderId": o["id"], "categoryId": o["category_id"], "rating": req.rating}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/users/{target_id}/reputation")
def get_user_reputation(target_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        overall = conn.execute("SELECT * FROM provider_reputation_statistics WHERE provider_id = ?", (target_id,)).fetchone()
        cats = conn.execute(
            """SELECT pcs.*, c.name AS category_name, c.slug AS category_slug
               FROM provider_category_statistics pcs JOIN categories c ON c.id = pcs.category_id
               WHERE pcs.provider_id = ?""",
            (target_id,),
        ).fetchall()
        return {"overall": dict(overall) if overall else None, "categories": [dict(r) for r in cats]}
    finally:
        conn.close()


@app.get("/api/v1/conversations")
def list_conversations(user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        rows = conn.execute(
            """SELECT c.id, c.order_id, c.created_at, o.status AS order_status
               FROM conversations c JOIN conversation_members cm ON cm.conversation_id = c.id
               JOIN orders o ON o.id = c.order_id
               WHERE cm.user_id = ? ORDER BY c.created_at DESC""",
            (user["id"],),
        ).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/conversations/{conversation_id}/messages")
def list_messages(conversation_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        mem = conn.execute("SELECT 1 FROM conversation_members WHERE conversation_id = ? AND user_id = ?", (conversation_id, user["id"])).fetchone()
        if not mem and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized conversation access")
        rows = conn.execute("SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC LIMIT 200", (conversation_id,)).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, req: MessageReq, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            mem = conn.execute("SELECT 1 FROM conversation_members WHERE conversation_id = ? AND user_id = ?", (conversation_id, user["id"])).fetchone()
            if not mem:
                raise HTTPException(status_code=403, detail="Unauthorized conversation access")
            existing = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? AND sender_id = ? AND client_message_id = ?",
                (conversation_id, user["id"], req.clientMessageId),
            ).fetchone()
            if existing:
                conn.execute("ROLLBACK")
                return {**dict(existing), "idempotentReplay": True}
            mid = str(uuid.uuid4())
            now = iso_now()
            conn.execute(
                "INSERT INTO messages (id, conversation_id, sender_id, client_message_id, body, created_at) VALUES (?,?,?,?,?,?)",
                (mid, conversation_id, user["id"], req.clientMessageId, req.body, now),
            )
            others = conn.execute("SELECT user_id FROM conversation_members WHERE conversation_id = ? AND user_id != ?", (conversation_id, user["id"])).fetchall()
            for o in others:
                emit_notification(conn, o["user_id"], "NEW_MESSAGE", "New Message", req.body[:80], {"conversationId": conversation_id, "messageId": mid}, dedupe_key=f"msg-{mid}")
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/notifications")
def list_notifications(user: Dict[str, Any] = Depends(get_current_user)):
    conn = db.get_conn()
    try:
        rows = conn.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 50", (user["id"],)).fetchall()
        unread = conn.execute("SELECT COUNT(*) AS c FROM notifications WHERE user_id = ? AND is_read = 0", (user["id"],)).fetchone()["c"]
        return {"unreadCount": unread, "items": [{**dict(r), "payload": json.loads(r["payload"]), "isRead": bool(r["is_read"])} for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/notifications/{notification_id}/read")
def read_notification(notification_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?", (notification_id, user["id"]))
            conn.execute("COMMIT")
        finally:
            conn.close()
    return {"id": notification_id, "isRead": True}


# ==============================================================================
# PROTECTED ADMINISTRATIVE ENDPOINTS
# ==============================================================================
@app.get("/api/v1/admin/metrics")
def admin_metrics(admin: Dict[str, Any] = Depends(require_admin)):
    conn = db.get_conn()
    try:
        total_users = conn.execute("SELECT COUNT(*) AS c FROM profiles WHERE role = 'STUDENT'").fetchone()["c"]
        verified_users = conn.execute("SELECT COUNT(*) AS c FROM profiles WHERE role = 'STUDENT' AND verification_status = 'VERIFIED'").fetchone()["c"]
        active_reqs = conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE status = 'OPEN'").fetchone()["c"]
        accepted_reqs = conn.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"]
        completed_svcs = conn.execute("SELECT COUNT(*) AS c FROM settlements WHERE outcome = 'SUCCESSFUL_COMPLETION'").fetchone()["c"]
        confirmed_defaults = conn.execute("SELECT COUNT(*) AS c FROM settlements WHERE outcome = 'PROVIDER_DEFAULT'").fetchone()["c"]
        unresolved_disputes = conn.execute("SELECT COUNT(*) AS c FROM disputes WHERE status IN ('OPEN','UNDER_REVIEW','AWAITING_INFORMATION')").fetchone()["c"]
        sums = conn.execute("""
            SELECT COALESCE(SUM(provider_service_earnings_paise),0) AS earnings,
                   COALESCE(SUM(platform_success_allocation_paise),0) AS success_comm,
                   COALESCE(SUM(platform_default_allocation_paise),0) AS default_alloc
            FROM settlements
        """).fetchone()
        outstanding_dep = conn.execute("SELECT COALESCE(SUM(amount_paise),0) AS s FROM security_deposits WHERE status IN ('HELD_IN_SIMULATION','DISPUTED')").fetchone()["s"]
        debits = conn.execute("SELECT COALESCE(SUM(amount_paise),0) AS s FROM ledger_entries WHERE entry_type = 'DEBIT'").fetchone()["s"]
        credits = conn.execute("SELECT COALESCE(SUM(amount_paise),0) AS s FROM ledger_entries WHERE entry_type = 'CREDIT'").fetchone()["s"]
        return {
            "totalRegisteredUsers": total_users,
            "verifiedUsers": verified_users,
            "activeServiceRequests": active_reqs,
            "acceptedRequests": accepted_reqs,
            "completedServices": completed_svcs,
            "confirmedDefaults": confirmed_defaults,
            "unresolvedDisputes": unresolved_disputes,
            "simulatedProviderEarningsPaise": sums["earnings"],
            "simulatedSuccessCommissionPaise": sums["success_comm"],
            "simulatedDefaultAllocationsPaise": sums["default_alloc"],
            "outstandingSimulatedDepositsPaise": outstanding_dep,
            "ledgerReconciliation": {"balanced": debits == credits, "totalDebitsPaise": debits, "totalCreditsPaise": credits},
        }
    finally:
        conn.close()


@app.post("/api/v1/admin/invitations")
def admin_create_invitation(req: CreateInvitationReq, admin: Dict[str, Any] = Depends(require_admin)):
    code = (req.code or f"INV-{secrets.token_hex(4).upper()}").strip()
    now = iso_now()
    exp = (utcnow() + timedelta(hours=req.expiresInHours)).isoformat()
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO demo_invitations (code, max_uses, used_count, expires_at, is_active, created_by, created_at) VALUES (?,?,0,?,1,?,?)",
                (code, req.maxUses, exp, admin["id"], now),
            )
            conn.execute("INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, metadata, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), admin["id"], "INVITATION_CREATED", "INVITATION", code, json.dumps({"maxUses": req.maxUses, "expiresAt": exp}), now))
            conn.execute("COMMIT")
            return {"code": code, "maxUses": req.maxUses, "usedCount": 0, "expiresAt": exp, "isActive": True}
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="Invitation code already exists")
        finally:
            conn.close()


@app.get("/api/v1/admin/invitations")
def admin_list_invitations(admin: Dict[str, Any] = Depends(require_admin)):
    conn = db.get_conn()
    try:
        rows = conn.execute("SELECT * FROM demo_invitations ORDER BY created_at DESC LIMIT 100").fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/admin/verifications/{user_id}/decision")
def admin_decide_verification(user_id: str, req: VerificationDecisionReq, admin: Dict[str, Any] = Depends(require_admin)):
    if req.status not in ("VERIFIED", "REJECTED", "EXPIRED"):
        raise HTTPException(status_code=400, detail="Invalid verification decision status")
    now = iso_now()
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute("UPDATE profiles SET verification_status = ?, updated_at = ? WHERE id = ?", (req.status, now, user_id))
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="User not found")
            conn.execute(
                "INSERT INTO student_verifications (id, user_id, method, status, reviewer_id, reason, created_at) VALUES (?,?,'ADMIN_MANUAL',?,?,?,?)",
                (str(uuid.uuid4()), user_id, req.status, admin["id"], req.reason, now),
            )
            conn.execute("INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, metadata, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), admin["id"], "VERIFICATION_DECISION", "PROFILE", user_id, json.dumps({"status": req.status, "reason": req.reason}), now))
            emit_notification(conn, user_id, "VERIFICATION_UPDATED", "Verification Status Updated", f"Your verification status is now {req.status}.", {"status": req.status}, dedupe_key=f"ver-{user_id}-{now}")
            conn.execute("COMMIT")
            return {"userId": user_id, "status": req.status}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/admin/users/{user_id}/status")
def admin_update_user_status(user_id: str, req: UserStatusReq, admin: Dict[str, Any] = Depends(require_admin)):
    now = iso_now()
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if req.isActive is not None:
                conn.execute("UPDATE profiles SET is_active = ?, updated_at = ? WHERE id = ?", (1 if req.isActive else 0, now, user_id))
            if req.marketplaceRestricted is not None:
                conn.execute("UPDATE profiles SET marketplace_restricted = ?, updated_at = ? WHERE id = ?", (1 if req.marketplaceRestricted else 0, now, user_id))
            conn.execute("INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, metadata, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), admin["id"], "USER_STATUS_UPDATED", "PROFILE", user_id, json.dumps((req.model_dump() if hasattr(req, "model_dump") else req.dict())), now))
            conn.execute("COMMIT")
            return {"userId": user_id, "updated": True}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/admin/disputes/{dispute_id}/resolve")
def admin_resolve_dispute(dispute_id: str, req: ResolveDisputeReq, admin: Dict[str, Any] = Depends(require_admin)):
    outcome_map = {
        "RESOLVED_PROVIDER_DEFAULT": "PROVIDER_DEFAULT",
        "RESOLVED_SUCCESS": "SUCCESSFUL_COMPLETION",
        "RESOLVED_NO_FAULT": "NO_FAULT_CANCELLATION",
    }
    if req.outcome not in outcome_map:
        raise HTTPException(status_code=400, detail="Invalid dispute resolution outcome")
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            disp = conn.execute("SELECT * FROM disputes WHERE id = ?", (dispute_id,)).fetchone()
            if not disp:
                raise HTTPException(status_code=404, detail="Dispute not found")
            if disp["status"] not in ("OPEN", "UNDER_REVIEW", "AWAITING_INFORMATION"):
                raise HTTPException(status_code=409, detail="Dispute already resolved")
            settlement = execute_settlement(conn, disp["order_id"], outcome_map[req.outcome], req.idempotencyKey)
            now = iso_now()
            conn.execute(
                "UPDATE disputes SET status = ?, resolution_outcome = ?, resolution_reason = ?, resolved_by = ?, resolved_at = ? WHERE id = ?",
                (req.outcome, req.outcome, req.resolutionReason, admin["id"], now, dispute_id),
            )
            conn.execute(
                "INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, metadata, created_at) VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), admin["id"], "DISPUTE_RESOLVED", "DISPUTE", dispute_id, json.dumps({"outcome": req.outcome, "reason": req.resolutionReason}), now),
            )
            conn.execute("COMMIT")
            return {"disputeId": dispute_id, "status": req.outcome, "settlement": settlement}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/admin/workers/run-expiry")
def admin_run_expiry(admin: Dict[str, Any] = Depends(require_admin)):
    with db.DB_WRITE_LOCK:
        conn = db.get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = expire_overdue_reservations_and_tasks(conn)
            conn.execute("COMMIT")
            return result
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
