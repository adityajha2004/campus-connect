import React from 'react';
import { Redirect } from 'expo-router';
import { useAuth } from '../src/providers/AppProviders';
import { LoadingState } from '../src/components/ui';

export default function Index() {
  const { token, loading } = useAuth();
  if (loading) return <LoadingState />;
  return <Redirect href={token ? '/(tabs)/explore' : '/(auth)/welcome'} />;
}
