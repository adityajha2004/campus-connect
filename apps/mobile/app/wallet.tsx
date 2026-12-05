import React from 'react';
import { FlatList, RefreshControl, View } from 'react-native';
import { router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { labelFor } from '@campus-connect/config';
import type { CurrentUser, LedgerTransactionItem } from '@campus-connect/shared-types';
import { apiFetch } from '../src/services/api';
import { AppText, Banner, Card, CardSkeleton, EmptyState, Row } from '../src/components/ui';
import { useTheme } from '../src/theme/ThemeProvider';
import { inr, relativeTime } from '../src/lib/format';

export default function WalletScreen() {
  const t = useTheme();
  const meQ = useQuery({ queryKey: ['me'], queryFn: () => apiFetch<CurrentUser>('/users/me') });
  const txQ = useQuery({ queryKey: ['transactions'], queryFn: () => apiFetch<{ items: LedgerTransactionItem[] }>('/transactions?limit=200') });

  return (
    <FlatList
      style={{ backgroundColor: t.colors.background }}
      contentContainerStyle={{ padding: 16, paddingBottom: 40 }}
      data={txQ.data?.items || []}
      keyExtractor={(i) => i.id}
      refreshControl={<RefreshControl refreshing={txQ.isRefetching} onRefresh={() => (txQ.refetch(), meQ.refetch())} tintColor={t.colors.primary} />}
      ListHeaderComponent={
        <>
          <Card style={{ backgroundColor: t.colors.primary, borderColor: t.colors.primary }}>
            <AppText variant="micro" style={{ color: t.colors.onPrimary, opacity: 0.8 }}>
              AVAILABLE (SIMULATED)
            </AppText>
            <AppText variant="display" style={{ color: t.colors.onPrimary, fontSize: 34, marginTop: 4 }}>
              {inr(meQ.data?.simulatedBalancePaise)}
            </AppText>
          </Card>
          <Banner tone="neutral" icon="information-circle-outline" message="CampusConnect balances are simulated for this pilot — no real money moves and nothing can be withdrawn." />
          <AppText variant="heading" style={{ marginBottom: 10 }}>
            Activity
          </AppText>
        </>
      }
      renderItem={({ item }) => {
        const credit = item.entryType === 'CREDIT';
        return (
          <Card onPress={item.orderId ? () => router.push(`/orders/${item.orderId}`) : undefined}>
            <Row gap={12}>
              <View style={{ width: 38, height: 38, borderRadius: 12, backgroundColor: credit ? t.colors.successLight : t.colors.surfaceMuted, alignItems: 'center', justifyContent: 'center' }}>
                <Ionicons name={credit ? 'arrow-down' : 'arrow-up'} size={18} color={credit ? t.colors.success : t.colors.textSecondary} />
              </View>
              <View style={{ flex: 1 }}>
                <AppText variant="bodyStrong" numberOfLines={1} style={{ fontSize: 14 }}>
                  {labelFor(item.transactionType.replace(/^SETTLEMENT_/, ''))}
                </AppText>
                <AppText variant="caption" tone="muted">
                  {relativeTime(item.createdAt)}
                </AppText>
              </View>
              <AppText variant="bodyStrong" tone={credit ? 'success' : 'primary'}>
                {credit ? '+' : '−'}
                {inr(item.amountPaise)}
              </AppText>
            </Row>
          </Card>
        );
      }}
      ListEmptyComponent={txQ.isLoading ? <CardSkeleton /> : <EmptyState icon="receipt-outline" title="No activity yet" />}
    />
  );
}
