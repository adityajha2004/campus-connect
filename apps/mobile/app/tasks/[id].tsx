import React, { useState } from 'react';
import { Image, Pressable, ScrollView, useWindowDimensions, View } from 'react-native';
import { Stack, router, useLocalSearchParams } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { labelFor } from '@campus-connect/config';
import type { PriceRevision, RecommendedProvider, ServiceTask, TaskPhoto } from '@campus-connect/shared-types';
import { ApiError, apiFetch, uploadImage } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import {
  AppText,
  Avatar,
  Badge,
  Banner,
  Button,
  Card,
  EmptyState,
  ErrorState,
  InfoRow,
  LoadingState,
  Row,
  Screen,
  SectionHeader,
  StatusPill,
  TextField,
  useFlash,
} from '../../src/components/ui';
import { PhotoStrip, pickImage } from '../../src/components/PhotoPicker';
import { useTheme } from '../../src/theme/ThemeProvider';
import { confirmAction } from '../../src/lib/confirm';
import { formatDateTime, formatDuration, inr, makeClientId, relativeTime, rupeesToPaise } from '../../src/lib/format';

export default function TaskDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { user } = useAuth();
  const t = useTheme();
  const qc = useQueryClient();
  const { width } = useWindowDimensions();
  const [flash, showFlash] = useFlash();
  const [newPrice, setNewPrice] = useState('');
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState('');
  const [editDesc, setEditDesc] = useState('');

  const taskQ = useQuery({ queryKey: ['task', id], queryFn: () => apiFetch<ServiceTask>(`/tasks/${id}`) });
  const task = taskQ.data;
  const isOwner = !!task && task.requesterId === user?.id;

  const historyQ = useQuery({
    queryKey: ['task-price-history', id],
    enabled: !!task,
    queryFn: () => apiFetch<{ items: PriceRevision[] }>(`/tasks/${id}/price-history`),
  });
  const providersQ = useQuery({
    queryKey: ['recommended-providers', id],
    enabled: isOwner && task?.status === 'OPEN',
    queryFn: () => apiFetch<{ items: RecommendedProvider[]; totalEligible: number }>(`/matching/tasks/${id}/providers?limit=10`),
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['task', id] });
    qc.invalidateQueries({ queryKey: ['task-price-history', id] });
    qc.invalidateQueries({ queryKey: ['my-tasks'] });
    qc.invalidateQueries({ queryKey: ['feed'] });
  };
  const onErr = (e: Error) => {
    showFlash(e.message, 'danger');
    if (e instanceof ApiError && e.status === 409) refresh();
  };

  const accept = useMutation({
    mutationFn: () =>
      apiFetch<{ orderId: string }>(`/tasks/${id}/accept`, {
        method: 'POST',
        body: JSON.stringify({ expectedPriceVersion: task!.priceVersion, idempotencyKey: makeClientId(`acc-${id}-v${task!.priceVersion}`) }),
      }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['feed'] });
      qc.invalidateQueries({ queryKey: ['orders'] });
      router.replace(`/orders/${res.orderId}`);
    },
    onError: onErr,
  });
  const publish = useMutation({ mutationFn: () => apiFetch(`/tasks/${id}/publish`, { method: 'POST' }), onSuccess: () => (refresh(), showFlash('Published — providers can now see it.')), onError: onErr });
  const cancel = useMutation({ mutationFn: () => apiFetch(`/tasks/${id}/cancel`, { method: 'POST' }), onSuccess: () => (refresh(), showFlash('Request cancelled.')), onError: onErr });
  const saveEdit = useMutation({
    mutationFn: () => apiFetch(`/tasks/${id}`, { method: 'PATCH', body: JSON.stringify({ title: editTitle.trim(), description: editDesc.trim() }) }),
    onSuccess: () => (setEditing(false), refresh(), showFlash('Changes saved.')),
    onError: onErr,
  });
  const bump = useMutation({
    mutationFn: () =>
      apiFetch(`/tasks/${id}/increase-price`, {
        method: 'POST',
        body: JSON.stringify({ newPricePaise: rupeesToPaise(newPrice), expectedPriceVersion: task!.priceVersion }),
      }),
    onSuccess: () => (setNewPrice(''), refresh(), showFlash('Price raised — invited providers were notified.')),
    onError: onErr,
  });
  const invite = useMutation({
    mutationFn: (providerId: string) => apiFetch<{ duplicate?: boolean }>(`/tasks/${id}/invitations`, { method: 'POST', body: JSON.stringify({ providerId }) }),
    onSuccess: (r) => showFlash(r.duplicate ? 'Already invited.' : 'Invitation sent.'),
    onError: onErr,
  });
  const addPhoto = useMutation({
    mutationFn: async () => {
      const p = await pickImage();
      if (!p) return null;
      return uploadImage(`/tasks/${id}/photos`, p.uri, p.mimeType);
    },
    onSuccess: (r) => r && refresh(),
    onError: onErr,
  });
  const removePhoto = useMutation({
    mutationFn: (photoId: string) => apiFetch(`/tasks/${id}/photos/${photoId}`, { method: 'DELETE' }),
    onSuccess: refresh,
    onError: onErr,
  });

  if (taskQ.isLoading) return <LoadingState />;
  if (taskQ.error || !task) {
    return (
      <Screen>
        <ErrorState error={taskQ.error || new Error('Request unavailable')} onRetry={() => taskQ.refetch()} />
      </Screen>
    );
  }

  const editable = isOwner && (task.status === 'DRAFT' || task.status === 'OPEN');
  const minBump = Math.ceil(task.currentPricePaise / 100) + 10;
  const fieldEntries = Object.entries(task.categoryFields || {}).filter(([, v]) => v !== '' && v != null);

  return (
    <>
      <Stack.Screen options={{ title: task.categoryName || 'Request' }} />
      <Screen padded={false} refreshing={taskQ.isRefetching} onRefresh={() => taskQ.refetch()}>
        {task.photos.length ? (
          <ScrollView horizontal pagingEnabled showsHorizontalScrollIndicator={false}>
            {task.photos.map((p: TaskPhoto) => (
              <Image key={p.id} source={{ uri: p.url }} style={{ width, height: 230, backgroundColor: t.colors.surfaceMuted }} resizeMode="cover" />
            ))}
          </ScrollView>
        ) : null}
        <View style={{ padding: 16 }}>
          {flash}
          <Row style={{ justifyContent: 'space-between', marginBottom: 8 }}>
            <Row gap={6}>
              <StatusPill status={task.status} />
              <Badge label={labelFor(task.serviceMode)} icon={task.serviceMode === 'REMOTE' ? 'wifi-outline' : 'location-outline'} />
            </Row>
            <AppText variant="caption" tone="muted">
              Posted {relativeTime(task.createdAt)}
            </AppText>
          </Row>
          <AppText variant="title">{task.title}</AppText>
          <Row style={{ alignItems: 'flex-end', marginTop: 8, marginBottom: 14 }} gap={8}>
            <AppText testID="task-detail-price" variant="display" tone="brand">
              {inr(task.currentPricePaise)}
            </AppText>
            {task.currentPricePaise > task.initialPricePaise ? (
              <AppText variant="caption" tone="success" style={{ marginBottom: 6 }}>
                ↑ raised from {inr(task.initialPricePaise)}
              </AppText>
            ) : null}
          </Row>

          {!isOwner && task.status === 'OPEN' && user?.verificationStatus !== 'VERIFIED' ? (
            <Banner tone="warning" icon="shield-outline" message="Verify your student status to accept requests." action="Verify now" onAction={() => router.push('/verify')} />
          ) : null}

          <Card>
            <AppText variant="body" style={{ lineHeight: 22 }}>
              {task.description}
            </AppText>
            {task.requiredSkills.length ? (
              <Row wrap gap={6} style={{ marginTop: 12 }}>
                {task.requiredSkills.map((s) => (
                  <Badge key={s} label={s} tone="brand" />
                ))}
              </Row>
            ) : null}
          </Card>

          <Card>
            <InfoRow icon="calendar-outline" label="Starts" value={formatDateTime(task.preferredStartAt)} />
            <InfoRow icon="time-outline" label="Duration" value={formatDuration(task.estimatedDurationMinutes)} />
            <InfoRow icon="flag-outline" label="Complete by" value={formatDateTime(task.completionDeadlineAt)} />
            <InfoRow icon="hourglass-outline" label="Listing closes" value={relativeTime(task.expiresAt)} />
            <InfoRow icon="eye-outline" label="Visible to" value={labelFor(task.visibilityScope)} />
            {task.estimatedDepositPaise != null ? (
              <InfoRow icon="shield-checkmark-outline" label="Provider deposit (simulated)" value={inr(task.estimatedDepositPaise)} />
            ) : null}
            {fieldEntries.map(([k, v]) => (
              <InfoRow key={k} icon="information-circle-outline" label={k.replace(/_/g, ' ')} value={String(v)} />
            ))}
          </Card>

          {!isOwner ? (
            <Card onPress={() => router.push(`/users/${task.requesterId}`)}>
              <Row gap={12}>
                <Avatar uri={task.requesterAvatarUrl} name={task.requesterName} size={44} verified={!!task.requesterVerified} />
                <View style={{ flex: 1 }}>
                  <AppText variant="bodyStrong">{task.requesterName}</AppText>
                  <AppText variant="caption" tone="muted">
                    {task.collegeName}
                    {task.requesterRating ? ` · ★ ${task.requesterRating.toFixed(1)}` : ''}
                  </AppText>
                </View>
                <AppText variant="caption" tone="brand">
                  View profile
                </AppText>
              </Row>
            </Card>
          ) : null}

          {!isOwner && task.status === 'OPEN' ? (
            <Button
              testID="task-detail-accept-btn"
              title={`Accept for ${inr(task.currentPricePaise)}`}
              icon="checkmark-circle-outline"
              size="lg"
              full
              loading={accept.isPending}
              disabled={user?.verificationStatus !== 'VERIFIED'}
              onPress={async () => {
                const ok = await confirmAction(
                  'Accept this request?',
                  `You'll have 15 minutes to confirm a ${inr(task.estimatedDepositPaise || 0)} simulated security deposit. It's returned when the job is completed.`,
                  'Accept',
                );
                if (ok) accept.mutate();
              }}
            />
          ) : null}

          {editable ? (
            <>
              <SectionHeader title="Manage request" action={editing ? 'Cancel' : 'Edit details'} onAction={() => {
                setEditTitle(task.title);
                setEditDesc(task.description);
                setEditing((v) => !v);
              }} />
              {editing ? (
                <Card>
                  <TextField label="Title" value={editTitle} onChangeText={setEditTitle} maxLength={140} />
                  <TextField label="Details" value={editDesc} onChangeText={setEditDesc} multiline maxLength={2000} />
                  <Button title="Save changes" loading={saveEdit.isPending} onPress={() => saveEdit.mutate()} disabled={editTitle.trim().length < 5 || editDesc.trim().length < 10} />
                </Card>
              ) : null}
              <Card>
                <AppText variant="bodyStrong" style={{ marginBottom: 8 }}>
                  Photos
                </AppText>
                <PhotoStrip
                  photos={task.photos.map((p) => ({ key: p.id, uri: p.url, remoteId: p.id }))}
                  busy={addPhoto.isPending}
                  onAdd={() => addPhoto.mutate()}
                  onRemove={(p) => p.remoteId && removePhoto.mutate(p.remoteId)}
                />
                <Row gap={10}>
                  {task.status === 'DRAFT' ? (
                    <Button title="Publish" icon="paper-plane-outline" variant="success" style={{ flex: 1 }} loading={publish.isPending} onPress={() => publish.mutate()} />
                  ) : null}
                  <Button
                    title="Cancel request"
                    variant="danger"
                    style={{ flex: 1 }}
                    loading={cancel.isPending}
                    onPress={async () => (await confirmAction('Cancel request?', 'This cannot be undone.', 'Cancel request', true)) && cancel.mutate()}
                  />
                </Row>
              </Card>
            </>
          ) : null}

          {isOwner && task.status === 'OPEN' ? (
            <>
              <SectionHeader title="Need it sooner? Raise the price" />
              <Card>
                <Row gap={10} style={{ alignItems: 'flex-start' }}>
                  <View style={{ flex: 1 }}>
                    <TextField
                      testID="bump-price-input"
                      icon="cash-outline"
                      value={newPrice}
                      onChangeText={(v) => setNewPrice(v.replace(/[^0-9.]/g, ''))}
                      keyboardType="decimal-pad"
                      placeholder={`₹${minBump} or more`}
                    />
                  </View>
                  <Button
                    testID="bump-price-btn"
                    title="Raise"
                    icon="trending-up"
                    loading={bump.isPending}
                    disabled={!(rupeesToPaise(newPrice) > task.currentPricePaise)}
                    onPress={() => bump.mutate()}
                    style={{ marginTop: 1 }}
                  />
                </Row>
                <AppText variant="caption" tone="muted">
                  Prices can only go up while the request is open. Anyone who already saw the old price must refresh before accepting.
                </AppText>
              </Card>

              <SectionHeader title="Recommended providers" />
              {providersQ.isLoading ? (
                <LoadingState />
              ) : (providersQ.data?.items || []).length === 0 ? (
                <Card>
                  <EmptyState icon="people-outline" title="No available providers right now" message="Eligible students appear here as their schedules free up." />
                </Card>
              ) : (
                (providersQ.data?.items || []).map((p) => (
                  <Card key={p.providerId}>
                    <Row gap={12}>
                      <Pressable onPress={() => router.push(`/users/${p.providerId}`)}>
                        <Avatar uri={p.avatarUrl} name={p.displayName} size={44} verified={p.verificationStatus === 'VERIFIED'} />
                      </Pressable>
                      <View style={{ flex: 1 }}>
                        <AppText variant="bodyStrong">{p.displayName}</AppText>
                        <AppText variant="caption" tone="muted" numberOfLines={1}>
                          {p.categoryReviewCount ? `★ ${p.categoryRating.toFixed(1)} (${p.categoryReviewCount})` : 'New provider'} · {p.categoryCompletedCount} done ·{' '}
                          {p.proximityBand}
                        </AppText>
                      </View>
                      <Badge label={`${Math.round(p.matchScore * 100)}%`} tone="brand" icon="sparkles" />
                    </Row>
                    <Button title="Invite" variant="secondary" size="sm" icon="mail-outline" style={{ marginTop: 12 }} loading={invite.isPending && invite.variables === p.providerId} onPress={() => invite.mutate(p.providerId)} />
                  </Card>
                ))
              )}
            </>
          ) : null}

          {(historyQ.data?.items || []).length ? (
            <>
              <SectionHeader title="Price history" />
              <Card>
                {(historyQ.data?.items || []).map((ph) => (
                  <InfoRow key={ph.id} icon="trending-up-outline" label={`v${ph.revisionNumber} · ${relativeTime(ph.createdAt)}`} value={`${inr(ph.previousPricePaise)} → ${inr(ph.newPricePaise)}`} />
                ))}
              </Card>
            </>
          ) : null}
        </View>
      </Screen>
    </>
  );
}
