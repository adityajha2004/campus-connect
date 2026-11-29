import React from 'react';
import { Tabs } from 'expo-router';
import { THEME_TOKENS } from '@campus-connect/config';

export default function TabsLayout() {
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
      <Tabs.Screen name="inbox" options={{ title: 'Inbox' }} />
      <Tabs.Screen name="profile" options={{ title: 'Profile' }} />
    </Tabs>
  );
}
