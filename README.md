# CampusConnect — Cross-Platform Student-to-Student Service Marketplace

**CampusConnect** (v6) is a verified, college-oriented student-to-student service marketplace featuring requester-controlled dynamic pricing, dual-sided simulated security deposits, an immutable integer-paise double-entry ledger, 5-stage deterministic bidirectional matching, category-specific Bayesian reputation, transactional-outbox realtime event delivery, and an administrative console.

> **Simulation Notice:** All balances, payments, security deposits, and settlements are **100% simulated** (non-withdrawable, non-redeemable). No real money is moved and no payment credentials are collected.

---

## What's new in v6

- **Search, filters & sorting:** weighted full-text search (title, description, category, skills) with relevance ranking; multi-category, budget, service-mode and start-time filters; 8 sort orders computed in SQL; facet counts; infinite scroll.
- **Image uploads:** profile avatars and up to 4 photos per request, validated by magic bytes and stored in Supabase Storage (or on local disk in development).
- **Push notifications:** Expo push for bookings, messages, payments and reviews, delivered by the worker with batching, retries and dead-token pruning.
- **Real student verification:** a 6-digit code sent to the student's college email domain, plus emailed password resets (Resend or SMTP).
- **Redesigned mobile app:** a design system with dark mode, icons, skeleton loaders, empty and error states, optimistic chat, order timeline and guided next steps.
- **Redesigned admin console:** sidebar layout, dark mode, transparent session refresh and college email-domain management.
- **Deployment-ready:** non-root Docker image honouring `$PORT`, Render blueprint, Vercel config, EAS profiles, an embedded-worker mode for single-service hosting, and fail-closed production guards. See **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**.
- **Audit:** [docs/AUDIT_V6.md](docs/AUDIT_V6.md) lists every defect found and fixed.

## Repository Structure

```text
campus-connect/
├── apps/
│   ├── mobile/          # Expo + React Native + Expo Router + TanStack Query
│   ├── api/             # Python 3.12 + FastAPI Modular Monolith REST API
│   │   └── app/
│   │       ├── routers/     # auth, tasks, orders, messaging, matching, admin, ...
│   │       ├── services/    # ledger, settlements, reputation, matching, events, ...
│   │       ├── core/        # security, idempotency, state machines, logging
│   │       ├── database/    # psycopg3 ConnectionPool, migrations
│   │       └── workers/     # outbox, expiry
│   └── admin/           # Next.js 14 Administration & Dispute Console
├── packages/
│   ├── config/          # Branding, theme tokens, weights, policies
│   ├── shared-types/    # Shared TypeScript domain interfaces
│   └── validation/      # Shared Zod validation schemas
├── supabase/
│   ├── migrations/      # 0001..0005 PostgreSQL migration chain
│   ├── seed.sql         # 3 fictional colleges, 14 categories, financial policy v1
│   └── config.toml      # Supabase CLI local configuration
├── scripts/             # db-migrate, db-seed, db-reset, local_runtime server
├── tests/               # unit, integration, concurrency, security, financial, realtime, e2e
├── docker-compose.yml   # PostgreSQL/PostGIS + API local stack
├── .github/workflows/   # Automated CI pipeline
├── .env.example         # Complete environment configuration template
└── EXECUTION_STATUS.md  # Component-by-component verification status
```

---

## Quick Start

### Prerequisites

- **Python** 3.11+ with `psycopg[binary]`, `fastapi`, `uvicorn`, `pyjwt`, `bcrypt`
- **Node.js** >= 18.18 with `pnpm` 9.x
- **Docker Desktop** (for Supabase local PostgreSQL) or a remote PostgreSQL 15+ instance

### Local Development

```bash
cp .env.example .env

# 1. Install the locked workspace and Python dependencies
pnpm bootstrap

# 2. Start the local PostgreSQL container (port :54322)
pnpm infra:db

# 3. Apply migrations and seed data
pnpm db:migrate
pnpm db:seed

# 4. Start the FastAPI backend and worker in separate terminals
pnpm dev:api
pnpm dev:worker
# API: http://0.0.0.0:4000/api/v1  |  Swagger: http://localhost:4000/docs

# 5. Run ALL automated test suites
pnpm test                 # unit + integration + concurrency + security + financial + realtime

# 6. Start mobile and admin
pnpm dev:mobile           # Expo on :8081
pnpm dev:admin            # Next.js admin on :3000
```

---

## Test Suites

| Suite | Command | Tests | What it covers |
|---|---|---|---|
| Unit | `pnpm test:unit` | 11 | Integer-paise rounding, settlement scenarios, Bayesian reputation, matching, state machines |
| Integration | `pnpm test:integration` | 9 | Marketplace lifecycle, visibility, admin ops, plus v6: search/filters/pagination, uploads, push delivery, email verification & reset, auto-confirm, cancellation rules, input hardening |
| Concurrency | `pnpm test:concurrency` | 4 | 25-thread atomic acceptance, price-vs-acceptance races, `FOR UPDATE SKIP LOCKED` |
| Security | `pnpm test:security` | 2 | Refresh-token family rotation, reuse detection, secure reset, RLS privilege checks |
| Financial | `pnpm test:financial` | 2 | Property-based transaction conservation, partial commitments, zero-deposit handling |
| Realtime | `pnpm test:realtime` | 1 | Outbox rollback suppression, SSE ticket auth, recipient isolation, catchup replay |
| E2E | `pnpm test:e2e` | 10 | 10-scenario two-user full demonstration workflow |
| Benchmark | `pnpm benchmark` | — | p50/p95/p99 for feed, search, sorts, recommendations at 100 / 1k / 10k users |

---

## Two-Device Founder Testing

### Local Wi-Fi (Two Phones via Expo Go)
1. Find your LAN IP (e.g., `192.168.1.50`). **Never** use `localhost` for physical phones.
2. Set `EXPO_PUBLIC_API_URL=http://192.168.1.50:4000/api/v1` in `apps/mobile/.env`.
3. Start the API on `0.0.0.0:4000`.
4. Start Expo (`pnpm dev:mobile`) and scan the QR code from **two separate devices**.
5. Register with invite code `FOUNDERS-2026`, complete demo verification (₹5,000 simulated balance), and walk through the full marketplace flow.

### Hosted Deployment
Follow **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**: Supabase (database and storage), Render (API), Vercel (admin) and Expo EAS (mobile), with a go-live checklist.

---

## Architecture Highlights

- **Backend:** Python 3.12 + FastAPI modular monolith (single authoritative backend in `apps/api/app/`)
- **Database:** PostgreSQL 15 via `psycopg3` ConnectionPool — zero SQLite fallbacks
- **Finances:** Integer paise, integer basis points (10,000 = 100%), `HALF_UP_INTEGER_PAISE` rounding
- **Auth:** JWT access + refresh tokens with family rotation and reuse detection; PBKDF2-SHA256 (200k iterations) password hashing; constant-time login
- **Realtime:** Transactional outbox → PostgreSQL `LISTEN/NOTIFY` → SSE with short-lived (60s) single-use tickets
- **Concurrency:** `FOR UPDATE SKIP LOCKED` for atomic task acceptance and outbox processing
- **Matching:** 5-stage deterministic scoring (category, skill, proximity, availability, reputation)

---

## Default Demo Credentials

- **Admin:** `admin@campusconnect.demo` / `AdminDemo123!` (demo mode only; blocked when `APP_ENV=production`)
- **Invite Code:** `FOUNDERS-2026` (pre-seeded, limited uses)
