"""Health and database readiness probe endpoints."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import __version__
from app.config import settings
from app.core.security import iso_now
from app.database import db

router = APIRouter(prefix=settings.API_PREFIX, tags=["health"])


@router.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": "campus-connect-api",
        "version": __version__,
        "env": settings.APP_ENV,
        "engine": db.get_backend_engine_name(),
        "demoMode": settings.DEMO_MODE,
        "simulatedPaymentsOnly": settings.SIMULATED_PAYMENTS_ONLY,
        "timestamp": iso_now(),
    }


@router.get("/health/ready")
def health_ready():
    try:
        info = db.probe_database()
        if not info.get("latestMigration"):
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "reason": "Database migrations have not been applied",
                    "database": info.get("engine"),
                    "timestamp": iso_now(),
                },
            )
        return {
            "status": "ready",
            "database": info["engine"],
            "serverVersion": info["serverVersion"],
            "latestMigration": info["latestMigration"],
            "timestamp": iso_now(),
        }
    except Exception as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unavailable",
                "database": "postgresql-unavailable",
                "detail": str(exc) if settings.IS_DEV_OR_TEST else "Database unreachable",
                "timestamp": iso_now(),
            },
        )
