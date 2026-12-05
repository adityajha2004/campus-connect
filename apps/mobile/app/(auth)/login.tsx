import React, { useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable } from 'react-native';
import { router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { loginSchema } from '@campus-connect/validation';
import type { AuthSessionResponse } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { AppText, Banner, Button, Screen, TextField } from '../../src/components/ui';
import { useTheme } from '../../src/theme/ThemeProvider';

export default function LoginScreen() {
  const { signInWithToken } = useAuth();
  const t = useTheme();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const onLogin = async () => {
    const parsed = loginSchema.safeParse({ email: email.trim(), password });
    if (!parsed.success) return setError('Enter a valid email and your password.');
    try {
      setBusy(true);
      setError(null);
      const res = await apiFetch<AuthSessionResponse>('/auth/login', {
        method: 'POST',
        body: JSON.stringify(parsed.data),
        skipAuthRefresh: true,
      });
      await signInWithToken(res.accessToken || res.token, res.refreshToken);
      router.replace('/(tabs)/explore');
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Sign in failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <Screen edges={['top', 'bottom']} contentStyle={{ paddingTop: 24 }}>
        <Pressable onPress={() => router.back()} hitSlop={10} style={{ marginBottom: 20 }}>
          <Ionicons name="arrow-back" size={24} color={t.colors.textPrimary} />
        </Pressable>
        <AppText variant="title">Welcome back</AppText>
        <AppText variant="body" tone="secondary" style={{ marginTop: 6, marginBottom: 24 }}>
          Sign in to pick up where you left off.
        </AppText>
        {error ? <Banner tone="danger" icon="alert-circle" message={error} /> : null}
        <TextField
          testID="login-email-input"
          label="Email"
          icon="mail-outline"
          value={email}
          onChangeText={setEmail}
          autoCapitalize="none"
          keyboardType="email-address"
          autoComplete="email"
          placeholder="you@college.edu"
        />
        <TextField
          testID="login-password-input"
          label="Password"
          icon="lock-closed-outline"
          value={password}
          onChangeText={setPassword}
          secureTextEntry={!showPw}
          autoComplete="password"
          placeholder="Your password"
          onSubmitEditing={onLogin}
          right={
            <Pressable onPress={() => setShowPw((v) => !v)} hitSlop={8}>
              <Ionicons name={showPw ? 'eye-off-outline' : 'eye-outline'} size={18} color={t.colors.textMuted} />
            </Pressable>
          }
        />
        <Pressable onPress={() => router.push('/(auth)/forgot-password')} style={{ alignSelf: 'flex-end', marginBottom: 20 }}>
          <AppText variant="caption" tone="brand">
            Forgot password?
          </AppText>
        </Pressable>
        <Button testID="login-submit-btn" title="Sign in" size="lg" loading={busy} onPress={onLogin} full />
        <Pressable onPress={() => router.replace('/(auth)/register')} style={{ marginTop: 22, alignItems: 'center' }}>
          <AppText variant="caption" tone="secondary">
            New here? <AppText variant="caption" tone="brand">Create an account</AppText>
          </AppText>
        </Pressable>
      </Screen>
    </KeyboardAvoidingView>
  );
}
