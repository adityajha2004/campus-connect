#!/usr/bin/env python3
"""Cross-platform database management CLI for CampusConnect PostgreSQL."""
from __future__ import annotations

import argparse
import os
import sys

API_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../apps/api"))
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from app.database.db import probe_database  # noqa: E402
from app.database.migrations import (  # noqa: E402
    apply_migrations,
    reset_local_database,
    seed_database,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="CampusConnect PostgreSQL Migration & Seed Tool")
    parser.add_argument("action", choices=["migrate", "seed", "reset", "status"])
    args = parser.parse_args()

    if args.action == "migrate":
        applied = apply_migrations()
        print(f"Applied migrations: {applied if applied else 'none (up to date)'}")
    elif args.action == "seed":
        seed_database()
        print("Seed data applied successfully.")
    elif args.action == "reset":
        applied = reset_local_database()
        print(f"Local database reset complete. Applied migrations: {applied}")
    elif args.action == "status":
        print(probe_database())


if __name__ == "__main__":
    main()
