import React from 'react';
import { Tabs, router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import type { Conversation, NotificationItem } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { useTheme } from '../../src/theme/ThemeProvider';
import { IconButton } from '../../src/components/ui';

type IconName = React.ComponentProps<typeof Ionicons>['name'];

function tabIcon(active: IconName, inactive: IconName) {
  return ({ color, focused, size }: { color: string; focused: boolean; size: number }) => (
    <Ionicons name={focused ? active : inactive} size={size} color={color} />
  );
}

export default function TabsLayout() {
  const { token } = useAuth();
  const t = useTheme();
  const { data: convs } = useQuery({
    queryKey: ['conversations'],
    enabled: !!token,
    queryFn: () => apiFetch<{ items: Conversation[] }>('/conversations'),
  });
  const { data: notifs } = useQuery({
    queryKey: ['notifications'],
    enabled: !!token,
    queryFn: () => apiFetch<{ unreadCount: number; items: NotificationItem[] }>('/notifications'),
  });

  const unreadMessages = (convs?.items || []).reduce((acc, c) => acc + (Number(c.unreadCount) || 0), 0);
  const unreadNotifs = Number(notifs?.unreadCount || 0);
  const bell = () => (
    <IconButton icon="notifications-outline" label="Notifications" badge={unreadNotifs} onPress={() => router.push('/notifications')} />
  );

  return (
    <Tabs
      screenOptions={{
        tabBarActiveTintColor: t.colors.primary,
        tabBarInactiveTintColor: t.colors.textMuted,
        tabBarStyle: { backgroundColor: t.colors.surface, borderTopColor: t.colors.border, height: 60, paddingBottom: 8, paddingTop: 6 },
        tabBarLabelStyle: { fontSize: 11, fontWeight: '600' },
        headerStyle: { backgroundColor: t.colors.surface },
        headerShadowVisible: false,
        headerTitleStyle: { fontWeight: '800', color: t.colors.textPrimary, fontSize: 20 },
        headerTitleAlign: 'left',
        headerRight: bell,
        headerRightContainerStyle: { paddingRight: 12 },
        sceneStyle: { backgroundColor: t.colors.background },
      } as never}
    >
      <Tabs.Screen name="explore" options={{ title: 'Explore', tabBarIcon: tabIcon('compass', 'compass-outline') }} />
      <Tabs.Screen name="post" options={{ title: 'Post', tabBarIcon: tabIcon('add-circle', 'add-circle-outline') }} />
      <Tabs.Screen name="orders" options={{ title: 'Orders', tabBarIcon: tabIcon('briefcase', 'briefcase-outline') }} />
      <Tabs.Screen
        name="inbox"
        options={{
          title: 'Inbox',
          tabBarIcon: tabIcon('chatbubbles', 'chatbubbles-outline'),
          tabBarBadge: unreadMessages > 0 ? unreadMessages : undefined,
        }}
      />
      <Tabs.Screen name="profile" options={{ title: 'Profile', tabBarIcon: tabIcon('person-circle', 'person-circle-outline') }} />
    </Tabs>
  );
}
