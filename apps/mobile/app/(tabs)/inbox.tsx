import React, { useState } from 'react';
import { FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { THEME_TOKENS } from '@campus-connect/config';

export default function InboxScreen() {
  const qc = useQueryClient();
  const [selectedConv, setSelectedConv] = useState<string | null>(null);
  const [draft, setDraft] = useState('');

  const { data: convs } = useQuery({
    queryKey: ['conversations'],
    queryFn: () => apiFetch<{ items: any[] }>('/conversations'),
  });

  const { data: msgs } = useQuery({
    queryKey: ['messages', selectedConv],
    enabled: !!selectedConv,
    queryFn: () => apiFetch<{ items: any[] }>(`/conversations/${selectedConv}/messages`),
  });

  const sendMutation = useMutation({
    mutationFn: () =>
      apiFetch(`/conversations/${selectedConv}/messages`, {
        method: 'POST',
        body: JSON.stringify({ clientMessageId: `msg-${Date.now()}`, body: draft }),
      }),
    onSuccess: () => {
      setDraft('');
      qc.invalidateQueries({ queryKey: ['messages', selectedConv] });
    },
  });

  return (
    <View style={styles.container}>
      {!selectedConv ? (
        <FlatList
          data={convs?.items || []}
          keyExtractor={(i) => i.id}
          ListEmptyComponent={<Text style={styles.empty}>Conversations unlock once both simulated commitments are confirmed.</Text>}
          renderItem={({ item }) => (
            <Pressable style={styles.card} onPress={() => setSelectedConv(item.id)}>
              <Text style={styles.title}>Order Conversation</Text>
              <Text style={styles.meta}>Order: {item.order_id.slice(0, 8)} • Status: {item.order_status}</Text>
            </Pressable>
          )}
        />
      ) : (
        <View style={{ flex: 1 }}>
          <Pressable onPress={() => setSelectedConv(null)} style={{ marginBottom: 8 }}>
            <Text style={{ color: THEME_TOKENS.colors.primary, fontWeight: '700' }}>← Back to Conversations</Text>
          </Pressable>
          <FlatList
            data={msgs?.items || []}
            keyExtractor={(m) => m.id}
            renderItem={({ item }) => (
              <View style={styles.msg}><Text>{item.body}</Text></View>
            )}
          />
          <View style={styles.inputRow}>
            <TextInput style={styles.input} value={draft} onChangeText={setDraft} placeholder="Write a message..." />
            <Pressable style={styles.btn} onPress={() => draft.trim() && sendMutation.mutate()}>
              <Text style={styles.btnText}>Send</Text>
            </Pressable>
          </View>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 12 },
  card: { backgroundColor: '#fff', padding: 14, borderRadius: 12, marginBottom: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  title: { fontSize: 15, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary },
  meta: { fontSize: 12, color: THEME_TOKENS.colors.textSecondary },
  msg: { backgroundColor: '#fff', padding: 10, borderRadius: 10, marginBottom: 6 },
  inputRow: { flexDirection: 'row', gap: 8, marginTop: 8 },
  input: { flex: 1, backgroundColor: '#fff', borderRadius: 8, padding: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 16, justifyContent: 'center', borderRadius: 8 },
  btnText: { color: '#fff', fontWeight: '700' },
  empty: { textAlign: 'center', marginTop: 40, color: THEME_TOKENS.colors.textMuted },
});
