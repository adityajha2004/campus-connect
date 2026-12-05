import React, { useState } from 'react';
import { Pressable, View } from 'react-native';
import { Stack, router, useLocalSearchParams } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { labelFor } from '@campus-connect/config';
import type { FinancialSummary, OrderDetail } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import {
  AppText,
  Avatar,
  Banner,
  Button,
  Card,
  Divider,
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
import { nextStepFor } from '../../src/components/cards';
import { useTheme } from '../../src/theme/ThemeProvider';
import { confirmAction } from '../../src/lib/confirm';
import { formatDateTime, inr, makeClientId, relativeTime } from '../../src/lib/format';

interface DisputeDetail {
  dispute: null | {
    id: string;
    status: string;
    reason: string;
    openedBy: string;
    createdAt: string;
    evidence: Array<{ id: string; submittedBy: string; summary: string; createdAt: string }>;
    resolution: null | { outcome: string; resolutionReason: string; createdAt: string };
  };
}

const STEPS = ['AWAITING_COMMITMENTS', 'CONFIRMED', 'IN_PROGRESS', 'COMPLETION_SUBMITTED', 'SETTLED'];

export default function OrderDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { user } = useAuth();
  const t = useTheme();
  const qc = useQueryClient();
  const [flash, showFlash] = useFlash();
  const [notes, setNotes] = useState('');
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState('');
  const [disputeReason, setDisputeReason] = useState('');
  const [evidence, setEvidence] = useState('');
  const [showDispute, setShowDispute] = useState(false);
  const [showMoney, setShowMoney] = useState(false);

  const orderQ = useQuery({ queryKey: ['order', id], queryFn: () => apiFetch<OrderDetail>(`/orders/${id}`) });
  const order = orderQ.data;
  const summaryQ = useQuery({
    queryKey: ['order-summary', id],
    enabled: showMoney,
    queryFn: () => apiFetch<FinancialSummary>(`/orders/${id}/financial-summary`),
  });
  const disputeQ = useQuery({
    queryKey: ['order-dispute', id],
    enabled: !!order?.dispute,
    queryFn: () => apiFetch<DisputeDetail>(`/orders/${id}/disputes`),
  });

  const refreshAll = () => {
    for (const k of [['order', id], ['order-summary', id], ['order-dispute', id], ['orders'], ['me'], ['transactions'], ['conversations']]) {
      qc.invalidateQueries({ queryKey: k });
    }
  };
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown; success: string }) =>
      apiFetch(path, { method: 'POST', body: JSON.stringify(body || {}) }),
    onSuccess: (_r, v) => {
      showFlash(v.success);
      refreshAll();
    },
    onError: (e: Error) => showFlash(e.message, 'danger'),
  });

  if (orderQ.isLoading) return <LoadingState />;
  if (orderQ.error || !order) {
    return (
      <Screen>
        <ErrorState error={orderQ.error || new Error('Order unavailable')} onRetry={() => orderQ.refetch()} />
      </Screen>
    );
  }

  const isRequester = order.requesterId === user?.id;
  const otherName = isRequester ? order.providerName : order.requesterName;
  const otherAvatar = isRequester ? order.providerAvatarUrl : order.requesterAvatarUrl;
  const otherId = isRequester ? order.providerId : order.requesterId;
  const step = nextStepFor(order, user?.id);
  const stepIdx = STEPS.indexOf(order.status);
  const busy = act.isPending;
  const deposit = order.terms?.depositAmountPaise ?? 0;

  const primaryAction = (() => {
    if (order.status === 'AWAITING_COMMITMENTS' && isRequester && order.paymentStatus === 'PENDING') {
      return (
        <Button
          testID="order-detail-pay-btn"
          title={`Confirm ${inr((order.terms?.acceptedPricePaise || 0) + (order.terms?.successCommissionPaise || 0))} payment`}
          icon="card-outline"
          size="lg"
          full
          loading={busy}
          onPress={() => act.mutate({ path: `/orders/${id}/simulate-payment`, body: { idempotencyKey: makeClientId(`pay-${id}`), acceptedTerms: true }, success: 'Payment committed (simulated).' })}
        />
      );
    }
    if (order.status === 'AWAITING_COMMITMENTS' && !isRequester && order.depositStatus === 'PENDING') {
      return (
        <Button
          testID="order-detail-deposit-btn"
          title={`Confirm ${inr(deposit)} deposit`}
          icon="shield-checkmark-outline"
          size="lg"
          full
          loading={busy}
          onPress={() => act.mutate({ path: `/orders/${id}/simulate-deposit`, body: { idempotencyKey: makeClientId(`dep-${id}`), acceptedTerms: true }, success: 'Deposit committed (simulated).' })}
        />
      );
    }
    if (order.status === 'CONFIRMED' && !isRequester) {
      return <Button testID="order-detail-start-btn" title="Start service" icon="play-circle-outline" size="lg" full loading={busy} onPress={() => act.mutate({ path: `/orders/${id}/start`, success: 'Service started.' })} />;
    }
    if (order.status === 'IN_PROGRESS' && !isRequester) {
      return (
        <>
          <TextField testID="order-detail-notes-input" label="What did you deliver?" value={notes} onChangeText={setNotes} multiline placeholder="Summary, links, anything the requester should check…" />
          <Button
            testID="order-detail-complete-btn"
            title="Submit completion"
            icon="checkmark-done-outline"
            size="lg"
            full
            loading={busy}
            disabled={notes.trim().length < 3}
            onPress={() => act.mutate({ path: `/orders/${id}/complete`, body: { completionNotes: notes.trim() }, success: 'Completion submitted. The requester has been notified.' })}
          />
        </>
      );
    }
    if (order.status === 'COMPLETION_SUBMITTED' && isRequester) {
      return (
        <>
          <Card style={{ backgroundColor: t.colors.surfaceMuted, shadowOpacity: 0 }}>
            <AppText variant="micro" tone="muted" style={{ marginBottom: 4 }}>
              PROVIDER NOTES
            </AppText>
            <AppText variant="body">{order.completionNotes}</AppText>
          </Card>
          <Button
            testID="order-detail-confirm-btn"
            title="Confirm & release payment"
            icon="checkmark-circle-outline"
            variant="success"
            size="lg"
            full
            loading={busy}
            onPress={async () =>
              (await confirmAction('Confirm completion?', `${otherName} receives ${inr(order.acceptedPricePaise)} and their deposit back. This settles the order.`, 'Confirm')) &&
              act.mutate({ path: `/orders/${id}/confirm`, body: { idempotencyKey: makeClientId(`conf-${id}`) }, success: 'Order settled — thanks!' })
            }
          />
          {order.completionReviewDeadlineAt ? (
            <AppText variant="caption" tone="muted" style={{ textAlign: 'center', marginTop: 8 }}>
              Review closes {relativeTime(order.completionReviewDeadlineAt)} — after that it's confirmed automatically.
            </AppText>
          ) : null}
        </>
      );
    }
    return null;
  })();

  const canCancelNoFault = ['AWAITING_COMMITMENTS', 'CONFIRMED'].includes(order.status);
  const canWithdraw = !isRequester && ['CONFIRMED', 'IN_PROGRESS'].includes(order.status);
  const canDispute = ['CONFIRMED', 'IN_PROGRESS', 'COMPLETION_SUBMITTED'].includes(order.status) && !order.dispute;

  return (
    <>
      <Stack.Screen options={{ title: 'Order' }} />
      <Screen refreshing={orderQ.isRefetching} onRefresh={() => orderQ.refetch()}>
        {flash}
        <Row style={{ justifyContent: 'space-between' }}>
          <StatusPill status={order.status} />
          <AppText variant="caption" tone="muted">
            {isRequester ? 'You requested' : "You're providing"}
          </AppText>
        </Row>
        <AppText variant="title" style={{ marginTop: 10 }}>
          {order.serviceTitle}
        </AppText>
        <AppText variant="display" tone="brand" style={{ marginTop: 6 }}>
          {inr(order.acceptedPricePaise)}
        </AppText>

        {stepIdx >= 0 ? (
          <Row gap={4} style={{ marginTop: 14, marginBottom: 6 }}>
            {STEPS.map((s, i) => (
              <View key={s} style={{ flex: 1, height: 5, borderRadius: 3, backgroundColor: i <= stepIdx ? t.colors.primary : t.colors.border }} />
            ))}
          </Row>
        ) : null}
        {step ? (
          <AppText variant="caption" tone="secondary" style={{ marginBottom: 14 }}>
            {step}
          </AppText>
        ) : (
          <View style={{ height: 14 }} />
        )}

        {order.status === 'AWAITING_COMMITMENTS' ? (
          <Banner
            tone="warning"
            icon="timer-outline"
            message={`Both sides must commit before ${formatDateTime(order.reservationExpiresAt)} or the booking is released.`}
          />
        ) : null}
        {order.dispute ? (
          <Banner tone="danger" icon="alert-circle" title="Dispute open" message="Settlement is frozen while an admin reviews the case. Add evidence below." />
        ) : null}

        {primaryAction ? <View style={{ marginBottom: 16 }}>{primaryAction}</View> : null}

        <Card>
          <Row gap={12}>
            <Pressable onPress={() => router.push(`/users/${otherId}`)}>
              <Avatar uri={otherAvatar} name={otherName} size={46} />
            </Pressable>
            <View style={{ flex: 1 }}>
              <AppText variant="micro" tone="muted">
                {isRequester ? 'PROVIDER' : 'REQUESTER'}
              </AppText>
              <AppText variant="bodyStrong">{otherName}</AppText>
            </View>
            {order.conversationId ? (
              <Button title="Chat" icon="chatbubble-ellipses-outline" size="sm" variant="secondary" onPress={() => router.push(`/chat/${order.conversationId}`)} />
            ) : (
              <AppText variant="caption" tone="muted" style={{ maxWidth: 120, textAlign: 'right' }}>
                Chat opens once both commit
              </AppText>
            )}
          </Row>
          <Divider />
          <InfoRow icon="calendar-outline" label="Scheduled" value={formatDateTime(order.scheduledStartAt)} />
          <InfoRow icon="flag-outline" label="Complete by" value={formatDateTime(order.terms?.completionDeadlineAt)} />
          <InfoRow icon="card-outline" label="Payment" value={labelFor(order.paymentStatus)} />
          <InfoRow icon="shield-checkmark-outline" label={`Deposit (${inr(deposit)})`} value={labelFor(order.depositStatus)} />
        </Card>

        <Pressable onPress={() => setShowMoney((v) => !v)}>
          <SectionHeader title="Money breakdown" action={showMoney ? 'Hide' : 'Show'} onAction={() => setShowMoney((v) => !v)} />
        </Pressable>
        {showMoney ? (
          <Card>
            {summaryQ.isLoading || !summaryQ.data ? (
              <LoadingState />
            ) : (
              <>
                <InfoRow icon="pricetag-outline" label="Accepted price" value={inr(summaryQ.data.acceptedPricePaise)} />
                <InfoRow icon="shield-outline" label="Provider deposit" value={inr(summaryQ.data.providerDepositPaise)} />
                <InfoRow icon="lock-closed-outline" label="Held in escrow now" value={inr(summaryQ.data.remainingHeldPaise)} />
                {order.settlement ? (
                  <>
                    <Divider />
                    <InfoRow icon="trophy-outline" label="Outcome" value={labelFor(order.settlement.outcome)} />
                    <InfoRow icon="wallet-outline" label="Provider earned" value={inr(order.settlement.providerServiceEarningsPaise)} />
                    <InfoRow icon="return-down-back-outline" label="Deposit returned" value={inr(order.settlement.providerDepositReturnedPaise)} />
                    <InfoRow icon="refresh-outline" label="Requester refund + comp." value={inr(order.settlement.requesterRefundPaise + order.settlement.requesterCompensationPaise)} />
                  </>
                ) : null}
                <Row gap={6} style={{ marginTop: 8 }}>
                  <Ionicons name={summaryQ.data.conservationVerified ? 'checkmark-circle' : 'warning'} size={15} color={summaryQ.data.conservationVerified ? t.colors.success : t.colors.warning} />
                  <AppText variant="caption" tone="muted">
                    {summaryQ.data.conservationVerified ? 'Ledger balanced for this order' : 'Ledger check pending'} · all amounts simulated
                  </AppText>
                </Row>
              </>
            )}
          </Card>
        ) : null}

        {order.status === 'SETTLED' && isRequester && !order.hasReview ? (
          <>
            <SectionHeader title={`Rate ${otherName}`} />
            <Card>
              <Row gap={6} style={{ justifyContent: 'center', marginBottom: 12 }}>
                {[1, 2, 3, 4, 5].map((n) => (
                  <Pressable key={n} testID={`review-star-${n}`} onPress={() => setRating(n)} hitSlop={6}>
                    <Ionicons name={n <= rating ? 'star' : 'star-outline'} size={34} color={n <= rating ? '#F5B301' : t.colors.borderStrong} />
                  </Pressable>
                ))}
              </Row>
              <TextField testID="review-comment-input" value={comment} onChangeText={setComment} multiline maxLength={1000} placeholder="What went well? (optional)" />
              <Button
                testID="review-submit-btn"
                title="Submit review"
                loading={busy}
                onPress={() =>
                  act.mutate({ path: '/reviews', body: { orderId: id, rating, comment: comment.trim() || undefined }, success: 'Review submitted — thank you!' })
                }
              />
            </Card>
          </>
        ) : null}

        {order.dispute && disputeQ.data?.dispute ? (
          <>
            <SectionHeader title="Dispute" />
            <Card>
              <InfoRow icon="alert-circle-outline" label="Status" value={labelFor(disputeQ.data.dispute.status)} />
              <AppText variant="caption" tone="secondary" style={{ marginVertical: 6 }}>
                {disputeQ.data.dispute.reason}
              </AppText>
              {disputeQ.data.dispute.evidence.map((e) => (
                <View key={e.id} style={{ paddingVertical: 8, borderTopWidth: 1, borderTopColor: t.colors.border }}>
                  <AppText variant="micro" tone="muted">
                    {e.submittedBy === user?.id ? 'YOU' : otherName?.toUpperCase()} · {relativeTime(e.createdAt)}
                  </AppText>
                  <AppText variant="caption">{e.summary}</AppText>
                </View>
              ))}
              {disputeQ.data.dispute.resolution ? (
                <Banner tone="success" icon="hammer-outline" title={labelFor(disputeQ.data.dispute.resolution.outcome)} message={disputeQ.data.dispute.resolution.resolutionReason} />
              ) : (
                <>
                  <TextField value={evidence} onChangeText={setEvidence} multiline placeholder="Add evidence or context for the admin…" />
                  <Button
                    title="Add evidence"
                    variant="secondary"
                    disabled={evidence.trim().length < 3}
                    loading={busy}
                    onPress={() => {
                      act.mutate({ path: `/disputes/${disputeQ.data!.dispute!.id}/evidence`, body: { summary: evidence.trim() }, success: 'Evidence added.' });
                      setEvidence('');
                    }}
                  />
                </>
              )}
            </Card>
          </>
        ) : null}

        {order.history.length ? (
          <>
            <SectionHeader title="Timeline" />
            <Card>
              {order.history.map((h, i) => (
                <Row key={`${h.toStatus}-${i}`} gap={12} style={{ alignItems: 'flex-start', paddingBottom: i === order.history.length - 1 ? 0 : 14 }}>
                  <View style={{ alignItems: 'center' }}>
                    <View style={{ width: 10, height: 10, borderRadius: 5, backgroundColor: t.colors.primary, marginTop: 4 }} />
                    {i < order.history.length - 1 ? <View style={{ width: 2, flex: 1, minHeight: 24, backgroundColor: t.colors.border, marginTop: 2 }} /> : null}
                  </View>
                  <View style={{ flex: 1 }}>
                    <AppText variant="bodyStrong" style={{ fontSize: 14 }}>
                      {labelFor(h.toStatus)}
                    </AppText>
                    <AppText variant="caption" tone="muted">
                      {formatDateTime(h.createdAt)}
                      {h.reason ? ` · ${h.reason}` : ''}
                    </AppText>
                  </View>
                </Row>
              ))}
            </Card>
          </>
        ) : null}

        {canCancelNoFault || canWithdraw || canDispute ? <SectionHeader title="Something wrong?" /> : null}
        {canDispute ? (
          showDispute ? (
            <Card>
              <TextField label="What happened?" value={disputeReason} onChangeText={setDisputeReason} multiline placeholder="Describe the issue clearly (min 5 characters)" />
              <Button
                title="Open dispute"
                variant="danger"
                disabled={disputeReason.trim().length < 5}
                loading={busy}
                onPress={() =>
                  act.mutate({ path: `/orders/${id}/disputes`, body: { reason: disputeReason.trim(), idempotencyKey: makeClientId(`disp-${id}`) }, success: 'Dispute opened — an admin will review it.' })
                }
              />
            </Card>
          ) : (
            <Button title="Report a problem / open dispute" variant="secondary" icon="alert-circle-outline" full onPress={() => setShowDispute(true)} style={{ marginBottom: 10 }} />
          )
        ) : null}
        {canCancelNoFault ? (
          <Button
            title="Cancel booking (no fault)"
            variant="ghost"
            full
            onPress={async () =>
              (await confirmAction('Cancel this booking?', 'Any committed amounts are fully returned to both of you.', 'Cancel booking', true)) &&
              act.mutate({ path: `/orders/${id}/cancel`, body: { noFault: true, reason: 'Cancelled by participant', idempotencyKey: makeClientId(`cancel-${id}`) }, success: 'Booking cancelled.' })
            }
          />
        ) : null}
        {canWithdraw ? (
          <Button
            title="Withdraw from this job"
            variant="danger"
            full
            style={{ marginTop: 6 }}
            onPress={async () =>
              (await confirmAction(
                'Withdraw from this job?',
                `This counts as a provider default: the requester is refunded and your ${inr(deposit)} deposit is forfeited (partly compensating them).`,
                'Withdraw',
                true,
              )) && act.mutate({ path: `/orders/${id}/cancel`, body: { noFault: false, reason: 'Provider withdrew', idempotencyKey: makeClientId(`wd-${id}`) }, success: 'You withdrew from the job.' })
            }
          />
        ) : null}
      </Screen>
    </>
  );
}
