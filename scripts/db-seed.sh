#!/usr/bin/env bash
set -euo pipefail
: "${DATABASE_URL:=postgresql://postgres:postgres@localhost:54322/postgres}"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f supabase/seed.sql
echo "Seed data applied successfully."
