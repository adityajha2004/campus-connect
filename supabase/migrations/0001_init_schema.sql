-- ============================================================================
-- CampusConnect PostgreSQL / Supabase Migration 0001: Core Schema
-- Authoritative relational schema using UUID PKs, UTC timestamps,
-- integer paise for all currency amounts, and integer basis points (10000=100%).
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";
-- Enable PostGIS when available for synthetic proximity benchmarking
DO $$
BEGIN
  CREATE EXTENSION IF NOT EXISTS "postgis";
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'PostGIS extension not available; falling back to Haversine SQL/app distance.';
END $$;

-- ============================================================================
-- 9.1 USER & INSTITUTION ENTITIES
-- ============================================================================

CREATE TABLE IF NOT EXISTS colleges (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL UNIQUE,
  short_name TEXT NOT NULL UNIQUE,
  city TEXT NOT NULL,
  state TEXT NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  synthetic_zones JSONB NOT NULL DEFAULT '[]'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS college_domains (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  college_id UUID NOT NULL REFERENCES colleges(id) ON DELETE CASCADE,
  domain TEXT NOT NULL UNIQUE,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profiles (
  id UUID PRIMARY KEY, -- Matches auth.users(id) in Supabase Auth
  email TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL CHECK (char_length(display_name) BETWEEN 2 AND 80),
  college_id UUID NOT NULL REFERENCES colleges(id),
  department TEXT,
  graduation_year INT CHECK (graduation_year IS NULL OR graduation_year BETWEEN 2024 AND 2035),
  role TEXT NOT NULL DEFAULT 'STUDENT' CHECK (role IN ('STUDENT', 'ADMIN')),
  verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED'
    CHECK (verification_status IN ('UNVERIFIED', 'PENDING', 'VERIFIED', 'REJECTED', 'EXPIRED')),
  availability_status TEXT NOT NULL DEFAULT 'AVAILABLE'
    CHECK (availability_status IN ('AVAILABLE', 'BUSY', 'UNAVAILABLE', 'REMOTE_ONLY')),
  synthetic_zone_code TEXT,
  synthetic_lat DOUBLE PRECISION,
  synthetic_lng DOUBLE PRECISION,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  marketplace_restricted BOOLEAN NOT NULL DEFAULT FALSE,
  max_concurrent_commitments INT NOT NULL DEFAULT 2 CHECK (max_concurrent_commitments BETWEEN 1 AND 10),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS student_verifications (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  method TEXT NOT NULL CHECK (method IN ('INSTITUTIONAL_EMAIL', 'ADMIN_MANUAL', 'DEMO_SYNTHETIC')),
  status TEXT NOT NULL CHECK (status IN ('UNVERIFIED', 'PENDING', 'VERIFIED', 'REJECTED', 'EXPIRED')),
  institutional_email TEXT,
  reviewer_id UUID REFERENCES profiles(id),
  reason TEXT,
  expires_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_skills (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  skill TEXT NOT NULL CHECK (char_length(skill) BETWEEN 1 AND 40),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (user_id, skill)
);

CREATE TABLE IF NOT EXISTS user_preferences (
  user_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
  preferred_category_ids UUID[] NOT NULL DEFAULT '{}',
  preferred_service_modes TEXT[] NOT NULL DEFAULT ARRAY['REMOTE'],
  min_preferred_price_paise INT NOT NULL DEFAULT 2000 CHECK (min_preferred_price_paise >= 0),
  max_discovery_radius_km DOUBLE PRECISION NOT NULL DEFAULT 10.0 CHECK (max_discovery_radius_km > 0),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_availability (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  start_at TIMESTAMPTZ NOT NULL,
  end_at TIMESTAMPTZ NOT NULL,
  is_recurring BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (end_at > start_at)
);

CREATE TABLE IF NOT EXISTS user_presence (
  user_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
  is_opt_in BOOLEAN NOT NULL DEFAULT FALSE,
  last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  expires_at TIMESTAMPTZ NOT NULL DEFAULT NOW() + INTERVAL '2 minutes'
);

CREATE TABLE IF NOT EXISTS blocked_users (
  blocker_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  blocked_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (blocker_id, blocked_id),
  CHECK (blocker_id <> blocked_id)
);

-- ============================================================================
-- 9.2 MARKETPLACE ENTITIES
-- ============================================================================

CREATE TABLE IF NOT EXISTS categories (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL,
  supports_remote BOOLEAN NOT NULL DEFAULT TRUE,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS category_fields (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  category_id UUID NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  field_key TEXT NOT NULL,
  label TEXT NOT NULL,
  field_type TEXT NOT NULL CHECK (field_type IN ('TEXT', 'NUMBER', 'SELECT', 'BOOLEAN')),
  is_required BOOLEAN NOT NULL DEFAULT FALSE,
  options JSONB NOT NULL DEFAULT '[]'::jsonb,
  UNIQUE (category_id, field_key)
);

CREATE TABLE IF NOT EXISTS tasks (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  requester_id UUID NOT NULL REFERENCES profiles(id),
  category_id UUID NOT NULL REFERENCES categories(id),
  college_id UUID NOT NULL REFERENCES colleges(id),
  title TEXT NOT NULL CHECK (char_length(title) BETWEEN 5 AND 140),
  description TEXT NOT NULL CHECK (char_length(description) BETWEEN 10 AND 2000),
  initial_price_paise INT NOT NULL CHECK (initial_price_paise BETWEEN 2000 AND 5000000),
  current_price_paise INT NOT NULL CHECK (current_price_paise BETWEEN 2000 AND 5000000),
  currency TEXT NOT NULL DEFAULT 'INR' CHECK (currency = 'INR'),
  price_version INT NOT NULL DEFAULT 1 CHECK (price_version >= 1),
  preferred_start_at TIMESTAMPTZ NOT NULL,
  estimated_duration_minutes INT NOT NULL CHECK (estimated_duration_minutes BETWEEN 15 AND 480),
  completion_deadline_at TIMESTAMPTZ NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  service_mode TEXT NOT NULL DEFAULT 'REMOTE' CHECK (service_mode IN ('REMOTE', 'ON_CAMPUS_SYNTHETIC', 'HYBRID')),
  visibility_scope TEXT NOT NULL DEFAULT 'SAME_COLLEGE'
    CHECK (visibility_scope IN ('SAME_COLLEGE', 'SELECTED_COLLEGES', 'CITY_WIDE', 'ALL_SUPPORTED_COLLEGES')),
  synthetic_zone_code TEXT,
  synthetic_lat DOUBLE PRECISION,
  synthetic_lng DOUBLE PRECISION,
  category_fields JSONB NOT NULL DEFAULT '{}'::jsonb,
  status TEXT NOT NULL DEFAULT 'DRAFT'
    CHECK (status IN ('DRAFT', 'OPEN', 'RESERVED', 'BOOKED', 'COMPLETED', 'CANCELLED', 'EXPIRED')),
  version INT NOT NULL DEFAULT 1,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (current_price_paise >= initial_price_paise),
  CHECK (completion_deadline_at > preferred_start_at)
);

CREATE TABLE IF NOT EXISTS task_price_history (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  previous_price_paise INT NOT NULL CHECK (previous_price_paise > 0),
  new_price_paise INT NOT NULL CHECK (new_price_paise > previous_price_paise),
  revision_number INT NOT NULL CHECK (revision_number >= 2),
  author_id UUID NOT NULL REFERENCES profiles(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (task_id, revision_number)
);

CREATE TABLE IF NOT EXISTS task_visibility (
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  college_id UUID NOT NULL REFERENCES colleges(id) ON DELETE CASCADE,
  PRIMARY KEY (task_id, college_id)
);

CREATE TABLE IF NOT EXISTS task_required_skills (
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  skill TEXT NOT NULL,
  PRIMARY KEY (task_id, skill)
);

CREATE TABLE IF NOT EXISTS task_invitations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  requester_id UUID NOT NULL REFERENCES profiles(id),
  provider_id UUID NOT NULL REFERENCES profiles(id),
  status TEXT NOT NULL DEFAULT 'SENT' CHECK (status IN ('SENT', 'VIEWED', 'ACCEPTED', 'DECLINED', 'EXPIRED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (task_id, provider_id),
  CHECK (requester_id <> provider_id)
);

CREATE TABLE IF NOT EXISTS offers (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  provider_id UUID NOT NULL REFERENCES profiles(id),
  offered_price_paise INT NOT NULL CHECK (offered_price_paise > 0),
  price_version INT NOT NULL,
  status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'ACCEPTED', 'REJECTED', 'WITHDRAWN')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS financial_policy_versions (
  version TEXT PRIMARY KEY,
  provider_deposit_bps INT NOT NULL CHECK (provider_deposit_bps BETWEEN 0 AND 10000),
  requester_compensation_bps INT NOT NULL CHECK (requester_compensation_bps BETWEEN 0 AND 10000),
  success_commission_bps INT NOT NULL CHECK (success_commission_bps BETWEEN 0 AND 10000),
  rounding_rule TEXT NOT NULL DEFAULT 'HALF_UP_INTEGER_PAISE',
  is_active BOOLEAN NOT NULL DEFAULT FALSE,
  created_by UUID REFERENCES profiles(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS orders (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID NOT NULL REFERENCES tasks(id),
  requester_id UUID NOT NULL REFERENCES profiles(id),
  provider_id UUID NOT NULL REFERENCES profiles(id),
  category_id UUID NOT NULL REFERENCES categories(id),
  status TEXT NOT NULL DEFAULT 'RESERVED'
    CHECK (status IN (
      'RESERVED', 'AWAITING_COMMITMENTS', 'CONFIRMED', 'IN_PROGRESS',
      'COMPLETION_SUBMITTED', 'DISPUTED', 'COMPLETED', 'SETTLEMENT_PENDING',
      'SETTLED', 'CANCELLED', 'EXPIRED', 'REFUNDED'
    )),
  reservation_expires_at TIMESTAMPTZ NOT NULL,
  scheduled_start_at TIMESTAMPTZ NOT NULL,
  scheduled_end_at TIMESTAMPTZ NOT NULL,
  started_at TIMESTAMPTZ,
  completion_submitted_at TIMESTAMPTZ,
  completion_notes TEXT,
  completion_review_deadline_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  settled_at TIMESTAMPTZ,
  version INT NOT NULL DEFAULT 1,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (requester_id <> provider_id)
);

-- Enforce at most ONE active booking per single-provider task
CREATE UNIQUE INDEX IF NOT EXISTS uq_orders_one_active_per_task
  ON orders (task_id)
  WHERE status NOT IN ('CANCELLED', 'EXPIRED', 'REFUNDED');

CREATE TABLE IF NOT EXISTS order_terms_snapshots (
  order_id UUID PRIMARY KEY REFERENCES orders(id) ON DELETE CASCADE,
  accepted_price_paise INT NOT NULL CHECK (accepted_price_paise > 0),
  deposit_bps INT NOT NULL CHECK (deposit_bps BETWEEN 0 AND 10000),
  deposit_amount_paise INT NOT NULL CHECK (deposit_amount_paise >= 0),
  success_commission_bps INT NOT NULL CHECK (success_commission_bps BETWEEN 0 AND 10000),
  success_commission_paise INT NOT NULL CHECK (success_commission_paise >= 0),
  compensation_bps INT NOT NULL CHECK (compensation_bps BETWEEN 0 AND 10000),
  financial_policy_version TEXT NOT NULL REFERENCES financial_policy_versions(version),
  service_title TEXT NOT NULL,
  service_description TEXT NOT NULL,
  completion_deadline_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS order_status_history (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  from_status TEXT,
  to_status TEXT NOT NULL,
  actor_id UUID REFERENCES profiles(id),
  reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- 9.3 TRANSACTION & DOUBLE-ENTRY LEDGER ENTITIES (100% SIMULATED)
-- ============================================================================

CREATE TABLE IF NOT EXISTS simulated_accounts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  account_code TEXT NOT NULL UNIQUE,
  owner_user_id UUID REFERENCES profiles(id),
  order_id UUID REFERENCES orders(id),
  account_type TEXT NOT NULL CHECK (account_type IN (
    'USER_AVAILABLE', 'ORDER_SERVICE_ESCROW', 'ORDER_DEPOSIT_ESCROW',
    'ORDER_FEE_ESCROW', 'REQUESTER_COMPENSATION', 'PLATFORM_SUCCESS_FEE',
    'PLATFORM_DEFAULT_ALLOCATION', 'DEMO_FAUCET'
  )),
  is_simulated BOOLEAN NOT NULL DEFAULT TRUE CHECK (is_simulated = TRUE),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS simulated_account_balances (
  account_id UUID PRIMARY KEY REFERENCES simulated_accounts(id) ON DELETE CASCADE,
  balance_paise BIGINT NOT NULL DEFAULT 0,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  version INT NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
  key TEXT PRIMARY KEY,
  actor_id UUID REFERENCES profiles(id),
  operation TEXT NOT NULL,
  response_status INT NOT NULL,
  response_body JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS transaction_groups (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID REFERENCES orders(id),
  transaction_type TEXT NOT NULL,
  policy_version TEXT NOT NULL REFERENCES financial_policy_versions(version),
  idempotency_key TEXT UNIQUE,
  description TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ledger_entries (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  transaction_group_id UUID NOT NULL REFERENCES transaction_groups(id),
  order_id UUID REFERENCES orders(id),
  account_id UUID NOT NULL REFERENCES simulated_accounts(id),
  entry_type TEXT NOT NULL CHECK (entry_type IN ('DEBIT', 'CREDIT')),
  amount_paise BIGINT NOT NULL CHECK (amount_paise > 0),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS payments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL UNIQUE REFERENCES orders(id),
  payer_id UUID NOT NULL REFERENCES profiles(id),
  amount_paise INT NOT NULL CHECK (amount_paise > 0),
  fee_paise INT NOT NULL DEFAULT 0 CHECK (fee_paise >= 0),
  status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'CONFIRMED', 'FAILED', 'RELEASED', 'REFUNDED')),
  transaction_group_id UUID REFERENCES transaction_groups(id),
  confirmed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS security_deposits (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL UNIQUE REFERENCES orders(id),
  provider_id UUID NOT NULL REFERENCES profiles(id),
  amount_paise INT NOT NULL CHECK (amount_paise >= 0),
  deposit_bps INT NOT NULL CHECK (deposit_bps BETWEEN 0 AND 10000),
  status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN (
    'NOT_REQUIRED', 'PENDING', 'CONFIRMED', 'HELD_IN_SIMULATION',
    'RETURN_PENDING', 'RETURNED', 'FORFEITURE_PENDING', 'FORFEITED',
    'DISPUTED', 'RELEASED'
  )),
  transaction_group_id UUID REFERENCES transaction_groups(id),
  confirmed_at TIMESTAMPTZ,
  resolved_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS settlements (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL UNIQUE REFERENCES orders(id),
  outcome TEXT NOT NULL CHECK (outcome IN (
    'SUCCESSFUL_COMPLETION', 'PROVIDER_DEFAULT', 'NO_FAULT_CANCELLATION',
    'REQUESTER_CANCELLATION', 'RESERVATION_EXPIRED'
  )),
  provider_service_earnings_paise INT NOT NULL DEFAULT 0 CHECK (provider_service_earnings_paise >= 0),
  provider_deposit_returned_paise INT NOT NULL DEFAULT 0 CHECK (provider_deposit_returned_paise >= 0),
  requester_refund_paise INT NOT NULL DEFAULT 0 CHECK (requester_refund_paise >= 0),
  requester_compensation_paise INT NOT NULL DEFAULT 0 CHECK (requester_compensation_paise >= 0),
  platform_success_allocation_paise INT NOT NULL DEFAULT 0 CHECK (platform_success_allocation_paise >= 0),
  platform_default_allocation_paise INT NOT NULL DEFAULT 0 CHECK (platform_default_allocation_paise >= 0),
  transaction_group_id UUID NOT NULL REFERENCES transaction_groups(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS refunds (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL REFERENCES orders(id),
  recipient_id UUID NOT NULL REFERENCES profiles(id),
  amount_paise INT NOT NULL CHECK (amount_paise > 0),
  reason TEXT NOT NULL,
  transaction_group_id UUID NOT NULL REFERENCES transaction_groups(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- 9.4 REPUTATION ENTITIES
-- ============================================================================

CREATE TABLE IF NOT EXISTS reviews (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL REFERENCES orders(id),
  reviewer_id UUID NOT NULL REFERENCES profiles(id),
  reviewed_user_id UUID NOT NULL REFERENCES profiles(id),
  category_id UUID NOT NULL REFERENCES categories(id),
  rating INT NOT NULL CHECK (rating BETWEEN 1 AND 5),
  comment TEXT,
  moderation_status TEXT NOT NULL DEFAULT 'PUBLISHED' CHECK (moderation_status IN ('PUBLISHED', 'FLAGGED', 'HIDDEN')),
  is_revealed BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (order_id, reviewer_id),
  CHECK (reviewer_id <> reviewed_user_id)
);

CREATE TABLE IF NOT EXISTS provider_category_statistics (
  provider_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  category_id UUID NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  avg_rating DOUBLE PRECISION NOT NULL DEFAULT 0,
  bayesian_rating DOUBLE PRECISION NOT NULL DEFAULT 4.2,
  review_count INT NOT NULL DEFAULT 0,
  completed_order_count INT NOT NULL DEFAULT 0,
  confirmed_default_count INT NOT NULL DEFAULT 0,
  dispute_count INT NOT NULL DEFAULT 0,
  completion_reliability DOUBLE PRECISION NOT NULL DEFAULT 0.8,
  response_reliability DOUBLE PRECISION NOT NULL DEFAULT 0.8,
  last_service_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (provider_id, category_id)
);

CREATE TABLE IF NOT EXISTS provider_reputation_statistics (
  provider_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
  overall_avg_rating DOUBLE PRECISION NOT NULL DEFAULT 0,
  overall_review_count INT NOT NULL DEFAULT 0,
  total_completed_orders INT NOT NULL DEFAULT 0,
  total_confirmed_defaults INT NOT NULL DEFAULT 0,
  overall_reliability DOUBLE PRECISION NOT NULL DEFAULT 0.8,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- 9.5 COMMUNICATION, DISPUTES & OPERATIONAL ENTITIES
-- ============================================================================

CREATE TABLE IF NOT EXISTS conversations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL UNIQUE REFERENCES orders(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS conversation_members (
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  last_read_at TIMESTAMPTZ,
  PRIMARY KEY (conversation_id, user_id)
);

CREATE TABLE IF NOT EXISTS messages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  sender_id UUID NOT NULL REFERENCES profiles(id),
  client_message_id TEXT NOT NULL,
  body TEXT NOT NULL CHECK (char_length(body) BETWEEN 1 AND 2000),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (conversation_id, sender_id, client_message_id)
);

CREATE TABLE IF NOT EXISTS notifications (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  event_type TEXT NOT NULL,
  dedupe_key TEXT,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  is_read BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (user_id, dedupe_key)
);

CREATE TABLE IF NOT EXISTS notification_preferences (
  user_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
  in_app_enabled BOOLEAN NOT NULL DEFAULT TRUE,
  push_enabled BOOLEAN NOT NULL DEFAULT FALSE,
  muted_event_types TEXT[] NOT NULL DEFAULT '{}',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS disputes (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL UNIQUE REFERENCES orders(id),
  opened_by UUID NOT NULL REFERENCES profiles(id),
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN (
    'OPEN', 'UNDER_REVIEW', 'AWAITING_INFORMATION',
    'RESOLVED_PROVIDER_DEFAULT', 'RESOLVED_SUCCESS', 'RESOLVED_NO_FAULT', 'CLOSED'
  )),
  reason TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dispute_evidence (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  dispute_id UUID NOT NULL REFERENCES disputes(id) ON DELETE CASCADE,
  submitted_by UUID NOT NULL REFERENCES profiles(id),
  summary TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dispute_resolutions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  dispute_id UUID NOT NULL UNIQUE REFERENCES disputes(id) ON DELETE CASCADE,
  admin_id UUID NOT NULL REFERENCES profiles(id),
  outcome TEXT NOT NULL CHECK (outcome IN ('RESOLVED_PROVIDER_DEFAULT', 'RESOLVED_SUCCESS', 'RESOLVED_NO_FAULT')),
  resolution_reason TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reports (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  reporter_id UUID NOT NULL REFERENCES profiles(id),
  target_type TEXT NOT NULL CHECK (target_type IN ('USER', 'TASK', 'REVIEW', 'MESSAGE')),
  target_id UUID NOT NULL,
  reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'REVIEWED', 'DISMISSED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  actor_id UUID REFERENCES profiles(id),
  action TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS event_outbox (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  event_type TEXT NOT NULL,
  aggregate_type TEXT NOT NULL,
  aggregate_id UUID NOT NULL,
  payload JSONB NOT NULL,
  published_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
