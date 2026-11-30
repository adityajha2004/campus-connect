import React, { useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuth } from '../../src/providers/AppProviders';
import { apiFetch } from '../../src/services/api';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function ProfileScreen() {
  const { user, signOut, refreshUser } = useAuth();
  const qc = useQueryClient();

  const [displayName, setDisplayName] = useState('');
  const [department, setDepartment] = useState('');
  const [skillsText, setSkillsText] = useState('');
  const [availStatus, setAvailStatus] = useState('AVAILABLE');
  const [maxConc, setMaxConc] = useState('2');
  const [currPw, setCurrPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    if (user) {
      setDisplayName(user.displayName || '');
      setDepartment(user.department || '');
      setSkillsText((user.skills || []).join(', '));
      setAvailStatus(user.availabilityStatus || 'AVAILABLE');
      setMaxConc(String(user.maxConcurrentCommitments || 2));
    }
  }, [user]);

  const { data: txData, refetch: refetchTx } = useQuery({
    queryKey: ['transactions'],
    enabled: !!user?.id,
    queryFn: () => apiFetch<{ items: any[] }>('/transactions'),
  });

  const { data: repData } = useQuery({
    queryKey: ['reputation', user?.id],
    enabled: !!user?.id,
    queryFn: () => apiFetch<{ overall: any; categories: any[]; reviews: any[] }>(`/users/${user.id}/reputation`),
  });

  const { data: notifsData, refetch: refetchNotifs } = useQuery({
    queryKey: ['notifications'],
    enabled: !!user?.id,
    queryFn: () => apiFetch<{ unreadCount: number; items: any[] }>('/notifications'),
  });

  const verifyMut = useMutation({
    mutationFn: () => apiFetch('/verification/submit', { method: 'POST', body: JSON.stringify({ method: 'DEMO_SYNTHETIC' }) }),
    onSuccess: async () => {
      await refreshUser();
      setMsg('Synthetic student verification completed.');
    },
    onError: (e: Error) => setMsg(e.message),
  });

  const saveProfileMut = useMutation({
    mutationFn: () =>
      apiFetch('/users/me', {
        method: 'PATCH',
        body: JSON.stringify({
          displayName: displayName.trim(),
          department: department.trim() || null,
          skills: skillsText.split(',').map((s) => s.trim()).filter(Boolean),
        }),
      }),
    onSuccess: async () => {
      await refreshUser();
      setMsg('Profile updated.');
    },
    onError: (e: Error) => setMsg(e.message),
  });

  const saveAvailabilityMut = useMutation({
    mutationFn: () =>
      apiFetch('/users/me/availability', {
        method: 'PATCH',
        body: JSON.stringify({
          availabilityStatus: availStatus,
          maxConcurrentCommitments: Math.max(1, Math.min(10, Number(maxConc) || 2)),
        }),
      }),
    onSuccess: async () => {
      await refreshUser();
      setMsg('Availability settings updated.');
    },
    onError: (e: Error) => setMsg(e.message),
  });

  const addSampleWindowMut = useMutation({
    mutationFn: () => {
      const s = new Date(Date.now() + 60 * 60 * 1000).toISOString();
      const e = new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString();
      const existing = (user?.availabilityWindows || []).map((w: any) => ({
        startAt: w.startAt,
        endAt: w.endAt,
        isRecurring: w.isRecurring,
      }));
      return apiFetch('/users/me/availability', {
        method: 'PATCH',
        body: JSON.stringify({ windows: [...existing, { startAt: s, endAt: e, isRecurring: false }] }),
      });
    },
    onSuccess: async () => {
      await refreshUser();
      setMsg('Added 24h availability window.');
    },
  });

  const clearWindowsMut = useMutation({
    mutationFn: () => apiFetch('/users/me/availability', { method: 'PATCH', body: JSON.stringify({ windows: [] }) }),
    onSuccess: async () => {
      await refreshUser();
      setMsg('Cleared explicit availability windows (open to all non-conflicting slots).');
    },
  });

  const readAllNotifsMut = useMutation({
    mutationFn: () => apiFetch('/notifications/read-all', { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['notifications'] });
      refetchNotifs();
    },
  });

  const changePwMut = useMutation({
    mutationFn: () =>
      apiFetch('/auth/change-password', {
        method: 'POST',
        body: JSON.stringify({ currentPassword: currPw, newPassword: newPw }),
      }),
    onSuccess: async () => {
      setMsg('Password updated! Signing out existing session...');
      await signOut();
    },
    onError: (e: Error) => setMsg(e.message),
  });

  if (!user) {
    return (
      <View style={styles.container}>
        <Text>Please sign in to view your profile.</Text>
      </View>
    );
  }

  return (
    <ScrollView style={styles.container}>
      <View style={styles.card}>
        <Text style={styles.name}>{user.displayName}</Text>
        <Text style={styles.meta}>{user.collegeName} • {user.email}</Text>
        <Text testID="verification-status-text" style={styles.badge}>
          Verification: {user.verificationStatus}
        </Text>
        {user.verificationStatus !== 'VERIFIED' && (
          <Pressable testID="verify-demo-btn" style={styles.btn} onPress={() => verifyMut.mutate()} disabled={verifyMut.isPending}>
            <Text style={styles.btnText}>{verifyMut.isPending ? 'Verifying...' : 'Complete Demo Verification'}</Text>
          </Pressable>
        )}
      </View>

      <View style={styles.card}>
        <Text style={styles.label}>Simulated Available Balance (Non-Redeemable)</Text>
        <Text testID="simulated-balance-text" style={styles.balance}>
          {formatPaiseToInr(user.simulatedBalancePaise || 0)}
        </Text>
        <Text style={styles.meta}>
          Overall Rating: {user.overallRating || 'New'} ({user.overallReviewCount || 0} reviews) • Completed: {user.completedOrdersCount || 0}
        </Text>
      </View>

      {msg && <Text style={styles.feedback}>{msg}</Text>}

      <View style={styles.card}>
        <Text style={styles.section}>Edit Profile &amp; Skills</Text>
        <TextInput style={styles.input} value={displayName} onChangeText={setDisplayName} placeholder="Display Name" />
        <TextInput style={styles.input} value={department} onChangeText={setDepartment} placeholder="Department (optional)" />
        <TextInput style={styles.input} value={skillsText} onChangeText={setSkillsText} placeholder="Skills (comma separated)" />
        <Pressable style={styles.btn} onPress={() => saveProfileMut.mutate()} disabled={saveProfileMut.isPending}>
          <Text style={styles.btnText}>Save Profile</Text>
        </Pressable>
      </View>

      <View style={styles.card}>
        <Text style={styles.section}>Availability &amp; Scheduling</Text>
        <View style={styles.wrapRow}>
          {(['AVAILABLE', 'BUSY', 'REMOTE_ONLY', 'UNAVAILABLE'] as const).map((s) => (
            <Pressable key={s} onPress={() => setAvailStatus(s)} style={[styles.chip, availStatus === s && styles.chipActive]}>
              <Text style={[styles.chipText, availStatus === s && { color: '#fff' }]}>{s}</Text>
            </Pressable>
          ))}
        </View>
        <Text style={styles.label}>Max Concurrent Commitments (1-10)</Text>
        <TextInput style={styles.input} keyboardType="numeric" value={maxConc} onChangeText={setMaxConc} />
        <Pressable style={styles.btn} onPress={() => saveAvailabilityMut.mutate()}>
          <Text style={styles.btnText}>Save Availability</Text>
        </Pressable>
        <Text style={[styles.meta, { marginTop: 8 }]}>
          Active Windows: {(user.availabilityWindows || []).length}
        </Text>
        <View style={styles.rowGap}>
          <Pressable style={styles.outlineBtn} onPress={() => addSampleWindowMut.mutate()}>
            <Text style={styles.outlineBtnText}>+ Add Next 24h Window</Text>
          </Pressable>
          {(user.availabilityWindows || []).length > 0 && (
            <Pressable style={styles.outlineBtn} onPress={() => clearWindowsMut.mutate()}>
              <Text style={styles.outlineBtnText}>Clear Windows</Text>
            </Pressable>
          )}
        </View>
      </View>

      <View style={styles.card}>
        <Text style={styles.section}>Category Reputation &amp; Reviews</Text>
        {(repData?.categories || []).length === 0 ? (
          <Text style={styles.meta}>No category service history yet.</Text>
        ) : (
          (repData?.categories || []).map((c: any) => (
            <View key={c.categoryId} style={styles.listRow}>
              <Text style={styles.bold}>{c.categoryName}</Text>
              <Text style={styles.meta}>
                Avg {c.avgRating || 'New'}★ ({c.reviewCount} reviews) • Completed {c.completedOrderCount} • Reliability {(c.completionReliability * 100).toFixed(0)}%
              </Text>
            </View>
          ))
        )}
      </View>

      <View style={styles.card}>
        <View style={styles.rowBetween}>
          <Text style={styles.section}>Simulated Ledger History</Text>
          <Pressable onPress={() => refetchTx()}>
            <Text style={styles.link}>Refresh</Text>
          </Pressable>
        </View>
        {(txData?.items || []).slice(0, 10).map((tx: any) => (
          <View key={tx.id} style={styles.listRow}>
            <Text style={styles.bold}>
              {tx.entryType === 'CREDIT' ? '+' : '-'}{formatPaiseToInr(tx.amountPaise)} • {tx.transactionType}
            </Text>
            <Text style={styles.meta}>{tx.description}</Text>
          </View>
        ))}
      </View>

      <View style={styles.card}>
        <View style={styles.rowBetween}>
          <Text style={styles.section}>Notifications ({notifsData?.unreadCount || 0} unread)</Text>
          <Pressable onPress={() => readAllNotifsMut.mutate()}>
            <Text style={styles.link}>Mark All Read</Text>
          </Pressable>
        </View>
        {(notifsData?.items || []).slice(0, 6).map((n: any) => (
          <View key={n.id} style={styles.listRow}>
            <Text style={[styles.bold, !n.isRead && { color: THEME_TOKENS.colors.primary }]}>{n.title}</Text>
            <Text style={styles.meta}>{n.body}</Text>
          </View>
        ))}
      </View>

      <View style={styles.card}>
        <Text style={styles.section}>Security: Change Password</Text>
        <TextInput style={styles.input} secureTextEntry placeholder="Current Password" value={currPw} onChangeText={setCurrPw} />
        <TextInput style={styles.input} secureTextEntry placeholder="New Password (min 8 chars)" value={newPw} onChangeText={setNewPw} />
        <Pressable style={styles.outlineBtn} onPress={() => changePwMut.mutate()}>
          <Text style={styles.outlineBtnText}>Change Password &amp; Revoke Sessions</Text>
        </Pressable>
      </View>

      <Pressable testID="logout-btn" style={[styles.btn, { backgroundColor: THEME_TOKENS.colors.danger, marginBottom: 32 }]} onPress={signOut}>
        <Text style={styles.btnText}>Sign Out</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 14 },
  card: { backgroundColor: '#fff', padding: 14, borderRadius: 12, marginBottom: 12, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  name: { fontSize: 20, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textSecondary, marginTop: 3 },
  badge: { marginTop: 6, fontWeight: '700', color: THEME_TOKENS.colors.primary },
  label: { fontSize: 12, color: THEME_TOKENS.colors.textMuted, marginBottom: 4 },
  balance: { fontSize: 28, fontWeight: '800', color: THEME_TOKENS.colors.success, marginVertical: 4 },
  section: { fontSize: 14, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary, marginBottom: 8 },
  input: { backgroundColor: '#F8FAFC', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 8, padding: 10, marginBottom: 8 },
  wrapRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 10 },
  rowGap: { flexDirection: 'row', gap: 8, marginTop: 8, flexWrap: 'wrap' },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  chip: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: 999, backgroundColor: THEME_TOKENS.colors.surfaceMuted },
  chipActive: { backgroundColor: THEME_TOKENS.colors.primary },
  chipText: { fontSize: 11, fontWeight: '600', color: THEME_TOKENS.colors.textPrimary },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 11, borderRadius: 8, alignItems: 'center', marginTop: 4 },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 13 },
  outlineBtn: { borderWidth: 1, borderColor: THEME_TOKENS.colors.primary, padding: 9, borderRadius: 8, alignItems: 'center' },
  outlineBtnText: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 12 },
  listRow: { paddingVertical: 6, borderTopWidth: 1, borderTopColor: THEME_TOKENS.colors.border },
  bold: { fontSize: 12, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary },
  link: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 12 },
  feedback: { color: THEME_TOKENS.colors.primaryDark, fontWeight: '700', textAlign: 'center', marginBottom: 10 },
});
