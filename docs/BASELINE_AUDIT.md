# CampusConnect — Baseline Audit (V3.0 Remediation)

- **Local Git HEAD at Audit Start:** `6d0f314` (`main`)
- **Upstream Public Repository:** `https://github.com/adityajha2004/campus-connect` (previously audited commit `552f7b4a4ed7379021b45c683d2e8ccb2bf61d57`; outbound network disabled in local sandbox, so remediation operates on the local repository synchronized with that baseline).
- **Available Sandbox Runtimes:** Linux x86_64 (2 vCPU, 7.8 GiB RAM), Python 3.11.2 (`fastapi`, `uvicorn`, `pydantic`, `sqlite3`), Node.js v18.20.4, Git 2.39.5.
- **Unavailable in Offline Sandbox:** `psql`/`postgres`, `docker`, `pnpm`, `supabase` CLI, `expo`/`eas` CLI, outbound internet.

## Confirmed Defects & Architectural Gaps Identified
1. **Duplicated Backend Architecture (P0):** Repository contained both an incomplete NestJS backend (`apps/api/src`) and a functional FastAPI runtime (`scripts/local_runtime/server.py`).
2. **Authentication & Invitation Bypass (P0):**
   - Retired NestJS login did not verify passwords; registration lacked Supabase Auth integration.
   - FastAPI demo registration skipped invitation enforcement when `inviteCode` was omitted (`if DEMO_MODE and req.inviteCode and ...`), lacked single/limited-use invitation exhaustion tracking, lacked refresh tokens/logout token revocation, and did not reject disabled/restricted accounts on every protected endpoint.
3. **Broad RLS & Standalone Docker Mismatch (P1):**
   - `0003_rls_policies.sql` had a broad `profiles_update_self` policy without column-level protection against self-escalating `role` or `verification_status`, and referenced Supabase `auth.uid()` while `docker-compose.yml` booted plain PostGIS without Supabase Auth.
   - `docker-compose.yml` mounted `supabase/migrations` into `/docker-entrypoint-initdb.d` while `scripts/db-migrate.sh` also applied them (risking double execution), and `scripts/db-reset.sh` lacked a non-local database safety guard.
4. **Task Visibility & Marketplace Gaps (P1):**
   - `GET /api/v1/tasks/{task_id}` returned any task by ID without enforcing `visibility_scope`, college eligibility, or blocked-user checks.
   - Missing `PATCH /api/v1/tasks/{task_id}` (pre-acceptance edit), `POST /api/v1/tasks/{task_id}/cancel` (pre-acceptance cancel), category-specific required field validation, and reservation/task expiration worker to release single-sided commitments.
5. **Missing Mobile & Admin Screens (P1):**
   - Mobile app lacked registration screen with college picker + invite code, task detail + dynamic price increase + recommended provider invitation UI, and order financial summary + dispute/review screens.
   - Admin portal lacked verification approval, invitation issuance, and dispute resolution controls.
