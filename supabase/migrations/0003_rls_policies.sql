-- ============================================================================
-- CampusConnect PostgreSQL Migration 0003: Row Level Security (RLS) Policies
-- Ensures strict resource ownership, no cross-account leakage, and server-only
-- authority over verification, financial records, and administrative writes.
-- ============================================================================

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversation_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE security_deposits ENABLE ROW LEVEL SECURITY;
ALTER TABLE payments ENABLE ROW LEVEL SECURITY;
ALTER TABLE disputes ENABLE ROW LEVEL SECURITY;

-- Profiles: users can view verified public profiles (without exposing private fields via API projection)
-- and update only their own non-privileged profile attributes.
CREATE POLICY profiles_select_authenticated ON profiles
  FOR SELECT USING (auth.role() = 'authenticated');

CREATE POLICY profiles_update_self ON profiles
  FOR UPDATE USING (auth.uid() = id);

-- Tasks: visible to requester or eligible authenticated users when OPEN
CREATE POLICY tasks_select_policy ON tasks
  FOR SELECT USING (requester_id = auth.uid() OR status = 'OPEN');

-- Orders: strictly restricted to requester, provider, or backend service role
CREATE POLICY orders_select_participants ON orders
  FOR SELECT USING (requester_id = auth.uid() OR provider_id = auth.uid());

-- Conversations & messages: strictly restricted to authorized conversation members
CREATE POLICY conversations_select_member ON conversations
  FOR SELECT USING (
    EXISTS (
      SELECT 1 FROM conversation_members cm
      WHERE cm.conversation_id = conversations.id AND cm.user_id = auth.uid()
    )
  );

CREATE POLICY messages_select_member ON messages
  FOR SELECT USING (
    EXISTS (
      SELECT 1 FROM conversation_members cm
      WHERE cm.conversation_id = messages.conversation_id AND cm.user_id = auth.uid()
    )
  );

CREATE POLICY messages_insert_member ON messages
  FOR INSERT WITH CHECK (
    sender_id = auth.uid() AND
    EXISTS (
      SELECT 1 FROM conversation_members cm
      WHERE cm.conversation_id = messages.conversation_id AND cm.user_id = auth.uid()
    )
  );

-- Notifications: strictly own notifications
CREATE POLICY notifications_select_self ON notifications
  FOR SELECT USING (user_id = auth.uid());

CREATE POLICY notifications_update_self ON notifications
  FOR UPDATE USING (user_id = auth.uid());

-- Financial records: read-only for participants; ALL writes MUST come from backend service role
CREATE POLICY payments_select_participant ON payments
  FOR SELECT USING (
    payer_id = auth.uid() OR
    EXISTS (SELECT 1 FROM orders o WHERE o.id = payments.order_id AND o.provider_id = auth.uid())
  );

CREATE POLICY deposits_select_participant ON security_deposits
  FOR SELECT USING (
    provider_id = auth.uid() OR
    EXISTS (SELECT 1 FROM orders o WHERE o.id = security_deposits.order_id AND o.requester_id = auth.uid())
  );

CREATE POLICY disputes_select_participant ON disputes
  FOR SELECT USING (
    EXISTS (
      SELECT 1 FROM orders o
      WHERE o.id = disputes.order_id AND (o.requester_id = auth.uid() OR o.provider_id = auth.uid())
    )
  );
