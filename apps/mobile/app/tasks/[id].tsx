import React, { useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { router, useLocalSearchParams } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function TaskDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { user } = useAuth();
  const qc = useQueryClient();
  const [newPriceInr, setNewPriceInr] = useState('');
  const [editTitle, setEditTitle] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editing, setEditing] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const { data: task, isLoading, error, refetch } = useQuery({
    queryKey: ['task', id],
    queryFn: () => apiFetch<any>(`/tasks/${id}`),
  });

  useEffect(() => {
    if (task) {
      setEditTitle(task.title || '');
      setEditDesc(task.description || '');
    }
  }, [task]);

  const { data: priceHistory } = useQuery({
    queryKey: ['task-price-history', id],
    enabled: !!task,
    queryFn: () => apiFetch<{ items: any[] }>(`/tasks/${id}/price-history`),
  });

  const { data: providers } = useQuery({
    queryKey: ['recommended-providers', id],
    enabled: !!task && task.requesterId === user?.id && task.status === 'OPEN',
    queryFn: () => apiFetch<{ items: any[] }>(`/matching/tasks/${id}/providers`),
  });

  const saveEditMut = useMutation({
    mutationFn: () =>
      apiFetch(`/tasks/${id}`, {
        method: 'PATCH',
        body: JSON.stringify({ title: editTitle.trim(), description: editDesc.trim() }),
      }),
    onSuccess: () => {
      setEditing(false);
      setFeedback('Request updated.');
      qc.invalidateQueries({ queryKey: ['task', id] });
      qc.invalidateQueries({ queryKey: ['my-tasks'] });
    },
    onError: (e: Error) => setFeedback(e.message),
  });

  const publishMut = useMutation({
    mutationFn: () => apiFetch(`/tasks/${id}/publish`, { method: 'POST' }),
    onSuccess: () => {
      setFeedback('Request published!');
      qc.invalidateQueries({ queryKey: ['task', id] });
      qc.invalidateQueries({ queryKey: ['my-tasks'] });
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
    },
    onError: (e: Error) => setFeedback(e.message),
  });

  const cancelMut = useMutation({
    mutationFn: () => apiFetch(`/tasks/${id}/cancel`, { method: 'POST' }),
    onSuccess: () => {
      setFeedback('Request cancelled.');
      qc.invalidateQueries({ queryKey: ['task', id] });
      qc.invalidateQueries({ queryKey: ['my-tasks'] });
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
    },
    onError: (e: Error) => setFeedback(e.message),
  });

  const bumpPrice = useMutation({
    mutationFn: () =>
      apiFetch(`/tasks/${id}/increase-price`, {
        method: 'POST',
        body: JSON.stringify({
          newPricePaise: Math.round(Number(newPriceInr) * 100),
          expectedPriceVersion: task.priceVersion,
        }),
      }),
    onSuccess: () => {
      setFeedback('Offered price increased and propagated.');
      setNewPriceInr('');
      qc.invalidateQueries({ queryKey: ['task', id] });
      qc.invalidateQueries({ queryKey: ['task-price-history', id] });
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
    },
    onError: (e: Error) => setFeedback(e.message),
  });

  const invite = useMutation({
    mutationFn: (providerId: string) =>
      apiFetch(`/tasks/${id}/invitations`, {
        method: 'POST',
        body: JSON.stringify({ providerId }),
      }),
    onSuccess: () => setFeedback('Service invitation sent to recommended provider.'),
    onError: (e: Error) => setFeedback(e.message),
  });

  const acceptMut = useMutation({
    mutationFn: () =>
      apiFetch<any>(`/tasks/${id}/accept`, {
        method: 'POST',
        body: JSON.stringify({
          expectedPriceVersion: task.priceVersion,
          idempotencyKey: `acc-${id}-v${task.priceVersion}`,
        }),
      }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
      qc.invalidateQueries({ queryKey: ['orders'] });
      router.replace(`/orders/${res.orderId}`);
    },
    onError: (e: any) => {
      setFeedback(e.message);
      if (e.status === 409) refetch();
    },
  });

  if (isLoading) return <View style={styles.center}><ActivityIndicator color={THEME_TOKENS.colors.primary} /></View>;
  if (error || !task) {
    return (
      <View style={styles.center}>
        <Text style={styles.err}>{(error as Error)?.message || 'Task unavailable'}</Text>
        <Pressable style={styles.btn} onPress={() => router.back()}>
          <Text style={styles.btnText}>Back</Text>
        </Pressable>
      </View>
    );
  }

  const isOwner = task.requesterId === user?.id;

  return (
    <ScrollView style={styles.container}>
      <Pressable onPress={() => router.back()} style={{ marginBottom: 10 }}>
        <Text style={styles.backLink}>← Back</Text>
      </Pressable>

      <View style={styles.card}>
        <Text style={styles.title}>{task.title}</Text>
        <Text testID="task-detail-price" style={styles.price}>
          {formatPaiseToInr(task.currentPricePaise)} (v{task.priceVersion})
        </Text>
        <Text style={styles.desc}>{task.description}</Text>
        <Text style={styles.meta}>
          Status: {task.status} • Mode: {task.serviceMode} • Scope: {task.visibilityScope}
        </Text>
        {task.estimatedDepositPaise != null && (
          <Text style={styles.meta}>
            Provider Simulated Security Deposit Required: {formatPaiseToInr(task.estimatedDepositPaise)}
          </Text>
        )}

        {!isOwner && task.status === 'OPEN' && (
          <Pressable testID="task-detail-accept-btn" style={[styles.btn, { marginTop: 12 }]} onPress={() => acceptMut.mutate()} disabled={acceptMut.isPending}>
            <Text style={styles.btnText}>{acceptMut.isPending ? 'Accepting...' : `Accept Request (${formatPaiseToInr(task.currentPricePaise)})`}</Text>
          </Pressable>
        )}
      </View>

      {isOwner && (task.status === 'DRAFT' || task.status === 'OPEN') && (
        <View style={styles.card}>
          <View style={styles.rowBetween}>
            <Text style={styles.section}>Manage Request</Text>
            <Pressable onPress={() => setEditing((v) => !v)}>
              <Text style={styles.backLink}>{editing ? 'Cancel Edit' : 'Edit Details'}</Text>
            </Pressable>
          </View>
          {editing && (
            <>
              <TextInput style={styles.input} value={editTitle} onChangeText={setEditTitle} placeholder="Title" />
              <TextInput style={[styles.input, { height: 70 }]} multiline value={editDesc} onChangeText={setEditDesc} placeholder="Description" />
              <Pressable style={[styles.btn, { marginBottom: 10 }]} onPress={() => saveEditMut.mutate()}>
                <Text style={styles.btnText}>Save Changes</Text>
              </Pressable>
            </>
          )}
          <View style={styles.row}>
            {task.status === 'DRAFT' && (
              <Pressable style={[styles.btn, { flex: 1, backgroundColor: THEME_TOKENS.colors.success }]} onPress={() => publishMut.mutate()}>
                <Text style={styles.btnText}>Publish Now</Text>
              </Pressable>
            )}
            <Pressable style={[styles.btn, { flex: 1, backgroundColor: THEME_TOKENS.colors.danger }]} onPress={() => cancelMut.mutate()}>
              <Text style={styles.btnText}>Cancel Request</Text>
            </Pressable>
          </View>
        </View>
      )}

      {isOwner && task.status === 'OPEN' && (
        <View style={styles.card}>
          <Text style={styles.section}>Increase Offered Price (Dynamic Pricing)</Text>
          <View style={styles.row}>
            <TextInput
              testID="bump-price-input"
              style={[styles.input, { flex: 1, marginBottom: 0 }]}
              keyboardType="numeric"
              value={newPriceInr}
              onChangeText={setNewPriceInr}
              placeholder="New INR price"
            />
            <Pressable testID="bump-price-btn" style={styles.btn} onPress={() => bumpPrice.mutate()} disabled={bumpPrice.isPending}>
              <Text style={styles.btnText}>Increase</Text>
            </Pressable>
          </View>
        </View>
      )}

      {(priceHistory?.items || []).length > 0 && (
        <View style={styles.card}>
          <Text style={styles.section}>Price Revision History</Text>
          {(priceHistory?.items || []).map((ph) => (
            <Text key={ph.id} style={styles.meta}>
              v{ph.revisionNumber}: {formatPaiseToInr(ph.previousPricePaise)} → {formatPaiseToInr(ph.newPricePaise)}
            </Text>
          ))}
        </View>
      )}

      {isOwner && task.status === 'OPEN' && (
        <View style={styles.card}>
          <Text style={styles.section}>Recommended Eligible Providers</Text>
          {(providers?.items || []).length === 0 ? (
            <Text style={styles.meta}>No eligible providers available for this window yet.</Text>
          ) : (
            (providers?.items || []).map((p) => (
              <View key={p.providerId} style={styles.provCard}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.provName}>
                    {p.displayName} ({p.verificationStatus})
                  </Text>
                  <Text style={styles.meta}>
                    {p.collegeName} • ★ {p.categoryRating || 'New'} ({p.categoryReviewCount}) • {p.categoryCompletedCount} done • {p.proximityBand} • Match {(p.matchScore * 100).toFixed(0)}%
                  </Text>
                </View>
                <Pressable style={styles.btn} onPress={() => invite.mutate(p.providerId)}>
                  <Text style={styles.btnText}>Invite</Text>
                </Pressable>
              </View>
            ))
          )}
        </View>
      )}

      {feedback && <Text style={styles.feedback}>{feedback}</Text>}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 14 },
  center: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 20 },
  backLink: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 13 },
  card: { backgroundColor: '#fff', borderRadius: 12, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  title: { fontSize: 18, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary },
  price: { fontSize: 20, fontWeight: '800', color: THEME_TOKENS.colors.primary, marginVertical: 6 },
  desc: { fontSize: 14, color: THEME_TOKENS.colors.textSecondary, marginBottom: 8 },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textMuted, marginBottom: 4 },
  section: { fontSize: 14, fontWeight: '700', marginBottom: 10, color: THEME_TOKENS.colors.textPrimary },
  row: { flexDirection: 'row', gap: 8 },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 },
  input: { borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 8, padding: 10, marginBottom: 8 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 14, paddingVertical: 10, borderRadius: 8, justifyContent: 'center', alignItems: 'center' },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 12 },
  provCard: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 8, borderTopWidth: 1, borderTopColor: THEME_TOKENS.colors.border },
  provName: { fontSize: 14, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary },
  feedback: { textAlign: 'center', color: THEME_TOKENS.colors.primaryDark, fontWeight: '600', marginBottom: 24 },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 12 },
});
