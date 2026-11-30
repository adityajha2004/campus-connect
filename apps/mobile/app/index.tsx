import React from 'react';
import { ActivityIndicator, View } from 'react-native';
import { Redirect } from 'expo-router';
import { THEME_TOKENS } from '@campus-connect/config';
import { useAuth } from '../src/providers/AppProviders';

export default function Index() {
  const { token, loading } = useAuth();
  if (loading) {
    return (
      <View style={{ flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: THEME_TOKENS.colors.background }}>
        <ActivityIndicator size="large" color={THEME_TOKENS.colors.primary} />
      </View>
    );
  }
  return <Redirect href={token ? '/(tabs)/explore' : '/(auth)/welcome'} />;
}
