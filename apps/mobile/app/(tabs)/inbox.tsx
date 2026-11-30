import React, { useEffect, useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { THEME_TOKENS } from '@campus-connect/config';

export default function InboxScreen() {
  const { user, realtimeConnected } = useAuth();
  const qc = useQueryClient();
  const [selectedConv, setSelectedConv] = useState<any | null>(null);
  const [draft, setDraft] = useState('');
  const [pendingClientMsgId, setPendingClientMsgId] = useState<string | null>(null);
  const [failedMsg, setFailedMsg] = useState<{ clientMessageId: string; body: string; error: string } | null>(null);
  const [olderMessages, setOlderMessages] = useState<any[]>([]);
  const [reportText, setReportText] = useState('');
  const [showReportBox, setShowReportBox] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const { data: convs, isLoading: loadingConvs, error: convError, refetch: refetchConvs } = useQuery({
    queryKey: ['conversations'],
    queryFn: () => apiFetch<{ items: any[] }>('/conversations'),
  });

  const { data: msgs, isLoading: loadingMsgs, refetch: refetchMsgs } = useQuery({
    queryKey: ['messages', selectedConv?.id],
    enabled: !!selectedConv?.id,
    queryFn: () => apiFetch<{ items: any[]; nextCursor?: string | null; hasMore?: boolean }>(`/conversations/${selectedConv.id}/messages`),
  });

  useEffect(() => {
    setOlderMessages([]);
    setShowReportBox(false);
    setFeedback(null);
    if (selectedConv?.id) {
      apiFetch(`/conversations/${selectedConv.id}/read`, { method: 'POST' })
        .then(() => qc.invalidateQueries({ queryKey: ['conversations'] }))
        .catch(() => {});
    }
  }, [selectedConv?.id, qc]);

  const sendMutation = useMutation({
    mutationFn: ({ clientMessageId, body }: { clientMessageId: string; body: string }) =>
      apiFetch(`/conversations/${selectedConv.id}/messages`, {
        method: 'POST',
        body: JSON.stringify({ clientMessageId, body }),
      }),
    onSuccess: () => {
      setDraft('');
      setPendingClientMsgId(null);
      setFailedMsg(null);
      qc.invalidateQueries({ queryKey: ['messages', selectedConv?.id] });
      qc.invalidateQueries({ queryKey: ['conversations'] });
    },
    onError: (e: Error, vars) => {
      setFailedMsg({ clientMessageId: vars.clientMessageId, body: vars.body, error: e.message });
    },
  });

  const loadOlder = async () => {
    if (!msgs?.nextCursor || !selectedConv?.id) return;
    const res = await apiFetch<{ items: any[]; nextCursor?: string | null }>(
      `/conversations/${selectedConv.id}/messages?before=${encodeURIComponent(msgs.nextCursor)}`,
    );
    setOlderMessages((prev) => [...(res.items || []), ...prev]);
  };

  const reportMut = useMutation({
    mutationFn: () =>
      apiFetch('/reports', {
        method: 'POST',
        body: JSON.stringify({
          targetType: 'USER',
          targetId: selectedConv.otherUserId,
          reason: reportText.trim(),
        }),
      }),
    onSuccess: () => {
      setReportText('');
      setShowReportBox(false);
      setFeedback('Report submitted to administrators.');
    },
    onError: (e: Error) => setFeedback(`Report failed: ${e.message}`),
  });

  const blockMut = useMutation({
    mutationFn: () =>
      apiFetch(`/users/${selectedConv.otherUserId}/block`, {
        method: 'POST',
        body: JSON.stringify({ reason: 'Blocked from booking chat' }),
      }),
    onSuccess: () => setFeedback('User blocked. Future matching and messages are blocked.'),
    onError: (e: Error) => setFeedback(`Block failed: ${e.message}`),
  });

  if (loadingConvs) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color={THEME_TOKENS.colors.primary} />
      </View>
    );
  }
  if (convError) {
    return (
      <View style={styles.center}>
        <Text style={styles.err}>{(convError as Error).message}</Text>
        <Pressable style={styles.btn} onPress={() => refetchConvs()}>
          <Text style={styles.btnText}>Retry</Text>
        </Pressable>
      </View>
    );
  }

  const allMessages = [...olderMessages, ...(msgs?.items || [])];

  return (
    <View style={styles.container}>
      {!selectedConv ? (
        <>
          <View style={styles.topBar}>
            <Text style={styles.statusTag}>
              Realtime: {realtimeConnected ? 'Connected' : 'Reconnecting'}
            </Text>
            <Pressable onPress={() => refetchConvs()}>
              <Text style={styles.link}>Refresh</Text>
            </Pressable>
          </View>
          <FlatList
            data={convs?.items || []}
            keyExtractor={(i) => i.id}
            ListEmptyComponent={
              <Text style={styles.empty}>
                Booking conversations unlock automatically once both simulated commitments are confirmed.
              </Text>
            }
            renderItem={({ item }) => (
              <Pressable testID={`conv-item-${item.id}`} style={styles.card} onPress={() => setSelectedConv(item)}>
                <View style={styles.rowBetween}>
                  <Text style={styles.title}>{item.serviceTitle || 'Order Conversation'}</Text>
                  {Number(item.unreadCount) > 0 && (
                    <View style={styles.unreadPill}>
                      <Text style={styles.unreadText}>{item.unreadCount}</Text>
                    </View>
                  )}
                </View>
                <Text style={styles.meta}>
                  With {item.otherUserName} • Status: {item.orderStatus}
                </Text>
                {item.lastMessageBody && (
                  <Text style={styles.lastMsg} numberOfLines={1}>
                    {item.lastMessageBody}
                  </Text>
                )}
              </Pressable>
            )}
          />
        </>
      ) : (
        <View style={{ flex: 1 }}>
          <View style={styles.chatHeader}>
            <Pressable onPress={() => setSelectedConv(null)}>
              <Text style={styles.link}>← Conversations</Text>
            </Pressable>
            <View style={{ flexDirection: 'row', gap: 10 }}>
              <Pressable onPress={() => setShowReportBox((v) => !v)}>
                <Text style={styles.warnLink}>Report</Text>
              </Pressable>
              <Pressable onPress={() => blockMut.mutate()}>
                <Text style={styles.dangerLink}>Block</Text>
              </Pressable>
            </View>
          </View>

          <Text style={styles.chatTitle}>
            {selectedConv.serviceTitle} ({selectedConv.otherUserName})
          </Text>

          {showReportBox && (
            <View style={styles.reportBox}>
              <TextInput
                style={styles.input}
                value={reportText}
                onChangeText={setReportText}
                placeholder="Reason for reporting user/message (min 5 chars)..."
              />
              <Pressable
                style={[styles.btn, { paddingVertical: 8 }]}
                disabled={reportText.trim().length < 5 || reportMut.isPending}
                onPress={() => reportMut.mutate()}
              >
                <Text style={styles.btnText}>Submit Report</Text>
              </Pressable>
            </View>
          )}

          {feedback && <Text style={styles.feedback}>{feedback}</Text>}

          {msgs?.hasMore && (
            <Pressable onPress={loadOlder} style={styles.loadOlderBtn}>
              <Text style={styles.link}>Load older messages</Text>
            </Pressable>
          )}

          {loadingMsgs ? (
            <ActivityIndicator color={THEME_TOKENS.colors.primary} style={{ marginVertical: 20 }} />
          ) : (
            <FlatList
              data={allMessages}
              keyExtractor={(m) => m.id}
              ListEmptyComponent={<Text style={styles.empty}>No messages yet. Say hello!</Text>}
              renderItem={({ item }) => {
                const mine = item.senderId === user?.id;
                return (
                  <View style={[styles.msg, mine ? styles.msgMine : styles.msgOther]}>
                    <Text style={[styles.msgSender, mine && { color: '#E0E7FF' }]}>
                      {mine ? 'You' : item.senderName || selectedConv.otherUserName}
                    </Text>
                    <Text style={{ color: mine ? '#fff' : THEME_TOKENS.colors.textPrimary }}>{item.body}</Text>
                  </View>
                );
              }}
            />
          )}

          {failedMsg && (
            <View style={styles.retryRow}>
              <Text style={styles.err}>Send failed: {failedMsg.error}</Text>
              <Pressable
                onPress={() => sendMutation.mutate({ clientMessageId: failedMsg.clientMessageId, body: failedMsg.body })}
              >
                <Text style={styles.link}>Retry Send</Text>
              </Pressable>
            </View>
          )}

          <View style={styles.inputRow}>
            <TextInput
              testID="chat-message-input"
              style={styles.input}
              value={draft}
              onChangeText={setDraft}
              placeholder="Write a message..."
            />
            <Pressable
              testID="chat-send-btn"
              style={[styles.btn, sendMutation.isPending && { opacity: 0.6 }]}
              disabled={!draft.trim() || sendMutation.isPending}
              onPress={() => {
                const body = draft.trim();
                if (!body) return;
                const cid = pendingClientMsgId || `msg-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
                setPendingClientMsgId(cid);
                sendMutation.mutate({ clientMessageId: cid, body });
              }}
            >
              <Text style={styles.btnText}>{sendMutation.isPending ? '...' : 'Send'}</Text>
            </Pressable>
          </View>
          <Pressable onPress={() => refetchMsgs()} style={{ alignSelf: 'flex-end', marginTop: 4 }}>
            <Text style={{ fontSize: 11, color: THEME_TOKENS.colors.textMuted }}>Sync messages</Text>
          </Pressable>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 12 },
  center: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 20 },
  topBar: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 8 },
  statusTag: { fontSize: 11, color: THEME_TOKENS.colors.success, fontWeight: '700' },
  card: { backgroundColor: '#fff', padding: 14, borderRadius: 12, marginBottom: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  title: { fontSize: 15, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textSecondary, marginTop: 2 },
  lastMsg: { fontSize: 12, color: THEME_TOKENS.colors.textMuted, marginTop: 4 },
  unreadPill: { backgroundColor: THEME_TOKENS.colors.primary, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 2 },
  unreadText: { color: '#fff', fontSize: 11, fontWeight: '700' },
  chatHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 },
  chatTitle: { fontSize: 14, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary, marginBottom: 8 },
  link: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 13 },
  warnLink: { color: THEME_TOKENS.colors.warning, fontWeight: '700', fontSize: 12 },
  dangerLink: { color: THEME_TOKENS.colors.danger, fontWeight: '700', fontSize: 12 },
  loadOlderBtn: { alignSelf: 'center', marginBottom: 8 },
  msg: { padding: 10, borderRadius: 10, marginBottom: 6, maxWidth: '82%' },
  msgMine: { alignSelf: 'flex-end', backgroundColor: THEME_TOKENS.colors.primary },
  msgOther: { alignSelf: 'flex-start', backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  msgSender: { fontSize: 10, fontWeight: '700', color: THEME_TOKENS.colors.textMuted, marginBottom: 2 },
  inputRow: { flexDirection: 'row', gap: 8, marginTop: 8 },
  input: { flex: 1, backgroundColor: '#fff', borderRadius: 8, padding: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 16, justifyContent: 'center', alignItems: 'center', borderRadius: 8 },
  btnText: { color: '#fff', fontWeight: '700' },
  empty: { textAlign: 'center', marginTop: 40, color: THEME_TOKENS.colors.textMuted },
  err: { color: THEME_TOKENS.colors.danger, fontSize: 12 },
  retryRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 },
  reportBox: { backgroundColor: '#fff', padding: 10, borderRadius: 8, marginBottom: 8, gap: 8, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  feedback: { fontSize: 12, color: THEME_TOKENS.colors.primaryDark, fontWeight: '600', marginBottom: 6 },
});
