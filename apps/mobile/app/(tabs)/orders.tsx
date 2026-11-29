import React from 'react';
import { FlatList, Pressable, StyleSheet, Text, View } from 'react-native';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function OrdersScreen() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ['orders'],
    queryFn: () => apiFetch<{ items: any[] }>('/orders'),
  });

  const action = useMutation({
    mutationFn: ({ url, body }: { url: string; body?: any }) =>
      apiFetch(url, { method: 'POST', body: JSON.stringify(body || {}) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['orders'] });
      qc.invalidateQueries({ queryKey: ['balance'] });
    },
  });

  return (
    <View style={styles.container}>
      <FlatList
        data={data?.items || []}
        keyExtractor={(item) => item.id}
        ListEmptyComponent={<Text style={styles.empty}>No active or past orders yet.</Text>}
        renderItem={({ item }) => {
          const isRequester = item.requester_id === user?.id;
          return (
            <View style={styles.card}>
              <Text style={styles.title}>{item.service_title}</Text>
              <Text style={styles.meta}>Status: {item.status} • Role: {isRequester ? 'Requester' : 'Provider'}</Text>
              <Text style={styles.meta}>
                Price: {formatPaiseToInr(item.accepted_price_paise)} • Provider Deposit: {formatPaiseToInr(item.deposit_amount_paise)} (Simulated)
              </Text>
              <View style={styles.actions}>
                {item.status === 'AWAITING_COMMITMENTS' && isRequester && item.payment_status === 'PENDING' && (
                  <Pressable style={styles.btn} onPress={() => action.mutate({ url: `/orders/${item.id}/simulate-payment`, body: { idempotencyKey: `pay-${item.id}`, acceptedTerms: true } })}>
                    <Text style={styles.btnText}>Confirm Simulated Payment</Text>
                  </Pressable>
                )}
                {item.status === 'AWAITING_COMMITMENTS' && !isRequester && item.deposit_status === 'PENDING' && (
                  <Pressable style={styles.btn} onPress={() => action.mutate({ url: `/orders/${item.id}/simulate-deposit`, body: { idempotencyKey: `dep-${item.id}`, acceptedTerms: true } })}>
                    <Text style={styles.btnText}>Confirm Security Deposit</Text>
                  </Pressable>
                )}
                {item.status === 'CONFIRMED' && !isRequester && (
                  <Pressable style={styles.btn} onPress={() => action.mutate({ url: `/orders/${item.id}/start` })}>
                    <Text style={styles.btnText}>Start Service</Text>
                  </Pressable>
                )}
                {item.status === 'IN_PROGRESS' && !isRequester && (
                  <Pressable style={styles.btn} onPress={() => action.mutate({ url: `/orders/${item.id}/complete`, body: { completionNotes: 'Completed all requested deliverables.' } })}>
                    <Text style={styles.btnText}>Submit Completion</Text>
                  </Pressable>
                )}
                {item.status === 'COMPLETION_SUBMITTED' && isRequester && (
                  <Pressable style={styles.btn} onPress={() => action.mutate({ url: `/orders/${item.id}/confirm` })}>
                    <Text style={styles.btnText}>Confirm & Settle</Text>
                  </Pressable>
                )}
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
  card: { backgroundColor: '#fff', borderRadius: 12, padding: 14, marginBottom: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  title: { fontSize: 16, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary, marginBottom: 4 },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textSecondary, marginBottom: 4 },
  actions: { flexDirection: 'row', gap: 8, marginTop: 8 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 8 },
  btnText: { color: '#fff', fontSize: 12, fontWeight: '700' },
  empty: { textAlign: 'center', marginTop: 40, color: THEME_TOKENS.colors.textMuted },
});
