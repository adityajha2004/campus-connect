import React, { useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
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
  const [skillsText, setSkillsText] = useState('python, calculus');
  const [collegeId, setCollegeId] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const { data: colleges, isLoading: loadingColleges, refetch } = useQuery({
    queryKey: ['colleges'],
    queryFn: () => apiFetch<{ items: any[] }>('/colleges'),
  });

  useEffect(() => {
    if (!collegeId && colleges?.items?.length) {
      setCollegeId(colleges.items[0].id);
    }
  }, [collegeId, colleges]);

  const onRegister = async () => {
    if (displayName.trim().length < 2) return setError('Display name must be at least 2 characters.');
    if (!email.includes('@')) return setError('Enter a valid email address.');
    if (password.length < 8) return setError('Password must be at least 8 characters.');
    if (!inviteCode.trim()) return setError('An invitation code is required.');
    if (!collegeId) return setError('Select a fictional institution.');

    try {
      setSubmitting(true);
      setError(null);
      const res: any = await apiFetch('/auth/register', {
        method: 'POST',
        body: JSON.stringify({
          displayName: displayName.trim(),
          email: email.trim(),
          password,
          collegeId,
          inviteCode: inviteCode.trim(),
          skills: skillsText.split(',').map((s) => s.trim()).filter(Boolean),
        }),
        skipAuthRefresh: true,
      });
      await signInWithToken(res.accessToken || res.token, res.refreshToken);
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
      <TextInput testID="reg-name-input" style={styles.input} value={displayName} onChangeText={setDisplayName} placeholder="e.g., Aarav Sharma" />

      <Text style={styles.label}>Email</Text>
      <TextInput testID="reg-email-input" style={styles.input} value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" placeholder="student@nit-demo.edu.in" />

      <Text style={styles.label}>Password (min 8 characters)</Text>
      <TextInput testID="reg-password-input" style={styles.input} value={password} onChangeText={setPassword} secureTextEntry placeholder="••••••••" />

      <Text style={styles.label}>Demonstration Invite Code (Required)</Text>
      <TextInput testID="reg-invite-input" style={styles.input} value={inviteCode} onChangeText={setInviteCode} autoCapitalize="characters" placeholder="Issued by admin" />

      <Text style={styles.label}>Skills (comma separated)</Text>
      <TextInput testID="reg-skills-input" style={styles.input} value={skillsText} onChangeText={setSkillsText} placeholder="python, calculus, design" />

      <Text style={styles.label}>Select Fictional College</Text>
      {loadingColleges ? (
        <ActivityIndicator color={THEME_TOKENS.colors.primary} style={{ marginVertical: 10 }} />
      ) : (colleges?.items || []).length === 0 ? (
        <Pressable onPress={() => refetch()} style={{ marginBottom: 12 }}>
          <Text style={styles.link}>Could not load colleges — tap to retry</Text>
        </Pressable>
      ) : (
        <View style={styles.colList}>
          {(colleges?.items || []).map((c) => (
            <Pressable
              key={c.id}
              testID={`college-chip-${c.shortName || c.short_name}`}
              onPress={() => setCollegeId(c.id)}
              style={[styles.chip, collegeId === c.id && styles.chipActive]}
            >
              <Text style={[styles.chipText, collegeId === c.id && { color: '#fff' }]}>
                {c.shortName || c.short_name} — {c.city}
              </Text>
            </Pressable>
          ))}
        </View>
      )}

      {error && <Text style={styles.err}>{error}</Text>}
      <Pressable testID="reg-submit-btn" style={[styles.btn, submitting && styles.btnDisabled]} onPress={onRegister} disabled={submitting}>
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
  btnDisabled: { opacity: 0.6 },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 15 },
  link: { color: THEME_TOKENS.colors.primary, textAlign: 'center', fontWeight: '600' },
  err: { color: THEME_TOKENS.colors.danger, marginBottom: 10, textAlign: 'center', fontWeight: '600' },
});
