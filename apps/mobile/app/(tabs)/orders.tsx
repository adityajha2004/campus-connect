import React, { useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { router } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

const TERMINAL_ORDER_STATUSES = new Set(['SETTLED', 'REFUNDED', 'CANCELLED', 'EXPIRED']);

export default function OrdersScreen() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const [tab, setTab] = useState<'active' | 'history'>('active');
  const [notesByOrder, setNotesByOrder] = useState<Record<string, string>>({});
  const [feedback, setFeedback] = useState<string | null>(null);

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['orders'],
    queryFn: () => apiFetch<{ items: any[] }>('/orders'),
  });

  const action = useMutation({
    mutationFn: ({ url, body }: { url: string; body?: any }) =>
      apiFetch(url, { method: 'POST', body: JSON.stringify(body || {}) }),
    onSuccess: (_res, vars) => {
      setFeedback('Order updated.');
      if (vars.url.endsWith('/complete')) {
        setFeedback('Completion submitted! Waiting for requester confirmation.');
      }
      qc.invalidateQueries({ queryKey: ['orders'] });
      qc.invalidateQueries({ queryKey: ['balance'] });
      qc.invalidateQueries({ queryKey: ['transactions'] });
      qc.invalidateQueries({ queryKey: ['conversations'] });
      qc.invalidateQueries({ queryKey: ['me'] });
    },
    onError: (e: Error) => setFeedback(`Error: ${e.message}`),
  });

  if (isLoading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color={THEME_TOKENS.colors.primary} />
      </View>
    );
  }
  if (error) {
    return (
      <View style={styles.center}>
        <Text style={styles.err}>{(error as Error).message}</Text>
        <Pressable style={styles.btn} onPress={() => refetch()}>
          <Text style={styles.btnText}>Retry</Text>
        </Pressable>
      </View>
    );
  }

  const items = (data?.items || []).filter((o) =>
    tab === 'active' ? !TERMINAL_ORDER_STATUSES.has(o.status) : TERMINAL_ORDER_STATUSES.has(o.status),
  );

  return (
    <View style={styles.container}>
      <View style={styles.tabRow}>
        {(['active', 'history'] as const).map((t) => (
          <Pressable key={t} onPress={() => setTab(t)} style={[styles.chip, tab === t && styles.chipActive]}>
            <Text style={[styles.chipText, tab === t && { color: '#fff' }]}>
              {t === 'active' ? 'Active Orders' : 'Order History'}
            </Text>
          </Pressable>
        ))}
        <Pressable onPress={() => refetch()} style={styles.refreshBtn}>
          <Text style={styles.refreshText}>Refresh</Text>
        </Pressable>
      </View>

      {feedback && <Text style={styles.feedback}>{feedback}</Text>}

      <FlatList
        data={items}
        keyExtractor={(item) => item.id}
        ListEmptyComponent={<Text style={styles.empty}>No {tab} orders right now.</Text>}
        renderItem={({ item }) => {
          const isRequester = item.requesterId === user?.id;
          const noteDraft = notesByOrder[item.id] || '';
          return (
            <View style={styles.card}>
              <View style={styles.rowBetween}>
                <Text style={styles.title}>{item.serviceTitle}</Text>
                <Pressable onPress={() => router.push(`/orders/${item.id}`)}>
                  <Text style={styles.link}>Details →</Text>
                </Pressable>
              </View>
              <Text style={styles.meta}>
                Status: {item.status} • Role: {isRequester ? 'Requester' : 'Provider'}
              </Text>
              <Text style={styles.meta}>
                Price: {formatPaiseToInr(item.acceptedPricePaise || 0)} • Deposit: {formatPaiseToInr(item.depositAmountPaise || 0)} (Sim) • Pay: {item.paymentStatus} • Dep: {item.depositStatus}
              </Text>

              {item.status === 'IN_PROGRESS' && !isRequester && (
                <TextInput
                  testID={`completion-notes-${item.id}`}
                  style={styles.input}
                  value={noteDraft}
                  onChangeText={(txt) => setNotesByOrder((prev) => ({ ...prev, [item.id]: txt }))}
                  placeholder="Enter actual completion notes (required)..."
                />
              )}

              <View style={styles.actions}>
                {item.status === 'AWAITING_COMMITMENTS' && isRequester && item.paymentStatus === 'PENDING' && (
                  <Pressable
                    testID={`confirm-payment-${item.id}`}
                    style={[styles.btn, action.isPending && { opacity: 0.6 }]}
                    disabled={action.isPending}
                    onPress={() =>
                      action.mutate({
                        url: `/orders/${item.id}/simulate-payment`,
                        body: { idempotencyKey: `pay-${item.id}`, acceptedTerms: true },
                      })
                    }
                  >
                    <Text style={styles.btnText}>Accept Terms &amp; Commit Payment</Text>
                  </Pressable>
                )}

                {item.status === 'AWAITING_COMMITMENTS' && !isRequester && item.depositStatus === 'PENDING' && (
                  <Pressable
                    testID={`confirm-deposit-${item.id}`}
                    style={[styles.btn, action.isPending && { opacity: 0.6 }]}
                    disabled={action.isPending}
                    onPress={() =>
                      action.mutate({
                        url: `/orders/${item.id}/simulate-deposit`,
                        body: { idempotencyKey: `dep-${item.id}`, acceptedTerms: true },
                      })
                    }
                  >
                    <Text style={styles.btnText}>Accept Terms &amp; Commit Deposit</Text>
                  </Pressable>
                )}

                {item.status === 'CONFIRMED' && !isRequester && (
                  <Pressable
                    testID={`start-order-${item.id}`}
                    style={styles.btn}
                    disabled={action.isPending}
                    onPress={() => action.mutate({ url: `/orders/${item.id}/start` })}
                  >
                    <Text style={styles.btnText}>Start Service</Text>
                  </Pressable>
                )}

                {item.status === 'IN_PROGRESS' && !isRequester && (
                  <Pressable
                    testID={`submit-complete-${item.id}`}
                    style={[styles.btn, noteDraft.trim().length < 3 && { opacity: 0.5 }]}
                    disabled={action.isPending || noteDraft.trim().length < 3}
                    onPress={() =>
                      action.mutate({
                        url: `/orders/${item.id}/complete`,
                        body: { completionNotes: noteDraft.trim() },
                      })
                    }
                  >
                    <Text style={styles.btnText}>Submit Completion</Text>
                  </Pressable>
                )}

                {item.status === 'COMPLETION_SUBMITTED' && isRequester && (
                  <Pressable
                    testID={`confirm-settle-${item.id}`}
                    style={[styles.btn, { backgroundColor: THEME_TOKENS.colors.success }]}
                    disabled={action.isPending}
                    onPress={() =>
                      action.mutate({
                        url: `/orders/${item.id}/confirm`,
                        body: { idempotencyKey: `confirm-${item.id}` },
                      })
                    }
                  >
                    <Text style={styles.btnText}>Confirm &amp; Settle</Text>
                  </Pressable>
                )}

                <Pressable style={styles.outlineBtn} onPress={() => router.push(`/orders/${item.id}`)}>
                  <Text style={styles.outlineBtnText}>Summary / Actions</Text>
                </Pressable>
              </View>
            </View>
          );
        }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 12 },
  center: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 20 },
  tabRow: { flexDirection: 'row', gap: 8, marginBottom: 10, alignItems: 'center' },
  chip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 999, backgroundColor: THEME_TOKENS.colors.surfaceMuted },
  chipActive: { backgroundColor: THEME_TOKENS.colors.primary },
  chipText: { fontSize: 12, fontWeight: '600', color: THEME_TOKENS.colors.textPrimary },
  refreshBtn: { marginLeft: 'auto', paddingHorizontal: 10, paddingVertical: 6, borderRadius: 8, borderWidth: 1, borderColor: THEME_TOKENS.colors.border, backgroundColor: '#fff' },
  refreshText: { fontSize: 11, fontWeight: '700', color: THEME_TOKENS.colors.primary },
  card: { backgroundColor: '#fff', borderRadius: 12, padding: 14, marginBottom: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 },
  title: { fontSize: 16, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary, flex: 1 },
  link: { fontSize: 12, fontWeight: '700', color: THEME_TOKENS.colors.primary },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textSecondary, marginBottom: 4 },
  input: { backgroundColor: '#F8FAFC', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 8, padding: 9, marginTop: 6 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 8 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 8 },
  btnText: { color: '#fff', fontSize: 12, fontWeight: '700' },
  outlineBtn: { borderWidth: 1, borderColor: THEME_TOKENS.colors.primary, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 8 },
  outlineBtnText: { color: THEME_TOKENS.colors.primary, fontSize: 12, fontWeight: '700' },
  empty: { textAlign: 'center', marginTop: 40, color: THEME_TOKENS.colors.textMuted },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 12 },
  feedback: { fontSize: 12, fontWeight: '600', color: THEME_TOKENS.colors.primaryDark, marginBottom: 8 },
});
