import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useLocalSearchParams } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function OrderDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const qc = useQueryClient();
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState('');
  const [disputeReason, setDisputeReason] = useState('');
  const [msg, setMsg] = useState<string | null>(null);

  const { data: order } = useQuery({
    queryKey: ['order', id],
    queryFn: () => apiFetch<any>(`/orders/${id}`),
  });

  const { data: summary } = useQuery({
    queryKey: ['order-summary', id],
    queryFn: () => apiFetch<any>(`/orders/${id}/financial-summary`),
  });

  const reviewMut = useMutation({
    mutationFn: () => apiFetch('/reviews', { method: 'POST', body: JSON.stringify({ orderId: id, rating, comment }) }),
    onSuccess: () => setMsg('Category-specific review submitted!'),
    onError: (e: Error) => setMsg(e.message),
  });

  const disputeMut = useMutation({
    mutationFn: () => apiFetch(`/orders/${id}/disputes`, { method: 'POST', body: JSON.stringify({ reason: disputeReason }) }),
    onSuccess: () => {
      setMsg('Dispute opened — simulated settlement is now frozen pending admin review.');
      qc.invalidateQueries({ queryKey: ['order', id] });
    },
    onError: (e: Error) => setMsg(e.message),
  });

  if (!order || !summary) return <View style={styles.container}><Text>Loading order...</Text></View>;

  return (
    <ScrollView style={styles.container}>
      <View style={styles.card}>
        <Text style={styles.title}>{order.terms?.service_title}</Text>
        <Text style={styles.meta}>Status: {order.status} • Simulated Transaction Summary</Text>
        <Text style={styles.line}>Accepted Price: {formatPaiseToInr(summary.acceptedPricePaise)}</Text>
        <Text style={styles.line}>Provider Security Deposit: {formatPaiseToInr(summary.providerDepositPaise)}</Text>
        {summary.outcome && (
          <>
            <Text style={styles.line}>Outcome: {summary.outcome}</Text>
            <Text style={styles.line}>Provider Earnings: {formatPaiseToInr(summary.providerServiceEarningsPaise || 0)}</Text>
            <Text style={styles.line}>Deposit Returned: {formatPaiseToInr(summary.providerDepositReturnedPaise || 0)}</Text>
            <Text style={styles.line}>Requester Refund + Comp: {formatPaiseToInr((summary.requesterRefundPaise || 0) + (summary.requesterCompensationPaise || 0))}</Text>
          </>
        )}
      </View>

      {order.status === 'SETTLED' && (
        <View style={styles.card}>
          <Text style={styles.section}>Submit Category-Specific Review</Text>
          <View style={styles.row}>
            {[1, 2, 3, 4, 5].map((n) => (
              <Pressable key={n} onPress={() => setRating(n)} style={[styles.star, rating === n && styles.starActive]}>
                <Text style={{ color: rating === n ? '#fff' : '#0F172A', fontWeight: '700' }}>{n}★</Text>
              </Pressable>
            ))}
          </View>
          <TextInput style={styles.input} value={comment} onChangeText={setComment} placeholder="Optional feedback..." />
          <Pressable style={styles.btn} onPress={() => reviewMut.mutate()}><Text style={styles.btnText}>Submit Review</Text></Pressable>
        </View>
      )}

      {['CONFIRMED', 'IN_PROGRESS', 'COMPLETION_SUBMITTED'].includes(order.status) && (
        <View style={styles.card}>
          <Text style={styles.section}>Raise a Dispute (Freezes Settlement)</Text>
          <TextInput style={styles.input} value={disputeReason} onChangeText={setDisputeReason} placeholder="Explain the issue..." />
          <Pressable style={[styles.btn, { backgroundColor: THEME_TOKENS.colors.danger }]} onPress={() => disputeMut.mutate()}>
            <Text style={styles.btnText}>Open Dispute</Text>
          </Pressable>
        </View>
      )}

      {msg && <Text style={styles.msg}>{msg}</Text>}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 14 },
  card: { backgroundColor: '#fff', borderRadius: 12, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  title: { fontSize: 18, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary, marginBottom: 4 },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textMuted, marginBottom: 10 },
  line: { fontSize: 13, color: THEME_TOKENS.colors.textPrimary, marginBottom: 4 },
  section: { fontSize: 14, fontWeight: '700', marginBottom: 10 },
  row: { flexDirection: 'row', gap: 8, marginBottom: 10 },
  star: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 8, backgroundColor: THEME_TOKENS.colors.surfaceMuted },
  starActive: { backgroundColor: THEME_TOKENS.colors.primary },
  input: { borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 8, padding: 10, marginBottom: 10 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 12, borderRadius: 8, alignItems: 'center' },
  btnText: { color: '#fff', fontWeight: '700' },
  msg: { textAlign: 'center', color: THEME_TOKENS.colors.primaryDark, fontWeight: '600' },
});
