import React, { useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { router, useLocalSearchParams } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function OrderDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { user } = useAuth();
  const qc = useQueryClient();
  const [completionNotes, setCompletionNotes] = useState('');
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState('');
  const [disputeReason, setDisputeReason] = useState('');
  const [evidenceText, setEvidenceText] = useState('');
  const [msg, setMsg] = useState<string | null>(null);

  const { data: order, isLoading } = useQuery({
    queryKey: ['order', id],
    queryFn: () => apiFetch<any>(`/orders/${id}`),
  });

  const { data: summary } = useQuery({
    queryKey: ['order-summary', id],
    queryFn: () => apiFetch<any>(`/orders/${id}/financial-summary`),
  });

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ['order', id] });
    qc.invalidateQueries({ queryKey: ['order-summary', id] });
    qc.invalidateQueries({ queryKey: ['orders'] });
    qc.invalidateQueries({ queryKey: ['balance'] });
    qc.invalidateQueries({ queryKey: ['transactions'] });
    qc.invalidateQueries({ queryKey: ['conversations'] });
    qc.invalidateQueries({ queryKey: ['me'] });
  };

  const actionMut = useMutation({
    mutationFn: ({ url, body }: { url: string; body?: any }) =>
      apiFetch(url, { method: 'POST', body: JSON.stringify(body || {}) }),
    onSuccess: () => {
      setMsg('Action completed.');
      refreshAll();
    },
    onError: (e: Error) => setMsg(e.message),
  });

  const reviewMut = useMutation({
    mutationFn: () =>
      apiFetch('/reviews', {
        method: 'POST',
        body: JSON.stringify({ orderId: id, rating, comment: comment.trim() || undefined }),
      }),
    onSuccess: () => {
      setMsg('Category-specific review submitted!');
      refreshAll();
    },
    onError: (e: Error) => setMsg(e.message),
  });

  const disputeMut = useMutation({
    mutationFn: () =>
      apiFetch(`/orders/${id}/disputes`, {
        method: 'POST',
        body: JSON.stringify({ reason: disputeReason.trim(), evidenceSummary: evidenceText.trim() || undefined }),
      }),
    onSuccess: () => {
      setMsg('Dispute opened — simulated settlement is frozen pending admin review.');
      refreshAll();
    },
    onError: (e: Error) => setMsg(e.message),
  });

  if (isLoading || !order || !summary) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={THEME_TOKENS.colors.primary} />
      </View>
    );
  }

  const isRequester = order.requesterId === user?.id;

  return (
    <ScrollView style={styles.container}>
      <Pressable onPress={() => router.back()} style={{ marginBottom: 10 }}>
        <Text style={styles.backLink}>← Back to Orders</Text>
      </Pressable>

      <View style={styles.card}>
        <Text style={styles.title}>{order.terms?.serviceTitle || order.serviceTitle}</Text>
        <Text style={styles.meta}>
          Order Status: {order.status} • Role: {isRequester ? 'Requester' : 'Provider'}
        </Text>
        <Text style={styles.line}>Accepted Price: {formatPaiseToInr(summary.acceptedPricePaise)}</Text>
        <Text style={styles.line}>Provider Security Deposit: {formatPaiseToInr(summary.providerDepositPaise)}</Text>
        <Text style={styles.line}>Actual Committed (Ledger): {formatPaiseToInr(summary.actualCommittedPaise)}</Text>
        <Text style={styles.line}>Remaining Held in Escrow: {formatPaiseToInr(summary.remainingHeldPaise)}</Text>
        <Text style={styles.line}>
          Payment: {order.paymentStatus} • Deposit: {order.depositStatus}
        </Text>
        {summary.outcome && (
          <>
            <Text style={styles.line}>Outcome: {summary.outcome}</Text>
            <Text style={styles.line}>Provider Earnings: {formatPaiseToInr(summary.providerServiceEarningsPaise || 0)}</Text>
            <Text style={styles.line}>Deposit Returned: {formatPaiseToInr(summary.providerDepositReturnedPaise || 0)}</Text>
            <Text style={styles.line}>
              Requester Refund + Comp: {formatPaiseToInr((summary.requesterRefundPaise || 0) + (summary.requesterCompensationPaise || 0))}
            </Text>
            <Text style={styles.line}>
              Conservation Verified: {summary.conservationVerified ? 'YES' : 'NO'}
            </Text>
          </>
        )}
      </View>

      <View style={styles.card}>
        <Text style={styles.section}>Order Lifecycle Actions</Text>
        {order.status === 'AWAITING_COMMITMENTS' && isRequester && order.paymentStatus === 'PENDING' && (
          <Pressable
            testID="order-detail-pay-btn"
            style={styles.btn}
            onPress={() =>
              actionMut.mutate({
                url: `/orders/${id}/simulate-payment`,
                body: { idempotencyKey: `pay-${id}`, acceptedTerms: true },
              })
            }
          >
            <Text style={styles.btnText}>Accept Terms &amp; Commit Simulated Payment</Text>
          </Pressable>
        )}

        {order.status === 'AWAITING_COMMITMENTS' && !isRequester && order.depositStatus === 'PENDING' && (
          <Pressable
            testID="order-detail-deposit-btn"
            style={styles.btn}
            onPress={() =>
              actionMut.mutate({
                url: `/orders/${id}/simulate-deposit`,
                body: { idempotencyKey: `dep-${id}`, acceptedTerms: true },
              })
            }
          >
            <Text style={styles.btnText}>Accept Terms &amp; Commit Security Deposit</Text>
          </Pressable>
        )}

        {order.status === 'CONFIRMED' && !isRequester && (
          <Pressable testID="order-detail-start-btn" style={styles.btn} onPress={() => actionMut.mutate({ url: `/orders/${id}/start` })}>
            <Text style={styles.btnText}>Start Service</Text>
          </Pressable>
        )}

        {order.status === 'IN_PROGRESS' && !isRequester && (
          <>
            <TextInput
              testID="order-detail-notes-input"
              style={styles.input}
              value={completionNotes}
              onChangeText={setCompletionNotes}
              placeholder="Enter actual completion summary/notes..."
            />
            <Pressable
              testID="order-detail-complete-btn"
              style={[styles.btn, completionNotes.trim().length < 3 && { opacity: 0.5 }]}
              disabled={completionNotes.trim().length < 3}
              onPress={() =>
                actionMut.mutate({
                  url: `/orders/${id}/complete`,
                  body: { completionNotes: completionNotes.trim() },
                })
              }
            >
              <Text style={styles.btnText}>Submit Completion</Text>
            </Pressable>
          </>
        )}

        {order.status === 'COMPLETION_SUBMITTED' && isRequester && (
          <>
            <Text style={styles.meta}>Provider Notes: {order.completionNotes}</Text>
            <Pressable
              testID="order-detail-confirm-btn"
              style={[styles.btn, { backgroundColor: THEME_TOKENS.colors.success, marginTop: 8 }]}
              onPress={() =>
                actionMut.mutate({
                  url: `/orders/${id}/confirm`,
                  body: { idempotencyKey: `confirm-${id}` },
                })
              }
            >
              <Text style={styles.btnText}>Confirm Completion &amp; Settle</Text>
            </Pressable>
          </>
        )}

        {['AWAITING_COMMITMENTS', 'CONFIRMED', 'IN_PROGRESS'].includes(order.status) && (
          <Pressable
            style={[styles.outlineBtn, { marginTop: 8 }]}
            onPress={() =>
              actionMut.mutate({
                url: `/orders/${id}/cancel`,
                body: { noFault: true, reason: 'Cancelled via mobile UI' },
              })
            }
          >
            <Text style={styles.outlineBtnText}>Mutual No-Fault Cancel</Text>
          </Pressable>
        )}

        {order.conversationId && (
          <Pressable style={[styles.outlineBtn, { marginTop: 8 }]} onPress={() => router.push('/(tabs)/inbox')}>
            <Text style={styles.outlineBtnText}>Open Authorized Booking Chat</Text>
          </Pressable>
        )}
      </View>

      {order.status === 'SETTLED' && isRequester && (
        <View style={styles.card}>
          <Text style={styles.section}>Submit Category-Specific Review</Text>
          <View style={styles.row}>
            {[1, 2, 3, 4, 5].map((n) => (
              <Pressable key={n} testID={`review-star-${n}`} onPress={() => setRating(n)} style={[styles.star, rating === n && styles.starActive]}>
                <Text style={{ color: rating === n ? '#fff' : '#0F172A', fontWeight: '700' }}>{n}★</Text>
              </Pressable>
            ))}
          </View>
          <TextInput testID="review-comment-input" style={styles.input} value={comment} onChangeText={setComment} placeholder="Optional feedback..." />
          <Pressable testID="review-submit-btn" style={styles.btn} onPress={() => reviewMut.mutate()}>
            <Text style={styles.btnText}>Submit Review</Text>
          </Pressable>
        </View>
      )}

      {['CONFIRMED', 'IN_PROGRESS', 'COMPLETION_SUBMITTED'].includes(order.status) && (
        <View style={styles.card}>
          <Text style={styles.section}>Raise a Dispute (Freezes Settlement)</Text>
          <TextInput style={styles.input} value={disputeReason} onChangeText={setDisputeReason} placeholder="Explain the issue (min 5 chars)..." />
          <TextInput style={styles.input} value={evidenceText} onChangeText={setEvidenceText} placeholder="Evidence summary (optional)..." />
          <Pressable
            style={[styles.btn, { backgroundColor: THEME_TOKENS.colors.danger }]}
            disabled={disputeReason.trim().length < 5}
            onPress={() => disputeMut.mutate()}
          >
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
  center: { flex: 1, justifyContent: 'center', alignItems: 'center' },
  backLink: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 13 },
  card: { backgroundColor: '#fff', borderRadius: 12, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  title: { fontSize: 18, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary, marginBottom: 4 },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textMuted, marginBottom: 8 },
  line: { fontSize: 13, color: THEME_TOKENS.colors.textPrimary, marginBottom: 4 },
  section: { fontSize: 14, fontWeight: '700', marginBottom: 10 },
  row: { flexDirection: 'row', gap: 8, marginBottom: 10 },
  star: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 8, backgroundColor: THEME_TOKENS.colors.surfaceMuted },
  starActive: { backgroundColor: THEME_TOKENS.colors.primary },
  input: { borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 8, padding: 10, marginBottom: 10 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 12, borderRadius: 8, alignItems: 'center' },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 13 },
  outlineBtn: { borderWidth: 1, borderColor: THEME_TOKENS.colors.primary, padding: 10, borderRadius: 8, alignItems: 'center' },
  outlineBtnText: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 12 },
  msg: { textAlign: 'center', color: THEME_TOKENS.colors.primaryDark, fontWeight: '600', marginBottom: 24 },
});
