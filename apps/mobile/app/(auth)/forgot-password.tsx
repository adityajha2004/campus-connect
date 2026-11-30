import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput } from 'react-native';
import { router } from 'expo-router';
import { apiFetch } from '../../src/services/api';
import { THEME_TOKENS } from '@campus-connect/config';

export default function ForgotPasswordScreen() {
  const [email, setEmail] = useState('');
  const [resetToken, setResetToken] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const requestReset = async () => {
    try {
      setBusy(true);
      setError(null);
      const res: any = await apiFetch('/auth/password-reset/request', {
        method: 'POST',
        body: JSON.stringify({ email: email.trim() }),
        skipAuthRefresh: true,
      });
      setStatusMsg(res.message);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const confirmReset = async () => {
    try {
      setBusy(true);
      setError(null);
      await apiFetch('/auth/password-reset/confirm', {
        method: 'POST',
        body: JSON.stringify({ resetToken: resetToken.trim(), newPassword }),
        skipAuthRefresh: true,
      });
      setStatusMsg('Password updated! You can now sign in with your new password.');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.container}>
      <Text style={styles.heading}>Password Recovery</Text>
      <Text style={styles.sub}>Request a single-use recovery token, then confirm your new password.</Text>

      <TextInput style={styles.input} placeholder="Account Email" autoCapitalize="none" value={email} onChangeText={setEmail} />
      <Pressable style={styles.btn} onPress={requestReset} disabled={busy}>
        <Text style={styles.btnText}>Request Reset Instructions</Text>
      </Pressable>

      <Text style={styles.section}>Confirm Recovery Token</Text>
      <TextInput style={styles.input} placeholder="Single-use reset token" value={resetToken} onChangeText={setResetToken} />
      <TextInput style={styles.input} placeholder="New Password (min 8 chars)" secureTextEntry value={newPassword} onChangeText={setNewPassword} />
      <Pressable style={[styles.btn, { backgroundColor: THEME_TOKENS.colors.success }]} onPress={confirmReset} disabled={busy}>
        <Text style={styles.btnText}>Update Password</Text>
      </Pressable>

      {statusMsg && <Text style={styles.ok}>{statusMsg}</Text>}
      {error && <Text style={styles.err}>{error}</Text>}

      <Pressable onPress={() => router.replace('/(auth)/login')} style={{ marginTop: 18 }}>
        <Text style={styles.link}>Back to Sign In</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flexGrow: 1, justifyContent: 'center', padding: 24, backgroundColor: THEME_TOKENS.colors.background },
  heading: { fontSize: 22, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary, textAlign: 'center', marginBottom: 6 },
  sub: { fontSize: 13, color: THEME_TOKENS.colors.textSecondary, textAlign: 'center', marginBottom: 18 },
  section: { fontSize: 14, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary, marginTop: 22, marginBottom: 8 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 10, padding: 12, marginBottom: 12 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 14, borderRadius: 10, alignItems: 'center' },
  btnText: { color: '#fff', fontWeight: '700' },
  ok: { color: THEME_TOKENS.colors.success, textAlign: 'center', marginTop: 12, fontWeight: '600' },
  err: { color: THEME_TOKENS.colors.danger, textAlign: 'center', marginTop: 12, fontWeight: '600' },
  link: { color: THEME_TOKENS.colors.primary, textAlign: 'center', fontWeight: '600' },
});
