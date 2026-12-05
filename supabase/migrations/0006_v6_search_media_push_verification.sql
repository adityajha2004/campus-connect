-- ============================================================================
-- CampusConnect PostgreSQL Migration 0006:
-- Full-text task search, task photos & profile avatars, Expo push delivery,
-- institutional-email verification codes, and Supabase Data API lockdown.
-- Idempotent: safe to re-run on a database that already has parts applied.
-- ============================================================================

-- 1. Trigram extension (optional; improves fuzzy ILIKE search when available)
DO $$
BEGIN
  CREATE EXTENSION IF NOT EXISTS "pg_trgm";
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'pg_trgm extension not available; trigram indexes skipped.';
END $$;

-- 2. Weighted full-text search vector on tasks (title > description)
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS search_vector tsvector
  GENERATED ALWAYS AS (
    setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
    setweight(to_tsvector('simple', coalesce(description, '')), 'B')
  ) STORED;

CREATE INDEX IF NOT EXISTS idx_tasks_search_vector ON tasks USING GIN (search_vector);

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
    EXECUTE 'CREATE INDEX IF NOT EXISTS idx_tasks_title_trgm ON tasks USING GIN (title gin_trgm_ops) WHERE status = ''OPEN''';
  END IF;
END $$;

-- Feed ordering helpers for SQL-side sorts
CREATE INDEX IF NOT EXISTS idx_tasks_open_created ON tasks (created_at DESC, id DESC) WHERE status = 'OPEN';
CREATE INDEX IF NOT EXISTS idx_tasks_open_start ON tasks (preferred_start_at ASC) WHERE status = 'OPEN';

-- 3. Profile media & bio
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS avatar_url TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS bio TEXT CHECK (bio IS NULL OR char_length(bio) <= 280);

-- 4. Task photos (stored in Supabase Storage or local disk; URL is public, path is authoritative)
CREATE TABLE IF NOT EXISTS task_attachments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  uploader_id UUID NOT NULL REFERENCES profiles(id),
  storage_path TEXT NOT NULL UNIQUE,
  public_url TEXT NOT NULL,
  content_type TEXT NOT NULL CHECK (content_type IN ('image/jpeg', 'image/png', 'image/webp')),
  size_bytes INT NOT NULL CHECK (size_bytes > 0),
  position INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_task_attachments_task ON task_attachments (task_id, position, created_at);

-- 5. Expo push tokens (one row per device token)
CREATE TABLE IF NOT EXISTS push_tokens (
  token TEXT PRIMARY KEY CHECK (char_length(token) BETWEEN 10 AND 256),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  platform TEXT NOT NULL DEFAULT 'unknown' CHECK (platform IN ('ios', 'android', 'web', 'unknown')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_push_tokens_user ON push_tokens (user_id);

-- Push delivery state on persistent notifications (worker-driven, at-least-once)
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS push_status TEXT NOT NULL DEFAULT 'SKIPPED'
  CHECK (push_status IN ('PENDING', 'SENT', 'FAILED', 'SKIPPED'));
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS push_attempts INT NOT NULL DEFAULT 0;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS push_last_error TEXT;
CREATE INDEX IF NOT EXISTS idx_notifications_push_pending
  ON notifications (created_at ASC) WHERE push_status = 'PENDING';

-- Default new users into push once they register a device (opt-out via preferences)
ALTER TABLE notification_preferences ALTER COLUMN push_enabled SET DEFAULT TRUE;

-- 6. Institutional email verification one-time codes (SHA-256 hashed)
CREATE TABLE IF NOT EXISTS email_verification_codes (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  institutional_email TEXT NOT NULL,
  code_hash TEXT NOT NULL,
  attempts INT NOT NULL DEFAULT 0,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_email_verif_user ON email_verification_codes (user_id, created_at DESC);

-- 7. Housekeeping indexes
CREATE INDEX IF NOT EXISTS idx_event_outbox_published_created
  ON event_outbox (created_at) WHERE status = 'PUBLISHED';
CREATE INDEX IF NOT EXISTS idx_idempotency_created ON idempotency_keys (created_at);
CREATE INDEX IF NOT EXISTS idx_orders_review_deadline
  ON orders (completion_review_deadline_at) WHERE status = 'COMPLETION_SUBMITTED';

-- 8. RLS on remaining tables (deny-by-default for any non-owner role)
ALTER TABLE colleges ENABLE ROW LEVEL SECURITY;
ALTER TABLE college_domains ENABLE ROW LEVEL SECURITY;
ALTER TABLE categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE category_fields ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_required_skills ENABLE ROW LEVEL SECURITY;
ALTER TABLE offers ENABLE ROW LEVEL SECURITY;
ALTER TABLE financial_policy_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE provider_category_statistics ENABLE ROW LEVEL SECURITY;
ALTER TABLE provider_reputation_statistics ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_attachments ENABLE ROW LEVEL SECURITY;
ALTER TABLE push_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE email_verification_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS cc_catalog_colleges_read ON colleges;
CREATE POLICY cc_catalog_colleges_read ON colleges FOR SELECT USING (app_actor_role() = 'authenticated');
DROP POLICY IF EXISTS cc_catalog_categories_read ON categories;
CREATE POLICY cc_catalog_categories_read ON categories FOR SELECT USING (app_actor_role() = 'authenticated');
DROP POLICY IF EXISTS cc_catalog_category_fields_read ON category_fields;
CREATE POLICY cc_catalog_category_fields_read ON category_fields FOR SELECT USING (app_actor_role() = 'authenticated');
DROP POLICY IF EXISTS cc_task_attachments_read ON task_attachments;
CREATE POLICY cc_task_attachments_read ON task_attachments FOR SELECT USING (app_actor_role() = 'authenticated');

-- 9. Supabase Data API lockdown.
-- CampusConnect never talks to PostgREST: every read/write goes through the FastAPI
-- backend (which connects as the table owner). Supabase grants the `anon` and
-- `authenticated` roles broad default privileges on `public`, which would expose
-- catalog and policy tables through the anon key. Revoke them explicitly.
DO $$
DECLARE
  r TEXT;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', r);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', r);
      EXECUTE format('REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM %I', r);
      EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', r);
      EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I', r);
      EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM %I', r);
    END IF;
  END LOOP;
END $$;
