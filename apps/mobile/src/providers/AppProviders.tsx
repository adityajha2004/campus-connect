import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { AppState, Platform } from 'react-native';
import { router } from 'expo-router';
import * as Notifications from 'expo-notifications';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { CurrentUser, RealtimeOutboxEvent } from '@campus-connect/shared-types';
import { API_BASE, ApiError, apiFetch, setOnUnauthorizedHandler } from '../services/api';
import { registerForPushNotifications, routeForNotificationData, unregisterPushToken } from '../services/push';
import {
  clearToken,
  getLastEventSeq,
  getRefreshToken,
  getToken,
  saveSession,
  setLastEventSeq,
} from '../services/storage';
import { ThemeProvider } from '../theme/ThemeProvider';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (count, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && count < 2,
      staleTime: 15000,
      refetchOnWindowFocus: false,
    },
  },
});

interface AuthContextValue {
  token: string | null;
  user: CurrentUser | null;
  loading: boolean;
  realtimeConnected: boolean;
  signInWithToken: (accessToken: string, refreshToken?: string | null) => Promise<void>;
  signOut: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AppProviders');
  return ctx;
}

const ORDER_EVENT_PREFIXES = ['ORDER_', 'SIMULATED_', 'RESERVATION_', 'COMPLETION_', 'DISPUTE_', 'SETTLEMENT_'];

function handleRealtimeEvent(ev: Partial<RealtimeOutboxEvent> | null) {
  const et = ev?.eventType || '';
  const payload = (ev?.payload || {}) as Record<string, string | undefined>;
  if (!et || et === 'CONNECTED') return;
  const inv = (key: unknown[]) => queryClient.invalidateQueries({ queryKey: key });

  if (et.startsWith('TASK_') || et === 'PROVIDER_INVITED' || et === 'PROVIDER_INVITATION') {
    inv(['feed']);
    inv(['my-tasks']);
    if (payload.taskId) inv(['task', payload.taskId]);
  }
  if (ORDER_EVENT_PREFIXES.some((p) => et.startsWith(p)) || et === 'BOTH_COMMITMENTS_CONFIRMED' || et === 'DEPOSIT_REQUIRED' || et === 'SERVICE_STARTED') {
    inv(['orders']);
    inv(['me']);
    inv(['transactions']);
    inv(['conversations']);
    if (payload.orderId) {
      inv(['order', payload.orderId]);
      inv(['order-summary', payload.orderId]);
      inv(['order-dispute', payload.orderId]);
    }
  }
  if (et === 'CHAT_MESSAGE_CREATED' || et === 'NEW_MESSAGE') {
    inv(['conversations']);
    if (payload.conversationId) inv(['messages', payload.conversationId]);
  }
  if (et === 'VERIFICATION_UPDATED' || et === 'REVIEW_RECEIVED') {
    inv(['me']);
    inv(['reputation']);
  }
  inv(['notifications']);
}

export function AppProviders({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [realtimeConnected, setRealtimeConnected] = useState(false);
  const esRef = useRef<EventSource | null>(null);

  const resetLocalSessionState = useCallback(async () => {
    try {
      esRef.current?.close();
    } catch {
      // ignore
    }
    esRef.current = null;
    setRealtimeConnected(false);
    setToken(null);
    setUser(null);
    queryClient.clear();
  }, []);

  const refreshUser = useCallback(async () => {
    try {
      const me = await apiFetch<CurrentUser>('/users/me');
      setUser(me);
      queryClient.setQueryData(['me'], me);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 401 || e.status === 403)) setUser(null);
    }
  }, []);

  useEffect(() => {
    setOnUnauthorizedHandler(() => {
      resetLocalSessionState();
    });
    return () => setOnUnauthorizedHandler(null);
  }, [resetLocalSessionState]);

  useEffect(() => {
    (async () => {
      const t = await getToken();
      if (t) {
        setToken(t);
        await refreshUser();
      }
      setLoading(false);
    })();
  }, [refreshUser]);

  // Keep `user` in sync whenever any screen refetches /users/me
  useEffect(() => {
    return queryClient.getQueryCache().subscribe((e) => {
      if (e.type === 'updated' && e.query.queryKey[0] === 'me' && e.query.state.data) {
        setUser(e.query.state.data as CurrentUser);
      }
    });
  }, []);

  // Push registration + notification tap routing (native only)
  useEffect(() => {
    if (!user?.id || Platform.OS === 'web') return;
    registerForPushNotifications().catch(() => {});
    const sub = Notifications.addNotificationResponseReceivedListener((resp) => {
      const route = routeForNotificationData(resp.notification.request.content.data as Record<string, unknown>);
      if (route) router.push(route as never);
    });
    return () => sub.remove();
  }, [user?.id]);

  // Authorized realtime: SSE on web, foreground-only catch-up polling on native
  useEffect(() => {
    if (!token || !user?.id) return;
    let cancelled = false;
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const syncCatchup = async () => {
      try {
        const lastSeq = await getLastEventSeq();
        const res = await apiFetch<{ items: RealtimeOutboxEvent[]; latestSequenceNo: number }>(
          `/realtime/events/catchup?sinceSeq=${lastSeq}`,
        );
        for (const ev of res.items || []) handleRealtimeEvent(ev);
        if (res.latestSequenceNo > lastSeq) await setLastEventSeq(res.latestSequenceNo);
        if (!cancelled) setRealtimeConnected(true);
      } catch {
        if (!cancelled) setRealtimeConnected(false);
      }
    };

    const startPolling = () => {
      if (pollTimer) return;
      syncCatchup();
      pollTimer = setInterval(syncCatchup, 5000);
    };
    const stopPolling = () => {
      if (pollTimer) clearInterval(pollTimer);
      pollTimer = null;
    };

    const connectSse = async () => {
      if (cancelled) return;
      const sinceSeq = await getLastEventSeq();
      let ticket = '';
      try {
        ticket = (await apiFetch<{ ticket: string }>('/realtime/ticket', { method: 'POST' })).ticket;
      } catch {
        if (!cancelled) reconnectTimer = setTimeout(() => syncCatchup().then(connectSse), 4000);
        return;
      }
      const es = new EventSource(`${API_BASE}/realtime/events?ticket=${encodeURIComponent(ticket)}&sinceSeq=${sinceSeq}`);
      esRef.current = es;
      es.onopen = () => !cancelled && setRealtimeConnected(true);
      es.onmessage = async (msg) => {
        try {
          const ev = JSON.parse(msg.data);
          if (typeof ev?.sequenceNo === 'number') await setLastEventSeq(ev.sequenceNo);
          handleRealtimeEvent(ev);
        } catch {
          // ignore malformed frames
        }
      };
      es.onerror = () => {
        setRealtimeConnected(false);
        es.close();
        if (!cancelled) reconnectTimer = setTimeout(() => syncCatchup().then(connectSse), 3000);
      };
    };

    let appStateSub: { remove: () => void } | null = null;
    if (Platform.OS === 'web' && typeof EventSource !== 'undefined') {
      connectSse();
    } else {
      startPolling();
      appStateSub = AppState.addEventListener('change', (state) => {
        if (state === 'active') {
          startPolling();
          queryClient.invalidateQueries();
        } else stopPolling();
      });
    }

    return () => {
      cancelled = true;
      setRealtimeConnected(false);
      stopPolling();
      appStateSub?.remove();
      if (reconnectTimer) clearTimeout(reconnectTimer);
      try {
        esRef.current?.close();
      } catch {
        // ignore
      }
      esRef.current = null;
    };
  }, [token, user?.id]);

  const signInWithToken = async (accessToken: string, refreshToken?: string | null) => {
    queryClient.clear();
    await saveSession(accessToken, refreshToken);
    setToken(accessToken);
    await refreshUser();
  };

  const signOut = async () => {
    await unregisterPushToken();
    try {
      const rt = await getRefreshToken();
      await apiFetch('/auth/logout', {
        method: 'POST',
        body: JSON.stringify({ refreshToken: rt || undefined }),
        skipAuthRefresh: true,
      });
    } catch {
      // token may already be invalid
    }
    await clearToken();
    await resetLocalSessionState();
  };

  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <AuthContext.Provider value={{ token, user, loading, realtimeConnected, signInWithToken, signOut, refreshUser }}>
          {children}
        </AuthContext.Provider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}
