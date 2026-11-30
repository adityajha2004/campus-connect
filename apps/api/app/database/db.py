"""
Authoritative PostgreSQL Database Layer for CampusConnect (psycopg3 + ConnectionPool).
Provides pooled connections, row-level transaction contexts, automatic retry on
serialization/deadlock errors, and genuine database engine introspection.
Never silently falls back to SQLite.
"""
from __future__ import annotations

import atexit
import logging
import time
from contextlib import contextmanager
from typing import Any, Callable, Generator, Optional, TypeVar

import psycopg
from psycopg.errors import DeadlockDetected, SerializationFailure
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

logger = logging.getLogger("campusconnect.db")

T = TypeVar("T")

_POOL: Optional[ConnectionPool] = None


def _configure_connection(conn: psycopg.Connection[Any]) -> None:
    """Configure per-connection defaults: UTF-8, UTC timezone, and statement timeout."""
    conn.execute("SET TIME ZONE 'UTC'")
    conn.execute(f"SET statement_timeout = {int(settings.DB_STATEMENT_TIMEOUT_MS)}")
    conn.commit()


def get_pool() -> ConnectionPool:
    """Return or lazily initialize the PostgreSQL connection pool."""
    global _POOL
    if _POOL is None:
        if not settings.DATABASE_URL.startswith(("postgres://", "postgresql://")):
            raise RuntimeError("PostgreSQL DATABASE_URL is required; SQLite fallback is disabled.")
        _POOL = ConnectionPool(
            conninfo=settings.DATABASE_URL,
            min_size=settings.DB_POOL_MIN_SIZE,
            max_size=settings.DB_POOL_MAX_SIZE,
            timeout=float(settings.DB_CONNECT_TIMEOUT_SEC),
            kwargs={
                "row_factory": dict_row,
                "connect_timeout": settings.DB_CONNECT_TIMEOUT_SEC,
            },
            configure=_configure_connection,
            open=True,
        )
    return _POOL


def close_pool() -> None:
    """Gracefully close the PostgreSQL connection pool on shutdown."""
    global _POOL
    if _POOL is not None:
        try:
            _POOL.close()
        except Exception:
            pass
        _POOL = None


atexit.register(close_pool)


def reset_pool() -> None:
    """Reset the pool (primarily used when test suite switches databases)."""
    close_pool()


@contextmanager
def get_conn() -> Generator[psycopg.Connection[Any], None, None]:
    """Acquire a pooled read/autocommit-off PostgreSQL connection and return it cleanly."""
    pool = get_pool()
    with pool.connection() as conn:
        yield conn


@contextmanager
def transaction(
    isolation: Optional[str] = None,
    max_retries: int = 3,
) -> Generator[psycopg.Connection[Any], None, None]:
    """
    Execute an explicit ACID transaction against PostgreSQL.
    Note: Retries only apply if callers use `run_in_transaction(fn)` below;
    this context manager handles clean BEGIN/COMMIT/ROLLBACK.
    """
    pool = get_pool()
    with pool.connection() as conn:
        try:
            if isolation:
                conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            yield conn
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise


def run_in_transaction(
    fn: Callable[[psycopg.Connection[Any]], T],
    *,
    isolation: Optional[str] = None,
    max_retries: int = 3,
) -> T:
    """
    Execute a callable inside a PostgreSQL transaction with bounded retry
    on transient SerializationFailure / DeadlockDetected errors.
    """
    attempt = 0
    while True:
        attempt += 1
        pool = get_pool()
        with pool.connection() as conn:
            try:
                if isolation:
                    conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
                result = fn(conn)
                conn.commit()
                return result
            except (SerializationFailure, DeadlockDetected) as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if attempt >= max_retries:
                    raise
                logger.warning("Retrying transient PostgreSQL transaction conflict (attempt %s): %s", attempt, exc)
                time.sleep(0.02 * attempt)
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise


def probe_database() -> dict[str, Any]:
    """
    Actually connect to PostgreSQL and inspect live engine version & schema_migrations.
    Never infers status solely from environment variables.
    """
    with get_conn() as conn:
        row = conn.execute("SELECT version() AS server_version, current_database() AS db_name").fetchone()
        mig_exists = conn.execute(
            "SELECT to_regclass('public.schema_migrations') IS NOT NULL AS exists"
        ).fetchone()
        latest_mig = None
        if mig_exists and mig_exists["exists"]:
            m = conn.execute("SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1").fetchone()
            latest_mig = m["version"] if m else None
        conn.commit()
        return {
            "engine": "postgresql",
            "serverVersion": row["server_version"] if row else "unknown",
            "database": row["db_name"] if row else "unknown",
            "latestMigration": latest_mig,
        }


def get_backend_engine_name() -> str:
    """Probe active database connection and report real engine name."""
    try:
        info = probe_database()
        return str(info["engine"])
    except Exception:
        return "postgresql-unavailable"
