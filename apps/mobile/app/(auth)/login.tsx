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
  const [error, setError] = useState<string | null>(null);

  const onLogin = async () => {
    try {
      setError(null);
      const res: any = await apiFetch('/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      });
      await signInWithToken(res.token);
      router.replace('/(tabs)/explore');
    } catch (e: any) {
      setError(e.message);
    }
  };

  return (
    <View style={styles.container}>
      <Text style={styles.brand}>{BRANDING.appName}</Text>
      <Text style={styles.sub}>{BRANDING.tagline}</Text>
      <TextInput style={styles.input} placeholder="College Email" autoCapitalize="none" value={email} onChangeText={setEmail} />
      <TextInput style={styles.input} placeholder="Password" secureTextEntry value={password} onChangeText={setPassword} />
      {error && <Text style={styles.err}>{error}</Text>}
      <Pressable style={styles.btn} onPress={onLogin}><Text style={styles.btnText}>Sign In</Text></Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: THEME_TOKENS.colors.background },
  brand: { fontSize: 28, fontWeight: '800', color: THEME_TOKENS.colors.primary, textAlign: 'center' },
  sub: { fontSize: 14, color: THEME_TOKENS.colors.textSecondary, textAlign: 'center', marginBottom: 24 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 10, padding: 12, marginBottom: 12 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 14, borderRadius: 10, alignItems: 'center' },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 15 },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 10, textAlign: 'center' },
});
