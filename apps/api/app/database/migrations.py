"""
Deterministic PostgreSQL Migration & Synthetic Seed Runner.
Tracks applied migrations in `schema_migrations`, guards destructive resets to
local/disposable PostgreSQL targets only, and seeds fictional demo entities.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import psycopg
from psycopg.rows import dict_row

from app.config import settings
from app.core.security import hash_password

REPO_ROOT = Path(__file__).resolve().parents[4]
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"
SEED_FILE = REPO_ROOT / "supabase" / "seed.sql"

logger = logging.getLogger("campusconnect.migrations")

# Arbitrary constant key for pg_advisory_lock so concurrent API/worker boots never
# race each other while applying migrations or seed data.
_MIGRATION_LOCK_KEY = 0x0C4A_C0DE


def _connect_direct(database_url: Optional[str] = None) -> psycopg.Connection[Dict[str, Any]]:
    url = (database_url or settings.DATABASE_URL).strip()
    if not url.startswith(("postgres://", "postgresql://")):
        raise RuntimeError("DATABASE_URL must be a valid PostgreSQL connection string")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=settings.DB_CONNECT_TIMEOUT_SEC)


def _ensure_migrations_table(conn: psycopg.Connection[Dict[str, Any]]) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
          version TEXT PRIMARY KEY,
          checksum TEXT NOT NULL,
          applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    conn.commit()


def list_migration_files() -> List[Path]:
    if not MIGRATIONS_DIR.is_dir():
        raise RuntimeError(f"Migrations directory not found: {MIGRATIONS_DIR}")
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def apply_migrations(database_url: Optional[str] = None) -> List[str]:
    """Apply all unapplied SQL migrations in deterministic filename order."""
    applied_now: List[str] = []
    with _connect_direct(database_url) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (_MIGRATION_LOCK_KEY,))
        conn.commit()
        try:
            _ensure_migrations_table(conn)
            rows = conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
            applied = {r["version"]: r["checksum"] for r in rows}

            for path in list_migration_files():
                version = path.name
                sql = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                if version in applied:
                    if applied[version] != checksum:
                        logger.warning(
                            "Migration %s was modified after being applied (checksum drift). "
                            "Create a new migration instead of editing applied ones.",
                            version,
                        )
                    continue
                try:
                    conn.execute(sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) ON CONFLICT (version) DO NOTHING",
                        (version, checksum),
                    )
                    conn.commit()
                    applied_now.append(version)
                    logger.info("Applied migration %s", version)
                except Exception:
                    conn.rollback()
                    raise
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK_KEY,))
            conn.commit()
    return applied_now


def seed_database(database_url: Optional[str] = None) -> None:
    """Apply idempotent synthetic seed data and optional local dev/test admin/invite."""
    if not SEED_FILE.is_file():
        raise RuntimeError(f"Seed file not found: {SEED_FILE}")
    seed_sql = SEED_FILE.read_text(encoding="utf-8")
    with _connect_direct(database_url) as conn:
        try:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK_KEY,))
            conn.execute(seed_sql)
            # Ensure active financial policy matches settings if customized
            conn.execute(
                """
                INSERT INTO financial_policy_versions
                  (version, provider_deposit_bps, requester_compensation_bps, success_commission_bps, rounding_rule, is_active)
                VALUES (%s, %s, %s, %s, 'HALF_UP_INTEGER_PAISE', TRUE)
                ON CONFLICT (version) DO NOTHING
                """,
                (
                    settings.FINANCIAL_POLICY_VERSION,
                    settings.PROVIDER_DEPOSIT_BPS,
                    settings.REQUESTER_COMPENSATION_BPS,
                    settings.SUCCESS_COMMISSION_BPS,
                ),
            )

            # Seed an initial admin account ONLY when explicitly configured via env or in local dev/test
            admin_email = settings.DEMO_ADMIN_EMAIL
            admin_pw = settings.DEMO_ADMIN_PASSWORD or (
                "AdminDemo123!" if settings.IS_DEV_OR_TEST else ""
            )
            admin_id = "00000000-0000-4000-8000-000000000001"
            if admin_email and admin_pw:
                conn.execute(
                    """
                    INSERT INTO profiles
                      (id, email, password_hash, auth_provider, email_verified, display_name, college_id,
                       role, verification_status, availability_status, is_active, marketplace_restricted)
                    VALUES (%s, %s, %s, 'LOCAL', TRUE, 'CampusConnect Admin',
                            '11111111-1111-4111-8111-111111111101', 'ADMIN', 'VERIFIED', 'UNAVAILABLE', TRUE, FALSE)
                    ON CONFLICT (email) DO NOTHING
                    """,
                    (admin_id, admin_email, hash_password(admin_pw)),
                )

            # Seed bootstrap invitation ONLY when explicitly configured via env in DEMO_MODE
            if settings.DEMO_MODE and settings.BOOTSTRAP_INVITE_CODE:
                exp = datetime.now(timezone.utc) + timedelta(days=30)
                created_by_row = conn.execute(
                    "SELECT id FROM profiles WHERE role = 'ADMIN' ORDER BY created_at ASC LIMIT 1"
                ).fetchone()
                created_by = created_by_row["id"] if created_by_row else None
                conn.execute(
                    """
                    INSERT INTO demo_invitations (code, max_uses, used_count, expires_at, is_active, created_by)
                    VALUES (%s, 100, 0, %s, TRUE, %s)
                    ON CONFLICT (code) DO NOTHING
                    """,
                    (settings.BOOTSTRAP_INVITE_CODE, exp, created_by),
                )

            conn.commit()
        except Exception:
            conn.rollback()
            raise


def is_local_disposable_db(database_url: str) -> bool:
    """Strictly allow reset only on explicit local/disposable database hosts."""
    return bool(re.search(r"@(localhost|127\.0\.0\.1|postgres)(:|/)", database_url))


def reset_local_database(database_url: Optional[str] = None) -> List[str]:
    """Reset public schema ONLY on explicitly authorized local/disposable PostgreSQL databases."""
    url = (database_url or settings.DATABASE_URL).strip()
    if not is_local_disposable_db(url) or settings.APP_ENV == "production":
        raise RuntimeError(
            "SAFETY BLOCK: Refusing to reset non-local or production PostgreSQL database."
        )
    with _connect_direct(url) as conn:
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")
        conn.commit()
    applied = apply_migrations(url)
    seed_database(url)
    return applied


def init_db(database_url: Optional[str] = None) -> None:
    """Ensure migrations and seed data are present on startup (idempotent)."""
    apply_migrations(database_url)
    seed_database(database_url)
