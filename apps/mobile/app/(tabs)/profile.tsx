import React from 'react';
import { Pressable, View } from 'react-native';
import { router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { labelFor } from '@campus-connect/config';
import type { CurrentUser, ReputationResponse } from '@campus-connect/shared-types';
import { apiFetch, uploadImage } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { AppText, Avatar, Badge, Banner, Card, Divider, ListItem, LoadingState, Row, Screen, SectionHeader, Stat, useFlash } from '../../src/components/ui';
import { pickImage } from '../../src/components/PhotoPicker';
import { useTheme } from '../../src/theme/ThemeProvider';
import { confirmAction } from '../../src/lib/confirm';
import { inr, relativeTime } from '../../src/lib/format';

export default function ProfileScreen() {
  const { signOut } = useAuth();
  const t = useTheme();
  const qc = useQueryClient();
  const [flash, showFlash] = useFlash();

  const meQ = useQuery({ queryKey: ['me'], queryFn: () => apiFetch<CurrentUser>('/users/me') });
  const me = meQ.data;
  const repQ = useQuery({
    queryKey: ['reputation', me?.id],
    enabled: !!me?.id,
    queryFn: () => apiFetch<ReputationResponse>(`/users/${me!.id}/reputation`),
  });

  const avatar = useMutation({
    mutationFn: async () => {
      const p = await pickImage({ square: true });
      if (!p) return null;
      return uploadImage<{ avatarUrl: string }>('/users/me/avatar', p.uri, p.mimeType);
    },
    onSuccess: (r) => {
      if (!r) return;
      qc.invalidateQueries({ queryKey: ['me'] });
      showFlash('Profile photo updated.');
    },
    onError: (e: Error) => showFlash(e.message, 'danger'),
  });

  if (meQ.isLoading || !me) return <LoadingState />;
  const verified = me.verificationStatus === 'VERIFIED';

  return (
    <Screen refreshing={meQ.isRefetching} onRefresh={() => (meQ.refetch(), repQ.refetch())}>
      {flash}
      <Card>
        <Row gap={16}>
          <Pressable onPress={() => avatar.mutate()} accessibilityLabel="Change profile photo">
            <Avatar uri={me.avatarUrl} name={me.displayName} size={72} verified={verified} />
            <View style={{ position: 'absolute', bottom: -2, left: -2, backgroundColor: t.colors.primary, borderRadius: 12, padding: 4, borderWidth: 2, borderColor: t.colors.surface }}>
              <Ionicons name={avatar.isPending ? 'hourglass' : 'camera'} size={12} color={t.colors.onPrimary} />
            </View>
          </Pressable>
          <View style={{ flex: 1 }}>
            <AppText variant="title" numberOfLines={1}>
              {me.displayName}
            </AppText>
            <AppText variant="caption" tone="muted" numberOfLines={1}>
              {me.collegeName}
              {me.department ? ` · ${me.department}` : ''}
            </AppText>
            <Row gap={6} style={{ marginTop: 8 }}>
              <Badge
                label={labelFor(me.verificationStatus)}
                tone={verified ? 'success' : me.verificationStatus === 'PENDING' ? 'warning' : 'danger'}
                icon={verified ? 'shield-checkmark' : 'shield-outline'}
              />
              <Badge label={labelFor(me.availabilityStatus)} tone={me.availabilityStatus === 'AVAILABLE' ? 'brand' : 'neutral'} />
            </Row>
          </View>
        </Row>
        {me.bio ? (
          <AppText variant="caption" tone="secondary" style={{ marginTop: 12, lineHeight: 19 }}>
            {me.bio}
          </AppText>
        ) : null}
        <Divider />
        <Row>
          <Stat label="Rating" icon="star" value={me.overallReviewCount ? me.overallRating.toFixed(1) : '—'} />
          <Stat label="Reviews" value={String(me.overallReviewCount)} />
          <Stat label="Completed" value={String(me.completedOrdersCount)} />
        </Row>
      </Card>

      {!verified ? (
        <Banner
          tone="warning"
          icon="shield-outline"
          title={me.verificationStatus === 'PENDING' ? 'Verification in progress' : 'Verify your student status'}
          message="Verified students can post requests, accept work and get paid."
          action={me.verificationStatus === 'PENDING' ? 'Enter your code' : 'Verify now'}
          onAction={() => router.push('/verify')}
        />
      ) : null}

      <Card onPress={() => router.push('/wallet')}>
        <Row style={{ justifyContent: 'space-between' }}>
          <View>
            <AppText variant="micro" tone="muted">
              SIMULATED BALANCE
            </AppText>
            <AppText testID="simulated-balance-text" variant="display" style={{ marginTop: 2 }}>
              {inr(me.simulatedBalancePaise)}
            </AppText>
          </View>
          <View style={{ width: 44, height: 44, borderRadius: 14, backgroundColor: t.colors.primaryLight, alignItems: 'center', justifyContent: 'center' }}>
            <Ionicons name="wallet" size={22} color={t.colors.primary} />
          </View>
        </Row>
        <AppText variant="caption" tone="brand" style={{ marginTop: 8 }}>
          View transactions →
        </AppText>
      </Card>

      {me.skills.length ? (
        <>
          <SectionHeader title="Skills" action="Edit" onAction={() => router.push('/settings')} />
          <Row wrap gap={6} style={{ marginBottom: 14 }}>
            {me.skills.map((s) => (
              <Badge key={s} label={s} tone="brand" />
            ))}
          </Row>
        </>
      ) : null}

      {(repQ.data?.reviews || []).length ? (
        <>
          <SectionHeader title="Recent reviews" />
          {(repQ.data?.reviews || []).slice(0, 3).map((r) => (
            <Card key={r.id}>
              <Row style={{ justifyContent: 'space-between' }}>
                <AppText variant="bodyStrong">{'★'.repeat(r.rating)}<AppText tone="muted">{'★'.repeat(5 - r.rating)}</AppText></AppText>
                <AppText variant="micro" tone="muted">
                  {r.categoryName} · {relativeTime(r.createdAt)}
                </AppText>
              </Row>
              {r.comment ? (
                <AppText variant="caption" tone="secondary" style={{ marginTop: 6 }}>
                  “{r.comment}”
                </AppText>
              ) : null}
              <AppText variant="micro" tone="muted" style={{ marginTop: 6 }}>
                — {r.reviewerName}
              </AppText>
            </Card>
          ))}
        </>
      ) : null}

      <SectionHeader title="Account" />
      <Card padded={false} style={{ paddingHorizontal: 16 }}>
        <ListItem icon="person-outline" title="Edit profile & preferences" subtitle="Name, bio, skills, availability" onPress={() => router.push('/settings')} />
        <ListItem icon="notifications-outline" title="Notifications" onPress={() => router.push('/notifications')} />
        <ListItem icon="wallet-outline" title="Wallet & transactions" onPress={() => router.push('/wallet')} />
        <ListItem icon="eye-outline" title="View public profile" onPress={() => router.push(`/users/${me.id}`)} />
        <ListItem
          icon="log-out-outline"
          title="Sign out"
          tone="danger"
          onPress={async () => (await confirmAction('Sign out?', 'You can sign back in anytime.', 'Sign out')) && signOut()}
          right={<View testID="logout-btn" />}
        />
      </Card>
      <AppText variant="micro" tone="muted" style={{ textAlign: 'center', marginTop: 8 }}>
        {me.email} · member since {new Date(me.createdAt).toLocaleDateString(undefined, { month: 'short', year: 'numeric' })}
      </AppText>
    </Screen>
  );
}
