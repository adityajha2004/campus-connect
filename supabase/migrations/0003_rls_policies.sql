-- ============================================================================
-- CampusConnect PostgreSQL Migration 0003: Row Level Security (RLS) Policies
-- Ensures strict resource ownership, no cross-account leakage, and server-only
-- authority over verification, financial records, and administrative writes.
-- Compatible with both Supabase (auth schema) and standalone PostgreSQL (0005).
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

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
    DROP POLICY IF EXISTS profiles_select_authenticated ON profiles;
    CREATE POLICY profiles_select_authenticated ON profiles
      FOR SELECT USING (auth.role() = 'authenticated');

    DROP POLICY IF EXISTS profiles_update_self ON profiles;
    CREATE POLICY profiles_update_self ON profiles
      FOR UPDATE USING (auth.uid() = id);

    DROP POLICY IF EXISTS tasks_select_policy ON tasks;
    CREATE POLICY tasks_select_policy ON tasks
      FOR SELECT USING (requester_id = auth.uid() OR status = 'OPEN');

    DROP POLICY IF EXISTS orders_select_participants ON orders;
    CREATE POLICY orders_select_participants ON orders
      FOR SELECT USING (requester_id = auth.uid() OR provider_id = auth.uid());

    DROP POLICY IF EXISTS conversations_select_member ON conversations;
    CREATE POLICY conversations_select_member ON conversations
      FOR SELECT USING (
        EXISTS (
          SELECT 1 FROM conversation_members cm
          WHERE cm.conversation_id = conversations.id AND cm.user_id = auth.uid()
        )
      );

    DROP POLICY IF EXISTS messages_select_member ON messages;
    CREATE POLICY messages_select_member ON messages
      FOR SELECT USING (
        EXISTS (
          SELECT 1 FROM conversation_members cm
          WHERE cm.conversation_id = messages.conversation_id AND cm.user_id = auth.uid()
        )
      );

    DROP POLICY IF EXISTS messages_insert_member ON messages;
    CREATE POLICY messages_insert_member ON messages
      FOR INSERT WITH CHECK (
        sender_id = auth.uid() AND
        EXISTS (
          SELECT 1 FROM conversation_members cm
          WHERE cm.conversation_id = messages.conversation_id AND cm.user_id = auth.uid()
        )
      );

    DROP POLICY IF EXISTS notifications_select_self ON notifications;
    CREATE POLICY notifications_select_self ON notifications
      FOR SELECT USING (user_id = auth.uid());

    DROP POLICY IF EXISTS notifications_update_self ON notifications;
    CREATE POLICY notifications_update_self ON notifications
      FOR UPDATE USING (user_id = auth.uid());

    DROP POLICY IF EXISTS payments_select_participant ON payments;
    CREATE POLICY payments_select_participant ON payments
      FOR SELECT USING (
        payer_id = auth.uid() OR
        EXISTS (SELECT 1 FROM orders o WHERE o.id = payments.order_id AND o.provider_id = auth.uid())
      );

    DROP POLICY IF EXISTS deposits_select_participant ON security_deposits;
    CREATE POLICY deposits_select_participant ON security_deposits
      FOR SELECT USING (
        provider_id = auth.uid() OR
        EXISTS (SELECT 1 FROM orders o WHERE o.id = security_deposits.order_id AND o.requester_id = auth.uid())
      );

    DROP POLICY IF EXISTS disputes_select_participant ON disputes;
    CREATE POLICY disputes_select_participant ON disputes
      FOR SELECT USING (
        EXISTS (
          SELECT 1 FROM orders o
          WHERE o.id = disputes.order_id AND (o.requester_id = auth.uid() OR o.provider_id = auth.uid())
        )
      );
  END IF;
END $$;
