"""Centralized settings & startup security guardrails for CampusConnect API."""
import os

APP_ENV = os.getenv("APP_ENV", "development")
DEMO_MODE = os.getenv("DEMO_MODE", "true").lower() == "true"
ALLOW_SYNTHETIC_VERIFICATION = os.getenv("ALLOW_SYNTHETIC_VERIFICATION", "true").lower() == "true"
BOOTSTRAP_INVITE_CODE = os.getenv("DEMO_INVITE_CODE", "")  # Optional env-injected bootstrap invite (never hardcoded in prod)
JWT_SECRET = os.getenv("SUPABASE_JWT_SECRET") or os.getenv("JWT_SECRET") or "campus-connect-local-dev-secret-key-min-32-chars"
JWT_ISSUER = os.getenv("JWT_ISSUER", "campus-connect")
JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "authenticated")
ACCESS_TOKEN_TTL_SEC = int(os.getenv("ACCESS_TOKEN_TTL_SEC", "3600"))
REFRESH_TOKEN_TTL_SEC = int(os.getenv("REFRESH_TOKEN_TTL_SEC", str(86400 * 14)))

DATABASE_URL = os.getenv("DATABASE_URL", "")
LOCAL_SQLITE_DB_PATH = os.getenv(
    "LOCAL_SQLITE_DB_PATH",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../campus_connect_local.db")),
)

if APP_ENV == "production" and (DEMO_MODE or ALLOW_SYNTHETIC_VERIFICATION):
    raise RuntimeError("FATAL SECURITY ERROR: DEMO_MODE and ALLOW_SYNTHETIC_VERIFICATION must be false in production.")

PROVIDER_DEPOSIT_BPS = int(os.getenv("PROVIDER_DEPOSIT_BPS", "1000"))
REQUESTER_COMPENSATION_BPS = int(os.getenv("REQUESTER_COMPENSATION_BPS", "5000"))
SUCCESS_COMMISSION_BPS = int(os.getenv("SUCCESS_COMMISSION_BPS", "0"))
INITIAL_DEMO_CREDIT_PAISE = int(os.getenv("INITIAL_DEMO_CREDIT_PAISE", "500000"))
MIN_PRICE_PAISE = int(os.getenv("MIN_TASK_PRICE_PAISE", "2000"))
MAX_PRICE_PAISE = int(os.getenv("MAX_TASK_PRICE_PAISE", "5000000"))
RESERVATION_TIMEOUT_SEC = int(os.getenv("RESERVATION_TIMEOUT_SECONDS", "900"))
BAYESIAN_M = float(os.getenv("BAYESIAN_PRIOR_WEIGHT_M", "5"))
BAYESIAN_C = float(os.getenv("BAYESIAN_DEFAULT_GLOBAL_MEAN_C", "4.2"))
RELIABILITY_ALPHA = float(os.getenv("RELIABILITY_PRIOR_ALPHA", "4"))
RELIABILITY_BETA = float(os.getenv("RELIABILITY_PRIOR_BETA", "1"))
PROXIMITY_SCALE_KM = float(os.getenv("PROXIMITY_DISTANCE_SCALE_KM", "2.5"))

PROHIBITED_KEYWORDS = [
    "exam impersonation", "proxy attendance", "attendance falsification",
    "take my exam", "write my graded assignment", "homework outsourcing",
    "login credentials", "campus gate pass", "unauthorized campus access",
]
