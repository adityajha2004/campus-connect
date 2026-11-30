import React from 'react';
import { Tabs } from 'expo-router';
import { useQuery } from '@tanstack/react-query';
import { THEME_TOKENS } from '@campus-connect/config';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';

export default function TabsLayout() {
  const { token } = useAuth();
  const { data: convs } = useQuery({
    queryKey: ['conversations'],
    enabled: !!token,
    queryFn: () => apiFetch<{ items: any[] }>('/conversations'),
  });
  const { data: notifs } = useQuery({
    queryKey: ['notifications'],
    enabled: !!token,
    queryFn: () => apiFetch<{ unreadCount: number; items: any[] }>('/notifications'),
  });

  const unreadMessages = (convs?.items || []).reduce((acc, c) => acc + (Number(c.unreadCount) || 0), 0);
  const unreadNotifs = Number(notifs?.unreadCount || 0);

  return (
    <Tabs
      screenOptions={{
        tabBarActiveTintColor: THEME_TOKENS.colors.primary,
        tabBarInactiveTintColor: THEME_TOKENS.colors.textMuted,
        headerStyle: { backgroundColor: THEME_TOKENS.colors.surface },
        headerTitleStyle: { fontWeight: '700', color: THEME_TOKENS.colors.textPrimary },
      }}
    >
      <Tabs.Screen name="explore" options={{ title: 'Explore' }} />
      <Tabs.Screen name="post" options={{ title: 'Post' }} />
      <Tabs.Screen name="orders" options={{ title: 'Orders' }} />
      <Tabs.Screen
        name="inbox"
        options={{
          title: 'Inbox',
          tabBarBadge: unreadMessages > 0 ? unreadMessages : undefined,
        }}
      />
      <Tabs.Screen
        name="profile"
        options={{
          title: 'Profile',
          tabBarBadge: unreadNotifs > 0 ? unreadNotifs : undefined,
        }}
      />
    </Tabs>
  );
}
