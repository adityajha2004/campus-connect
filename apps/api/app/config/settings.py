"""Centralized settings & startup security guardrails for CampusConnect API."""
import os
from pathlib import Path
from typing import List

from dotenv import load_dotenv

# Local development commands run from the repository root.  Load its optional
# .env file without overriding explicit process/CI/container configuration.
load_dotenv(Path(__file__).resolve().parents[4] / ".env")

APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
VALID_ENVS = {"development", "test", "private-staging", "staging", "production"}
if APP_ENV not in VALID_ENVS:
    raise RuntimeError(f"Unsupported APP_ENV '{APP_ENV}'. Expected one of {sorted(VALID_ENVS)}")

IS_HOSTED_OR_PROD = APP_ENV in {"private-staging", "staging", "production"}
IS_DEV_OR_TEST = APP_ENV in {"development", "test"}

DEMO_MODE = os.getenv("DEMO_MODE", "true" if IS_DEV_OR_TEST else "false").lower() == "true"
ALLOW_SYNTHETIC_VERIFICATION = (
    os.getenv("ALLOW_SYNTHETIC_VERIFICATION", "true" if IS_DEV_OR_TEST else "false").lower() == "true"
)
SIMULATED_PAYMENTS_ONLY = os.getenv("SIMULATED_PAYMENTS_ONLY", "true").lower() == "true"

BOOTSTRAP_INVITE_CODE = os.getenv("DEMO_INVITE_CODE", "").strip()
DEMO_ADMIN_EMAIL = os.getenv("DEMO_ADMIN_EMAIL", "admin@campusconnect.demo" if IS_DEV_OR_TEST else "").strip().lower()
DEMO_ADMIN_PASSWORD = os.getenv("DEMO_ADMIN_PASSWORD", "").strip()

_INSECURE_SECRET_PREFIXES = (
    "change-me",
    "campus-connect-local-dev",
    "local-docker-dev",
    "super-secret-jwt-token",
    "replace-with",
)

JWT_SECRET = (os.getenv("SUPABASE_JWT_SECRET") or os.getenv("JWT_SECRET") or "").strip()
if not JWT_SECRET and IS_DEV_OR_TEST:
    JWT_SECRET = "campus-connect-local-dev-secret-key-min-32-chars"

JWT_ISSUER = os.getenv("JWT_ISSUER", "campus-connect").strip()
JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "authenticated").strip()
ACCESS_TOKEN_TTL_SEC = int(os.getenv("ACCESS_TOKEN_TTL_SEC", "3600"))
REFRESH_TOKEN_TTL_SEC = int(os.getenv("REFRESH_TOKEN_TTL_SEC", str(86400 * 14)))
PASSWORD_RESET_TTL_SEC = int(os.getenv("PASSWORD_RESET_TTL_SEC", "900"))  # 15 minutes

# Supabase Auth integration (optional in local dev/test, supported in staging/prod)
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "").strip()
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
SUPABASE_JWKS_URL = os.getenv("SUPABASE_JWKS_URL", "").strip() or (
    f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json" if SUPABASE_URL else ""
)
SUPABASE_JWT_ISSUER = os.getenv("SUPABASE_JWT_ISSUER", "").strip() or (
    f"{SUPABASE_URL}/auth/v1" if SUPABASE_URL else ""
)

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:54322/postgres").strip()
DB_POOL_MIN_SIZE = int(os.getenv("DB_POOL_MIN_SIZE", "2"))
DB_POOL_MAX_SIZE = int(os.getenv("DB_POOL_MAX_SIZE", "20"))
DB_CONNECT_TIMEOUT_SEC = int(os.getenv("DB_CONNECT_TIMEOUT_SEC", "5"))
DB_STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "15000"))

RUN_MIGRATIONS_ON_STARTUP = os.getenv("RUN_MIGRATIONS_ON_STARTUP", "true").lower() == "true"

_RAW_CORS = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://localhost:8081,http://localhost:19006",
)
CORS_ORIGINS: List[str] = [o.strip() for o in _RAW_CORS.split(",") if o.strip()]

API_PREFIX = "/" + os.getenv("API_PREFIX", "api/v1").strip("/")

# Public base URL of this API (used to build absolute URLs for locally stored uploads)
PUBLIC_API_BASE_URL = os.getenv("PUBLIC_API_BASE_URL", "").strip().rstrip("/")

# Number of trusted reverse proxies in front of the API (Render/Fly/Railway = 1).
# Used to pick the real client IP out of X-Forwarded-For without trusting spoofed entries.
TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS", "1" if IS_HOSTED_OR_PROD else "0"))

# Request body size & rate limits
MAX_REQUEST_BODY_BYTES = int(os.getenv("MAX_REQUEST_BODY_BYTES", str(1024 * 1024)))  # 1 MiB JSON bodies
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))  # 5 MiB images
MAX_TASK_PHOTOS = int(os.getenv("MAX_TASK_PHOTOS", "4"))
RATE_LIMIT_AUTH_PER_MIN = int(os.getenv("RATE_LIMIT_AUTH_PER_MIN", "30" if IS_HOSTED_OR_PROD else "300"))
RATE_LIMIT_API_PER_MIN = int(os.getenv("RATE_LIMIT_API_PER_MIN", "240" if IS_HOSTED_OR_PROD else "2000"))

# Media storage: "local" (disk, served by the API) or "supabase" (Supabase Storage public bucket)
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "supabase" if IS_HOSTED_OR_PROD else "local").strip().lower()
STORAGE_BUCKET = os.getenv("STORAGE_BUCKET", "campusconnect-public").strip()
LOCAL_UPLOAD_DIR = os.getenv(
    "LOCAL_UPLOAD_DIR", str(Path(__file__).resolve().parents[4] / ".data" / "uploads")
).strip()

# Transactional email (password reset + institutional verification codes)
# EMAIL_PROVIDER: "resend" | "smtp" | "log" (log prints codes to server logs; dev/test only)
EMAIL_PROVIDER = os.getenv("EMAIL_PROVIDER", "log" if IS_DEV_OR_TEST else "resend").strip().lower()
EMAIL_FROM = os.getenv("EMAIL_FROM", "CampusConnect <no-reply@campusconnect.app>").strip()
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "").strip()
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
VERIFICATION_CODE_TTL_SEC = int(os.getenv("VERIFICATION_CODE_TTL_SEC", "900"))
VERIFICATION_CODE_MAX_ATTEMPTS = int(os.getenv("VERIFICATION_CODE_MAX_ATTEMPTS", "5"))

# Expo push notifications (works without an access token; set one if you enabled push security)
PUSH_ENABLED = os.getenv("PUSH_ENABLED", "false" if APP_ENV == "test" else "true").lower() == "true"
EXPO_PUSH_URL = os.getenv("EXPO_PUSH_URL", "https://exp.host/--/api/v2/push/send").strip()
EXPO_PUSH_ACCESS_TOKEN = os.getenv("EXPO_PUSH_ACCESS_TOKEN", "").strip()
PUSH_MAX_ATTEMPTS = int(os.getenv("PUSH_MAX_ATTEMPTS", "3"))

# Financial Policy (Integer Paise & Basis Points: 10000 = 100%)
FINANCIAL_POLICY_VERSION = os.getenv("FINANCIAL_POLICY_VERSION", "v1")
PROVIDER_DEPOSIT_BPS = int(os.getenv("PROVIDER_DEPOSIT_BPS", "1000"))
REQUESTER_COMPENSATION_BPS = int(os.getenv("REQUESTER_COMPENSATION_BPS", "5000"))
SUCCESS_COMMISSION_BPS = int(os.getenv("SUCCESS_COMMISSION_BPS", "0"))
INITIAL_DEMO_CREDIT_PAISE = int(os.getenv("INITIAL_DEMO_CREDIT_PAISE", "500000"))
MIN_PRICE_PAISE = int(os.getenv("MIN_TASK_PRICE_PAISE", "2000"))
MAX_PRICE_PAISE = int(os.getenv("MAX_TASK_PRICE_PAISE", "5000000"))

# Timeouts & Deadlines (seconds)
RESERVATION_TIMEOUT_SEC = int(os.getenv("RESERVATION_TIMEOUT_SECONDS", "900"))
COMPLETION_REVIEW_WINDOW_SEC = int(os.getenv("COMPLETION_REVIEW_WINDOW_SECONDS", "172800"))
# After the review deadline the requester is reminded; if they stay silent for this extra
# grace period the worker auto-confirms so providers are never left unpaid indefinitely.
# Set to 0 to disable auto-confirmation (orders then wait for the requester or an admin).
COMPLETION_AUTO_CONFIRM_GRACE_SEC = int(os.getenv("COMPLETION_AUTO_CONFIRM_GRACE_SECONDS", "86400"))
PRESENCE_EXPIRATION_SEC = int(os.getenv("PRESENCE_EXPIRATION_SECONDS", "120"))

# Matching & Reputation Priors
BAYESIAN_M = float(os.getenv("BAYESIAN_PRIOR_WEIGHT_M", "5"))
BAYESIAN_C = float(os.getenv("BAYESIAN_DEFAULT_GLOBAL_MEAN_C", "4.2"))
RELIABILITY_ALPHA = float(os.getenv("RELIABILITY_PRIOR_ALPHA", "4"))
RELIABILITY_BETA = float(os.getenv("RELIABILITY_PRIOR_BETA", "1"))
PROXIMITY_SCALE_KM = float(os.getenv("PROXIMITY_DISTANCE_SCALE_KM", "2.5"))


def _weight(name: str, default: str) -> float:
    value = float(os.getenv(name, default))
    if not 0.0 <= value <= 1.0:
        raise RuntimeError(f"{name} must be within [0, 1]")
    return value


# Matching weights (initial engineering heuristics; tunable per deployment)
MATCH_PROVIDER_WEIGHTS = {
    "reputation": _weight("MATCH_PROVIDER_W_REPUTATION", "0.25"),
    "proximity": _weight("MATCH_PROVIDER_W_PROXIMITY", "0.20"),
    "availability": _weight("MATCH_PROVIDER_W_AVAILABILITY", "0.20"),
    "skill": _weight("MATCH_PROVIDER_W_SKILL", "0.15"),
    "reliability": _weight("MATCH_PROVIDER_W_RELIABILITY", "0.15"),
    "response": _weight("MATCH_PROVIDER_W_RESPONSE", "0.05"),
}
MATCH_REQUEST_WEIGHTS = {
    "category": _weight("MATCH_REQUEST_W_CATEGORY", "0.25"),
    "skill": _weight("MATCH_REQUEST_W_SKILL", "0.20"),
    "availability": _weight("MATCH_REQUEST_W_AVAILABILITY", "0.20"),
    "proximity": _weight("MATCH_REQUEST_W_PROXIMITY", "0.15"),
    "freshness": _weight("MATCH_REQUEST_W_FRESHNESS", "0.10"),
    "price": _weight("MATCH_REQUEST_W_PRICE", "0.10"),
}

# Outbox & Worker Settings
WORKER_POLL_INTERVAL_SEC = float(os.getenv("WORKER_POLL_INTERVAL_SEC", "2.0"))
WORKER_BATCH_SIZE = int(os.getenv("WORKER_BATCH_SIZE", "50"))
# Run the background worker loop inside the API process (single-service hosting, e.g. Render free tier).
RUN_EMBEDDED_WORKER = os.getenv("RUN_EMBEDDED_WORKER", "false").lower() == "true"
HOUSEKEEPING_INTERVAL_SEC = int(os.getenv("HOUSEKEEPING_INTERVAL_SEC", "3600"))
OUTBOX_RETENTION_DAYS = int(os.getenv("OUTBOX_RETENTION_DAYS", "14"))

PROHIBITED_KEYWORDS = [
    "exam impersonation",
    "proxy attendance",
    "attendance falsification",
    "take my exam",
    "write my graded assignment",
    "homework outsourcing",
    "login credentials",
    "campus gate pass",
    "unauthorized campus access",
    "impersonate student",
    "do my online quiz",
    "complete my graded exam",
    "fake id",
    "fake medical certificate",
]


def validate_runtime_settings() -> None:
    """Fail-closed startup security validation across environments."""
    if not SIMULATED_PAYMENTS_ONLY:
        raise RuntimeError("FATAL SECURITY ERROR: Only simulated transactions are authorized in CampusConnect.")

    if APP_ENV == "production" and (DEMO_MODE or ALLOW_SYNTHETIC_VERIFICATION):
        raise RuntimeError(
            "FATAL SECURITY ERROR: DEMO_MODE and ALLOW_SYNTHETIC_VERIFICATION must be false in production."
        )

    if not DATABASE_URL.startswith(("postgres://", "postgresql://")):
        raise RuntimeError(
            "FATAL CONFIGURATION ERROR: DATABASE_URL must point to a PostgreSQL database (postgres:// or postgresql://)."
        )

    if not JWT_SECRET or len(JWT_SECRET) < 32:
        raise RuntimeError("FATAL SECURITY ERROR: JWT_SECRET / SUPABASE_JWT_SECRET must be at least 32 characters.")

    if IS_HOSTED_OR_PROD:
        if any(JWT_SECRET.startswith(prefix) for prefix in _INSECURE_SECRET_PREFIXES):
            raise RuntimeError("FATAL SECURITY ERROR: Default/template JWT_SECRET is forbidden outside local dev/test.")
        if not CORS_ORIGINS or "*" in CORS_ORIGINS:
            raise RuntimeError("FATAL SECURITY ERROR: Wildcard or empty CORS_ORIGINS is forbidden in staging/production.")
        if APP_ENV == "production" and any(o.startswith("http://") for o in CORS_ORIGINS):
            raise RuntimeError("FATAL SECURITY ERROR: Non-HTTPS CORS origin is forbidden in production.")
        if DEMO_ADMIN_PASSWORD in ("AdminDemo123!", "admin", "password"):
            raise RuntimeError("FATAL SECURITY ERROR: Default demonstration admin password forbidden in hosted environments.")
        if BOOTSTRAP_INVITE_CODE == "FOUNDERS-2026":
            raise RuntimeError("FATAL SECURITY ERROR: Public template invite code forbidden in hosted environments.")

    if STORAGE_BACKEND not in ("local", "supabase"):
        raise RuntimeError("FATAL CONFIGURATION ERROR: STORAGE_BACKEND must be 'local' or 'supabase'.")
    if STORAGE_BACKEND == "supabase" and not (SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY):
        raise RuntimeError(
            "FATAL CONFIGURATION ERROR: STORAGE_BACKEND=supabase requires SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."
        )
    if EMAIL_PROVIDER not in ("resend", "smtp", "log"):
        raise RuntimeError("FATAL CONFIGURATION ERROR: EMAIL_PROVIDER must be 'resend', 'smtp' or 'log'.")
    if EMAIL_PROVIDER == "resend" and not RESEND_API_KEY:
        raise RuntimeError("FATAL CONFIGURATION ERROR: EMAIL_PROVIDER=resend requires RESEND_API_KEY.")
    if EMAIL_PROVIDER == "smtp" and not SMTP_HOST:
        raise RuntimeError("FATAL CONFIGURATION ERROR: EMAIL_PROVIDER=smtp requires SMTP_HOST.")
    if APP_ENV == "production" and EMAIL_PROVIDER == "log":
        raise RuntimeError(
            "FATAL CONFIGURATION ERROR: EMAIL_PROVIDER=log would silently drop password-reset and "
            "verification emails in production. Configure resend or smtp."
        )


validate_runtime_settings()
