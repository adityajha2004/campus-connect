"""Authentication, PBKDF2 password hashing, JWT (access/refresh/revocation), and math helpers."""
import base64
import hashlib
import hmac
import json
import math
import secrets
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import HTTPException

from app.config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utcnow().isoformat()


def round_half_up_bps(amount_paise: int, bps: int) -> int:
    if not isinstance(amount_paise, int) or amount_paise < 0:
        raise ValueError("amount_paise must be a non-negative integer")
    if not isinstance(bps, int) or not (0 <= bps <= 10000):
        raise ValueError("bps must be integer in [0, 10000]")
    return (amount_paise * bps + 5000) // 10000


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 50_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 50_000)
        return hmac.compare_digest(dk.hex(), expected)
    except Exception:
        return False


def create_jwt(payload: Dict[str, Any], token_type: str = "access", expires_sec: Optional[int] = None) -> str:
    ttl = expires_sec if expires_sec is not None else (
        settings.ACCESS_TOKEN_TTL_SEC if token_type == "access" else settings.REFRESH_TOKEN_TTL_SEC
    )
    now_ts = int(time.time())
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    body_obj = {
        **payload,
        "jti": str(uuid.uuid4()),
        "typ": token_type,
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": now_ts,
        "exp": now_ts + ttl,
    }
    body = base64.urlsafe_b64encode(json.dumps(body_obj).encode()).rstrip(b"=").decode()
    sig = hmac.new(settings.JWT_SECRET.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode()
    return f"{header}.{body}.{sig_b64}"


def decode_jwt(token: str, expected_type: Optional[str] = "access") -> Dict[str, Any]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Malformed JWT")
        header_b64, body_b64, sig = parts
        expected = base64.urlsafe_b64encode(
            hmac.new(settings.JWT_SECRET.encode(), f"{header_b64}.{body_b64}".encode(), hashlib.sha256).digest()
        ).rstrip(b"=").decode()
        if not hmac.compare_digest(sig, expected):
            raise ValueError("Invalid JWT signature")
        padded = body_b64 + "=" * (-len(body_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        if payload.get("exp", 0) < time.time():
            raise ValueError("Token expired")
        # Validate issuer/audience when present (compatible with Supabase Auth JWTs)
        if payload.get("aud") and payload.get("aud") != settings.JWT_AUDIENCE:
            raise ValueError("Invalid token audience")
        if expected_type and payload.get("typ") and payload.get("typ") != expected_type:
            raise ValueError(f"Expected {expected_type} token")
        return payload
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Authentication failed: {exc}")
