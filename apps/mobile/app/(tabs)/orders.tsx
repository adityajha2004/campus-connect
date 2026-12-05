import React, { useState } from 'react';
import { FlatList, RefreshControl } from 'react-native';
import { router } from 'expo-router';
import { useQuery } from '@tanstack/react-query';
import type { Order } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { CardSkeleton, Chip, EmptyState, ErrorState, Row, Segmented } from '../../src/components/ui';
import { OrderCard, nextStepFor } from '../../src/components/cards';
import { useTheme } from '../../src/theme/ThemeProvider';

const TERMINAL = new Set(['SETTLED', 'REFUNDED', 'CANCELLED', 'EXPIRED']);

export default function OrdersScreen() {
  const { user } = useAuth();
  const t = useTheme();
  const [tab, setTab] = useState<'active' | 'history'>('active');
  const [role, setRole] = useState<'all' | 'requester' | 'provider'>('all');

  const { data, isLoading, error, refetch, isRefetching } = useQuery({
    queryKey: ['orders'],
    queryFn: () => apiFetch<{ items: Order[] }>('/orders?limit=100'),
  });

  const all = data?.items || [];
  const needsAction = all.filter((o) => {
    const s = nextStepFor(o, user?.id);
    return !TERMINAL.has(o.status) && s && !/^Waiting|Under admin|in progress|Booked/.test(s);
  }).length;
  const items = all
    .filter((o) => (tab === 'active' ? !TERMINAL.has(o.status) : TERMINAL.has(o.status)))
    .filter((o) => role === 'all' || (role === 'requester' ? o.requesterId === user?.id : o.providerId === user?.id));

  return (
    <FlatList
      style={{ backgroundColor: t.colors.background }}
      contentContainerStyle={{ padding: 16, paddingBottom: 40 }}
      data={items}
      keyExtractor={(o) => o.id}
      refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={refetch} tintColor={t.colors.primary} />}
      ListHeaderComponent={
        <>
          <Segmented
            options={[
              { value: 'active', label: 'Active', badge: needsAction || undefined },
              { value: 'history', label: 'History' },
            ]}
            value={tab}
            onChange={setTab}
          />
          <Row>
            <Chip label="All" selected={role === 'all'} onPress={() => setRole('all')} />
            <Chip label="I requested" icon="person-outline" selected={role === 'requester'} onPress={() => setRole('requester')} />
            <Chip label="I'm providing" icon="construct-outline" selected={role === 'provider'} onPress={() => setRole('provider')} />
          </Row>
        </>
      }
      renderItem={({ item }) => <OrderCard order={item} viewerId={user?.id} onPress={() => router.push(`/orders/${item.id}`)} />}
      ListEmptyComponent={
        isLoading ? (
          <CardSkeleton />
        ) : error ? (
          <ErrorState error={error} onRetry={refetch} />
        ) : (
          <EmptyState
            icon={tab === 'active' ? 'briefcase-outline' : 'archive-outline'}
            title={tab === 'active' ? 'No active orders' : 'No past orders'}
            message={tab === 'active' ? 'Accept a request or post one — bookings show up here.' : 'Completed and cancelled orders are kept here.'}
            action={tab === 'active' ? 'Explore requests' : undefined}
            onAction={() => router.push('/(tabs)/explore')}
          />
        )
      }
    />
  );
}
