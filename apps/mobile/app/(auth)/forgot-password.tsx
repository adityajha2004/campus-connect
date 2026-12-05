import React, { useState } from 'react';
import { Pressable } from 'react-native';
import { router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { apiFetch } from '../../src/services/api';
import { AppText, Banner, Button, Screen, TextField } from '../../src/components/ui';
import { useTheme } from '../../src/theme/ThemeProvider';

export default function ForgotPasswordScreen() {
  const t = useTheme();
  const [step, setStep] = useState<'request' | 'reset' | 'done'>('request');
  const [email, setEmail] = useState('');
  const [resetToken, setResetToken] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (fn: () => Promise<void>) => {
    try {
      setBusy(true);
      setError(null);
      await fn();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Request failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen edges={['top', 'bottom']} contentStyle={{ paddingTop: 24 }}>
      <Pressable onPress={() => router.back()} hitSlop={10} style={{ marginBottom: 20 }}>
        <Ionicons name="arrow-back" size={24} color={t.colors.textPrimary} />
      </Pressable>
      <AppText variant="title">{step === 'done' ? 'Password updated' : 'Reset your password'}</AppText>
      <AppText variant="body" tone="secondary" style={{ marginTop: 6, marginBottom: 22 }}>
        {step === 'request'
          ? "Enter your account email and we'll send you a single-use reset code."
          : step === 'reset'
            ? 'Paste the code from your email and choose a new password.'
            : 'You can now sign in with your new password. All other sessions were signed out.'}
      </AppText>
      {error ? <Banner tone="danger" icon="alert-circle" message={error} /> : null}

      {step === 'request' && (
        <>
          <TextField label="Email" icon="mail-outline" value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" />
          <Button
            title="Send reset code"
            size="lg"
            full
            loading={busy}
            disabled={!email.includes('@')}
            onPress={() =>
              run(async () => {
                await apiFetch('/auth/password-reset/request', {
                  method: 'POST',
                  body: JSON.stringify({ email: email.trim() }),
                  skipAuthRefresh: true,
                });
                setStep('reset');
              })
            }
          />
        </>
      )}

      {step === 'reset' && (
        <>
          <Banner tone="brand" icon="mail" message={`If an account exists for ${email.trim()}, a code is on its way. It expires in 15 minutes.`} />
          <TextField label="Reset code" icon="key-outline" value={resetToken} onChangeText={setResetToken} autoCapitalize="none" autoCorrect={false} />
          <TextField label="New password" icon="lock-closed-outline" value={newPassword} onChangeText={setNewPassword} secureTextEntry hint="Minimum 8 characters" />
          <Button
            title="Update password"
            size="lg"
            full
            loading={busy}
            disabled={resetToken.trim().length < 16 || newPassword.length < 8}
            onPress={() =>
              run(async () => {
                await apiFetch('/auth/password-reset/confirm', {
                  method: 'POST',
                  body: JSON.stringify({ resetToken: resetToken.trim(), newPassword }),
                  skipAuthRefresh: true,
                });
                setStep('done');
              })
            }
          />
          <Button title="Use a different email" variant="ghost" onPress={() => setStep('request')} style={{ marginTop: 8 }} />
        </>
      )}

      {step === 'done' && <Button title="Back to sign in" size="lg" full onPress={() => router.replace('/(auth)/login')} />}
    </Screen>
  );
}
