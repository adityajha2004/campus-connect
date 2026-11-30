# AGENTS.md — Engineering Rules for CampusConnect

1. **Single Authoritative Backend:** All backend business logic lives in `apps/api/app/` (Python + FastAPI modular monolith). Do not reintroduce a second backend framework.
2. **Server-Authoritative State:** Verification status, roles, task ownership, accepted price snapshots, security deposits, settlements, refunds, and reputation metrics are strictly server-controlled.
3. **Simulated Finances Only:** All currency values use integer paise and integer basis points (10,000 = 100%) with `HALF_UP_INTEGER_PAISE` rounding. Never use floats for settlement math.
4. **Demo Guardrails:** `DEMO_MODE=true` and `ALLOW_SYNTHETIC_VERIFICATION=true` must never be enabled when `APP_ENV=production`. Demonstration registration requires an active, non-exhausted invitation code.
5. **Testing Before Claiming Done:** Run `pnpm test`, `pnpm test:e2e`, and `pnpm benchmark` after backend or algorithm changes. Never fabricate test or deployment results.
