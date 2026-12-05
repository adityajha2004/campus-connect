import React, { useEffect, useMemo, useState } from 'react';
import { FlatList, KeyboardAvoidingView, Platform, Pressable, TextInput, View } from 'react-native';
import { Stack, router, useLocalSearchParams } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ChatMessage, Conversation } from '@campus-connect/shared-types';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { AppText, Avatar, Banner, Button, IconButton, LoadingState, Row, TextField, useFlash } from '../../src/components/ui';
import { useTheme } from '../../src/theme/ThemeProvider';
import { confirmAction } from '../../src/lib/confirm';
import { makeClientId } from '../../src/lib/format';

interface MessagesPage {
  items: ChatMessage[];
  nextCursor: string | null;
  hasMore: boolean;
}

function timeLabel(iso: string) {
  return new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
}

export default function ChatScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { user } = useAuth();
  const t = useTheme();
  const qc = useQueryClient();
  const [flash, showFlash] = useFlash();
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState<ChatMessage[]>([]);
  const [showReport, setShowReport] = useState(false);
  const [reportText, setReportText] = useState('');

  const convQ = useQuery({ queryKey: ['conversation', id], queryFn: () => apiFetch<Conversation>(`/conversations/${id}`) });
  const msgsQ = useInfiniteQuery({
    queryKey: ['messages', id],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      apiFetch<MessagesPage>(`/conversations/${id}/messages?limit=40${pageParam ? `&before=${encodeURIComponent(pageParam)}` : ''}`),
    getNextPageParam: (last) => (last.hasMore ? last.nextCursor : null),
  });

  // Mark read on open and whenever new messages arrive
  const newestId = msgsQ.data?.pages[0]?.items.at(-1)?.id;
  useEffect(() => {
    if (!id) return;
    apiFetch(`/conversations/${id}/read`, { method: 'POST' })
      .then(() => qc.invalidateQueries({ queryKey: ['conversations'] }))
      .catch(() => {});
  }, [id, newestId, qc]);

  // Newest-first for an inverted list; server pages are chronological, newest page first.
  const messages = useMemo(() => {
    const server = (msgsQ.data?.pages || []).flatMap((p) => [...p.items].reverse());
    const serverIds = new Set(server.map((m) => m.clientMessageId));
    const optimistic = pending.filter((p) => !serverIds.has(p.clientMessageId)).reverse();
    return [...optimistic, ...server];
  }, [msgsQ.data, pending]);

  const send = useMutation({
    mutationFn: (m: ChatMessage) =>
      apiFetch<ChatMessage>(`/conversations/${id}/messages`, { method: 'POST', body: JSON.stringify({ clientMessageId: m.clientMessageId, body: m.body }) }),
    onSuccess: async (_r, m) => {
      await qc.invalidateQueries({ queryKey: ['messages', id] });
      setPending((p) => p.filter((x) => x.clientMessageId !== m.clientMessageId));
      qc.invalidateQueries({ queryKey: ['conversations'] });
    },
    onError: (e: Error, m) => {
      setPending((p) => p.map((x) => (x.clientMessageId === m.clientMessageId ? { ...x, pending: false, failed: true } : x)));
      showFlash(e.message, 'danger');
    },
  });

  const submit = () => {
    const body = draft.trim();
    if (!body || !user) return;
    const msg: ChatMessage = {
      id: `local-${Date.now()}`,
      conversationId: id!,
      senderId: user.id,
      clientMessageId: makeClientId('msg'),
      body,
      createdAt: new Date().toISOString(),
      pending: true,
    };
    setPending((p) => [...p, msg]);
    setDraft('');
    send.mutate(msg);
  };

  const block = useMutation({
    mutationFn: () => apiFetch(`/users/${convQ.data!.otherUserId}/block`, { method: 'POST', body: JSON.stringify({ reason: 'Blocked from booking chat' }) }),
    onSuccess: () => showFlash('User blocked. You will no longer match or message each other.'),
    onError: (e: Error) => showFlash(e.message, 'danger'),
  });
  const report = useMutation({
    mutationFn: () =>
      apiFetch('/reports', { method: 'POST', body: JSON.stringify({ targetType: 'USER', targetId: convQ.data!.otherUserId, reason: reportText.trim() }) }),
    onSuccess: () => {
      setShowReport(false);
      setReportText('');
      showFlash('Report sent to the safety team.');
    },
    onError: (e: Error) => showFlash(e.message, 'danger'),
  });

  const conv = convQ.data;
  return (
    <>
      <Stack.Screen
        options={{
          headerTitle: () => (
            <Pressable onPress={() => conv && router.push(`/users/${conv.otherUserId}`)}>
              <Row gap={10}>
                <Avatar uri={conv?.otherUserAvatarUrl} name={conv?.otherUserName} size={32} />
                <View>
                  <AppText variant="bodyStrong">{conv?.otherUserName || 'Chat'}</AppText>
                  <AppText variant="micro" tone="muted" numberOfLines={1}>
                    {conv?.serviceTitle}
                  </AppText>
                </View>
              </Row>
            </Pressable>
          ),
          headerRight: () => (
            <Row gap={2}>
              {conv ? <IconButton icon="receipt-outline" label="Open order" onPress={() => router.push(`/orders/${conv.orderId}`)} /> : null}
              <IconButton icon="flag-outline" label="Report" onPress={() => setShowReport((v) => !v)} />
              <IconButton
                icon="ban-outline"
                label="Block"
                tone={t.colors.danger}
                onPress={async () => (await confirmAction('Block this user?', 'You will stop seeing each other in matching and chat.', 'Block', true)) && block.mutate()}
              />
            </Row>
          ),
        }}
      />
      <KeyboardAvoidingView style={{ flex: 1, backgroundColor: t.colors.background }} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={90}>
        <View style={{ paddingHorizontal: 16, paddingTop: 8 }}>
          {flash}
          {showReport ? (
            <View>
              <TextField value={reportText} onChangeText={setReportText} placeholder="What's wrong? (min 5 characters)" multiline />
              <Button title="Send report" size="sm" variant="danger" disabled={reportText.trim().length < 5} loading={report.isPending} onPress={() => report.mutate()} style={{ marginBottom: 8 }} />
            </View>
          ) : null}
        </View>
        {msgsQ.isLoading ? (
          <LoadingState />
        ) : (
          <FlatList
            inverted
            data={messages}
            keyExtractor={(m) => m.clientMessageId || m.id}
            contentContainerStyle={{ padding: 16 }}
            onEndReached={() => msgsQ.hasNextPage && !msgsQ.isFetchingNextPage && msgsQ.fetchNextPage()}
            onEndReachedThreshold={0.3}
            ListEmptyComponent={
              <View style={{ transform: [{ scaleY: -1 }] }}>
                <Banner tone="brand" icon="lock-closed-outline" message="This chat is private to your booking. Keep payments and personal details inside the app." />
              </View>
            }
            renderItem={({ item }) => {
              const mine = item.senderId === user?.id;
              return (
                <View style={{ alignItems: mine ? 'flex-end' : 'flex-start', marginVertical: 3 }}>
                  <View
                    style={{
                      maxWidth: '80%',
                      backgroundColor: mine ? t.colors.primary : t.colors.surface,
                      borderWidth: mine ? 0 : 1,
                      borderColor: t.colors.border,
                      paddingHorizontal: 13,
                      paddingVertical: 9,
                      borderRadius: 18,
                      borderBottomRightRadius: mine ? 6 : 18,
                      borderBottomLeftRadius: mine ? 18 : 6,
                      opacity: item.pending ? 0.7 : 1,
                    }}
                  >
                    <AppText variant="body" style={{ color: mine ? t.colors.onPrimary : t.colors.textPrimary }}>
                      {item.body}
                    </AppText>
                  </View>
                  <Row gap={4} style={{ marginTop: 2, marginHorizontal: 4 }}>
                    <AppText variant="micro" tone="muted">
                      {item.failed ? 'Not sent' : item.pending ? 'Sending…' : timeLabel(item.createdAt)}
                    </AppText>
                    {item.failed ? (
                      <Pressable
                        onPress={() => {
                          setPending((p) => p.map((x) => (x.clientMessageId === item.clientMessageId ? { ...x, failed: false, pending: true } : x)));
                          send.mutate(item);
                        }}
                      >
                        <AppText variant="micro" tone="danger">
                          Retry
                        </AppText>
                      </Pressable>
                    ) : null}
                  </Row>
                </View>
              );
            }}
          />
        )}
        <View style={{ flexDirection: 'row', alignItems: 'flex-end', gap: 8, padding: 10, borderTopWidth: 1, borderTopColor: t.colors.border, backgroundColor: t.colors.surface }}>
          <TextInput
            testID="chat-message-input"
            value={draft}
            onChangeText={setDraft}
            placeholder="Message"
            placeholderTextColor={t.colors.textMuted}
            multiline
            maxLength={2000}
            style={{
              flex: 1,
              maxHeight: 120,
              backgroundColor: t.colors.surfaceMuted,
              color: t.colors.textPrimary,
              borderRadius: 20,
              paddingHorizontal: 14,
              paddingVertical: 10,
              fontSize: 15,
              ...(Platform.OS === 'web' ? ({ outlineStyle: 'none' } as object) : {}),
            }}
          />
          <Pressable
            testID="chat-send-btn"
            onPress={submit}
            disabled={!draft.trim()}
            accessibilityLabel="Send"
            style={{ width: 42, height: 42, borderRadius: 21, backgroundColor: draft.trim() ? t.colors.primary : t.colors.border, alignItems: 'center', justifyContent: 'center' }}
          >
            <Ionicons name="send" size={18} color={t.colors.onPrimary} />
          </Pressable>
        </View>
      </KeyboardAvoidingView>
    </>
  );
}
