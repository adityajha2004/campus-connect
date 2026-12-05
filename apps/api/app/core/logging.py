"""Structured JSON logging, request ID correlation, body-size limits, and rate limiting."""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from contextvars import ContextVar
from typing import Deque, Dict, Optional

from fastapi import Request
from fastapi.responses import JSONResponse

REQUEST_ID_CTX: ContextVar[str] = ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname,
            "logger": record.name,
            "requestId": REQUEST_ID_CTX.get("-"),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging() -> logging.Logger:
    root = logging.getLogger("campusconnect")
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    return root


logger = configure_logging()


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-process sliding-window rate limiter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)
        self._calls = 0

    def allow(self, key: str, limit: int, window_sec: float = 60.0) -> bool:
        now = time.monotonic()
        cutoff = now - window_sec
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            self._calls += 1
            if self._calls % 1000 == 0:
                self._prune(cutoff)
            return True

    def _prune(self, cutoff: float) -> None:
        """Drop idle buckets so long-running processes do not accumulate one deque per IP forever."""
        stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
        for k in stale:
            self._buckets.pop(k, None)

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()


RATE_LIMITER = SlidingWindowRateLimiter()


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    details: Optional[dict] = None,
    detail_override: Optional[object] = None,
) -> JSONResponse:
    req_id = REQUEST_ID_CTX.get("-")
    return JSONResponse(
        status_code=status_code,
        content={
            "detail": detail_override if detail_override is not None else message,
            "error": {
                "code": code,
                "message": message,
                "requestId": req_id,
                **({"details": details} if details else {}),
            },
        },
        headers={"X-Request-ID": req_id},
    )


def client_ip(request: Request, trusted_proxy_hops: int = 0) -> str:
    """
    Resolve the caller IP. X-Forwarded-For is only honoured for the configured number of
    trusted proxies: each proxy appends the address it saw, so the real client is the entry
    `trusted_proxy_hops` positions from the right. Left-most entries are client-controlled
    and are never trusted (prevents rate-limit evasion by spoofing the header).
    """
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_hops <= 0:
        return peer
    xff = request.headers.get("x-forwarded-for")
    if not xff:
        return peer
    hops = [h.strip() for h in xff.split(",") if h.strip()]
    if not hops:
        return peer
    idx = max(0, len(hops) - trusted_proxy_hops)
    return hops[idx]


def generate_request_id() -> str:
    return uuid.uuid4().hex[:16]
