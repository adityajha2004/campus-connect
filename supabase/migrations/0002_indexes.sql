-- ============================================================================
-- CampusConnect PostgreSQL Migration 0002: Composite & Partial Indexes
-- Optimized for indexed candidate generation, feeds, reputation lookups,
-- order history, messaging, and ledger reconciliation.
-- ============================================================================

-- Profiles & provider candidate generation
CREATE INDEX IF NOT EXISTS idx_profiles_college_verified_avail
  ON profiles (college_id, verification_status, availability_status)
  WHERE is_active = TRUE AND marketplace_restricted = FALSE;

CREATE INDEX IF NOT EXISTS idx_profiles_synthetic_coords
  ON profiles (synthetic_lat, synthetic_lng)
  WHERE synthetic_lat IS NOT NULL AND synthetic_lng IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_user_skills_skill_user
  ON user_skills (skill, user_id);

CREATE INDEX IF NOT EXISTS idx_user_availability_user_window
  ON user_availability (user_id, start_at, end_at);

-- Marketplace feed & open tasks (partial index for hot OPEN status)
CREATE INDEX IF NOT EXISTS idx_tasks_open_feed
  ON tasks (category_id, visibility_scope, college_id, created_at DESC)
  WHERE status = 'OPEN';

CREATE INDEX IF NOT EXISTS idx_tasks_open_price
  ON tasks (current_price_paise DESC, created_at DESC)
  WHERE status = 'OPEN';

CREATE INDEX IF NOT EXISTS idx_tasks_open_expiry
  ON tasks (expires_at)
  WHERE status IN ('OPEN', 'RESERVED');

CREATE INDEX IF NOT EXISTS idx_tasks_requester_created
  ON tasks (requester_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_task_price_history_task
  ON task_price_history (task_id, revision_number DESC);

-- Reputation & category-specific ranking
CREATE INDEX IF NOT EXISTS idx_provider_cat_stats_ranking
  ON provider_category_statistics (category_id, bayesian_rating DESC, completed_order_count DESC);

CREATE INDEX IF NOT EXISTS idx_reviews_reviewed_cat
  ON reviews (reviewed_user_id, category_id, created_at DESC);

-- Orders & scheduling conflict checks
CREATE INDEX IF NOT EXISTS idx_orders_provider_active_window
  ON orders (provider_id, scheduled_start_at, scheduled_end_at)
  WHERE status IN ('RESERVED', 'AWAITING_COMMITMENTS', 'CONFIRMED', 'IN_PROGRESS', 'COMPLETION_SUBMITTED');

CREATE INDEX IF NOT EXISTS idx_orders_requester_created
  ON orders (requester_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_orders_provider_created
  ON orders (provider_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_orders_reservation_expiry
  ON orders (reservation_expires_at)
  WHERE status IN ('RESERVED', 'AWAITING_COMMITMENTS');

-- Financial ledger, payments & deposits
CREATE INDEX IF NOT EXISTS idx_ledger_entries_group
  ON ledger_entries (transaction_group_id);

CREATE INDEX IF NOT EXISTS idx_ledger_entries_account_created
  ON ledger_entries (account_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_ledger_entries_order
  ON ledger_entries (order_id)
  WHERE order_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_security_deposits_status
  ON security_deposits (status, updated_at DESC);

-- Messaging & notifications
CREATE INDEX IF NOT EXISTS idx_messages_conversation_created
  ON messages (conversation_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
  ON notifications (user_id, is_read, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_event_outbox_unpublished
  ON event_outbox (created_at ASC)
  WHERE published_at IS NULL;
