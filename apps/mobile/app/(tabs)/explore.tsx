import React, { useEffect, useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { router } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { BRANDING, THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function ExploreScreen() {
  const [sort, setSort] = useState<'recommended' | 'newest' | 'highest_price' | 'lowest_price'>('recommended');
  const [categoryId, setCategoryId] = useState<string | null>(null);
  const [serviceMode, setServiceMode] = useState<string | null>(null);
  const [searchInput, setSearchInput] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const qc = useQueryClient();

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(searchInput.trim()), 250);
    return () => clearTimeout(t);
  }, [searchInput]);

  const { data: categories } = useQuery({
    queryKey: ['categories'],
    queryFn: () => apiFetch<{ items: any[] }>('/categories'),
  });

  const queryParams = new URLSearchParams({ sort });
  if (categoryId) queryParams.set('categoryId', categoryId);
  if (serviceMode) queryParams.set('serviceMode', serviceMode);
  if (debouncedQ) queryParams.set('q', debouncedQ);

  const { data, isLoading, error, refetch, isRefetching } = useQuery({
    queryKey: ['matching-feed', sort, categoryId, serviceMode, debouncedQ],
    queryFn: () => apiFetch<{ items: any[]; totalEligible: number }>(`/matching/feed?${queryParams.toString()}`),
  });

  const acceptMutation = useMutation({
    mutationFn: (task: any) =>
      apiFetch<any>(`/tasks/${task.id}/accept`, {
        method: 'POST',
        body: JSON.stringify({
          expectedPriceVersion: task.priceVersion,
          idempotencyKey: `acc-${task.id}-v${task.priceVersion}`,
        }),
      }),
    onSuccess: (res) => {
      setActionMsg('Request accepted! Redirecting to your order to confirm simulated security deposit.');
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
      qc.invalidateQueries({ queryKey: ['orders'] });
      router.push(`/orders/${res.orderId}`);
    },
    onError: (err: any) => {
      setActionMsg(err.message);
      if (err.status === 409) {
        refetch();
      }
    },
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

  return (
    <View style={styles.container}>
      <View style={styles.banner}>
        <Text style={styles.bannerText}>{BRANDING.demoBannerText}</Text>
      </View>

      <TextInput
        testID="explore-search-input"
        style={styles.searchInput}
        value={searchInput}
        onChangeText={setSearchInput}
        placeholder="Search tutoring, coding, design..."
      />

      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.filterBar}>
        <Pressable onPress={() => setCategoryId(null)} style={[styles.chip, !categoryId && styles.chipActive]}>
          <Text style={[styles.chipText, !categoryId && styles.chipTextActive]}>All Categories</Text>
        </Pressable>
        {(categories?.items || []).map((c) => (
          <Pressable
            key={c.id}
            onPress={() => setCategoryId(categoryId === c.id ? null : c.id)}
            style={[styles.chip, categoryId === c.id && styles.chipActive]}
          >
            <Text style={[styles.chipText, categoryId === c.id && styles.chipTextActive]}>{c.name}</Text>
          </Pressable>
        ))}
      </ScrollView>

      <View style={styles.sortRow}>
        {(['recommended', 'newest', 'highest_price', 'lowest_price'] as const).map((s) => (
          <Pressable key={s} onPress={() => setSort(s)} style={[styles.chip, sort === s && styles.chipActive]}>
            <Text style={[styles.chipText, sort === s && styles.chipTextActive]}>{s.replace('_', ' ')}</Text>
          </Pressable>
        ))}
        <Pressable
          onPress={() => setServiceMode(serviceMode === 'REMOTE' ? null : 'REMOTE')}
          style={[styles.chip, serviceMode === 'REMOTE' && styles.chipActive]}
        >
          <Text style={[styles.chipText, serviceMode === 'REMOTE' && styles.chipTextActive]}>Remote Only</Text>
        </Pressable>
        <Pressable onPress={() => refetch()} style={styles.refreshBtn}>
          <Text style={styles.refreshText}>{isRefetching ? '...' : 'Refresh'}</Text>
        </Pressable>
      </View>

      {actionMsg && <Text style={styles.feedback}>{actionMsg}</Text>}

      <FlatList
        data={data?.items || []}
        keyExtractor={(item) => item.id}
        ListEmptyComponent={<Text style={styles.empty}>No open service requests match your eligibility right now.</Text>}
        renderItem={({ item }) => {
          const estDep = Math.round((item.currentPricePaise * 1000 + 5000) / 10000);
          return (
            <View style={styles.card}>
              <View style={styles.rowBetween}>
                <Text style={styles.badge}>{item.categoryName}</Text>
                <Text style={styles.price}>{formatPaiseToInr(item.currentPricePaise)}</Text>
              </View>
              <Text style={styles.title}>{item.title}</Text>
              <Text style={styles.desc} numberOfLines={2}>
                {item.description}
              </Text>
              <Text style={styles.meta}>
                {item.serviceMode} • {item.visibilityScope} • v{item.priceVersion} • Est. Sim Deposit {formatPaiseToInr(estDep)} • Match {(item.matchScore * 100).toFixed(0)}%
              </Text>
              <View style={styles.btnRow}>
                <Pressable style={styles.outlineBtn} onPress={() => router.push(`/tasks/${item.id}`)}>
                  <Text style={styles.outlineBtnText}>Details</Text>
                </Pressable>
                <Pressable
                  testID={`accept-task-${item.id}`}
                  style={[styles.btn, acceptMutation.isPending && { opacity: 0.6 }]}
                  disabled={acceptMutation.isPending}
                  onPress={() => acceptMutation.mutate(item)}
                >
                  <Text style={styles.btnText}>
                    {acceptMutation.isPending ? 'Accepting...' : `Accept (${formatPaiseToInr(item.currentPricePaise)})`}
                  </Text>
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
  banner: { backgroundColor: THEME_TOKENS.colors.primaryLight, padding: 8, borderRadius: 8, marginBottom: 10 },
  bannerText: { color: THEME_TOKENS.colors.primaryDark, fontSize: 12, fontWeight: '600', textAlign: 'center' },
  searchInput: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 10, padding: 10, marginBottom: 8 },
  filterBar: { flexGrow: 0, marginBottom: 8 },
  sortRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 10, alignItems: 'center' },
  chip: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: 999, backgroundColor: THEME_TOKENS.colors.surfaceMuted, marginRight: 6 },
  chipActive: { backgroundColor: THEME_TOKENS.colors.primary },
  chipText: { fontSize: 11, color: THEME_TOKENS.colors.textSecondary, textTransform: 'capitalize' },
  chipTextActive: { color: '#FFFFFF', fontWeight: '600' },
  refreshBtn: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: 8, borderWidth: 1, borderColor: THEME_TOKENS.colors.border, backgroundColor: '#fff' },
  refreshText: { fontSize: 11, fontWeight: '700', color: THEME_TOKENS.colors.primary },
  card: { backgroundColor: '#FFFFFF', borderRadius: 12, padding: 14, marginBottom: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 },
  badge: { fontSize: 11, fontWeight: '700', color: THEME_TOKENS.colors.primary, backgroundColor: THEME_TOKENS.colors.primaryLight, paddingHorizontal: 8, paddingVertical: 3, borderRadius: 6 },
  price: { fontSize: 18, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary },
  title: { fontSize: 15, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary, marginBottom: 4 },
  desc: { fontSize: 13, color: THEME_TOKENS.colors.textSecondary, marginBottom: 8 },
  meta: { fontSize: 11, color: THEME_TOKENS.colors.textMuted, marginBottom: 10 },
  btnRow: { flexDirection: 'row', justifyContent: 'flex-end', gap: 8 },
  outlineBtn: { borderWidth: 1, borderColor: THEME_TOKENS.colors.primary, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 8 },
  outlineBtnText: { color: THEME_TOKENS.colors.primary, fontWeight: '600', fontSize: 12 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 14, paddingVertical: 8, borderRadius: 8 },
  btnText: { color: '#FFFFFF', fontWeight: '600', fontSize: 12 },
  empty: { textAlign: 'center', marginTop: 40, color: THEME_TOKENS.colors.textMuted },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 12, textAlign: 'center' },
  feedback: { color: THEME_TOKENS.colors.primaryDark, fontWeight: '600', marginBottom: 8, fontSize: 12 },
});
