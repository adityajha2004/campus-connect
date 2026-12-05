import React from 'react';
import { FlatList, RefreshControl, View } from 'react-native';
import { Stack, router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { NotificationItem } from '@campus-connect/shared-types';
import { apiFetch } from '../src/services/api';
import { routeForNotificationData } from '../src/services/push';
import { AppText, Button, Card, CardSkeleton, EmptyState, Row } from '../src/components/ui';
import { useTheme } from '../src/theme/ThemeProvider';
import { relativeTime } from '../src/lib/format';

type IconName = React.ComponentProps<typeof Ionicons>['name'];

function iconFor(eventType: string): IconName {
  if (eventType.includes('MESSAGE')) return 'chatbubble-ellipses';
  if (eventType.includes('REVIEW')) return 'star';
  if (eventType.includes('DISPUTE')) return 'alert-circle';
  if (eventType.includes('SETTLE') || eventType.includes('CONFIRM')) return 'checkmark-circle';
  if (eventType.includes('PRICE')) return 'trending-up';
  if (eventType.includes('VERIFICATION')) return 'shield-checkmark';
  if (eventType.includes('INVITATION')) return 'mail';
  if (eventType.includes('EXPIRED')) return 'time';
  return 'notifications';
}

export default function NotificationsScreen() {
  const t = useTheme();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ['notifications'], queryFn: () => apiFetch<{ unreadCount: number; items: NotificationItem[] }>('/notifications?limit=100') });
  const readAll = useMutation({
    mutationFn: () => apiFetch('/notifications/read-all', { method: 'POST' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  });
  const readOne = useMutation({
    mutationFn: (nid: string) => apiFetch(`/notifications/${nid}/read`, { method: 'POST' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  });

  return (
    <>
      <Stack.Screen
        options={{
          headerRight: () =>
            q.data?.unreadCount ? <Button title="Mark all read" size="sm" variant="ghost" onPress={() => readAll.mutate()} /> : null,
        }}
      />
      <FlatList
        style={{ backgroundColor: t.colors.background }}
        contentContainerStyle={{ padding: 16, paddingBottom: 40 }}
        data={q.data?.items || []}
        keyExtractor={(n) => n.id}
        refreshControl={<RefreshControl refreshing={q.isRefetching} onRefresh={q.refetch} tintColor={t.colors.primary} />}
        renderItem={({ item }) => (
          <Card
            onPress={() => {
              if (!item.isRead) readOne.mutate(item.id);
              const route = routeForNotificationData(item.payload);
              if (route && route !== '/notifications') router.push(route as never);
            }}
            style={!item.isRead ? { borderColor: t.colors.primary, backgroundColor: t.colors.primaryLight } : undefined}
          >
            <Row gap={12} style={{ alignItems: 'flex-start' }}>
              <View style={{ width: 36, height: 36, borderRadius: 12, backgroundColor: t.colors.surface, alignItems: 'center', justifyContent: 'center' }}>
                <Ionicons name={iconFor(item.eventType)} size={18} color={t.colors.primary} />
              </View>
              <View style={{ flex: 1 }}>
                <Row style={{ justifyContent: 'space-between' }}>
                  <AppText variant="bodyStrong" style={{ flex: 1, fontSize: 14 }}>
                    {item.title}
                  </AppText>
                  <AppText variant="micro" tone="muted">
                    {relativeTime(item.createdAt)}
                  </AppText>
                </Row>
                <AppText variant="caption" tone="secondary" style={{ marginTop: 2 }}>
                  {item.body}
                </AppText>
              </View>
            </Row>
          </Card>
        )}
        ListEmptyComponent={q.isLoading ? <CardSkeleton /> : <EmptyState icon="notifications-off-outline" title="You're all caught up" />}
      />
    </>
  );
}
