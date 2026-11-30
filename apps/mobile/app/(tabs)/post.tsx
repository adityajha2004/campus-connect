import React, { useMemo, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { router } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../../src/services/api';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function PostScreen() {
  const qc = useQueryClient();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [priceInr, setPriceInr] = useState('100');
  const [durationMins, setDurationMins] = useState('60');
  const [categoryId, setCategoryId] = useState('22222222-2222-4222-8222-222222222201');
  const [serviceMode, setServiceMode] = useState<'REMOTE' | 'ON_CAMPUS_SYNTHETIC' | 'HYBRID'>('REMOTE');
  const [visibilityScope, setVisibilityScope] = useState<'SAME_COLLEGE' | 'CITY_WIDE' | 'ALL_SUPPORTED_COLLEGES'>('SAME_COLLEGE');
  const [skillsText, setSkillsText] = useState('python, calculus');
  const [categoryFields, setCategoryFields] = useState<Record<string, string>>({ subject: 'Calculus' });
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const { data: categories, isLoading: loadingCats } = useQuery({
    queryKey: ['categories'],
    queryFn: () => apiFetch<{ items: any[] }>('/categories'),
  });

  const { data: myTasks, refetch: refetchMyTasks } = useQuery({
    queryKey: ['my-tasks'],
    queryFn: () => apiFetch<{ items: any[] }>('/tasks?mine=true'),
  });

  const selectedCategory = useMemo(
    () => (categories?.items || []).find((c) => c.id === categoryId),
    [categories, categoryId],
  );

  const submitTaskMutation = useMutation({
    mutationFn: async (publishNow: boolean) => {
      const pricePaise = Math.round(Number(priceInr) * 100);
      const mins = Math.max(15, Math.min(480, Math.round(Number(durationMins) || 60)));
      const start = new Date(Date.now() + 2 * 3600 * 1000).toISOString();
      const deadline = new Date(Date.now() + 48 * 3600 * 1000).toISOString();
      const created: any = await apiFetch('/tasks', {
        method: 'POST',
        body: JSON.stringify({
          categoryId,
          title: title.trim(),
          description: description.trim(),
          requiredSkills: skillsText.split(',').map((s) => s.trim()).filter(Boolean),
          initialPricePaise: pricePaise,
          preferredStartAt: start,
          estimatedDurationMinutes: mins,
          completionDeadlineAt: deadline,
          serviceMode,
          visibilityScope,
          categoryFields,
        }),
      });
      if (publishNow) {
        return apiFetch(`/tasks/${created.id}/publish`, { method: 'POST' });
      }
      return created;
    },
    onSuccess: (res: any, publishNow) => {
      setErrorMsg(null);
      setStatusMsg(publishNow ? 'Request published! Tap it below to increase price or invite providers.' : 'Draft saved.');
      setTitle('');
      setDescription('');
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
      qc.invalidateQueries({ queryKey: ['my-tasks'] });
      if (res?.id) {
        router.push(`/tasks/${res.id}`);
      }
    },
    onError: (e: Error) => {
      setStatusMsg(null);
      setErrorMsg(e.message);
    },
  });

  const publishDraftMutation = useMutation({
    mutationFn: (tid: string) => apiFetch(`/tasks/${tid}/publish`, { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['my-tasks'] });
      qc.invalidateQueries({ queryKey: ['matching-feed'] });
    },
  });

  return (
    <ScrollView style={styles.container}>
      <Text style={styles.heading}>Post a Service Request</Text>

      <Text style={styles.label}>Category</Text>
      {loadingCats ? (
        <ActivityIndicator color={THEME_TOKENS.colors.primary} style={{ marginVertical: 8 }} />
      ) : (
        <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 12 }}>
          {(categories?.items || []).map((c) => (
            <Pressable
              key={c.id}
              onPress={() => {
                setCategoryId(c.id);
                if (!c.supportsRemote && serviceMode === 'REMOTE') {
                  setServiceMode('ON_CAMPUS_SYNTHETIC');
                }
              }}
              style={[styles.chip, categoryId === c.id && styles.chipActive]}
            >
              <Text style={[styles.chipText, categoryId === c.id && { color: '#fff' }]}>{c.name}</Text>
            </Pressable>
          ))}
        </ScrollView>
      )}

      {(selectedCategory?.fields || []).map((f: any) => (
        <View key={f.key}>
          <Text style={styles.label}>
            {f.label} {f.required ? '(Required)' : '(Optional)'}
          </Text>
          <TextInput
            style={styles.input}
            value={categoryFields[f.key] || ''}
            onChangeText={(val) => setCategoryFields((prev) => ({ ...prev, [f.key]: val }))}
            placeholder={f.options?.length ? `Options: ${f.options.join(', ')}` : `Enter ${f.label}`}
          />
        </View>
      ))}

      <Text style={styles.label}>Title (min 5 chars)</Text>
      <TextInput testID="post-title-input" style={styles.input} value={title} onChangeText={setTitle} placeholder="e.g., Remote Linear Algebra Tutoring" />

      <Text style={styles.label}>Requirements (min 10 chars)</Text>
      <TextInput
        testID="post-desc-input"
        style={[styles.input, { height: 84 }]}
        multiline
        value={description}
        onChangeText={setDescription}
        placeholder="Describe concepts, schedule expectations, and legitimate remote deliverables..."
      />

      <View style={styles.rowGap}>
        <View style={{ flex: 1 }}>
          <Text style={styles.label}>Offered Price (INR — Sim)</Text>
          <TextInput testID="post-price-input" style={styles.input} keyboardType="numeric" value={priceInr} onChangeText={setPriceInr} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.label}>Duration (minutes)</Text>
          <TextInput style={styles.input} keyboardType="numeric" value={durationMins} onChangeText={setDurationMins} />
        </View>
      </View>

      <Text style={styles.label}>Service Mode</Text>
      <View style={styles.wrapRow}>
        {(['REMOTE', 'ON_CAMPUS_SYNTHETIC', 'HYBRID'] as const).map((m) => (
          <Pressable key={m} onPress={() => setServiceMode(m)} style={[styles.chip, serviceMode === m && styles.chipActive]}>
            <Text style={[styles.chipText, serviceMode === m && { color: '#fff' }]}>{m}</Text>
          </Pressable>
        ))}
      </View>

      <Text style={styles.label}>Visibility Scope</Text>
      <View style={styles.wrapRow}>
        {(['SAME_COLLEGE', 'CITY_WIDE', 'ALL_SUPPORTED_COLLEGES'] as const).map((s) => (
          <Pressable key={s} onPress={() => setVisibilityScope(s)} style={[styles.chip, visibilityScope === s && styles.chipActive]}>
            <Text style={[styles.chipText, visibilityScope === s && { color: '#fff' }]}>{s}</Text>
          </Pressable>
        ))}
      </View>

      <Text style={styles.label}>Required Skills (comma separated)</Text>
      <TextInput style={styles.input} value={skillsText} onChangeText={setSkillsText} />

      <View style={styles.rowGap}>
        <Pressable
          style={[styles.secondaryBtn, { flex: 1 }, submitTaskMutation.isPending && { opacity: 0.6 }]}
          disabled={submitTaskMutation.isPending}
          onPress={() => submitTaskMutation.mutate(false)}
        >
          <Text style={styles.secondaryBtnText}>Save Draft</Text>
        </Pressable>
        <Pressable
          testID="post-publish-btn"
          style={[styles.btn, { flex: 2 }, submitTaskMutation.isPending && { opacity: 0.6 }]}
          disabled={submitTaskMutation.isPending}
          onPress={() => submitTaskMutation.mutate(true)}
        >
          <Text style={styles.btnText}>{submitTaskMutation.isPending ? 'Submitting...' : 'Publish Request'}</Text>
        </Pressable>
      </View>

      {statusMsg && <Text style={styles.status}>{statusMsg}</Text>}
      {errorMsg && <Text style={styles.err}>{errorMsg}</Text>}

      <View style={styles.mySection}>
        <View style={styles.rowBetween}>
          <Text style={styles.subHeading}>My Service Requests ({myTasks?.items?.length || 0})</Text>
          <Pressable onPress={() => refetchMyTasks()}>
            <Text style={styles.link}>Refresh</Text>
          </Pressable>
        </View>
        {(myTasks?.items || []).map((t) => (
          <View key={t.id} style={styles.myCard}>
            <View style={styles.rowBetween}>
              <Text style={styles.myTitle}>{t.title}</Text>
              <Text style={styles.myPrice}>{formatPaiseToInr(t.currentPricePaise)}</Text>
            </View>
            <Text style={styles.myMeta}>
              Status: {t.status} • v{t.priceVersion} • {t.visibilityScope}
            </Text>
            <View style={styles.rowGap}>
              <Pressable style={styles.smallBtn} onPress={() => router.push(`/tasks/${t.id}`)}>
                <Text style={styles.smallBtnText}>Manage / Price / Invite</Text>
              </Pressable>
              {t.status === 'DRAFT' && (
                <Pressable style={[styles.smallBtn, { backgroundColor: THEME_TOKENS.colors.success }]} onPress={() => publishDraftMutation.mutate(t.id)}>
                  <Text style={styles.smallBtnText}>Publish</Text>
                </Pressable>
              )}
            </View>
          </View>
        ))}
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 16 },
  heading: { fontSize: 20, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary, marginBottom: 14 },
  subHeading: { fontSize: 16, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary },
  label: { fontSize: 12, fontWeight: '600', color: THEME_TOKENS.colors.textSecondary, marginBottom: 4 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.border, borderRadius: 10, padding: 11, marginBottom: 12 },
  rowGap: { flexDirection: 'row', gap: 10 },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 },
  wrapRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 12 },
  chip: { paddingHorizontal: 11, paddingVertical: 7, borderRadius: 999, backgroundColor: THEME_TOKENS.colors.surfaceMuted, marginRight: 6 },
  chipActive: { backgroundColor: THEME_TOKENS.colors.primary },
  chipText: { fontSize: 11, color: THEME_TOKENS.colors.textPrimary, fontWeight: '600' },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 13, borderRadius: 10, alignItems: 'center' },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 14 },
  secondaryBtn: { backgroundColor: '#fff', borderWidth: 1, borderColor: THEME_TOKENS.colors.primary, padding: 13, borderRadius: 10, alignItems: 'center' },
  secondaryBtnText: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 14 },
  status: { marginTop: 12, fontSize: 13, color: THEME_TOKENS.colors.success, fontWeight: '600' },
  err: { marginTop: 12, fontSize: 13, color: THEME_TOKENS.colors.danger, fontWeight: '600' },
  mySection: { marginTop: 24, marginBottom: 40 },
  myCard: { backgroundColor: '#fff', borderRadius: 10, padding: 12, marginTop: 10, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  myTitle: { fontSize: 14, fontWeight: '700', color: THEME_TOKENS.colors.textPrimary, flex: 1 },
  myPrice: { fontSize: 14, fontWeight: '800', color: THEME_TOKENS.colors.primary },
  myMeta: { fontSize: 11, color: THEME_TOKENS.colors.textMuted, marginBottom: 8 },
  smallBtn: { backgroundColor: THEME_TOKENS.colors.primary, paddingHorizontal: 10, paddingVertical: 7, borderRadius: 7 },
  smallBtnText: { color: '#fff', fontSize: 11, fontWeight: '700' },
  link: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 12 },
});
