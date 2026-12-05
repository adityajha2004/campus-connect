import React, { useEffect, useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView } from 'react-native';
import { router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import type { AuthSessionResponse, College } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { AppText, Banner, Button, Chip, Screen, Skeleton, TextField } from '../../src/components/ui';
import { TagInput } from '../../src/components/TagInput';
import { useTheme } from '../../src/theme/ThemeProvider';

export default function RegisterScreen() {
  const { signInWithToken } = useAuth();
  const t = useTheme();
  const [displayName, setDisplayName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [skills, setSkills] = useState<string[]>([]);
  const [collegeId, setCollegeId] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const { data: colleges, isLoading } = useQuery({
    queryKey: ['colleges'],
    queryFn: () => apiFetch<{ items: College[] }>('/colleges'),
  });

  useEffect(() => {
    if (!collegeId && colleges?.items?.length) setCollegeId(colleges.items[0].id);
  }, [collegeId, colleges]);

  const validate = () => {
    const e: Record<string, string> = {};
    if (displayName.trim().length < 2) e.displayName = 'At least 2 characters';
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) e.email = 'Enter a valid email';
    if (password.length < 8) e.password = 'At least 8 characters';
    if (!collegeId) e.college = 'Pick your college';
    setErrors(e);
    return Object.keys(e).length === 0;
  };

  const onRegister = async () => {
    if (!validate()) return;
    try {
      setSubmitting(true);
      setFormError(null);
      const res = await apiFetch<AuthSessionResponse>('/auth/register', {
        method: 'POST',
        body: JSON.stringify({
          displayName: displayName.trim(),
          email: email.trim(),
          password,
          collegeId,
          inviteCode: inviteCode.trim() || undefined,
          skills,
        }),
        skipAuthRefresh: true,
      });
      await signInWithToken(res.accessToken || res.token, res.refreshToken);
      router.replace('/verify');
    } catch (e: unknown) {
      setFormError(e instanceof Error ? e.message : 'Registration failed');
    } finally {
      setSubmitting(false);
    }
  };

  const strength = password.length >= 12 && /\d/.test(password) && /[^A-Za-z0-9]/.test(password) ? 'Strong' : password.length >= 8 ? 'OK' : '';

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <Screen edges={['top', 'bottom']} contentStyle={{ paddingTop: 24 }}>
        <Pressable onPress={() => router.back()} hitSlop={10} style={{ marginBottom: 20 }}>
          <Ionicons name="arrow-back" size={24} color={t.colors.textPrimary} />
        </Pressable>
        <AppText variant="title">Create your account</AppText>
        <AppText variant="body" tone="secondary" style={{ marginTop: 6, marginBottom: 22 }}>
          Join your campus marketplace in under a minute.
        </AppText>
        {formError ? <Banner tone="danger" icon="alert-circle" message={formError} /> : null}

        <TextField testID="reg-name-input" label="Full name" icon="person-outline" value={displayName} onChangeText={setDisplayName} error={errors.displayName} placeholder="Aditi Sharma" />
        <TextField
          testID="reg-email-input"
          label="Email"
          icon="mail-outline"
          value={email}
          onChangeText={setEmail}
          autoCapitalize="none"
          keyboardType="email-address"
          error={errors.email}
          placeholder="you@example.com"
        />
        <TextField
          testID="reg-password-input"
          label="Password"
          icon="lock-closed-outline"
          value={password}
          onChangeText={setPassword}
          secureTextEntry
          error={errors.password}
          hint={strength ? `Strength: ${strength}` : 'Minimum 8 characters'}
        />

        <AppText variant="caption" tone="secondary" style={{ marginBottom: 8 }}>
          College
        </AppText>
        {isLoading ? (
          <Skeleton height={36} style={{ marginBottom: 12 }} />
        ) : (
          <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: errors.college ? 4 : 12 }}>
            {(colleges?.items || []).map((c) => (
              <Chip key={c.id} testID={`college-chip-${c.shortName}`} label={`${c.shortName} · ${c.city}`} selected={collegeId === c.id} onPress={() => setCollegeId(c.id)} />
            ))}
          </ScrollView>
        )}
        {errors.college ? (
          <AppText variant="caption" tone="danger" style={{ marginBottom: 12 }}>
            {errors.college}
          </AppText>
        ) : null}

        <TextField
          testID="reg-invite-input"
          label="Invitation code"
          icon="key-outline"
          value={inviteCode}
          onChangeText={setInviteCode}
          autoCapitalize="characters"
          placeholder="e.g. CAMPUS-2026"
          hint="Ask your campus ambassador for a code."
        />
        <TagInput testID="reg-skills-input" label="Skills you can offer (optional)" values={skills} onChange={setSkills} placeholder="python, calculus, figma" />

        <Button testID="reg-submit-btn" title="Create account" size="lg" loading={submitting} onPress={onRegister} full style={{ marginTop: 6 }} />
        <AppText variant="micro" tone="muted" style={{ textAlign: 'center', marginTop: 14, lineHeight: 16 }}>
          By continuing you agree to use CampusConnect for legitimate, non-academic-dishonesty services only.
        </AppText>
      </Screen>
    </KeyboardAvoidingView>
  );
}
