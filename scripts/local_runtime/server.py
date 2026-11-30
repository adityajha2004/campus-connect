#!/usr/bin/env python3
"""
Thin launcher shim for running the authoritative FastAPI + PostgreSQL monolith.
All backend business logic lives in `apps/api/app/`.
"""
import os
import sys

API_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../apps/api"))
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from app.core.security import create_jwt, hash_password, iso_now  # noqa: E402, F401
from app.database import db  # noqa: E402, F401
from app.database.migrations import init_db, reset_local_database  # noqa: E402, F401
from app.main import app  # noqa: E402, F401

if __name__ == "__main__":
    import uvicorn

    init_db()
    uvicorn.run(
        app,
        host=os.getenv("API_HOST", "0.0.0.0"),
        port=int(os.getenv("API_PORT", "4000")),
    )
