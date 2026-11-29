import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { THEME_TOKENS } from '@campus-connect/config';

export default function PostScreen() {
  const qc = useQueryClient();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [priceInr, setPriceInr] = useState('100');
  const [categoryId, setCategoryId] = useState('22222222-2222-4222-8222-222222222201');
  const [skillsText, setSkillsText] = useState('python, calculus');
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const { data: categories } = useQuery({
    queryKey: ['categories'],
    queryFn: () => apiFetch<{ items: any[] }>('/categories'),
  });

  const publishMutation = useMutation({
    mutationFn: async () => {
      const start = new Date(Date.now() + 3600 * 1000).toISOString();
      const deadline = new Date(Date.now() + 24 * 3600 * 1000).toISOString();
      const created: any = await apiFetch('/tasks', {
        method: 'POST',
        body: JSON.stringify({
          categoryId,
          title,
          description,
          requiredSkills: skillsText.split(',').map((s) => s.trim()).filter(Boolean),
          initialPricePaise: Math.round(Number(priceInr) * 100),
          preferredStartAt: start,
          estimatedDurationMinutes: 60,
          completionDeadlineAt: deadline,
          serviceMode: 'REMOTE',
          visibilityScope: 'SAME_COLLEGE',
        }),
      });
      return apiFetch(`/tasks/${created.id}/publish`, { method: 'POST' });
    },
    onSuccess: () => {
      setStatusMsg('Service request published! Matching providers can now discover it.');
      setTitle('');
      setDescription('');
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
    },
    onError: (e: Error) => setStatusMsg(`Error: ${e.message}`),
  });

  return (
    <ScrollView style={styles.container}>
      <Text style={styles.heading}>Post a Service Request</Text>
      <Text style={styles.label}>Category</Text>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 12 }}>
        {(categories?.items || []).map((c) => (
          <Pressable key={c.id} onPress={() => setCategoryId(c.id)} style={[styles.chip, categoryId === c.id && styles.chipActive]}>
            <Text style={[styles.chipText, categoryId === c.id && { color: '#fff' }]}>{c.name}</Text>
          </Pressable>
        ))}
      </ScrollView>

      <Text style={styles.label}>Title</Text>
      <TextInput style={styles.input} value={title} onChangeText={setTitle} placeholder="e.g., Remote Linear Algebra Tutoring" />

      <Text style={styles.label}>Requirements</Text>
      <TextInput style={[styles.input, { height: 90 }]} multiline value={description} onChangeText={setDescription} placeholder="Describe concepts, schedule expectations, and deliverables..." />

      <Text style={styles.label}>Initial Offered Price (INR — Simulated)</Text>
      <TextInput style={styles.input} keyboardType="numeric" value={priceInr} onChangeText={setPriceInr} />

      <Text style={styles.label}>Required Skills (comma separated)</Text>
      <TextInput style={styles.input} value={skillsText} onChangeText={setSkillsText} />

      <Pressable style={styles.btn} onPress={() => publishMutation.mutate()} disabled={publishMutation.isPending}>
        <Text style={styles.btnText}>{publishMutation.isPending ? 'Publishing...' : 'Publish Request'}</Text>
      </Pressable>

      {statusMsg && <Text style={styles.status}>{statusMsg}</Text>}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 16 },
  heading: { fontSize: 20, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary, marginBottom: 16 },
  label: { fontSize: 13, fontWeight: '600', color: THEME_TOKENS.colors.textSecondary, marginBottom: 6 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 10, padding: 12, marginBottom: 14 },
  chip: { paddingHorizontal: 12, paddingVertical: 8, borderRadius: 999, backgroundColor: THEME_TOKENS.colors.surfaceMuted, marginRight: 8 },
  chipActive: { backgroundColor: THEME_TOKENS.colors.primary },
  chipText: { fontSize: 12, color: THEME_TOKENS.colors.textPrimary },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 14, borderRadius: 10, alignItems: 'center', marginTop: 6 },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 15 },
  status: { marginTop: 14, fontSize: 13, color: THEME_TOKENS.colors.primaryDark, fontWeight: '600' },
});
