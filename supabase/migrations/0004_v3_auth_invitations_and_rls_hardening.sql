-- ============================================================================
-- CampusConnect PostgreSQL / Supabase Migration 0004:
-- V3.0 Authentication, Mandatory Demo Invitations, Token Revocation &
-- Narrowed Column-Protected RLS Policies
-- ============================================================================

CREATE TABLE IF NOT EXISTS demo_invitations (
  code TEXT PRIMARY KEY,
  max_uses INT NOT NULL DEFAULT 1 CHECK (max_uses >= 1),
  used_count INT NOT NULL DEFAULT 0 CHECK (used_count >= 0 AND used_count <= max_uses),
  expires_at TIMESTAMPTZ NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_by UUID REFERENCES profiles(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS revoked_tokens (
  jti TEXT PRIMARY KEY,
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  expires_at TIMESTAMPTZ NOT NULL,
  revoked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_revoked_tokens_expires ON revoked_tokens (expires_at);

-- Prevent non-service-role clients from modifying privileged profile columns
-- even if they own the row (remediates broad V2.0 profiles_update_self policy).
CREATE OR REPLACE FUNCTION prevent_privileged_profile_mutation()
RETURNS TRIGGER AS $$
BEGIN
  IF current_setting('role', true) = 'authenticated' THEN
    IF NEW.role IS DISTINCT FROM OLD.role
       OR NEW.verification_status IS DISTINCT FROM OLD.verification_status
       OR NEW.is_active IS DISTINCT FROM OLD.is_active
       OR NEW.marketplace_restricted IS DISTINCT FROM OLD.marketplace_restricted THEN
      RAISE EXCEPTION 'Privileged profile attributes are strictly server-controlled';
    END IF;
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_prevent_privileged_profile_mutation ON profiles;
CREATE TRIGGER trg_prevent_privileged_profile_mutation
  BEFORE UPDATE ON profiles
  FOR EACH ROW
  EXECUTE FUNCTION prevent_privileged_profile_mutation();

-- Public-safe profile view that NEVER exposes private email addresses
CREATE OR REPLACE VIEW public_student_profiles AS
SELECT
  id,
  display_name,
  college_id,
  department,
  graduation_year,
  verification_status,
  availability_status,
  synthetic_zone_code,
  created_at
FROM profiles
WHERE is_active = TRUE AND marketplace_restricted = FALSE;

-- Harden task visibility policy (Supabase environments only)
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
    DROP POLICY IF EXISTS tasks_select_policy ON tasks;
    CREATE POLICY tasks_select_scoped ON tasks
      FOR SELECT USING (
        requester_id = auth.uid()
        OR (
          status = 'OPEN'
          AND expires_at > NOW()
          AND NOT EXISTS (
            SELECT 1 FROM blocked_users b
            WHERE (b.blocker_id = auth.uid() AND b.blocked_id = tasks.requester_id)
               OR (b.blocker_id = tasks.requester_id AND b.blocked_id = auth.uid())
          )
          AND (
            visibility_scope = 'ALL_SUPPORTED_COLLEGES'
            OR (visibility_scope = 'SAME_COLLEGE' AND college_id = (SELECT college_id FROM profiles WHERE id = auth.uid()))
            OR (visibility_scope = 'CITY_WIDE' AND (SELECT city FROM colleges WHERE id = tasks.college_id) = (SELECT c.city FROM profiles p JOIN colleges c ON c.id = p.college_id WHERE p.id = auth.uid()))
            OR (visibility_scope = 'SELECTED_COLLEGES' AND EXISTS (SELECT 1 FROM task_visibility tv WHERE tv.task_id = tasks.id AND tv.college_id = (SELECT college_id FROM profiles WHERE id = auth.uid())))
          )
        )
      );
  END IF;
END $$;
