# CampusConnect v6 — Full Codebase Audit & Remediation

**Date:** 2026-12-05 · **Baseline:** `0c4cbde` · Scope: every file in `apps/api`, `apps/mobile`, `apps/admin`, `packages/*`, `supabase/*`, `scripts/*`, `tests/*` and CI.

## Correctness bugs (fixed)

| # | Area | Defect | Impact | Fix |
|---|---|---|---|---|
| 1 | Order state machine | `IN_PROGRESS → REFUNDED` was missing, so **cancelling an in-progress order always failed** with "Illegal transition" | Stuck orders | Transition added; JS mirror synced; a unit test now fails on JS/Python drift |
| 2 | Cancellation policy | Either party could cancel a started job "no fault": the provider walked away free, or the requester got a full refund after work began | Abuse vector | Started jobs: provider may withdraw (counts as a provider default, deposit forfeited) or either side opens a dispute |
| 3 | Completion review | If the requester never responded, the provider's earnings were frozen forever (reminders only) | Unpaid providers | Reminder at the deadline, auto-confirmation after a configurable grace period (24h); disputes take precedence |
| 4 | API errors | Malformed UUIDs in paths and bad `PATCH /users/me` payloads returned **500** | Noisy errors, poor client UX | `DataError` → 400 and pydantic `ValidationError` → 422 handlers |
| 5 | Verification | A verified user could resubmit and **downgrade themselves** to PENDING; the institutional-email method accepted any address with no proof | Integrity | Already-verified users are rejected; real emailed one-time code tied to the college's domains |
| 6 | Password reset | Reset tokens were generated but **never delivered** outside tests | Broken feature in production | Resend/SMTP delivery; production refuses to boot without an email provider |
| 7 | Notifications | "Confirm ₹0 deposit" sent when the deposit was 0; rupee amounts rounded through float `:.0f` | Confusing UX | Only sent when the deposit is > 0; integer-paise `format_inr` |
| 8 | Eligibility | `BUSY` providers could still accept requests (only `UNAVAILABLE` was blocked) although recommendations excluded them | Inconsistent | `BUSY` blocks new bookings everywhere |
| 9 | Matching | Price/newest sorts only ordered the 500 newest candidates, so results were wrong beyond 500 tasks; `MATCH_*` env weights were documented but ignored; the `lastId` cursor restarted at page 1 if an item disappeared | Wrong results | SQL-side ordering, weights loaded from settings, verified offset cursors |
| 10 | Benchmark | `pnpm benchmark` crashed (still targeted the removed SQLite runtime) | AGENTS.md rule 5 unmet | Rewritten for PostgreSQL with set-based seeding at 10k users |
| 11 | Tests | Integration test hard-coded the latest migration name `0005_` | Brittle | Compares against the newest migration file |

## Security (fixed)

| # | Defect | Fix |
|---|---|---|
| S1 | Rate limiter keyed on the **left-most `X-Forwarded-For`**, so any client could spoof it and bypass limits | `TRUSTED_PROXY_HOPS`: only proxy-appended entries are trusted |
| S2 | JWT failures echoed decoder internals (`Authentication failed: <exception>`) | Generic `invalid token` / `token expired` |
| S3 | Login response time revealed whether an email exists | Constant-time verification against a dummy hash |
| S4 | **Supabase Data API exposure:** Supabase grants `anon`/`authenticated` broad table privileges; catalog and financial-policy tables had no RLS and were writable with the public anon key | Migration 0006 revokes all `anon`/`authenticated` privileges and enables RLS on every table |
| S5 | `/health/ready` leaked raw database errors | Detail shown only in dev/test |
| S6 | API and worker could apply migrations concurrently at boot | `pg_advisory_lock` around migrations and seed; checksum-drift warning |
| S7 | Admins could disable or restrict their own account | Blocked |
| S8 | Container ran as root on a fixed port; `/docs` exposed in production | Non-root user, `$PORT`, proxy headers, docs disabled in production, HSTS and Referrer-Policy |
| S9 | Rate-limiter buckets grew without bound | Periodic pruning |

## Consistency (fixed)

- API payloads mixed camelCase and snake_case duplicates (tasks, orders, conversations, settlements were snake-only). They are now **camelCase only**; shared TypeScript types mirror them exactly and are used by the app.
- Version was 3.0.0 (package.json, pyproject), 4.0.0 (API) and "V5" (docs) at once; there is now a single source, `app.__version__ = 6.0.0`.
- Client copies of state machines and prohibited keywords had drifted from the server; they are synced, and drift is caught by a test.
- `pyproject.toml` depended on a non-existent `httpx2` and omitted `python-dotenv`, which the code imports.
- The README claimed bcrypt; the code uses PBKDF2-SHA256.
- `.env.example` documented `JWT_EXPIRES_IN`, which nothing read; replaced with the real TTL variables.
- `@campus-connect/shared-types` and `@campus-connect/validation` were declared but never imported; both are now used by the mobile app.
- Routers hard-coded `/api/v1`; they now use the configurable `API_PREFIX`.

## Efficiency

- Task hydration went from 4 queries to 1, and the inbox's correlated subqueries became a `LATERAL` join.
- A GIN full-text index plus partial indexes for feed sorts, review deadlines and housekeeping.
- Housekeeping job prunes the published outbox, expired tokens, idempotency keys and presence rows.
- Mobile: native realtime polling now pauses in the background; React Query no longer retries 4xx errors.
- Measured p95 at 10,000 users / 5,000 open tasks: feed 48 ms, full-text search 49 ms, price sort 53 ms, provider recommendations 37 ms (`docs/benchmark_results.json`).

## Known limitations (not changed)

- All money remains **simulated** by design (AGENTS.md rule 3). Real payouts would need a payment provider and KYC.
- The rate limiter is in-memory per instance; use a shared store (e.g. Redis) if you run many API instances.
- Native realtime uses 5-second catch-up polling plus push; the web app uses SSE.
- Native device builds were not run in this environment (no simulators). The Expo web build was exercised end to end in headless Chrome against a live API.
