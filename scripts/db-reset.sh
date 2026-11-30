#!/usr/bin/env bash
set -euo pipefail
: "${DATABASE_URL:=postgresql://postgres:postgres@localhost:54322/postgres}"

# Safety guard: refuse to reset any non-local database
if [[ "$DATABASE_URL" != *"localhost"* && "$DATABASE_URL" != *"127.0.0.1"* && "$DATABASE_URL" != *"@postgres:"* ]]; then
  echo "ERROR: Refusing to run db-reset.sh against a non-local DATABASE_URL."
  exit 1
fi

psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
bash scripts/db-migrate.sh
bash scripts/db-seed.sh
echo "Local database reset complete."
