import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { router } from 'expo-router';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { BRANDING, THEME_TOKENS } from '@campus-connect/config';

export default function RegisterScreen() {
  const { signInWithToken } = useAuth();
  const [displayName, setDisplayName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [collegeId, setCollegeId] = useState('11111111-1111-4111-8111-111111111101');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const { data: colleges } = useQuery({
    queryKey: ['colleges'],
    queryFn: () => apiFetch<{ items: any[] }>('/colleges'),
  });

  const onRegister = async () => {
    try {
      setSubmitting(true);
      setError(null);
      const res: any = await apiFetch('/auth/register', {
        method: 'POST',
        body: JSON.stringify({
          displayName,
          email,
          password,
          collegeId,
          inviteCode: inviteCode.trim(),
        }),
      });
      await signInWithToken(res.token);
      router.replace('/(tabs)/profile');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.container}>
      <Text style={styles.brand}>{BRANDING.appName}</Text>
      <Text style={styles.sub}>Create your invited demonstration student account</Text>

      <Text style={styles.label}>Display Name</Text>
      <TextInput style={styles.input} value={displayName} onChangeText={setDisplayName} placeholder="e.g., Aarav Sharma" />

      <Text style={styles.label}>Email</Text>
      <TextInput style={styles.input} value={email} onChangeText={setEmail} autoCapitalize="none" placeholder="student@nit-demo.edu.in" />

      <Text style={styles.label}>Password (min 8 characters)</Text>
      <TextInput style={styles.input} value={password} onChangeText={setPassword} secureTextEntry placeholder="••••••••" />

      <Text style={styles.label}>Demonstration Invite Code (Required)</Text>
      <TextInput style={styles.input} value={inviteCode} onChangeText={setInviteCode} autoCapitalize="characters" placeholder="Issued by admin" />

      <Text style={styles.label}>Select Fictional College</Text>
      <View style={styles.colList}>
        {(colleges?.items || []).map((c) => (
          <Pressable key={c.id} onPress={() => setCollegeId(c.id)} style={[styles.chip, collegeId === c.id && styles.chipActive]}>
            <Text style={[styles.chipText, collegeId === c.id && { color: '#fff' }]}>{c.short_name} — {c.city}</Text>
          </Pressable>
        ))}
      </View>

      {error && <Text style={styles.err}>{error}</Text>}
      <Pressable style={styles.btn} onPress={onRegister} disabled={submitting}>
        <Text style={styles.btnText}>{submitting ? 'Creating Account...' : 'Register'}</Text>
      </Pressable>
      <Pressable onPress={() => router.replace('/(auth)/login')} style={{ marginTop: 14 }}>
        <Text style={styles.link}>Already registered? Sign in</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flexGrow: 1, justifyContent: 'center', padding: 24, backgroundColor: THEME_TOKENS.colors.background },
  brand: { fontSize: 26, fontWeight: '800', color: THEME_TOKENS.colors.primary, textAlign: 'center' },
  sub: { fontSize: 13, color: THEME_TOKENS.colors.textSecondary, textAlign: 'center', marginBottom: 20 },
  label: { fontSize: 12, fontWeight: '600', color: THEME_TOKENS.colors.textSecondary, marginBottom: 4 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 10, padding: 12, marginBottom: 12 },
  colList: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 14 },
  chip: { paddingHorizontal: 10, paddingVertical: 8, borderRadius: 8, backgroundColor: THEME_TOKENS.colors.surfaceMuted },
  chipActive: { backgroundColor: THEME_TOKENS.colors.primary },
  chipText: { fontSize: 12, color: THEME_TOKENS.colors.textPrimary, fontWeight: '600' },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 14, borderRadius: 10, alignItems: 'center' },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 15 },
  link: { color: THEME_TOKENS.colors.primary, textAlign: 'center', fontWeight: '600' },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 10, textAlign: 'center' },
});
