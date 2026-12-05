import React, { useEffect, useMemo, useState } from 'react';
import { FlatList, KeyboardAvoidingView, Platform, ScrollView, View } from 'react-native';
import { router } from 'expo-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FINANCIAL_POLICY_DEFAULTS, PROHIBITED_SERVICE_KEYWORDS } from '@campus-connect/config';
import type { ServiceCategory, ServiceMode, ServiceTask, VisibilityScope } from '@campus-connect/shared-types';
import { apiFetch, uploadImage } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { AppText, Banner, Button, Card, CardSkeleton, Chip, EmptyState, Row, Screen, Segmented, TextField } from '../../src/components/ui';
import { TagInput } from '../../src/components/TagInput';
import { PhotoStrip, pickImage, type PickedPhoto } from '../../src/components/PhotoPicker';
import { TaskCard } from '../../src/components/cards';
import { useTheme } from '../../src/theme/ThemeProvider';
import { formatDateTime, inr, rupeesToPaise } from '../../src/lib/format';

const DURATIONS = [30, 60, 90, 120, 180, 240];
const PRICE_PRESETS = [100, 250, 500, 1000];
const HOURS = [8, 10, 12, 14, 16, 18, 20, 22];
const DEADLINE_DAYS = [1, 3, 7];

function dayOptions() {
  const out: Array<{ offset: number; label: string }> = [];
  for (let i = 0; i < 7; i++) {
    const d = new Date();
    d.setDate(d.getDate() + i);
    out.push({ offset: i, label: i === 0 ? 'Today' : i === 1 ? 'Tomorrow' : d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric' }) });
  }
  return out;
}

function buildStart(dayOffset: number, hour: number): Date {
  const d = new Date();
  d.setDate(d.getDate() + dayOffset);
  d.setHours(hour, 0, 0, 0);
  return d;
}

export default function PostScreen() {
  const [tab, setTab] = useState<'new' | 'mine'>('new');
  return (
    <View style={{ flex: 1 }}>
      <View style={{ paddingHorizontal: 16, paddingTop: 12 }}>
        <Segmented
          options={[
            { value: 'new', label: 'New request' },
            { value: 'mine', label: 'My requests' },
          ]}
          value={tab}
          onChange={setTab}
        />
      </View>
      {tab === 'new' ? <NewRequestForm onCreated={() => setTab('mine')} /> : <MyRequests />}
    </View>
  );
}

function NewRequestForm({ onCreated }: { onCreated: () => void }) {
  const qc = useQueryClient();
  const { user } = useAuth();
  const days = useMemo(dayOptions, []);
  const [categoryId, setCategoryId] = useState<string>('');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [priceRupees, setPriceRupees] = useState('250');
  const [duration, setDuration] = useState(60);
  const [dayOffset, setDayOffset] = useState(1);
  const [hour, setHour] = useState(18);
  const [deadlineDays, setDeadlineDays] = useState(3);
  const [serviceMode, setServiceMode] = useState<ServiceMode>('REMOTE');
  const [visibility, setVisibility] = useState<VisibilityScope>('SAME_COLLEGE');
  const [skills, setSkills] = useState<string[]>([]);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [photos, setPhotos] = useState<PickedPhoto[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);

  const { data: categories, isLoading } = useQuery({
    queryKey: ['categories'],
    queryFn: () => apiFetch<{ items: ServiceCategory[] }>('/categories'),
    staleTime: 10 * 60 * 1000,
  });
  const category = (categories?.items || []).find((c) => c.id === categoryId);

  useEffect(() => {
    if (!categoryId && categories?.items?.length) setCategoryId(categories.items[0].id);
  }, [categories, categoryId]);
  useEffect(() => {
    if (category && !category.supportsRemote && serviceMode === 'REMOTE') setServiceMode('ON_CAMPUS_SYNTHETIC');
  }, [category, serviceMode]);

  const start = buildStart(dayOffset, hour);
  const startInPast = start.getTime() < Date.now() + 15 * 60 * 1000;
  const pricePaise = rupeesToPaise(priceRupees);
  const deposit = Number.isFinite(pricePaise) ? Math.floor((pricePaise * FINANCIAL_POLICY_DEFAULTS.providerDepositBps + 5000) / 10000) : 0;

  const validate = () => {
    const e: Record<string, string> = {};
    if (title.trim().length < 5) e.title = 'At least 5 characters';
    if (description.trim().length < 10) e.description = 'At least 10 characters';
    if (!Number.isFinite(pricePaise) || pricePaise < FINANCIAL_POLICY_DEFAULTS.minTaskPricePaise || pricePaise > FINANCIAL_POLICY_DEFAULTS.maxTaskPricePaise) {
      e.price = `Between ${inr(FINANCIAL_POLICY_DEFAULTS.minTaskPricePaise)} and ${inr(FINANCIAL_POLICY_DEFAULTS.maxTaskPricePaise)}`;
    }
    const lowered = `${title} ${description}`.toLowerCase();
    const banned = PROHIBITED_SERVICE_KEYWORDS.find((k) => lowered.includes(k));
    if (banned) e.description = `Requests involving “${banned}” aren't allowed.`;
    for (const f of category?.fields || []) {
      if (f.required && !String(fields[f.key] || '').trim()) e[`field:${f.key}`] = 'Required';
    }
    if (startInPast) e.schedule = 'Pick a time at least 15 minutes from now';
    setErrors(e);
    return Object.keys(e).length === 0;
  };

  const submit = useMutation({
    mutationFn: async (publish: boolean) => {
      const deadline = new Date(start.getTime() + duration * 60000 + deadlineDays * 86400000);
      const created = await apiFetch<ServiceTask>('/tasks', {
        method: 'POST',
        body: JSON.stringify({
          categoryId,
          title: title.trim(),
          description: description.trim(),
          requiredSkills: skills,
          initialPricePaise: pricePaise,
          preferredStartAt: start.toISOString(),
          estimatedDurationMinutes: duration,
          completionDeadlineAt: deadline.toISOString(),
          expiresAt: new Date(Math.min(start.getTime(), Date.now() + 7 * 86400000)).toISOString(),
          serviceMode,
          visibilityScope: visibility,
          categoryFields: fields,
        }),
      });
      for (const p of photos) {
        await uploadImage(`/tasks/${created.id}/photos`, p.uri, p.mimeType);
      }
      if (publish) return apiFetch<ServiceTask>(`/tasks/${created.id}/publish`, { method: 'POST' });
      return created;
    },
    onSuccess: (task) => {
      qc.invalidateQueries({ queryKey: ['my-tasks'] });
      qc.invalidateQueries({ queryKey: ['feed'] });
      setTitle('');
      setDescription('');
      setPhotos([]);
      setFields({});
      setFormError(null);
      onCreated();
      router.push(`/tasks/${task.id}`);
    },
    onError: (e: Error) => setFormError(e.message),
  });

  if (user && user.verificationStatus !== 'VERIFIED') {
    return (
      <Screen>
        <EmptyState
          icon="shield-checkmark-outline"
          title="Verify your student status first"
          message="Posting requests is limited to verified students so everyone on CampusConnect can trust each other."
          action="Verify now"
          onAction={() => router.push('/verify')}
        />
      </Screen>
    );
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <Screen contentStyle={{ paddingTop: 0 }}>
        {formError ? <Banner tone="danger" icon="alert-circle" message={formError} /> : null}

        <Card>
          <AppText variant="heading" style={{ marginBottom: 10 }}>
            What do you need?
          </AppText>
          {isLoading ? (
            <CardSkeleton count={1} />
          ) : (
            <Row wrap gap={0} style={{ marginBottom: 6 }}>
              {(categories?.items || []).map((c) => (
                <Chip key={c.id} label={c.name} selected={c.id === categoryId} onPress={() => setCategoryId(c.id)} />
              ))}
            </Row>
          )}
          {category?.description ? (
            <AppText variant="caption" tone="muted" style={{ marginBottom: 12 }}>
              {category.description}
            </AppText>
          ) : null}
          <TextField testID="post-title-input" label="Title" value={title} onChangeText={setTitle} maxLength={140} placeholder="e.g. Help me debug my React Native app" error={errors.title} />
          <TextField
            testID="post-desc-input"
            label="Details"
            value={description}
            onChangeText={setDescription}
            maxLength={2000}
            multiline
            placeholder="What's the goal, what have you tried, and what does “done” look like?"
            error={errors.description}
            hint={`${description.length}/2000`}
          />
          {(category?.fields || []).map((f) =>
            f.fieldType === 'SELECT' && f.options.length ? (
              <View key={f.key} style={{ marginBottom: 8 }}>
                <AppText variant="caption" tone="secondary" style={{ marginBottom: 6 }}>
                  {f.label}
                  {f.required ? ' *' : ''}
                </AppText>
                <Row wrap gap={0}>
                  {f.options.map((o) => (
                    <Chip key={o} label={o} selected={fields[f.key] === o} onPress={() => setFields((p) => ({ ...p, [f.key]: o }))} />
                  ))}
                </Row>
                {errors[`field:${f.key}`] ? <AppText variant="caption" tone="danger">Required</AppText> : null}
              </View>
            ) : (
              <TextField
                key={f.key}
                label={`${f.label}${f.required ? ' *' : ''}`}
                value={fields[f.key] || ''}
                keyboardType={f.fieldType === 'NUMBER' ? 'numeric' : 'default'}
                onChangeText={(v) => setFields((p) => ({ ...p, [f.key]: v }))}
                error={errors[`field:${f.key}`]}
              />
            ),
          )}
          <AppText variant="caption" tone="secondary" style={{ marginBottom: 8 }}>
            Photos (optional)
          </AppText>
          <PhotoStrip
            photos={photos}
            onAdd={async () => {
              const p = await pickImage();
              if (p) setPhotos((prev) => [...prev, p].slice(0, 4));
            }}
            onRemove={(p) => setPhotos((prev) => prev.filter((x) => x.key !== p.key))}
          />
        </Card>

        <Card>
          <AppText variant="heading" style={{ marginBottom: 10 }}>
            Budget
          </AppText>
          <TextField
            testID="post-price-input"
            icon="cash-outline"
            value={priceRupees}
            onChangeText={(v) => setPriceRupees(v.replace(/[^0-9.]/g, ''))}
            keyboardType="decimal-pad"
            error={errors.price}
            hint={Number.isFinite(pricePaise) ? `Provider stakes a ${inr(deposit)} simulated deposit · you can raise the price later` : undefined}
          />
          <Row wrap gap={0}>
            {PRICE_PRESETS.map((p) => (
              <Chip key={p} label={`₹${p}`} selected={priceRupees === String(p)} onPress={() => setPriceRupees(String(p))} />
            ))}
          </Row>
        </Card>

        <Card>
          <AppText variant="heading" style={{ marginBottom: 10 }}>
            When
          </AppText>
          <ScrollView horizontal showsHorizontalScrollIndicator={false}>
            {days.map((d) => (
              <Chip key={d.offset} label={d.label} selected={dayOffset === d.offset} onPress={() => setDayOffset(d.offset)} />
            ))}
          </ScrollView>
          <ScrollView horizontal showsHorizontalScrollIndicator={false}>
            {HOURS.map((h) => (
              <Chip key={h} label={new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: 'numeric' })} selected={hour === h} onPress={() => setHour(h)} />
            ))}
          </ScrollView>
          <AppText variant="caption" tone={errors.schedule ? 'danger' : 'muted'} style={{ marginBottom: 12 }}>
            {errors.schedule || `Starts ${formatDateTime(start.toISOString())}`}
          </AppText>
          <AppText variant="caption" tone="secondary" style={{ marginBottom: 8 }}>
            Estimated duration
          </AppText>
          <Row wrap gap={0}>
            {DURATIONS.map((m) => (
              <Chip key={m} label={m < 60 ? `${m}m` : `${m / 60}h`} selected={duration === m} onPress={() => setDuration(m)} />
            ))}
          </Row>
          <AppText variant="caption" tone="secondary" style={{ marginBottom: 8, marginTop: 4 }}>
            Must be completed within
          </AppText>
          <Row wrap gap={0}>
            {DEADLINE_DAYS.map((d) => (
              <Chip key={d} label={`${d} day${d > 1 ? 's' : ''}`} selected={deadlineDays === d} onPress={() => setDeadlineDays(d)} />
            ))}
          </Row>
        </Card>

        <Card>
          <AppText variant="heading" style={{ marginBottom: 10 }}>
            How & who
          </AppText>
          <Row wrap gap={0}>
            {(['REMOTE', 'ON_CAMPUS_SYNTHETIC', 'HYBRID'] as ServiceMode[]).map((m) => (
              <Chip
                key={m}
                icon={m === 'REMOTE' ? 'wifi-outline' : m === 'HYBRID' ? 'git-merge-outline' : 'location-outline'}
                label={m === 'REMOTE' ? 'Remote' : m === 'HYBRID' ? 'Hybrid' : 'On campus'}
                selected={serviceMode === m}
                onPress={() => (m === 'REMOTE' && category && !category.supportsRemote ? null : setServiceMode(m))}
              />
            ))}
          </Row>
          <AppText variant="caption" tone="secondary" style={{ marginBottom: 8, marginTop: 4 }}>
            Visible to
          </AppText>
          <Row wrap gap={0}>
            {([
              ['SAME_COLLEGE', 'My college'],
              ['CITY_WIDE', 'My city'],
              ['ALL_SUPPORTED_COLLEGES', 'All colleges'],
            ] as Array<[VisibilityScope, string]>).map(([v, l]) => (
              <Chip key={v} label={l} selected={visibility === v} onPress={() => setVisibility(v)} />
            ))}
          </Row>
          <TagInput label="Helpful skills (optional)" values={skills} onChange={setSkills} placeholder="react, calculus…" />
        </Card>

        <Row gap={10}>
          <Button title="Save draft" variant="secondary" style={{ flex: 1 }} disabled={submit.isPending} onPress={() => validate() && submit.mutate(false)} />
          <Button
            testID="post-publish-btn"
            title="Publish request"
            icon="paper-plane-outline"
            style={{ flex: 2 }}
            loading={submit.isPending}
            onPress={() => validate() && submit.mutate(true)}
          />
        </Row>
        {Object.keys(errors).length ? (
          <AppText variant="caption" tone="danger" style={{ marginTop: 10, textAlign: 'center' }}>
            Please fix the highlighted fields.
          </AppText>
        ) : null}
        <View style={{ height: 8 }} />
      </Screen>
    </KeyboardAvoidingView>
  );
}

function MyRequests() {
  const t = useTheme();
  const [status, setStatus] = useState<'active' | 'all'>('active');
  const { data, isLoading, refetch, isRefetching } = useQuery({
    queryKey: ['my-tasks', status],
    queryFn: () =>
      apiFetch<{ items: ServiceTask[] }>(`/tasks?mine=true${status === 'active' ? '&status=DRAFT,OPEN,RESERVED,BOOKED' : ''}`),
  });
  return (
    <FlatList
      data={data?.items || []}
      keyExtractor={(i) => i.id}
      contentContainerStyle={{ padding: 16, paddingTop: 0, paddingBottom: 40 }}
      onRefresh={refetch}
      refreshing={isRefetching}
      ListHeaderComponent={
        <Row style={{ marginBottom: 8 }}>
          <Chip label="Active" selected={status === 'active'} onPress={() => setStatus('active')} />
          <Chip label="All" selected={status === 'all'} onPress={() => setStatus('all')} />
        </Row>
      }
      renderItem={({ item }) => <TaskCard task={item} showStatus onPress={() => router.push(`/tasks/${item.id}`)} />}
      ListEmptyComponent={
        isLoading ? (
          <CardSkeleton />
        ) : (
          <EmptyState icon="document-text-outline" title="No requests yet" message="Requests you post appear here so you can manage pricing, invites and photos." />
        )
      }
      style={{ backgroundColor: t.colors.background }}
    />
  );
}
