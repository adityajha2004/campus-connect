#!/usr/bin/env python3
"""
Thin launcher shim for backward compatibility with `python3 scripts/local_runtime/server.py`.
All authoritative backend business logic lives in `apps/api/app/`.
"""
import os
import sys

API_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../apps/api"))
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from app.main import app  # noqa: E402, F401
from app.database import db as _db  # noqa: E402
from app.core.security import create_jwt, hash_password, iso_now  # noqa: E402, F401

# Re-export DB_PATH / init_db / get_conn helpers for existing test imports
DB_PATH = _db.DB_PATH


def init_db(db_path=None):
    if db_path:
        _db.DB_PATH = db_path
    return _db.init_db(db_path or _db.DB_PATH)


def get_conn(db_path=None):
    return _db.get_conn(db_path or _db.DB_PATH)


if __name__ == "__main__":
    import uvicorn
    _db.init_db()
    uvicorn.run(app, host=os.getenv("API_HOST", "0.0.0.0"), port=int(os.getenv("API_PORT", "4000")))
