import React, { useState } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { router } from 'expo-router';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { BRANDING, THEME_TOKENS } from '@campus-connect/config';

export default function LoginScreen() {
  const { signInWithToken } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onLogin = async () => {
    if (!email.trim() || !password) {
      setError('Email and password are required.');
      return;
    }
    try {
      setSubmitting(true);
      setError(null);
      const res: any = await apiFetch('/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email: email.trim(), password }),
        skipAuthRefresh: true,
      });
      await signInWithToken(res.accessToken || res.token, res.refreshToken);
      router.replace('/(tabs)/explore');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <View style={styles.container}>
      <Text style={styles.brand}>{BRANDING.appName}</Text>
      <Text style={styles.sub}>{BRANDING.tagline}</Text>

      <TextInput
        testID="login-email-input"
        style={styles.input}
        placeholder="College Email"
        autoCapitalize="none"
        keyboardType="email-address"
        value={email}
        onChangeText={setEmail}
      />
      <TextInput
        testID="login-password-input"
        style={styles.input}
        placeholder="Password"
        secureTextEntry
        value={password}
        onChangeText={setPassword}
      />
      {error && <Text style={styles.err}>{error}</Text>}

      <Pressable testID="login-submit-btn" style={[styles.btn, submitting && styles.btnDisabled]} onPress={onLogin} disabled={submitting}>
        <Text style={styles.btnText}>{submitting ? 'Signing In...' : 'Sign In'}</Text>
      </Pressable>

      <Pressable onPress={() => router.push('/(auth)/register')} style={styles.linkWrap}>
        <Text style={styles.link}>Need an account? Register with Invite Code</Text>
      </Pressable>
      <Pressable onPress={() => router.push('/(auth)/forgot-password')} style={styles.linkWrap}>
        <Text style={styles.linkMuted}>Forgot password?</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: THEME_TOKENS.colors.background },
  brand: { fontSize: 28, fontWeight: '800', color: THEME_TOKENS.colors.primary, textAlign: 'center' },
  sub: { fontSize: 14, color: THEME_TOKENS.colors.textSecondary, textAlign: 'center', marginBottom: 24 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 10, padding: 12, marginBottom: 12 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 14, borderRadius: 10, alignItems: 'center' },
  btnDisabled: { opacity: 0.6 },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 15 },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 10, textAlign: 'center', fontWeight: '600' },
  linkWrap: { marginTop: 14 },
  link: { color: THEME_TOKENS.colors.primary, textAlign: 'center', fontWeight: '600' },
  linkMuted: { color: THEME_TOKENS.colors.textMuted, textAlign: 'center', fontSize: 13 },
});
