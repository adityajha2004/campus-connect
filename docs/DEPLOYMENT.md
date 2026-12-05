# Deploying CampusConnect (Supabase + Render + Vercel + Expo EAS)

| Piece | Where | Cost to start |
|---|---|---|
| PostgreSQL + image storage | **Supabase** | Free |
| FastAPI API (+ embedded worker) | **Render** (Docker web service) | Free (sleeps when idle) |
| Admin console (Next.js) | **Vercel** | Free |
| Mobile app (Android/iOS) | **Expo EAS Build** | Free tier |
| Transactional email | **Resend** (or any SMTP) | Free tier |

Allow about 45 minutes the first time. Do the steps in order: each one produces a value the next one needs.

---

## 1. Supabase: database and storage

1. Create a project at <https://supabase.com> and pick the region closest to your users (for example Mumbai, `ap-south-1`).
2. **Database URL:** go to *Project Settings → Database → Connection string → URI*, then:
   - Use the **Session pooler** string (port **5432**), *not* the transaction pooler (6543). The API uses PostgreSQL `LISTEN/NOTIFY` for realtime, and the transaction pooler doesn't support it.
   - Append `?sslmode=require`. The result looks like `postgresql://postgres.<ref>:<password>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require`.
3. **Storage bucket:** go to *Storage → New bucket*, name it `campusconnect-public`, and set it to **Public** (avatars and task photos are public images; uploads only go through the API).
4. **Keys:** under *Project Settings → API*, copy the **Project URL** and the **service_role** key. The service_role key is a backend-only secret: never put it in the mobile app or the admin console.
5. **Data API:** nothing to do. Migration `0006` revokes every privilege from the `anon` and `authenticated` roles, so the anon key can't read or write tables through PostgREST. For extra safety you can also turn off *Settings → API → Data API*.

You don't need to run migrations by hand. The API applies `supabase/migrations/*.sql` and `seed.sql` on startup, guarded by an advisory lock.

## 2. Email (Resend)

1. Create an account at <https://resend.com>, verify a sending domain (or use their test domain while trying things out), and create an API key.
2. Choose a sender, for example `CampusConnect <no-reply@yourdomain.com>`.

If you'd rather use SMTP (Gmail app password, Brevo, Mailgun, SES): set `EMAIL_PROVIDER=smtp` plus `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME` and `SMTP_PASSWORD`.
With `APP_ENV=production`, the API refuses to start if `EMAIL_PROVIDER=log`, because password resets and student verification codes would otherwise be silently dropped.

## 3. Render: the API

1. Push this repository to GitHub (it's already there).
2. In Render choose **New → Blueprint** and select the repo. Render reads `render.yaml` and creates `campusconnect-api`.
3. Fill in the prompted secrets:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Session-pooler URI from step 1.2 |
| `SUPABASE_URL` | `https://<ref>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | service_role key |
| `RESEND_API_KEY` / `EMAIL_FROM` | from step 2 |
| `CORS_ORIGINS` | Your admin URL(s), comma-separated, **https only**, e.g. `https://campusconnect-admin.vercel.app` |
| `PUBLIC_API_BASE_URL` | `https://campusconnect-api.onrender.com` (your Render URL) |
| `DEMO_ADMIN_EMAIL` | The email for your first administrator |
| `DEMO_ADMIN_PASSWORD` | A strong, unique password (defaults are rejected) |
| `EXPO_PUSH_ACCESS_TOKEN` | Optional; leave empty unless you enabled Expo push security |

`JWT_SECRET` is generated automatically. **Never rotate it casually**: rotating it signs everyone out.

4. Deploy. When `https://<your-api>/api/v1/health/ready` returns `{"status":"ready", ...}`, the deploy has succeeded.

**Plans:**
- **Free:** the service sleeps after 15 minutes idle, so the first request after that takes about 30 seconds. `RUN_EMBEDDED_WORKER=true` runs reservation expiry, auto-confirmation, push delivery and cleanup inside the API process, so a single free service is enough.
- **Paid (recommended for real users):** set `RUN_EMBEDDED_WORKER=false` and uncomment the `worker` service in `render.yaml` (`python -m app.workers.runner`). Any number of API and worker instances can run at once, because every job claims rows with `FOR UPDATE SKIP LOCKED`.

> In production, the startup guards refuse to boot if `DEMO_MODE`/`ALLOW_SYNTHETIC_VERIFICATION` are on, if `CORS_ORIGINS` contains `http://` or `*`, if a template secret or default admin password is used, if storage is misconfigured, or if email can't be delivered.

## 4. Vercel: the admin console

1. **New Project → Import** the repo.
2. **Root Directory:** `apps/admin`. Vercel detects Next.js; `apps/admin/vercel.json` installs the pnpm workspace from the repo root.
3. **Environment variable:** `NEXT_PUBLIC_API_URL=https://<your-api>.onrender.com/api/v1`.
4. Deploy, then add the resulting `https://….vercel.app` URL to `CORS_ORIGINS` on Render and redeploy the API.
5. Sign in with `DEMO_ADMIN_EMAIL` / `DEMO_ADMIN_PASSWORD`. Open **Invitations** and create codes for your first students. Registration in hosted environments always requires an invitation code.

## 5. Expo EAS: the mobile app

```bash
npm i -g eas-cli
cd apps/mobile
eas login
eas init                       # writes your projectId into app.json → extra.eas.projectId (required for push)
```

1. Edit `apps/mobile/eas.json` and set `EXPO_PUBLIC_API_URL` in the `preview` and `production` profiles to your Render URL plus `/api/v1`.
2. Change the bundle identifiers in `app.json` (`com.campusconnect.app`) to ones you own.
3. **Android APK to share with testers:** `eas build --profile preview --platform android`.
4. **Store builds:** `eas build --profile production --platform all`, then `eas submit`.
5. **Push notifications:**
   - *Android:* upload FCM V1 credentials when `eas credentials` asks (create a Firebase project, then Service account key).
   - *iOS:* EAS creates the APNs key for you.
   - The app registers its Expo push token after sign-in, and the worker delivers notifications.

The web build (`pnpm --filter @campus-connect/mobile build`) produces a static site in `apps/mobile/dist` that you can also host on Vercel or Netlify. If you do, add its URL to `CORS_ORIGINS`.

## 6. Go-live checklist

- [ ] `/api/v1/health/ready` returns `ready` and `latestMigration` is the newest file in `supabase/migrations`
- [ ] Admin login works and you have created invitation codes
- [ ] Register on a phone; the verification email arrives and the code verifies you
- [ ] The password-reset email arrives
- [ ] Post a request with a photo; it appears in Supabase Storage → `campusconnect-public/tasks/...`
- [ ] A second account accepts, both commit, chat opens and push notifications arrive
- [ ] Admin → Overview shows **Ledger Balanced: YES**
- [ ] Add your real colleges and their email domains in Admin → Colleges, and deactivate the three fictional seed colleges. Institutional-email verification is refused for colleges without a domain.

## 7. Operations

- **Logs:** structured JSON on stdout (Render → Logs). Every response carries an `X-Request-ID` you can search for.
- **Backups:** Supabase takes daily backups on paid plans. Before risky changes, run `pg_dump "$DATABASE_URL" > backup.sql`.
- **Schema changes:** add a new `supabase/migrations/000N_*.sql`. Never edit one that's already applied (the API logs a checksum-drift warning if you do).
- **Scaling:** raise `DB_POOL_MAX_SIZE` carefully. Supabase free allows roughly 60 pooled connections across all instances.
- **Rate limits:** set with `RATE_LIMIT_AUTH_PER_MIN` and `RATE_LIMIT_API_PER_MIN`; counted per instance, per client IP.
