# CampusConnect — Requirements Traceability Matrix (V3.0)

| Requirement | Implementation Path | Verification Test |
|---|---|---|
| Single Authoritative FastAPI Monolith | `apps/api/app/main.py` + domain routers (`auth`, `tasks`, `orders`, `matching`, `admin`, `workers`) | `tests/integration/`, `tests/e2e/two_user_demo.py` |
| Mandatory Demo Invitation Enforcement | `apps/api/app/routers/auth.py` (`demo_invitations` table) | `tests/security/test_security.py` (missing/invalid/reused/expired invite) |
| Password Verification, Refresh, Logout & Disabled Account Guard | `apps/api/app/core/security.py`, `apps/api/app/routers/auth.py` | `tests/security/test_security.py` (all 11 P0 auth regression tests) |
| Student Verification & Admin Decision | `apps/api/app/routers/users.py`, `apps/api/app/routers/admin.py` | `tests/integration/test_api_workflow.py` |
| Task Visibility Scope & Blocked-User Enforcement | `apps/api/app/routers/tasks.py` (`assert_task_visible`) | `tests/security/test_security.py` |
| Pre-Acceptance Edit, Cancel & Category Field Validation | `apps/api/app/routers/tasks.py` (`PATCH`, `POST /cancel`) | `tests/integration/test_api_workflow.py` |
| Reservation & Task Expiration Worker | `apps/api/app/workers/expiry.py` | `tests/integration/test_api_workflow.py` |
| Dynamic Pricing & Stale Version Rejection | `apps/api/app/routers/tasks.py` | `tests/e2e/two_user_demo.py` (Scenario 2) |
| 5-Stage Bidirectional Matching & Bayesian Reputation | `apps/api/app/routers/matching.py`, `packages/config/src/engines.mjs` | `tests/unit/engines.test.mjs`, `tests/e2e/two_user_demo.py` (Scenario 6) |
| Atomic Acceptance & Dual-Sided Security Deposits | `apps/api/app/routers/tasks.py`, `apps/api/app/routers/orders.py` | `tests/concurrency/test_concurrency.py` (25 parallel accepts) |
| Double-Entry Ledger & Conservation Invariant | `apps/api/app/services/ledger.py`, `packages/config/src/engines.mjs` | `tests/unit/engines.test.mjs` (1,200 randomized cases) |
| Hardened PostgreSQL Migrations & RLS | `supabase/migrations/0001..0004.sql` | Static SQL review + PostgreSQL deployment guide |
| Mobile Auth, Marketplace, Orders, Inbox, Profile | `apps/mobile/app/*` | Static review + API contract parity |
| Admin Metrics, Invites, Verifications & Disputes | `apps/admin/app/page.tsx` | Live API endpoints verified via tests |
