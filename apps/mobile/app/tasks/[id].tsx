import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useLocalSearchParams } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function TaskDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { user } = useAuth();
  const qc = useQueryClient();
  const [newPriceInr, setNewPriceInr] = useState('');
  const [feedback, setFeedback] = useState<string | null>(null);

  const { data: task } = useQuery({
    queryKey: ['task', id],
    queryFn: () => apiFetch<any>(`/tasks/${id}`),
  });

  const { data: providers } = useQuery({
    queryKey: ['recommended-providers', id],
    enabled: !!task,
    queryFn: () => apiFetch<{ items: any[] }>(`/matching/tasks/${id}/providers`),
  });

  const bumpPrice = useMutation({
    mutationFn: () =>
      apiFetch(`/tasks/${id}/increase-price`, {
        method: 'POST',
        body: JSON.stringify({
          newPricePaise: Math.round(Number(newPriceInr) * 100),
          expectedPriceVersion: task.price_version,
        }),
      }),
    onSuccess: () => {
      setFeedback('Offered price increased and propagated.');
      setNewPriceInr('');
      qc.invalidateQueries({ queryKey: ['task', id] });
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
  });

  if (!task) return <View style={styles.container}><Text>Loading request...</Text></View>;
  const isOwner = task.requester_id === user?.id;

  return (
    <ScrollView style={styles.container}>
      <View style={styles.card}>
        <Text style={styles.title}>{task.title}</Text>
        <Text style={styles.price}>{formatPaiseToInr(task.current_price_paise)} (v{task.price_version})</Text>
        <Text style={styles.desc}>{task.description}</Text>
        <Text style={styles.meta}>Status: {task.status} • Mode: {task.service_mode} • Scope: {task.visibility_scope}</Text>
      </View>

      {isOwner && task.status === 'OPEN' && (
        <View style={styles.card}>
          <Text style={styles.section}>Increase Offered Price (Dynamic Pricing)</Text>
          <View style={styles.row}>
            <TextInput style={styles.input} keyboardType="numeric" value={newPriceInr} onChangeText={setNewPriceInr} placeholder="New INR price" />
            <Pressable style={styles.btn} onPress={() => bumpPrice.mutate()}>
              <Text style={styles.btnText}>Increase</Text>
            </Pressable>
          </View>
        </View>
      )}

      {isOwner && (
        <View style={styles.card}>
          <Text style={styles.section}>Recommended Eligible Providers</Text>
          {(providers?.items || []).map((p) => (
            <View key={p.providerId} style={styles.provCard}>
              <View style={{ flex: 1 }}>
                <Text style={styles.provName}>{p.displayName} ({p.verificationStatus})</Text>
                <Text style={styles.meta}>
                  {p.collegeName} • ★ {p.categoryRating || 'New'} ({p.categoryReviewCount}) • {p.categoryCompletedCount} done • {p.proximityBand}
                </Text>
              </View>
              <Pressable style={styles.btn} onPress={() => invite.mutate(p.providerId)}>
                <Text style={styles.btnText}>Invite</Text>
              </Pressable>
            </View>
          ))}
        </View>
      )}

      {feedback && <Text style={styles.feedback}>{feedback}</Text>}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 14 },
  card: { backgroundColor: '#fff', borderRadius: 12, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  title: { fontSize: 18, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary },
  price: { fontSize: 20, fontWeight: '800', color: THEME_TOKENS.colors.primary, marginVertical: 6 },
  desc: { fontSize: 14, color: THEME_TOKENS.colors.textSecondary, marginBottom: 8 },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textMuted },
  section: { fontSize: 14, fontWeight: '700', marginBottom: 10, color: THEME_TOKENS.colors.textPrimary },
  row: { flexDirection: 'row', gap: 8 },
  input: { flex: 1, borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 8, padding: 10 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 14, paddingVertical: 10, borderRadius: 8, justifyContent: 'center' },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 12 },
  provCard: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 8, borderTopWidth: 1, borderTopColor: THEME_TOKENS.colors.border },
  provName: { fontSize: 14, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary },
  feedback: { textAlign: 'center', color: THEME_TOKENS.colors.primaryDark, fontWeight: '600', marginBottom: 20 },
});
