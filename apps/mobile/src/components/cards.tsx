import React from 'react';
import { Image, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { labelFor } from '@campus-connect/config';
import type { Order, ServiceTask } from '@campus-connect/shared-types';
import { AppText, Avatar, Badge, Card, Row, StatusPill } from './ui';
import { useTheme } from '../theme/ThemeProvider';
import { formatDateTime, formatDuration, inr, relativeTime } from '../lib/format';

const MODE_ICON: Record<string, React.ComponentProps<typeof Ionicons>['name']> = {
  REMOTE: 'wifi-outline',
  ON_CAMPUS_SYNTHETIC: 'location-outline',
  HYBRID: 'git-merge-outline',
};

export function TaskCard({ task, onPress, showStatus }: { task: ServiceTask; onPress: () => void; showStatus?: boolean }) {
  const t = useTheme();
  const match = typeof task.matchScore === 'number' ? Math.round(task.matchScore * 100) : null;
  return (
    <Card onPress={onPress} padded={false} testID={`task-card-${task.id}`}>
      {task.coverPhotoUrl ? (
        <Image
          source={{ uri: task.coverPhotoUrl }}
          style={{ height: 140, borderTopLeftRadius: t.radius.lg, borderTopRightRadius: t.radius.lg, backgroundColor: t.colors.surfaceMuted }}
          resizeMode="cover"
        />
      ) : null}
      <View style={{ padding: t.spacing.lg }}>
        <Row style={{ justifyContent: 'space-between', marginBottom: 8 }}>
          <Row gap={6} style={{ flexShrink: 1 }}>
            <Badge label={task.categoryName || 'Service'} tone="brand" />
            {showStatus ? <StatusPill status={task.status} /> : null}
          </Row>
          <AppText variant="title" style={{ fontSize: 20 }}>
            {inr(task.currentPricePaise)}
          </AppText>
        </Row>
        <AppText variant="heading" numberOfLines={2}>
          {task.title}
        </AppText>
        <AppText variant="caption" tone="secondary" numberOfLines={2} style={{ marginTop: 4, lineHeight: 19 }}>
          {task.description}
        </AppText>
        <Row wrap gap={12} style={{ marginTop: 12 }}>
          <Meta icon={MODE_ICON[task.serviceMode] || 'ellipse-outline'} text={labelFor(task.serviceMode)} />
          <Meta icon="time-outline" text={formatDuration(task.estimatedDurationMinutes)} />
          <Meta icon="calendar-outline" text={relativeTime(task.preferredStartAt)} />
          {task.distanceKm != null ? <Meta icon="navigate-outline" text={`${task.distanceKm.toFixed(1)} km`} /> : null}
        </Row>
        {(task.requesterName || match !== null) && (
          <Row style={{ justifyContent: 'space-between', marginTop: 14, paddingTop: 12, borderTopWidth: 1, borderTopColor: t.colors.border }}>
            <Row gap={8} style={{ flexShrink: 1 }}>
              {task.requesterName ? (
                <>
                  <Avatar uri={task.requesterAvatarUrl} name={task.requesterName} size={24} />
                  <AppText variant="caption" tone="secondary" numberOfLines={1} style={{ flexShrink: 1 }}>
                    {task.requesterName}
                    {task.requesterRating ? `  ★ ${task.requesterRating.toFixed(1)}` : ''}
                  </AppText>
                </>
              ) : (
                <AppText variant="caption" tone="muted">
                  {task.invitationCount ? `${task.invitationCount} invited` : `Posted ${relativeTime(task.createdAt)}`}
                </AppText>
              )}
            </Row>
            {match !== null ? (
              <Row gap={4}>
                <Ionicons name="sparkles" size={13} color={t.colors.primary} />
                <AppText variant="caption" tone="brand">
                  {match}% match
                </AppText>
              </Row>
            ) : null}
          </Row>
        )}
      </View>
    </Card>
  );
}

function Meta({ icon, text }: { icon: React.ComponentProps<typeof Ionicons>['name']; text: string }) {
  const t = useTheme();
  return (
    <Row gap={4}>
      <Ionicons name={icon} size={14} color={t.colors.textMuted} />
      <AppText variant="caption" tone="muted">
        {text}
      </AppText>
    </Row>
  );
}

/** What the viewer needs to do next on an order (drives the CTA hint). */
export function nextStepFor(order: Order, viewerId?: string): string | null {
  const isRequester = order.requesterId === viewerId;
  switch (order.status) {
    case 'AWAITING_COMMITMENTS':
      if (isRequester && order.paymentStatus === 'PENDING') return 'Confirm the simulated payment';
      if (!isRequester && order.depositStatus === 'PENDING') return 'Confirm your security deposit';
      return 'Waiting for the other party to commit';
    case 'CONFIRMED':
      return isRequester ? 'Booked — provider will start soon' : 'Start the service when ready';
    case 'IN_PROGRESS':
      return isRequester ? 'Service in progress' : 'Submit completion when done';
    case 'COMPLETION_SUBMITTED':
      return isRequester ? 'Review & confirm completion' : 'Waiting for confirmation';
    case 'DISPUTED':
      return 'Under admin review';
    case 'SETTLED':
      return isRequester && !order.hasReview ? 'Leave a review' : null;
    default:
      return null;
  }
}

export function OrderCard({ order, viewerId, onPress }: { order: Order; viewerId?: string; onPress: () => void }) {
  const t = useTheme();
  const isRequester = order.requesterId === viewerId;
  const otherName = isRequester ? order.providerName : order.requesterName;
  const otherAvatar = isRequester ? order.providerAvatarUrl : order.requesterAvatarUrl;
  const step = nextStepFor(order, viewerId);
  const actionable = !!step && !/^Waiting|Under admin|in progress|Booked/.test(step);
  return (
    <Card onPress={onPress} testID={`order-card-${order.id}`}>
      <Row style={{ justifyContent: 'space-between', marginBottom: 10 }}>
        <StatusPill status={order.status} />
        <AppText variant="heading">{inr(order.acceptedPricePaise)}</AppText>
      </Row>
      <AppText variant="heading" numberOfLines={2}>
        {order.serviceTitle}
      </AppText>
      <Row gap={8} style={{ marginTop: 10 }}>
        <Avatar uri={otherAvatar} name={otherName} size={26} />
        <AppText variant="caption" tone="secondary" style={{ flex: 1 }} numberOfLines={1}>
          {isRequester ? 'Provider' : 'Requester'} · {otherName}
        </AppText>
        <AppText variant="caption" tone="muted">
          {formatDateTime(order.scheduledStartAt)}
        </AppText>
      </Row>
      {step ? (
        <Row
          gap={8}
          style={{
            marginTop: 12,
            padding: 10,
            borderRadius: t.radius.sm,
            backgroundColor: actionable ? t.colors.primaryLight : t.colors.surfaceMuted,
          }}
        >
          <Ionicons name={actionable ? 'arrow-forward-circle' : 'hourglass-outline'} size={16} color={actionable ? t.colors.primary : t.colors.textMuted} />
          <AppText variant="caption" tone={actionable ? 'brand' : 'muted'} style={{ flex: 1 }}>
            {step}
          </AppText>
        </Row>
      ) : null}
    </Card>
  );
}
