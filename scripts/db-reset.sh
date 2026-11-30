#!/usr/bin/env bash
set -euo pipefail
: "${DATABASE_URL:=postgresql://postgres:postgres@localhost:54322/postgres}"

if [[ "$DATABASE_URL" != *"localhost"* && "$DATABASE_URL" != *"127.0.0.1"* && "$DATABASE_URL" != *"@postgres:"* ]]; then
  echo "ERROR: Refusing to run db-reset.sh against a non-local DATABASE_URL."
  exit 1
fi

python3 scripts/db_cli.py reset
