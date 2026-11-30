# CampusConnect — V3.0 Remediation Plan

1. **Architectural Consolidation:** Retire the duplicate NestJS backend from `apps/api` (preserving history in Git) and consolidate all backend business logic into a modular **FastAPI + Pydantic** monolith under `apps/api/app/`. Keep `scripts/local_runtime/server.py` as a thin launcher shim importing `apps/api/app/main.py`.
2. **P0 Authentication & Invitation Enforcement:**
   - Add `demo_invitations` and `revoked_tokens` tables.
   - Require valid, non-expired, non-exhausted invitation codes on registration in `DEMO_MODE`.
   - Implement refresh tokens (`POST /api/v1/auth/refresh`), logout revocation (`POST /api/v1/auth/logout`), password reset request/confirm, disabled/restricted account enforcement (`is_active=1 AND marketplace_restricted=0`), and Supabase Auth JWT verification support.
   - Add admin invitation issuance (`POST /api/v1/admin/invitations`) and verification decision (`POST /api/v1/admin/verifications/{user_id}/decision`) endpoints.
3. **Database, RLS & Migration Hardening:**
   - Add migration `0004_v3_auth_invitations_and_rls_hardening.sql` with `demo_invitations`, `revoked_tokens`, trigger/column guards preventing client updates to privileged profile columns, and explicit Supabase vs standalone PostgreSQL guidance.
   - Remove duplicate `/docker-entrypoint-initdb.d` auto-mount from `docker-compose.yml` and add a local-only safety guard to `scripts/db-reset.sh`.
4. **Complete Marketplace Engine & Visibility Security:**
   - Enforce task visibility scope (`SAME_COLLEGE`, `SELECTED_COLLEGES`, `CITY_WIDE`, `ALL_SUPPORTED_COLLEGES`) and blocked-user checks on `GET /api/v1/tasks/{task_id}` and `POST /api/v1/tasks/{task_id}/accept`.
   - Implement `PATCH /api/v1/tasks/{task_id}` (pre-acceptance only), `POST /api/v1/tasks/{task_id}/cancel`, category-specific required field validation, and `apps/api/app/workers/expiry.py` for expiring overdue reservations and releasing single-sided commitments cleanly via double-entry ledger.
5. **Mobile & Admin Completion:** Add registration, task detail/price increase/recommendations, order financial summary/dispute/review screens in `apps/mobile`, and verification/invitation/dispute management in `apps/admin`.
6. **Regression Testing & Verification:** Execute all 11 P0 auth tests, task visibility tests, edit/cancel/expiry tests, 25-thread concurrency tests, 1,200-case property financial tests, 7-scenario E2E demo, and 10K-user benchmarks.
