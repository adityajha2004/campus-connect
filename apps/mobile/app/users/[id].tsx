import React from 'react';
import { View } from 'react-native';
import { Stack, useLocalSearchParams } from 'expo-router';
import { useQuery } from '@tanstack/react-query';
import { labelFor } from '@campus-connect/config';
import type { PublicProfile, ReputationResponse } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { AppText, Avatar, Badge, Card, Divider, ErrorState, InfoRow, LoadingState, Row, Screen, SectionHeader, Stat } from '../../src/components/ui';
import { relativeTime } from '../../src/lib/format';

export default function PublicProfileScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const pQ = useQuery({ queryKey: ['public-profile', id], queryFn: () => apiFetch<PublicProfile>(`/users/${id}/public-profile`) });
  const rQ = useQuery({ queryKey: ['reputation', id], queryFn: () => apiFetch<ReputationResponse>(`/users/${id}/reputation`) });
  const p = pQ.data;

  if (pQ.isLoading) return <LoadingState />;
  if (pQ.error || !p) return <Screen><ErrorState error={pQ.error || new Error('Profile unavailable')} onRetry={() => pQ.refetch()} /></Screen>;

  const reliability = rQ.data?.overall?.overallReliability;
  return (
    <>
      <Stack.Screen options={{ title: p.displayName }} />
      <Screen refreshing={pQ.isRefetching} onRefresh={() => (pQ.refetch(), rQ.refetch())}>
        <Card>
          <View style={{ alignItems: 'center' }}>
            <Avatar uri={p.avatarUrl} name={p.displayName} size={84} verified={p.verificationStatus === 'VERIFIED'} />
            <AppText variant="title" style={{ marginTop: 12 }}>
              {p.displayName}
            </AppText>
            <AppText variant="caption" tone="muted">
              {p.collegeName}
              {p.department ? ` · ${p.department}` : ''}
              {p.graduationYear ? ` · '${String(p.graduationYear).slice(2)}` : ''}
            </AppText>
            <Row gap={6} style={{ marginTop: 10 }}>
              <Badge label={labelFor(p.verificationStatus)} tone={p.verificationStatus === 'VERIFIED' ? 'success' : 'warning'} icon="shield-checkmark-outline" />
              <Badge label={labelFor(p.availabilityStatus)} tone={p.availabilityStatus === 'AVAILABLE' ? 'brand' : 'neutral'} />
            </Row>
            {p.bio ? (
              <AppText variant="body" tone="secondary" style={{ marginTop: 12, textAlign: 'center' }}>
                {p.bio}
              </AppText>
            ) : null}
          </View>
          <Divider />
          <Row>
            <Stat label="Rating" icon="star" value={p.overallReviewCount ? p.overallRating.toFixed(1) : '—'} />
            <Stat label="Reviews" value={String(p.overallReviewCount)} />
            <Stat label="Completed" value={String(p.completedOrdersCount)} />
          </Row>
        </Card>

        <Card>
          <InfoRow icon="calendar-outline" label="Member since" value={new Date(p.memberSince).toLocaleDateString(undefined, { month: 'short', year: 'numeric' })} />
          {reliability != null ? <InfoRow icon="checkmark-done-outline" label="Completion reliability" value={`${Math.round(reliability * 100)}%`} /> : null}
        </Card>

        {p.skills.length ? (
          <>
            <SectionHeader title="Skills" />
            <Row wrap gap={6} style={{ marginBottom: 12 }}>
              {p.skills.map((s) => (
                <Badge key={s} label={s} tone="brand" />
              ))}
            </Row>
          </>
        ) : null}

        {(rQ.data?.categories || []).length ? (
          <>
            <SectionHeader title="By category" />
            <Card>
              {(rQ.data?.categories || []).map((c) => (
                <InfoRow key={c.categoryId} icon="ribbon-outline" label={c.categoryName} value={`★ ${c.bayesianRating.toFixed(1)} · ${c.completedOrderCount} jobs`} />
              ))}
            </Card>
          </>
        ) : null}

        {(rQ.data?.reviews || []).length ? (
          <>
            <SectionHeader title="Reviews" />
            {(rQ.data?.reviews || []).map((r) => (
              <Card key={r.id}>
                <Row style={{ justifyContent: 'space-between' }}>
                  <AppText variant="bodyStrong">{'★'.repeat(r.rating)}</AppText>
                  <AppText variant="micro" tone="muted">
                    {relativeTime(r.createdAt)}
                  </AppText>
                </Row>
                {r.comment ? <AppText variant="caption" tone="secondary" style={{ marginTop: 6 }}>“{r.comment}”</AppText> : null}
                <AppText variant="micro" tone="muted" style={{ marginTop: 6 }}>
                  {r.reviewerName} · {r.categoryName}
                </AppText>
              </Card>
            ))}
          </>
        ) : null}
      </Screen>
    </>
  );
}
