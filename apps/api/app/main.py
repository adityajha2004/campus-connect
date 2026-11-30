"""
CampusConnect Authoritative FastAPI Modular Monolith Application Entrypoint.
Mounts domain routers, PostgreSQL connection pool lifespan, outbox listener,
restricted CORS, request correlation, body-size limit, rate limiting, and error sanitization.
"""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.core.logging import (
    RATE_LIMITER,
    REQUEST_ID_CTX,
    client_ip,
    error_response,
    generate_request_id,
    logger,
)
from app.database import db
from app.database.migrations import init_db
from app.routers import (
    admin,
    auth,
    disputes,
    health,
    matching,
    messaging,
    notifications,
    orders,
    reputation,
    tasks,
    users,
)
from app.services.events import set_sse_loop, start_outbox_listener, stop_outbox_listener


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.validate_runtime_settings()
    set_sse_loop(asyncio.get_running_loop())
    init_db()
    start_outbox_listener()
    logger.info("CampusConnect API started (env=%s, demoMode=%s)", settings.APP_ENV, settings.DEMO_MODE)
    try:
        yield
    finally:
        stop_outbox_listener()
        set_sse_loop(None)
        db.close_pool()
        logger.info("CampusConnect API shutdown complete.")


app = FastAPI(
    title="CampusConnect API",
    version="4.0.0",
    description="Authoritative PostgreSQL-backed REST API for CampusConnect Student-to-Student Service Marketplace.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Last-Event-ID"],
)


@app.middleware("http")
async def security_and_observability_middleware(request: Request, call_next):
    req_id = request.headers.get("x-request-id") or generate_request_id()
    token = REQUEST_ID_CTX.set(req_id)
    t0 = time.perf_counter()
    try:
        # Enforce max request body size
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > settings.MAX_REQUEST_BODY_BYTES:
            return error_response(413, "PAYLOAD_TOO_LARGE", "Request body exceeds maximum allowed size")

        # Sliding-window rate limiting
        ip = client_ip(request)
        path = request.url.path
        if path.startswith("/api/v1/auth/"):
            if not RATE_LIMITER.allow(f"auth:{ip}", settings.RATE_LIMIT_AUTH_PER_MIN):
                return error_response(429, "RATE_LIMITED", "Too many authentication requests; try again shortly")
        elif path.startswith("/api/v1/"):
            if not RATE_LIMITER.allow(f"api:{ip}", settings.RATE_LIMIT_API_PER_MIN):
                return error_response(429, "RATE_LIMITED", "Rate limit exceeded; slow down")

        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not path.startswith("/api/v1/realtime/"):
            logger.info("%s %s -> %s (%.2fms)", request.method, path, response.status_code, duration_ms)
        return response
    except Exception as exc:
        logger.exception("Unhandled exception on %s %s: %s", request.method, request.url.path, exc)
        return error_response(500, "INTERNAL_ERROR", "An internal server error occurred")
    finally:
        REQUEST_ID_CTX.reset(token)


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    code_map = {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        413: "PAYLOAD_TOO_LARGE",
        422: "VALIDATION_ERROR",
        429: "RATE_LIMITED",
    }
    code = code_map.get(exc.status_code, "HTTP_ERROR")
    if isinstance(exc.detail, dict):
        msg = str(exc.detail.get("message") or code)
        return error_response(
            exc.status_code,
            code,
            msg,
            details=exc.detail,
            detail_override=exc.detail,
        )
    return error_response(exc.status_code, code, str(exc.detail))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    return error_response(
        422,
        "VALIDATION_ERROR",
        "Request validation failed",
        details={"errors": exc.errors()},
        detail_override=exc.errors(),
    )


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(tasks.router)
app.include_router(matching.router)
app.include_router(orders.router)
app.include_router(disputes.router)
app.include_router(reputation.router)
app.include_router(messaging.router)
app.include_router(notifications.router)
app.include_router(admin.router)
