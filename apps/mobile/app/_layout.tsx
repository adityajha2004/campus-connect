import React, { useEffect } from 'react';
import { ActivityIndicator, View } from 'react-native';
import { Stack, router, useSegments } from 'expo-router';
import { THEME_TOKENS } from '@campus-connect/config';
import { AppProviders, useAuth } from '../src/providers/AppProviders';

function AuthNavigationGuard({ children }: { children: React.ReactNode }) {
  const { token, loading } = useAuth();
  const segments = useSegments();

  useEffect(() => {
    if (loading) return;
    const inAuthGroup = segments[0] === '(auth)';
    if (!token && !inAuthGroup) {
      router.replace('/(auth)/welcome');
    } else if (token && inAuthGroup) {
      router.replace('/(tabs)/explore');
    }
  }, [token, loading, segments]);

  if (loading) {
    return (
      <View style={{ flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: THEME_TOKENS.colors.background }}>
        <ActivityIndicator size="large" color={THEME_TOKENS.colors.primary} />
      </View>
    );
  }

  return <>{children}</>;
}

export default function RootLayout() {
  return (
    <AppProviders>
      <AuthNavigationGuard>
        <Stack screenOptions={{ headerShown: false }} />
      </AuthNavigationGuard>
    </AppProviders>
  );
}
