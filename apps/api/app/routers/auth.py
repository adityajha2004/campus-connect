"""
Authentication, Mandatory Invitation Enforcement, Refresh-Token Rotation,
Session Revocation, Password Change & Secure Single-Use Password Reset.
"""
from __future__ import annotations

import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from app.config import settings
from app.core.security import (
    create_jwt,
    decode_jwt,
    get_current_user_allow_restricted,
    hash_password,
    hash_token,
    verify_password,
)
from app.database import db
from app.services.audit import record_audit_log
from app.services.ledger import ensure_account, post_double_entry

logger = logging.getLogger("campusconnect.auth")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# Optional isolated test-delivery callback (never exposed in HTTP responses)
_RESET_DELIVERY_HOOK: Optional[Callable[[str, str], None]] = None


def set_reset_delivery_hook(hook: Optional[Callable[[str, str], None]]) -> None:
    global _RESET_DELIVERY_HOOK
    _RESET_DELIVERY_HOOK = hook


class RegisterReq(BaseModel):
    email: str = Field(min_length=5, max_length=160)
    password: str = Field(min_length=8, max_length=128)
    displayName: str = Field(min_length=2, max_length=80)
    collegeId: str
    department: Optional[str] = Field(default=None, max_length=80)
    graduationYear: Optional[int] = Field(default=None, ge=2024, le=2035)
    inviteCode: Optional[str] = Field(default=None, max_length=64)
    skills: List[str] = []
    categoryIds: List[str] = []


class LoginReq(BaseModel):
    email: str
    password: str


class RefreshReq(BaseModel):
    refreshToken: str


class LogoutReq(BaseModel):
    refreshToken: Optional[str] = None
    allSessions: bool = False


class ChangePasswordReq(BaseModel):
    currentPassword: str
    newPassword: str = Field(min_length=8, max_length=128)


class PasswordResetRequestReq(BaseModel):
    email: str


class PasswordResetConfirmReq(BaseModel):
    resetToken: str = Field(min_length=16, max_length=256)
    newPassword: str = Field(min_length=8, max_length=128)


def _issue_session_tokens(
    conn: psycopg.Connection[Any],
    *,
    user_id: str,
    email: str,
    role: str,
    token_version: int,
    family_id: Optional[str] = None,
) -> Dict[str, str]:
    access_token = create_jwt(
        {"sub": user_id, "email": email, "role": role, "tv": token_version},
        token_type="access",
    )
    refresh_jti = str(uuid.uuid4())
    refresh_family = family_id or str(uuid.uuid4())
    refresh_token = create_jwt(
        {"sub": user_id, "role": role, "tv": token_version, "fam": refresh_family},
        token_type="refresh",
        jti=refresh_jti,
    )
    exp_at = datetime.now(timezone.utc) + timedelta(seconds=settings.REFRESH_TOKEN_TTL_SEC)
    conn.execute(
        """
        INSERT INTO refresh_tokens (jti, user_id, family_id, token_hash, expires_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (refresh_jti, user_id, refresh_family, hash_token(refresh_token), exp_at),
    )
    return {"accessToken": access_token, "refreshToken": refresh_token}


@router.post("/register")
def register(req: RegisterReq) -> Dict[str, Any]:
    uid = str(uuid.uuid4())
    email_norm = req.email.lower().strip()
    if "@" not in email_norm or "." not in email_norm.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Valid email address required")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        # P0: Mandatory invitation enforcement in DEMO_MODE and all hosted environments
        if settings.DEMO_MODE or settings.IS_HOSTED_OR_PROD:
            if not req.inviteCode or not req.inviteCode.strip():
                raise HTTPException(
                    status_code=403,
                    detail="An authorized invitation code is required to register in demonstration mode",
                )
            code = req.inviteCode.strip()
            inv = conn.execute(
                "SELECT * FROM demo_invitations WHERE code = %s FOR UPDATE",
                (code,),
            ).fetchone()
            if not inv or not inv["is_active"]:
                raise HTTPException(status_code=403, detail="Invalid or inactive invitation code")
            if inv["expires_at"] <= datetime.now(timezone.utc):
                raise HTTPException(status_code=403, detail="Invitation code has expired")
            if int(inv["used_count"]) >= int(inv["max_uses"]):
                raise HTTPException(status_code=403, detail="Invitation code has already been exhausted")
            conn.execute(
                "UPDATE demo_invitations SET used_count = used_count + 1 WHERE code = %s",
                (code,),
            )

        college = conn.execute(
            "SELECT * FROM colleges WHERE id = %s AND is_active = TRUE",
            (req.collegeId,),
        ).fetchone()
        if not college:
            raise HTTPException(status_code=400, detail="Invalid or inactive collegeId")

        zones = college["synthetic_zones"] or []
        z0 = zones[0] if zones else {"code": None, "lat": None, "lng": None}

        try:
            conn.execute(
                """
                INSERT INTO profiles
                  (id, email, password_hash, auth_provider, email_verified, display_name, college_id,
                   department, graduation_year, role, verification_status, availability_status,
                   synthetic_zone_code, synthetic_lat, synthetic_lng, token_version)
                VALUES (%s, %s, %s, 'LOCAL', %s, %s, %s, %s, %s, 'STUDENT', 'UNVERIFIED', 'AVAILABLE', %s, %s, %s, 1)
                """,
                (
                    uid,
                    email_norm,
                    hash_password(req.password),
                    bool(settings.DEMO_MODE),
                    req.displayName.strip(),
                    req.collegeId,
                    req.department,
                    req.graduationYear,
                    z0.get("code"),
                    z0.get("lat"),
                    z0.get("lng"),
                ),
            )
        except UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Email already registered") from exc

        for s in req.skills[:15]:
            clean = s.strip().lower()
            if clean:
                conn.execute(
                    "INSERT INTO user_skills (user_id, skill) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (uid, clean[:40]),
                )

        valid_cats: List[str] = []
        if req.categoryIds:
            rows = conn.execute(
                "SELECT id FROM categories WHERE id = ANY(%s::uuid[]) AND is_active = TRUE",
                (req.categoryIds,),
            ).fetchall()
            valid_cats = [str(r["id"]) for r in rows]

        conn.execute(
            """
            INSERT INTO user_preferences (user_id, preferred_category_ids)
            VALUES (%s, %s::uuid[])
            ON CONFLICT (user_id) DO NOTHING
            """,
            (uid, valid_cats),
        )
        conn.execute(
            "INSERT INTO notification_preferences (user_id) VALUES (%s) ON CONFLICT DO NOTHING",
            (uid,),
        )
        conn.execute(
            "INSERT INTO provider_reputation_statistics (provider_id) VALUES (%s) ON CONFLICT DO NOTHING",
            (uid,),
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

        tokens = _issue_session_tokens(
            conn,
            user_id=uid,
            email=email_norm,
            role="STUDENT",
            token_version=1,
        )
        record_audit_log(
            conn,
            actor_id=uid,
            action="USER_REGISTERED",
            entity_type="PROFILE",
            entity_id=uid,
            metadata={"collegeId": req.collegeId},
        )
        return {
            "userId": uid,
            "token": tokens["accessToken"],
            "accessToken": tokens["accessToken"],
            "refreshToken": tokens["refreshToken"],
            "role": "STUDENT",
            "verificationStatus": "UNVERIFIED",
            "simulatedBalancePaise": settings.INITIAL_DEMO_CREDIT_PAISE,
        }

    return db.run_in_transaction(_tx)


@router.post("/login")
def login(req: LoginReq) -> Dict[str, Any]:
    email_norm = req.email.lower().strip()

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        user = conn.execute("SELECT * FROM profiles WHERE email = %s", (email_norm,)).fetchone()
        if not user or not verify_password(req.password, user.get("password_hash")):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        if not user["is_active"]:
            raise HTTPException(status_code=403, detail="Account has been disabled")

        uid = str(user["id"])
        tokens = _issue_session_tokens(
            conn,
            user_id=uid,
            email=user["email"],
            role=user["role"],
            token_version=int(user["token_version"]),
        )
        return {
            "userId": uid,
            "token": tokens["accessToken"],
            "accessToken": tokens["accessToken"],
            "refreshToken": tokens["refreshToken"],
            "role": user["role"],
            "verificationStatus": user["verification_status"],
        }

    return db.run_in_transaction(_tx)


@router.post("/refresh")
def refresh_session(req: RefreshReq) -> Dict[str, Any]:
    payload = decode_jwt(req.refreshToken, expected_type="refresh")
    jti = payload.get("jti")
    sub = str(payload["sub"])
    if not jti:
        raise HTTPException(status_code=401, detail="Refresh token missing jti")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        rev = conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = %s", (str(jti),)).fetchone()
        if rev:
            raise HTTPException(status_code=401, detail="Refresh token revoked")

        rt = conn.execute(
            "SELECT * FROM refresh_tokens WHERE jti = %s FOR UPDATE",
            (str(jti),),
        ).fetchone()
        if not rt or rt["token_hash"] != hash_token(req.refreshToken):
            raise HTTPException(status_code=401, detail="Unrecognized refresh token")

        if rt["revoked_at"] is not None:
            # Refresh-token reuse detected -> revoke entire token family and commit revocation
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = NOW() WHERE family_id = %s AND revoked_at IS NULL",
                (rt["family_id"],),
            )
            return {"_reuse_detected": True}

        if rt["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=401, detail="Refresh token expired")

        user = conn.execute("SELECT * FROM profiles WHERE id = %s", (sub,)).fetchone()
        if not user or not user["is_active"]:
            raise HTTPException(status_code=403, detail="Account unavailable")
        if "tv" in payload and int(payload["tv"]) != int(user["token_version"]):
            raise HTTPException(status_code=401, detail="Session invalidated by security update")

        # Rotate refresh token atomically
        tokens = _issue_session_tokens(
            conn,
            user_id=str(user["id"]),
            email=user["email"],
            role=user["role"],
            token_version=int(user["token_version"]),
            family_id=str(rt["family_id"]),
        )
        new_jti = decode_jwt(tokens["refreshToken"], expected_type="refresh")["jti"]
        conn.execute(
            "UPDATE refresh_tokens SET revoked_at = NOW(), replaced_by = %s WHERE jti = %s",
            (str(new_jti), str(jti)),
        )
        return {
            "token": tokens["accessToken"],
            "accessToken": tokens["accessToken"],
            "refreshToken": tokens["refreshToken"],
            "userId": str(user["id"]),
            "role": user["role"],
        }

    result = db.run_in_transaction(_tx)
    if result.get("_reuse_detected"):
        raise HTTPException(status_code=401, detail="Refresh token reuse detected; session family revoked")
    return result


@router.post("/logout")
def logout(
    body: Optional[LogoutReq] = None,
    user: Dict[str, Any] = Depends(get_current_user_allow_restricted),
) -> Dict[str, bool]:
    jti = user.get("_jwt_jti")

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, bool]:
        if jti:
            exp_ts = int(user.get("_jwt_exp") or (datetime.now(timezone.utc).timestamp() + 3600))
            exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc)
            conn.execute(
                """
                INSERT INTO revoked_tokens (jti, user_id, expires_at)
                VALUES (%s, %s, %s)
                ON CONFLICT (jti) DO NOTHING
                """,
                (jti, user["id"], exp_dt),
            )
        if body and body.allSessions:
            conn.execute(
                "UPDATE profiles SET token_version = token_version + 1, updated_at = NOW() WHERE id = %s",
                (user["id"],),
            )
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                (user["id"],),
            )
        elif body and body.refreshToken:
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = NOW() WHERE token_hash = %s AND user_id = %s",
                (hash_token(body.refreshToken), user["id"]),
            )
        return {"loggedOut": True}

    return db.run_in_transaction(_tx)


@router.post("/change-password")
def change_password(
    req: ChangePasswordReq,
    user: Dict[str, Any] = Depends(get_current_user_allow_restricted),
) -> Dict[str, bool]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, bool]:
        row = conn.execute("SELECT * FROM profiles WHERE id = %s FOR UPDATE", (user["id"],)).fetchone()
        if not row or not verify_password(req.currentPassword, row.get("password_hash")):
            raise HTTPException(status_code=401, detail="Current password is incorrect")
        conn.execute(
            """
            UPDATE profiles
            SET password_hash = %s,
                token_version = token_version + 1,
                updated_at = NOW()
            WHERE id = %s
            """,
            (hash_password(req.newPassword), user["id"]),
        )
        conn.execute(
            "UPDATE refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
            (user["id"],),
        )
        jti = user.get("_jwt_jti")
        if jti:
            exp_ts = int(user.get("_jwt_exp") or (datetime.now(timezone.utc).timestamp() + 3600))
            conn.execute(
                "INSERT INTO revoked_tokens (jti, user_id, expires_at) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (jti, user["id"], datetime.fromtimestamp(exp_ts, tz=timezone.utc)),
            )
        record_audit_log(
            conn,
            actor_id=user["id"],
            action="PASSWORD_CHANGED",
            entity_type="PROFILE",
            entity_id=user["id"],
        )
        return {"passwordUpdated": True}

    return db.run_in_transaction(_tx)


@router.post("/password-reset/request")
def request_password_reset(req: PasswordResetRequestReq) -> Dict[str, Any]:
    """
    Create a short-lived single-use password reset token (stored as SHA-256 hash).
    Security invariant: NEVER returns raw reset credentials in the HTTP response.
    """
    email_norm = req.email.lower().strip()

    def _tx(conn: psycopg.Connection[Any]) -> Optional[str]:
        user = conn.execute(
            "SELECT id FROM profiles WHERE email = %s AND is_active = TRUE",
            (email_norm,),
        ).fetchone()
        if not user:
            return None
        uid = str(user["id"])
        # Invalidate previous unused reset tokens for this user
        conn.execute(
            "UPDATE password_reset_tokens SET used_at = NOW() WHERE user_id = %s AND used_at IS NULL",
            (uid,),
        )
        raw_tok = secrets.token_urlsafe(32)
        exp = datetime.now(timezone.utc) + timedelta(seconds=settings.PASSWORD_RESET_TTL_SEC)
        conn.execute(
            "INSERT INTO password_reset_tokens (token_hash, user_id, expires_at) VALUES (%s, %s, %s)",
            (hash_token(raw_tok), uid, exp),
        )
        record_audit_log(
            conn,
            actor_id=uid,
            action="PASSWORD_RESET_REQUESTED",
            entity_type="PROFILE",
            entity_id=uid,
        )
        return raw_tok

    raw_tok = db.run_in_transaction(_tx)
    if raw_tok and _RESET_DELIVERY_HOOK is not None:
        _RESET_DELIVERY_HOOK(email_norm, raw_tok)

    return {
        "accepted": True,
        "message": "If an active account exists for that email, short-lived password reset instructions have been issued.",
    }


@router.post("/password-reset/confirm")
def confirm_password_reset(req: PasswordResetConfirmReq) -> Dict[str, bool]:
    tok_hash = hash_token(req.resetToken)

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, bool]:
        row = conn.execute(
            "SELECT * FROM password_reset_tokens WHERE token_hash = %s FOR UPDATE",
            (tok_hash,),
        ).fetchone()
        if not row or row["used_at"] is not None or row["expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="Invalid or expired password reset token")

        uid = str(row["user_id"])
        conn.execute(
            """
            UPDATE profiles
            SET password_hash = %s,
                token_version = token_version + 1,
                updated_at = NOW()
            WHERE id = %s
            """,
            (hash_password(req.newPassword), uid),
        )
        conn.execute(
            "UPDATE password_reset_tokens SET used_at = NOW() WHERE id = %s",
            (row["id"],),
        )
        conn.execute(
            "UPDATE refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
            (uid,),
        )
        record_audit_log(
            conn,
            actor_id=uid,
            action="PASSWORD_RESET_CONFIRMED",
            entity_type="PROFILE",
            entity_id=uid,
        )
        return {"passwordUpdated": True}

    return db.run_in_transaction(_tx)


class SupabaseBootstrapReq(BaseModel):
    displayName: str = Field(min_length=2, max_length=80)
    collegeId: str
    department: Optional[str] = Field(default=None, max_length=80)
    graduationYear: Optional[int] = Field(default=None, ge=2024, le=2035)
    inviteCode: Optional[str] = Field(default=None, max_length=64)
    skills: List[str] = []
    categoryIds: List[str] = []


@router.post("/supabase/bootstrap")
def supabase_profile_bootstrap(
    req: SupabaseBootstrapReq,
    authorization: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """
    Idempotent server-controlled profile initialization for Supabase Auth identities.
    Enforces invitation consumption atomically on initial creation and prevents duplicate credits.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Supabase Bearer token")
    payload = decode_jwt(authorization[7:].strip(), expected_type="access")
    uid = str(payload["sub"])
    email_norm = str(payload.get("email") or f"{uid}@supabase.local").lower().strip()

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        existing = conn.execute("SELECT * FROM profiles WHERE id = %s FOR UPDATE", (uid,)).fetchone()
        if existing:
            return {
                "userId": uid,
                "alreadyInitialized": True,
                "verificationStatus": existing["verification_status"],
            }

        if settings.DEMO_MODE or settings.IS_HOSTED_OR_PROD:
            if not req.inviteCode or not req.inviteCode.strip():
                raise HTTPException(status_code=403, detail="Authorized invitation code required")
            code = req.inviteCode.strip()
            inv = conn.execute("SELECT * FROM demo_invitations WHERE code = %s FOR UPDATE", (code,)).fetchone()
            if not inv or not inv["is_active"] or inv["expires_at"] <= datetime.now(timezone.utc) or int(inv["used_count"]) >= int(inv["max_uses"]):
                raise HTTPException(status_code=403, detail="Invalid, expired, or exhausted invitation code")
            conn.execute("UPDATE demo_invitations SET used_count = used_count + 1 WHERE code = %s", (code,))

        college = conn.execute("SELECT * FROM colleges WHERE id = %s AND is_active = TRUE", (req.collegeId,)).fetchone()
        if not college:
            raise HTTPException(status_code=400, detail="Invalid or inactive collegeId")
        zones = college["synthetic_zones"] or []
        z0 = zones[0] if zones else {"code": None, "lat": None, "lng": None}

        conn.execute(
            """
            INSERT INTO profiles
              (id, email, password_hash, auth_provider, email_verified, display_name, college_id,
               department, graduation_year, role, verification_status, availability_status,
               synthetic_zone_code, synthetic_lat, synthetic_lng, token_version)
            VALUES (%s, %s, NULL, 'SUPABASE', TRUE, %s, %s, %s, %s, 'STUDENT', 'UNVERIFIED', 'AVAILABLE', %s, %s, %s, 1)
            """,
            (
                uid,
                email_norm,
                req.displayName.strip(),
                req.collegeId,
                req.department,
                req.graduationYear,
                z0.get("code"),
                z0.get("lat"),
                z0.get("lng"),
            ),
        )
        for s in req.skills[:15]:
            clean = s.strip().lower()
            if clean:
                conn.execute(
                    "INSERT INTO user_skills (user_id, skill) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (uid, clean[:40]),
                )
        conn.execute("INSERT INTO user_preferences (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))
        conn.execute("INSERT INTO notification_preferences (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))
        conn.execute("INSERT INTO provider_reputation_statistics (provider_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))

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
        return {"userId": uid, "alreadyInitialized": False, "verificationStatus": "UNVERIFIED"}

    return db.run_in_transaction(_tx)
