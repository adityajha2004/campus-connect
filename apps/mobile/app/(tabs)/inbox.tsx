import React from 'react';
import { FlatList, RefreshControl, View } from 'react-native';
import { router } from 'expo-router';
import { useQuery } from '@tanstack/react-query';
import type { Conversation } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { AppText, Avatar, Card, CardSkeleton, EmptyState, ErrorState, Row, StatusPill } from '../../src/components/ui';
import { useTheme } from '../../src/theme/ThemeProvider';
import { relativeTime } from '../../src/lib/format';

export default function InboxScreen() {
  const { user, realtimeConnected } = useAuth();
  const t = useTheme();
  const { data, isLoading, error, refetch, isRefetching } = useQuery({
    queryKey: ['conversations'],
    queryFn: () => apiFetch<{ items: Conversation[] }>('/conversations'),
  });

  return (
    <FlatList
      style={{ backgroundColor: t.colors.background }}
      contentContainerStyle={{ padding: 16, paddingBottom: 40 }}
      data={data?.items || []}
      keyExtractor={(c) => c.id}
      refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={refetch} tintColor={t.colors.primary} />}
      ListHeaderComponent={
        <Row gap={6} style={{ marginBottom: 12 }}>
          <View style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: realtimeConnected ? t.colors.success : t.colors.textMuted }} />
          <AppText variant="caption" tone="muted">
            {realtimeConnected ? 'Live updates on' : 'Reconnecting…'}
          </AppText>
        </Row>
      }
      renderItem={({ item }) => {
        const unread = Number(item.unreadCount || 0);
        const mine = item.lastMessageSenderId === user?.id;
        return (
          <Card testID={`conv-item-${item.id}`} onPress={() => router.push(`/chat/${item.id}`)}>
            <Row gap={12}>
              <Avatar uri={item.otherUserAvatarUrl} name={item.otherUserName} size={48} />
              <View style={{ flex: 1 }}>
                <Row style={{ justifyContent: 'space-between' }}>
                  <AppText variant="bodyStrong" numberOfLines={1} style={{ flex: 1 }}>
                    {item.otherUserName}
                  </AppText>
                  <AppText variant="micro" tone={unread ? 'brand' : 'muted'}>
                    {relativeTime(item.lastMessageAt || item.createdAt)}
                  </AppText>
                </Row>
                <AppText variant="caption" tone="muted" numberOfLines={1}>
                  {item.serviceTitle}
                </AppText>
                <Row style={{ justifyContent: 'space-between', marginTop: 4 }}>
                  <AppText variant="caption" tone={unread ? 'primary' : 'secondary'} numberOfLines={1} style={{ flex: 1, fontWeight: unread ? '700' : '500' }}>
                    {item.lastMessageBody ? `${mine ? 'You: ' : ''}${item.lastMessageBody}` : 'Say hello 👋'}
                  </AppText>
                  {unread ? (
                    <View style={{ backgroundColor: t.colors.primary, borderRadius: 10, minWidth: 20, paddingHorizontal: 6, alignItems: 'center' }}>
                      <AppText variant="micro" tone="inverse">
                        {unread}
                      </AppText>
                    </View>
                  ) : (
                    <StatusPill status={item.orderStatus} />
                  )}
                </Row>
              </View>
            </Row>
          </Card>
        );
      }}
      ListEmptyComponent={
        isLoading ? (
          <CardSkeleton />
        ) : error ? (
          <ErrorState error={error} onRetry={refetch} />
        ) : (
          <EmptyState
            icon="chatbubbles-outline"
            title="No conversations yet"
            message="A private chat opens automatically once both sides confirm a booking."
          />
        )
      }
    />
  );
}
