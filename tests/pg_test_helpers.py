"""Shared PostgreSQL test harness helpers for integration, concurrency, security, financial & realtime tests."""
from __future__ import annotations

import os
import sys

# Ensure tests default to local test PostgreSQL and test environment BEFORE importing app.*
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DEMO_MODE", "true")
os.environ.setdefault("ALLOW_SYNTHETIC_VERIFICATION", "true")
os.environ.setdefault("DEMO_ADMIN_PASSWORD", "AdminDemo123!")
os.environ.setdefault("DEMO_INVITE_CODE", "TEST-INVITE-2026")
os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@localhost:54322/postgres")

API_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../apps/api"))
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from app.core.logging import RATE_LIMITER  # noqa: E402
from app.database import db  # noqa: E402
from app.database.migrations import reset_local_database  # noqa: E402

TEST_INVITE_CODE = os.environ["DEMO_INVITE_CODE"]


def setup_fresh_postgres() -> None:
    """Reset and migrate/seed the disposable local PostgreSQL test database cleanly."""
    RATE_LIMITER.clear()
    db.reset_pool()
    reset_local_database()
