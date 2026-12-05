import React, { useMemo, useState } from 'react';
import { FlatList, Modal, Pressable, RefreshControl, ScrollView, View } from 'react-native';
import { router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { BRANDING } from '@campus-connect/config';
import type { FeedResponse, FeedSort, ServiceCategory, ServiceMode } from '@campus-connect/shared-types';
import { apiFetch, qs } from '../../src/services/api';
import { useAuth } from '../../src/providers/AppProviders';
import { useDebounce } from '../../src/hooks/useDebounce';
import { AppText, Banner, Button, CardSkeleton, Chip, EmptyState, ErrorState, Row, TextField } from '../../src/components/ui';
import { TaskCard } from '../../src/components/cards';
import { useTheme } from '../../src/theme/ThemeProvider';
import { inr, rupeesToPaise } from '../../src/lib/format';

const SORTS: Array<{ value: FeedSort; label: string; icon: React.ComponentProps<typeof Ionicons>['name'] }> = [
  { value: 'recommended', label: 'Best match', icon: 'sparkles-outline' },
  { value: 'newest', label: 'Newest', icon: 'time-outline' },
  { value: 'highest_price', label: 'Highest pay', icon: 'trending-up-outline' },
  { value: 'lowest_price', label: 'Lowest price', icon: 'trending-down-outline' },
  { value: 'starting_soon', label: 'Starting soon', icon: 'alarm-outline' },
  { value: 'ending_soon', label: 'Closing soon', icon: 'hourglass-outline' },
  { value: 'nearest', label: 'Nearest', icon: 'navigate-outline' },
];

const MODES: Array<{ value: ServiceMode | null; label: string }> = [
  { value: null, label: 'Any' },
  { value: 'REMOTE', label: 'Remote' },
  { value: 'ON_CAMPUS_SYNTHETIC', label: 'On campus' },
  { value: 'HYBRID', label: 'Hybrid' },
];

const WINDOWS: Array<{ value: number | null; label: string }> = [
  { value: null, label: 'Anytime' },
  { value: 24, label: 'Next 24h' },
  { value: 72, label: 'Next 3 days' },
  { value: 168, label: 'This week' },
];

interface Filters {
  sort: FeedSort;
  categoryIds: string[];
  serviceMode: ServiceMode | null;
  minRupees: string;
  maxRupees: string;
  startsWithinHours: number | null;
}

const DEFAULT_FILTERS: Filters = { sort: 'recommended', categoryIds: [], serviceMode: null, minRupees: '', maxRupees: '', startsWithinHours: null };

export default function ExploreScreen() {
  const t = useTheme();
  const { user } = useAuth();
  const [search, setSearch] = useState('');
  const q = useDebounce(search.trim(), 300);
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
  const [draft, setDraft] = useState<Filters>(DEFAULT_FILTERS);
  const [sheetOpen, setSheetOpen] = useState(false);

  const { data: categories } = useQuery({
    queryKey: ['categories'],
    queryFn: () => apiFetch<{ items: ServiceCategory[] }>('/categories'),
    staleTime: 10 * 60 * 1000,
  });

  const effectiveSort: FeedSort = q && filters.sort === 'recommended' ? 'relevance' : filters.sort;
  const params = useMemo(
    () => ({
      sort: effectiveSort,
      q: q || undefined,
      categoryIds: filters.categoryIds,
      serviceMode: filters.serviceMode,
      minPricePaise: filters.minRupees ? rupeesToPaise(filters.minRupees) : undefined,
      maxPricePaise: filters.maxRupees ? rupeesToPaise(filters.maxRupees) : undefined,
      startsWithinHours: filters.startsWithinHours,
      limit: 15,
    }),
    [effectiveSort, q, filters],
  );

  const feed = useInfiniteQuery({
    queryKey: ['feed', params],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      apiFetch<FeedResponse>(`/matching/feed${qs({ ...params, cursor: pageParam, includeFacets: !pageParam })}`),
    getNextPageParam: (last) => last.nextCursor,
  });

  const items = feed.data?.pages.flatMap((p) => p.items) ?? [];
  const facets = feed.data?.pages[0]?.facets;
  const total = feed.data?.pages[0]?.totalEligible ?? 0;
  const facetCount = (id: string) => facets?.categories.find((f) => f.categoryId === id)?.count;

  const activeFilterCount =
    (filters.sort !== 'recommended' ? 1 : 0) +
    filters.categoryIds.length +
    (filters.serviceMode ? 1 : 0) +
    (filters.minRupees || filters.maxRupees ? 1 : 0) +
    (filters.startsWithinHours ? 1 : 0);

  const openSheet = () => {
    setDraft(filters);
    setSheetOpen(true);
  };

  const toggleCategory = (id: string) =>
    setFilters((f) => ({ ...f, categoryIds: f.categoryIds.includes(id) ? f.categoryIds.filter((x) => x !== id) : [...f.categoryIds, id] }));

  const header = (
    <View>
      {user?.capabilities?.demoMode ? (
        <AppText variant="micro" tone="muted" style={{ textAlign: 'center', marginBottom: 10 }}>
          {BRANDING.demoBannerText}
        </AppText>
      ) : null}
      {user && user.verificationStatus !== 'VERIFIED' ? (
        <Banner
          tone="warning"
          icon="shield-outline"
          title="Verify to start booking"
          message="Only verified students can post or accept requests."
          action="Verify now"
          onAction={() => router.push('/verify')}
        />
      ) : null}
      <Row gap={8}>
        <View style={{ flex: 1 }}>
          <TextField
            testID="explore-search-input"
            icon="search"
            value={search}
            onChangeText={setSearch}
            placeholder="Search tutoring, coding, design…"
            returnKeyType="search"
            autoCorrect={false}
            right={
              search ? (
                <Pressable onPress={() => setSearch('')} hitSlop={8}>
                  <Ionicons name="close-circle" size={18} color={t.colors.textMuted} />
                </Pressable>
              ) : null
            }
          />
        </View>
        <Pressable
          accessibilityLabel="Filters"
          onPress={openSheet}
          style={{
            height: 50,
            width: 50,
            marginBottom: 12,
            borderRadius: t.radius.md,
            backgroundColor: activeFilterCount ? t.colors.primary : t.colors.surface,
            borderWidth: 1.5,
            borderColor: activeFilterCount ? t.colors.primary : t.colors.border,
            alignItems: 'center',
            justifyContent: 'center',
          }}
        >
          <Ionicons name="options-outline" size={22} color={activeFilterCount ? t.colors.onPrimary : t.colors.textPrimary} />
          {activeFilterCount ? (
            <View style={{ position: 'absolute', top: -6, right: -6, backgroundColor: t.colors.danger, borderRadius: 9, minWidth: 18, height: 18, alignItems: 'center', justifyContent: 'center' }}>
              <AppText variant="micro" style={{ color: '#fff' }}>
                {activeFilterCount}
              </AppText>
            </View>
          ) : null}
        </Pressable>
      </Row>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginHorizontal: -16 }} contentContainerStyle={{ paddingHorizontal: 16 }}>
        <Chip label="All" selected={!filters.categoryIds.length} onPress={() => setFilters((f) => ({ ...f, categoryIds: [] }))} />
        {(categories?.items || []).map((c) => (
          <Chip key={c.id} label={c.name} count={facetCount(c.id)} selected={filters.categoryIds.includes(c.id)} onPress={() => toggleCategory(c.id)} />
        ))}
      </ScrollView>
      <Row style={{ justifyContent: 'space-between', marginTop: 4, marginBottom: 12 }}>
        <AppText variant="caption" tone="muted">
          {feed.isLoading ? 'Finding requests…' : `${total} request${total === 1 ? '' : 's'}${q ? ` for “${q}”` : ''}`}
        </AppText>
        <Pressable onPress={openSheet} hitSlop={8}>
          <AppText variant="caption" tone="brand">
            {SORTS.find((s) => s.value === filters.sort)?.label}
            {q && filters.sort === 'recommended' ? ' · relevance' : ''} ▾
          </AppText>
        </Pressable>
      </Row>
    </View>
  );

  return (
    <View style={{ flex: 1, backgroundColor: t.colors.background }}>
      <FlatList
        data={items}
        keyExtractor={(item) => item.id}
        contentContainerStyle={{ padding: 16, paddingBottom: 40 }}
        ListHeaderComponent={header}
        renderItem={({ item }) => <TaskCard task={item} onPress={() => router.push(`/tasks/${item.id}`)} />}
        onEndReachedThreshold={0.5}
        onEndReached={() => feed.hasNextPage && !feed.isFetchingNextPage && feed.fetchNextPage()}
        refreshControl={<RefreshControl refreshing={feed.isRefetching && !feed.isFetchingNextPage} onRefresh={() => feed.refetch()} tintColor={t.colors.primary} />}
        ListEmptyComponent={
          feed.isLoading ? (
            <CardSkeleton />
          ) : feed.error ? (
            <ErrorState error={feed.error} onRetry={() => feed.refetch()} />
          ) : (
            <EmptyState
              icon={q || activeFilterCount ? 'search-outline' : 'compass-outline'}
              title={q || activeFilterCount ? 'No matching requests' : 'No open requests yet'}
              message={
                q || activeFilterCount
                  ? 'Try a different search or loosen your filters.'
                  : 'New requests from your campus will show up here. Why not post one?'
              }
              action={q || activeFilterCount ? 'Clear filters' : 'Post a request'}
              onAction={() => {
                if (q || activeFilterCount) {
                  setSearch('');
                  setFilters(DEFAULT_FILTERS);
                } else router.push('/(tabs)/post');
              }}
            />
          )
        }
        ListFooterComponent={feed.isFetchingNextPage ? <CardSkeleton count={1} /> : null}
      />

      <Modal visible={sheetOpen} animationType="slide" transparent onRequestClose={() => setSheetOpen(false)}>
        <Pressable style={{ flex: 1, backgroundColor: t.colors.overlay }} onPress={() => setSheetOpen(false)} />
        <View
          style={{
            backgroundColor: t.colors.surface,
            borderTopLeftRadius: 24,
            borderTopRightRadius: 24,
            padding: 20,
            maxHeight: '85%',
          }}
        >
          <View style={{ alignSelf: 'center', width: 40, height: 4, borderRadius: 2, backgroundColor: t.colors.borderStrong, marginBottom: 16 }} />
          <Row style={{ justifyContent: 'space-between', marginBottom: 12 }}>
            <AppText variant="title">Filters</AppText>
            <Pressable onPress={() => setDraft(DEFAULT_FILTERS)}>
              <AppText variant="caption" tone="brand">
                Reset
              </AppText>
            </Pressable>
          </Row>
          <ScrollView showsVerticalScrollIndicator={false}>
            <AppText variant="bodyStrong" style={{ marginBottom: 8 }}>
              Sort by
            </AppText>
            <Row wrap gap={0}>
              {SORTS.map((s) => (
                <Chip key={s.value} icon={s.icon} label={s.label} selected={draft.sort === s.value} onPress={() => setDraft((d) => ({ ...d, sort: s.value }))} />
              ))}
            </Row>
            <AppText variant="bodyStrong" style={{ marginTop: 12, marginBottom: 8 }}>
              Service mode
            </AppText>
            <Row wrap gap={0}>
              {MODES.map((m) => (
                <Chip key={m.label} label={m.label} selected={draft.serviceMode === m.value} onPress={() => setDraft((d) => ({ ...d, serviceMode: m.value }))} />
              ))}
            </Row>
            <AppText variant="bodyStrong" style={{ marginTop: 12, marginBottom: 8 }}>
              Starts
            </AppText>
            <Row wrap gap={0}>
              {WINDOWS.map((w) => (
                <Chip key={w.label} label={w.label} selected={draft.startsWithinHours === w.value} onPress={() => setDraft((d) => ({ ...d, startsWithinHours: w.value }))} />
              ))}
            </Row>
            <AppText variant="bodyStrong" style={{ marginTop: 12, marginBottom: 8 }}>
              Budget (₹)
            </AppText>
            <Row gap={10}>
              <View style={{ flex: 1 }}>
                <TextField
                  value={draft.minRupees}
                  onChangeText={(v) => setDraft((d) => ({ ...d, minRupees: v.replace(/[^0-9]/g, '') }))}
                  keyboardType="number-pad"
                  placeholder={facets?.minPricePaise != null ? `Min ${inr(facets.minPricePaise)}` : 'Min'}
                />
              </View>
              <View style={{ flex: 1 }}>
                <TextField
                  value={draft.maxRupees}
                  onChangeText={(v) => setDraft((d) => ({ ...d, maxRupees: v.replace(/[^0-9]/g, '') }))}
                  keyboardType="number-pad"
                  placeholder={facets?.maxPricePaise != null ? `Max ${inr(facets.maxPricePaise)}` : 'Max'}
                />
              </View>
            </Row>
            <AppText variant="bodyStrong" style={{ marginTop: 4, marginBottom: 8 }}>
              Categories
            </AppText>
            <Row wrap gap={0}>
              {(categories?.items || []).map((c) => (
                <Chip
                  key={c.id}
                  label={c.name}
                  selected={draft.categoryIds.includes(c.id)}
                  onPress={() =>
                    setDraft((d) => ({
                      ...d,
                      categoryIds: d.categoryIds.includes(c.id) ? d.categoryIds.filter((x) => x !== c.id) : [...d.categoryIds, c.id],
                    }))
                  }
                />
              ))}
            </Row>
          </ScrollView>
          <Button
            title="Show results"
            size="lg"
            full
            style={{ marginTop: 16 }}
            onPress={() => {
              setFilters(draft);
              setSheetOpen(false);
            }}
          />
        </View>
      </Modal>
    </View>
  );
}
