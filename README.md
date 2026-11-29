# CampusConnect — Cross-Platform Student-to-Student Service Marketplace MVP

**CampusConnect** is a verified, college-oriented student-to-student service marketplace featuring requester-controlled dynamic pricing, dual-sided simulated security deposits, an immutable integer-paise double-entry ledger, 5-stage deterministic bidirectional matching, category-specific Bayesian reputation, realtime private messaging, and an administrative console.

> **Simulation Notice:** All balances, payments, security deposits, and settlements in this MVP are **100% simulated** (non-withdrawable, non-redeemable). No real money is moved and no payment credentials are collected.

---

## Repository Structure

```text
campus-connect/
├── apps/
│   ├── mobile/          # Expo + React Native + Expo Router + TanStack Query (Android / iOS / Web)
│   ├── api/             # NestJS + TypeScript Modular Monolith REST API + Swagger
│   └── admin/           # Next.js + TypeScript Administration & Dispute Console
├── packages/
│   ├── config/          # Centralized branding, theme tokens, weights, policies, & ESM engines
│   ├── shared-types/    # Shared TypeScript domain interfaces
│   └── validation/      # Shared Zod validation schemas
├── supabase/
│   ├── migrations/      # 0001_init_schema.sql, 0002_indexes.sql, 0003_rls_policies.sql
│   ├── seed.sql         # 3 fictional colleges, 14 approved categories, policy v1
│   └── config.toml      # Supabase CLI local configuration
├── scripts/
│   ├── local_runtime/   # Zero-external-infra FastAPI + SQLite WAL executable server
│   └── db-{migrate,seed,reset}.sh
├── tests/               # unit/, integration/, concurrency/, security/, e2e/, performance/
├── docs/                # Measured benchmark_results.json
├── docker-compose.yml   # PostgreSQL/PostGIS + NestJS API local stack
├── .github/workflows/   # Automated CI pipeline
├── .env.example         # Complete environment configuration template
└── EXECUTION_STATUS.md  # Transparent component-by-component verification status
```

---

## Quick Start

### Option A: Zero-Infra Local Runtime (Fastest — runs immediately on any machine with Python 3.11 + Node 18)

```bash
cp .env.example .env

# 1. Start the live persistent REST API + Swagger (/docs) + Realtime SSE
python3 scripts/local_runtime/server.py
# API listens on http://0.0.0.0:4000/api/v1  |  Swagger UI: http://localhost:4000/docs

# 2. Run ALL automated test suites (unit, integration, concurrency, security, 7-scenario E2E)
pnpm test
pnpm test:e2e

# 3. Run performance benchmarks (100 / 1,000 / 10,000 synthetic users)
pnpm benchmark
```

### Option B: Full TypeScript / PostgreSQL / Expo / Next.js Stack

**Prerequisites:** Node.js >= 18.18, `pnpm` 9.x, Docker Desktop (or Supabase CLI), and Expo Go on your phone.

```bash
cp .env.example .env
pnpm install
pnpm infra:up          # Starts PostGIS PostgreSQL + NestJS API container
pnpm db:migrate        # Applies 0001_init_schema.sql, 0002_indexes.sql, 0003_rls_policies.sql
pnpm db:seed           # Seeds 3 demo colleges, 14 categories, and financial policy v1
pnpm dev               # Starts NestJS API (:4000), Admin Portal (:3000), and Expo Mobile (:8081)
```

---

## Two-Device Founder Testing (LAN & Hosted)

### Local Wi-Fi (Two Phones via Expo Go)
1. Find your computer's LAN IP (e.g., `192.168.1.50`). **Never** use `localhost` for physical phones.
2. Set `EXPO_PUBLIC_API_URL=http://192.168.1.50:4000/api/v1` in `apps/mobile/.env`.
3. Start the API on `0.0.0.0:4000` (`pnpm dev:local-runtime` or `pnpm dev:api`).
4. Start Expo (`pnpm dev:mobile`) and scan the QR code from **two separate devices** using Expo Go.
5. Founder A and Founder B register independent accounts with invite code `FOUNDERS-2026`, tap **Complete Demo Verification** in the Profile tab (starting with ₹5,000 simulated balance each), and walk through publishing, discovering, increasing price, accepting, confirming simulated payment & 10% security deposit, chatting, completing, settling, and reviewing.

### Hosted Private Demonstration
1. Provision a free Supabase project and apply `supabase/migrations/*.sql` + `supabase/seed.sql`.
2. Deploy `apps/api/Dockerfile` to any Docker-compatible host (Render, Fly.io, Railway) over HTTPS with `DEMO_MODE=true`, `ALLOW_SYNTHETIC_VERIFICATION=true`, and `SIMULATED_PAYMENTS_ONLY=true`.
3. Deploy `apps/admin` to Vercel with `NEXT_PUBLIC_API_URL=https://<your-api>/api/v1`.
4. Build preview binaries via Expo EAS: `cd apps/mobile && eas build --profile preview --platform android`.

---

## Pushing to Your GitHub Repository

```bash
git remote add origin https://github.com/adityajha2004/campus-connect.git
git push -u origin main
```

---

## Troubleshooting & Known Limitations
- **Offline Build Sandbox:** Because the build VM had outbound internet disabled, `pnpm install`, `docker compose up`, and `eas build` could not download remote packages inside the sandbox. All algorithms, REST API endpoints, atomic concurrency controls, double-entry ledger invariants, 7-scenario two-user E2E flows, and 10K-user benchmarks were executed and verified live via Node.js v18 and the included FastAPI + SQLite WAL runtime (`scripts/local_runtime/server.py`).
- **Default Demo Admin Account:** `admin@campusconnect.demo` / `AdminDemo123!` (demo mode only; strictly blocked when `APP_ENV=production`).
