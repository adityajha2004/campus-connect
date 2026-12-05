import React, { useEffect, useState } from 'react';
import { Platform, Switch } from 'react-native';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { AvailabilityStatus, CurrentUser, NotificationPreferences } from '@campus-connect/shared-types';
import { apiFetch } from '../src/services/api';
import { registerForPushNotifications } from '../src/services/push';
import { useAuth } from '../src/providers/AppProviders';
import { AppText, Button, Card, Chip, ListItem, LoadingState, Row, Screen, SectionHeader, TextField, useFlash } from '../src/components/ui';
import { TagInput } from '../src/components/TagInput';
import { useTheme, useThemeContext } from '../src/theme/ThemeProvider';

const AVAILABILITY: Array<{ value: AvailabilityStatus; label: string; hint: string }> = [
  { value: 'AVAILABLE', label: 'Available', hint: 'Accepting remote and on-campus work' },
  { value: 'REMOTE_ONLY', label: 'Remote only', hint: 'Only remote requests' },
  { value: 'BUSY', label: 'Busy', hint: 'Hidden from new bookings for now' },
  { value: 'UNAVAILABLE', label: 'Away', hint: 'Not accepting work' },
];

export default function SettingsScreen() {
  const qc = useQueryClient();
  const t = useTheme();
  const { preference, setPreference } = useThemeContext();
  const { signOut } = useAuth();
  const [flash, showFlash] = useFlash();

  const meQ = useQuery({ queryKey: ['me'], queryFn: () => apiFetch<CurrentUser>('/users/me') });
  const prefsQ = useQuery({ queryKey: ['notification-prefs'], queryFn: () => apiFetch<NotificationPreferences>('/notifications/preferences') });
  const me = meQ.data;

  const [displayName, setDisplayName] = useState('');
  const [bio, setBio] = useState('');
  const [department, setDepartment] = useState('');
  const [skills, setSkills] = useState<string[]>([]);
  const [maxConc, setMaxConc] = useState(2);
  const [currPw, setCurrPw] = useState('');
  const [newPw, setNewPw] = useState('');

  useEffect(() => {
    if (!me) return;
    setDisplayName(me.displayName);
    setBio(me.bio || '');
    setDepartment(me.department || '');
    setSkills(me.skills);
    setMaxConc(me.maxConcurrentCommitments);
  }, [me]);

  const onErr = (e: Error) => showFlash(e.message, 'danger');
  const saveProfile = useMutation({
    mutationFn: () =>
      apiFetch<CurrentUser>('/users/me', {
        method: 'PATCH',
        body: JSON.stringify({ displayName: displayName.trim(), bio: bio.trim(), department: department.trim() || null, skills }),
      }),
    onSuccess: (u) => {
      qc.setQueryData(['me'], u);
      showFlash('Profile saved.');
    },
    onError: onErr,
  });
  const saveAvailability = useMutation({
    mutationFn: (body: { availabilityStatus?: AvailabilityStatus; maxConcurrentCommitments?: number }) =>
      apiFetch('/users/me/availability', { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['me'] });
      qc.invalidateQueries({ queryKey: ['feed'] });
      showFlash('Availability updated.');
    },
    onError: onErr,
  });
  const savePrefs = useMutation({
    mutationFn: (body: Partial<NotificationPreferences>) => apiFetch<NotificationPreferences>('/notifications/preferences', { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: (p) => qc.setQueryData(['notification-prefs'], p),
    onError: onErr,
  });
  const changePw = useMutation({
    mutationFn: () => apiFetch('/auth/change-password', { method: 'POST', body: JSON.stringify({ currentPassword: currPw, newPassword: newPw }) }),
    onSuccess: async () => {
      showFlash('Password changed — please sign in again.');
      setTimeout(() => signOut(), 1200);
    },
    onError: onErr,
  });

  if (meQ.isLoading || !me) return <LoadingState />;

  return (
    <Screen>
      {flash}
      <SectionHeader title="Profile" />
      <Card>
        <TextField label="Display name" value={displayName} onChangeText={setDisplayName} maxLength={80} />
        <TextField label="Bio" value={bio} onChangeText={setBio} multiline maxLength={280} hint={`${bio.length}/280 · shown on your public profile`} placeholder="What are you great at?" />
        <TextField label="Department" value={department} onChangeText={setDepartment} maxLength={80} placeholder="e.g. Computer Science" />
        <TagInput label="Skills" values={skills} onChange={setSkills} placeholder="python, figma, calculus" />
        <Button title="Save profile" loading={saveProfile.isPending} disabled={displayName.trim().length < 2} onPress={() => saveProfile.mutate()} />
      </Card>

      <SectionHeader title="Availability" />
      <Card>
        <Row wrap gap={0}>
          {AVAILABILITY.map((a) => (
            <Chip key={a.value} label={a.label} selected={me.availabilityStatus === a.value} onPress={() => saveAvailability.mutate({ availabilityStatus: a.value })} />
          ))}
        </Row>
        <AppText variant="caption" tone="muted" style={{ marginBottom: 12 }}>
          {AVAILABILITY.find((a) => a.value === me.availabilityStatus)?.hint}
        </AppText>
        <AppText variant="caption" tone="secondary" style={{ marginBottom: 8 }}>
          Max jobs at once
        </AppText>
        <Row wrap gap={0}>
          {[1, 2, 3, 5].map((n) => (
            <Chip
              key={n}
              label={String(n)}
              selected={maxConc === n}
              onPress={() => {
                setMaxConc(n);
                saveAvailability.mutate({ maxConcurrentCommitments: n });
              }}
            />
          ))}
        </Row>
      </Card>

      <SectionHeader title="Notifications" />
      <Card padded={false} style={{ paddingHorizontal: 16 }}>
        <ListItem
          icon="phone-portrait-outline"
          title="Push notifications"
          subtitle={Platform.OS === 'web' ? 'Available in the mobile app' : 'Bookings, messages and payments'}
          right={
            <Switch
              value={!!prefsQ.data?.pushEnabled}
              disabled={Platform.OS === 'web' || savePrefs.isPending}
              trackColor={{ true: t.colors.primary, false: t.colors.border }}
              onValueChange={async (v) => {
                if (v) {
                  const r = await registerForPushNotifications();
                  if (r.status !== 'registered') showFlash(r.reason, 'warning');
                }
                savePrefs.mutate({ pushEnabled: v });
              }}
            />
          }
        />
        <ListItem
          icon="notifications-outline"
          title="In-app notifications"
          right={
            <Switch
              value={!!prefsQ.data?.inAppEnabled}
              disabled={savePrefs.isPending}
              trackColor={{ true: t.colors.primary, false: t.colors.border }}
              onValueChange={(v) => savePrefs.mutate({ inAppEnabled: v })}
            />
          }
        />
      </Card>

      <SectionHeader title="Appearance" />
      <Card>
        <Row wrap gap={0}>
          {(['system', 'light', 'dark'] as const).map((p) => (
            <Chip key={p} icon={p === 'dark' ? 'moon-outline' : p === 'light' ? 'sunny-outline' : 'phone-portrait-outline'} label={p[0].toUpperCase() + p.slice(1)} selected={preference === p} onPress={() => setPreference(p)} />
          ))}
        </Row>
      </Card>

      <SectionHeader title="Security" />
      <Card>
        <TextField label="Current password" value={currPw} onChangeText={setCurrPw} secureTextEntry />
        <TextField label="New password" value={newPw} onChangeText={setNewPw} secureTextEntry hint="At least 8 characters. Other devices will be signed out." />
        <Button title="Change password" variant="secondary" loading={changePw.isPending} disabled={!currPw || newPw.length < 8} onPress={() => changePw.mutate()} />
      </Card>
    </Screen>
  );
}
