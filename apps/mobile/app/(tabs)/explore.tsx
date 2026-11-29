import React, { useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, StyleSheet, Text, View } from 'react-native';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { BRANDING, THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function ExploreScreen() {
  const [sort, setSort] = useState<'recommended' | 'newest' | 'highest_price'>('recommended');
  const qc = useQueryClient();

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['matching-feed', sort],
    queryFn: () => apiFetch<{ items: any[] }>(`/matching/feed?sort=${sort}`),
  });

  const acceptMutation = useMutation({
    mutationFn: (task: any) =>
      apiFetch(`/tasks/${task.id}/accept`, {
        method: 'POST',
        body: JSON.stringify({
          expectedPriceVersion: task.price_version,
          idempotencyKey: `acc-${task.id}-${Date.now()}`,
        }),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
      qc.invalidateQueries({ queryKey: ['orders'] });
    },
  });

  if (isLoading) return <View style={styles.center}><ActivityIndicator color={THEME_TOKENS.colors.primary} /></View>;
  if (error) return (
    <View style={styles.center}>
      <Text style={styles.err}>{(error as Error).message}</Text>
      <Pressable style={styles.btn} onPress={() => refetch()}><Text style={styles.btnText}>Retry</Text></Pressable>
    </View>
  );

  return (
    <View style={styles.container}>
      <View style={styles.banner}><Text style={styles.bannerText}>{BRANDING.demoBannerText}</Text></View>
      <View style={styles.sortRow}>
        {(['recommended', 'newest', 'highest_price'] as const).map((s) => (
          <Pressable key={s} onPress={() => setSort(s)} style={[styles.chip, sort === s && styles.chipActive]}>
            <Text style={[styles.chipText, sort === s && styles.chipTextActive]}>{s.replace('_', ' ')}</Text>
          </Pressable>
        ))}
      </View>
      <FlatList
        data={data?.items || []}
        keyExtractor={(item) => item.id}
        ListEmptyComponent={<Text style={styles.empty}>No open service requests match your eligibility right now.</Text>}
        renderItem={({ item }) => (
          <View style={styles.card}>
            <View style={styles.rowBetween}>
              <Text style={styles.badge}>{item.category_name}</Text>
              <Text style={styles.price}>{formatPaiseToInr(item.current_price_paise)}</Text>
            </View>
            <Text style={styles.title}>{item.title}</Text>
            <Text style={styles.desc} numberOfLines={2}>{item.description}</Text>
            <View style={styles.rowBetween}>
              <Text style={styles.meta}>{item.service_mode} • v{item.price_version} • Score {(item.matchScore * 100).toFixed(0)}%</Text>
              <Pressable style={styles.btn} onPress={() => acceptMutation.mutate(item)}>
                <Text style={styles.btnText}>Accept ({formatPaiseToInr(item.current_price_paise)})</Text>
              </Pressable>
            </View>
          </View>
        )}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 12 },
  center: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 20 },
  banner: { backgroundColor: THEME_TOKENS.colors.primaryLight, padding: 8, borderRadius: 8, marginBottom: 10 },
  bannerText: { color: THEME_TOKENS.colors.primaryDark, fontSize: 12, fontWeight: '600', textAlign: 'center' },
  sortRow: { flexDirection: 'row', gap: 8, marginBottom: 12 },
  chip: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 999, backgroundColor: THEME_TOKENS.colors.surfaceMuted },
  chipActive: { backgroundColor: THEME_TOKENS.colors.primary },
  chipText: { fontSize: 12, color: THEME_TOKENS.colors.textSecondary, textTransform: 'capitalize' },
  chipTextActive: { color: '#FFFFFF', fontWeight: '600' },
  card: { backgroundColor: '#FFFFFF', borderRadius: 12, padding: 14, marginBottom: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 },
  badge: { fontSize: 11, fontWeight: '700', color: THEME_TOKENS.colors.primary, backgroundColor: THEME_TOKENS.colors.primaryLight, paddingHorizontal: 8, paddingVertical: 3, borderRadius: 6 },
  price: { fontSize: 18, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary },
  title: { fontSize: 15, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary, marginBottom: 4 },
  desc: { fontSize: 13, color: THEME_TOKENS.colors.textSecondary, marginBottom: 10 },
  meta: { fontSize: 11, color: THEME_TOKENS.colors.textMuted },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 14, paddingVertical: 8, borderRadius: 8 },
  btnText: { color: '#FFFFFF', fontWeight: '600', fontSize: 12 },
  empty: { textAlign: 'center', marginTop: 40, color: THEME_TOKENS.colors.textMuted },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 12 },
});
