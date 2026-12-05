"""
Authentication, PBKDF2 password hashing, PyJWT validation (local + Supabase Auth),
refresh-token hashing, integer-paise half-up arithmetic, and FastAPI user dependencies.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import jwt
from fastapi import Depends, Header, HTTPException, Request

from app.config import settings
from app.database import db

_JWKS_CLIENT: Optional[jwt.PyJWKClient] = None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utcnow().isoformat()


def round_half_up_bps(amount_paise: int, bps: int) -> int:
    if isinstance(amount_paise, bool) or not isinstance(amount_paise, int) or amount_paise < 0:
        raise ValueError("amount_paise must be a non-negative integer")
    if isinstance(bps, bool) or not isinstance(bps, int) or not (0 <= bps <= 10000):
        raise ValueError("bps must be integer in [0, 10000]")
    return (amount_paise * bps + 5000) // 10000


def format_inr(paise: int) -> str:
    """Display-only INR formatting from integer paise (no float arithmetic): 1050 -> '₹10.50'."""
    rupees, rem = divmod(int(paise), 100)
    return f"₹{rupees:,}" if rem == 0 else f"₹{rupees:,}.{rem:02d}"


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    )
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    iterations = 200_000
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${dk.hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    try:
        parts = stored.split("$")
        if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
            iterations = int(parts[1])
            salt, expected = parts[2], parts[3]
        elif len(parts) == 2:
            iterations = 50_000
            salt, expected = parts[0], parts[1]
        else:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(dk.hex(), expected)
    except Exception:
        return False


# Pre-computed hash used to equalise login timing for unknown emails (prevents account enumeration).
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_hex(16))


def verify_password_constant_time(password: str, stored: Optional[str]) -> bool:
    """Verify a password, burning equivalent PBKDF2 work when no hash exists."""
    if not stored:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return False
    return verify_password(password, stored)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_jwt(
    payload: Dict[str, Any],
    token_type: str = "access",
    expires_sec: Optional[int] = None,
    jti: Optional[str] = None,
) -> str:
    ttl = (
        expires_sec
        if expires_sec is not None
        else (settings.ACCESS_TOKEN_TTL_SEC if token_type == "access" else settings.REFRESH_TOKEN_TTL_SEC)
    )
    now_ts = int(time.time())
    token_jti = jti or str(uuid.uuid4())
    claims: Dict[str, Any] = {
        **payload,
        "jti": token_jti,
        "typ": token_type,
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": now_ts,
        "exp": now_ts + ttl,
    }
    return str(jwt.encode(claims, settings.JWT_SECRET, algorithm="HS256"))


def _get_jwks_client() -> Optional[jwt.PyJWKClient]:
    global _JWKS_CLIENT
    if settings.SUPABASE_JWKS_URL and _JWKS_CLIENT is None:
        _JWKS_CLIENT = jwt.PyJWKClient(settings.SUPABASE_JWKS_URL, cache_keys=True)
    return _JWKS_CLIENT


def decode_jwt(token: str, expected_type: Optional[str] = "access") -> Dict[str, Any]:
    """
    Strictly verify JWT signature, allowed algorithm, issuer, audience, expiration,
    subject UUID, and token type. Supports local HS256 and Supabase Auth HS256/RS256/ES256.
    """
    try:
        header = jwt.get_unverified_header(token)
        alg = str(header.get("alg", ""))
        allowed_issuers = [settings.JWT_ISSUER]
        if settings.SUPABASE_JWT_ISSUER:
            allowed_issuers.append(settings.SUPABASE_JWT_ISSUER)

        if alg == "HS256":
            payload = jwt.decode(
                token,
                settings.JWT_SECRET,
                algorithms=["HS256"],
                audience=settings.JWT_AUDIENCE,
                issuer=allowed_issuers if len(allowed_issuers) > 1 else allowed_issuers[0],
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        elif alg in {"RS256", "ES256"} and settings.SUPABASE_JWKS_URL:
            jwks = _get_jwks_client()
            if not jwks:
                raise ValueError("JWKS client unavailable")
            signing_key = jwks.get_signing_key_from_jwt(token)
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "ES256"],
                audience=settings.JWT_AUDIENCE,
                issuer=allowed_issuers if len(allowed_issuers) > 1 else allowed_issuers[0],
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        else:
            raise ValueError(f"Unsupported or disallowed JWT algorithm: {alg}")

        # Validate subject is a valid UUID
        uuid.UUID(str(payload["sub"]))

        # Enforce token type for local tokens; Supabase access tokens use role/aal without typ='refresh'
        tok_typ = payload.get("typ")
        if expected_type == "refresh":
            if tok_typ != "refresh":
                raise ValueError("Expected refresh token")
        elif expected_type == "sse_ticket":
            if tok_typ != "sse_ticket":
                raise ValueError("Expected short-lived SSE ticket")
        elif expected_type == "access":
            if tok_typ is not None and tok_typ != "access":
                raise ValueError(f"Expected access token, got {tok_typ}")
            if not tok_typ and not payload.get("session_id"):
                raise ValueError("Missing required token type claim")

        return dict(payload)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="Authentication failed: token expired") from exc
    except Exception as exc:
        # Never echo decoder internals (algorithm/issuer/audience details) back to callers.
        raise HTTPException(status_code=401, detail="Authentication failed: invalid token") from exc


def resolve_user_from_token(
    token: str,
    *,
    allow_restricted: bool = False,
    expected_type: str = "access",
) -> Dict[str, Any]:
    payload = decode_jwt(token, expected_type=expected_type)
    jti = payload.get("jti")
    sub = str(payload["sub"])
    with db.get_conn() as conn:
        if jti:
            revoked = conn.execute(
                "SELECT 1 FROM revoked_tokens WHERE jti = %s",
                (str(jti),),
            ).fetchone()
            if revoked:
                raise HTTPException(status_code=401, detail="Token has been revoked")

        row = conn.execute("SELECT * FROM profiles WHERE id = %s", (sub,)).fetchone()
        conn.commit()
        if not row:
            raise HTTPException(status_code=401, detail="Account not found")
        if not row["is_active"]:
            raise HTTPException(status_code=403, detail="Account has been disabled")
        if not allow_restricted and row["marketplace_restricted"]:
            raise HTTPException(status_code=403, detail="Account is restricted from marketplace operations")

        if "tv" in payload and int(payload["tv"]) != int(row["token_version"]):
            raise HTTPException(status_code=401, detail="Session invalidated by security update; please sign in again")

        user_dict = dict(row)
        user_dict["id"] = str(user_dict["id"])
        user_dict["college_id"] = str(user_dict["college_id"])
        user_dict["_jwt_jti"] = str(jti) if jti else None
        user_dict["_jwt_exp"] = payload.get("exp")
        return user_dict


def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization[7:].strip()
    user = resolve_user_from_token(token, allow_restricted=False)
    request.state.actor_id = user["id"]
    return user


def get_current_user_allow_restricted(
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Allows disabled-marketplace (but active) users to read their profile/status or logout."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization[7:].strip()
    user = resolve_user_from_token(token, allow_restricted=True)
    request.state.actor_id = user["id"]
    return user


def require_admin(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if user["role"] != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator privileges required")
    return user
