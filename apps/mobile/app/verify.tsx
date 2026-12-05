import React, { useState } from 'react';
import { router } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { College, CurrentUser } from '@campus-connect/shared-types';
import { apiFetch } from '../src/services/api';
import { AppText, Banner, Button, Card, Divider, EmptyState, LoadingState, Screen, TextField, useFlash } from '../src/components/ui';

export default function VerifyScreen() {
  const qc = useQueryClient();
  const [flash, showFlash] = useFlash();
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [sentTo, setSentTo] = useState<string | null>(null);

  const meQ = useQuery({ queryKey: ['me'], queryFn: () => apiFetch<CurrentUser>('/users/me') });
  const collegesQ = useQuery({ queryKey: ['colleges'], queryFn: () => apiFetch<{ items: College[] }>('/colleges') });
  const me = meQ.data;
  const domains = collegesQ.data?.items.find((c) => c.id === me?.collegeId)?.approvedDomains || [];

  const done = () => {
    qc.invalidateQueries({ queryKey: ['me'] });
    qc.invalidateQueries({ queryKey: ['feed'] });
  };

  const start = useMutation({
    mutationFn: () => apiFetch<{ institutionalEmail: string }>('/verification/email/start', { method: 'POST', body: JSON.stringify({ institutionalEmail: email.trim() }) }),
    onSuccess: (r) => {
      setSentTo(r.institutionalEmail);
      showFlash(`Code sent to ${r.institutionalEmail}`);
      qc.invalidateQueries({ queryKey: ['me'] });
    },
    onError: (e: Error) => showFlash(e.message, 'danger'),
  });
  const confirm = useMutation({
    mutationFn: () => apiFetch('/verification/email/confirm', { method: 'POST', body: JSON.stringify({ code: code.trim() }) }),
    onSuccess: done,
    onError: (e: Error) => showFlash(e.message, 'danger'),
  });
  const demo = useMutation({
    mutationFn: () => apiFetch('/verification/submit', { method: 'POST', body: JSON.stringify({ method: 'DEMO_SYNTHETIC' }) }),
    onSuccess: done,
    onError: (e: Error) => showFlash(e.message, 'danger'),
  });

  if (meQ.isLoading || !me) return <LoadingState />;

  if (me.verificationStatus === 'VERIFIED') {
    return (
      <Screen>
        <EmptyState
          icon="shield-checkmark"
          title="You're verified 🎉"
          message="You can now post requests, accept work and chat with other verified students."
          action="Start exploring"
          onAction={() => router.replace('/(tabs)/explore')}
        />
      </Screen>
    );
  }

  return (
    <Screen>
      {flash}
      <AppText variant="title">Verify you're a student</AppText>
      <AppText variant="body" tone="secondary" style={{ marginTop: 6, marginBottom: 18 }}>
        We send a 6-digit code to your college email. It takes less than a minute.
      </AppText>

      <Card>
        <AppText variant="heading" style={{ marginBottom: 10 }}>
          1 · Your college email
        </AppText>
        <TextField
          icon="school-outline"
          value={email}
          onChangeText={setEmail}
          autoCapitalize="none"
          keyboardType="email-address"
          placeholder={domains[0] ? `you@${domains[0]}` : 'you@college.edu'}
          hint={domains.length ? `Accepted: ${domains.map((d) => '@' + d).join(', ')}` : undefined}
        />
        <Button title={sentTo ? 'Resend code' : 'Send code'} variant={sentTo ? 'secondary' : 'primary'} loading={start.isPending} disabled={!email.includes('@')} onPress={() => start.mutate()} />
      </Card>

      <Card style={{ opacity: sentTo || me.verificationStatus === 'PENDING' ? 1 : 0.55 }}>
        <AppText variant="heading" style={{ marginBottom: 10 }}>
          2 · Enter the code
        </AppText>
        <TextField
          icon="keypad-outline"
          value={code}
          onChangeText={(v) => setCode(v.replace(/\D/g, '').slice(0, 6))}
          keyboardType="number-pad"
          placeholder="123456"
          maxLength={6}
          style={{ letterSpacing: 6, fontSize: 20, fontWeight: '700' }}
        />
        <Button title="Verify" loading={confirm.isPending} disabled={code.length !== 6} onPress={() => confirm.mutate()} />
      </Card>

      {me.capabilities?.syntheticVerification ? (
        <>
          <Divider />
          <Banner tone="neutral" icon="flask-outline" title="Demo mode" message="This deployment allows instant synthetic verification for testing." />
          <Button testID="verify-demo-btn" title="Verify instantly (demo)" variant="secondary" loading={demo.isPending} onPress={() => demo.mutate()} full />
        </>
      ) : null}

      <Button title="I'll do this later" variant="ghost" onPress={() => router.replace('/(tabs)/explore')} style={{ marginTop: 10 }} full />
    </Screen>
  );
}
